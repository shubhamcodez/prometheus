"""Benchmark grid: supported models × sizes × domains, plus saved evals."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from py_worker.ml_core.core.paths import runs_dir


_GRID_PATH = Path(__file__).with_name("benchmark_grid.json")

# In-app eval tasks are stored as percents (correct / total * 100).
TASK_CHANCE: dict[str, float] = {
    "gsm8k": 0.0,
    "mmlu": 0.25,
    "arc_challenge": 0.25,
    "hellaswag": 0.25,
    "financebench": 0.0,
    "flare_finqa": 0.0,
    "flare_convfinqa": 0.0,
    "flare_sm_acl": 0.5,
    "flare_sm_cikm": 0.5,
    "flare_fiqasa": 1.0 / 3.0,
    "fingpt_forecaster": 0.5,
}

FINANCE_TASKS: tuple[str, ...] = (
    "financebench",
    "flare_finqa",
    "flare_convfinqa",
    "flare_sm_acl",
    "flare_sm_cikm",
    "flare_fiqasa",
    "fingpt_forecaster",
)

_SEPARATE_MODULES: tuple[str, ...] = (
    "q_proj",
    "k_proj",
    "v_proj",
    "o_proj",
    "gate_proj",
    "up_proj",
    "down_proj",
)
_FUSED_MODULES: tuple[str, ...] = ("qkv_proj", "o_proj", "gate_up_proj", "down_proj")


@dataclass(frozen=True)
class Architecture:
    layers: int
    hidden: int
    intermediate: int
    heads: int
    kv_heads: int
    head_dim: int
    fused_attn: bool = False
    fused_mlp: bool = False
    source: str = ""

    def module_shape(self, name: str) -> tuple[int, int]:
        """Return (m, n) for a weight stored as out_features × in_features."""
        query = self.heads * self.head_dim
        key_value = self.kv_heads * self.head_dim
        shapes = {
            "q_proj": (query, self.hidden),
            "k_proj": (key_value, self.hidden),
            "v_proj": (key_value, self.hidden),
            "o_proj": (self.hidden, query),
            "gate_proj": (self.intermediate, self.hidden),
            "up_proj": (self.intermediate, self.hidden),
            "down_proj": (self.hidden, self.intermediate),
            "qkv_proj": (query + 2 * key_value, self.hidden),
            "gate_up_proj": (2 * self.intermediate, self.hidden),
        }
        try:
            return shapes[name]
        except KeyError as exc:
            raise KeyError(f"No adapter shape for {name}") from exc

    def default_modules(self) -> tuple[str, ...]:
        if self.fused_attn or self.fused_mlp:
            return _FUSED_MODULES
        return _SEPARATE_MODULES


@dataclass(frozen=True)
class ScoreCell:
    score: float | None
    benchmark: str = ""
    evidence: str = "insufficient"
    source: str = ""


@dataclass(frozen=True)
class DomainSpec:
    domain_id: str
    name: str
    app_task: str
    chance: float
    beta: float
    prelearned_factor: float
    floor_nats: float


@dataclass(frozen=True)
class ModelSpec:
    family: str
    family_name: str
    family_token: str
    size: str
    repo_id: str
    params_billion: float
    architecture: Architecture
    scores: dict[str, ScoreCell]

    @property
    def key(self) -> tuple[str, str]:
        return (self.family, self.size)


@dataclass(frozen=True)
class BenchmarkGrid:
    notes: str
    domains: dict[str, DomainSpec]
    models: tuple[ModelSpec, ...]

    def domain(self, domain_id: str) -> DomainSpec:
        try:
            return self.domains[domain_id]
        except KeyError as exc:
            known = ", ".join(self.domains)
            raise KeyError(f"Unknown domain {domain_id!r}. Known domains: {known}") from exc

    def model(self, family: str, size: str) -> ModelSpec:
        wanted = (family.strip().lower(), size.strip().lower())
        for spec in self.models:
            if (spec.family.lower(), spec.size.lower()) == wanted:
                return spec
        raise KeyError(f"No benchmark row for {family} {size}")

    def families(self) -> list[tuple[str, str]]:
        seen: list[tuple[str, str]] = []
        for spec in self.models:
            item = (spec.family, spec.family_name)
            if item not in seen:
                seen.append(item)
        return seen

    def sizes(self, family: str) -> list[str]:
        return [spec.size for spec in self.models if spec.family == family]


def _cell(payload: object) -> ScoreCell:
    if not isinstance(payload, dict):
        return ScoreCell(None)
    raw = payload.get("score")
    score = None if raw is None else float(raw)
    return ScoreCell(
        score=score,
        benchmark=str(payload.get("benchmark") or ""),
        evidence=str(payload.get("evidence") or ("published" if score is not None else "insufficient")),
        source=str(payload.get("source") or ""),
    )


def _architecture(payload: dict) -> Architecture:
    return Architecture(
        layers=int(payload["layers"]),
        hidden=int(payload["hidden"]),
        intermediate=int(payload["intermediate"]),
        heads=int(payload["heads"]),
        kv_heads=int(payload.get("kv_heads") or payload["heads"]),
        head_dim=int(payload["head_dim"]),
        fused_attn=bool(payload.get("fused_attn")),
        fused_mlp=bool(payload.get("fused_mlp")),
        source=str(payload.get("source") or ""),
    )


@lru_cache(maxsize=1)
def load_grid() -> BenchmarkGrid:
    payload = json.loads(_GRID_PATH.read_text(encoding="utf-8"))
    domains = {
        key: DomainSpec(
            domain_id=key,
            name=str(value["name"]),
            app_task=str(value.get("app_task") or ""),
            chance=float(value.get("chance") or 0.0),
            beta=float(value["beta"]),
            prelearned_factor=float(value["prelearned_factor"]),
            floor_nats=float(value["floor_nats"]),
        )
        for key, value in payload["domains"].items()
    }
    models = []
    for row in payload["models"]:
        scores = {domain_id: _cell(row.get("scores", {}).get(domain_id)) for domain_id in domains}
        models.append(
            ModelSpec(
                family=str(row["family"]),
                family_name=str(row["family_name"]),
                family_token=str(row["family_token"]).lower(),
                size=str(row["size"]),
                repo_id=str(row["repo_id"]),
                params_billion=float(row["params_billion"]),
                architecture=_architecture(row["architecture"]),
                scores=scores,
            )
        )
    return BenchmarkGrid(notes=str(payload.get("notes") or ""), domains=domains, models=tuple(models))


def infer_model(*texts: str) -> ModelSpec | None:
    """Match a repo id, folder name, or label to one grid row."""
    haystack = _normalize(" ".join(text for text in texts if text))
    if not haystack.strip():
        return None
    grid = load_grid()
    tokens = sorted({spec.family_token for spec in grid.models}, key=len, reverse=True)
    family_token = next((token for token in tokens if token in haystack), "")
    if not family_token:
        return None
    candidates = [spec for spec in grid.models if spec.family_token == family_token]
    sized = [spec for spec in candidates if _has_size(haystack, spec.size)]
    if len(sized) == 1:
        return sized[0]
    if len(sized) > 1:
        return sized[-1]
    if len(candidates) == 1:
        return candidates[0]
    return None


def _normalize(text: str) -> str:
    return re.sub(r"[_\s]+", "-", text.lower())


def _has_size(haystack: str, size: str) -> bool:
    token = size.lower()
    return re.search(rf"(?<![\d.]){re.escape(token)}(?!\d)", haystack) is not None


def architecture_from_config(payload: dict) -> Architecture | None:
    """Read a Hugging Face config.json. Returns None when the shape is incomplete."""
    try:
        hidden = int(payload.get("hidden_size") or 0)
        layers = int(payload.get("num_hidden_layers") or 0)
        heads = int(payload.get("num_attention_heads") or 0)
    except (TypeError, ValueError):
        return None
    if hidden <= 0 or layers <= 0 or heads <= 0:
        return None
    try:
        kv_heads = int(payload.get("num_key_value_heads") or heads)
        intermediate = int(payload.get("intermediate_size") or hidden * 4)
        head_dim = int(payload.get("head_dim") or max(1, hidden // heads))
    except (TypeError, ValueError):
        return None
    model_type = str(payload.get("model_type") or "").lower()
    fused = model_type in {"phi", "phi3"}
    return Architecture(
        layers=layers,
        hidden=hidden,
        intermediate=intermediate,
        heads=heads,
        kv_heads=kv_heads,
        head_dim=head_dim,
        fused_attn=fused,
        fused_mlp=fused,
        source="local config.json",
    )


def resolve_architecture(spec: ModelSpec, model_path: str = "") -> Architecture:
    if model_path:
        config_path = Path(model_path) / "config.json"
        if config_path.is_file():
            try:
                payload = json.loads(config_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                payload = None
            if isinstance(payload, dict):
                parsed = architecture_from_config(payload)
                if parsed is not None:
                    return parsed
    return spec.architecture


def fraction_from_user_score(score: float, *, stored_as_percent: bool) -> float:
    """App eval files store 0–100. Direct overrides may be fractions or percents."""
    if stored_as_percent or score > 1.0:
        value = score / 100.0
    else:
        value = score
    return min(1.0, max(0.0, value))


def collect_saved_scores(*model_texts: str, runs_root: Path | None = None) -> dict[str, float]:
    """Latest in-app eval accuracy for this checkpoint, as a fraction in [0, 1]."""
    keys = [text.strip() for text in model_texts if text and text.strip()]
    if not keys:
        return {}
    root = Path(runs_root) if runs_root is not None else runs_dir()
    if not root.is_dir():
        return {}
    latest: dict[str, tuple[float, float]] = {}
    for path in root.glob("**/results.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            mtime = path.stat().st_mtime
        except (OSError, json.JSONDecodeError):
            continue
        records = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(records, list):
            continue
        for record in records:
            if not isinstance(record, dict) or not _same_model(record, keys):
                continue
            for item in record.get("eval_results") or []:
                if not isinstance(item, dict):
                    continue
                task_id = str(item.get("task_id") or "")
                if not task_id:
                    continue
                try:
                    score = float(item["score"])
                except (KeyError, TypeError, ValueError):
                    continue
                previous = latest.get(task_id)
                if previous is None or mtime >= previous[0]:
                    latest[task_id] = (mtime, fraction_from_user_score(score, stored_as_percent=True))
    return {task_id: score for task_id, (_mtime, score) in latest.items()}


def _same_model(record: dict, keys: list[str]) -> bool:
    identity = f"{record.get('model_name', '')} {record.get('model_identifier', '')}"
    folded = identity.lower().replace("_", "-")
    if not folded.strip():
        return False
    tail = folded.split("/")[-1].strip()
    for key in keys:
        haystack = key.lower().replace("_", "-")
        if folded in haystack or haystack in folded:
            return True
        if len(tail) >= 6 and tail in haystack:
            return True
    return False


@dataclass(frozen=True)
class ResolvedScore:
    score: float | None
    chance: float
    benchmark: str
    evidence: str
    source: str


def resolve_score(
    spec: ModelSpec,
    domain: DomainSpec,
    user_scores: dict[str, float] | None = None,
) -> ResolvedScore:
    """Prefer an eval from this app, then the public cell, else an empty prior."""
    measured = _user_score(domain, user_scores or {})
    if measured is not None:
        score, chance, label = measured
        return ResolvedScore(score, chance, label, "user_eval", "evaluation results in this app")
    cell = spec.scores.get(domain.domain_id) or ScoreCell(None)
    if cell.score is None:
        return ResolvedScore(None, domain.chance, cell.benchmark, "insufficient", cell.source)
    return ResolvedScore(cell.score, domain.chance, cell.benchmark, cell.evidence, cell.source)


def _user_score(domain: DomainSpec, scores: dict[str, float]) -> tuple[float, float, str] | None:
    if domain.domain_id == "finance":
        found = [(task, scores[task]) for task in FINANCE_TASKS if task in scores]
        if not found:
            return None
        score = sum(value for _task, value in found) / len(found)
        chance = sum(TASK_CHANCE.get(task, 0.0) for task, _value in found) / len(found)
        label = " + ".join(task for task, _value in found)
        return score, chance, label
    if domain.app_task and domain.app_task in scores:
        task = domain.app_task
        return scores[task], TASK_CHANCE.get(task, domain.chance), task
    if domain.domain_id == "reasoning" and "hellaswag" in scores:
        return scores["hellaswag"], TASK_CHANCE["hellaswag"], "hellaswag"
    return None
