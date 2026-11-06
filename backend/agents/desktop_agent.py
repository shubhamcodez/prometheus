"""Desktop agent: general computer-use (screenshot → ground → act → verify)."""
from typing import Optional

from agents.computer_use.actions import execute_action as _execute
from agents.computer_use.budget import implied_duration, parse_duration, steps_for_budget
from agents.computer_use.loop import run_computer_use_loop
from agents.computer_use.perception import capture_screen


def capture_screen_base64() -> str:
    return capture_screen().b64


def capture_screen_with_size() -> tuple[str, int, int]:
    shot = capture_screen()
    return shot.b64, shot.width, shot.height


def execute_action(action: dict) -> Optional[str]:
    return _execute(action)


def _approval_goal(goal: Optional[str]) -> str:
    """User-facing goal for the approval card, without harness or skills text (QA-41)."""
    text = goal or ""
    for marker in (" Wait for confirmation", " Confirm the first desktop action", "\n\nWORKSPACE SKILLS", "\nWORKSPACE SKILLS", "ACTIVE SKILLS", "You are a subagent", " First desktop action waits"):
        k = text.find(marker)
        if k > 0:
            text = text[:k]
    return text.strip()


def run_desktop_agent(
    goal: str,
    max_steps: int = 25,
    on_step=None,
    api_key: Optional[str] = None,
    provider: str = "openai",
    duration_sec: Optional[float] = None,
    run_id: Optional[str] = None,
    chat_id: Optional[str] = None,
) -> str:
    if api_key is None:
        from config import get_llm_api_key

        api_key = get_llm_api_key()

    from agents.hitl import require_desktop_armed

    armed_err = require_desktop_armed()
    if armed_err:
        if on_step:
            on_step(0, armed_err, "permission", armed_err, None, True, screenshot_base64=None)
        return armed_err

    from agents.hitl import enqueue_approval, grant_desktop_input, needs_approval

    if duration_sec is None:
        _g = _approval_goal(goal)  # QA-47: skip injected skills/context
        duration_sec = parse_duration(_g) or implied_duration(_g)
    if duration_sec:
        max_steps = max(max_steps, steps_for_budget(duration_sec, max_steps))

    approved_note = [False]

    def _run() -> str:
        with grant_desktop_input():
            # QA-43: the loop must not plan a "wait for confirmation" step; the user already approved.
            loop_goal = _approval_goal(goal) or (goal or "")
            if approved_note[0]:
                loop_goal += (
                    "\n\nThe user already confirmed desktop input for this run in the app. "
                    "Do not wait for or ask for more confirmation; start acting now."
                )
            return run_computer_use_loop(
                loop_goal,
                api_key=api_key,
                provider=provider,
                max_steps=max_steps,
                duration_sec=duration_sec,
                on_step=on_step,
                run_id=run_id,
            )

    def _run_approved() -> str:
        approved_note[0] = True
        return _run()

    # QA-44: screen input is high impact, so it asks at every autonomy level (Settings: "screen clicks still ask you first").
    if needs_approval("high_impact"):
        pending = enqueue_approval(
            kind="desktop",
            summary=f"Desktop input: {_approval_goal(goal)[:300]}",
            args={"goal": (goal or "")[:500]},
            chat_id=chat_id,
            execute=_run_approved,
        )
        msg = f"Awaiting user confirmation before desktop input. Approval {pending['id']}."
        if on_step:
            on_step(0, msg, "permission", msg, None, True, screenshot_base64=None)
        return msg

    return _run()
