"""Snapshot reversible shell file side-effects so `/undo prompt` can restore them.

Irreversible commands (network publish, hard reset, wipe, privilege) are recorded
as skipped notes only — never silently claimed as undone. Paths outside the
linked workspace / coding cwd / shell workdir are refused.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

_FILE_MAX = 256_000
_PATH_CAP = 32

_IRREVERSIBLE = [
    re.compile(r"\bgit\s+push\b", re.I),
    re.compile(r"\bgit\s+reset\s+--hard\b", re.I),
    re.compile(r"\bgit\s+clean\s+-[a-z]*f", re.I),
    re.compile(r"\bnpm\s+publish\b", re.I),
    re.compile(r"\bpip\s+install\b", re.I),
    re.compile(r"\bdocker\b", re.I),
    re.compile(r"\bcurl\b", re.I),
    re.compile(r"\bwget\b", re.I),
    re.compile(r"\binvoke-webrequest\b", re.I),
    re.compile(r"\biwr\b", re.I),
    re.compile(r"\bsudo\b", re.I),
    re.compile(r"\bshutdown\b", re.I),
    re.compile(r"\breboot\b", re.I),
    re.compile(r"\bkill\b", re.I),
    re.compile(r"\bstop-process\b", re.I),
    re.compile(r"\bmkfs\b", re.I),
    re.compile(r"\bdd\b.+\bof=", re.I),
    re.compile(r"\brm\s+(-[a-z]*r[a-z]*f|-fr?)\s+/", re.I),
]

_MUTATE = re.compile(
    r"(?i)("
    r"\bsed\b.*\s-i\b|"
    r"\bperl\b.*\s-i\b|"
    r"\brm\b|\bdel\b|\berase\b|\bremove-item\b|"
    r"\bmv\b|\bmove\b|\bren(?:ame)?\b|"
    r"\bcp\b|\bcopy\b|\bcopy-item\b|"
    r"\btee\b|\bset-content\b|\bout-file\b|\badd-content\b|"
    r"\bnew-item\b|\btouch\b|\bmkdir\b|\bni\b|"
    r">>|>\s*[^=|]|"
    r"\becho\b.*>"
    r")"
)

# Paths that look like file operands (quoted or bare with a suffix / slash).
_TOKEN = re.compile(
    r"""(?x)
    (?:^|[\s;|&])
    (?:
        (?P<q>['"])(?P<quoted>[^'"]{1,240})(?P=q)
      | (?P<bare>(?:~|\.{1,2})?(?:[\\/][\w.\-]+)+(?:\.\w{1,16})?
            |[\w.\-]+\.\w{1,16}
            |[\w.\-/\\]+[\\/][\w.\-]+)
    )
    """
)

_REDIRECT = re.compile(r"(?:>{1,2}|Out-File(?:\s+-FilePath)?|Set-Content(?:\s+-Path)?)\s*(?:['\"]([^'\"]+)['\"]|(\S+))", re.I)
_SED_I = re.compile(r"(?i)\bsed\b(?:\s+-[^\s]*)*\s+-i(?:[^\s]*)?\s+(?:['\"][^'\"]+['\"]|\S+)\s+(?P<path>['\"][^'\"]+['\"]|\S+)")


def classify_shell_command(command: str) -> dict[str, Any]:
    cmd = (command or "").strip()
    if not cmd:
        return {"mutates": False, "irreversible": False, "reason": "", "paths": []}
    for rx in _IRREVERSIBLE:
        if rx.search(cmd):
            return {
                "mutates": True,
                "irreversible": True,
                "reason": f"irreversible or external side effect ({rx.pattern[:40]})",
                "paths": _extract_paths(cmd),
            }
    mutates = bool(_MUTATE.search(cmd))
    return {
        "mutates": mutates,
        "irreversible": False,
        "reason": "",
        "paths": _extract_paths(cmd) if mutates else [],
    }


def _strip_quotes(raw: str) -> str:
    text = (raw or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        return text[1:-1]
    return text


def _extract_paths(command: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    def add(raw: str) -> None:
        text = _strip_quotes(raw)
        if not text or text.startswith("-"):
            return
        # Skip flags mistaken as paths and pure commands.
        if text.lower() in {"rm", "mv", "cp", "sed", "del", "echo", "tee", "set-content", "out-file"}:
            return
        # sed/perl substitution bodies look like paths (s/old/new/).
        if re.match(r"^s[/#|].+[/#|][^/\s]*$", text):
            return
        key = text.replace("\\", "/").lower()
        if key in seen:
            return
        seen.add(key)
        found.append(text)

    for match in _SED_I.finditer(command or ""):
        add(match.group("path") or "")
    for match in _REDIRECT.finditer(command or ""):
        add(match.group(1) or match.group(2) or "")
    for match in _TOKEN.finditer(" " + (command or "")):
        add(match.group("quoted") or match.group("bare") or "")
    return found[:_PATH_CAP]


def _allowed_roots(cwd: Path) -> list[Path]:
    roots: list[Path] = []
    seen: set[str] = set()

    def add(path: Optional[Path]) -> None:
        if path is None:
            return
        try:
            resolved = path.resolve()
        except OSError:
            return
        key = str(resolved).lower()
        if key in seen:
            return
        seen.add(key)
        roots.append(resolved)

    add(cwd)
    try:
        from config import get_workspace_root

        raw = (get_workspace_root() or "").strip()
        if raw:
            add(Path(raw))
    except Exception:
        pass
    try:
        from tools.shell_runner import get_shell_workdir

        add(get_shell_workdir())
    except Exception:
        pass
    return roots


def _under_roots(target: Path, roots: list[Path]) -> bool:
    try:
        resolved = target.resolve()
    except OSError:
        return False
    for root in roots:
        try:
            resolved.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def _rel_label(target: Path, roots: list[Path], cwd: Path) -> str:
    try:
        resolved = target.resolve()
    except OSError:
        return str(target)
    for root in roots:
        try:
            return resolved.relative_to(root).as_posix()
        except ValueError:
            continue
    try:
        return resolved.relative_to(cwd.resolve()).as_posix()
    except Exception:
        return resolved.as_posix()


def prepare_shell_undo(command: str, cwd: Path | str) -> dict[str, Any]:
    """Capture before-images for reversible file targets named by the command."""
    classification = classify_shell_command(command)
    base = Path(cwd)
    roots = _allowed_roots(base)
    out: dict[str, Any] = {
        "mutates": bool(classification.get("mutates")),
        "irreversible": bool(classification.get("irreversible")),
        "reason": str(classification.get("reason") or ""),
        "files": {},
        "skipped": [],
        "command": (command or "")[:300],
    }
    if not classification.get("mutates"):
        return out
    if classification.get("irreversible"):
        out["skipped"].append(out["reason"] or "irreversible shell command")
        return out

    for raw in classification.get("paths") or []:
        try:
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = (base / path).resolve()
            else:
                path = path.resolve()
        except OSError:
            out["skipped"].append(f"unreadable path {raw[:80]}")
            continue
        if not _under_roots(path, roots):
            out["skipped"].append(f"outside workspace: {raw[:80]}")
            continue
        try:
            from tools.agentignore import deny_reason

            ignored = deny_reason(path.name, root=path.parent)
            if ignored:
                out["skipped"].append(ignored)
                continue
        except Exception:
            pass
        label = _rel_label(path, roots, base)
        if label in out["files"]:
            continue
        if path.exists() and path.is_dir():
            out["skipped"].append(f"directory not snapshotted: {label}")
            continue
        if path.is_file():
            try:
                size = path.stat().st_size
            except OSError as exc:
                out["skipped"].append(str(exc)[:120])
                continue
            if size > _FILE_MAX:
                out["skipped"].append(f"too large to snapshot: {label}")
                continue
            try:
                before = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                out["skipped"].append(f"binary or unreadable: {label}")
                continue
            out["files"][label] = {"before": before, "existed": True, "abs": str(path)}
        else:
            # Target does not exist yet — undo deletes it if the shell creates it.
            out["files"][label] = {"before": None, "existed": False, "abs": str(path)}
        if len(out["files"]) >= _PATH_CAP:
            break
    if classification.get("mutates") and not out["files"] and not out["skipped"]:
        out["skipped"].append("mutating command had no snapshotable file paths")
    return out


def finalize_shell_undo(
    prep: dict[str, Any],
    *,
    run_id: str | None = None,
    command: str = "",
) -> Optional[dict[str, Any]]:
    """Persist a checkpoint the combined undo path can restore."""
    if not prep or not prep.get("mutates"):
        return None
    try:
        from agents.run_control import record_checkpoint
    except Exception:
        return None
    cmd = (command or prep.get("command") or "")[:200]
    if prep.get("irreversible") or (not prep.get("files") and prep.get("skipped")):
        return record_checkpoint(
            run_id,
            kind="shell_irreversible",
            summary=f"shell (not undoable): {cmd}",
            payload={
                "command": cmd,
                "skipped": list(prep.get("skipped") or [])[:12],
                "reason": prep.get("reason") or "",
            },
        )
    files = prep.get("files") or {}
    if not files:
        return None
    # Drop abs paths from the durable payload (label + before is enough).
    slim = {
        label: {"before": item.get("before"), "existed": bool(item.get("existed"))}
        for label, item in files.items()
        if isinstance(item, dict)
    }
    return record_checkpoint(
        run_id,
        kind="shell_files",
        summary=f"shell: {cmd}",
        payload={"command": cmd, "files": slim, "skipped": list(prep.get("skipped") or [])[:12]},
    )


def restore_shell_files_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Apply a shell_files checkpoint payload onto the workspace."""
    from tools.workspace_io import resolve_under_root, write_file_raw

    files = payload.get("files") if isinstance(payload.get("files"), dict) else payload
    if not isinstance(files, dict):
        return {"ok": False, "error": "empty shell checkpoint", "restored": []}
    restored: list[str] = []
    for rel, item in files.items():
        if not isinstance(item, dict):
            continue
        label = str(rel)
        existed = bool(item.get("existed", True))
        before = item.get("before")
        try:
            target = resolve_under_root(label)
        except (OSError, ValueError):
            # Absolute outside labels from older payloads — try Path restore under grants.
            try:
                target = Path(label)
                if not target.is_absolute():
                    continue
            except OSError:
                continue
        from tools.product_asks import resolved_decisions_reason

        if resolved_decisions_reason(label, target):
            continue
        try:
            if not existed:
                if target.is_file():
                    target.unlink()
                    restored.append(label)
                continue
            if before is None:
                continue
            write_file_raw(label, str(before))
            restored.append(label)
        except Exception as exc:
            return {"ok": False, "error": str(exc), "restored": restored}
    return {"ok": True, "restored": restored}
