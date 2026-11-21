"""Shell agent: LLM proposes host shell commands (opt-in); stdout/stderr fed back until done."""
from __future__ import annotations

import json
import re
from typing import Callable, Optional

from agents.models import chat_completion_limit_kwargs, get_llm_client, should_omit_temperature
from canonical_json import canonical_json
from observability.redact import redact_for_model
from tools.skills import display_goal
from tools.shell_runner import is_shell_enabled, run_shell_command, shell_runtime_label


_SHELL_SYSTEM_TEMPLATE = """You are Prometheus's shell agent. The user wants work done on the **real machine** using the system shell (not the Python sandbox).

Runtime: {runtime}

You MUST output ONLY a JSON object (no markdown fences), shape:
{{
  "done": true or false,
  "command": "a single shell command to run next, or empty string if done",
  "thought": "brief reasoning for the user/UI"
}}

Rules:
- One command per turn. Keep commands short. Prefer safe, incremental steps.
- Default working directory is the Prometheus shell workdir (see runtime). Use `cd` only when needed; note that each invocation may reset cwd depending on shell — prefer absolute paths under the workdir when possible.
- On Windows with PowerShell, use PowerShell syntax (e.g. Get-PSDrive, New-Item, Remove-Item). With bash, use bash syntax.
- When the task is finished, set "done": true and "command": "".
- Do not set done to true until a command has run, unless the task is impossible. A thought that says you will run a command is not a result. Put that command in "command" and set done to false.
- Never ask for passwords or run interactive prompts; use non-interactive flags.
- If a command fails, analyze stderr and try a corrected command, or explain in "thought" and set done true if impossible.

Example (bash): {{"done": false, "command": "ls -la", "thought": "List files in workdir."}}
Example (done): {{"done": true, "command": "", "thought": "Created folder and verified listing."}}
"""

_SHELL_KEEP_TURNS = 6
_SHELL_FIT_PROVIDERS = frozenset({"local", "npu"})
_SHELL_RESULT_AT = "Command result (JSON):"
_SHELL_TOOL_MARK = "Tool result for shell:\n"
_EMPTY_COMMAND_RETRIES = 2
_JSON_NUDGE = (
    "No command has run. Output ONLY a JSON object with done set to false "
    "and command set to the single command to run. "
    "Do not describe the command in thought or prose."
)
_PROMISE = re.compile(
    r"\b(?:i['’]ll|i will|let me|going to)\s+(?:run|execute|call|use|get|check|paste|return|report)\b",
    re.IGNORECASE,
)
_SALVAGE_FENCE = re.compile(
    r"```(?:powershell|pwsh|bash|sh|shell|cmd|console)?[^\n]*\n(.*?)```",
    re.IGNORECASE | re.DOTALL,
)
_SALVAGE_TICK = re.compile(r"`([^`\n]{2,180})`")
_SALVAGE_READ = re.compile(
    r"(?i)(?<![A-Za-z0-9_-])("
    r"Get-[A-Za-z][\w-]*(?:\s+[^\n`;]{0,80})?"
    r"|whoami|hostname|systeminfo|ipconfig(?:\s+/all)?"
    r"|uname(?:\s+-\w+)?|df(?:\s+-h)?|pwd"
    r")"
)
_UNSAFE_SALVAGE = (
    "set-",
    "remove-",
    "new-",
    "del ",
    "rm ",
    "format",
    "stop-",
    "restart-",
    "shutdown",
    "invoke-expression",
    "iex ",
)


def _safe_salvage(command: str) -> bool:
    low = (command or "").strip().lower()
    if not low or len(low) > 400:
        return False
    return not any(low.startswith(prefix) for prefix in _UNSAFE_SALVAGE)


def salvage_shell_command(text: str) -> str:
    """A command the model described instead of putting in JSON. Reads only."""
    blob = text or ""
    for fence in _SALVAGE_FENCE.findall(blob):
        line = ""
        for row in fence.splitlines():
            row = row.strip()
            if row and not row.startswith("#"):
                line = row
                break
        if _safe_salvage(line):
            return line[:400]
    for tick in _SALVAGE_TICK.findall(blob):
        if _safe_salvage(tick):
            return tick.strip()[:400]
    match = _SALVAGE_READ.search(blob)
    if match and _safe_salvage(match.group(1)):
        return match.group(1).strip()[:400]
    return ""


