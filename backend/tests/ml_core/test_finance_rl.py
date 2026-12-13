from __future__ import annotations

from datasets import Dataset

from py_worker.ml_core.datasets.finance_rl import _finance_rejected
from py_worker.ml_core.training.dataset_formats import prepare_method_dataset, sft_to_prompt_rows
from py_worker.ml_core.training.rewards import REWARD_FUNCTIONS, build_reward_function


def test_finance_reward_ids_registered():
    assert "finance_match" in REWARD_FUNCTIONS
    assert "rise_fall" in REWARD_FUNCTIONS


def test_finance_rejected_flips_labels_and_numbers():
    assert _finance_rejected("Rise", 1) == "Fall"
    assert _finance_rejected("Fall", 1) == "Rise"
    assert _finance_rejected("yes", 1) == "no"
    wrong = _finance_rejected("100", 7)
    assert wrong != "100"
    assert wrong.replace(".", "").replace("-", "").isdigit() or "e" in wrong.lower()


def test_finance_match_reward_scores():
    fn = build_reward_function("finance_match")
    scores = fn(
        ["The answer is 3.8", "nope"],
        ground_truth=["3.8", "3.8"],
    )
    assert scores[0] == 1.0
    assert scores[1] == 0.0


def test_rise_fall_reward_scores():
    fn = build_reward_function("rise_fall")
    scores = fn(
        ["Rise", "I think it will Fall tomorrow"],
        ground_truth=["Rise", "Rise"],
    )
    assert scores[0] == 1.0
    assert scores[1] == 0.0


def test_prompt_rows_from_messages_and_grpo_prepare():
    dataset = Dataset.from_list(
        [
            {
                "messages": [
                    {"role": "user", "content": "What is FY capex?\nAnswer:"},
                    {"role": "assistant", "content": "1577"},
                ],
                "gold": "1577",
            }
        ]
    )
    rows = sft_to_prompt_rows(dataset)
    assert rows[0]["ground_truth"] == "1577"
    assert "capex" in rows[0]["prompt"]
    prepared = prepare_method_dataset(
        Dataset.from_list([{"prompt": "Q?\nAnswer:", "ground_truth": "1"}]),
        "grpo",
    )
    assert prepared[0]["prompt"].startswith("Q?")
    assert prepared[0]["ground_truth"] == "1"


def test_dpo_pairs_preserve_real_preferences():
    dataset = Dataset.from_list(
        [{"prompt": "Rise or Fall?\nAnswer:", "chosen": "Rise", "rejected": "Fall"}]
    )
    assert prepare_method_dataset(dataset, "dpo") is dataset
