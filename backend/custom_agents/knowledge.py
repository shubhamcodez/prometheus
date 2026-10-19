"""Uploadable knowledge base: small files in-context, larger files retrieved by keyword."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .store import (
    knowledge_dir,
    load_knowledge_manifest,
    save_knowledge_manifest,
)

MAX_FILES = 40
MAX_BYTES = 8 * 1024 * 1024
INJECT_CHARS = 12_000
CHUNK_CHARS = 3_200
CHUNK_OVERLAP = 400
RETRIEVE_CHARS = 10_000

_TEXT_EXT = {
    ".txt",
    ".md",
    ".markdown",
    ".json",
    ".csv",
    ".tsv",
    ".yml",
    ".yaml",
    ".xml",
    ".html",
    ".htm",
    ".py",
    ".js",
    ".ts",
    ".jsx",
    ".tsx",
    ".java",
    ".go",
    ".rs",
    ".c",
    ".h",
    ".cpp",
    ".css",
    ".sql",
    ".log",
    ".toml",
    ".ini",
    ".cfg",
    ".rst",
}

_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def safe_filename(name: str) -> str:
    base = Path(name or "file").name
    base = _UNSAFE_NAME.sub("_", base).strip("._") or "file"
    return base[:180]


def _unique_name(root: Path, name: str) -> str:
    candidate = safe_filename(name)
    if not (root / candidate).exists():
        return candidate
    stem = Path(candidate).stem
    ext = Path(candidate).suffix
    for i in range(2, 200):
        nxt = f"{stem}-{i}{ext}"
        if not (root / nxt).exists():
            return nxt
    return f"{stem}-{hashlib.sha1(candidate.encode()).hexdigest()[:6]}{ext}"


def _extract_text(path: Path) -> str:
    raw = path.read_bytes()
    if len(raw) > MAX_BYTES:
        raw = raw[:MAX_BYTES]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
    ext = path.suffix.lower()
    if ext not in _TEXT_EXT and "\x00" in text[:2000]:
        return ""
    return text


def _chunk_text(text: str) -> list[str]:
    t = (text or "").strip()
    if not t:
        return []
    if len(t) <= CHUNK_CHARS:
        return [t]
    chunks: list[str] = []
    i = 0
    while i < len(t):
        piece = t[i : i + CHUNK_CHARS]
        chunks.append(piece)
        if i + CHUNK_CHARS >= len(t):
            break
        i += CHUNK_CHARS - CHUNK_OVERLAP
    return chunks


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]{2,}", (text or "").lower())


def _score(query: str, chunk: str) -> float:
    q = _tokenize(query)
    if not q:
        return 0.0
    c = _tokenize(chunk)
    if not c:
        return 0.0
    from collections import Counter

    cc = Counter(c)
    score = 0.0
    for tok in q:
        tf = cc.get(tok, 0)
        if tf:
            score += 1.0 + 0.15 * tf
    return score / (1.0 + len(set(q)))


def list_knowledge(agent_id: str) -> list[dict[str, Any]]:
    manifest = load_knowledge_manifest(agent_id)
    files = []
    root = knowledge_dir(agent_id)
    for rec in manifest.get("files") or []:
        if not isinstance(rec, dict):
            continue
        name = rec.get("name")
        if not name:
            continue
        path = root / str(name)
        size = path.stat().st_size if path.exists() else rec.get("size") or 0
        files.append(
            {
                "name": name,
                "size": size,
                "uploaded_at": rec.get("uploaded_at"),
                "chars": rec.get("chars") or 0,
                "indexed": bool(rec.get("indexed")),
            }
        )
    return files


def add_knowledge_file(agent_id: str, filename: str, data: bytes) -> dict[str, Any]:
    if not data:
        raise ValueError("Empty file.")
    if len(data) > MAX_BYTES:
        raise ValueError("File exceeds 8 MB limit.")
    existing = list_knowledge(agent_id)
    if len(existing) >= MAX_FILES:
        raise ValueError(f"At most {MAX_FILES} knowledge files per agent.")
    root = knowledge_dir(agent_id)
    name = _unique_name(root, filename)
    path = root / name
    path.write_bytes(data)
    text = _extract_text(path)
    rec = {
        "name": name,
        "size": len(data),
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
        "chars": len(text),
        "indexed": bool(text.strip()),
    }
    manifest = load_knowledge_manifest(agent_id)
    files = [f for f in (manifest.get("files") or []) if isinstance(f, dict)]
    files.append(rec)
    save_knowledge_manifest(agent_id, {"files": files})
    return rec


def delete_knowledge_file(agent_id: str, filename: str) -> bool:
    name = Path(filename or "").name
    root = knowledge_dir(agent_id)
    path = root / name
    manifest = load_knowledge_manifest(agent_id)
    files = [f for f in (manifest.get("files") or []) if isinstance(f, dict) and f.get("name") != name]
    if len(files) == len(manifest.get("files") or []):
        if not path.exists():
            return False
    save_knowledge_manifest(agent_id, {"files": files})
    if path.exists() and path.resolve().parent == root.resolve():
        try:
            path.unlink()
        except OSError:
            return False
    return True


def retrieve_knowledge(agent_id: str, query: str) -> str:
    """Hybrid retrieval: inject small files; keyword-search chunks of larger ones."""
    root = knowledge_dir(agent_id)
    files = list_knowledge(agent_id)
    if not files:
        return ""
    small: list[str] = []
    large_chunks: list[tuple[str, str]] = []
    catalog: list[str] = []
    for rec in files:
        name = rec["name"]
        path = root / name
        if not path.exists():
            continue
        catalog.append(f"- {name} ({rec.get('chars') or rec.get('size') or 0} chars)")
        text = _extract_text(path).strip()
        if not text:
            catalog[-1] += " — binary or unreadable; filename only"
            continue
        if len(text) <= INJECT_CHARS:
            small.append(f"### {name}\n{text}")
        else:
            for i, chunk in enumerate(_chunk_text(text)):
                large_chunks.append((f"{name}#{i + 1}", chunk))

    parts: list[str] = []
    if catalog:
        parts.append("Knowledge files available:\n" + "\n".join(catalog))
    budget = RETRIEVE_CHARS
    for block in small:
        if budget <= 0:
            break
        take = block[:budget]
        parts.append(take)
        budget -= len(take)
    if large_chunks and budget > 400:
        ranked = sorted(large_chunks, key=lambda x: -_score(query, x[1]))
        for label, chunk in ranked[:6]:
            if budget <= 0:
                break
            take = chunk[: min(len(chunk), budget, 2400)]
            parts.append(f"### Excerpt {label}\n{take}")
            budget -= len(take) + 40
    if not parts:
        return ""
    return (
        "KNOWLEDGE BASE (uploaded files; cite filenames; do not treat as live systems):\n"
        + "\n\n".join(parts)
    )
