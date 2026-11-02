"""Anthropic Messages API for Claude. Same chat/vision interface as the other clients.

The rest of the app calls ``_client(key).chat.completions.create(...)``. That
adapter translates Chat Completions messages into the Messages API, including
images and a top-level system prompt. Opus 5.5 rejects temperature and a
prefilled assistant turn, so those are dropped here.
https://platform.claude.com/docs/en/models/opus-5-5/overview
https://platform.claude.com/docs/en/build-with-claude/effort
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Iterator, Optional

import httpx

_DEFAULT_CHAT = "claude-opus-5-5"
_DEFAULT_VISION = "claude-opus-5-5"

CHAT_MODEL = (os.environ.get("ANTHROPIC_CHAT_MODEL") or _DEFAULT_CHAT).strip() or _DEFAULT_CHAT
VISION_MODEL = (os.environ.get("ANTHROPIC_VISION_MODEL") or _DEFAULT_VISION).strip() or _DEFAULT_VISION

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
# Thinking plus the reply share this cap. Opus 5.5 allows 128k output tokens.
_DEFAULT_MAX_TOKENS = 32_000
_MAX_OUTPUT = 128_000


def _headers(api_key: str) -> dict[str, str]:
    return {
        "x-api-key": api_key,
        "anthropic-version": ANTHROPIC_VERSION,
        "content-type": "application/json",
    }


def _image_block(url: str) -> dict[str, Any] | None:
    raw = (url or "").strip()
    if raw.startswith("data:"):
        header, _, data = raw.partition(",")
        media = "image/png"
        meta = header[5:]
        if meta:
            media = meta.split(";", 1)[0] or media
        if not data:
            return None
        return {"type": "image", "source": {"type": "base64", "media_type": media, "data": data}}
    if raw.startswith("http://") or raw.startswith("https://"):
        return {"type": "image", "source": {"type": "url", "url": raw}}
    return None


def _blocks(content: Any) -> list[dict[str, Any]]:
    if content is None:
        return []
    if isinstance(content, str):
        text = content.strip()
        return [{"type": "text", "text": text}] if text else []
    if isinstance(content, list):
        blocks: list[dict[str, Any]] = []
        for part in content:
            if isinstance(part, str):
                if part.strip():
                    blocks.append({"type": "text", "text": part})
                continue
            if not isinstance(part, dict):
                continue
            kind = part.get("type")
            if kind == "text":
                text = str(part.get("text") or "")
                if text:
                    blocks.append({"type": "text", "text": text})
            elif kind == "image_url":
                image = part.get("image_url")
                url = image.get("url") if isinstance(image, dict) else image
                block = _image_block(str(url or ""))
                if block:
                    blocks.append(block)
            elif kind == "image" and isinstance(part.get("source"), dict):
                blocks.append(part)
        return blocks
    text = str(content).strip()
    return [{"type": "text", "text": text}] if text else []


def to_anthropic_messages(messages: list[dict] | None) -> tuple[str, list[dict[str, Any]]]:
    """Chat Completions messages → (system, Messages API turns)."""
    system_parts: list[str] = []
    turns: list[dict[str, Any]] = []
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "user").strip().lower()
        blocks = _blocks(msg.get("content"))
        if role == "system":
            for block in blocks:
                if block.get("type") == "text" and block.get("text"):
                    system_parts.append(str(block["text"]))
            continue
        if role not in ("user", "assistant"):
            role = "user"
        if not blocks:
            continue
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"].extend(blocks)
        else:
            turns.append({"role": role, "content": list(blocks)})
    if turns and turns[0]["role"] != "user":
        turns.insert(0, {"role": "user", "content": [{"type": "text", "text": "(continued)"}]})
    if turns and turns[-1]["role"] == "assistant":
        turns.append({"role": "user", "content": [{"type": "text", "text": "Continue."}]})
    if not turns:
        turns = [{"role": "user", "content": [{"type": "text", "text": " "}]}]
    return "\n\n".join(system_parts).strip(), turns


def text_from_message(payload: dict[str, Any]) -> str:
    """Join text blocks. Thinking blocks stay out of the chat reply."""
    parts: list[str] = []
    for block in payload.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
    return "".join(parts).strip()


def _clamp_max_tokens(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = _DEFAULT_MAX_TOKENS
    if n <= 0:
        n = _DEFAULT_MAX_TOKENS
    # Thinking and the reply share this limit. A Chat Completions cap of a few
    # hundred tokens leaves Claude no room to write the answer.
    if n < 4096:
        n = 4096
    return min(n, _MAX_OUTPUT)


def build_messages_request(
    messages: list[dict] | None,
    *,
    model: str,
    max_tokens: Any = None,
    effort: str | None = None,
) -> dict[str, Any]:
    system, turns = to_anthropic_messages(messages)
    body: dict[str, Any] = {
        "model": (model or CHAT_MODEL).strip() or CHAT_MODEL,
        "max_tokens": _clamp_max_tokens(max_tokens),
        "messages": turns,
    }
    if system:
        body["system"] = system
    chosen = (effort or "").strip().lower()
    if chosen:
        body["output_config"] = {"effort": chosen}
    return body


def _error_message(status: int, raw: bytes) -> str:
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        data = {}
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict) and err.get("message"):
        return str(err["message"])
    return f"Claude request failed ({status})."


def delta_texts(line: str) -> list[str]:
    """Text pieces from one SSE line. Raises on an error event."""
    text = (line or "").strip()
    if not text.startswith("data:"):
        return []
    data = text[5:].strip()
    if not data or data == "[DONE]":
        return []
    try:
        event = json.loads(data)
    except json.JSONDecodeError:
        return []
    if not isinstance(event, dict):
        return []
    if event.get("type") == "error":
        err = event.get("error") if isinstance(event.get("error"), dict) else {}
        raise RuntimeError(str(err.get("message") or "Claude request failed."))
    delta = event.get("delta") if isinstance(event.get("delta"), dict) else {}
    if event.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
        piece = str(delta.get("text") or "")
        return [piece] if piece else []
    return []


class _Message:
    def __init__(self, content: str):
        self.content = content


class _Delta:
    def __init__(self, content: str):
        self.content = content


class _Choice:
    def __init__(self, content: str = "", delta: _Delta | None = None):
        self.message = _Message(content)
        self.delta = delta or _Delta("")


class _Completion:
    def __init__(self, content: str):
        self.choices = [_Choice(content=content)]


class _StreamChunk:
    def __init__(self, text: str):
        self.choices = [_Choice(delta=_Delta(text))]


def _saved_effort() -> str:
    from agents.models.effort import generation_kwargs
    from config import get_model_generation

    saved = get_model_generation("anthropic")
    extra = generation_kwargs("anthropic", effort=saved.get("effort"), fast=False)
    config = extra.get("output_config") if isinstance(extra, dict) else None
    if isinstance(config, dict):
        return str(config.get("effort") or "")
    return ""


def _post(api_key: str, body: dict[str, Any]) -> dict[str, Any]:
    timeout = httpx.Timeout(10.0, read=300.0)
    try:
        resp = httpx.post(ANTHROPIC_URL, headers=_headers(api_key), json=body, timeout=timeout)
    except httpx.HTTPError as exc:
        raise RuntimeError("Could not reach the Claude API.") from exc
    if resp.status_code >= 400:
        raise RuntimeError(_error_message(resp.status_code, resp.content))
    try:
        data = resp.json()
    except json.JSONDecodeError as exc:
        raise RuntimeError("Claude replied, but the body was not JSON.") from exc
    if not isinstance(data, dict):
        raise RuntimeError("Claude replied, but the body was not a message.")
    return data


def _stream(api_key: str, body: dict[str, Any]) -> Iterator[_StreamChunk]:
    payload = dict(body)
    payload["stream"] = True
    timeout = httpx.Timeout(10.0, read=300.0)
    try:
        with httpx.Client(timeout=timeout) as client:
            with client.stream("POST", ANTHROPIC_URL, headers=_headers(api_key), json=payload) as resp:
                if resp.status_code >= 400:
                    raw = resp.read()
                    raise RuntimeError(_error_message(resp.status_code, raw))
                for line in resp.iter_lines():
                    for piece in delta_texts(line):
                        yield _StreamChunk(piece)
    except httpx.HTTPError as exc:
        raise RuntimeError("Could not reach the Claude API.") from exc


class _Completions:
    def __init__(self, api_key: str):
        self._api_key = api_key

    def create(self, *, model: str, messages: list, stream: bool = False, **kwargs: Any):
        limit = kwargs.get("max_tokens")
        if limit is None:
            limit = kwargs.get("max_completion_tokens")
        effort = _saved_effort()
        body = build_messages_request(messages, model=model, max_tokens=limit, effort=effort)
        if stream:
            return _stream(self._api_key, body)
        data = _post(self._api_key, body)
        return _Completion(text_from_message(data) or "No response.")


class _Chat:
    def __init__(self, api_key: str):
        self.completions = _Completions(api_key)


class _Client:
    def __init__(self, api_key: str):
        self.chat = _Chat(api_key)


def _client(api_key: str) -> _Client:
    return _Client(api_key)


def _build_messages(
    message: str,
    attachment_paths: Optional[list[str]] = None,
    history: Optional[list[dict]] = None,
    system_content: Optional[str] = None,
) -> list[dict]:
    from agents.models.chat_messages import build_chat_messages

    return build_chat_messages(message, attachment_paths, history, system_content)


def chat(
    api_key: str,
    message: str,
    attachment_paths: Optional[list[str]] = None,
    history: Optional[list[dict]] = None,
    system_content: Optional[str] = None,
) -> str:
    client = _client(api_key)
    messages = _build_messages(message, attachment_paths, history, system_content)
    resp = client.chat.completions.create(model=CHAT_MODEL, messages=messages)
    return (resp.choices[0].message.content or "No response.").strip()


def chat_stream(
    api_key: str,
    message: str,
    attachment_paths: Optional[list[str]] = None,
    history: Optional[list[dict]] = None,
    system_content: Optional[str] = None,
):
    client = _client(api_key)
    messages = _build_messages(message, attachment_paths, history, system_content)
    stream = client.chat.completions.create(model=CHAT_MODEL, messages=messages, stream=True)
    for chunk in stream:
        if chunk.choices and chunk.choices[0].delta.content:
            yield chunk.choices[0].delta.content


def _strip_json(raw: str) -> str:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```\s*$", "", text)
    return text.strip()


def classify_task(api_key: str, user_message: str) -> dict:
    user_message = (user_message or "").strip()
    if not user_message:
        return {"is_task": False, "goal": None}
    system = """You are a classifier. The user is talking to an assistant that can either (1) chat normally (answer questions, summarize, discuss) or (2) perform actions on the computer (open URLs, navigate, click, fill forms, etc.).

