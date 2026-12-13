"""Count local fine-tune files without loading a training stack."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from py_worker.ml_core.datasets.rows import row_to_text


_SAMPLE_LIMIT = 2000
_CHARS_PER_TOKEN = 4


@dataclass(frozen=True)
class DatasetCount:
    examples: int | None
    characters: int
    tokens: int | None
    tokens_are_estimated: bool
    note: str = ""

    @property
    def counted(self) -> bool:
        return self.examples is not None


def estimate_tokens(characters: int) -> int:
    """English heuristic used when the tokenizer is not run."""
    if characters <= 0:
        return 0
    return max(1, characters // _CHARS_PER_TOKEN)


def _example_text(row: object, raw: str) -> str:
    if isinstance(row, dict):
        rendered = row_to_text(row)
        if rendered:
            return rendered
    return raw


def count_jsonl(path: Path, limit: int | None = None) -> DatasetCount:
    examples = 0
    sampled = 0
    sampled_chars = 0
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            examples += 1
            if sampled < _SAMPLE_LIMIT:
                try:
                    row = json.loads(text)
                except json.JSONDecodeError:
                    row = text
                sampled_chars += len(_example_text(row, text))
                sampled += 1
            if limit is not None and examples >= limit:
                break
    return _from_sample(examples, sampled, sampled_chars, truncated=False)


def count_json(path: Path, limit: int | None = None) -> DatasetCount:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return DatasetCount(None, 0, None, True, f"Could not read {path.name}: {exc}")
    rows = _json_rows(payload)
    if rows is None:
        return DatasetCount(None, 0, None, True, f"{path.name} is not a list of examples.")
    if limit is not None:
        rows = rows[:limit]
    sampled = rows[:_SAMPLE_LIMIT]
    sampled_chars = 0
    for row in sampled:
        raw = json.dumps(row, ensure_ascii=False) if not isinstance(row, str) else row
        sampled_chars += len(_example_text(row, raw))
    return _from_sample(len(rows), len(sampled), sampled_chars, truncated=False)


def _json_rows(payload: object) -> list | None:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("data", "rows", "examples", "instances", "train"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
    return None


def _from_sample(examples: int, sampled: int, sampled_chars: int, truncated: bool) -> DatasetCount:
    if examples <= 0 or sampled <= 0:
        return DatasetCount(examples, 0, 0 if examples == 0 else None, True, "")
    characters = sampled_chars
    estimated = sampled < examples
    if estimated:
        characters = int(sampled_chars * (examples / sampled))
    tokens = estimate_tokens(characters)
    note = ""
    if estimated:
        note = f"Token count extrapolates from the first {sampled:,} examples."
    if truncated:
        note = (note + " " if note else "") + "The file was cut at the training cap."
    return DatasetCount(examples, characters, tokens, True, note.strip())


def count_path(path: str | Path, limit: int | None = None) -> DatasetCount:
    file_path = Path(path)
    if not file_path.is_file():
        return DatasetCount(None, 0, None, True, "")
    suffix = file_path.suffix.lower()
    if suffix == ".jsonl":
        return count_jsonl(file_path, limit)
    if suffix == ".json":
        return count_json(file_path, limit)
    return DatasetCount(None, 0, None, True, f"Unsupported dataset type: {file_path.suffix}")


def count_training_source(
    dataset_path: str = "",
    dataset_preset_id: str = "",
    dataset_hf_id: str = "",
    bundled_only: bool = False,
) -> DatasetCount:
    """Count what training will actually see, when that file is local."""
    if dataset_path:
        counted = count_path(dataset_path)
        if counted.examples is None and not counted.note:
            return DatasetCount(None, 0, None, True, "Dataset path does not exist yet.")
        return counted

    if dataset_preset_id:
        from py_worker.ml_core.core.paths import bundled_assets_dir
        from py_worker.ml_core.datasets.presets import get_preset

        preset = get_preset(dataset_preset_id)
        if preset is None:
            return DatasetCount(None, 0, None, True, f"Unknown preset {dataset_preset_id}.")
        bundled = _bundled_file(preset, bundled_assets_dir())
        cap = preset.max_samples or None
        if bundled is not None and (bundled_only or preset.preset_id == "sample"):
            counted = count_path(bundled, cap)
            note = counted.note
            if cap and counted.examples is not None and counted.examples >= cap:
                extra = f"Training stops at the preset cap of {cap:,}."
                note = f"{note} {extra}".strip()
            return DatasetCount(
                counted.examples,
                counted.characters,
                counted.tokens,
                counted.tokens_are_estimated,
                note,
            )
        cap_text = f"{cap:,}" if cap else "the preset cap"
        source = preset.hf_dataset or dataset_preset_id
        return DatasetCount(
            None,
            0,
            None,
            True,
            f"{source} is not counted locally. Training uses at most {cap_text} rows.",
        )

    if dataset_hf_id:
        return DatasetCount(
            None,
            0,
            None,
            True,
            f"{dataset_hf_id} is not counted until it is downloaded.",
        )
    return DatasetCount(None, 0, None, True, "")


def _bundled_file(preset, assets_dir: Path) -> Path | None:
    if not preset.bundled_filename:
        return None
    candidate = assets_dir / "datasets" / preset.bundled_filename
    if candidate.is_file():
        return candidate
    if preset.preset_id == "sample":
        root_sample = assets_dir / preset.bundled_filename
        if root_sample.is_file():
            return root_sample
    return None
