"""Chat generation on the Snapdragon Hexagon NPU.

The weights are Phi-3.5 mini instruct, already compiled to Qualcomm HTP
context binaries (llmware/phi-3.5-mini-instruct-onnx-qnn). ONNX Runtime's
QNN execution provider runs those binaries directly. The genai Model wrapper
reports a CPU device and does not run this graph.
"""
from __future__ import annotations

import ctypes
import threading
from pathlib import Path
from typing import Any

import numpy as np

_LOCK = threading.Lock()
_SESSIONS: dict[str, Any] | None = None

MODEL_DIR_NAME = "phi-3.5-mini-instruct-onnx-qnn"
_CHUNK = 64
_EOS = {32007, 32001, 32000}
# The QNN cosine cache is 4096 positions. total_seq_len past that aborts attention.
CONTEXT_LIMIT = 4096


def model_dir() -> Path:
    from config import data_root

    return data_root() / "models" / MODEL_DIR_NAME


def qnn_ready() -> bool:
    root = model_dir()
    return (root / "context_ctx.onnx").is_file() and (root / "tokenizer.json").is_file()


def htp_loaded() -> bool:
    """True once this process has mapped Qualcomm's HTP (NPU) library."""
    if not hasattr(ctypes, "windll"):
        return False
    return bool(ctypes.windll.kernel32.GetModuleHandleW("QnnHtp.dll"))


def reset_sessions() -> None:
    """Drop cached ORT/QNN sessions so the next generate() reloads a clean HTP graph.

    Long batteries can slow to many minutes per trial if the iterator session
    degrades; callers may reset between trials.
    """
    global _SESSIONS
    with _LOCK:
        sessions = _SESSIONS
        _SESSIONS = None
    if not sessions:
        return
    for key in ("step", "embed", "head"):
        obj = sessions.get(key)
        if obj is None:
            continue
        try:
            del obj
        except Exception:
            pass


def _sessions() -> dict[str, Any]:
    global _SESSIONS
    with _LOCK:
        if _SESSIONS is not None:
            return _SESSIONS
        import onnxruntime as ort
        import onnxruntime_qnn as qnn
        from tokenizers import Tokenizer

        root = model_dir()
        if not (root / "context_ctx.onnx").is_file():
            raise RuntimeError(
                "The NPU model is not downloaded. Expected context_ctx.onnx in " + str(root)
            )
        try:
            ort.register_execution_provider_library("QNNExecutionProvider", qnn.get_library_path())
        except Exception as exc:
            # reset_sessions() reloads graphs in-process; ORT forbids a second register.
            if "already registered" not in str(exc).lower():
                raise
        devices = [d for d in ort.get_ep_devices() if d.ep_name == "QNNExecutionProvider"]
        if not devices:
            raise RuntimeError("The QNN execution provider has no devices.")
        htp = ort.SessionOptions()
        htp.add_provider_for_devices([devices[0]], {"backend_type": "htp"})
        loaded = {
            "embed": ort.InferenceSession(str(root / "embeddings.onnx"), providers=["CPUExecutionProvider"]),
            "head": ort.InferenceSession(str(root / "lm_head.onnx"), providers=["CPUExecutionProvider"]),
            "step": ort.InferenceSession(str(root / "iterator_ctx.onnx"), sess_options=htp),
            "tok": Tokenizer.from_file(str(root / "tokenizer.json")),
        }
        _SESSIONS = loaded
        return loaded


def device_type() -> str:
    _sessions()
    return "htp"


def _prompt(messages: list[dict[str, str]]) -> str:
    parts: list[str] = []
    for message in messages:
        role = message.get("role") or "user"
        content = message.get("content") or ""
        if role == "system":
            parts.append("<|system|>\n" + content + "<|end|>\n")
        elif role == "assistant":
            parts.append("<|assistant|>\n" + content + "<|end|>\n")
        else:
            parts.append("<|user|>\n" + content + "<|end|>\n")
    parts.append("<|assistant|>\n")
    return "".join(parts)


def json_messages(messages: list[dict[str, str]]) -> str:
    import json

    return json.dumps(messages, ensure_ascii=False)


