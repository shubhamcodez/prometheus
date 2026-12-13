from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EvalTask:
    task_id: str
    name: str
    description: str
    lighteval_task: str
    metric: str = "acc"


EVAL_TASKS: dict[str, EvalTask] = {
    "mmlu": EvalTask(
        task_id="mmlu",
        name="MMLU",
        description="Massive Multitask Language Understanding (5-shot subset)",
        lighteval_task="leaderboard|mmlu|5",
        metric="acc",
    ),
    "gsm8k": EvalTask(
        task_id="gsm8k",
        name="GSM8K",
        description="Grade school math word problems (8-shot)",
        lighteval_task="lighteval|gsm8k|8",
        metric="acc",
    ),
    "hellaswag": EvalTask(
        task_id="hellaswag",
        name="HellaSwag",
        description="Commonsense NLI (10-shot)",
        lighteval_task="leaderboard|hellaswag|10",
        metric="acc",
    ),
    "arc_challenge": EvalTask(
        task_id="arc_challenge",
        name="ARC Challenge",
        description="AI2 Reasoning Challenge — challenge split (25-shot)",
        lighteval_task="leaderboard|arc:challenge|25",
        metric="acc",
    ),
    "flare_sm_acl": EvalTask(
        task_id="flare_sm_acl",
        name="FLARE Stock Movement (ACL18)",
        description="Quant trading: predict Rise/Fall from tweets + prices (FLARE/PIXIU)",
        lighteval_task="custom|flare_sm_acl|0",
        metric="acc",
    ),
    "flare_finqa": EvalTask(
        task_id="flare_finqa",
        name="FLARE FinQA",
        description="Financial quantitative reasoning over reports and tables (FLARE)",
        lighteval_task="custom|flare_finqa|0",
        metric="acc",
    ),
    "financebench": EvalTask(
        task_id="financebench",
        name="FinanceBench",
        description="Financial analysis QA over real 10-K / earnings disclosures",
        lighteval_task="custom|financebench|0",
        metric="acc",
    ),
    "flare_sm_cikm": EvalTask(
        task_id="flare_sm_cikm",
        name="FLARE Stock Movement (CIKM18)",
        description="Quant trading: predict Rise/Fall from tweets + prices (CIKM18)",
        lighteval_task="custom|flare_sm_cikm|0",
        metric="acc",
    ),
    "flare_fiqasa": EvalTask(
        task_id="flare_fiqasa",
        name="FLARE FiQA Sentiment",
        description="Financial post sentiment: positive, negative, or neutral",
        lighteval_task="custom|flare_fiqasa|0",
        metric="acc",
    ),
    "flare_convfinqa": EvalTask(
        task_id="flare_convfinqa",
        name="FLARE ConvFinQA",
        description="Multi-turn numeric QA over financial reports",
        lighteval_task="custom|flare_convfinqa|0",
        metric="acc",
    ),
    "fingpt_forecaster": EvalTask(
        task_id="fingpt_forecaster",
        name="FinGPT Dow-30 Forecaster",
        description="Weekly stock direction from news and fundamentals (up vs down)",
        lighteval_task="custom|fingpt_forecaster|0",
        metric="acc",
    ),
}


# Held-out trading decisions. Scored once at the end of the trading pipeline.
TRADING_BENCHMARKS: tuple[str, ...] = (
    "flare_sm_acl",
    "flare_sm_cikm",
    "fingpt_forecaster",
    "flare_fiqasa",
)

# Numeric filing QA. Support for trading analysis, scored in the same frozen pass.
QUANT_SUPPORT_BENCHMARKS: tuple[str, ...] = (
    "flare_finqa",
    "flare_convfinqa",
    "financebench",
)


def frozen_benchmark_ids() -> list[str]:
    ids: list[str] = []
    for task_id in (*TRADING_BENCHMARKS, *QUANT_SUPPORT_BENCHMARKS):
        if task_id not in ids:
            ids.append(task_id)
    return ids


def task_list_string(task_ids: list[str]) -> str:
    tasks = [EVAL_TASKS[tid].lighteval_task for tid in task_ids if tid in EVAL_TASKS]
    return ",".join(tasks)
