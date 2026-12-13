"""Phase 3b: Structural Workspace Graph & Blast-Radius Subgraph (ADR-0001).

Builds a lightweight, incrementally cached workspace graph combining:
1. Python ``ast`` import + class-inheritance edges and JS/TS/Rust module imports,
2. ``TestSuite --covers--> File | Surface`` edges (from test imports + G0 surface attestations),
3. ``Decision --governs--> File | Module`` edges parsed from ``DECISIONS.md``,
and exposes ``impact_subgraph`` + ``scoped_decisions_for_files`` for prompt assembly.
"""
from __future__ import annotations

import ast
import hashlib
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Sequence

from ontology.schema import WorkspaceEdge, WorkspaceRelation
from ontology.store import OntologyStore

_JS_IMPORT_RE = re.compile(
    r"""(?m)^\s*(?:import\s+(?:[^'"]+?\s+from\s+)?|export\s+[^'"]+?\s+from\s+|const\s+\w+\s*=\s*require\()\s*['"]([^'"]+)['"]"""
)
_RS_USE_RE = re.compile(r"(?m)^\s*(?:pub\s+)?use\s+(?:crate::)?([A-Za-z0-9_:]+)")
_DECISION_LINE_RE = re.compile(r"^-\s+(?:(\d{4}-\d{2}-\d{2}T\S+)\s+)?(.+)$")
_DECISION_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])((?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]*|[A-Za-z0-9_.-]+\.(?:py|pyi|js|jsx|mjs|cjs|ts|tsx|rs|go|md|yaml|yml|json|toml))(?![A-Za-z0-9_])"
)

_TEST_FILE_RE = re.compile(
    r"(^|/)(tests?|__tests__|spec)(/|$)|(^|/)test_[^/]*\.py$|_test\.\w+$|\.test\.\w+$|\.spec\.\w+$",
    re.I,
)


@dataclass
class _WorkspaceGraphEntry:
    stamp: tuple[int, int, int] = (0, 0, 0)
    files: set[str] = field(default_factory=set)
    imports: dict[str, set[str]] = field(default_factory=dict)       # importer -> {imported}
    imported_by: dict[str, set[str]] = field(default_factory=dict)   # target -> {importer}
    inherits: dict[str, list[tuple[str, str, int]]] = field(default_factory=dict)  # file -> [(Child, Base, line)]
    test_covers_file: dict[str, set[str]] = field(default_factory=dict)   # file -> {test_file}
    test_covers_surface: dict[str, set[str]] = field(default_factory=dict)  # surface_id -> {test_id}
    file_surfaces: dict[str, set[str]] = field(default_factory=dict)      # file -> {surface_id}
    decisions: list[dict[str, Any]] = field(default_factory=list)         # [{id, line_text, targets}]
    edges: list[WorkspaceEdge] = field(default_factory=list)


_GRAPH_LOCK = threading.Lock()
_GRAPH_CACHE: dict[str, _WorkspaceGraphEntry] = {}


def clear_workspace_graph_cache_for_tests() -> None:
    with _GRAPH_LOCK:
        _GRAPH_CACHE.clear()


def is_test_path(rel_path: str) -> bool:
    return bool(_TEST_FILE_RE.search((rel_path or "").replace("\\", "/")))


def _norm_rel(rel_path: str) -> str:
    rel = (rel_path or "").replace("\\", "/").strip()
    while rel.startswith("./"):
        rel = rel[2:]
    return rel


def _resolve_py_module(
    module: str,
    *,
    importer_rel: str,
    level: int,
    known_files: set[str],
    search_prefixes: tuple[str, ...],
) -> Optional[str]:
    importer_parts = importer_rel.split("/")[:-1]
    if level > 0:
        up = max(0, len(importer_parts) - (level - 1))
        base_parts = importer_parts[:up]
        mod_parts = [p for p in (module or "").split(".") if p]
        cand_parts = base_parts + mod_parts
        candidates = [
            "/".join(cand_parts) + ".py",
            "/".join(cand_parts + ["__init__.py"]),
        ]
        for c in candidates:
            if c in known_files:
                return c
        return None

    if not module:
        return None
    mod_slash = module.replace(".", "/")
    for prefix in search_prefixes:
        pfx = f"{prefix.rstrip('/')}/" if prefix else ""
        for cand in (f"{pfx}{mod_slash}.py", f"{pfx}{mod_slash}/__init__.py"):
            if cand in known_files:
                return cand
    return None