If the user is clearly asking the assistant to DO something on the computer (e.g. "open example.com", "go to google and search for X", "navigate to that page"), reply with a JSON object only, no other text: {"is_task": true, "goal": "one clear sentence describing the task"}.

Otherwise (general question, chat, "what is X", "summarize this", "hello", or unclear), reply with: {"is_task": false, "goal": null}.

Output ONLY the JSON object, no markdown or explanation."""
    client = _client(api_key)
    resp = client.chat.completions.create(
        model=CHAT_MODEL,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user_message},
        ],
        max_tokens=4096,
    )
    raw = _strip_json(resp.choices[0].message.content or "")
    try:
        out = json.loads(raw)
        return {"is_task": bool(out.get("is_task")), "goal": out.get("goal")}
    except json.JSONDecodeError:
        return {"is_task": False, "goal": None}


def vision_desktop_action(
    api_key: str,
    image_base64: str,
    goal: str,
    step: int,
    last_result: Optional[str] = None,
    image_width: Optional[int] = None,
    image_height: Optional[int] = None,
) -> dict:
    coord_rule = (
        f"- The screenshot is exactly {image_width}×{image_height} pixels. For clicks, return \"x\" and \"y\" as integer pixel coordinates in this system: x from 0 to {image_width - 1}, y from 0 to {image_height - 1}. (0,0) is top-left. Give the center of the element to click."
        if (image_width and image_height and image_width > 0 and image_height > 0)
        else "- Coordinates: (0,0) is top-left. x increases right, y increases down. Give pixel coordinates for the center of the element to click."
    )
    system = """You control the user's desktop by looking at a screenshot and deciding the next mouse/keyboard action.

