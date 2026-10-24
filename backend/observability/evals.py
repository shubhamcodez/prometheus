"""
Eval store: multi-turn eval cases (messages + expected/rubric) and run results.
LLM-based eval generation from logs lives in eval_gen.py; runner in eval_runner.py.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from .config import ensure_dirs, obs_dir

CASES_FILE = "eval_cases.jsonl"
RUNS_FILE = "eval_runs.jsonl"
_EVAL_LINE_MAX = 64_000


def _cases_path() -> Path:
    ensure_dirs()
    return obs_dir() / "evals" / CASES_FILE


def _runs_path() -> Path:
    ensure_dirs()
    return obs_dir() / "evals" / RUNS_FILE


class EvalCase:
    """One multi-turn eval: list of (role, content) messages + expected outcome or rubric."""
    def __init__(
        self,
        id: str,
        messages: list[dict[str, str]],
        expected: Optional[str] = None,
        rubric: Optional[str] = None,
        meta: Optional[dict[str, Any]] = None,
    ):
        self.id = id
        self.messages = messages  # [{"role": "user"|"assistant", "content": "..."}]
        self.expected = expected
        self.rubric = rubric
        self.meta = meta or {}

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "messages": self.messages,
            "expected": self.expected,
            "rubric": self.rubric,
            "meta": self.meta,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "EvalCase":
        return cls(
            id=d.get("id", ""),
            messages=d.get("messages", []),
            expected=d.get("expected"),
            rubric=d.get("rubric"),
            meta=d.get("meta"),
        )


class EvalRun:
    """Result of running one eval case with one model."""
    def __init__(
        self,
        case_id: str,
        provider: str,
        reply: str,
        score: Optional[float] = None,
        passed: Optional[bool] = None,
        error: Optional[str] = None,
        meta: Optional[dict[str, Any]] = None,
    ):
        self.case_id = case_id
        self.provider = provider
        self.reply = reply
        self.score = score
        self.passed = passed
        self.error = error
        self.meta = meta or {}

    def to_dict(self) -> dict:
        return {
            "case_id": self.case_id,
            "provider": self.provider,
            "reply": self.reply,
            "score": self.score,
            "passed": self.passed,
            "error": self.error,
            "meta": self.meta,
        }


def load_eval_cases(limit: int = 1000) -> list[EvalCase]:
    path = _cases_path()
    if not path.exists():
        return []
    cases = []
    try:
        from observability.config import _tail_lines

        raw = _tail_lines(path, max(1, int(limit or 1000)))
        for line in raw:
            line = line.strip()
            if not line or len(line) > _EVAL_LINE_MAX:
                continue
            try:
                cases.append(EvalCase.from_dict(json.loads(line)))
            except (json.JSONDecodeError, TypeError):
                continue
    except Exception:
        pass
    return cases


def _redacted(value: Any) -> Any:
    """Scrub secrets before an eval row is stored."""
    from observability.redact import redact_text

    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(key): _redacted(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redacted(item) for item in value]
    return value


def save_eval_cases(cases: list[EvalCase]) -> None:
    ensure_dirs()
    path = _cases_path()
    with open(path, "w", encoding="utf-8") as f:
        for c in cases:
            f.write(json.dumps(_redacted(c.to_dict()), ensure_ascii=False) + "\n")


def append_eval_case(case: EvalCase) -> None:
    ensure_dirs()
    path = _cases_path()
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(_redacted(case.to_dict()), ensure_ascii=False) + "\n")


def append_eval_run(run: EvalRun) -> None:
    ensure_dirs()
    path = _runs_path()
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(_redacted(run.to_dict()), ensure_ascii=False) + "\n")


def load_eval_runs(limit: int = 2000) -> list[dict]:
    path = _runs_path()
    if not path.exists():
        return []
    runs = []
    try:
        from observability.config import _tail_lines

        raw = _tail_lines(path, max(1, int(limit or 2000)))
        for line in raw:
            line = line.strip()
            if not line or len(line) > _EVAL_LINE_MAX:
                continue
            try:
                runs.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    except Exception:
        pass
    return runs
