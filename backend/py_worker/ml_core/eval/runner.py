from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

from py_worker.ml_core.core.job import EvalResult
from py_worker.ml_core.datasets.hf_datasets import (
    EVAL_DATASET_SPECS,
    extract_gsm8k_answer,
    load_env_file,
    load_hf_split,
)
from py_worker.ml_core.eval.tasks import EVAL_TASKS

# Keep FinanceBench train rows 0-99 for SFT; score the held-out tail.
_TASK_EVAL_OFFSETS = {"financebench": 100}
_NUM_RE = re.compile(r"[-+]?(?:\d+\.\d+|\d+)(?:e[-+]?\d+)?", re.IGNORECASE)

# Match SFT answer cues in scripts/run_trading_lfm_pipeline.py ANSWER_CUES.
_EVAL_ANSWER_CUES = {
    "flare_sm_acl": "Reply with exactly one word: Rise or Fall.",
    "flare_sm_cikm": "Reply with exactly one word: Rise or Fall.",
    "flare_fiqasa": "Reply with exactly one word: positive, negative, or neutral.",
    "flare_finqa": "Reply with only the final numeric or short answer.",
    "flare_convfinqa": "Reply with only the final numeric or short answer.",
    "financebench": "Reply with only the final numeric or short answer.",
    "fingpt_forecaster": (
        "End with a clear next-week direction: up or down (and optionally the % move)."
    ),
}


def run_evals(
    model_path: str,
    task_ids: list[str],
    max_samples: int = 100,
    log_callback: Callable[[str], None] | None = None,
    sample_offsets: dict[str, int] | None = None,
) -> list[EvalResult]:
    if not task_ids:
        return []

    load_env_file()

    def log(msg: str) -> None:
        if log_callback:
            log_callback(msg)

    log(f"Running evals: {', '.join(task_ids)}")
    log(f"Model: {model_path}")

    import torch

    log("Loading model for eval...")
    from py_worker.ml_core.inference.load import load_causal_lm
    from py_worker.ml_core.training.common import resolve_peft_bundle

    base_path, adapter_path = resolve_peft_bundle(model_path)
    tok_src = model_path if Path(model_path).exists() else base_path
    model, tokenizer = load_causal_lm(base_path, tokenizer_path=tok_src)
    if adapter_path:
        from peft import PeftModel

        log(f"Eval: applying adapter {adapter_path}")
        model = PeftModel.from_pretrained(model, adapter_path)
        model = model.merge_and_unload()
    from py_worker.ml_core.training.common import sanitize_generation_config

    sanitize_generation_config(model)
    model.eval()

    offsets = {**_TASK_EVAL_OFFSETS, **(sample_offsets or {})}
    results: list[EvalResult] = []
    for task_id in task_ids:
        score = _run_task(
            model,
            tokenizer,
            task_id,
            max_samples,
            log,
            sample_offset=int(offsets.get(task_id, 0)),
        )
        results.append(
            EvalResult(
                task_id=task_id,
                task_name=EVAL_TASKS[task_id].name,
                score=score,
                metric="acc",
            )
        )
    return results


def _financebench_evidence(row: dict, spec: dict, limit: int = 1200) -> str:
    raw = row.get(spec.get("evidence", "evidence"))
    if not raw:
        return ""
    if isinstance(raw, list):
        chunks = []
        for item in raw:
            if isinstance(item, dict):
                chunks.append(str(item.get("evidence_text") or item.get("text") or item))
            else:
                chunks.append(str(item))
        text = "\n".join(chunk for chunk in chunks if chunk.strip())
    else:
        text = str(raw)
    text = text.strip()
    if len(text) > limit:
        return text[: limit - 3] + "..."
    return text


