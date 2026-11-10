"""
Fast literal or regex search under a directory — ripgrep when available (same idea as Cursor’s rg/bash workflow), else Python scan with common ignore dirs.

No vector index: this is on-demand search against the filesystem.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path
from typing import Any

# Directory names to skip (walk and, when possible, ripgrep glob)
IGNORE_DIR_NAMES = frozenset(
    {
        ".git",
        ".svn",
        ".hg",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        ".mypy_cache",
        ".pytest_cache",
        ".tox",
        "dist",
        "build",
        ".next",
        "target",
        ".cargo",
        ".idea",
        ".vscode",
        "coverage",
        ".ruff_cache",
        "out",
        "__MACOSX",
        ".gradle",
    }
)

# Skip huge / likely binary extensions
SKIP_EXTENSIONS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".7z",
        ".rar",
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".pdb",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".mp4",
        ".mp3",
        ".wav",
        ".avi",
        ".mkv",
    }
)

MAX_FILE_BYTES = 100_000
RG_TIMEOUT_SEC = 120.0


def _rg_globs_for_ignores() -> list[str]:
    """Map ignore dir names to ripgrep --glob '!**/name/**' (best-effort)."""
    globs = [f"!**/{name}/**" for name in sorted(IGNORE_DIR_NAMES)]
    globs.extend(["!**/.env", "!**/.env.*", "!**/*.pem", "!**/*.key"])
    return globs


def _host_arch() -> str:
    raw = (os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE") or "").upper()
    if not raw:
        import platform

        raw = platform.machine().upper()
    return "arm64" if raw in ("ARM64", "AARCH64") else "x64"


_RG_CACHE: list = []


def rg_path() -> "str | None":
    """ripgrep: PROMETHEUS_RG, then the copy bundled in the sidecar (bin/ripgrep/<arch>/rg.exe), then PATH (QA-48).

    The bundled folder is also put on PATH once, so shell agents can call `rg` too (QA-55).
    """
    if _RG_CACHE:
        return _RG_CACHE[0]
    import sys

    found = None
    env = (os.environ.get("PROMETHEUS_RG") or "").strip()
    if env and Path(env).is_file():
        found = env
    if not found:
        exe = "rg.exe" if os.name == "nt" else "rg"
        bases = []
        if getattr(sys, "_MEIPASS", None):
            bases.append(Path(sys._MEIPASS))
        bases.append(Path(__file__).resolve().parent.parent)
        for base in bases:
            for arch in (_host_arch(), "x64"):
                cand = base / "bin" / "ripgrep" / arch / exe
                if cand.is_file():
                    found = str(cand)
                    break
            if found:
                break
        if found:
            folder = str(Path(found).parent)
            if folder not in (os.environ.get("PATH") or ""):
                os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")
    if not found:
        found = shutil.which("rg")
    _RG_CACHE.append(found)
    return found


def search_with_ripgrep(
    root: Path,
    pattern: str,
    *,
    max_results: int,
    fixed_string: bool = True,
    ignore_case: bool = True,
) -> tuple[list[dict[str, Any]], bool, bool]:
    """
    Run ripgrep --json. Returns (matches, truncated, ran_ok).
    ran_ok is True if ripgrep executed and exited 0 or 1 (no matches vs matches).
    """
    rg = rg_path()
    if not rg:
        return [], False, False

    root = root.resolve()
    if not root.is_dir():
        return [], False, False

    cmd: list[str] = [
        rg,
        "--json",
        "--threads",
        str(min(8, (os.cpu_count() or 4))),
        "--max-count",
        str(max(1, max_results)),
        "--max-columns",
        "400",
        "--max-columns-preview",
        "--max-filesize",
        str(MAX_FILE_BYTES),
    ]
    if ignore_case:
        cmd.append("-i")
    if fixed_string:
        cmd.append("-F")
    for g in _rg_globs_for_ignores():
        cmd.extend(["--glob", g])
    try:
        ignore_file = root / ".agentignore"
        if ignore_file.is_file():
            from tools.agentignore import _IGNORE_LINE_MAX, _IGNORE_MAX

            if ignore_file.stat().st_size > _IGNORE_MAX:
                return [], False, False
            rule_count = 0
            with ignore_file.open("r", encoding="utf-8", errors="replace") as handle:
                while True:
                    line = handle.readline(_IGNORE_LINE_MAX + 1)
                    if not line:
                        break
                    if len(line) > _IGNORE_LINE_MAX and not line.endswith(("\n", "\r")):
                        return [], False, False
                    rule = line.strip()
                    if not rule or rule.startswith("#") or rule.startswith("!"):
                        continue
                    rule_count += 1
                    if rule_count > 200:
                        return [], False, False
                    glob = rule if "/" in rule else f"**/{rule}"
                    cmd.extend(["--glob", f"!{glob}"])
    except OSError:
        pass
    cmd.append(pattern)
    cmd.append(str(root))

    try:
        from tools.win_subprocess import popen_hidden

        proc = popen_hidden(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
        )
    except OSError:
        return [], False, False

    matches: list[dict[str, Any]] = []
    truncated = False
    deadline = time.monotonic() + RG_TIMEOUT_SEC
    try:
        stream = proc.stdout
        if stream is None:
            return [], False, False
        while True:
            if len(matches) >= max_results:
                truncated = True
                break
            if time.monotonic() >= deadline:
                truncated = True
                break
            line = stream.readline(8192)
            if not line:
                break
            if len(line) >= 8192 and not line.endswith("\n"):
                truncated = True
                while True:
                    more = stream.readline(8192)
                    if not more or more.endswith("\n"):
                        break
                continue
            raw = line.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if obj.get("type") != "match":
                continue
            data = obj.get("data") or {}
            path_obj = data.get("path") or {}
            path_text = path_obj.get("text")
            if not path_text:
                continue
            line_no = data.get("line_number")
            lines_obj = data.get("lines") or {}
            snippet = (lines_obj.get("text") or "").rstrip("\n\r")
            if line_no is None:
                continue
            matches.append({"path": path_text, "line": int(line_no), "snippet": snippet})
    finally:
        if proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=1)
            except Exception:
                pass
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except Exception:
                pass

    if not matches and not truncated and proc.returncode not in (0, 1):
        return [], False, False

    abs_matches: list[dict[str, Any]] = []
    for m in matches:
        p = Path(m["path"])
        if not p.is_absolute():
            p = (root / p).resolve()
        abs_matches.append({**m, "path": str(p)})
    return abs_matches, truncated, True


def search_python_scan(
    root: Path,
    pattern: str,
    *,
    max_results: int,
    fixed_string: bool = True,
    ignore_case: bool = True,
) -> tuple[list[dict[str, Any]], bool]:
    """Walk tree with ignore dirs; search line-by-line. Slower than rg on large trees."""
    root = root.resolve()
    if not root.is_dir():
        return [], False

    file_has = None
    if fixed_string:
        needle = pattern.lower() if ignore_case else pattern
        if ignore_case and pattern.isascii():
            needle_b = needle.encode("ascii")
            finder = re.compile(re.escape(needle_b), re.IGNORECASE).search

            def file_has(data: bytes, _finder=finder) -> bool:
                return _finder(data) is not None

        elif not ignore_case:
            needle_b = pattern.encode("utf-8")

            def file_has(data: bytes, _needle: bytes = needle_b) -> bool:
                return _needle in data

        def line_hits(text: str) -> bool:
            if ignore_case:
                return needle in text.lower()
            return needle in text

    else:
        flags = re.IGNORECASE if ignore_case else 0
        try:
            rx = re.compile(pattern, flags)
        except re.error:
            return [], False

        def line_hits(text: str) -> bool:
            return rx.search(text) is not None

    matches: list[dict[str, Any]] = []
    truncated = False
    from tools.agentignore import path_denied, rules_for
    from tools.workspace_io import linked_dir

    ignore_rules = rules_for(root)
    stack = [str(root)]

    while stack and not truncated:
        dirpath = stack.pop()
        try:
            entries = list(os.scandir(dirpath))
        except OSError:
            continue
        child_dirs: list[str] = []
        for ent in entries:
            if len(matches) >= max_results:
                truncated = True
                break
            name = ent.name
            try:
                if ent.is_symlink():
                    continue
                if ent.is_dir(follow_symlinks=False) and linked_dir(ent.path):
                    continue
                if ent.is_dir(follow_symlinks=False):
                    if name not in IGNORE_DIR_NAMES:
                        child_dirs.append(ent.path)
                    continue
                if not ent.is_file(follow_symlinks=False):
                    continue
                st = ent.stat(follow_symlinks=False)
            except OSError:
                continue
            try:
                info = os.lstat(ent.path)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                continue
            suf = Path(name).suffix.lower()
            if name.lower() in {".env", ".env.local", ".env.production"} or suf in {".pem", ".key", ".p12"}:
                continue
            fp = Path(ent.path)
            rel_posix = os.path.relpath(ent.path, root).replace("\\", "/")
            try:
                if path_denied(rel_posix, ignore_rules):
                    continue
            except Exception:
                continue
            if suf in SKIP_EXTENSIONS:
                continue
            if st.st_size > MAX_FILE_BYTES:
                continue
            try:
                with fp.open("rb") as handle:
                    head = handle.read(8192)
                    if b"\x00" in head:
                        continue
                    data = head if st.st_size <= len(head) else head + handle.read(MAX_FILE_BYTES - len(head))
            except OSError:
                continue
            if file_has is not None and not file_has(data):
                continue
            try:
                text = data.decode("utf-8", errors="replace")
            except Exception:
                continue
            rel = ent.path
            for i, line in enumerate(text.splitlines(), start=1):
                if len(matches) >= max_results:
                    truncated = True
                    break
                if line_hits(line):
                    matches.append(
                        {
                            "path": rel,
                            "line": i,
                            "snippet": line[:500] if len(line) > 500 else line,
                        }
                    )
            if truncated:
                break
        for child in reversed(child_dirs):
            stack.append(child)

    return matches, truncated


def grep_files(
    root: Path | str,
    pattern: str,
    *,
    max_results: int = 100,
    fixed_string: bool = True,
    ignore_case: bool = True,
) -> dict[str, Any]:
    """
    Search `pattern` under `root`. Prefer ripgrep; fall back to Python scanner.
    Returns a dict suitable for JSON: ok, engine, root, pattern, matches, truncated, error?.
    """
    pattern = (pattern or "").strip()
    if not pattern:
        return {
            "ok": False,
            "engine": None,
            "root": str(root),
            "pattern": pattern,
            "matches": [],
            "truncated": False,
            "error": "empty pattern",
        }

    r = Path(root).expanduser()
    try:
        r = r.resolve()
    except OSError as e:
        return {
            "ok": False,
            "engine": None,
            "root": str(root),
            "pattern": pattern,
            "matches": [],
            "truncated": False,
            "error": str(e),
        }

    if not r.is_dir():
        return {
            "ok": False,
            "engine": None,
            "root": str(r),
            "pattern": pattern,
            "matches": [],
            "truncated": False,
            "error": "root is not a directory",
        }

    from agents.run_control import active_stop_reason

    halt = active_stop_reason()
    if halt:
        return {
            "ok": False,
            "engine": None,
            "root": str(r),
            "pattern": pattern,
            "matches": [],
            "truncated": False,
            "error": halt,
        }

    cap = max(1, min(max_results, 5000))
    matches: list[dict[str, Any]] = []
    truncated = False
    engine = "python"

    if rg_path():
        matches, truncated, rg_ok = search_with_ripgrep(
            r,
            pattern,
            max_results=cap,
            fixed_string=fixed_string,
            ignore_case=ignore_case,
        )
        if rg_ok:
            engine = "ripgrep"
        else:
            matches, truncated = search_python_scan(
                r,
                pattern,
                max_results=cap,
                fixed_string=fixed_string,
                ignore_case=ignore_case,
            )
            engine = "python"
    else:
        matches, truncated = search_python_scan(
            r,
            pattern,
            max_results=cap,
            fixed_string=fixed_string,
            ignore_case=ignore_case,
        )
        engine = "python"

    try:
        from tools.agentignore import path_denied, rules_for

        ignore_rules = rules_for(r)
        kept = []
        for hit in matches:
            raw = str(hit.get("path") or "")
            try:
                resolved = Path(raw).resolve()
                rel = resolved.relative_to(r).as_posix()
            except (OSError, ValueError):
                continue
            if path_denied(rel, ignore_rules):
                continue
            try:
                info = os.lstat(resolved)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                continue
            kept.append(hit)
        matches = kept
    except Exception:
        matches = []

    return {
        "ok": True,
        "engine": engine,
        "root": str(r),
        "pattern": pattern,
        "matches": matches,
        "truncated": truncated,
    }