def _trim_shell_context(messages: list[dict], transcript: list[str]) -> list[dict]:
    """Drop old command JSON from the model prompt. The user-facing log stays complete."""
    if len(messages) <= 2 + _SHELL_KEEP_TURNS:
        return messages
    heads: list[str] = []
    for line in transcript[:-3]:
        head = line.split("\n", 1)[0][:180]
        if head:
            heads.append(head)
    if heads:
        note = "Earlier command output was dropped. Commands already run:\n" + "\n".join(heads[-8:])
    else:
        note = "Earlier command output was dropped. Use the latest results."
    task = str(messages[1].get("content") or "")
    return [
        messages[0],
        {"role": "user", "content": task + "\n\n" + note},
        *messages[-_SHELL_KEEP_TURNS:],
    ]


def _shell_message_tokens(messages: list[dict]) -> int:
    from memory.tokens import estimate_tokens

    return sum(estimate_tokens(str(item.get("content") or "")) for item in messages or [])


def _shell_plan(inference_plan: Optional[dict]) -> dict:
    """The caller's plan, or one lookup that does not probe and does not load a model."""
    if inference_plan is not None:
        return inference_plan
    try:
        from agents.hardware import inference_budget

        loaded = inference_budget(allow_probe=False)
    except Exception:
        return {"reliable": False}
    if isinstance(loaded, dict):
        return loaded
    return {"reliable": False}


def _unmark_shell_result(content: str) -> str:
    """Drop the fitter label. The command JSON the model reads stays as it was."""
    mark = _SHELL_TOOL_MARK
    if content.startswith(mark):
        rest = content[len(mark) :]
        return rest if rest else "[truncated]"
    # A head clip can end inside the label. Only that fragment is removed.
    if content.startswith("Tool"):
        for size in range(len(mark) - 1, 0, -1):
            if content.startswith(mark[:size]):
                rest = content[size:]
                if rest == "" or rest.lstrip("\n") == "[truncated]" or rest.startswith("\n[truncated]"):
                    return "[truncated]"
                break
    return content


