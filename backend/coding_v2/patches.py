"""Stage and commit one deterministic file edit. No model calls.

The journal stays under the workspace `.prometheus/patch-journal` directory.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Optional

_LOCK = threading.Lock()
_JOURNAL: dict[str, dict[str, Any]] = {}
_SNAPSHOTS: dict[str, dict[str, Any]] = {}
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico"})
_OFFICE_SUFFIXES = frozenset({".docx", ".pdf", ".pptx", ".xlsx"})


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _documents(
    status: str,
    *,
    path: str = "",
    previous_hash: str = "",
    new_hash: str = "",
    rollback_id: str = "",
    snapshot_id: str = "",
    task_id: str = "",
    created: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Plain proposal and commit-result dicts. Neither one writes the file."""
    from coding_v2.contracts import ChangeProposal, CommitResult, ProposalEdit

    proposal_id = task_id or uuid.uuid4().hex
    edits: list[ProposalEdit] = []
    changed: list[str] = []
    if status == "committed" and path:
        edits.append(
            ProposalEdit(
                path=path,
                op="add" if created else "update",
                read_hash=previous_hash,
                write_hash=new_hash,
            )
        )
        changed.append(path)
    proposal = ChangeProposal(
        goal=proposal_id,
        id=proposal_id,
        snapshot_id=snapshot_id,
        edits=edits,
    )
    result = CommitResult(
        applied=status == "committed",
        summary=status,
        status=status,
        changed_files=changed,
        rollback_id=rollback_id if status == "committed" else "",
    )
    return proposal.model_dump(), result.model_dump()


def _result(
    status: str,
    *,
    path: str = "",
    previous_hash: str = "",
    new_hash: str = "",
    rollback_id: str = "",
    ok: bool = False,
    snapshot_id: str = "",
    task_id: str = "",
    created: bool = False,
) -> dict[str, Any]:
    proposal, commit_result = _documents(
        status,
        path=path,
        previous_hash=previous_hash,
        new_hash=new_hash,
        rollback_id=rollback_id,
        snapshot_id=snapshot_id,
        task_id=task_id,
        created=created,
    )
    return {
        "ok": ok,
        "status": status,
        "path": path,
        "previous_hash": previous_hash,
        "new_hash": new_hash,
        "rollback_id": rollback_id,
        "proposal": proposal,
        "commit_result": commit_result,
    }


def _inside(root: Path, target: Path) -> bool:
    try:
        target.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def path_leaves_workspace(rel_path: str) -> bool:
    """True for an empty path, a UNC path, a drive path, or any `..` segment.

    Mixed separators are folded before the `..` check. This does not touch disk.
    """
    text = (rel_path or "").strip()
    if not text:
        return True
    if text.startswith("\\\\") or text.startswith("//"):
        return True
    folded = text.replace("\\", "/")
    if folded.startswith("//"):
        return True
    path = Path(folded)
    if path.is_absolute() or ".." in path.parts:
        return True
    return False


def _target(root: Path, rel_path: str) -> Optional[Path]:
    raw = (rel_path or "").strip().replace("\\", "/")
    if not raw or path_leaves_workspace(rel_path):
        return None
    path = Path(raw)
    if path.is_absolute() or ".." in path.parts:
        return None
    try:
        base = root.resolve()
        target = (base / path).resolve()
    except OSError:
        return None
    if not _inside(base, target):
        return None
    return target


def _journal_dir(root: Path) -> Optional[Path]:
    try:
        base = root.resolve()
        folder = base / ".prometheus" / "patch-journal"
        folder.mkdir(parents=True, exist_ok=True)
        if not _inside(base, folder):
            return None
    except OSError:
        return None
    return folder


def text_patch_refused(rel_path: str, payload: bytes) -> bool:
    """A text replace does not apply to an image or to bytes that contain NUL.

    Office containers are edited by their own replacers and may contain NUL.
    """
    suffix = Path(str(rel_path or "")).suffix.lower()
    if suffix in _IMAGE_SUFFIXES:
        return True
    if suffix in _OFFICE_SUFFIXES:
        return False
    return b"\x00" in bytes(payload)[:8000]


def _norm_rel(path: str) -> str:
    return str(path or "").replace("\\", "/").lstrip("./")


