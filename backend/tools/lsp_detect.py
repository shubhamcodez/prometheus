"""Detect which language servers a repo needs, then install the missing ones.

Set `PROMETHEUS_LSP_INSTALL=0` to detect only and leave the machine unchanged.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

# marker file, language, argv[0], install argv
_CATALOG: tuple[tuple[str, str, str, list[str]], ...] = (
    ("pyproject.toml", "python", "pyright-langserver", [os.environ.get("PYTHON", "python"), "-m", "pip", "install", "pyright"]),
    ("requirements.txt", "python", "pyright-langserver", [os.environ.get("PYTHON", "python"), "-m", "pip", "install", "pyright"]),
    ("package.json", "javascript", "typescript-language-server", ["npm", "install", "-g", "typescript-language-server", "typescript"]),
    ("go.mod", "go", "gopls", ["go", "install", "golang.org/x/tools/gopls@latest"]),
    ("Cargo.toml", "rust", "rust-analyzer", ["rustup", "component", "add", "rust-analyzer"]),
    ("pom.xml", "java", "jdtls", []),
    ("build.gradle", "java", "jdtls", []),
    ("*.csproj", "csharp", "csharp-ls", ["dotnet", "tool", "install", "-g", "csharp-ls"]),
)


def _markers(root: Path) -> set[str]:
    found: set[str] = set()
    try:
        names = {p.name for p in root.iterdir()}
    except OSError:
        return found
    for name in names:
        found.add(name)
        if name.endswith(".csproj"):
            found.add("*.csproj")
    return found


def language_for_path(rel_path: str) -> str:
    suffix = Path(rel_path).suffix.lower()
    return {
        ".py": "python",
        ".js": "javascript",
        ".jsx": "javascript",
        ".mjs": "javascript",
        ".ts": "javascript",
        ".tsx": "javascript",
        ".go": "go",
        ".rs": "rust",
        ".java": "java",
        ".cs": "csharp",
    }.get(suffix, "")


def server_for_path(root: Path | str, rel_path: str) -> dict[str, Any] | None:
    """The detected server for this file, installed or not."""
    language = language_for_path(rel_path)
    if not language:
        return None
    for row in detect_servers(root):
        if row.get("language") == language:
            return row
    return None


def detect_servers(root: Path | str) -> list[dict[str, Any]]:
    base = Path(root)
    present = _markers(base)
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for marker, language, binary, install in _CATALOG:
        if marker not in present or binary in seen:
            continue
        if language == "python" and binary in seen:
            continue
        seen.add(binary)
        installed = shutil.which(binary) is not None
        if language == "python" and not installed and shutil.which("pylsp"):
            installed = True
            binary = "pylsp"
        out.append(
            {
                "language": language,
                "marker": marker,
                "binary": binary,
                "installed": installed,
                "install": install,
            }
        )
    return out


def install_missing(root: Path | str) -> list[dict[str, Any]]:
    """Install a missing server unless PROMETHEUS_LSP_INSTALL is off."""
    servers = detect_servers(root)
    flag = (os.environ.get("PROMETHEUS_LSP_INSTALL") or "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return servers
    from agents.run_control import active_stop_reason

    if active_stop_reason():
        return servers
    from tools.win_subprocess import run_hidden

    for row in servers:
        if row["installed"] or not row["install"]:
            continue
        if not shutil.which(row["install"][0]):
            row["install_error"] = f"{row['install'][0]} is not on PATH"
            continue
        # The entry check is before this loop. A stop during an earlier install
        # must not start the next one. No current run still installs.
        halt = active_stop_reason()
        if halt:
            row["install_error"] = halt
            break
        try:
            proc = run_hidden(row["install"], capture_output=True, text=True, timeout=180)
            row["install_code"] = proc.returncode
            row["installed"] = proc.returncode == 0 and shutil.which(row["binary"]) is not None
        except Exception as e:
            row["install_error"] = str(e)
    return servers
