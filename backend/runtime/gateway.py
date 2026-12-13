"""Central capability gateway (V5 I-01 / I-02 / PR-05).

Product-on for 0.2.0: the gateway is **on** by default (packaged/release and
settings default). Effectful adapters call ``check_effect`` / ``authorize``
before the side effect. The gateway re-checks run mode, unattended ceiling, and
revocations, and returns a typed allow/deny.

Operator rollback: ``PROMETHEUS_CAPABILITY_GATEWAY=0`` or Settings
``capability_gateway: false`` restores the legacy ``deny_if_blocked`` path.
Turning the gateway off does **not** widen Ask/Plan or unattended power.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Optional

from runtime.effects import EffectClass, classify_effect
from runtime.revocation import current_epoch, revocation_blocks


def capability_gateway_enabled() -> bool:
    """Delegate to config so packaged defaults and settings stay single-sourced."""
    try:
        from config import capability_gateway_enabled as _cfg_enabled

        return bool(_cfg_enabled())
    except Exception:
        # Fail toward product-on when config is unavailable; env=0 still forces off.
        raw = (os.environ.get("PROMETHEUS_CAPABILITY_GATEWAY") or "").strip().lower()
        if raw in ("0", "false", "no", "off"):
            return False
        if raw in ("1", "true", "yes", "on"):
            return True
        return True


@dataclass(frozen=True)
class AuthDecision:
    allowed: bool
    kind: str
    effect_class: EffectClass
    reason: str = ""
    run_mode: str = ""
    unattended: bool = False
    revoked: bool = False
    gateway: bool = True
    source: str = ""
    grant_epoch: int = 0
    extra: dict[str, Any] = field(default_factory=dict)

    def as_blocked_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": False,
            "blocked": True,
            "kind": self.kind,
            "effect_class": self.effect_class.value,
            "error": self.reason or "Not authorized.",
            "gateway": True,
        }
        if self.run_mode:
            payload["run_mode"] = self.run_mode
        if self.unattended:
            payload["unattended"] = True
        if self.revoked:
            payload["revoked"] = True
        if self.source:
            payload["source"] = self.source
        if self.extra:
            payload.update(self.extra)
        return payload


def authorize(
    kind: str,
    *,
    source: str = "",
    risk: str | None = None,
    grant_epoch: int | None = None,
) -> AuthDecision:
    """Typed allow/deny for one capability kind (I-01 entry)."""
    from agents.execution_policy import evaluate_kind, is_unattended, mode_label

    k = (kind or "").strip().lower() or "unknown"
    effect = classify_effect(k, risk=risk)
    mode = mode_label()
    unattended = is_unattended()
    epoch = current_epoch() if grant_epoch is None else int(grant_epoch)

    revoked = revocation_blocks(k, grant_epoch=grant_epoch)
    if revoked:
        return AuthDecision(
            allowed=False,
            kind=k,
            effect_class=effect,
            reason=revoked,
            run_mode=mode,
            unattended=unattended,
            revoked=True,
            source=source,
            grant_epoch=epoch,
        )

    err = evaluate_kind(k)
    if err:
        return AuthDecision(
            allowed=False,
            kind=k,
            effect_class=effect,
            reason=err,
            run_mode=mode,
            unattended=unattended,
            source=source,
            grant_epoch=epoch,
        )

    return AuthDecision(
        allowed=True,
        kind=k,
        effect_class=effect,
        run_mode=mode,
        unattended=unattended,
        source=source,
        grant_epoch=epoch,
    )


def authorize_mcp(*, source: str = "mcp") -> AuthDecision:
    """Authorize a plugin/MCP call (same ceiling as mcp_call_block)."""
    from agents.execution_policy import evaluate_mcp_call, is_unattended, mode_label

    effect = classify_effect("mcp")
    mode = mode_label()
    unattended = is_unattended()
    epoch = current_epoch()

    revoked = revocation_blocks("mcp")
    if revoked:
        return AuthDecision(
            allowed=False,
            kind="mcp",
            effect_class=effect,
            reason=revoked,
            run_mode=mode,
            unattended=unattended,
            revoked=True,
            source=source,
            grant_epoch=epoch,
        )

    blocked = evaluate_mcp_call()
    if blocked:
        return AuthDecision(
            allowed=False,
            kind="mcp",
            effect_class=effect,
            reason=str(blocked.get("error") or "Plugins are not available."),
            run_mode=str(blocked.get("run_mode") or mode),
            unattended=bool(blocked.get("unattended") or unattended),
            source=source,
            grant_epoch=epoch,
            extra={key: val for key, val in blocked.items() if key not in {"ok", "blocked", "error", "run_mode"}},
        )

    return AuthDecision(
        allowed=True,
        kind="mcp",
        effect_class=effect,
        run_mode=mode,
        unattended=unattended,
        source=source,
        grant_epoch=epoch,
    )


def check_effect(
    kind: str,
    *,
    source: str = "",
    risk: str | None = None,
    grant_epoch: int | None = None,
) -> Optional[dict[str, Any]]:
    """Adapter entry: None if allowed, else a blocked payload.

    Flag off → legacy ``deny_if_blocked`` (parity).
    Flag on → gateway ``authorize``.
    """
    if not capability_gateway_enabled():
        from agents.execution_policy import deny_if_blocked_legacy

        return deny_if_blocked_legacy(kind)

    decision = authorize(kind, source=source, risk=risk, grant_epoch=grant_epoch)
    if decision.allowed:
        return None
    return decision.as_blocked_dict()


def check_mcp(*, source: str = "mcp") -> Optional[dict[str, Any]]:
    """Adapter entry for MCP/plugin calls."""
    if not capability_gateway_enabled():
        from agents.execution_policy import mcp_call_block_legacy

        return mcp_call_block_legacy()

    decision = authorize_mcp(source=source)
    if decision.allowed:
        return None
    return decision.as_blocked_dict()


def authorize_action(
    action_id: str,
    *,
    source: str = "",
    grant_epoch: int | None = None,
    idempotency_key: str = "",
    enforce_ledger: bool = False,
) -> AuthDecision:
    """Fine-grained ActionSpec authorization through the Unified Action Ontology."""
    from ontology.actions import authorize_action as _ont_authorize_action

    return _ont_authorize_action(
        action_id,
        source=source,
        grant_epoch=grant_epoch,
        idempotency_key=idempotency_key,
        enforce_ledger=enforce_ledger,
    )


def check_action(
    action_id: str,
    *,
    source: str = "",
    grant_epoch: int | None = None,
    idempotency_key: str = "",
    enforce_ledger: bool = False,
) -> Optional[dict[str, Any]]:
    """Adapter entry for typed ActionSpec checks: None if allowed, else blocked dict."""
    decision = authorize_action(
        action_id,
        source=source,
        grant_epoch=grant_epoch,
        idempotency_key=idempotency_key,
        enforce_ledger=enforce_ledger,
    )
    if decision.allowed:
        return None
    return decision.as_blocked_dict()