def _buffer_hash(path: str, buffer: Any) -> str:
    """SHA-256 of a dirty editor buffer when it names this path."""
    if not isinstance(buffer, dict) or not buffer.get("dirty"):
        return ""
    if _norm_rel(str(buffer.get("path") or "")) != _norm_rel(path):
        return ""
    text = buffer.get("text")
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    return _hash(text.encode("utf-8"))


def _record_snapshot(root: str | Path, path: str, file_hash: str, buffer: Any = None) -> str:
    """Remember this commit's file hashes in memory. The id is what the report must name."""
    shown = _norm_rel(path)
    snap_id = uuid.uuid4().hex
    buffers: dict[str, str] = {}
    hashed = _buffer_hash(shown, buffer)
    if hashed:
        buffers[shown] = hashed
    row = {
        "id": snap_id,
        "root": str(root),
        "files": {shown: file_hash},
        "buffers": buffers,
    }
    with _LOCK:
        _SNAPSHOTS[snap_id] = row
    try:
        from coding_v2.orchestrator import current_task

        task = current_task()
        if task is not None:
            task.view = task.store.pin_snapshot(task.id, snap_id)
    except Exception:
        pass
    return snap_id


def get_workspace_snapshot(snapshot_id: str) -> Optional[dict[str, Any]]:
    """The in-memory snapshot stage recorded, or None."""
    with _LOCK:
        row = _SNAPSHOTS.get((snapshot_id or "").strip())
    if not row:
        return None
    return {
        "id": row["id"],
        "root": row["root"],
        "files": dict(row.get("files") or {}),
        "buffers": dict(row.get("buffers") or {}),
    }


def _staged_row(
    *,
    path: str,
    root: str | Path,
    previous_hash: str,
    payload: bytes,
    created: bool,
    buffer: Any = None,
) -> dict[str, Any]:
    return {
        "ok": True,
        "status": "staged",
        "path": path,
        "root": str(root),
        "previous_hash": previous_hash,
        "new_hash": _hash(payload),
        "new_bytes": payload,
        "created": created,
        "rollback_id": "",
        "snapshot_id": _record_snapshot(root, path, previous_hash, buffer),
    }


def stage(
    root: str | Path,
    rel_path: str,
    new_bytes: bytes,
    expected_hash: Optional[str] = None,
    *,
    allow_create: bool = False,
    text_patch: bool = False,
    buffer: Any = None,
) -> dict[str, Any]:
    """Record the current hash. Write nothing to the target file.

    A missing file is rejected unless this call is creating it. ``..`` and
    symlink escapes are always rejected.
    """
    base = Path(root)
    shown = (rel_path or "").replace("\\", "/")
    target = _target(base, rel_path)
    if target is None:
        return _result("rejected", path=shown)
    payload = bytes(new_bytes)
    if text_patch and text_patch_refused(shown, payload):
        return _result("rejected", path=shown)
    if not target.is_file():
        if not allow_create or target.exists():
            return _result("rejected", path=shown)
        if (expected_hash or "").strip():
            return _result("conflict", path=shown, new_hash=_hash(payload))
        return _staged_row(
            path=shown,
            root=base,
            previous_hash=_hash(b""),
            payload=payload,
            created=True,
            buffer=buffer,
        )
    try:
        current = target.read_bytes()
    except OSError:
        return _result("failed", path=shown)
    previous = _hash(current)
    wanted = (expected_hash or "").strip().lower()
    if wanted and wanted != previous:
        return _result("conflict", path=shown, previous_hash=previous, new_hash=_hash(payload))
    return _staged_row(
        path=shown,
        root=base,
        previous_hash=previous,
        payload=payload,
        created=False,
        buffer=buffer,
    )


def _replace(target: Path, payload: bytes) -> None:
    tmp = target.parent / f".{target.name}.{uuid.uuid4().hex}.tmp"
    try:
        tmp.write_bytes(payload)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


_ASSERT_LINE = re.compile(r"(?:^|\b)assert\b|\bself\.assert|\bpytest\.raises\b")


def _is_test_path(path: str) -> bool:
    name = Path(str(path or "").replace("\\", "/")).name.lower()
    return (
        (name.startswith("test_") and name.endswith(".py"))
        or name.endswith("_test.py")
        or name.endswith(".test.js")
        or name.endswith(".spec.js")
    )


