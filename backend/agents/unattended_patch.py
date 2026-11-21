"""S2 — unattended coding patches stage for approval; never live-publish.

Master Spec §20.2 S2: scheduled / unattended work may produce a candidate
patch, but the live tree is untouched until exact HITL approval. F06 still
denies ambient ``workspace_write`` under the unattended ceiling; this helper
is the explicit AA-09 staging path (isolated candidate → approval → publish).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional


def stage_unattended_coding_patch_for_approval(
    root: str,
    rel_path: str,
    content: str,
    *,
    chat_id: str = "",
    mode: str = "agent",
) -> dict[str, Any]:
    """Hold a scheduled coding patch for exact approval; do not mutate live files.

    Requires an active unattended scope (schedule wake / routine). Approve runs
    the shared ``admit_coding_patch_write`` gate under an attended confirm.
    """
    from agents.execution_policy import is_unattended, unattended_scope
    from agents.hitl import enqueue_approval

    shown = (rel_path or "").replace("\\", "/").lstrip("/")
    if not shown:
        return {
            "ok": False,
            "outcome": "denied",
            "receipt": "AuthorizationDenied",
            "blocked": True,
            "error": "path required",
            "unattended": True,
        }
    if not is_unattended():
        return {
            "ok": False,
            "outcome": "denied",
            "receipt": "AuthorizationDenied",
            "blocked": True,
            "error": "stage_unattended_coding_patch_for_approval requires unattended scope",
        }

    base = Path(root)
    live = base / shown
    before = live.read_bytes() if live.is_file() else None
    held_content = content if isinstance(content, str) else str(content or "")
    held_mode = str(mode or "agent")
    held_root = str(base)

    def _apply_on_approve() -> dict[str, Any]:
        # Human confirm is attended — leave the unattended ceiling for the apply.
        with unattended_scope(False):
            from agents.admission_receipts import admit_coding_patch_write

            return admit_coding_patch_write(
                held_root,
                shown,
                held_content,
                mode=held_mode,
            )

    pending = enqueue_approval(
        kind="coding_patch",
        summary=f"Scheduled coding patch: {shown}",
        args={
            "root": held_root,
            "path": shown,
            "content": held_content,
            "mode": held_mode,
            "staged_unattended": True,
        },
        chat_id=chat_id or None,
        execute=_apply_on_approve,
    )

    after = live.read_bytes() if live.is_file() else None
    live_unchanged = before == after
    return {
        "ok": False,
        "pending_approval": True,
        "approval_id": str(pending.get("id") or ""),
        "outcome": "staged_for_approval",
        "receipt": "UnattendedPatchStaged",
        "surface": "coding_patch",
        "unattended": True,
        "path": shown,
        "live_unchanged": live_unchanged,
        "error": "Awaiting user confirmation in the Prometheus window.",
    }


def unattended_live_write_blocked(
    root: str,
    rel_path: str,
    content: str,
    *,
    mode: Optional[str] = None,
) -> dict[str, Any]:
    """Oracle helper: ambient unattended ``admit_coding_patch_write`` must deny live write."""
    from agents.admission_receipts import admit_coding_patch_write
    from agents.execution_policy import is_unattended

    if not is_unattended():
        return {
            "ok": False,
            "error": "unattended_live_write_blocked requires unattended scope",
            "blocked": True,
        }
    return admit_coding_patch_write(root, rel_path, content, mode=mode)
