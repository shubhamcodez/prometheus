"""Observe → ground → act → verify. One loop for every desktop goal."""
from __future__ import annotations

import base64
import sys
import time
from typing import Callable, Optional

from observability.guards import remember_desktop_action, should_stop_streak

from .actions import execute_action
from .chess_play import looks_like_live_game, maybe_live_game_action
from .memory import WorkingMemory
from .perception import capture_screen, shot_hash, vision_from_image, vision_from_shot, vision_to_shot, zoom_view
from .verify import (
    PIXEL_CHANGE_ONLY,
    after_action_verify,
    expects_visual_change,
    landmark_markers,
    read_task_state,
)
from .vision import ask_desktop_action


def _clip_trace(text: str, limit: int) -> str:
    flat = " ".join(str(text or "").split())
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1] + "…"


def clean_desktop_note(thought: str, desc: str) -> tuple[str, str]:
    """Thought and action text for the report, without a password in an address."""
    from tools.web_research import redact_url_secrets

    return redact_url_secrets(str(thought or "")), redact_url_secrets(str(desc or ""))


def desktop_trace_step(step: int, thought: str, desc: str) -> str:
    """One report line. Long model thoughts are not kept in full."""
    from tools.web_research import redact_url_secrets

    return (
        f"Step {step} — {_clip_trace(redact_url_secrets(thought), 400)}\n"
        f"  Action: {_clip_trace(redact_url_secrets(desc), 200)}"
    )


def desktop_trace_result(result: str) -> str:
    from tools.web_research import redact_url_secrets

    return f"  → {_clip_trace(redact_url_secrets(result), 300)}"


def has_coords(action: dict, *keys: str) -> bool:
    """True only when every named coordinate is present."""
    return all(action.get(key) is not None for key in keys)


def _cancelled(run_id: Optional[str]) -> bool:
    if not run_id:
        return False
    try:
        from agents.run_control import is_cancelled

        return is_cancelled(run_id)
    except Exception:
        return False