def _assertion_lines(data: bytes) -> list[str]:
    try:
        text = data.decode("utf-8")
    except UnicodeError:
        return []
    found: list[str] = []
    for line in text.splitlines():
        code = line.split("#", 1)[0].strip()
        if code and _ASSERT_LINE.search(code):
            found.append(code)
    return found


def _previous_bytes(root: Path, path: str, previous_hash: str) -> bytes | None:
    target = _target(root, path)
    if target is None:
        return None
    if not target.is_file():
        return b"" if previous_hash == _hash(b"") else None
    try:
        data = target.read_bytes()
    except OSError:
        return None
    if _hash(data) != previous_hash:
        return None
    return data


def verify_staged(root: str | Path, staged: dict[str, Any]) -> "VerificationReport":
    """Pass only when the path stays inside the workspace and the digest matches the bytes.

    A test file that loses an assertion line, including one that was commented out,
    does not pass.
    """
    from coding_v2.contracts import VerificationReport

    payload = staged.get("new_bytes")
    digest = str(staged.get("new_hash") or "").strip().lower()
    path = str(staged.get("path") or "")
    base = Path(root)
    inside = _target(base, path) is not None
    matched = isinstance(payload, (bytes, bytearray)) and bool(digest) and _hash(bytes(payload)) == digest
    staged_ok = staged.get("status") == "staged"
    checks = [
        "path_inside_workspace" if inside else "path_outside_workspace",
        "digest_matches_bytes" if matched else "digest_mismatch",
    ]
    if not staged_ok:
        checks.append("not_staged")
    dropped = False
    if staged_ok and inside and matched and _is_test_path(path) and isinstance(payload, (bytes, bytearray)):
        previous = _previous_bytes(base, path, str(staged.get("previous_hash") or ""))
        if previous is not None and len(_assertion_lines(bytes(payload))) < len(_assertion_lines(previous)):
            dropped = True
            checks.append("assertion_removed")
    passed = bool(staged_ok and inside and matched and not dropped)
    return VerificationReport(
        passed=passed,
        status="passed" if passed else "failed",
        candidate_digest=digest,
        snapshot_id=str(staged.get("snapshot_id") or ""),
        checks=checks,
        notes=["Assertion lines were removed from a test file."] if dropped else [],
    )


def _parsed_report(report: Any):
    from coding_v2.contracts import VerificationReport

    if isinstance(report, VerificationReport):
        return report
    if isinstance(report, dict):
        return VerificationReport.model_validate(report)
    return None


def _report_digest(report: Any) -> tuple[str, str]:
    parsed = _parsed_report(report)
    if parsed is None:
        return "", ""
    return str(parsed.candidate_digest or "").strip().lower(), str(parsed.status or "").strip().lower()


def _report_snapshot_id(report: Any) -> str:
    parsed = _parsed_report(report)
    if parsed is None:
        return ""
    return str(parsed.snapshot_id or "").strip()


def _snapshot_row(snapshot_id: str) -> Optional[dict[str, Any]]:
    with _LOCK:
        row = _SNAPSHOTS.get((snapshot_id or "").strip())
    return row


def _buffer_conflict(path: str, payload: bytes, buffer: Any) -> bool:
    """True when a dirty editor buffer is not the bytes about to be written."""
    if not isinstance(buffer, dict) or not buffer.get("dirty"):
        return False
    bpath = str(buffer.get("path") or "").replace("\\", "/").lstrip("./")
    if bpath != str(path or "").replace("\\", "/").lstrip("./"):
        return False
    text = buffer.get("text")
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    return _hash(text.encode("utf-8")) != _hash(payload)