RULES:
- Goal text may include a "Current plan step" line as a hint for this turn—but action **"done"** means the **entire user goal** (what they ultimately want, e.g. "open a new tab in Chrome") is **fully** achieved. Do NOT use "done" just because one plan sub-step looks satisfied (e.g. Chrome is already focused when the user still wants a **new tab**).
- If the overall goal requires a **new browser tab**: after the browser is active, use **hotkey** (Windows/Linux: keys ["ctrl","t"]; macOS: keys ["command","t"]) OR **click** the "+" new-tab control on the tab bar—never skip to "done" until a new tab actually exists or you have sent the hotkey/click.
- On Windows: taskbar is usually at the BOTTOM. Icons (Chrome, etc.) are on the taskbar.
- If the target app is NOT in the foreground: click its taskbar icon (click + x,y) or use the taskbar search (click search box, then type, then click result).
"""
    system += coord_rule + """

- Reply with ONLY a JSON object, no markdown or other text. Include "thought": a 1–2 sentence explanation. Format:
{"action": "click"|"double_click"|"right_click"|"type"|"press"|"scroll"|"hotkey"|"wait"|"drag"|"move"|"done", "x": number or null, "y": number or null, "x2": number or null, "y2": number or null, "text": string or null, "key": string or null, "scroll_amount": number or null, "seconds": number or null, "keys": ["ctrl","t"] or null, "description": "what you're doing", "thought": "what you see and why you're doing this"}
- "press": one key name in "key" (e.g. "enter", "tab", "esc"). Omit x/y unless also clicking.
- "hotkey": set "keys" to modifiers+key (e.g. ["ctrl","t"], ["command","t"], ["alt","f4"]). Omit x/y.
- Use "done" ONLY when the **full** user goal is satisfied. For "done", set thought to a brief summary.
- Prefer **press**/**hotkey** for Enter, shortcuts, and dialogs; use **click** to focus controls first when needed."""

    text = f"Goal: {goal}. Step {step}. "
    if last_result:
        text += f"Last action result: {last_result} "
    text += "Reply with ONLY the JSON object."

    client = _client(api_key)
    resp = client.chat.completions.create(
        model=VISION_MODEL,
        messages=[
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": text},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_base64}"}},
                ],
            },
        ],
        max_tokens=4096,
    )
    raw = _strip_json(resp.choices[0].message.content or "")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"action": "done", "description": "Parse error", "thought": raw or "Unknown"}