def _feeds(session: Any, emb: np.ndarray, cache: dict[str, np.ndarray] | None, past_len: int, total: int) -> dict[str, np.ndarray]:
    feeds: dict[str, np.ndarray] = {}
    for item in session.get_inputs():
        name = item.name
        if name.endswith("QuantizeLinear_Output"):
            feeds[name] = emb
        elif name == "past_seq_len":
            feeds[name] = np.array([[past_len]], dtype=np.int32)
        elif name == "total_seq_len":
            feeds[name] = np.array(total, dtype=np.int32)
        elif cache is not None and name in cache:
            feeds[name] = cache[name]
        else:
            shape = [past_len if isinstance(dim, str) else int(dim) for dim in item.shape]
            feeds[name] = np.zeros(shape, dtype=np.float32)
    return feeds


def _cache_from(session: Any, outs: list[np.ndarray], keep: int) -> dict[str, np.ndarray]:
    cache: dict[str, np.ndarray] = {}
    for out, value in zip(session.get_outputs(), outs):
        if out.name.startswith("present."):
            key = out.name.replace("present.", "past_key_values.", 1)
            cache[key] = np.ascontiguousarray(value[:, :, :keep, :])
    return cache


def _embed(embed: Any, token_ids: list[int]) -> np.ndarray:
    return embed.run(None, {"input_ids": np.array([token_ids], dtype=np.int64)})[0]


def _logits(head: Any, hidden: np.ndarray) -> np.ndarray:
    return head.run(None, {head.get_inputs()[0].name: hidden})[0]


def _closed_json(text: str) -> bool:
    """True once the reply holds one finished JSON object and only whitespace after it."""
    start = text.find("{")
    if start < 0:
        return False
    depth = 0
    in_str = False
    esc = False
    for index, ch in enumerate(text[start:], start):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[index + 1 :].strip() == ""
    return False


def fit_token_ids(ids: list[int], budget: int) -> list[int]:
    """Keep the head and the tail when a prompt is longer than the cache."""
    budget = max(1, int(budget))
    if len(ids) <= budget:
        return list(ids)
    head = budget // 2
    tail = budget - head
    return list(ids[:head]) + list(ids[-tail:])


def generation_budget(prompt_len: int, requested: int, *, limit: int = CONTEXT_LIMIT) -> tuple[int, int]:
    """Prompt length to keep, and how many new tokens still fit in the cache.

    The last prompt position is already a sequence slot, and each new token
    after the first adds one. Shrink the reply before cutting the prompt.
    """
    requested = max(1, min(int(requested), 1024))
    prompt_len = max(0, int(prompt_len))
    limit = max(2, int(limit))
    if prompt_len + requested - 1 <= limit:
        return prompt_len, requested
    fitted = limit - prompt_len + 1
    if fitted >= 1:
        return prompt_len, min(requested, fitted)
    new_tokens = min(requested, 128)
    return limit - new_tokens + 1, new_tokens


def generate(messages: list[dict[str, str]], *, max_new_tokens: int = 256) -> str:
    """Return the assistant text. Raises if the NPU model cannot run."""
    sessions = _sessions()
    embed = sessions["embed"]
    head = sessions["head"]
    step = sessions["step"]
    tok = sessions["tok"]
    ids = list(tok.encode(_prompt(messages)).ids)
    if not ids:
        raise RuntimeError("The NPU prompt encoded to no tokens.")
    keep, new_tokens = generation_budget(len(ids), max_new_tokens)
    ids = fit_token_ids(ids, keep)
    # The 64-wide context graph only runs with a dummy past token, and that
    # token is what the model answers. The iterator accepts an empty past.
    cache = None
    past_len = 0
    hidden = None

    def _step(token_id: int):
        nonlocal cache, past_len, hidden
        if past_len + 1 > CONTEXT_LIMIT:
            return False
        try:
            outs = step.run(None, _feeds(step, _embed(embed, [token_id]), cache, past_len, past_len + 1))
        except Exception as exc:
            if "cos_cache" in str(exc) or "total_sequence" in str(exc):
                return False
            raise
        past_len = int(outs[0].shape[2])
        cache = _cache_from(step, outs, past_len)
        hidden = outs[-1]
        return True

    for token_id in ids:
        if not _step(token_id):
            break
    if hidden is None:
        raise RuntimeError("The NPU prompt did not fit in the compiled context.")
    logits = _logits(head, hidden)
    next_id = int(np.argmax(logits[0, -1]))
    generated = [next_id]
    for _ in range(new_tokens - 1):
        if next_id in _EOS:
            break
        if not _step(next_id):
            break
        logits = _logits(head, hidden)
        next_id = int(np.argmax(logits[0, -1]))
        generated.append(next_id)
        if _closed_json(tok.decode(generated)):
            break
    if generated and generated[-1] in _EOS:
        generated = generated[:-1]
    return tok.decode(generated).strip()
