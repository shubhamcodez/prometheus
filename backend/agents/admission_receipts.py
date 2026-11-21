"""S1 conflict / denial receipts for shared admission (search + coding patch).

Master Spec §20.2 S1 Go needs crash/reconnect/conflict/denial correct on the
true admission boundary — not a policy unit check that HTTP/coding can bypass.

Receipts are typed and stable:

- ``AuthorizationDenied`` — gateway / shared write-gate refusal (Ask, unattended, …)
- ``RevisionConflict`` — live tree diverged under a staged coding patch
- ``IdempotentReplay`` — reconnect with the same run_id; exactly-once chat commit

Search (read-only) and one coding patch share ``admit_write_kind`` for any write
and this receipt schema for evidence. Launch-slice transport adapters
(schedule wake / peer ask / custom-agent routine) enroll via
``agents.admission.enroll_internal_transport`` — see
``docs/release/s1-transport-enrollment.md``. Full TaskSpec/SQLite outbox and
leap/Actions remain separate S1 residuals.
"""
from __future__ import annotations

from typing import Any, Optional

RECEIPT_SCHEMA = 1

SURFACE_SEARCH = "search-memory"
SURFACE_CODING = "coding_patch"


def denial_receipt(
    blocked: dict[str, Any],
    *,
    surface: str,
    path: str = "",
) -> dict[str, Any]:
    """Normalize a gateway / deny_if_blocked payload into an AuthorizationDenied receipt."""
    payload = dict(blocked or {})
    out: dict[str, Any] = {
        "ok": False,
        "outcome": "denied",
        "receipt": "AuthorizationDenied",
        "surface": (surface or "").strip() or "unknown",
        "blocked": True,
        "kind": str(payload.get("kind") or "workspace_write"),
        "effect_class": str(payload.get("effect_class") or ""),
        "gateway": bool(payload.get("gateway")),
        "error": str(payload.get("error") or "Not authorized."),
        "schema": RECEIPT_SCHEMA,
    }
    if payload.get("run_mode"):
        out["run_mode"] = payload["run_mode"]
    if payload.get("unattended"):
        out["unattended"] = True
    if payload.get("revoked"):
        out["revoked"] = True
    if path:
        out["path"] = path
    return out


def conflict_receipt(
    *,
    surface: str,
    path: str = "",
    detail: str = "",
    previous_hash: str = "",
    new_hash: str = "",
) -> dict[str, Any]:
    """Revision / live-tree conflict — never report as verified or committed."""
    out: dict[str, Any] = {
        "ok": False,
        "outcome": "conflict",
        "receipt": "RevisionConflict",
        "surface": (surface or "").strip() or "unknown",
        "conflict": True,
        "status": "conflict",
        "save_kind": "conflict",
        "error": detail or "conflict",
        "schema": RECEIPT_SCHEMA,
    }
    if path:
        out["path"] = path
    if previous_hash:
        out["previous_hash"] = previous_hash
    if new_hash:
        out["new_hash"] = new_hash
    return out


def replay_receipt(
    *,
    surface: str,
    run_id: str = "",
    chat_id: str = "",
) -> dict[str, Any]:
    """Reconnect with the same run_id — durable commit already exists."""
    out: dict[str, Any] = {
        "ok": True,
        "outcome": "replay",
        "receipt": "IdempotentReplay",
        "surface": (surface or "").strip() or "unknown",
        "deduped": True,
        "server_committed": True,
        "schema": RECEIPT_SCHEMA,
    }
    if run_id:
        out["run_id"] = run_id
    if chat_id:
        out["chat_id"] = chat_id
    return out


def attach_search_replay_receipt(payload: dict[str, Any], *, surface: str = SURFACE_SEARCH) -> dict[str, Any]:
    """If the surface pair was idempotent-replayed, stamp the typed receipt."""
    out = dict(payload or {})
    user = out.get("user_message") if isinstance(out.get("user_message"), dict) else {}
    assistant = out.get("assistant_message") if isinstance(out.get("assistant_message"), dict) else {}
    if not (user.get("deduped") or assistant.get("deduped")):
        if "outcome" not in out:
            out["outcome"] = "committed" if out.get("server_committed") else "ok"
            out["receipt"] = "SearchCommitted"
            out["surface"] = surface
            out["schema"] = RECEIPT_SCHEMA
        return out
    stamp = replay_receipt(
        surface=surface,
        run_id=str(out.get("run_id") or ""),
        chat_id=str(out.get("chat_id") or ""),
    )
    out.update(stamp)
    return out