def fit_shell_messages(
    messages: list[dict] | None,
    *,
    provider: str = "",
    inference_plan: Optional[dict] = None,
) -> list[dict]:
    """Fit shell history to a reliable local or NPU window.

    Reply headroom is ``context_tokens // 4``. The system prompt is counted
    so the call, not only the history, stays inside that window. Command
    results are marked on a copy so ``fit_swe_messages`` drops the older ones
    first. The label is removed before the list is returned, so the model
    still reads ``Command result (JSON):``. The latest command result and the
    user goal stay. A cut ends with ``[truncated]``.

    A cloud provider, a missing plan, or an unreliable plan is the same list.
    The plan is ``inference_plan`` when the caller passes one. Otherwise this
    calls ``inference_budget(allow_probe=False)`` and does not probe hardware
    or load a model. The stored shell messages are not rewritten. A clipped
    history is not a verification.
    """
    if (provider or "").strip().lower() not in _SHELL_FIT_PROVIDERS:
        return messages if messages is not None else []
    if not messages:
        return messages if messages is not None else []
    from memory.task_brief import local_context_tokens
    from memory.tokens import estimate_tokens

    plan = _shell_plan(inference_plan)
    window = local_context_tokens(plan)
    if window <= 0:
        return messages
    system = ""
    body = messages
    had_system = False
    if str(messages[0].get("role") or "") == "system":
        system = str(messages[0].get("content") or "")
        body = messages[1:]
        had_system = True
    headroom = window // 4
    # Clip an oversized system first so the latest command result keeps room.
    from memory.tokens import clip_to_tokens

    reserve = min(768, max(256, window // 5))
    system_budget = window - headroom - reserve
    system_clipped = False
    if system and estimate_tokens(system) > max(32, system_budget):
        system = clip_to_tokens(system, max(32, system_budget), suffix="\n[truncated]")
        system_clipped = True
    budget = window - headroom - estimate_tokens(system)
    if budget >= _shell_message_tokens(body) and not system_clipped:
        return messages
    marked: list[dict] = []
    for item in body:
        content = str(item.get("content") or "")
        if content.startswith(_SHELL_RESULT_AT):
            marked.append(dict(item, content=_SHELL_TOOL_MARK + content))
        else:
            marked.append(dict(item))
    from agents.swe_loop import fit_swe_messages

    fitted = fit_swe_messages(marked, provider=provider, system=system, inference_plan=plan)
    cleaned: list[dict] = []
    for item in fitted:
        content = _unmark_shell_result(str(item.get("content") or ""))
        if content == item.get("content"):
            cleaned.append(item)
        else:
            cleaned.append(dict(item, content=content))
    if had_system:
        return [{"role": "system", "content": system}, *cleaned]
    return cleaned


def _parse_shell_json(raw: str) -> Optional[dict]:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```\s*$", "", text)
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    return None


def run_shell_agent(
    goal: str,
    on_step: Optional[Callable] = None,
    api_key: Optional[str] = None,
    provider: str = "openai",
    max_steps: int = 15,
    chat_id: Optional[str] = None,
    run_id: Optional[str] = None,
    inference_plan: Optional[dict] = None,
) -> tuple[str, dict]:
    """
    Multi-turn: model proposes command → run on host → feed output back.
    Returns (reply_text, tool_used for chat log).
    """
    if api_key is None:
        from config import get_llm_api_key

        api_key = get_llm_api_key()

    goal = (goal or "").strip()
    if not goal:
        return "No task provided.", {}

    from agents.host_queries import run_host_query

    host = run_host_query(goal.split("\n\n", 1)[0], run_id=run_id)
    if host:
        host_line, host_tool = host
        command = str(host_tool.get("input") or "shell")
        shown = canonical_json({"terminal": True, "runs": host_tool.get("runs") or []})
        if on_step:
            on_step(1, "Read this machine", "shell", command[:500], shown, True, screenshot_base64=None)
        return host_line, host_tool

    if not is_shell_enabled():
        return (
            "Host shell is **disabled** on this server (`PROMETHEUS_ENABLE_SHELL=0` or `PROMETHEUS_DISABLE_SHELL=1`).",
            {"name": "shell", "input": goal[:500], "result": "disabled"},
        )

    from agents.execution_policy import assert_allowed

    blocked = assert_allowed("shell")
    if blocked:
        if on_step:
            on_step(0, blocked, "permission", blocked, None, True, screenshot_base64=None)
        return blocked, {"name": "shell", "input": goal[:500], "result": "blocked"}

    mod = get_llm_client(provider)
    client = mod._client(api_key)
    model = getattr(mod, "CHAT_MODEL", "gpt-4o")
    runtime = shell_runtime_label()
    from harness.store import route_system

    system = route_system("shell", _SHELL_SYSTEM_TEMPLATE, runtime=runtime)
    try:
        from tools.coding_scope import scope_prompt_line

        folder_line = scope_prompt_line()
        if folder_line:
            system += "\n\n" + folder_line
    except Exception:
        pass

    plan = (
        f"Plan (shell agent, {runtime}):\n"
        "  1. Break the goal into safe shell steps.\n"
        "  2. Run one command per turn; read stdout/stderr.\n"
        "  3. Finish with a clear summary for the user.\n"
    )
    if on_step:
        on_step(0, plan, "plan", plan, None, False, screenshot_base64=None)

    messages: list[dict] = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"Task:\n{goal}\n\nOutput ONLY JSON as specified."},
    ]

    def call_llm() -> str:
        # Turn trim stays on `messages`. This fit is the copy the model sees.
        # Cloud and an unreliable plan come back unchanged.
        name = (provider or "").strip().lower()
        fit_plan = inference_plan
        if name in _SHELL_FIT_PROVIDERS and fit_plan is None:
            fit_plan = _shell_plan(None)
        outgoing = fit_shell_messages(
            messages,
            provider=provider,
            inference_plan=fit_plan if name in _SHELL_FIT_PROVIDERS else None,
        )
        if name in _SHELL_FIT_PROVIDERS:
            from memory.task_brief import clamp_local_new_tokens

            limited = clamp_local_new_tokens(4000, provider=name, inference_plan=fit_plan)
            try:
                limit_kw = {"max_tokens": int(limited)}
            except (TypeError, ValueError):
                limit_kw = {"max_tokens": 4000}
        else:
            limit_kw = chat_completion_limit_kwargs(provider, model, 4000)
        create_kw: dict = {
            "model": model,
            "messages": outgoing,
            **limit_kw,
        }
        if not should_omit_temperature(provider, model):
            create_kw["temperature"] = 0.2
        resp = client.chat.completions.create(**create_kw)
        return (resp.choices[0].message.content or "").strip()

    transcript: list[str] = []
    shell_runs: list[dict] = []
    last_tool_result = ""
    empty_replies = 0

    def _tool_payload(result_text: str, command: str = "") -> dict:
        tool = {
            "name": "shell",
            "input": (command or goal)[:2000],
            "result": (result_text or "")[:8000],
        }
        if shell_runs:
            tool["runs"] = list(shell_runs)
        return tool

    for step_i in range(1, max_steps + 1):
        if run_id:
            try:
                from agents.run_control import stop_reason

                halt = stop_reason(run_id)
                if halt:
                    transcript.append(halt)
                    break
            except Exception:
                pass
        raw = call_llm()
        if run_id:
            try:
                from agents.run_control import add_tokens, estimate_tokens, stop_reason

                prior = messages[-1].get("content") if messages else goal
                add_tokens(run_id, estimate_tokens(str(prior)[:4000]), estimate_tokens(raw or ""))
                halt = stop_reason(run_id)
                if halt:
                    transcript.append(halt)
                    return (
                        f"**Shell task** (goal: {display_goal(goal)})\n\n{halt}",
                        {"name": "shell", "input": goal[:2000], "result": halt},
                    )
            except Exception:
                pass
        parsed = _parse_shell_json(raw)
        data = parsed or {}
        thought = str(data.get("thought") or "").strip()
        done = bool(data.get("done")) if parsed else False
        command = str(data.get("command") or "").strip() if parsed else ""
        promised = bool(_PROMISE.search(f"{thought}\n{raw}"))
        if not command:
            command = salvage_shell_command(raw) or salvage_shell_command(goal.split("\n\n", 1)[0])
            if command:
                done = False

        narration = not command and not transcript and (parsed is None or promised or not done)
        if narration and empty_replies < _EMPTY_COMMAND_RETRIES:
            empty_replies += 1
            messages.append({"role": "assistant", "content": (raw or "")[:1500]})
            messages.append({"role": "user", "content": _JSON_NUDGE})
            continue

        if on_step:
            on_step(
                step_i,
                thought or "Shell step",
                "shell",
                (command or "(finishing)")[:500],
                None,
                False,
                screenshot_base64=None,
            )

        if done or not command:
            if not transcript and (parsed is None or promised):
                summary = "No command ran."
            else:
                summary = thought or (raw or "")[:1500]
                if transcript and promised:
                    summary = transcript[-1]
            reply = f"**Shell task** (goal: {display_goal(goal)})\n\n{summary}\n"
            if transcript:
                reply += "\n**Command log:**\n" + "\n".join(transcript)
            tool_used = _tool_payload(last_tool_result or summary)
            if on_step:
                on_step(step_i + 1, summary[:200], "done", summary[:400], summary[:1500], True, screenshot_base64=None)
            return reply.strip(), tool_used

        from agents.hitl import maybe_gate_shell

        result = maybe_gate_shell(
            command,
            chat_id=chat_id,
            execute=lambda cmd=command: run_shell_command(cmd, run_id=run_id),
        )
        if result.get("pending_approval"):
            last_tool_result = redact_for_model(canonical_json(result), 8000)
            reply = (
                f"**Shell task** (goal: {display_goal(goal)})\n\n"
                f"Paused for confirmation: `{command}`\n\n"
                "Approve or deny this command in the Prometheus window, then retry if needed."
            )
            if transcript:
                reply += "\n\n**Command log:**\n" + "\n".join(transcript)
            if on_step:
                on_step(
                    step_i + 1,
                    "Awaiting approval",
                    "hitl",
                    result.get("error") or "pending",
                    last_tool_result,
                    True,
                    screenshot_base64=None,
                )
            return reply, _tool_payload(last_tool_result, command)
        last_tool_result = redact_for_model(canonical_json(result), 8000)
        from agents.local_clock import shell_run_record

        shell_runs.append(shell_run_record(command, result))
        if on_step:
            on_step(
                step_i,
                thought or command,
                "shell",
                command[:500],
                canonical_json({"terminal": True, "runs": shell_runs[-1:]}),
                False,
                screenshot_base64=None,
            )
        stdout = redact_for_model(str(result.get("stdout") or ""), 2000)
        stderr = redact_for_model(str(result.get("stderr") or ""), 1500)
        error = redact_for_model(str(result.get("error") or ""), 500)
        line = f"- `$ {command}` → exit {result.get('returncode')}\n  stdout:\n```\n{stdout}\n```"
        if result.get("stderr"):
            line += f"\n  stderr:\n```\n{stderr}\n```"
        if error and result.get("error"):
            line += f"\n  error: {error}"
        transcript.append(line)

        messages.append({"role": "assistant", "content": raw[:2500]})
        messages.append(
            {
                "role": "user",
                "content": (
                    "Command result (JSON):\n"
                    + redact_for_model(canonical_json(result), 12000)
                    + "\n\nOutput the next JSON object (done/command/thought)."
                ),
            }
        )
        messages[:] = _trim_shell_context(messages, transcript)

    reply = (
        f"**Shell task** (goal: {display_goal(goal)})\n\nStopped after {max_steps} steps (limit).\n\n"
        + "\n".join(transcript)
    )
    tool_used = _tool_payload(last_tool_result)
    if on_step:
        on_step(max_steps + 1, "Step limit", "done", reply[:300], reply[:1500], True, screenshot_base64=None)
    return reply, tool_used
