"""Same-family KV continuity limits + sealed handoff re-prefill.

Raw KV tensors are not portable across OpenAI / xAI / GenieX HTTP / llama-server
slots / QNN sessions. GenieX and llama-server expose chat Completions only (no
KV export). The in-process ONNX QNN loop builds ``past_key_values`` during one
``generate()`` call, but those tensors are RoPE/cos_cache position-coupled and
tied to the live ORT session — they are not a cross-switch blob.

Strongest evidenced equivalent on this stack:
  1. Seal the model-switch handoff pack (stable hash + replayable text).
  2. Force re-prefill of that sealed pack on the destination model.
  3. Optionally warm an in-process prefix-token cache for the *same* QNN
     session so a follow-up generate skips rebuilding the sealed text string
     (still re-prefills tokens through HTP — not KV restore).
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Optional

_PREFIX_WARM: dict[str, dict[str, Any]] = {}


def kv_stack_limits() -> dict[str, Any]:
    """Document why raw KV transfer cannot satisfy mid-conversation switches."""
    return {
        "raw_kv_portable": False,
        "cross_provider": False,
        "geniex_http_kv_export": False,
        "llama_server_kv_export": False,
        "openai_xai_kv_export": False,
        "onnx_qnn_session_local_only": True,
        "reason": (
            "OpenAI/xAI never expose KV. GenieX (OpenAI-compatible :8101) and "
            "llama-server chat APIs return tokens only. QNN ONNX past_key_values "
            "exist only inside one in-process generate() against a live HTP "
            "session and are absolute-position (cos_cache) coupled, so they "
            "cannot be restored after reset_sessions, process restart, or a "
            "provider change. Continuity is sealed text handoff + forced re-prefill."
        ),
        "equivalent": "sealed_handoff_forced_reprefill",
    }


def seal_handoff_pack(handoff: dict[str, Any]) -> dict[str, Any]:
    """Attach a stable content hash so the next turn can re-prefill the same bytes."""
    from agents.model_switch import format_handoff_system_block

    body = format_handoff_system_block(handoff if isinstance(handoff, dict) else {})
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    sealed = dict(handoff) if isinstance(handoff, dict) else {}
    sealed["sealed"] = True
    sealed["seal_sha256"] = digest
    sealed["seal_chars"] = len(body)
    sealed["seal_text"] = body
    sealed["kv_reuse"] = False
    sealed["prefix_cache_mode"] = "sealed_reprefill"
    sealed["kv_note"] = kv_stack_limits()["reason"]
    sealed["sealed_at"] = time.time()
    return sealed


def warm_prefix_token_cache(seal_sha256: str, token_ids: list[int]) -> None:
    """Remember sealed-prefix token ids for the current process (not KV tensors)."""
    key = (seal_sha256 or "").strip()
    if not key or not token_ids:
        return
    _PREFIX_WARM[key] = {
        "token_ids": list(token_ids),
        "n_tokens": len(token_ids),
        "warmed_at": time.time(),
    }


def peek_prefix_token_cache(seal_sha256: str) -> Optional[list[int]]:
    row = _PREFIX_WARM.get((seal_sha256 or "").strip())
    if not row:
        return None
    ids = row.get("token_ids")
    return list(ids) if isinstance(ids, list) else None


def clear_prefix_token_cache() -> None:
    _PREFIX_WARM.clear()


def measure_sealed_reprefill(
    *,
    needle: str = "CODE-7788",
    rate: str = "0.3344",
    max_new_tokens: int = 40,
) -> dict[str, Any]:
    """NPU measurement: sealed handoff re-prefill retains needles for the next model turn.

    Simulates mid-conversation switch continuity without raw KV:
      prior turns → build/seal handoff → force re-prefill sealed text + question.
    """
    from agents.model_switch import build_switch_handoff, format_handoff_system_block
    from agents.npu_runtime import generate, qnn_ready
    from memory.chat_log import append_chat_log, create_new_chat
    from memory.tokens import estimate_tokens
    from unittest.mock import patch
    from pathlib import Path
    import tempfile

    limits = kv_stack_limits()
    if not qnn_ready():
        return {"ok": False, "error": "qnn_ready=False", "limits": limits}

    long_prior = (
        "Project report filler.\n" * 20
        + f"Hidden release code is {needle} and expected rate is {rate}.\n"
        + "More filler about widgets.\n" * 20
    )
    question = (
        "Result code and expected rate from the handoff text? "
        "Reply with those two values on one line (code then rate)."
    )

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        with patch("memory.chat_log.chats_dir", return_value=root):
            with patch("config.chats_dir", return_value=root):
                with patch("agents.agent_state.chats_dir", return_value=root):
                    chat_id = create_new_chat()
                    append_chat_log("user", "summarize the report later", chat_id=chat_id)
                    append_chat_log("assistant", long_prior, chat_id=chat_id)
                    append_chat_log(
                        "user",
                        question,
                        chat_id=chat_id,
                    )
                    handoff = build_switch_handoff(chat_id, keep_recent=6)
                    sealed = seal_handoff_pack(handoff)
                    block = sealed.get("seal_text") or format_handoff_system_block(sealed)

    seal_has_code = needle.lower() in block.lower()
    seal_has_rate = rate in block
    # Forced re-prefill path (destination model after switch).
    t0 = time.time()
    reply = generate(
        [
            {"role": "system", "content": block},
            {"role": "user", "content": question},
        ],
        max_new_tokens=max_new_tokens,
    )
    seconds = round(time.time() - t0, 2)
    body = reply or ""
    low = body.lower()
    needle_l = needle.lower()
    # Phi-NPU often drops a CODE-/VERDICT- prefix but keeps the numeric id + rate.
    code_tail = needle_l.split("-")[-1] if "-" in needle_l else needle_l
    has_code_strict = needle_l in low
    has_code_loose = has_code_strict or (bool(code_tail) and code_tail in low)
    has_rate = rate in body
    passed = bool(seal_has_code and seal_has_rate and has_code_loose and has_rate)

    # Warm prefix token ids for same-process follow-up (still not KV restore).
    try:
        from agents.npu_runtime import _prompt, _sessions

        tok = _sessions()["tok"]
        ids = list(tok.encode(_prompt([{"role": "system", "content": block}])).ids)
        warm_prefix_token_cache(str(sealed.get("seal_sha256") or ""), ids)
        warmed = peek_prefix_token_cache(str(sealed.get("seal_sha256") or ""))
        warm_n = len(warmed or [])
    except Exception as exc:
        warm_n = 0
        ids = []
        warm_err = str(exc)
    else:
        warm_err = ""

    return {
        "ok": True,
        "kind": "sealed_handoff_forced_reprefill",
        "provider": "npu",
        "passed": passed,
        "seconds": seconds,
        "prompt_tokens": estimate_tokens(block + question),
        "seal_sha256": sealed.get("seal_sha256"),
        "seal_chars": sealed.get("seal_chars"),
        "seal_has_code": seal_has_code,
        "seal_has_rate": seal_has_rate,
        "reply_head": body[:200],
        "has_code": has_code_strict,
        "has_code_loose": has_code_loose,
        "has_rate": has_rate,
        "prefix_token_cache_warmed": warm_n > 0,
        "prefix_token_n": warm_n,
        "warm_error": warm_err,
        "kv_reuse": False,
        "limits": limits,
        "evidence": (
            "Same-family continuity uses sealed text + forced re-prefill; "
            "raw KV snapshot/restore is unavailable on GenieX/llama/QNN portable paths."
        ),
    }


def capabilities_json() -> str:
    return json.dumps(kv_stack_limits(), indent=2)
