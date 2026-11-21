"""Workspace search that returns evidence references, not file bodies."""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Optional

SNIPPET_CAP = 300
HIT_CAP = 20
_SKIP_PARTS = frozenset({".git", "node_modules", ".prometheus"})


def _hit_cap(max_hits: int) -> int:
    try:
        requested = int(max_hits)
    except (TypeError, ValueError):
        requested = HIT_CAP
    if requested < 1:
        requested = 1
    return min(HIT_CAP, requested)


def search_evidence(
    root: str | Path | None,
    query: str,
    *,
    path: str | None = None,
    max_hits: int = HIT_CAP,
    buffers: list[dict] | None = None,
) -> list[dict]:
    """Hits under `root`. Each hit is a relative path, file hash, line span, and short snippet.

    A dirty editor buffer is the text for that path. A truncated buffer still
    keeps the disk hit for the same path.
    """
    text = (query or "").strip()
    if not text:
        return []
    base = _workspace(root)
    if base is None:
        return []
    rel_filter = None
    if path:
        rel_filter = _relative(base, path)
        if rel_filter is None:
            _note(text, [])
            return []
    cap = _hit_cap(max_hits)
    hits = _merge_buffers([text], _grep(base, text, rel_filter, cap), buffers, cap)
    _note(text, hits)
    return hits


_SYMBOL = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]{3,}\b")


def evidence_for_message(
    root: str | Path | None,
    message: str,
    *,
    max_hits: int = HIT_CAP,
    buffers: list[dict] | None = None,
) -> list[dict]:
    """Evidence for filenames and symbols named in a coding message.

    The capped editor buffer is not the only source. Other files are read from disk.
    """
    from tools.coding_harness import mention_tokens

    tokens = mention_tokens(message or "")
    symbols = _symbols(message or "")
    if not tokens and not symbols:
        return []
    base = _workspace(root)
    if base is None:
        return []
    from tools.coding_harness import _walk

    files = _walk(base)
    hits: list[dict] = []
    seen: set[tuple[str, int, int, str]] = set()
    hashes: dict[str, str] = {}
    cap = _hit_cap(max_hits)
    queries: list[str] = []
    for token in tokens:
        if _escapes(token):
            continue
        matched = _files_named(files, token)
        needle = _needle(token)
        grepped = _grep(base, needle, None, cap, hashes) if len(needle) >= 3 else []
        if needle:
            queries.append(needle)
        by_path: dict[str, list[dict]] = {}
        for hit in grepped:
            by_path.setdefault(hit["path"], []).append(hit)
        ordered = list(matched)
        for hit in grepped:
            if hit["path"] not in ordered:
                ordered.append(hit["path"])
        for rel in ordered:
            rows = by_path.get(rel)
            if not rows:
                head = _at_line(base, rel, 1, 1, hashes)
                rows = [head] if head else []
            for row in rows:
                _add_hit(hits, seen, row, cap)
                if len(hits) >= cap:
                    merged = _merge_buffers(queries, hits, buffers, cap)
                    _note(message or "", merged)
                    return merged
    for symbol in symbols:
        if symbol in queries:
            continue
        queries.append(symbol)
        for row in _grep(base, symbol, None, cap, hashes):
            _add_hit(hits, seen, row, cap)
            if len(hits) >= cap:
                break
    merged = _merge_buffers(queries, hits, buffers, cap)
    _note(message or "", merged)
    return merged


def omit_snapshot_file_body(snapshot: str, rel_path: str) -> str:
    """Drop one file's excerpt. The editor buffer is already the hint for that path."""
    rel = str(rel_path or "").replace("\\", "/").lstrip("/")
    text = snapshot or ""
    if not rel or "## File excerpts" not in text:
        return text
    head, marker, rest = text.partition("## File excerpts")
    parts = re.split(r"(?=^### )", rest, flags=re.M)
    kept: list[str] = []
    for part in parts:
        if part.startswith("### "):
            heading = part.splitlines()[0]
            found = re.search(r"`([^`]+)`", heading)
            inner = (found.group(1) if found else heading).replace("\\", "/")
            if inner == rel or inner.endswith("/" + rel):
                continue
        kept.append(part)
    return head + marker + "".join(kept)


