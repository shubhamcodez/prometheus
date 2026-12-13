from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

RowFormatter = Callable[[dict], str | None]


@dataclass(frozen=True)
class DatasetPreset:
    preset_id: str
    name: str
    description: str
    related_eval_id: str
    hf_dataset: str
    hf_config: str | None = None
    split: str = "train"
    max_samples: int = 500
    bundled_filename: str | None = None


def _format_gsm8k(row: dict) -> str | None:
    question = row.get("question", "")
    answer = row.get("answer", "")
    if not question or not answer:
        return None
    return (
        f"### Instruction:\nSolve this grade-school math word problem.\n"
        f"### Input:\n{question}\n"
        f"### Response:\n{answer}"
    )


def _format_mmlu(row: dict) -> str | None:
    question = row.get("question", "")
    choices = row.get("choices", [])
    answer = row.get("answer", "")
    if not question or not choices or not answer:
        return None
    labels = ["A", "B", "C", "D"]
    choice_lines = []
    answer_text = str(answer)
    for i, choice in enumerate(choices[:4]):
        label = labels[i]
        choice_lines.append(f"{label}) {choice}")
        if answer == label or answer == i:
            answer_text = str(choice)
    return (
        f"### Instruction:\nAnswer the multiple-choice question.\n"
        f"### Input:\n{question}\n"
        + "\n".join(choice_lines)
        + f"\n### Response:\n{answer_text}"
    )


def _format_hellaswag(row: dict) -> str | None:
    ctx = row.get("ctx", "") or row.get("context", "")
    endings = row.get("endings", [])
    label = row.get("label", row.get("labels", None))
    if not ctx or not endings:
        return None
    if isinstance(label, list):
        label = label[0] if label else 0
    try:
        idx = int(label)
    except (TypeError, ValueError):
        idx = 0
    idx = max(0, min(idx, len(endings) - 1))
    completion = endings[idx]
    return (
        f"### Instruction:\nComplete the sentence with the most plausible ending.\n"
        f"### Input:\n{ctx}\n"
        f"### Response:\n{completion}"
    )


def _format_arc(row: dict) -> str | None:
    question = row.get("question", "")
    choices = row.get("choices", {})
    answer_key = row.get("answerKey", "")
    if not question or not choices:
        return None
    texts = choices.get("text", [])
    labels = choices.get("label", [])
    choice_lines = []
    answer_text = answer_key
    for label, text in zip(labels, texts):
        choice_lines.append(f"{label}) {text}")
        if label == answer_key:
            answer_text = text
    return (
        f"### Instruction:\nAnswer the science question.\n"
        f"### Input:\n{question}\n"
        + "\n".join(choice_lines)
        + f"\n### Response:\n{answer_text}"
    )


def _format_finance_alpaca(row: dict) -> str | None:
    instruction = str(row.get("instruction") or "").strip()
    inp = str(row.get("input") or "").strip()
    output = str(row.get("output") or "").strip()
    if not instruction or not output:
        return None
    text = f"### Instruction:\n{instruction}\n"
    if inp:
        text += f"### Input:\n{inp}\n"
    text += f"### Response:\n{output}"
    return text


def _format_fingpt_instruction(row: dict) -> str | None:
    instruction = str(row.get("instruction") or "").strip()
    inp = str(row.get("input") or "").strip()
    output = str(row.get("output") or "").strip()
    if not output:
        return None
    if instruction and inp:
        return (
            f"### Instruction:\n{instruction}\n"
            f"### Input:\n{inp}\n"
            f"### Response:\n{output}"
        )
    prompt = instruction or inp
    if not prompt:
        return None
    return f"### Instruction:\n{prompt}\n### Response:\n{output}"


