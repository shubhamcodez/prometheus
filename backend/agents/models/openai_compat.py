"""OpenAI-compatible chat providers: DeepSeek, GLM (Z.AI), and Kimi (Moonshot).

Each one is the same chat/vision surface as the xAI client. A proxy on
``chat.completions.create`` applies the saved effort and, for Kimi, drops
sampling fields the API rejects.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Optional

from openai import OpenAI

from agents.models.http_limits import llm_http_limits

_DROP_SAMPLING = ("temperature", "top_p", "presence_penalty", "frequency_penalty", "n")

_CLASSIFY_SYSTEM = """You are a classifier. The user is talking to an assistant that can either (1) chat normally (answer questions, summarize, discuss) or (2) perform actions on the computer (open URLs, navigate, click, fill forms, etc.).

If the user is clearly asking the assistant to DO something on the computer (e.g. "open example.com", "go to google and search for X", "navigate to that page"), reply with a JSON object only, no other text: {"is_task": true, "goal": "one clear sentence describing the task"}.

Otherwise (general question, chat, "what is X", "summarize this", "hello", or unclear), reply with: {"is_task": false, "goal": null}.

Output ONLY the JSON object, no markdown or explanation."""


def merge_completion_kwargs(kwargs: dict[str, Any], generation: dict[str, Any], *, drop_sampling: bool) -> dict[str, Any]:
    """Copy request kwargs, then apply effort and provider limits."""
    out = dict(kwargs)
    if generation.get("reasoning_effort") and "reasoning_effort" not in out:
        out["reasoning_effort"] = generation["reasoning_effort"]
    extra = generation.get("extra_body")
    if isinstance(extra, dict) and extra:
        merged = dict(extra)
        caller = out.get("extra_body")
        if isinstance(caller, dict):
            merged.update(caller)
        out["extra_body"] = merged
    if drop_sampling:
        for key in _DROP_SAMPLING:
            out.pop(key, None)
    return out


def _strip_json(raw: str) -> str:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```\s*$", "", text)
    return text.strip()


class _Completions:
    def __init__(self, inner: Any, provider: str, *, drop_sampling: bool):
        self._inner = inner
        self._provider = provider
        self._drop_sampling = drop_sampling

    def create(self, **kwargs: Any):
        from agents.models.effort import generation_kwargs
        from config import get_model_generation

        saved = get_model_generation(self._provider)
        generation = generation_kwargs(self._provider, effort=saved.get("effort"), fast=bool(saved.get("fast")))
        prepared = merge_completion_kwargs(kwargs, generation, drop_sampling=self._drop_sampling)
        return self._inner.create(**prepared)


class _Chat:
    def __init__(self, inner: Any, provider: str, *, drop_sampling: bool):
        self.completions = _Completions(inner, provider, drop_sampling=drop_sampling)


class _Client:
    def __init__(self, inner: OpenAI, provider: str, *, drop_sampling: bool):
        self.chat = _Chat(inner.chat.completions, provider, drop_sampling=drop_sampling)


class OpenAICompat:
    """One OpenAI-SDK provider. Attribute names match the other client modules."""

    def __init__(
        self,
        *,
        provider: str,
        base_url: str,
        chat_model: str,
        vision_model: str,
        chat_env: str,
        vision_env: str,
        drop_sampling: bool = False,
    ):
        self.provider = provider
        self.base_url = base_url
        self.drop_sampling = drop_sampling
        self.CHAT_MODEL = (os.environ.get(chat_env) or chat_model).strip() or chat_model
        self.VISION_MODEL = (os.environ.get(vision_env) or vision_model).strip() or vision_model

    def _client(self, api_key: str) -> _Client:
        raw = OpenAI(api_key=api_key, base_url=self.base_url, **llm_http_limits())
        return _Client(raw, self.provider, drop_sampling=self.drop_sampling)

    def _messages(
        self,
        message: str,
        attachment_paths: Optional[list[str]] = None,
        history: Optional[list[dict]] = None,
        system_content: Optional[str] = None,
    ) -> list[dict]:
        from agents.models.chat_messages import build_chat_messages

        return build_chat_messages(message, attachment_paths, history, system_content)

    def chat(
        self,
        api_key: str,
        message: str,
        attachment_paths: Optional[list[str]] = None,
        history: Optional[list[dict]] = None,
        system_content: Optional[str] = None,
    ) -> str:
        client = self._client(api_key)
        resp = client.chat.completions.create(
            model=self.CHAT_MODEL,
            messages=self._messages(message, attachment_paths, history, system_content),
        )
        return (resp.choices[0].message.content or "No response.").strip()

    def chat_stream(
        self,
        api_key: str,
        message: str,
        attachment_paths: Optional[list[str]] = None,
        history: Optional[list[dict]] = None,
        system_content: Optional[str] = None,
    ):
        client = self._client(api_key)
        stream = client.chat.completions.create(
            model=self.CHAT_MODEL,
            messages=self._messages(message, attachment_paths, history, system_content),
            stream=True,
        )
        for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content

    def classify_task(self, api_key: str, user_message: str) -> dict:
        user_message = (user_message or "").strip()
        if not user_message:
            return {"is_task": False, "goal": None}
        client = self._client(api_key)
        resp = client.chat.completions.create(
            model=self.CHAT_MODEL,
            messages=[
                {"role": "system", "content": _CLASSIFY_SYSTEM},
                {"role": "user", "content": user_message},
            ],
            max_tokens=2048,
        )
        raw = _strip_json(resp.choices[0].message.content or "")
        try:
            out = json.loads(raw)
            return {"is_task": bool(out.get("is_task")), "goal": out.get("goal")}
        except json.JSONDecodeError:
            return {"is_task": False, "goal": None}

    def vision_desktop_action(
        self,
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
- Goal text may include a "Current plan step" line as a hint for this turn—but action **"done"** means the **entire user goal** is fully achieved. Do NOT use "done" just because one plan sub-step looks satisfied.
- If the overall goal requires a **new browser tab**: after the browser is active, use **hotkey** (Windows/Linux: keys ["ctrl","t"]; macOS: keys ["command","t"]) OR **click** the "+" new-tab control.
- On Windows: taskbar is usually at the BOTTOM.
"""
        system += coord_rule + """

- Reply with ONLY a JSON object, no markdown or other text. Include "thought": a 1–2 sentence explanation. Format:
{"action": "click"|"double_click"|"right_click"|"type"|"press"|"scroll"|"hotkey"|"wait"|"drag"|"move"|"done", "x": number or null, "y": number or null, "x2": number or null, "y2": number or null, "text": string or null, "key": string or null, "scroll_amount": number or null, "seconds": number or null, "keys": ["ctrl","t"] or null, "description": "what you're doing", "thought": "what you see and why you're doing this"}
- Use "done" ONLY when the full user goal is satisfied."""
        text = f"Goal: {goal}. Step {step}. "
        if last_result:
            text += f"Last action result: {last_result} "
        text += "Reply with ONLY the JSON object."
        client = self._client(api_key)
        resp = client.chat.completions.create(
            model=self.VISION_MODEL,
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
            max_tokens=2048,
        )
        raw = _strip_json(resp.choices[0].message.content or "")
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"action": "done", "description": "Parse error", "thought": raw or "Unknown"}


