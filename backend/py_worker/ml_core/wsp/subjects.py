"""Map a natural-language subject to Inferna evals and HF practice data."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from py_worker.ml_core.datasets.presets import DATASET_PRESETS, DatasetPreset
from py_worker.ml_core.eval.tasks import EVAL_TASKS

# Keyword → primary eval task ids (ordered by preference).
_SUBJECT_ALIASES: dict[str, tuple[str, ...]] = {
    "math": ("gsm8k",),
    "mathematics": ("gsm8k",),
    "gsm8k": ("gsm8k",),
    "arithmetic": ("gsm8k",),
    "algebra": ("gsm8k",),
    "knowledge": ("mmlu",),
    "mmlu": ("mmlu",),
    "general knowledge": ("mmlu",),
    "trivia": ("mmlu",),
    "commonsense": ("hellaswag",),
    "common sense": ("hellaswag",),
    "hellaswag": ("hellaswag",),
    "science": ("arc_challenge",),
    "arc": ("arc_challenge",),
    "physics": ("arc_challenge",),
    "chemistry": ("arc_challenge",),
    "biology": ("arc_challenge",),
    "finance": ("financebench", "flare_finqa", "flare_fiqasa"),
    "financial": ("financebench", "flare_finqa", "flare_fiqasa"),
    "fraud": ("financebench", "flare_fiqasa"),
    "fraud detection": ("financebench", "flare_fiqasa"),
    "accounting": ("financebench", "flare_finqa"),
    "trading": ("flare_sm_acl", "flare_sm_cikm", "fingpt_forecaster"),
    "stock": ("flare_sm_acl", "flare_sm_cikm", "fingpt_forecaster"),
    "stocks": ("flare_sm_acl", "flare_sm_cikm", "fingpt_forecaster"),
    "quant": ("flare_finqa", "flare_convfinqa", "financebench"),
    "sentiment": ("flare_fiqasa",),
    "forecaster": ("fingpt_forecaster",),
}


@dataclass(frozen=True)
class SubjectPlan:
    """Resolved benchmarks and practice data for a one-click WSP run."""

    subject: str
    eval_task_ids: tuple[str, ...]
    practice_preset_ids: tuple[str, ...]
    hf_datasets: tuple[str, ...] = ()
    rationale: str = ""
    keywords: tuple[str, ...] = field(default_factory=tuple)

    @property
    def primary_eval_id(self) -> str:
        return self.eval_task_ids[0] if self.eval_task_ids else "gsm8k"

    def practice_presets(self) -> list[DatasetPreset]:
        return [
            DATASET_PRESETS[pid]
            for pid in self.practice_preset_ids
            if pid in DATASET_PRESETS
        ]


def _tokenize(subject: str) -> list[str]:
    text = subject.lower().strip()
    text = re.sub(r"[^a-z0-9\s\-/&]+", " ", text)
    parts = [p for p in re.split(r"[\s/&\-]+", text) if p]
    return parts


def _score_task(subject: str, tokens: list[str], task_id: str) -> float:
    task = EVAL_TASKS[task_id]
    hay = f"{task.task_id} {task.name} {task.description}".lower()
    score = 0.0
    subject_l = subject.lower()
    if task_id in subject_l or task.name.lower() in subject_l:
        score += 5.0
    for token in tokens:
        if len(token) < 3:
            continue
        if token in hay:
            score += 1.0
        if token in task_id:
            score += 0.5
    return score


def _presets_for_evals(eval_ids: list[str]) -> list[str]:
    preset_ids: list[str] = []
    for preset in DATASET_PRESETS.values():
        if preset.related_eval_id in eval_ids and preset.preset_id not in preset_ids:
            if preset.preset_id == "sample":
                continue
            preset_ids.append(preset.preset_id)
    # Prefer a preset that shares the primary eval id.
    if eval_ids:
        primary = eval_ids[0]
        preset_ids.sort(key=lambda pid: 0 if DATASET_PRESETS[pid].related_eval_id == primary else 1)
    return preset_ids


def resolve_subject(subject: str, *, max_evals: int = 3) -> SubjectPlan:
    """Turn free-text like 'fraud detection' into evals + practice HF presets."""
    cleaned = " ".join(subject.strip().split())
    if not cleaned:
        raise ValueError("Subject is empty. Describe what the model should become good at.")

    tokens = _tokenize(cleaned)
    subject_l = cleaned.lower()

    matched: list[str] = []
    # Exact / phrase aliases first (longest keys win).
    for alias in sorted(_SUBJECT_ALIASES, key=len, reverse=True):
        if alias in subject_l or alias in tokens:
            for task_id in _SUBJECT_ALIASES[alias]:
                if task_id in EVAL_TASKS and task_id not in matched:
                    matched.append(task_id)
            if matched:
                break

    if not matched:
        ranked = sorted(
            ((tid, _score_task(cleaned, tokens, tid)) for tid in EVAL_TASKS),
            key=lambda item: item[1],
            reverse=True,
        )
        matched = [tid for tid, score in ranked if score > 0][:max_evals]

    if not matched:
        # Safe default: broad knowledge + math when nothing matches.
        matched = ["mmlu", "gsm8k"]
        rationale = (
            f"No exact benchmark match for {cleaned!r}; defaulting to MMLU + GSM8K."
        )
    else:
        matched = matched[:max_evals]
        names = ", ".join(EVAL_TASKS[tid].name for tid in matched)
        rationale = f"Mapped {cleaned!r} → {names}."

    practice = _presets_for_evals(matched)
    if not practice and "gsm8k" in DATASET_PRESETS:
        practice = ["gsm8k"]

    hf_ids = tuple(
        DATASET_PRESETS[pid].hf_dataset
        for pid in practice
        if DATASET_PRESETS[pid].hf_dataset
    )

    return SubjectPlan(
        subject=cleaned,
        eval_task_ids=tuple(matched),
        practice_preset_ids=tuple(practice),
        hf_datasets=hf_ids,
        rationale=rationale,
        keywords=tuple(tokens),
    )