def _compact_flare_prompt(row: dict) -> str | None:
    query = str(row.get("query") or "").strip()
    answer = str(row.get("answer") or "").strip()
    if not query:
        return None
    first = query.split("\n", 1)[0].strip() or query[:240]
    context = str(row.get("text") or "").strip()
    if not context and "Context:" in query:
        context = query.split("Context:", 1)[1].strip()
    if len(context) > 900:
        context = context[-900:]
    if answer.lower() in {"rise", "fall"}:
        body = first
        if context:
            body += f"\n\nContext:\n{context}"
        body += "\n\nRespond with exactly one word: Rise or Fall."
        return body
    # FinQA-style: question is at the end; keep the question + nearby table/context.
    if "Question:" in query:
        prefix, question_part = query.rsplit("Question:", 1)
        if len(prefix) > 2800:
            prefix = prefix[:500] + "\n...\n" + prefix[-2300:]
        body = f"{prefix.strip()}\n\nQuestion:{question_part.strip()}".strip()
        if not body.rstrip().endswith("Answer:"):
            body = f"{body.rstrip()}\nAnswer:"
        return body
    if len(query) > 2800:
        return query[:600] + "\n...\n" + query[-2200:]
    return query


def _format_flare(row: dict) -> str | None:
    answer = str(row.get("answer") or "").strip()
    body = _compact_flare_prompt(row)
    if not body or not answer:
        return None
    return f"### Instruction:\n{body}\n### Response:\n{answer}"


def _forecaster_prompt(row: dict) -> str:
    """Keep the prediction instruction, which sits at the end of a long context."""
    prompt = str(row.get("prompt") or "").strip()
    prompt = prompt.replace("[/INST]", "").replace("[INST]", "").strip()
    if len(prompt) > 3200:
        prompt = prompt[:500] + "\n...\n" + prompt[-2600:]
    return prompt.strip()


def _format_fingpt_forecaster(row: dict) -> str | None:
    prompt = _forecaster_prompt(row)
    answer = str(row.get("answer") or "").strip()
    if not prompt or not answer:
        return None
    return f"### Instruction:\n{prompt}\n### Response:\n{answer}"


def _format_financebench(row: dict) -> str | None:
    question = str(row.get("question") or "").strip()
    answer = str(row.get("answer") or "").strip()
    if not question or not answer:
        return None
    evidence_chunks: list[str] = []
    raw = row.get("evidence")
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                text = str(item.get("evidence_text") or item.get("text") or "").strip()
            else:
                text = str(item).strip()
            if text:
                evidence_chunks.append(text)
    elif raw:
        evidence_chunks.append(str(raw).strip())
    evidence = "\n".join(evidence_chunks).strip()
    if len(evidence) > 2200:
        evidence = evidence[:400] + "\n...\n" + evidence[-1800:]
    lines = [
        "Answer the financial analysis question using the evidence.",
        "",
        f"Question: {question}",
    ]
    if evidence:
        lines.extend(["", "Evidence:", evidence])
    lines.extend(["", "Answer:"])
    body = "\n".join(lines)
    return f"### Instruction:\n{body}\n### Response:\n{answer}"