# DeepSeek-V4.1-Flash: OpenAI base URL, 1,048,576-token window, vision.
# https://api-docs.deepseek.com/
DEEPSEEK = OpenAICompat(
    provider="deepseek",
    base_url="https://api.deepseek.com",
    chat_model="deepseek-flash",
    vision_model="deepseek-flash",
    chat_env="DEEPSEEK_CHAT_MODEL",
    vision_env="DEEPSEEK_VISION_MODEL",
)

# GLM-5.3 is text-only. Screenshots use GLM-5.3-Flash, which accepts images.
# https://docs.z.ai/guides/llm/glm-5.3
GLM = OpenAICompat(
    provider="glm",
    base_url="https://api.z.ai/api/paas/v4/",
    chat_model="glm-5.3",
    vision_model="glm-5.3-flash",
    chat_env="GLM_CHAT_MODEL",
    vision_env="GLM_VISION_MODEL",
)

# Kimi K3.1 Pro rejects any temperature other than the API default.
# https://platform.kimi.ai/docs/models
KIMI = OpenAICompat(
    provider="kimi",
    base_url="https://api.moonshot.ai/v1",
    chat_model="kimi-k3.1-pro",
    vision_model="kimi-k3.1-pro",
    chat_env="KIMI_CHAT_MODEL",
    vision_env="KIMI_VISION_MODEL",
    drop_sampling=True,
)

CLIENTS = {
    "deepseek": DEEPSEEK,
    "glm": GLM,
    "kimi": KIMI,
}
