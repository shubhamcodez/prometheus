"""Build a bounded text snapshot of a local folder for LLM context (coding mode)."""
from __future__ import annotations

import os
from pathlib import Path

_SKIP_DIR_NAMES = frozenset(
    {
        ".git",
        ".svn",
        ".hg",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        ".tox",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        "dist",
        "build",
        ".next",
        "out",
        "coverage",
        "target",
        ".idea",
        ".vs",
        "__MACOSX",
        ".gradle",
        ".cargo",
        ".vscode",
    }
)

_TEXT_SUFFIXES = frozenset(
    {
        ".py",
        ".pyi",
        ".md",
        ".txt",
        ".rst",
        ".json",
        ".yml",
        ".yaml",
        ".toml",
        ".ini",
        ".cfg",
        ".rs",
        ".go",
        ".java",
        ".kt",
        ".c",
        ".h",
        ".cpp",
        ".hpp",
        ".cs",
        ".js",
        ".mjs",
        ".cjs",
        ".ts",
        ".tsx",
        ".jsx",
        ".vue",
        ".svelte",
        ".css",
        ".scss",
        ".sass",
        ".less",
        ".html",
        ".htm",
        ".xml",
        ".sql",
        ".sh",
        ".bash",
        ".zsh",
        ".ps1",
        ".bat",
        ".cmd",
        ".dockerignore",
        ".editorconfig",
        ".gitignore",
        ".gitattributes",
        ".env.example",
    }
)

_SPECIAL_FILENAMES = frozenset(
    {
        "dockerfile",
        "makefile",
        "license",
        "copying",
        "gemfile",
        "rakefile",
        "cargo.toml",
        "cargo.lock",
        "pyproject.toml",
        "poetry.lock",
        "composer.json",
        "package.json",
        "go.mod",
        "go.sum",
    }
)

MAX_INDEX_LINES = 1_200
MAX_DEPTH = 14
MAX_FILES_WITH_BODY = 72
MAX_BYTES_PER_FILE = 36_000
MAX_TOTAL_SNAPSHOT_CHARS = 28_000
MAX_WALK_FILES = 8_000
_PEEK_MAX_BYTES = 262_144
_BINARY_SUFFIXES = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".pdf",
        ".zip",
        ".gz",
        ".7z",
        ".exe",
        ".dll",
        ".so",
        ".woff",
        ".woff2",
        ".mp4",
        ".mp3",
        ".wav",
    }
)


def _is_probably_root(path: Path) -> bool:
    p = path.resolve()
    if p.name == p.anchor and p.anchor in ("\\", "/"):
        return True
    s = str(p)
    if len(s) <= 3 and s[1:3] in (":\\", ":/"):
        return True
    return False


def _want_file_body(rel: Path) -> bool:
    name = rel.name.lower()
    if name in _SPECIAL_FILENAMES:
        return True
    suf = rel.suffix.lower()
    return suf in _TEXT_SUFFIXES


def _read_prefix(abs_path: Path, limit: int) -> bytes:
    try:
        with abs_path.open("rb") as fh:
            return fh.read(limit)
    except OSError:
        return b""


def _read_text_limited(abs_path: Path, limit: int) -> str:
    data = _read_prefix(abs_path, limit + 1)
    if not data or b"\0" in data[:8192]:
        return ""
    if len(data) > limit:
        data = data[:limit]
    return data.decode("utf-8", errors="replace")


def _file_peek_line(abs_path: Path, max_bytes: int = 512) -> str:
    """First text line, reading only the prefix."""
    data = _read_prefix(abs_path, max_bytes)
    if not data:
        return ""
    if b"\0" in data[:2048]:
        return "[binary]"
    text = data.decode("utf-8", errors="replace").splitlines()
    if not text:
        return "[empty]"
    line = (text[0] or "").strip()
    if len(line) > 120:
        line = line[:117] + "..."
    return line or "[empty line]"


