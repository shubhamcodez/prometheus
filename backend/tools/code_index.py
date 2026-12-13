"""Fast code search for the coding harness (QA-48).

search_code(root, query) answers "where is X defined", "who calls X", "find
os.environ.get('PROMETHEUS_...')" and fuzzy "the function that guesses ..." questions:

* a lightweight symbol index (definitions only, regex per language, ctags-like),
  cached per workspace and refreshed incrementally by file mtime/size;
* references through ripgrep (bundled rg.exe, see tools.file_grep.rg_path) with a
  pure-Python fallback;
* ranked, de-duplicated path:line results plus a short synthesised answer.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Optional

INDEX_VERSION = 2
MAX_FILE_BYTES = 1_500_000
MAX_FILES = 60_000
_SKIP_DIRS = {
    ".git", "node_modules", "target", "dist", "build", "__pycache__", ".venv", "venv", "env",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", ".next", ".turbo", ".cache",
    ".prometheus", "site-packages", ".idea", ".vscode", "coverage", ".gradle", "out",
}
_EXT_LANG = {
    ".py": "py", ".pyi": "py",
    ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js", ".ts": "js", ".tsx": "js",
    ".rs": "rs", ".go": "go", ".java": "java", ".kt": "java", ".cs": "java",
    ".c": "c", ".h": "c", ".cc": "c", ".cpp": "c", ".hpp": "c",
    ".rb": "rb", ".php": "php", ".swift": "swift",
}
_DEF_RX: dict[str, list[tuple[str, re.Pattern[str]]]] = {
    "py": [
        ("function", re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)")),
        ("class", re.compile(r"^\s*class\s+([A-Za-z_]\w*)")),
        ("variable", re.compile(r"^([A-Z_][A-Z0-9_]{2,})\s*[:=]")),
    ],
    "js": [
        ("function", re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)")),
        ("class", re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)")),
        ("function", re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>")),
        ("variable", re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=")),
        ("type", re.compile(r"^\s*(?:export\s+)?(?:interface|type|enum)\s+([A-Za-z_$][\w$]*)")),
        ("method", re.compile(r"^\s{2,}(?:async\s+)?([A-Za-z_$][\w$]*)\s*\([^)]*\)\s*\{\s*$")),
    ],
    "rs": [
        ("function", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+([A-Za-z_]\w*)")),
        ("type", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait|type|mod)\s+([A-Za-z_]\w*)")),
        ("variable", re.compile(r"^\s*(?:pub\s+)?(?:const|static)\s+([A-Z_][A-Z0-9_]*)")),
    ],
    "go": [
        ("function", re.compile(r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)")),
        ("type", re.compile(r"^type\s+([A-Za-z_]\w*)")),
    ],
    "java": [
        ("class", re.compile(r"^\s*(?:public|private|protected|internal|static|final|abstract|sealed|partial|\s)*(?:class|interface|enum|record|struct)\s+([A-Za-z_]\w*)")),
        ("method", re.compile(r"^\s*(?:public|private|protected|internal|static|final|override|virtual|async|synchronized|\s)+[\w<>\[\],.? ]+\s+([A-Za-z_]\w*)\s*\([^;]*$")),
    ],
    "c": [
        ("function", re.compile(r"^[A-Za-z_][\w\s\*&:<>,]*?\b([A-Za-z_]\w*)\s*\([^;]*\)\s*(?:const\s*)?\{?\s*$")),
        ("type", re.compile(r"^\s*(?:typedef\s+)?(?:struct|class|enum|union)\s+([A-Za-z_]\w*)")),
        ("variable", re.compile(r"^#define\s+([A-Za-z_]\w*)")),
    ],
    "rb": [("function", re.compile(r"^\s*def\s+(?:self\.)?([A-Za-z_]\w*[?!]?)")), ("class", re.compile(r"^\s*(?:class|module)\s+([A-Z]\w*)"))],
    "php": [("function", re.compile(r"^\s*(?:public|private|protected|static|\s)*function\s+([A-Za-z_]\w*)")), ("class", re.compile(r"^\s*(?:abstract\s+|final\s+)?(?:class|interface|trait)\s+([A-Za-z_]\w*)"))],
    "swift": [("function", re.compile(r"^\s*(?:public|private|internal|static|override|\s)*func\s+([A-Za-z_]\w*)")), ("type", re.compile(r"^\s*(?:public|private|internal|final|\s)*(?:class|struct|enum|protocol)\s+([A-Za-z_]\w*)"))],
}
_C_KEYWORDS = {"if", "for", "while", "switch", "return", "sizeof", "else", "catch", "new", "delete"}
_STOP = {
    "the", "a", "an", "is", "are", "where", "what", "which", "who", "how", "find", "show", "list", "every",
    "all", "of", "in", "to", "for", "and", "or", "that", "this", "it", "defined", "define", "definition",
    "function", "method", "class", "caller", "callers", "call", "calls", "called", "site", "sites", "used",
    "use", "uses", "usage", "usages", "reference", "references", "code", "repo", "file", "files", "me",
    "please", "does", "do", "from", "with", "by", "on", "at", "be", "its", "can", "you", "trace", "key",
    "config", "read", "written", "write", "set", "get", "named", "name", "variable", "symbol", "search",
}
_LOCKS: dict[str, threading.Lock] = {}
_MEM: dict[str, dict[str, Any]] = {}


def _cache_dir() -> Path:
    base = os.environ.get("PROMETHEUS_CODE_INDEX_DIR")
    if base:
        return Path(base)
    appdata = os.environ.get("APPDATA") or os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(appdata) / "Prometheus" / "code-index"


def _cache_file(root: Path) -> Path:
    digest = hashlib.sha1(str(root).lower().encode("utf-8")).hexdigest()[:16]
    return _cache_dir() / f"{digest}.json"


def split_ident(name: str) -> list[str]:
    parts = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name or "").replace("_", " ").replace("$", " ")
    return [p.lower() for p in parts.split() if p]


def _process_halt() -> str | None:
    """Halt text when the current run is stopped. None when this call has no run."""
    try:
        from agents.run_control import active_stop_reason

        return active_stop_reason()
    except Exception:
        return None


def list_source_files(root: Path) -> list[str]:
    """Relative paths of indexable files. rg --files honours .gitignore; os.walk is the fallback."""
    root = Path(root)
    rg = None
    if not _process_halt():
        try:
            from tools.file_grep import rg_path

            rg = rg_path()
        except Exception:
            rg = None
    out: list[str] = []
    if rg:
        try:
            proc = subprocess.run(
                [rg, "--files", "--no-messages", *sum((["-g", f"!{d}/"] for d in sorted(_SKIP_DIRS)), [])],
                cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode in (0, 1):
                out = [p.replace("\\", "/") for p in proc.stdout.splitlines() if Path(p).suffix.lower() in _EXT_LANG]
                return out[:MAX_FILES]
        except Exception:
            out = []
    from tools.workspace_io import walk_tree

    for dirpath, dirnames, filenames in walk_tree(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            if Path(fn).suffix.lower() in _EXT_LANG:
                rel = os.path.relpath(os.path.join(dirpath, fn), root).replace("\\", "/")
                out.append(rel)
                if len(out) >= MAX_FILES:
                    return out
    return out


def extract_definitions(text: str, lang: str) -> list[list[Any]]:
    rules = _DEF_RX.get(lang) or []
    found: list[list[Any]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if len(line) > 400:
            continue
        for kind, rx in rules:
            m = rx.match(line)
            if not m:
                continue
            name = m.group(1)
            if lang in ("c", "java") and name in _C_KEYWORDS:
                break
            found.append([name, kind, lineno, line.strip()[:160]])
            break
    return found


def build_index(root: Path | str, *, force: bool = False) -> dict[str, Any]:
    """Load the cached index and re-parse only files whose mtime or size changed."""
    root = Path(root).resolve()
    key = str(root).lower()
    if _process_halt():
        # The loop below does not run. Drop a hard link before either return. Do not read the file body or rewrite the cache.
        def drop_hard_links(idx: dict[str, Any]) -> dict[str, Any]:
            files = idx.get("files")
            if isinstance(files, dict):
                for rel in list(files):
                    try:
                        info = os.lstat(root / rel)
                    except OSError:
                        files.pop(rel, None)
                        continue
                    if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                        files.pop(rel, None)
            return idx

        cached = _MEM.get(key)
        if isinstance(cached, dict) and cached.get("version") == INDEX_VERSION:
            return drop_hard_links(cached)
        cache = _cache_file(root)
        if cache.is_file():
            loaded = None
            try:
                parsed_cache = json.loads(cache.read_text(encoding="utf-8"))
                if isinstance(parsed_cache, dict) and parsed_cache.get("version") == INDEX_VERSION:
                    loaded = parsed_cache
            except Exception:
                loaded = None
            if loaded is not None:
                loaded = drop_hard_links(loaded)
                _MEM[key] = loaded
                return loaded
        return {
            "version": INDEX_VERSION,
            "root": str(root),
            "files": {},
            "stats": {"files": 0, "parsed": 0, "secs": 0, "stopped": True},
        }
    lock = _LOCKS.setdefault(key, threading.Lock())
    with lock:
        t0 = time.time()
        idx = None if force else _MEM.get(key)
        cache = _cache_file(root)
        if idx is None and not force and cache.is_file():
            try:
                idx = json.loads(cache.read_text(encoding="utf-8"))
                if idx.get("version") != INDEX_VERSION:
                    idx = None
            except Exception:
                idx = None
        idx = idx or {"version": INDEX_VERSION, "root": str(root), "files": {}}
        files: dict[str, Any] = idx["files"]
        current = list_source_files(root)
        seen = set(current)
        parsed = 0
        dropped = False
        for rel in current:
            p = root / rel
            # os.lstat sees the extra name. Before the stamp short-circuit, so a cached line is dropped.
            try:
                info = os.lstat(p)
            except OSError:
                if rel in files:
                    dropped = True
                files.pop(rel, None)
                continue
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                if rel in files:
                    dropped = True
                files.pop(rel, None)
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            stamp = [int(st.st_mtime_ns // 1_000_000), st.st_size]
            entry = files.get(rel)
            if entry and entry.get("s") == stamp:
                continue
            if st.st_size > MAX_FILE_BYTES:
                files[rel] = {"s": stamp, "d": []}
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            files[rel] = {"s": stamp, "d": extract_definitions(text, _EXT_LANG[p.suffix.lower()])}
            parsed += 1
        for rel in [r for r in files if r not in seen]:
            if rel in files:
                dropped = True
            files.pop(rel, None)
        idx["stats"] = {"files": len(files), "parsed": parsed, "secs": round(time.time() - t0, 3)}
        _MEM[key] = idx
        if parsed or dropped or not cache.is_file():
            try:
                cache.parent.mkdir(parents=True, exist_ok=True)
                tmp = cache.with_suffix(".tmp")
                tmp.write_text(json.dumps(idx, separators=(",", ":")), encoding="utf-8")
                os.replace(tmp, cache)
            except OSError:
                pass
        return idx


def _path_rank(rel: str) -> int:
    low = rel.lower()
    if re.search(r"(^|/)(tests?|__tests__|spec)(/|$)|(^|/)test_[^/]*$|_test\.\w+$|\.test\.\w+$|\.spec\.\w+$", low):
        return 2
    if low.endswith((".md", ".rst", ".txt")) or low.startswith(("docs/", "doc/")):
        return 3
    return 1


def query_terms(query: str) -> dict[str, Any]:
    q = query or ""
    quoted = re.findall(r"`([^`]+)`|\"([^\"]+)\"|'([^']+)'", q)
    literals = [next(x for x in grp if x) for grp in quoted]
    idents = [t for t in re.findall(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*", q) if len(t) > 2]
    code_like = [t for t in idents if ("_" in t or re.search(r"[a-z][A-Z]", t) or "." in t)]
    words = [w.lower() for w in re.findall(r"[A-Za-z]{3,}", q) if w.lower() not in _STOP]
    return {"literals": literals, "idents": code_like, "words": words}


def _rg_refs(root: Path, needle: str, *, word: bool, regex: bool, cap: int) -> list[dict[str, Any]]:
    from tools.file_grep import grep_files, rg_path

    def _extra_link(rel: str) -> bool:
        # resolve() stays on a hard link. os.lstat sees the extra name; the body is not read.
        try:
            info = os.lstat((Path(root) / str(rel)).resolve())
        except OSError:
            return True
        return stat.S_ISREG(info.st_mode) and info.st_nlink > 1

    if _process_halt():
        return []
    rg = rg_path()
    if rg:
        try:
            flags = (["-w"] if word else []) + ([] if regex else ["-F"])
            proc = subprocess.run(
                [rg, "-n", "--no-heading", "--no-messages", *flags, "-M", "300", "--max-filesize", "2M",
                 *sum((["-g", f"!{d}/"] for d in sorted(_SKIP_DIRS)), []), "--", needle, "."],
                cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            out = []
            root_resolved = Path(root).resolve()
            for line in proc.stdout.splitlines():
                m = re.match(r"^(.*?):(\d+):(.*)$", line)
                if m:
                    rel = m.group(1).replace("\\", "/")
                    rel = rel[2:] if rel.startswith("./") else rel
                    # Windows rg may emit absolute paths even with cwd=root.
                    if os.path.isabs(rel) or (len(rel) > 1 and rel[1] == ":"):
                        try:
                            rel = str(Path(rel).resolve().relative_to(root_resolved)).replace("\\", "/")
                        except Exception:
                            pass
                    if not _extra_link(rel):
                        out.append({"path": rel, "line": int(m.group(2)), "snippet": m.group(3).strip()[:200]})
                if len(out) >= cap:
                    break
            return out
        except Exception:
            pass
    raw = grep_files(root, needle, max_results=cap, fixed_string=not regex, ignore_case=not word)
    out = []
    root_resolved = Path(root).resolve()
    for m in raw.get("matches") or []:
        try:
            rel = str(Path(m["path"]).resolve().relative_to(root_resolved)).replace("\\", "/")
        except Exception:
            # Windows short/long TEMP mismatch: resolve both, then basename fallback.
            try:
                hit = Path(str(m.get("path") or "")).resolve()
                rel = str(hit.relative_to(root_resolved)).replace("\\", "/")
            except Exception:
                raw_path = str(m.get("path") or "").replace("\\", "/")
                if raw_path.startswith("./"):
                    raw_path = raw_path[2:]
                prefix = str(root_resolved).replace("\\", "/").rstrip("/") + "/"
                if raw_path.lower().startswith(prefix.lower()):
                    rel = raw_path[len(prefix) :]
                else:
                    rel = Path(raw_path).name if raw_path else ""
        snip = str(m.get("snippet") or "")
        if word and not re.search(r"(?<![\w$])" + re.escape(needle) + r"(?![\w$])", snip):
            continue
        if _extra_link(rel):
            continue
        out.append({"path": rel, "line": m.get("line"), "snippet": snip[:200]})
    return out


def _fuzzy_defs(idx: dict[str, Any], words: list[str], cap: int) -> list[dict[str, Any]]:
    if not words:
        return []
    stems = {w[:5] for w in words}
    scored = []
    for rel, entry in idx["files"].items():
        path_tokens = {t[:5] for t in re.split(r"[/_.\-]", rel.lower()) if t}
        for name, kind, line, text in entry.get("d") or []:
            toks = {t[:5] for t in split_ident(name)}
            hit = len(stems & toks)
            if not hit:
                continue
            score = hit * 2 + 0.5 * len(stems & path_tokens) - 0.1 * max(0, len(toks) - hit)
            if kind in ("function", "method", "class"):
                score += 0.3
            scored.append((score, rel, line, name, kind, text))
    scored.sort(key=lambda s: (-s[0], _path_rank(s[1]), s[1], s[2]))
    return [
        {"path": rel, "line": line, "kind": f"definition ({kind})", "symbol": name, "snippet": text, "score": round(sc, 2)}
        for sc, rel, line, name, kind, text in scored[:cap]
    ]


def search_code(root: Path | str, query: str, *, max_results: int = 40, regex: Optional[bool] = None) -> dict[str, Any]:
    """Ranked, de-duplicated hits for a natural-language or symbol query, plus a short answer."""
    t0 = time.time()
    root = Path(root).resolve()
    if not root.is_dir():
        return {"ok": False, "error": "workspace is not a folder", "results": []}
    idx = build_index(root)
    terms = query_terms(query)
    want_refs = bool(re.search(r"\b(call(er|ers|s|ed)?|use[sd]?|usages?|references?|read|written|import(ed|s)?)\b", query, re.I))
    results: list[dict[str, Any]] = []
    phrase_lits = [lit for lit in terms["literals"] if not re.fullmatch(r"[\w$.]+", lit)]
    # Identifiers that only appear inside a quoted pattern (os, environ, get) are not symbols to look up.
    idents = [i for i in terms["idents"] if not any(i in lit for lit in phrase_lits)]
    symbols = list(dict.fromkeys(idents + [lit for lit in terms["literals"] if re.fullmatch(r"[\w$.]+", lit) and lit not in phrase_lits]))
    by_name: dict[str, list[tuple[str, list[Any]]]] = {}
    for rel, entry in idx["files"].items():
        for d in entry.get("d") or []:
            by_name.setdefault(d[0], []).append((rel, d))
    defined: list[str] = []
    for sym in symbols:
        leaf = sym.split(".")[-1]
        for rel, (name, kind, line, text) in by_name.get(leaf, []):
            results.append({"path": rel, "line": line, "kind": f"definition ({kind})", "symbol": name, "snippet": text, "score": 10 - _path_rank(rel)})
            defined.append(leaf)
    # Literal / regex patterns (e.g. os.environ.get("PROMETHEUS_...")).
    for lit in terms["literals"]:
        if re.fullmatch(r"[\w$]+", lit):
            continue
        is_rx = bool(regex) if regex is not None else bool(re.search(r"\\[wdsbWDSB.()\[\]]|\.\*|\.\+|\[[^\]]+\]|\|", lit))
        needle = lit.replace("...", "") if "..." in lit else lit
        for hit in _rg_refs(root, needle, word=False, regex=is_rx, cap=500):
            results.append({**hit, "kind": "match", "score": 5 - _path_rank(hit["path"])})
    # References for named symbols.
    for sym in list(dict.fromkeys(defined or symbols))[:3]:
        leaf = sym.split(".")[-1]
        for hit in _rg_refs(root, leaf, word=True, regex=False, cap=400):
            snip = hit["snippet"]
            if re.match(r"\s*(?:async\s+)?(?:def|class|function|fn|func)\s+" + re.escape(leaf) + r"\b", snip):
                continue
            call = bool(re.search(re.escape(leaf) + r"\s*\(", snip))
            imp = bool(re.match(r"\s*(from\s+\S+\s+)?import\b", snip))
            kind = "import" if imp else ("call" if call else "reference")
            score = (4 if call else 2 if imp else 3) - _path_rank(hit["path"])
            results.append({**hit, "kind": kind, "symbol": leaf, "score": score})
    if not defined and not terms["literals"]:
        results.extend(_fuzzy_defs(idx, terms["words"] + [w for i in idents for w in split_ident(i)], 15))
    seen: set[tuple[str, int]] = set()
    ranked: list[dict[str, Any]] = []
    for r in sorted(results, key=lambda r: (-float(r.get("score") or 0), _path_rank(r["path"]), r["path"], r.get("line") or 0)):
        k = (r["path"], int(r.get("line") or 0))
        if k in seen:
            continue
        seen.add(k)
        ranked.append(r)
    total = len(ranked)
    ranked = ranked[: max(1, max_results)]
    answer = _synthesise(query, ranked, total, want_refs)
    return {
        "ok": True,
        "engine": "index+ripgrep" if _have_rg() else "index+python",
        "answer": answer,
        "results": [{k: v for k, v in r.items() if k != "score"} for r in ranked],
        "total": total,
        "truncated": total > len(ranked),
        "index": idx.get("stats"),
        "secs": round(time.time() - t0, 3),
    }


def _have_rg() -> bool:
    try:
        from tools.file_grep import rg_path

        return bool(rg_path())
    except Exception:
        return False


def _synthesise(query: str, ranked: list[dict[str, Any]], total: int, want_refs: bool) -> str:
    if not ranked:
        return f"No match for {query.strip()[:120]!r} in this workspace."
    defs = [r for r in ranked if str(r.get("kind", "")).startswith("definition")]
    calls = [r for r in ranked if r.get("kind") in ("call", "reference", "import")]
    matches = [r for r in ranked if r.get("kind") == "match"]
    lines: list[str] = []
    if defs:
        top = defs[0]
        lines.append(f"Defined at {top['path']}:{top['line']} ({top.get('symbol')}, {top['kind'][12:-1]}).")
        if len(defs) > 1:
            lines.append("Other definitions: " + ", ".join(f"{d['path']}:{d['line']} {d.get('symbol')}" for d in defs[1:6]) + ".")
    if calls:
        src = [c for c in calls if _path_rank(c["path"]) == 1]
        tst = [c for c in calls if _path_rank(c["path"]) == 2]
        lines.append(f"{len(src)} reference(s) in source, {len(tst)} in tests, {len(calls) - len(src) - len(tst)} in docs.")
        lines.extend(f"- {c['path']}:{c['line']} [{c['kind']}] {c['snippet'][:100]}" for c in (src + tst)[:12])
    if matches:
        lines.append(f"{len(matches)} match(es) across {len({m['path'] for m in matches})} file(s).")
        lines.extend(f"- {m['path']}:{m['line']} {m['snippet'][:100]}" for m in matches[:12])
    if total > len(ranked):
        lines.append(f"({total - len(ranked)} more not shown.)")
    return "\n".join(lines)


def build_workspace_graph(
    root: Path | str,
    *,
    persist_to_ontology: bool = False,
) -> dict[str, Any]:
    """Build or reuse structural AST import, test-coverage, and decision governance edges."""
    from ontology.workspace_graph import build_workspace_graph as _build_ws_graph

    return _build_ws_graph(root, persist_to_ontology=persist_to_ontology)


def impact_subgraph(
    root: Path | str,
    files: list[str] | tuple[str, ...],
    *,
    hops: int = 1,
) -> dict[str, Any]:
    """Return importers, dependencies, covering tests, and governing decisions for ``files``."""
    from ontology.workspace_graph import impact_subgraph as _impact_subgraph

    return _impact_subgraph(root, files, hops=hops)
