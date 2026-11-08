"""Fingerprint build inputs so a later run can skip unchanged work.

The hash is the path, size, and mtime of each input. A shop build does the
same thing: if those bytes did not change, the previous output is still valid.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

_SKIP = {"__pycache__", "dist", "build", ".venv", "venv", "tests", "benchmarks", ".git"}


def _files(kind: str, root: Path, extra: str) -> list[Path]:
    backend = root / "backend"
    if kind == "poetry":
        return [backend / "pyproject.toml", backend / "poetry.lock"]
    if kind == "npm":
        return [root / extra]
    if kind != "sidecar":
        raise SystemExit(f"unknown stamp kind: {kind}")
    found = [
        backend / "pyproject.toml",
        backend / "poetry.lock",
        backend / "prometheus-backend.spec",
        backend / "prometheus-backend.version.txt",
        root / "src-tauri" / "icons" / "icon.ico",
        root / "src-tauri" / "icons" / "icon.icns",
    ]
    backend_s = str(backend)
    if backend_s not in sys.path:
        sys.path.insert(0, backend_s)
    from tools.workspace_io import walk_tree

    for dirpath, dirnames, filenames in walk_tree(backend):
        dirnames[:] = [name for name in dirnames if name not in _SKIP]
        if any(part in _SKIP for part in Path(dirpath).parts):
            continue
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix.lower() in {".py", ".yaml", ".yml"}:
                found.append(path)
    return found


def main() -> None:
    kind = sys.argv[1]
    root = Path(sys.argv[2])
    extra = sys.argv[3] if len(sys.argv) > 3 else ""
    digest = hashlib.sha256()
    seen: set[Path] = set()
    for path in _files(kind, root, extra):
        if not path.is_file():
            continue
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        stat = resolved.stat()
        digest.update(f"{resolved}|{stat.st_size}|{stat.st_mtime_ns}\n".encode())
    sys.stdout.write(digest.hexdigest())


if __name__ == "__main__":
    main()