def _symbols(message: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in _SYMBOL.finditer(message or ""):
        token = match.group(0)
        key = token.casefold()
        if key in seen:
            continue
        seen.add(key)
        found.append(token)
    return found


def _add_hit(hits: list[dict], seen: set[tuple[str, int, int, str]], row: dict, cap: int) -> None:
    if len(hits) >= cap:
        return
    key = (
        str(row.get("path") or ""),
        int(row.get("line_start") or 0),
        int(row.get("line_end") or 0),
        str(row.get("source") or "disk"),
    )
    if key in seen:
        return
    seen.add(key)
    hits.append(row)


def _buffer_path(spec: dict) -> str:
    return str(spec.get("path") or "").replace("\\", "/").lstrip("./")


def _merge_buffers(
    queries: list[str],
    hits: list[dict],
    buffers: list[dict] | None,
    cap: int,
) -> list[dict]:
    """Dirty buffers replace disk hits for that path. A truncated buffer keeps both."""
    specs = {_buffer_path(spec): spec for spec in buffers or [] if _buffer_path(spec)}
    if not specs:
        return _dedupe(hits)[:cap]
    kept: list[dict] = []
    for hit in hits:
        spec = specs.get(str(hit.get("path") or ""))
        if spec and spec.get("dirty") and not spec.get("truncated"):
            continue
        kept.append(hit)
    for path, spec in specs.items():
        if not spec.get("dirty"):
            continue
        text = spec.get("text")
        if not isinstance(text, str):
            text = ""
        kept.append(
            {
                "path": path,
                "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "line_start": 1,
                "line_end": 1,
                "snippet": text[:SNIPPET_CAP],
                "source": "buffer",
                "truncated": bool(spec.get("truncated")),
            }
        )
        if spec.get("truncated"):
            continue
        for row in _hits_in_text(path, text, queries):
            kept.append(row)
    return _dedupe(kept)[:cap]


def _hits_in_text(path: str, text: str, queries: list[str]) -> list[dict]:
    rows: list[dict] = []
    lines = text.splitlines()
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    for query in queries:
        needle = (query or "").strip()
        if len(needle) < 3:
            continue
        for number, line in enumerate(lines, start=1):
            if needle not in line:
                continue
            snippet = line
            if len(snippet) > SNIPPET_CAP:
                snippet = snippet[:SNIPPET_CAP]
            rows.append(
                {
                    "path": path,
                    "sha256": digest,
                    "line_start": number,
                    "line_end": number,
                    "snippet": snippet,
                    "source": "buffer",
                }
            )
            break
    return rows


def _dedupe(hits: list[dict]) -> list[dict]:
    seen: set[tuple[str, int, int]] = set()
    out: list[dict] = []
    for hit in hits:
        key = (
            str(hit.get("path") or ""),
            int(hit.get("line_start") or 0),
            int(hit.get("line_end") or 0),
            str(hit.get("source") or "disk"),
        )
        if key in seen:
            continue
        seen.add(key)
        out.append(hit)
    return out


def _note(query: str, hits: list[dict]) -> None:
    try:
        from coding_v2.orchestrator import note_search

        note_search(query, len(hits))
    except Exception:
        return


def _workspace(root: str | Path | None) -> Optional[Path]:
    try:
        base = Path(root or "").expanduser().resolve()
    except OSError:
        return None
    if not base.is_dir():
        return None
    return base


def _escapes(raw: str) -> bool:
    """A relative path that climbs out of the workspace. Absolute paths are checked by containment."""
    text = str(raw or "").replace("\\", "/")
    if not text:
        return False
    parts = [part for part in text.split("/") if part and part != "."]
    return ".." in parts or ".." in Path(text).parts


def _relative(root: Path, raw: str) -> Optional[str]:
    text = str(raw or "").strip()
    if not text or _escapes(text):
        return None
    candidate = Path(text)
    try:
        if candidate.is_absolute():
            resolved = candidate.resolve()
        else:
            resolved = (root / candidate).resolve()
        rel = resolved.relative_to(root.resolve())
    except (OSError, ValueError):
        return None
    if any(part == ".." for part in rel.parts):
        return None
    posix = rel.as_posix()
    if not posix or posix == ".":
        return None
    if any(part in _SKIP_PARTS for part in posix.split("/")):
        return None
    return posix


def _files_named(files: list[str], token: str) -> list[str]:
    folded = token.replace("\\", "/").lstrip("./").casefold()
    base = folded.split("/")[-1]
    found: list[str] = []
    for rel in files:
        name = rel.casefold()
        if name == folded or name.split("/")[-1] == base:
            if any(part in _SKIP_PARTS for part in rel.split("/")):
                continue
            found.append(rel)
    return found


def _needle(token: str) -> str:
    name = token.replace("\\", "/").split("/")[-1]
    if "." in name:
        return Path(name).stem
    return name


def _sorted_files(root: Path) -> list[str]:
    """Relative paths in sorted order. The walk does not follow a link out of root."""
    from tools.workspace_io import linked_dir

    found: list[str] = []
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        entries.sort(key=lambda entry: entry.name)
        children: list[str] = []
        for entry in entries:
            name = entry.name
            if name in _SKIP_PARTS:
                continue
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if linked_dir(entry.path):
                        continue
                    children.append(entry.path)
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
            except OSError:
                continue
            rel = _relative(root, entry.path)
            if rel is None:
                continue
            found.append(rel)
        for child in reversed(children):
            stack.append(Path(child))
    found.sort()
    return found


def _matching_line(path: Path, needle: str) -> int | None:
    try:
        with path.open("rb") as handle:
            for number, raw in enumerate(handle, start=1):
                if b"\x00" in raw:
                    return None
                if needle in raw.decode("utf-8", errors="replace"):
                    return number
    except OSError:
        return None
    return None


def _grep(
    root: Path,
    query: str,
    rel_filter: str | None,
    max_hits: int,
    hashes: dict[str, str] | None = None,
) -> list[dict]:
    text = (query or "").strip()
    if not text or _escapes(text):
        return []
    cache = hashes if hashes is not None else {}
    hits: list[dict] = []
    try:
        files = _sorted_files(root)
    except Exception:
        return []
    for rel in files:
        if rel_filter and rel != rel_filter and not rel.startswith(rel_filter + "/"):
            continue
        line = _matching_line(root / rel, text)
        if line is None:
            continue
        row = _at_line(root, rel, line, line, cache)
        if row is None:
            continue
        hits.append(row)
        if len(hits) >= max_hits:
            break
    return hits


def _at_line(root: Path, rel: str, start: int, end: int, hashes: dict[str, str]) -> Optional[dict]:
    safe = _relative(root, rel)
    if safe is None:
        return None
    try:
        target = (root / safe).resolve()
        target.relative_to(root.resolve())
    except (OSError, ValueError):
        return None
    if not target.is_file():
        return None
    try:
        if target.is_symlink():
            return None
    except OSError:
        return None
    if safe not in hashes:
        hashes[safe] = _hash_file(target)
    if not hashes[safe]:
        return None
    return {
        "path": safe,
        "sha256": hashes[safe],
        "line_start": int(start),
        "line_end": int(end),
        "snippet": _snippet(target, start, end),
    }


def _prefix(path: Path) -> bytes | None:
    """The snippet budget only. The hash reads the rest of the file separately."""
    try:
        with path.open("rb") as handle:
            return handle.read(SNIPPET_CAP)
    except OSError:
        return None


def _hash_file(path: Path) -> str:
    """SHA-256 of the full file. Chunks stay in the hasher; the hit does not."""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def _snippet(path: Path, start: int, end: int) -> str:
    """The matching lines, capped. The rest of the file is not returned."""
    lines: list[str] = []
    try:
        with path.open("rb") as handle:
            for number, raw in enumerate(handle, start=1):
                if number < start:
                    continue
                if number > end:
                    break
                lines.append(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
                if sum(len(line) + 1 for line in lines) >= SNIPPET_CAP:
                    break
    except OSError:
        return ""
    text = "\n".join(lines)
    if len(text) > SNIPPET_CAP:
        text = text[:SNIPPET_CAP]
    return text