def _build_prompt(row: dict, spec: dict) -> str:
    question = str(row.get(spec["question"], ""))
    parser = spec.get("answer_parser", "")

    if parser == "mmlu":
        choices = row.get("choices", [])
        lines = [question, ""]
        for i, choice in enumerate(choices[:4]):
            lines.append(f"{chr(65 + i)}) {choice}")
        lines.append("\nAnswer:")
        return "\n".join(lines)

    if parser == "index":
        return f"{question}\n\nComplete the sentence:"

    if parser == "arc":
        choices = row.get("choices", {})
        texts = choices.get("text", [])
        labels = choices.get("label", [])
        lines = [question, ""]
        for label, text in zip(labels, texts):
            lines.append(f"{label}) {text}")
        lines.append("\nAnswer:")
        return "\n".join(lines)

    if parser == "flare":
        from py_worker.ml_core.datasets.presets import _compact_flare_prompt

        compact = _compact_flare_prompt(row)
        prompt = (compact or question).strip()
        if prompt and not prompt.rstrip().endswith(":"):
            prompt = f"{prompt}\nAnswer:"
        return prompt

    if parser == "forecaster":
        from py_worker.ml_core.datasets.presets import _forecaster_prompt

        body = _forecaster_prompt(row)
        if body and not body.rstrip().endswith(":"):
            body = f"{body}\nPrediction:"
        return body or f"Question: {question}\n\nPrediction:"

    if parser == "financebench":
        evidence = _financebench_evidence(row, spec)
        lines = [
            "Answer the financial analysis question using the evidence.",
            "",
            f"Question: {question}",
        ]
        if evidence:
            lines.extend(["", "Evidence:", evidence])
        lines.extend(["", "Answer:"])
        return "\n".join(lines)

    return f"Question: {question}\n\nAnswer:"


def strip_thinking(text: str) -> str:
    """Remove Qwen/LFM-style <think>...</think> (or unclosed) blocks before scoring."""
    raw = str(text or "")
    if not raw:
        return ""
    # Closed think blocks
    cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.IGNORECASE | re.DOTALL)
    # Unclosed / truncated think preamble — keep text after last </think> if any
    if "</think>" in cleaned.lower():
        idx = cleaned.lower().rfind("</think>")
        cleaned = cleaned[idx + len("</think>") :]
    elif "<think>" in cleaned.lower():
        # Truncated mid-think: drop the open tag body
        idx = cleaned.lower().find("<think>")
        cleaned = cleaned[:idx]
    return cleaned.strip()


_RISE_FALL_RE = re.compile(r"\b(rise|fall)\b", re.IGNORECASE)
_META_LINE_RE = re.compile(
    r"^(?:the\s+user|user\s+asks|the\s+question|by\s+reviewing)\b",
    re.IGNORECASE,
)


_UP_RE = re.compile(r"\b(?:up|rise|rising|higher|increase|bullish)\b", re.IGNORECASE)
_DOWN_RE = re.compile(r"\b(?:down|fall|falling|lower|decrease|bearish)\b", re.IGNORECASE)


def extract_price_direction(text: str) -> str | None:
    """Return the last up/down call. Forecaster labels look like 'up by 1-2%'."""
    cleaned = strip_thinking(text)
    if not cleaned:
        return None
    up_at = down_at = None
    for match in _UP_RE.finditer(cleaned):
        up_at = match.start()
    for match in _DOWN_RE.finditer(cleaned):
        down_at = match.start()
    if up_at is None and down_at is None:
        return None
    if down_at is None or (up_at is not None and up_at > down_at):
        return "up"
    return "down"


def forecaster_direction_match(generated: str, expected: str) -> bool:
    gold = extract_price_direction(expected)
    pred = extract_price_direction(generated)
    return bool(gold and pred and gold == pred)


def extract_rise_fall_label(text: str) -> str | None:
    """Return the first Rise/Fall decision, skipping meta restatements of the prompt."""
    cleaned = strip_thinking(text)
    if not cleaned:
        return None
    for line in cleaned.splitlines():
        line = line.strip().lstrip("-*• ").strip()
        if not line or _META_LINE_RE.match(line):
            continue
        # Prefer a bare label line.
        if line.lower() in {"rise", "fall"}:
            return line.capitalize()
        match = _RISE_FALL_RE.search(line)
        if match:
            return match.group(1).capitalize()
    match = _RISE_FALL_RE.search(cleaned)
    return match.group(1).capitalize() if match else None


def _normalize_finance_answer(text: str) -> str:
    cleaned = strip_thinking(text)
    cleaned = cleaned.strip().lower()
    cleaned = cleaned.replace(",", "").replace("$", "").replace("%", "")
    return " ".join(cleaned.split())