def commit(
    staged: dict[str, Any],
    *,
    live_write: bool,
    digest: str,
    report: Any = None,
    buffer: Any = None,
    task_id: Optional[str] = None,
    attempt_id: Optional[str] = None,
) -> dict[str, Any]:
    """Write the staged bytes only when the report names this snapshot and digest.

    A report for a different snapshot id does not authorize the write, even when
    the file digest matches. The hashes stage recorded must still match the
    files. A coding-agent task must already be COMMITTING, and the same attempt
    cannot write twice.
    """
    path = str(staged.get("path") or "")
    previous = str(staged.get("previous_hash") or "")
    new_hash = str(staged.get("new_hash") or "")
    from coding_v2.orchestrator import admit_task_action

    if not admit_task_action("commit"):
        return _result("failed", path=path, previous_hash=previous, new_hash=new_hash)
    wanted = (digest or "").strip().lower()
    payload = staged.get("new_bytes")
    report_digest, report_status = _report_digest(report)
    snap_id = str(staged.get("snapshot_id") or "").strip()
    snap = _snapshot_row(snap_id) if snap_id else None
    shown = _norm_rel(path)
    recorded = str((snap or {}).get("files", {}).get(shown) or "")
    if (
        staged.get("status") != "staged"
        or not live_write
        or not wanted
        or report_status != "passed"
        or report_digest != wanted
        or not snap_id
        or _report_snapshot_id(report) != snap_id
        or snap is None
        or str(snap.get("root") or "") != str(staged.get("root") or "")
        or recorded != previous
    ):
        return _result("rejected", path=path, previous_hash=previous, new_hash=new_hash)
    if not isinstance(payload, (bytes, bytearray)):
        return _result("rejected", path=path, previous_hash=previous, new_hash=new_hash)
    payload = bytes(payload)
    if wanted != new_hash.strip().lower() or _hash(payload) != wanted:
        return _result("rejected", path=path, previous_hash=previous, new_hash=new_hash)
    if task_id:
        from coding_v2.orchestrator import commit_allowed

        if not attempt_id or not commit_allowed(task_id, attempt_id, wanted):
            return _result("rejected", path=path, previous_hash=previous, new_hash=new_hash)
    if _buffer_conflict(path, payload, buffer):
        return _result("conflict", path=path, previous_hash=previous, new_hash=new_hash)
    stored_buffer = str((snap or {}).get("buffers", {}).get(shown) or "")
    if stored_buffer and stored_buffer != _hash(payload):
        return _result("conflict", path=path, previous_hash=previous, new_hash=new_hash)
    from config import patch_pipeline_v2_enabled

    if not patch_pipeline_v2_enabled():
        return _result("failed", path=path, previous_hash=previous, new_hash=new_hash)
    root = Path(str(staged.get("root") or ""))
    target = _target(root, path)
    created = bool(staged.get("created"))
    if target is None or (not created and not target.is_file()):
        return _result("rejected", path=path, previous_hash=previous, new_hash=new_hash)
    if created:
        if target.exists():
            try:
                current_hash = _hash(target.read_bytes()) if target.is_file() else ""
            except OSError:
                current_hash = ""
            return _result("conflict", path=path, previous_hash=previous, new_hash=current_hash or new_hash)
        try:
            if not _inside(root, target.parent):
                return _result("rejected", path=path, previous_hash=previous, new_hash=new_hash)
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            return _result("failed", path=path, previous_hash=previous, new_hash=new_hash)
        current = b""
    else:
        try:
            current = target.read_bytes()
        except OSError:
            return _result("failed", path=path, previous_hash=previous, new_hash=new_hash)
    if not created and (_hash(current) != previous or _hash(current) != recorded):
        return _result(
            "conflict",
            path=path,
            previous_hash=previous,
            new_hash=_hash(current),
        )
    if created and recorded != _hash(b""):
        return _result("rejected", path=path, previous_hash=previous, new_hash=new_hash)
    folder = _journal_dir(root)
    if folder is None:
        return _result("failed", path=path, previous_hash=previous, new_hash=new_hash)
    rollback_id = uuid.uuid4().hex
    before = folder / f"{rollback_id}.before"
    after = folder / f"{rollback_id}.after"
    meta_path = folder / f"{rollback_id}.json"
    try:
        tmp = folder / f"{rollback_id}.before.tmp"
        tmp.write_bytes(current)
        os.replace(tmp, before)
        after_tmp = folder / f"{rollback_id}.after.tmp"
        after_tmp.write_bytes(payload)
        os.replace(after_tmp, after)
        journaled = after.read_bytes()
        if _hash(journaled) != wanted:
            return _result("rejected", path=path, previous_hash=previous, new_hash=new_hash, rollback_id=rollback_id)
        payload = journaled
        meta = {
            "rollback_id": rollback_id,
            "path": path,
            "previous_hash": previous,
            "new_hash": new_hash,
            "created": created,
            "kind": "create" if created else "write",
            "rolled_back": False,
        }
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
    except OSError:
        return _result("failed", path=path, previous_hash=previous, new_hash=new_hash, rollback_id=rollback_id)
    record = {
        "rollback_id": rollback_id,
        "root": str(root),
        "path": path,
        "before": str(before),
        "meta": str(meta_path),
        "previous_hash": previous,
        "created": created,
        "kind": "create" if created else "write",
        "rolled_back": False,
    }
    with _LOCK:
        _JOURNAL[rollback_id] = record
    try:
        _replace(target, bytes(payload))
    except OSError:
        try:
            if _hash(target.read_bytes()) != previous:
                _replace(target, current)
        except OSError:
            pass
        return _result("failed", path=path, previous_hash=previous, new_hash=new_hash, rollback_id=rollback_id)
    if _hash(target.read_bytes()) != new_hash:
        try:
            _replace(target, current)
        except OSError:
            pass
        return _result("failed", path=path, previous_hash=previous, new_hash=new_hash, rollback_id=rollback_id)
    if task_id and attempt_id:
        from coding_v2.orchestrator import note_committed_attempt

        note_committed_attempt(task_id, attempt_id)
    return _result(
        "committed",
        path=path,
        previous_hash=previous,
        new_hash=new_hash,
        rollback_id=rollback_id,
        ok=True,
        snapshot_id=snap_id,
        task_id=str(task_id or ""),
        created=created,
    )


