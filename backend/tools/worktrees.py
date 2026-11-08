"""Worktree lifecycle for coding tasks (QA-51): one branch per worktree, merge back, discard, prune.

Worktrees live next to the repo as `<repo>-wt-<name>` on branch `prometheus/wt-<name>`.
Merging applies the worktree's committed and uncommitted changes to the main tree as
uncommitted edits (nothing is committed for the user). Discard only touches worktrees this
module created (branch prefix `prometheus/wt-`).
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

BRANCH_PREFIX = "prometheus/wt-"


def _run_stopped() -> str | None:
    """Git stays down while the current run is stopped. No run still starts it."""
    try:
        from agents.run_control import active_stop_reason

        return active_stop_reason()
    except Exception:
        return None


def _git(args: list[str], cwd: Path | str, inp: str | None = None, timeout: int = 120) -> tuple[int, str]:
    halt = _run_stopped()
    if halt:
        return 1, halt
    try:
        p = subprocess.run(
            ["git", *args], cwd=str(cwd), input=inp, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def _git_bytes(args: list[str], cwd: Path | str, inp: bytes | None = None, timeout: int = 120) -> tuple[int, bytes, str]:
    """QA-71: diffs must travel as bytes. Text mode on Windows turned the patch's LF into
    CRLF on stdin (and dropped CRs from stdout), so `/wt merge` failed with "patch does not apply"."""
    halt = _run_stopped()
    if halt:
        return 1, b"", halt
    try:
        p = subprocess.run(
            ["git", *args], cwd=str(cwd), input=inp, capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, b"", str(exc)
    return p.returncode, p.stdout or b"", (p.stderr or b"").decode("utf-8", "replace")


def repo_root(path: Path | str) -> Path | None:
    if shutil.which("git") is None:
        return None
    rc, out = _git(["rev-parse", "--show-toplevel"], path)
    if rc:
        return None
    return Path(out.strip().splitlines()[-1])


def main_root(path: Path | str) -> Path | None:
    """The main checkout, even when `path` is inside one of its worktrees."""
    top = repo_root(path)
    if top is None:
        return None
    rc, out = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], top)
    if rc:
        return top
    common = Path(out.strip().splitlines()[-1])
    return common.parent if common.name == ".git" else top


def _safe_name(name: str) -> str:
    n = re.sub(r"[^A-Za-z0-9._-]+", "-", (name or "").strip()).strip("-.")[:40]
    return n


def list_worktrees(root: Path | str) -> list[dict[str, Any]]:
    base = main_root(root)
    if base is None:
        return []
    rc, out = _git(["worktree", "list", "--porcelain"], base)
    if rc:
        return []
    rows: list[dict[str, Any]] = []
    cur: dict[str, Any] = {}
    for line in out.splitlines() + [""]:
        if not line.strip():
            if cur:
                rows.append(cur)
            cur = {}
            continue
        key, _, val = line.partition(" ")
        if key == "worktree":
            cur["path"] = val
        elif key == "branch":
            cur["branch"] = val.removeprefix("refs/heads/")
        elif key == "HEAD":
            cur["head"] = val
        elif key in ("detached", "prunable", "locked"):
            cur[key] = True
    main = str(base).replace("\\", "/").lower()
    out_rows = []
    for r in rows:
        p = str(r.get("path") or "")
        r["main"] = p.replace("\\", "/").lower() == main
        b = str(r.get("branch") or "")
        r["ours"] = b.startswith(BRANCH_PREFIX) or Path(p).name.startswith(base.name + "-wt-")
        r["name"] = b[len(BRANCH_PREFIX):] if b.startswith(BRANCH_PREFIX) else Path(p).name.removeprefix(base.name + "-wt-")
        if not r["main"] and Path(p).is_dir():
            _, st = _git(["status", "--porcelain"], p)
            r["dirty"] = len([x for x in st.splitlines() if x.strip()])
        out_rows.append(r)
    return out_rows


def create_worktree(root: Path | str, name: str = "") -> dict[str, Any]:
    base = main_root(root)
    if base is None:
        return {"ok": False, "error": "This folder is not a git repository (or git is not installed)."}
    name = _safe_name(name)
    if not name:
        taken = {r.get("name") for r in list_worktrees(base)}
        i = 1
        while str(i) in taken or (base.parent / f"{base.name}-wt-{i}").exists():
            i += 1
        name = str(i)
    dest = base.parent / f"{base.name}-wt-{name}"
    branch = BRANCH_PREFIX + name
    if dest.exists():
        return {"ok": False, "error": f"{dest} already exists."}
    rc, out = _git(["worktree", "add", "-b", branch, str(dest), "HEAD"], base)
    if rc:
        return {"ok": False, "error": out.strip()[-400:]}
    return {"ok": True, "name": name, "path": str(dest), "branch": branch}


def _find(root: Path | str, name: str) -> tuple[Path | None, dict[str, Any] | None]:
    base = main_root(root)
    if base is None:
        return None, None
    want = (name or "").strip()
    for r in list_worktrees(base):
        if r.get("main"):
            continue
        if want in (r.get("name"), r.get("branch"), r.get("path"), Path(str(r.get("path"))).name):
            return base, r
    return base, None


def merge_worktree(root: Path | str, name: str) -> dict[str, Any]:
    """Apply the worktree's changes (commits on its branch plus uncommitted edits) to the main tree, uncommitted."""
    base, row = _find(root, name)
    if base is None:
        return {"ok": False, "error": "Not a git repository."}
    if row is None:
        return {"ok": False, "error": f"No worktree named {name!r}. `/worktree list` shows them."}
    wt = Path(str(row["path"]))
    rc, mb = _git(["merge-base", "HEAD", str(row.get("head") or "HEAD")], base)
    start = mb.strip().splitlines()[-1] if rc == 0 and mb.strip() else "HEAD"
    # Include untracked files without touching the worktree's commits: intent-to-add, diff, then undo.
    _git(["add", "-A", "-N"], wt)
    rc, patch_b, err = _git_bytes(["diff", "--binary", start], wt)
    _git(["reset", "-q"], wt)
    if rc:
        return {"ok": False, "error": err.strip()[-400:]}
    if not patch_b.strip():
        return {"ok": True, "files": [], "note": "The worktree has no changes to merge."}
    patch = patch_b.decode("utf-8", "replace")
    files = sorted({m.group(1) for m in re.finditer(r"^\+\+\+ b/(.+?)\r?$", patch, re.M)})
    rc, _o, out = _git_bytes(["apply", "--whitespace=nowarn", "-"], base, inp=patch_b)
    mode = "applied"
    if rc:
        rc, _o, out = _git_bytes(["apply", "--3way", "--whitespace=nowarn", "-"], base, inp=patch_b)
        mode = "applied with 3-way merge (staged; conflicts are marked in the files)"
        if rc and "conflict" not in out.lower():
            return {"ok": False, "error": "The changes do not apply to the main tree: " + out.strip()[-400:]}
    return {"ok": True, "files": files, "mode": mode, "conflicts": bool(rc), "path": str(wt)}