def _extract_finance_answer(text: str) -> str:
    """Prefer an explicit answer span; fall back to the last numeric token."""
    raw = strip_thinking(text)
    if not raw:
        return ""
    lowered = raw.lower()
    for marker in ("final answer:", "answer:", "the answer is"):
        idx = lowered.rfind(marker)
        if idx >= 0:
            raw = raw[idx + len(marker) :].strip()
            lowered = raw.lower()
            break
    # Drop chat/role noise and keep the first non-empty line.
    for noise in ("assistant", "user"):
        if lowered.startswith(noise):
            raw = raw[len(noise) :].lstrip(" :\n")
            lowered = raw.lower()
    first = next((line.strip() for line in raw.splitlines() if line.strip()), raw)
    return first


def _finance_answers_match(generated: str, expected: str) -> bool:
    exp_n = _normalize_finance_answer(expected)
    gen_span = _extract_finance_answer(generated)
    gen_n = _normalize_finance_answer(gen_span)
    if not exp_n:
        return False
    if gen_n == exp_n or exp_n in gen_n or (gen_n and gen_n in exp_n):
        return True
    # Numeric tolerance for FinQA-style floats / rounded answers.
    exp_nums = _NUM_RE.findall(exp_n.replace(" ", ""))
    gen_nums = _NUM_RE.findall(_normalize_finance_answer(generated).replace(" ", ""))
    if not exp_nums or not gen_nums:
        return False
    try:
        exp_val = float(exp_nums[0])
        for token in gen_nums:
            gen_val = float(token)
            scale = max(abs(exp_val), abs(gen_val), 1.0)
            if abs(exp_val - gen_val) <= max(1e-3, 0.01 * scale):
                return True
    except ValueError:
        return False
    return False


def _flare_prediction_match(generated: str, expected: str, choices) -> bool:
    exp = str(expected or "").strip()
    if exp.lower() in {"rise", "fall"}:
        return _match_choice(generated, exp, choices)
    if _NUM_RE.search(exp):
        return _finance_answers_match(generated, exp)
    return _match_choice(generated, exp, choices)


def _match_choice(generated: str, expected: str, choices) -> bool:
    if not expected:
        return False
    exp = str(expected).strip()
    exp_l = exp.lower()
    labels: list[str] = []
    if choices is not None:
        if hasattr(choices, "tolist"):
            choices = choices.tolist()
        labels = [str(item).strip() for item in choices if str(item).strip()]
    label_l = {lab.lower() for lab in labels}
    # Stock-movement style: score the extracted Rise/Fall decision only.
    if exp_l in {"rise", "fall"} or label_l <= {"rise", "fall"}:
        pred = extract_rise_fall_label(generated)
        return bool(pred) and pred.lower() == exp_l

    text = strip_thinking(generated).strip().lower()
    for noise in ("assistant", "user", "answer:", "answer"):
        if text.startswith(noise):
            text = text[len(noise) :].lstrip(" :\n")
    if exp_l and (text == exp_l or text.startswith(exp_l) or exp_l in text.split()[:8]):
        return True
    if labels and exp_l in {lab.lower() for lab in labels}:
        hits = [(text.find(lab.lower()), lab.lower()) for lab in labels if lab.lower() in text]
        hits = [(pos, label) for pos, label in hits if pos >= 0]
        if hits:
            hits.sort()
            return hits[0][1] == exp_l
    return bool(exp_l) and exp_l in text


def _expected_answer(row: dict, spec: dict) -> str:
    parser = spec.get("answer_parser", "")
    raw = row.get(spec["answer"])

    if parser == "gsm8k":
        return extract_gsm8k_answer(str(raw))

    if parser == "mmlu":
        choices = row.get("choices", [])
        try:
            idx = int(raw)
            return str(choices[idx])
        except (TypeError, ValueError, IndexError):
            return str(raw)

    if parser == "index":
        endings = row.get(spec.get("choices", "endings"), [])
        try:
            idx = int(raw)
            return str(endings[idx])
        except (TypeError, ValueError, IndexError):
            return str(raw)

    if parser == "arc":
        choices = row.get("choices", {})
        labels = choices.get("label", [])
        texts = choices.get("text", [])
        for label, text in zip(labels, texts):
            if label == raw:
                return str(text)
        return str(raw)

    if parser in {"flare", "financebench", "forecaster"}:
        return str(raw).strip()

    return str(raw)


