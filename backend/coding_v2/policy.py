"""Run-mode permission policy. Coding mode and model text do not change it."""
from __future__ import annotations

from agents.lifecycles.mode import RunMode, parse_run_mode, run_mode_blocks_writes
from coding_v2.contracts import PermissionPolicy

_PROMPT_CLIP = 20_000


def clip_coding_prompt(text: str, limit: int = _PROMPT_CLIP) -> str:
    """Shorten prompt text. This does not read or change a permission policy."""
    raw = str(text or "")
    if len(raw) <= limit:
        return raw
    return raw[:limit].rstrip() + "\n\n…"


def begin_coding_turn(
    mode: object,
    message: str = "",
    project_context: str = "",
) -> tuple[PermissionPolicy, str, str]:
    """Build the policy from the run mode, then clip the message and snapshot.

    The returned policy is the object from the mode. It is not parsed out of
    the clipped text.
    """
    policy = permission_policy_for_mode(mode)
    return policy, clip_coding_prompt(message), clip_coding_prompt(project_context)


def permission_policy_for_mode(mode: object) -> PermissionPolicy:
    """Permissions for one composer mode.

    Ask, Plan, and Architect already block shell, so execute stays off.
    Draft and Agent do not get a wider execute bit than that existing gate.
    Network and paths outside the linked workspace stay denied for every mode.
    """
    parsed = parse_run_mode(mode, default=RunMode.ASK)
    return PermissionPolicy(
        mode=parsed.value,
        read_repo=True,
        execute_commands=not run_mode_blocks_writes(parsed),
        stage_edits=parsed in {RunMode.DRAFT, RunMode.AGENT},
        modify_live_repo=parsed == RunMode.AGENT,
        network_external=False,
    )