DATASET_PRESETS: dict[str, DatasetPreset] = {
    "gsm8k": DatasetPreset(
        preset_id="gsm8k",
        name="GSM8K (Math)",
        description="Grade-school math word problems — pairs with GSM8K eval",
        related_eval_id="gsm8k",
        hf_dataset="openai/gsm8k",
        hf_config="main",
        split="train",
        max_samples=500,
        bundled_filename="gsm8k_sample.jsonl",
    ),
    "mmlu": DatasetPreset(
        preset_id="mmlu",
        name="MMLU (Knowledge)",
        description="Multitask multiple-choice QA — pairs with MMLU eval",
        related_eval_id="mmlu",
        hf_dataset="cais/mmlu",
        hf_config="all",
        split="test",
        max_samples=500,
        bundled_filename="mmlu_sample.jsonl",
    ),
    "hellaswag": DatasetPreset(
        preset_id="hellaswag",
        name="HellaSwag (Commonsense)",
        description="Commonsense sentence completion — pairs with HellaSwag eval",
        related_eval_id="hellaswag",
        hf_dataset="Rowan/hellaswag",
        hf_config=None,
        split="train",
        max_samples=500,
        bundled_filename="hellaswag_sample.jsonl",
    ),
    "arc_challenge": DatasetPreset(
        preset_id="arc_challenge",
        name="ARC Challenge (Science)",
        description="Science exam questions — pairs with ARC Challenge eval",
        related_eval_id="arc_challenge",
        hf_dataset="allenai/ai2_arc",
        hf_config="ARC-Challenge",
        split="train",
        max_samples=500,
        bundled_filename="arc_sample.jsonl",
    ),
    "sample": DatasetPreset(
        preset_id="sample",
        name="Bundled sample (smoke test)",
        description="Tiny local mix for quick end-to-end testing",
        related_eval_id="gsm8k",
        hf_dataset="",
        split="train",
        max_samples=50,
        bundled_filename="sample_sft.jsonl",
    ),
    "finance_alpaca": DatasetPreset(
        preset_id="finance_alpaca",
        name="Finance Alpaca",
        description="General finance instruction tuning — pairs with FinanceBench eval",
        related_eval_id="financebench",
        hf_dataset="gbharti/finance-alpaca",
        split="train",
        max_samples=1500,
    ),
    "fingpt_fiqa": DatasetPreset(
        preset_id="fingpt_fiqa",
        name="FinGPT FiQA (Financial QA)",
        description="Financial question answering — pairs with FLARE FinQA eval",
        related_eval_id="flare_finqa",
        hf_dataset="FinGPT/fingpt-fiqa_qa",
        split="train",
        max_samples=1500,
    ),
    "flare_sm_acl": DatasetPreset(
        preset_id="flare_sm_acl",
        name="FLARE Stock Movement (ACL18)",
        description="Quant trading: tweet + price → Rise/Fall — pairs with FLARE SM-ACL eval",
        related_eval_id="flare_sm_acl",
        hf_dataset="ChanceFocus/flare-sm-acl",
        split="train",
        max_samples=1500,
    ),
    "flare_finqa": DatasetPreset(
        preset_id="flare_finqa",
        name="FLARE FinQA (train)",
        description="Financial table/report QA — pairs with FLARE FinQA eval",
        related_eval_id="flare_finqa",
        hf_dataset="ChanceFocus/flare-finqa",
        split="train",
        max_samples=3000,
    ),
    "financebench": DatasetPreset(
        preset_id="financebench",
        name="FinanceBench (train slice)",
        description="Grounded 10-K QA — uses held-out eval slice at score time",
        related_eval_id="financebench",
        hf_dataset="PatronusAI/financebench",
        split="train",
        max_samples=100,
    ),
    "flare_sm_cikm": DatasetPreset(
        preset_id="flare_sm_cikm",
        name="FLARE Stock Movement (CIKM18)",
        description="Tweet + price → Rise/Fall — pairs with CIKM stock-movement eval",
        related_eval_id="flare_sm_cikm",
        hf_dataset="ChanceFocus/flare-sm-cikm",
        split="train",
        max_samples=3396,
    ),
    "flare_fiqasa": DatasetPreset(
        preset_id="flare_fiqasa",
        name="FLARE FiQA Sentiment",
        description="Financial post sentiment — pairs with FiQA-SA eval",
        related_eval_id="flare_fiqasa",
        hf_dataset="ChanceFocus/flare-fiqasa",
        split="train",
        max_samples=750,
    ),
    "flare_convfinqa": DatasetPreset(
        preset_id="flare_convfinqa",
        name="FLARE ConvFinQA (train)",
        description="Multi-turn report math — pairs with ConvFinQA eval",
        related_eval_id="flare_convfinqa",
        hf_dataset="ChanceFocus/flare-convfinqa",
        split="train",
        max_samples=2000,
    ),
    "fingpt_forecaster": DatasetPreset(
        preset_id="fingpt_forecaster",
        name="FinGPT Dow-30 Forecaster",
        description="News + fundamentals → next-week stock move — direction scored on the test split",
        related_eval_id="fingpt_forecaster",
        hf_dataset="FinGPT/fingpt-forecaster-dow30-202305-202405",
        split="train",
        max_samples=1230,
    ),
}

