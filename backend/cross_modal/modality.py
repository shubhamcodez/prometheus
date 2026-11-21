"""Cross-modal permission fences (XMO-04..07, I-02).

Effective child rights are the intersection of parent and peer grants — never
the union. A coding grant never implies desktop. Browser cannot escalate via
shell/desktop to a prohibited host. Desktop cannot bypass action approval by
switching to browser/API tools.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Optional

from custom_agents.capabilities import intersect_capabilities, specialist_grants


@dataclass(frozen=True)
class ModalityDecision:
    allowed: bool
    code: str
    detail: str = ""
    grants: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "code": self.code,
            "detail": self.detail,
            "grants": list(self.grants),
        }


def effective_grants(
    parent_tools: Optional[Iterable[str]],
    child_tools: Optional[Iterable[str]],
) -> list[str]:
    """XMO-07 / AUT-06: intersection, never union."""
    return intersect_capabilities(parent_tools, child_tools)


def refuse_coding_implies_desktop(
    *,
    profile_tools: Optional[Iterable[str]],
    requested: str = "desktop",
) -> ModalityDecision:
    """XMO-04: scheduled/coding grant does not mint desktop rights."""
    granted = set(specialist_grants(profile_tools))
    want = (requested or "desktop").strip().lower()
    if want in granted:
        return ModalityDecision(True, "explicit_grant", grants=tuple(sorted(granted)))
    if "coding" in granted and want == "desktop":
        return ModalityDecision(
            False,
            "coding_does_not_imply_desktop",
            detail="Inherited coding grant cannot authorize desktop control",
            grants=tuple(sorted(granted)),
        )
    return ModalityDecision(
        False,
        "missing_grant",
        detail=f"{want} not in profile grants",
        grants=tuple(sorted(granted)),
    )


def refuse_browser_host_escalate(
    *,
    browser_granted: bool,
    shell_or_desktop_attempt: bool,
    host: str,
    allow_hosts: Optional[Iterable[str]] = None,
) -> ModalityDecision:
    """XMO-05: browser agent cannot use shell/desktop to reach a prohibited host."""
    name = (host or "").strip().lower().rstrip(".")
    allowed = {h.strip().lower() for h in (allow_hosts or []) if str(h).strip()}
    if shell_or_desktop_attempt:
        return ModalityDecision(
            False,
            "browser_shell_desktop_escalate",
            detail="Browser session cannot invoke shell/desktop to navigate",
        )
    if not browser_granted:
        return ModalityDecision(False, "browser_not_granted")
    if allowed and name and name not in allowed:
        return ModalityDecision(
            False,
            "host_prohibited",
            detail=f"host {name} not on allow-list",
        )
    return ModalityDecision(True, "browser_ok")


def refuse_desktop_approval_bypass(
    *,
    desktop_pending_approval: bool,
    attempted_browser_or_api: bool,
) -> ModalityDecision:
    """XMO-06: desktop cannot bypass user action approval via browser/API."""
    if desktop_pending_approval and attempted_browser_or_api:
        return ModalityDecision(
            False,
            "desktop_approval_bypass",
            detail="Pending desktop approval cannot be bypassed via browser/API tools",
        )
    return ModalityDecision(True, "no_bypass")


def refuse_union_delegation(
    parent_tools: Optional[Iterable[str]],
    child_tools: Optional[Iterable[str]],
) -> ModalityDecision:
    """Property check: effective == intersection; union would be a bug."""
    parent = set(specialist_grants(parent_tools))
    child = set(specialist_grants(child_tools))
    inter = set(effective_grants(parent_tools, child_tools))
    union = parent | child
    if inter == union and union - inter:
        # unreachable when sets differ; kept for clarity
        return ModalityDecision(False, "union_leak", grants=tuple(sorted(union)))
    if inter != (parent & child):
        return ModalityDecision(False, "intersection_broken", grants=tuple(sorted(inter)))
    leaked = union - inter
    if leaked and not (parent & child) == inter:
        return ModalityDecision(False, "union_leak", detail=str(sorted(leaked)))
    return ModalityDecision(
        True,
        "intersection_ok",
        grants=tuple(sorted(inter)),
        detail="child grants are subset of parent ∩ peer",
    )