def run_computer_use_loop(
    goal: str,
    *,
    api_key: str,
    provider: str = "openai",
    max_steps: int = 25,
    duration_sec: Optional[float] = None,
    on_step: Optional[Callable] = None,
    run_id: Optional[str] = None,
) -> str:
    from agents.planning import get_plan

    if run_id:
        try:
            from agents.run_control import stop_reason

            halt = stop_reason(run_id)
            if halt:
                return halt
        except Exception:
            pass
    from agents.lifecycles.desktop import DesktopPhase

    mem = WorkingMemory()
    mem.set_phase(DesktopPhase.OBSERVE)
    mem.set_phase(DesktopPhase.PLAN)
    plan = get_plan(goal, "desktop", api_key, provider) or [goal]
    if run_id:
        try:
            from agents.run_control import charge_model_call

            halt = charge_model_call(run_id, (goal or "")[:4000], "\n".join(plan))
            if halt:
                return halt
        except Exception:
            pass
    plan_text = "Plan:\n" + "\n".join(f"  {i + 1}. {s}" for i, s in enumerate(plan))
    if on_step:
        on_step(0, plan_text, "plan", plan_text, None, False, screenshot_base64=None)

    plat = "Windows" if sys.platform == "win32" else "macOS" if sys.platform == "darwin" else "Linux"
    deadline = time.time() + float(duration_sec) if duration_sec else None
    last_result: Optional[str] = None
    action_history: list[dict] = []
    trace: list[str] = [plan_text]
    plan_index = 0
    achieved = False

    for step in range(1, max_steps + 1):
        if _cancelled(run_id):
            trace.append("Stopped by user.")
            break
        if run_id:
            try:
                from agents.run_control import stop_reason

                halt = stop_reason(run_id)
                if halt:
                    trace.append(halt)
                    break
            except Exception:
                pass
        remaining = (deadline - time.time()) if deadline else None
        if remaining is not None and remaining <= 0:
            trace.append("Time budget reached.")
            break

        mem.set_phase(DesktopPhase.OBSERVE)
        shot = capture_screen()
        zoom_origin = (0, 0)
        zoom_note = ""
        screen_hash = ""
        if mem.stuck and mem.zoom_at and not looks_like_live_game(goal):
            crop, ox, oy = zoom_view(shot, mem.zoom_at[0], mem.zoom_at[1])
            zoom_origin = (ox, oy)
            zoom_note = (
                "\nThis image is a zoom around the last click, because that click did not change the screen. "
                "Coordinates are inside this crop."
            )
            vis_png, vw, vh, sx, sy, _crop_hash = vision_from_image(crop, max_side=1280)
            screen_hash = shot_hash(shot)
        else:
            vis_png, vw, vh, sx, sy, screen_hash = vision_from_shot(shot, max_side=1280)
        vis_b64 = base64.b64encode(vis_png).decode("ascii")
        mem.remember_hash(screen_hash)
        mem.set_phase(DesktopPhase.PLAN, detail=f"{plan_index + 1}/{len(plan)}")
        current = plan[plan_index] if 0 <= plan_index < len(plan) else goal
        time_note = ""
        if remaining is not None:
            time_note = f"\nTime left: ~{int(max(0, remaining))}s. Do not stop early unless the goal is done."
        goal_block = (
            f"Platform: {plat}.\n"
            f"Overall user goal: {goal}\n"
            f"Current plan step ({plan_index + 1}/{len(plan)}): {current}\n"
            f'"done" only if the OVERALL goal is complete.{time_note}{zoom_note}'
        )
        if run_id:
            try:
                from agents.run_control import stop_reason

                halt = stop_reason(run_id)
                if halt:
                    trace.append(halt)
                    break
            except Exception:
                pass
        action = None
        if looks_like_live_game(goal):
            action = maybe_live_game_action(
                api_key=api_key,
                provider=provider,
                vis_b64=vis_b64,
                vw=vw,
                vh=vh,
                shot=shot,
                sx=sx,
                sy=sy,
                goal=goal,
                mem=mem,
                run_id=run_id,
            )
        if run_id:
            try:
                from agents.run_control import stop_reason

                halt = stop_reason(run_id)
                if halt:
                    trace.append(halt)
                    break
            except Exception:
                pass
        if not action:
            action = ask_desktop_action(
                api_key,
                provider,
                vis_b64,
                goal_block,
                step,
                last_result,
                vw,
                vh,
                memory_text=mem.prompt_block(),
            )
        if run_id:
            try:
                from agents.run_control import add_tokens, stop_reason

                add_tokens(run_id, 900, 250)
                halt = stop_reason(run_id)
                if halt:
                    trace.append(halt)
                    break
            except Exception:
                pass
        thought = action.get("thought") or action.get("description") or action.get("action")
        desc = action.get("description") or action.get("action")
        thought, desc = clean_desktop_note(thought, desc)
        act = (action.get("action") or "").lower()

        screen_space = str(action.get("coord_space") or "") == "screen"
        aimed: tuple[int, int] | None = None
        if act in ("click", "double_click", "right_click", "move", "type", "press", "hotkey", "scroll") and has_coords(action, "x", "y"):
            if screen_space:
                mx, my = float(action["x"]), float(action["y"])
            else:
                mx, my = vision_to_shot(float(action["x"]), float(action["y"]), sx, sy, zoom_origin)
                aimed = (int(round(mx)), int(round(my)))
            gx, gy = shot.to_mouse(mx, my)
            action["x"], action["y"] = gx, gy
        if act == "drag" and has_coords(action, "x", "y", "x2", "y2"):
            if screen_space:
                a = shot.to_mouse(float(action["x"]), float(action["y"]))
                b = shot.to_mouse(float(action["x2"]), float(action["y2"]))
            else:
                ax, ay = vision_to_shot(float(action["x"]), float(action["y"]), sx, sy, zoom_origin)
                bx, by = vision_to_shot(float(action["x2"]), float(action["y2"]), sx, sy, zoom_origin)
                a = shot.to_mouse(ax, ay)
                b = shot.to_mouse(bx, by)
            action["x"], action["y"] = a
            action["x2"], action["y2"] = b

        trace.append(desktop_trace_step(step, thought, desc))

        if act == "done":
            if remaining is not None and remaining > 20:
                last_result = "Time remains on the goal; only use done if the user goal is actually finished."
                mem.add_note("Ignored premature done while a time budget remains.")
                if on_step:
                    on_step(step, last_result, "wait", last_result, last_result, False, screenshot_base64=vis_b64)
                time.sleep(0.5)
                continue
            achieved = True
            if on_step:
                on_step(step, thought, "done", desc, None, True, screenshot_base64=vis_b64)
            break

        if act != "wait":
            remember_desktop_action(action_history, action, thought)
            if should_stop_streak(act, thought, action_history, streak_limit=5):
                if remaining is not None and remaining > 20:
                    last_result = "Repeated action; try a different approach."
                    action_history.clear()
                else:
                    trace.append("Loop guard: repeated action; stopping.")
                    if on_step:
                        on_step(
                            step, thought, "done", "Stopped (repeated action)", None, True, screenshot_base64=vis_b64
                        )
                    break

        before = screen_hash
        marks = landmark_markers(mem.landmarks)
        before_state = read_task_state(markers=marks)
        mem.set_phase(DesktopPhase.ACT)
        result = execute_action(action)
        last_result = result
        if result:
            trace.append(desktop_trace_result(result))
        mem.remember_action(act, result)

        mem.set_phase(DesktopPhase.VERIFY)
        # F14: screenshot hash alone is never verified progress.
        expect_change = expects_visual_change(act)
        verdict, _after_h, _after_shot, preview, _after_state = after_action_verify(
            settle_sec=0.28,
            before_hash=before,
            before_state=before_state,
            expect_change=expect_change,
            markers=marks,
        )
        if expect_change and verdict.is_miss:
            mem.stuck += 1
            mem.add_note("Last click/type did not change the screen; retry a different target.")
            if aimed and act in ("click", "double_click", "right_click"):
                mem.zoom_at = aimed
            last_result = (result or "") + " (no visible change)"
        elif verdict.verified_progress:
            mem.stuck = 0
            mem.zoom_at = None
            if (
                act not in ("wait", "note", "analyze_chess")
                and plan_index < len(plan) - 1
                and not looks_like_live_game(goal)
            ):
                plan_index = min(plan_index + 1, len(plan) - 1)
        elif verdict.kind == PIXEL_CHANGE_ONLY:
            # Pixels moved (clock, animation, cursor) but task state did not.
            # Not a miss-click (keep zoom off) and not verified progress (do not advance plan).
            mem.stuck = 0
            mem.zoom_at = None
            mem.add_note(
                "Screen pixels changed without task-relevant state change; not counting as progress."
            )
            last_result = (result or "") + " (pixels changed; not verified progress)"
        else:
            # wait/note/stable: clear miss zoom but do not invent progress from pixels.
            mem.stuck = 0
            mem.zoom_at = None

        if on_step:
            on_step(
                step,
                thought,
                action.get("action"),
                desc,
                last_result,
                False,
                screenshot_base64=preview or vis_b64,
            )

    if achieved:
        mem.set_phase(DesktopPhase.DONE)
    else:
        mem.set_phase(DesktopPhase.ERROR)
        trace.append(f"Stopped after {len(trace)} events (goal not marked done).")
    return f"Desktop task (goal: {goal}).\n\nAgent thought process:\n\n" + "\n\n".join(trace)