def build_repository_snapshot(path_str: str) -> str:
    """
    Build a repository index: recursive tree as posix paths from the root folder name,
    then optional file excerpts.

    Tree shape (example):
        myrepo/

        myrepo/subfolder1/
        myrepo/subfolder2/

        myrepo/subfolder1/subsubfolder1/file.txt | 1024 bytes | first line…
    """
    raw = (path_str or "").strip()
    if not raw:
        return ""

    try:
        root = Path(raw).expanduser()
        root = root.resolve()
    except OSError as e:
        return f"_(Could not resolve project path `{raw}`: {e})_"

    if not root.is_dir():
        return f"_(Project path is not a directory: `{root}`)_"

    if _is_probably_root(root):
        return "_(Refusing to import filesystem root as a project; choose a repository folder.)_"

    root_label = root.name or "."
    prefix = f"{root_label}/"
    from tools.agentignore import path_denied, rules_for

    ignore_rules = rules_for(root)
    from tools.workspace_io import linked_dir
    import stat

    subdirs: list[tuple[str, str]] = []  # (sort_key, line)
    files_meta: list[tuple[str, str, Path]] = []  # (sort_key, index_line, rel Path)
    rel_paths_for_excerpts: list[Path] = []
    truncated_walk = False

    try:
        stack = [("", root)]
        while stack:
            rel, current = stack.pop()
            depth = 0 if not rel else rel.count("/") + 1
            if depth > MAX_DEPTH:
                continue
            try:
                entries = list(os.scandir(current))
            except OSError:
                continue
            if rel:
                subdirs.append((rel.lower(), f"{prefix}{rel}/"))
            child_dirs = []
            for ent in entries:
                if len(rel_paths_for_excerpts) >= MAX_WALK_FILES:
                    truncated_walk = True
                    break
                name = ent.name
                try:
                    if ent.is_symlink():
                        continue
                    is_dir = ent.is_dir(follow_symlinks=False)
                    if is_dir and linked_dir(ent.path):
                        continue
                except OSError:
                    continue
                if is_dir:
                    if name in _SKIP_DIR_NAMES or name.startswith("."):
                        continue
                    child_rel = f"{rel}/{name}" if rel else name
                    child_dirs.append((child_rel, Path(ent.path)))
                    continue
                if name.startswith("."):
                    continue
                rp = Path(rel) / name if rel else Path(name)
                posix_f = rp.as_posix()
                if path_denied(posix_f, ignore_rules):
                    continue
                # os.lstat, not DirEntry.stat: a hard link's st_nlink is visible here.
                # Skip before any peek and before the excerpt list. Directories already continued.
                try:
                    link_info = os.lstat(ent.path)
                except OSError:
                    continue
                if stat.S_ISREG(link_info.st_mode) and link_info.st_nlink > 1:
                    continue
                rel_paths_for_excerpts.append(rp)
                try:
                    size = ent.stat(follow_symlinks=False).st_size
                except OSError:
                    size = -1
                if size == 0:
                    peek = "[empty]"
                elif _want_file_body(rp):
                    peek = "[excerpt below]"
                elif rp.suffix.lower() in _BINARY_SUFFIXES or size > _PEEK_MAX_BYTES:
                    peek = "[binary]"
                else:
                    peek = _file_peek_line(Path(ent.path))
                size_note = f"{size} bytes" if size >= 0 else "unknown size"
                files_meta.append((posix_f.lower(), f"{prefix}{posix_f} | {size_note} | {peek}", rp))
            if truncated_walk:
                break
            if depth < MAX_DEPTH:
                for child in reversed(child_dirs):
                    stack.append(child)
    except OSError as e:
        return f"_(Could not walk project directory `{root}`: {e})_"

    subdirs.sort(key=lambda x: x[0])
    files_meta.sort(key=lambda x: x[0])

    subdir_lines = [row for _, row in subdirs]
    file_lines = [idx for _, idx, __ in files_meta]
    truncated_tree = len(subdir_lines) + len(file_lines) > MAX_INDEX_LINES
    if truncated_tree:
        budget = MAX_INDEX_LINES
        subdir_lines = subdir_lines[:budget]
        budget = max(0, MAX_INDEX_LINES - len(subdir_lines))
        file_lines = file_lines[:budget]

    lines: list[str] = [
        "# Imported project repository",
        f"**Root on disk:** `{root}`",
        f"**Tree root label:** `{root_label}`",
        "",
        "_(Index is a path tree + file stats/peek; excerpts follow. Sandbox Python cannot open files on disk.)_",
        "",
        "## Repository tree (recursive index)",
        "",
        prefix,
        "",
    ]

    for row in subdir_lines:
        lines.append(row)
    if subdir_lines:
        lines.append("")

    for idx_line in file_lines:
        lines.append(idx_line)

    if truncated_tree or truncated_walk:
        lines.append("")
        lines.append("_(Tree index truncated; raise MAX_INDEX_LINES or narrow the folder.)_")

    lines.extend(["", "## File excerpts", ""])

    used = sum(len(x) + 1 for x in lines)
    bodies = 0
    for rp in sorted(rel_paths_for_excerpts, key=lambda p: str(p).replace("\\", "/").lower()):
        if bodies >= MAX_FILES_WITH_BODY:
            lines.append("_(More files omitted; excerpt limit reached.)_")
            break
        if not _want_file_body(rp):
            continue
        abs_p = root / rp
        try:
            if abs_p.is_symlink() or not abs_p.is_file():
                continue
        except OSError:
            continue
        try:
            link_info = os.lstat(abs_p)
        except OSError:
            continue
        if stat.S_ISREG(link_info.st_mode) and link_info.st_nlink > 1:
            continue
        text = _read_text_limited(abs_p, MAX_BYTES_PER_FILE)
        if not text.strip():
            continue
        heading = f"### `{prefix}{rp.as_posix()}`"
        chunk = f"{heading}\n\n```\n{text}\n```\n\n"
        if used + len(chunk) > MAX_TOTAL_SNAPSHOT_CHARS:
            lines.append("_(Snapshot size limit reached; remaining files omitted.)_")
            break
        lines.append(chunk)
        used += len(chunk)
        bodies += 1

    out = "\n".join(lines).strip()
    if len(out) > MAX_TOTAL_SNAPSHOT_CHARS:
        out = out[: MAX_TOTAL_SNAPSHOT_CHARS - 20].rstrip() + "\n\n_(truncated)_"
    return out