def _run_task(
    model,
    tokenizer,
    task_id: str,
    max_samples: int,
    log,
    sample_offset: int = 0,
) -> float:
    import sys

    import torch
    from tqdm.auto import tqdm

    if task_id not in EVAL_TASKS:
        raise ValueError(f"Unknown eval task: {task_id}")

    spec = EVAL_DATASET_SPECS.get(task_id)
    if not spec:
        raise ValueError(f"No eval dataset configured for task: {task_id}")

    ds = load_hf_split(spec["name"], spec.get("config"), spec["split"])

    offset = max(0, int(sample_offset))
    available = max(0, len(ds) - offset)
    total = min(max_samples, available)
    if total == 0:
        raise ValueError(f"Eval dataset for {task_id} is empty.")

    from py_worker.ml_core.training.chat_format import apply_chat_prompt

    finance_tasks = {
        "flare_sm_acl",
        "flare_sm_cikm",
        "flare_fiqasa",
        "flare_finqa",
        "flare_convfinqa",
        "financebench",
        "fingpt_forecaster",
    }
    if task_id == "fingpt_forecaster":
        # Long contexts + 192 new tokens thrash 6GB and can look hung (minutes/sample).
        max_prompt = 1024
        max_new = 64
    elif task_id in {"flare_finqa", "flare_convfinqa", "financebench"}:
        max_prompt = 1024
        max_new = 64
    elif task_id in {"flare_sm_acl", "flare_sm_cikm", "flare_fiqasa"}:
        # 8 was too short: models often emit a short preamble before Rise/Fall.
        max_prompt = 768
        max_new = 32
    else:
        max_prompt = 512
        max_new = 64
    task_name = EVAL_TASKS[task_id].name
    if offset:
        log(f"{task_name}: scoring {total} samples (offset={offset})...")
    else:
        log(f"{task_name}: scoring {total} samples...")

    progress = tqdm(
        range(total),
        desc=task_name,
        unit="sample",
        file=sys.stdout,
        dynamic_ncols=True,
        mininterval=0.2,
    )
    correct = 0
    for i in progress:
        row = ds[offset + i]
        prompt = _build_prompt(row, spec)
        if task_id in finance_tasks and getattr(tokenizer, "chat_template", None):
            prompt = apply_chat_prompt(
                tokenizer,
                prompt,
                system=_EVAL_ANSWER_CUES.get(task_id),
            )
        inputs = tokenizer(prompt, return_tensors="pt", truncation=True, max_length=max_prompt)
        if torch.cuda.is_available():
            inputs = {k: v.cuda() for k, v in inputs.items()}
        with torch.no_grad():
            outputs = model.generate(
                **inputs,
                max_new_tokens=max_new,
                do_sample=False,
                pad_token_id=tokenizer.pad_token_id,
            )
        generated = tokenizer.decode(outputs[0][inputs["input_ids"].shape[1] :], skip_special_tokens=True)
        expected = _expected_answer(row, spec)
        parser = spec.get("answer_parser", "")
        if task_id == "gsm8k" or parser == "gsm8k":
            gen_answer = extract_gsm8k_answer(generated)
            if gen_answer and expected and gen_answer.strip() == expected.strip():
                correct += 1
            elif expected and expected in generated:
                correct += 1
        elif parser == "forecaster":
            if forecaster_direction_match(generated, expected):
                correct += 1
        elif parser == "flare":
            if _flare_prediction_match(generated, expected, row.get("choices")):
                correct += 1
        elif task_id in {"flare_finqa", "financebench"} or parser == "financebench":
            if _finance_answers_match(generated, expected):
                correct += 1
        elif expected and expected.lower() in generated.lower():
            correct += 1

        done = i + 1
        progress.set_postfix(acc=f"{100.0 * correct / done:.1f}%", refresh=False)

    score = correct / total * 100
    log(f"{task_name}: {correct}/{total} = {score:.1f}%")
    return score