FORMATTERS: dict[str, RowFormatter] = {
    "gsm8k": _format_gsm8k,
    "mmlu": _format_mmlu,
    "hellaswag": _format_hellaswag,
    "arc_challenge": _format_arc,
    "sample": None,
    "finance_alpaca": _format_finance_alpaca,
    "fingpt_fiqa": _format_fingpt_instruction,
    "flare_sm_acl": _format_flare,
    "flare_sm_cikm": _format_flare,
    "flare_fiqasa": _format_flare,
    "flare_finqa": _format_flare,
    "flare_convfinqa": _format_flare,
    "financebench": _format_financebench,
    "fingpt_forecaster": _format_fingpt_forecaster,
}


def preset_list() -> list[DatasetPreset]:
    return list(DATASET_PRESETS.values())


def eval_row(preset_id: str, row: dict, text: str) -> dict:
    """Keep the fields needed to score a held-out benchmark example."""
    payload = {"text": text, "task": preset_id}
    prompt, gold = text.split("### Response:", 1) if "### Response:" in text else (text, "")
    payload["prompt"] = prompt.strip() + "\n### Response:\n"
    payload["gold"] = gold.strip()
    if preset_id == "gsm8k":
        payload["answer"] = str(row.get("answer") or payload["gold"])
        payload["question"] = str(row.get("question") or "")
        return _with_messages(row, payload)
    if preset_id == "hellaswag":
        endings = [str(item) for item in (row.get("endings") or [])]
        label = row.get("label", row.get("labels", 0))
        if isinstance(label, list):
            label = label[0] if label else 0
        try:
            index = int(label)
        except (TypeError, ValueError):
            index = 0
        if endings:
            index = max(0, min(index, len(endings) - 1))
            payload["choices"] = endings
            payload["gold_index"] = index
            payload["gold"] = endings[index]
        return _with_messages(row, payload)
    if preset_id in {"arc_challenge", "mmlu"}:
        if preset_id == "arc_challenge":
            choices = row.get("choices") or {}
            labels = list(choices.get("label") or [])
            texts = [str(item) for item in (choices.get("text") or [])]
            answer_key = str(row.get("answerKey") or "")
            gold_index = next((i for i, label in enumerate(labels) if str(label) == answer_key), 0)
        else:
            texts = [str(item) for item in (row.get("choices") or [])]
            labels = ["A", "B", "C", "D"][: len(texts)]
            answer = row.get("answer", 0)
            try:
                gold_index = int(answer)
            except (TypeError, ValueError):
                gold_index = labels.index(str(answer)) if str(answer) in labels else 0
        if texts:
            gold_index = max(0, min(gold_index, len(texts) - 1))
            payload["choices"] = texts
            payload["gold_index"] = gold_index
            payload["gold"] = texts[gold_index]
        return _with_messages(row, payload)
    if preset_id == "flare_sm_acl":
        choices = row.get("choices") or []
        if hasattr(choices, "tolist"):
            choices = choices.tolist()
        texts = [str(item) for item in choices]
        gold = str(row.get("answer") or payload["gold"])
        payload["gold"] = gold
        if texts:
            payload["choices"] = texts
            try:
                payload["gold_index"] = int(row.get("gold", texts.index(gold) if gold in texts else 0))
            except (TypeError, ValueError):
                payload["gold_index"] = texts.index(gold) if gold in texts else 0
        return _with_messages(row, payload)
    return _with_messages(row, payload)


def _with_messages(row: dict, payload: dict) -> dict:
    from py_worker.ml_core.training.chat_format import row_to_messages

    payload["messages"] = row_to_messages({**row, **payload})
    return payload


def hub_repo_id(preset_id: str) -> str:
    value = (preset_id or "").strip()
    if value.startswith("hf:"):
        return value[3:].strip()
    if "/" in value and value not in DATASET_PRESETS:
        return value
    return ""


def get_preset(preset_id: str) -> DatasetPreset | None:
    found = DATASET_PRESETS.get(preset_id)
    if found is not None:
        return found
    repo = hub_repo_id(preset_id)
    if not repo:
        return None
    short = repo.rsplit("/", 1)[-1].replace("_", " ").replace("-", " ")
    return DatasetPreset(
        preset_id=preset_id if preset_id.startswith("hf:") else f"hf:{repo}",
        name=short,
        description=f"Hugging Face dataset {repo}",
        related_eval_id="",
        hf_dataset=repo,
        max_samples=500,
    )
