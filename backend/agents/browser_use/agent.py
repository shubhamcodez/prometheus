"""Open a page and run the browser loop. Ask and Plan never reach it."""
from __future__ import annotations

import re
from typing import Optional

_URL_RE = re.compile(r"(sandbox://\S+|https?://\S+)", re.I)


# QA-46: "open youtube.com" had no scheme, so the goal fell through to the
# offline practice sandbox whenever its context mentioned "sandbox".
_BARE_HOST_RE = re.compile(
    r"(?<![\w@/.-])((?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|dev|ai|edu|gov|co|uk|in|de|tv|app)(?:/[^\s'\")]*)?)(?![\w-])",
    re.I,
)


def _first_url(text: str) -> str:
    match = _URL_RE.search(text or "")
    if match:
        return match.group(1).rstrip(").,'\"")
    bare = _BARE_HOST_RE.search(text or "")
    return ("https://" + bare.group(1).rstrip(").,'\"")) if bare else ""


def open_session(goal: str, start_url: Optional[str] = None):
    url = (start_url or _first_url(goal) or "").strip()
    if url.lower().startswith("sandbox://") or (not url and "sandbox" in (goal or "").lower()):
        from .sandbox import SandboxSession

        session = SandboxSession()
        if url.lower().startswith("sandbox://"):
            session.goto(url)
        return session
    from .playwright_session import PlaywrightSession

    session = PlaywrightSession()
    if url:
        from tools.web_research import host_resolves_public

        if url.lower().startswith(("http://", "https://")) and not host_resolves_public(url):
            return session
        session.goto(url)
    return session


def run_browser_agent(
    goal: str,
    max_steps: int = 12,
    on_step=None,
    api_key: Optional[str] = None,
    provider: str = "openai",
    run_id: Optional[str] = None,
    chat_id: Optional[str] = None,
    session=None,
    start_url: Optional[str] = None,
    planner=None,
    *,
    prefer_coding_preview: bool = True,
) -> str:
    from agents.execution_policy import assert_allowed

    blocked = assert_allowed("browser")
    if blocked:
        if on_step:
            on_step(0, blocked, "permission", blocked, None, True, screenshot_base64=None)
        return blocked

    # S3 product wire: coding→preview handoff verifies in-process (no Playwright Go).
    if prefer_coding_preview and run_id:
        try:
            from cross_modal.product_wire import (
                peek_preview_handoff,
                run_preview_from_handoff,
                take_preview_handoff,
                wants_preview_browser_verify,
            )

            if wants_preview_browser_verify(goal) and peek_preview_handoff(run_id):
                handoff = take_preview_handoff(run_id)
                if handoff is not None:
                    result = run_preview_from_handoff(handoff, agent_trace=(goal or "")[:500])
                    msg = (
                        f"Coding preview browser verified (task_id={result.task_id}, "
                        f"revision={result.revision[:12]}, code={result.code})."
                        if result.ok
                        else (
                            f"Coding preview browser verification failed "
                            f"(task_id={result.task_id}, code={result.code}): {result.detail or result.code}"
                        )
                    )
                    if on_step:
                        on_step(
                            0,
                            msg,
                            "done" if result.ok else "error",
                            msg,
                            result.as_dict(),
                            result.ok,
                            screenshot_base64=None,
                        )
                    return msg
        except Exception:
            pass

    if api_key is None and planner is None:
        from config import get_llm_api_key

        api_key = get_llm_api_key()

    from agents.hitl import enqueue_approval, needs_approval

    def _run() -> str:
        from .loop import model_planner, run_browser_loop

        own_session = session is None
        try:
            current = session or open_session(goal, start_url)
        except RuntimeError as exc:
            return str(exc)
        from .session import BrowserSandbox

        box = BrowserSandbox.attach(current, goal, owns=own_session)
        chosen = planner or model_planner(api_key or "", provider, run_id)
        try:
            return run_browser_loop(
                goal,
                current,
                planner=chosen,
                max_steps=max_steps,
                on_step=on_step,
                run_id=run_id,
            )
        finally:
            box.close()

    if needs_approval("write"):
        pending = enqueue_approval(
            kind="browser",
            summary=f"Browser: {(goal or '')[:300]}",
            args={"goal": (goal or "")[:500]},
            chat_id=chat_id,
            execute=_run,
        )
        msg = f"Awaiting user confirmation before browser use. Approval {pending['id']}."
        if on_step:
            on_step(0, msg, "permission", msg, None, True, screenshot_base64=None)
        return msg
    if run_id:
        try:
            from agents.run_control import stop_reason

            halt = stop_reason(run_id)
            if halt:
                return halt
        except Exception:
            pass
    return _run()
