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
        ort.register_execution_provider_library("QNNExecutionProvider", qnn.get_library_path())
        devices = [d for d in ort.get_ep_devices() if d.ep_name == "QNNExecutionProvider"]
        if not devices:
            raise RuntimeError("The QNN execution provider has no devices.")
        htp = ort.SessionOptions()
        htp.add_provider_for_devices([devices[0]], {"backend_type": "htp"})
        loaded = {
            "embed": ort.InferenceSession(str(root / "embeddings.onnx"), providers=["CPUExecutionProvider"]),
            "head": ort.InferenceSession(str(root / "lm_head.onnx"), providers=["CPUExecutionProvider"]),
            "ctx": ort.InferenceSession(str(root / "context_ctx.onnx"), sess_options=htp),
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


def generate(messages: list[dict[str, str]], *, max_new_tokens: int = 256) -> str:
    """Return the assistant text. Raises if the NPU model cannot run."""
    sessions = _sessions()
    embed = sessions["embed"]
    head = sessions["head"]
    ctx = sessions["ctx"]
    step = sessions["step"]
    tok = sessions["tok"]
    ids = list(tok.encode(_prompt(messages)).ids)
    if not ids:
        raise RuntimeError("The NPU prompt encoded to no tokens.")
    new_tokens = max(1, min(int(max_new_tokens), 1024))
    first = ids[:_CHUNK]
    padded = first + [0] * (_CHUNK - len(first))
    outs = ctx.run(None, _feeds(ctx, _embed(embed, padded), None, 1, _CHUNK))
    keep = len(first)
    cache = _cache_from(ctx, outs, keep)
    past_len = keep
    hidden = outs[-1]
    logit_pos = keep - 1
    for token_id in ids[_CHUNK:]:
        outs = step.run(None, _feeds(step, _embed(embed, [token_id]), cache, past_len, past_len + 1))
        past_len += 1
        cache = _cache_from(step, outs, past_len)
        hidden = outs[-1]
        logit_pos = -1
    logits = _logits(head, hidden)
    next_id = int(np.argmax(logits[0, logit_pos]))
    generated = [next_id]
    for _ in range(new_tokens - 1):
        if next_id in _EOS:
            break
        outs = step.run(None, _feeds(step, _embed(embed, [next_id]), cache, past_len, past_len + 1))
        past_len += 1
        cache = _cache_from(step, outs, past_len)
        logits = _logits(head, outs[-1])
        next_id = int(np.argmax(logits[0, -1]))
        generated.append(next_id)
    if generated and generated[-1] in _EOS:
        generated = generated[:-1]
    return tok.decode(generated).strip()