def admit_coding_patch_write(
    root: str,
    rel_path: str,
    content: str,
    *,
    mode: Optional[str] = None,
    buffer: Any = None,
    on_disk: bool = True,
) -> dict[str, Any]:
    """One coding patch through shared write-gate then journaled replace.

    Order: ``admit_write_kind("workspace_write")`` (gateway when product-on) →
    ``apply_workspace_replace``. Ask/Plan/Architect denials and live-tree
    conflicts become typed receipts; success keeps the patch commit payload.
    """
    from agents.admission import admit_write_kind
    from coding_v2.patches import apply_workspace_replace

    shown = (rel_path or "").replace("\\", "/")
    blocked = admit_write_kind("workspace_write")
    if blocked:
        return denial_receipt(blocked, surface=SURFACE_CODING, path=shown)

    if mode is None:
        try:
            from config import get_run_mode

            mode = get_run_mode()
        except Exception:
            mode = "ask"

    raw = apply_workspace_replace(
        root,
        shown,
        content,
        mode=str(mode or "ask"),
        buffer=buffer,
        on_disk=on_disk,
    )
    return normalize_coding_patch_result(raw, path=shown, mode=str(mode or ""))


def admit_coding_patch_commit(
    staged: dict[str, Any],
    *,
    digest: str,
    report: Any,
    buffer: Any = None,
    live_write: bool = True,
    task_id: str = "",
    attempt_id: str = "",
) -> dict[str, Any]:
    """Commit a previously staged patch through the shared write-gate (conflict oracle)."""
    from agents.admission import admit_write_kind
    from coding_v2.patches import commit

    shown = str((staged or {}).get("path") or "")
    blocked = admit_write_kind("workspace_write")
    if blocked:
        return denial_receipt(blocked, surface=SURFACE_CODING, path=shown)

    done = commit(
        staged,
        live_write=live_write,
        digest=digest,
        report=report,
        buffer=buffer,
        task_id=task_id or None,
        attempt_id=attempt_id or None,
    )
    return normalize_coding_patch_result(done, path=shown)


def normalize_coding_patch_result(
    raw: dict[str, Any],
    *,
    path: str = "",
    mode: str = "",
) -> dict[str, Any]:
    """Map patch engine status into S1 receipt fields without losing engine keys."""
    out = dict(raw or {})
    shown = path or str(out.get("path") or "")
    status = str(out.get("status") or out.get("save_kind") or "").lower()

    if out.get("blocked") or (
        status == "rejected"
        and (
            "does not write" in str(out.get("error") or "").lower()
            or (mode or "").lower() in {"ask", "plan", "architect"}
        )
    ):
        blocked = {
            "kind": "workspace_write",
            "effect_class": "local_write",
            "error": out.get("error") or "Not authorized.",
            "gateway": bool(out.get("gateway")),
            "run_mode": mode or out.get("run_mode") or "",
        }
        receipt = denial_receipt(blocked, surface=SURFACE_CODING, path=shown)
        receipt.update({k: v for k, v in out.items() if k not in receipt})
        receipt["ok"] = False
        receipt["outcome"] = "denied"
        receipt["receipt"] = "AuthorizationDenied"
        receipt["blocked"] = True
        return receipt

    if status == "conflict" or out.get("save_kind") == "conflict":
        receipt = conflict_receipt(
            surface=SURFACE_CODING,
            path=shown,
            detail=str(out.get("error") or "Live file changed under the staged patch."),
            previous_hash=str(out.get("previous_hash") or ""),
            new_hash=str(out.get("new_hash") or ""),
        )
        for key, val in out.items():
            if key not in receipt:
                receipt[key] = val
        receipt["ok"] = False
        receipt["outcome"] = "conflict"
        receipt["receipt"] = "RevisionConflict"
        receipt["conflict"] = True
        return receipt

    if out.get("ok") or status == "committed":
        out.setdefault("outcome", "committed")
        out.setdefault("receipt", "PatchCommitted")
        out.setdefault("surface", SURFACE_CODING)
        out.setdefault("schema", RECEIPT_SCHEMA)
        return out

    out.setdefault("outcome", "failed")
    out.setdefault("receipt", "PatchFailed")
    out.setdefault("surface", SURFACE_CODING)
    out.setdefault("schema", RECEIPT_SCHEMA)
    out["ok"] = False
    return out


def run_admitted_search_memory_turn(
    chat_id: Optional[str],
    query: str,
    *,
    run_id: str = "",
    limit: int = 30,
) -> dict[str, Any]:
    """Read-only search through shared admission evidence + durable commit.

    Search does not request ``workspace_write``. A reconnect with the same
    ``run_id`` returns ``IdempotentReplay`` (exactly-once chat pair).
    """
    from memory.surface_turns import run_search_memory_turn

    # Prove the shared write-gate entry is the same callable coding uses; a
    # read-only surface must not need a write admit to proceed.
    from agents.admission import admit_write_kind

    _ = admit_write_kind  # imported for boundary clarity / monkeypatch hooks in tests

    out = run_search_memory_turn(chat_id, query, run_id=run_id, limit=limit)
    return attach_search_replay_receipt(out, surface=SURFACE_SEARCH)
