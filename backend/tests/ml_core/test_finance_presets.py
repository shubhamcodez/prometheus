from __future__ import annotations

from py_worker.ml_core.datasets.hf_datasets import EVAL_DATASET_SPECS
from py_worker.ml_core.datasets.presets import DATASET_PRESETS, FORMATTERS, eval_row
from py_worker.ml_core.eval.runner import (
    _build_prompt,
    _expected_answer,
    _extract_finance_answer,
    _finance_answers_match,
    _normalize_finance_answer,
)
from py_worker.ml_core.eval.runner import extract_price_direction, forecaster_direction_match
from py_worker.ml_core.eval.tasks import EVAL_TASKS, frozen_benchmark_ids


def test_finance_presets_pair_with_evals():
    for preset_id in (
        "finance_alpaca",
        "fingpt_fiqa",
        "flare_sm_acl",
        "flare_sm_cikm",
        "flare_fiqasa",
        "flare_finqa",
        "flare_convfinqa",
        "fingpt_forecaster",
        "financebench",
    ):
        preset = DATASET_PRESETS[preset_id]
        assert preset.related_eval_id in EVAL_TASKS
        assert preset.related_eval_id in EVAL_DATASET_SPECS
        assert FORMATTERS[preset_id] is not None


def test_finance_formatters_produce_sft_text():
    alpaca = FORMATTERS["finance_alpaca"](
        {"instruction": "Define beta.", "input": "", "output": "Market sensitivity."}
    )
    assert "Define beta." in (alpaca or "")
    assert "Market sensitivity." in (alpaca or "")

    fiqa = FORMATTERS["fingpt_fiqa"](
        {
            "instruction": "Answer the finance question.",
            "input": "What is a bond?",
            "output": "A debt instrument.",
        }
    )
    assert "What is a bond?" in (fiqa or "")

    flare = FORMATTERS["flare_sm_acl"](
        {
            "query": "Will $AAPL rise or fall?\nContext: lots of tweets",
            "text": "date,open\n2020-01-01,1.0",
            "answer": "Rise",
        }
    )
    assert "Will $AAPL rise or fall?" in (flare or "")
    assert "Rise or Fall" in (flare or "")
    assert flare and flare.endswith("Rise")

    finqa = FORMATTERS["flare_finqa"](
        {
            "query": (
                "Please answer the given financial question based on the context. "
                "Context: " + ("table row " * 200) + " Question: what is capex? Answer:"
            ),
            "answer": "1577",
            "text": "what is capex?",
        }
    )
    assert finqa and "what is capex?" in finqa
    assert finqa.endswith("1577")

    bench = FORMATTERS["financebench"](
        {
            "question": "What is FY2018 capex?",
            "answer": "$1,577 million",
            "evidence": [{"evidence_text": "Purchases of PP&E were $1577."}],
        }
    )
    assert bench and "FY2018 capex" in bench
    assert "1577" in bench
    assert bench.rstrip().endswith("$1,577 million")


def test_flare_eval_row_keeps_choices():
    payload = eval_row(
        "flare_sm_acl",
        {"query": "Predict.", "answer": "Fall", "choices": ["Rise", "Fall"], "gold": 1},
        "### Instruction:\nPredict.\n### Response:\nFall",
    )
    assert payload["gold"] == "Fall"
    assert payload["choices"] == ["Rise", "Fall"]
    assert payload["gold_index"] == 1


def test_finance_eval_prompts():
    flare_spec = EVAL_DATASET_SPECS["flare_sm_acl"]
    prompt = _build_prompt({"query": "Rise or Fall?\nContext: x", "answer": "Rise"}, flare_spec)
    assert prompt.startswith("Rise or Fall?")
    assert prompt.rstrip().endswith("Answer:")
    assert _expected_answer({"answer": "Rise"}, flare_spec) == "Rise"

    bench_spec = EVAL_DATASET_SPECS["financebench"]
    prompt = _build_prompt(
        {
            "question": "What is FY2018 capex?",
            "evidence": [{"evidence_text": "Purchases of PP&E were $1577."}],
        },
        bench_spec,
    )
    assert "FY2018 capex" in prompt
    assert "1577" in prompt
    assert _normalize_finance_answer("$1,577.00") == "1577.00"


def test_forecaster_formatter_and_direction():
    text = FORMATTERS["fingpt_forecaster"](
        {
            "prompt": "News and ratios for AXP.\nPredict the move.[/INST]",
            "answer": "A possible increase of 3-4% is anticipated.",
            "label": "up by 3-4%",
        }
    )
    assert text and "Predict the move." in text
    assert "[/INST]" not in text
    assert text.rstrip().endswith("anticipated.")
    assert extract_price_direction("up by 3-4%") == "up"
    assert extract_price_direction("down by 0-1%") == "down"
    assert forecaster_direction_match(
        "Concerns first.\nThe stock should fall next week.",
        "down by 2-3%",
    )
    assert not forecaster_direction_match("I expect the shares to rise.", "down by 1-2%")


def test_frozen_benchmarks_are_trading_tasks():
    ids = frozen_benchmark_ids()
    for task_id in ("flare_sm_acl", "flare_sm_cikm", "fingpt_forecaster", "flare_fiqasa"):
        assert task_id in ids
        assert task_id in EVAL_TASKS


def test_finance_answer_extraction_and_match():
    assert _extract_finance_answer("Thinking...\nFinal answer: 3.8") == "3.8"
    assert _finance_answers_match("The answer is 41932", "41932.20339")
    assert _finance_answers_match("yes", "yes")
    assert not _finance_answers_match("no", "yes")