def discard_worktree(root: Path | str, name: str) -> dict[str, Any]:
    base, row = _find(root, name)
    if base is None:
        return {"ok": False, "error": "Not a git repository."}
    if row is None:
        return {"ok": False, "error": f"No worktree named {name!r}."}
    if not row.get("ours"):
        return {"ok": False, "error": "That worktree was not created by Prometheus; remove it with git yourself."}
    path = str(row["path"])
    rc, out = _git(["worktree", "remove", "--force", path], base)
    if rc and Path(path).exists():
        return {"ok": False, "error": out.strip()[-400:]}
    branch = str(row.get("branch") or "")
    if branch.startswith(BRANCH_PREFIX):
        _git(["branch", "-D", branch], base)
    _git(["worktree", "prune"], base)
    return {"ok": True, "path": path, "branch": branch}


def prune_worktrees(root: Path | str) -> dict[str, Any]:
    base = main_root(root)
    if base is None:
        return {"ok": False, "error": "Not a git repository."}
    rc, out = _git(["worktree", "prune", "-v"], base)
    return {"ok": rc == 0, "pruned": [l for l in out.splitlines() if l.strip()]}


def worktree_slash(root: str, extra: str) -> dict[str, Any]:
    parts = (extra or "").split()
    sub = (parts[0].lower() if parts else "list")
    arg = " ".join(parts[1:]).strip()
    if sub in ("new", "add", "create"):
        r = create_worktree(root, arg)
        if not r.get("ok"):
            return {"ok": False, "kind": "local", "markdown": r.get("error")}
        return {"ok": True, "kind": "local", "markdown": (
            f"Created worktree `{r['name']}` at `{r['path']}` on branch `{r['branch']}`.\n\n"
            f"`/cd {r['path']}` to work in it, `/worktree merge {r['name']}` to bring the changes back "
            f"(uncommitted), `/worktree discard {r['name']}` to delete it.")}
    if sub == "merge":
        if not arg:
            return {"ok": False, "kind": "local", "markdown": "Usage: `/worktree merge name`."}
        r = merge_worktree(root, arg)
        if not r.get("ok"):
            return {"ok": False, "kind": "local", "markdown": r.get("error")}
        if not r.get("files"):
            return {"ok": True, "kind": "local", "markdown": r.get("note") or "Nothing to merge."}
        lines = [f"Merged worktree `{arg}` into the main tree ({r['mode']}). Nothing was committed.", ""]
        lines += [f"- `{f}`" for f in r["files"][:40]]
        if r.get("conflicts"):
            lines.append("\nConflicts were left in the files; resolve them, then `/diff`.")
        lines.append(f"\n`/worktree discard {arg}` removes the worktree and its branch.")
        return {"ok": True, "kind": "local", "markdown": "\n".join(lines)}
    if sub in ("discard", "remove", "rm", "delete"):
        if not arg:
            return {"ok": False, "kind": "local", "markdown": "Usage: `/worktree discard name`."}
        r = discard_worktree(root, arg)
        if not r.get("ok"):
            return {"ok": False, "kind": "local", "markdown": r.get("error")}
        return {"ok": True, "kind": "local", "markdown": f"Removed `{r['path']}`" + (f" and branch `{r['branch']}`." if r.get("branch") else ".")}
    if sub == "prune":
        r = prune_worktrees(root)
        return {"ok": bool(r.get("ok")), "kind": "local", "markdown": "Pruned:\n" + "\n".join(r.get("pruned") or ["(nothing stale)"]) if r.get("ok") else r.get("error")}
    rows = [r for r in list_worktrees(root) if not r.get("main")]
    if not rows:
        return {"ok": True, "kind": "local", "markdown": "No worktrees. `/worktree new name` creates one on its own branch."}
    lines = ["# Worktrees", ""]
    for r in rows:
        lines.append(f"- `{r.get('name')}` `{r.get('path')}` branch `{r.get('branch') or 'detached'}`, {r.get('dirty', 0)} changed file(s)" + (" (stale)" if r.get("prunable") else ""))
    return {"ok": True, "kind": "local", "markdown": "\n".join(lines)}
