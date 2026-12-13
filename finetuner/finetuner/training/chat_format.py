from __future__ import annotations

import re

_HEADING = re.compile(
    r"^(?:###\s*(?:Instruction|Input|Response)\s*:?\s*\n?)+",
    re.IGNORECASE | re.MULTILINE,
)


def _unwrap_prompt(text: str) -> str:
    cleaned = str(text or "")
    cleaned = re.sub(r"###\s*Instruction:\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"Solve this grade-school math word problem\.\s*", "", cleaned)
    cleaned = re.sub(r"Answer the (?:multiple-choice|science) question\.\s*", "", cleaned)
    cleaned = re.sub(r"Complete the sentence with the most plausible ending\.\s*", "", cleaned)
    cleaned = re.sub(r"###\s*Input:\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"###\s*Response:\s*", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


def user_and_assistant(row: dict) -> tuple[str, str]:
    if row.get("question") and (row.get("answer") or row.get("gold")):
        return str(row["question"]).strip(), str(row.get("answer") or row.get("gold")).strip()
    if row.get("ctx") and row.get("gold"):
        return str(row["ctx"]).strip(), str(row["gold"]).strip()
    prompt = str(row.get("prompt") or "")
    gold = str(row.get("gold") or row.get("response") or row.get("chosen") or "")
    if prompt and gold:
        return _unwrap_prompt(prompt), gold.strip()
    text = str(row.get("text") or "")
    if "### Response:" in text:
        left, right = text.split("### Response:", 1)
        return _unwrap_prompt(left), right.strip()
    return text.strip(), ""


def row_to_messages(row: dict) -> list[dict]:
    """Normalize chat rows for TRL SFT, including tool-calling turns.

    Preserves ``tool_calls`` / tool ``name`` so agent trajectories are not
    collapsed into a single assistant string.
    """
    raw = row.get("messages")
    if isinstance(raw, list) and raw:
        messages: list[dict] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or "user")
            msg: dict = {"role": role}
            if "content" in item and item.get("content") is not None:
                msg["content"] = str(item.get("content"))
            elif role != "assistant" or not item.get("tool_calls"):
                content = str(item.get("content") or "").strip()
                if not content and role != "tool":
                    continue
                msg["content"] = content
            else:
                msg["content"] = ""
            if item.get("tool_calls"):
                msg["tool_calls"] = item["tool_calls"]
            if item.get("name"):
                msg["name"] = str(item["name"])
            if msg.get("content") or msg.get("tool_calls") or role == "tool":
                messages.append(msg)
        if len(messages) >= 2:
            return messages
    user, assistant = user_and_assistant(row)
    if not user:
        user = "Answer the question."
    messages = [{"role": "user", "content": user}]
    if assistant:
        messages.append({"role": "assistant", "content": assistant})
    return messages


def ensure_messages(rows) -> list[dict]:
    out = []
    for row in rows:
        item = dict(row)
        item["messages"] = row_to_messages(item)
        if row.get("tools") is not None:
            item["tools"] = row["tools"]
        out.append(item)
    return out


def conversational_rows(rows) -> list[dict]:
    """ChatML rows for TRL; keep optional ``tools`` schemas for tool-calling SFT."""
    out: list[dict] = []
    for row in rows:
        item: dict = {"messages": row_to_messages(row)}
        if row.get("tools") is not None:
            item["tools"] = row["tools"]
        out.append(item)
    return out


def close_forced_think(prompt: str) -> str:
    """LFM2.5 chat templates hardcode `<|im_start|>assistant\\n<think>` on
    generation prompts; `enable_thinking=False` is ignored. Close the block so
    decoding starts in answer mode instead of burning max_new on CoT.
    """
    text = str(prompt or "")
    stripped = text.rstrip()
    if stripped.endswith("<think>"):
        return stripped + "</think>\n"
    if "<think>" in stripped and "</think>" not in stripped[stripped.rfind("<think>") :]:
        return stripped + "</think>\n"
    return text


def apply_chat_prompt(
    tokenizer,
    user_text: str,
    *,
    system: str | None = None,
) -> str:
    messages: list[dict[str, str]] = []
    if system and str(system).strip():
        messages.append({"role": "system", "content": str(system).strip()})
    messages.append({"role": "user", "content": user_text})
    if getattr(tokenizer, "apply_chat_template", None) and getattr(tokenizer, "chat_template", None):
        kwargs = {
            "tokenize": False,
            "add_generation_prompt": True,
        }
        # Qwen3 / LFM: prefer disabling CoT; LFM still emits a bare <think>.
        try:
            rendered = tokenizer.apply_chat_template(
                messages, enable_thinking=False, **kwargs
            )
        except TypeError:
            rendered = tokenizer.apply_chat_template(messages, **kwargs)
        return close_forced_think(rendered)
    if system and str(system).strip():
        return f"{str(system).strip()}\n\n{user_text.strip()}\n"
    return f"{user_text.strip()}\n"