def _resolve_js_import(spec: str, *, importer_rel: str, known_files: set[str]) -> Optional[str]:
    if not spec.startswith("."):
        return None
    base_dir = os.path.normpath(os.path.join(os.path.dirname(importer_rel), spec)).replace("\\", "/")
    while base_dir.startswith("./"):
        base_dir = base_dir[2:]
    for ext in ("", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", "/index.js", "/index.ts", "/index.tsx"):
        cand = base_dir + ext
        if cand in known_files:
            return cand
    return None


def _parse_python_edges(
    rel: str,
    text: str,
    known_files: set[str],
    search_prefixes: tuple[str, ...],
) -> tuple[set[str], list[tuple[str, str, int]]]:
    imports: set[str] = set()
    inherits: list[tuple[str, str, int]] = []
    try:
        tree = ast.parse(text, filename=rel)
    except SyntaxError:
        return imports, inherits

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                resolved = _resolve_py_module(
                    alias.name,
                    importer_rel=rel,
                    level=0,
                    known_files=known_files,
                    search_prefixes=search_prefixes,
                )
                if resolved and resolved != rel:
                    imports.add(resolved)
        elif isinstance(node, ast.ImportFrom):
            base_mod = node.module or ""
            resolved = _resolve_py_module(
                base_mod,
                importer_rel=rel,
                level=int(node.level or 0),
                known_files=known_files,
                search_prefixes=search_prefixes,
            )
            if resolved and resolved != rel:
                imports.add(resolved)
            for alias in node.names:
                sub_mod = f"{base_mod}.{alias.name}".strip(".") if base_mod else alias.name
                sub_resolved = _resolve_py_module(
                    sub_mod,
                    importer_rel=rel,
                    level=int(node.level or 0),
                    known_files=known_files,
                    search_prefixes=search_prefixes,
                )
                if sub_resolved and sub_resolved != rel:
                    imports.add(sub_resolved)
        elif isinstance(node, ast.ClassDef):
            for base in node.bases:
                if isinstance(base, ast.Name):
                    inherits.append((node.name, base.id, int(node.lineno or 0)))
                elif isinstance(base, ast.Attribute):
                    inherits.append((node.name, base.attr, int(node.lineno or 0)))
    return imports, inherits


def _parse_decisions_file(root: Path, known_files: set[str]) -> list[dict[str, Any]]:
    dec_path = root / "DECISIONS.md"
    if not dec_path.is_file():
        return []
    try:
        raw = dec_path.read_text(encoding="utf-8", errors="replace")[:128_000]
    except OSError:
        return []

    by_basename: dict[str, list[str]] = {}
    known_dirs: set[str] = set()
    for kf in known_files:
        by_basename.setdefault(Path(kf).name.lower(), []).append(kf)
        parts = kf.split("/")
        for idx in range(1, len(parts)):
            known_dirs.add("/".join(parts[:idx]).lower())

    entries: list[dict[str, Any]] = []
    for idx, raw_line in enumerate(raw.splitlines(), 1):
        s = raw_line.strip()
        if not s.startswith("-"):
            continue
        m = _DECISION_LINE_RE.match(s)
        if not m:
            continue
        ts_str, body = m.group(1) or "", m.group(2).strip()
        targets: set[str] = set()
        for tok in _DECISION_PATH_RE.findall(body):
            clean = _norm_rel(tok.strip("`'\".,:;()[]"))
            if not clean:
                continue
            low = clean.lower().rstrip("/")
            if clean in known_files:
                targets.add(clean)
                continue
            for kf in known_files:
                if kf.lower() == low or kf.lower().endswith("/" + low):
                    targets.add(kf)
            if low in by_basename:
                targets.update(by_basename[low])
            if low in known_dirs:
                targets.add(low + "/")
        # Also match bare module names like `memory`, `ontology`, `supervisor`
        for word in re.findall(r"`([A-Za-z0-9_./-]+)`", body):
            w = _norm_rel(word).lower().rstrip("/")
            if w in by_basename:
                targets.update(by_basename[w])
            elif f"{w}.py" in by_basename:
                targets.update(by_basename[f"{w}.py"])
            elif w in known_dirs:
                targets.add(w + "/")
            else:
                for kd in known_dirs:
                    if kd.endswith("/" + w):
                        targets.add(kd + "/")

        entries.append(
            {
                "id": f"decision:{idx}",
                "line": idx,
                "timestamp": ts_str,
                "raw": s,
                "body": body,
                "targets": sorted(targets),
            }
        )
    return entries


def _edge_make(ws_key: str, src: str, rel: WorkspaceRelation | str, dst: str, line: int = 0) -> WorkspaceEdge:
    r_str = rel.value if isinstance(rel, WorkspaceRelation) else str(rel)
    eid = "ws_" + hashlib.sha1(f"{ws_key}|{src}|{r_str}|{dst}|{line}".encode("utf-8")).hexdigest()[:20]
    return WorkspaceEdge(
        edge_id=eid,
        workspace_root=ws_key,
        src_id=src,
        relation=r_str,
        dst_id=dst,
        line=line,
        updated_at=time.time(),
    )


def build_workspace_graph(
    root: Path | str,
    *,
    persist_to_ontology: bool = False,
    ontology: Optional[OntologyStore] = None,
) -> dict[str, Any]:
    """Build or reuse the structural workspace graph for ``root``."""
    from tools.code_index import MAX_FILE_BYTES, build_index

    root_path = Path(root).resolve()
    if not root_path.is_dir():
        return {"ok": False, "files": 0, "edges": []}

    idx = build_index(root_path)
    idx_files: dict[str, Any] = idx.get("files") or {}
    known_files = {_norm_rel(k) for k in idx_files.keys()}

    dec_path = root_path / "DECISIONS.md"
    try:
        dec_mtime = int(dec_path.stat().st_mtime_ns) if dec_path.is_file() else 0
    except OSError:
        dec_mtime = 0
    file_sig = 0
    for rel, meta in idx_files.items():
        s = meta.get("s") or [0, 0]
        file_sig ^= hash((rel, s[0] if len(s) > 0 else 0, s[1] if len(s) > 1 else 0))
    stamp = (len(known_files), file_sig, dec_mtime)
    ws_key = os.path.normcase(str(root_path))

    with _GRAPH_LOCK:
        cached = _GRAPH_CACHE.get(ws_key)
        if cached is not None and cached.stamp == stamp:
            if persist_to_ontology and ontology is not None:
                ontology.replace_workspace_edges(str(root_path), cached.edges)
            return _summary_from_entry(root_path, cached)

    search_prefixes = ("", "backend", "src") if any(f.startswith("backend/") for f in known_files) else ("", "src")
    entry = _WorkspaceGraphEntry(stamp=stamp, files=set(known_files))

    for rel in sorted(known_files):
        full = root_path / rel
        try:
            st = full.stat()
            if st.st_size > MAX_FILE_BYTES:
                continue
            text = full.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        suffix = full.suffix.lower()
        imp_targets: set[str] = set()
        if suffix in {".py", ".pyi"}:
            py_imps, py_inh = _parse_python_edges(rel, text, known_files, search_prefixes)
            imp_targets.update(py_imps)
            if py_inh:
                entry.inherits[rel] = py_inh
                for child_cls, base_cls, lineno in py_inh:
                    entry.edges.append(
                        _edge_make(ws_key, f"symbol:{rel}::{child_cls}", WorkspaceRelation.INHERITS, f"symbol:{base_cls}", lineno)
                    )
        elif suffix in {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"}:
            for m in _JS_IMPORT_RE.finditer(text):
                resolved = _resolve_js_import(m.group(1), importer_rel=rel, known_files=known_files)
                if resolved and resolved != rel:
                    imp_targets.add(resolved)
        elif suffix == ".rs":
            for m in _RS_USE_RE.finditer(text):
                seg = m.group(1).split("::")[0]
                for cand in (f"src/{seg}.rs", f"src/{seg}/mod.rs", f"src-tauri/src/{seg}.rs"):
                    if cand in known_files and cand != rel:
                        imp_targets.add(cand)

        if imp_targets:
            entry.imports[rel] = imp_targets
            test_src = is_test_path(rel)
            for dst in sorted(imp_targets):
                entry.imported_by.setdefault(dst, set()).add(rel)
                entry.edges.append(_edge_make(ws_key, f"file:{rel}", WorkspaceRelation.IMPORTS, f"file:{dst}"))
                if test_src and not is_test_path(dst):
                    entry.test_covers_file.setdefault(dst, set()).add(rel)
                    entry.edges.append(_edge_make(ws_key, f"test:{rel}", WorkspaceRelation.COVERS, f"file:{dst}"))

    # Fold G0 callable-surface-registry attestations when present under root_path.
    surf_yaml = root_path / "docs" / "release" / "callable-surface-registry.yaml"
    if surf_yaml.is_file():
        try:
            from surfaces.registry import list_surfaces

            for srow in list_surfaces(surf_yaml):
                sid = str(srow.get("surface_id") or "")
                sp = _norm_rel(str(srow.get("source_path") or ""))
                tids = [str(t) for t in (srow.get("test_ids") or []) if t]
                if sp:
                    entry.file_surfaces.setdefault(sp, set()).add(sid)
                for tid in tids:
                    entry.test_covers_surface.setdefault(sid, set()).add(tid)
                    # Resolve dotted Python test module (e.g. tests.test_memory_bank) to repo path
                    rel_test = tid.replace(".", "/") + ".py"
                    for pfx in ("", "backend/"):
                        cand = pfx + rel_test
                        if cand in known_files and sp:
                            entry.test_covers_file.setdefault(sp, set()).add(cand)
                    entry.edges.append(_edge_make(ws_key, f"test:{tid}", WorkspaceRelation.COVERS, f"surface:{sid}"))
        except Exception:
            pass

    entry.decisions = _parse_decisions_file(root_path, known_files)
    for dec in entry.decisions:
        for tgt in dec["targets"]:
            entry.edges.append(
                _edge_make(ws_key, dec["id"], WorkspaceRelation.GOVERNS, f"target:{tgt}", int(dec["line"]))
            )

    if persist_to_ontology:
        ont = ontology
        if ont is None:
            from ontology.store import get_ontology_store

            ont = get_ontology_store()
        ont.replace_workspace_edges(str(root_path), entry.edges)

    with _GRAPH_LOCK:
        _GRAPH_CACHE[ws_key] = entry
        while len(_GRAPH_CACHE) > 6:
            _GRAPH_CACHE.pop(next(iter(_GRAPH_CACHE)))

    return _summary_from_entry(root_path, entry)


def _summary_from_entry(root_path: Path, entry: _WorkspaceGraphEntry) -> dict[str, Any]:
    return {
        "ok": True,
        "root": str(root_path),
        "file_count": len(entry.files),
        "edge_count": len(entry.edges),
        "decision_count": len(entry.decisions),
        "covered_file_count": len(entry.test_covers_file),
    }


def _ensure_entry(root: Path | str) -> Optional[_WorkspaceGraphEntry]:
    root_path = Path(root).resolve()
    if not root_path.is_dir():
        return None
    build_workspace_graph(root_path, persist_to_ontology=False)
    return _GRAPH_CACHE.get(os.path.normcase(str(root_path)))


def impact_subgraph(
    root: Path | str,
    files: Sequence[str],
    *,
    hops: int = 1,
) -> dict[str, Any]:
    """Compute blast-radius importers, dependencies, covering tests, and governing decisions."""
    entry = _ensure_entry(root)
    if entry is None:
        return {
            "seed_files": [],
            "importers": [],
            "dependencies": [],
            "covering_tests": [],
            "surfaces": [],
            "governing_decisions": [],
        }

    root_resolved = Path(root).resolve()
    seeds: list[str] = []
    for raw in files or ():
        s = (raw or "").strip()
        if not s:
            continue
        p = Path(s)
        if p.is_absolute():
            try:
                rel = _norm_rel(str(p.resolve().relative_to(root_resolved)))
            except ValueError:
                rel = _norm_rel(p.name)
        else:
            rel = _norm_rel(s)
        if rel in entry.files:
            seeds.append(rel)
        else:
            for kf in entry.files:
                if kf.lower() == rel.lower() or kf.lower().endswith("/" + rel.lower()):
                    seeds.append(kf)

    seeds = list(dict.fromkeys(seeds))
    importers: set[str] = set()
    dependencies: set[str] = set()
    frontier = set(seeds)
    for _ in range(max(1, min(3, int(hops)))):
        next_front: set[str] = set()
        for f in frontier:
            for imp in entry.imported_by.get(f, ()):
                if not is_test_path(imp) and imp not in seeds and imp not in importers:
                    importers.add(imp)
                    next_front.add(imp)
            for dep in entry.imports.get(f, ()):
                if dep not in seeds:
                    dependencies.add(dep)
        frontier = next_front

    neighborhood = set(seeds) | importers | dependencies
    covering_tests: set[str] = set()
    surfaces: set[str] = set()
    for f in set(seeds) | importers:
        covering_tests.update(entry.test_covers_file.get(f, ()))
        for sid in entry.file_surfaces.get(f, ()):
            surfaces.add(sid)
            covering_tests.update(entry.test_covers_surface.get(sid, ()))

    governing: list[dict[str, Any]] = []
    for dec in entry.decisions:
        targets = dec.get("targets") or []
        matched = False
        for t in targets:
            if t.endswith("/"):
                if any(nf.lower().startswith(t.lower()) for nf in neighborhood):
                    matched = True
                    break
            elif t in neighborhood or any(nf.lower() == t.lower() for nf in neighborhood):
                matched = True
                break
        if matched:
            governing.append(dec)

    return {
        "seed_files": seeds,
        "importers": sorted(importers),
        "dependencies": sorted(dependencies),
        "covering_tests": sorted(covering_tests),
        "surfaces": sorted(surfaces),
        "governing_decisions": governing,
    }


def scoped_decisions_for_files(
    root: Path | str | None,
    active_files: Sequence[str],
    *,
    max_chars: int = 4000,
) -> str:
    """Prioritize DECISIONS.md lines governing ``active_files`` impact subgraph before global tail."""
    from tools.product_asks import load_decisions

    if not root:
        return ""
    clean_files = [str(f).strip() for f in (active_files or ()) if str(f).strip()]
    if not clean_files:
        return load_decisions(root, max_chars=max_chars)

    impact = impact_subgraph(root, clean_files, hops=1)
    gov = impact.get("governing_decisions") or []
    if not gov:
        return load_decisions(root, max_chars=max_chars)

    # Newest governing lines win while staying prominent at the top of the block.
    gov_lines = [str(d["raw"]) for d in gov]
    scoped_body = "\n".join(gov_lines)
    header = "DECISIONS (scoped to active file impact subgraph + recent log; newer lines win):\n\n"
    room = max(120, int(max_chars) - len(header))
    if len(scoped_body) >= room:
        return header + scoped_body[-room:]

    global_block = load_decisions(root, max_chars=room)
    global_lines: list[str] = []
    if global_block:
        parts = global_block.split("\n\n", 1)
        tail_body = parts[1] if len(parts) == 2 else global_block
        seen = set(gov_lines)
        for ln in tail_body.splitlines():
            if ln.strip() and ln not in seen:
                global_lines.append(ln)

    combined = scoped_body
    if global_lines:
        rem = room - len(scoped_body) - 2
        if rem > 40:
            tail_joined = "\n".join(global_lines)
            if len(tail_joined) > rem:
                tail_joined = tail_joined[-rem:]
                nl = tail_joined.find("\n")
                if nl >= 0:
                    tail_joined = tail_joined[nl + 1 :]
            if tail_joined.strip():
                combined = scoped_body + "\n" + tail_joined.strip()
    return header + combined