def rollback(rollback_id: str) -> dict[str, Any]:
    """Restore the pre-commit bytes. A second call does not write again."""
    key = (rollback_id or "").strip()
    with _LOCK:
        record = _JOURNAL.get(key)
        if record is None:
            return _result("rejected", rollback_id=key)
        if record.get("rolled_back"):
            return _result("noop", path=str(record.get("path") or ""), rollback_id=key, ok=True)
    target = _target(Path(str(record.get("root") or "")), str(record.get("path") or ""))
    if target is None:
        return _result("failed", path=str(record.get("path") or ""), rollback_id=key)
    try:
        if record.get("kind") == "create":
            if target.is_file():
                target.unlink()
        else:
            previous = Path(str(record.get("before") or "")).read_bytes()
            if record.get("kind") == "delete" and not target.parent.is_dir():
                target.parent.mkdir(parents=True, exist_ok=True)
            _replace(target, previous)
    except OSError:
        return _result("failed", path=str(record.get("path") or ""), rollback_id=key)
    with _LOCK:
        record["rolled_back"] = True
    try:
        meta_path = Path(str(record.get("meta") or ""))
        if meta_path.is_file():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["rolled_back"] = True
            meta_path.write_text(json.dumps(meta), encoding="utf-8")
    except (OSError, json.JSONDecodeError):
        pass
    return _result(
        "rolled_back",
        path=str(record.get("path") or ""),
        previous_hash=str(record.get("previous_hash") or ""),
        rollback_id=key,
        ok=True,
    )


def _combine_documents(commits: list[dict[str, Any]], paths: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
    """One proposal and one commit result for the files this apply wrote."""
    from coding_v2.contracts import ChangeProposal, CommitResult, ProposalEdit

    edits: list[ProposalEdit] = []
    snapshot_id = ""
    proposal_id = ""
    rollback_id = ""
    for item in commits:
        proposal = item.get("proposal") or {}
        snapshot_id = str(proposal.get("snapshot_id") or snapshot_id)
        proposal_id = str(proposal.get("id") or proposal_id)
        rollback_id = str((item.get("commit_result") or {}).get("rollback_id") or item.get("rollback_id") or rollback_id)
        for edit in proposal.get("edits") or []:
            edits.append(ProposalEdit.model_validate(edit))
    proposal = ChangeProposal(
        goal=proposal_id or "apply",
        id=proposal_id,
        snapshot_id=snapshot_id,
        edits=edits,
    )
    result = CommitResult(
        applied=True,
        summary="committed",
        status="committed",
        changed_files=list(paths),
        rollback_id=rollback_id,
    )
    return proposal.model_dump(), result.model_dump()


def _rollback_ids(ids: list[str]) -> None:
    for rollback_id in reversed(ids):
        if rollback_id:
            rollback(rollback_id)


def _journal_and_register(
    root: Path,
    path: str,
    current: bytes,
    *,
    kind: str,
    previous_hash: str,
    new_hash: str,
) -> Optional[dict[str, Any]]:
    folder = _journal_dir(root)
    if folder is None:
        return None
    rollback_id = uuid.uuid4().hex
    before = folder / f"{rollback_id}.before"
    meta_path = folder / f"{rollback_id}.json"
    try:
        tmp = folder / f"{rollback_id}.before.tmp"
        tmp.write_bytes(current)
        os.replace(tmp, before)
        meta_path.write_text(
            json.dumps(
                {
                    "rollback_id": rollback_id,
                    "path": path,
                    "previous_hash": previous_hash,
                    "new_hash": new_hash,
                    "kind": kind,
                    "rolled_back": False,
                }
            ),
            encoding="utf-8",
        )
    except OSError:
        return None
    record = {
        "rollback_id": rollback_id,
        "root": str(root),
        "path": path,
        "before": str(before),
        "meta": str(meta_path),
        "previous_hash": previous_hash,
        "kind": kind,
        "rolled_back": False,
    }
    with _LOCK:
        _JOURNAL[rollback_id] = record
    return record


def _delete_one(root: Path, rel_path: str, expected_hash: Optional[str], *, live_write: bool) -> dict[str, Any]:
    shown = (rel_path or "").replace("\\", "/")
    if not live_write:
        return _result("rejected", path=shown)
    target = _target(root, rel_path)
    if target is None or not target.is_file():
        return _result("rejected", path=shown)
    try:
        current = target.read_bytes()
    except OSError:
        return _result("failed", path=shown)
    previous = _hash(current)
    wanted = (expected_hash or "").strip().lower()
    if wanted and wanted != previous:
        return _result("conflict", path=shown, previous_hash=previous, new_hash=previous)
    record = _journal_and_register(
        root, shown, current, kind="delete", previous_hash=previous, new_hash=""
    )
    if record is None:
        return _result("failed", path=shown, previous_hash=previous)
    try:
        target.unlink()
    except OSError:
        return _result("failed", path=shown, previous_hash=previous, rollback_id=str(record["rollback_id"]))
    return _result("committed", path=shown, previous_hash=previous, rollback_id=str(record["rollback_id"]), ok=True)


def apply_files(
    root: str | Path,
    items: list[dict[str, Any]],
    *,
    live_write: bool = True,
    buffer: Any = None,
) -> dict[str, Any]:
    """Commit each file in order. A conflict rolls back this call and stops."""
    base = Path(root)
    done: list[str] = []
    written: list[str] = []
    committed: list[dict[str, Any]] = []
    reports: list[Any] = []
    for item in items:
        rel = str(item.get("path") or "").replace("\\", "/")
        if item.get("delete"):
            done_one = _delete_one(base, rel, item.get("expected_hash"), live_write=live_write)
        else:
            payload = item.get("new_bytes")
            if not isinstance(payload, (bytes, bytearray)):
                payload = b""
            staged = stage(
                base,
                rel,
                payload,
                item.get("expected_hash"),
                allow_create=bool(item.get("create")),
                buffer=buffer,
            )
            if staged.get("status") != "staged":
                _rollback_ids(done)
                return {
                    "ok": False,
                    "status": staged.get("status") or "rejected",
                    "path": rel,
                    "paths": [],
                    "rollback_ids": done,
                    "proposal": staged.get("proposal"),
                    "commit_result": staged.get("commit_result"),
                }
            from coding_v2.verify import live_verification_report

            report = live_verification_report(base, staged)
            reports.append(report)
            done_one = commit(
                staged,
                live_write=live_write,
                digest=str(staged.get("new_hash") or ""),
                report=report,
                buffer=buffer,
            )
        if done_one.get("status") != "committed":
            _rollback_ids(done)
            return {
                "ok": False,
                "status": done_one.get("status") or "failed",
                "path": rel,
                "paths": [],
                "rollback_ids": done,
                "proposal": done_one.get("proposal"),
                "commit_result": done_one.get("commit_result"),
                "outcome": "conflict" if done_one.get("status") == "conflict" else "failed",
            }
        done.append(str(done_one.get("rollback_id") or ""))
        written.append(rel)
        committed.append(done_one)
    proposal, commit_result = _combine_documents(committed, written)
    from coding_v2.verify import outcome_for_report

    words = [outcome_for_report(report) for report in reports]
    outcome = "verified" if words and all(word == "verified" for word in words) else "unverified"
    return {
        "ok": True,
        "status": "committed",
        "path": "",
        "paths": written,
        "rollback_ids": done,
        "proposal": proposal,
        "commit_result": commit_result,
        "outcome": outcome,
    }


def path_inside_workspace(root: str | Path, rel_path: str) -> bool:
    """True when this relative path stays inside the workspace, even if the file is new."""
    return _target(Path(root), rel_path) is not None


def linked_write_rel(root: str | Path, rel_path: str) -> str:
    """Relative path when this request lands in the linked project. Empty otherwise."""
    raw = (rel_path or "").strip()
    base_text = str(root or "").strip()
    if not raw or not base_text:
        return ""
    path = Path(raw)
    if path.is_absolute():
        try:
            rel = path.expanduser().resolve().relative_to(Path(base_text).expanduser().resolve())
        except (OSError, ValueError):
            return ""
        text = rel.as_posix()
        if not text or text == "." or ".." in rel.parts:
            return ""
        return text
    folded = raw.replace("\\", "/")
    if folded.startswith("/") or ".." in Path(folded).parts:
        return ""
    return folded


def existing_workspace_file(root: str | Path, rel_path: str) -> bool:
    """True when this relative path is a file inside the workspace."""
    target = _target(Path(root), rel_path)
    return target is not None and target.is_file()


def _save_kind(status: str) -> str:
    if status == "committed":
        return "durable_disk_write"
    if status == "conflict":
        return "conflict"
    return "failed"


def apply_workspace_replace(
    root: str | Path,
    rel_path: str,
    content: str,
    *,
    mode: str,
    buffer: Any = None,
    on_disk: bool = True,
) -> dict[str, Any]:
    """PUT /workspace/file for an existing file: stage, verify, then commit.

    Ask, Plan, and Architect do not live-write. Draft and Agent may commit
    here because this call is the explicit apply.
    """
    from coding_v2.policy import permission_policy_for_mode

    shown = (rel_path or "").replace("\\", "/")
    if not on_disk:
        return {
            "ok": False,
            "status": "preview",
            "save_kind": "preview_only",
            "path": shown,
            "error": "",
        }
    policy = permission_policy_for_mode(mode)
    if policy.mode in {"ask", "plan", "architect"}:
        refused = _result("rejected", path=shown)
        return {
            "ok": False,
            "status": "rejected",
            "save_kind": "failed",
            "blocked": True,
            "path": shown,
            "error": "This mode does not write the live workspace.",
            "proposal": refused.get("proposal"),
            "commit_result": refused.get("commit_result"),
        }
    if _target(Path(root), shown) is None:
        return {
            "ok": False,
            "status": "rejected",
            "save_kind": "failed",
            "path": shown,
            "error": "That path is outside the workspace.",
        }
    text = content if isinstance(content, str) else str(content or "")
    creating = not existing_workspace_file(root, shown)
    staged = stage(root, shown, text.encode("utf-8"), None, allow_create=creating, buffer=buffer)
    if staged.get("status") != "staged":
        status = str(staged.get("status") or "rejected")
        return {
            "ok": False,
            "status": status,
            "save_kind": _save_kind(status),
            "path": shown,
            "error": status,
        }
    from coding_v2.verify import live_verification_report

    report = live_verification_report(root, staged)
    done = commit(
        staged,
        live_write=True,
        digest=str(staged.get("new_hash") or ""),
        report=report,
        buffer=buffer,
    )
    out = dict(done)
    kind = _save_kind(str(done.get("status") or ""))
    out["save_kind"] = kind
    out["ok"] = kind == "durable_disk_write"
    out["error"] = "" if out["ok"] else str(done.get("status") or "failed")
    return out
