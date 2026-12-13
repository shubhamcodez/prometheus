"""Download trading-focused finance datasets, evals, and benchmarks into the repo.

Layout (under project root):
  datasets/   — SFT / RL training corpora
  evals/      — held-out scoring splits used during iteration
  benchmarks/ — formal benchmark packs for final reporting

Example:
    .\\.venv\\Scripts\\python.exe -u scripts\\prepare_trading_finance_hub.py
    .\\.venv\\Scripts\\python.exe -u scripts\\prepare_trading_finance_hub.py --only flare-sm-acl,financebench
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from finetuner.core.paths import project_root
from finetuner.datasets.hf_datasets import load_env_file


@dataclass(frozen=True)
class HubEntry:
    key: str
    role: str  # train | eval | benchmark | reference
    hf_id: str
    config: str | None
    split: str
    purpose: str
    trading_relevance: str  # core | support | analysis
    max_rows: int | None = None  # None = full split


# Trading-first catalog. Market tick dumps are referenced only (too large / not LLM SFT).
CATALOG: list[HubEntry] = [
    # --- Core trading signal / movement ---
    HubEntry(
        "flare-sm-acl",
        "train",
        "ChanceFocus/flare-sm-acl",
        None,
        "train",
        "Stock movement Rise/Fall from tweets + prices (ACL18)",
        "core",
    ),
    HubEntry(
        "flare-sm-acl",
        "eval",
        "ChanceFocus/flare-sm-acl",
        None,
        "test",
        "Held-out stock movement eval",
        "core",
    ),
    HubEntry(
        "flare-sm-acl",
        "benchmark",
        "ChanceFocus/flare-sm-acl",
        None,
        "test",
        "Primary trading-direction benchmark",
        "core",
    ),
    HubEntry(
        "flare-sm-cikm",
        "train",
        "ChanceFocus/flare-sm-cikm",
        None,
        "train",
        "Stock movement (CIKM) — second movement corpus",
        "core",
        8000,
    ),
    HubEntry(
        "flare-sm-cikm",
        "eval",
        "ChanceFocus/flare-sm-cikm",
        None,
        "test",
        "Held-out CIKM stock movement",
        "core",
    ),
    HubEntry(
        "flare-headlines",
        "train",
        "ChanceFocus/flare-headlines",
        None,
        "train",
        "Market headline classification / reaction",
        "core",
        8000,
    ),
    HubEntry(
        "flare-fiqasa",
        "train",
        "ChanceFocus/flare-fiqasa",
        None,
        "train",
        "Financial sentiment (FiQA SA) — news/social tone",
        "core",
    ),
    HubEntry(
        "flare-fiqasa",
        "eval",
        "ChanceFocus/flare-fiqasa",
        None,
        "test",
        "Financial sentiment held-out",
        "core",
    ),
    HubEntry(
        "flare-fiqasa",
        "benchmark",
        "ChanceFocus/flare-fiqasa",
        None,
        "test",
        "Frozen sentiment benchmark",
        "core",
    ),
    HubEntry(
        "flare-sm-cikm",
        "benchmark",
        "ChanceFocus/flare-sm-cikm",
        None,
        "test",
        "Frozen CIKM Rise/Fall benchmark",
        "core",
    ),
    HubEntry(
        "fingpt-forecaster-dow30",
        "train",
        "FinGPT/fingpt-forecaster-dow30-202305-202405",
        None,
        "train",
        "Dow 30 news + fundamentals → next-week move",
        "core",
    ),
    HubEntry(
        "fingpt-forecaster-dow30",
        "benchmark",
        "FinGPT/fingpt-forecaster-dow30-202305-202405",
        None,
        "test",
        "Frozen weekly direction benchmark (up vs down)",
        "core",
    ),
    HubEntry(
        "flare-convfinqa",
        "benchmark",
        "ChanceFocus/flare-convfinqa",
        None,
        "test",
        "Frozen multi-turn numeric benchmark",
        "support",
    ),
    # --- Quant / report reasoning (supports trading decisions) ---
    HubEntry(
        "flare-finqa",
        "train",
        "ChanceFocus/flare-finqa",
        None,
        "train",
        "Table/report numeric QA — earnings & filings math",
        "support",
        6000,
    ),
    HubEntry(
        "flare-finqa",
        "eval",
        "ChanceFocus/flare-finqa",
        None,
        "test",
        "FinQA held-out eval",
        "support",
    ),
    HubEntry(
        "flare-finqa",
        "benchmark",
        "ChanceFocus/flare-finqa",
        None,
        "test",
        "Financial numeric reasoning benchmark",
        "support",
    ),
    HubEntry(
        "flare-convfinqa",
        "train",
        "ChanceFocus/flare-convfinqa",
        None,
        "train",
        "Multi-turn financial QA over reports",
        "support",
        5000,
    ),
    HubEntry(
        "flare-convfinqa",
        "eval",
        "ChanceFocus/flare-convfinqa",
        None,
        "test",
        "ConvFinQA held-out",
        "support",
    ),
    # ChanceFocus/flare-tatqa only ships a test split; use next-tat for train.
    HubEntry(
        "tatqa",
        "train",
        "next-tat/TAT-QA",
        None,
        "train",
        "Hybrid table+text financial QA (TAT-QA train)",
        "support",
        5000,
    ),
    HubEntry(
        "flare-tatqa",
        "eval",
        "ChanceFocus/flare-tatqa",
        None,
        "test",
        "TAT-QA / FLARE held-out",
        "support",
    ),
    HubEntry(
        "financebench",
        "train",
        "PatronusAI/financebench",
        None,
        "train",
        "Grounded 10-K / earnings analysis QA (train slice)",
        "analysis",
        100,
    ),
    HubEntry(
        "financebench",
        "eval",
        "PatronusAI/financebench",
        None,
        "train",
        "FinanceBench held-out slice (rows 100+; see offset note)",
        "analysis",
        150,
    ),
    HubEntry(
        "financebench",
        "benchmark",
        "PatronusAI/financebench",
        None,
        "train",
        "Formal analysis benchmark pack",
        "analysis",
        150,
    ),
    # --- Broader finance SFT (helps language; secondary for trading) ---
    HubEntry(
        "finance-alpaca",
        "train",
        "gbharti/finance-alpaca",
        None,
        "train",
        "General finance instruction pairs",
        "analysis",
        12000,
    ),
    HubEntry(
        "fingpt-fiqa-qa",
        "train",
        "FinGPT/fingpt-fiqa_qa",
        None,
        "train",
        "FiQA question answering SFT",
        "support",
        8000,
    ),
]


# Large market corpora — catalog only (do not auto-download).
MARKET_DATA_REFERENCES: list[dict[str, str]] = [
    {
        "hf_id": "paperswithbacktest/Stocks-Daily-Price",
        "note": "Daily OHLCV — use for backtests / tool envs, not token SFT",
    },
    {
        "hf_id": "defeatbeta/yahoo-finance-data",
        "note": "Yahoo-style fundamentals/prices — tool grounding",
    },
    {
        "hf_id": "linxy/USDT-M_Perpetual_Futures",
        "note": "Crypto perps — trading tool sandbox (large)",
    },
    {
        "hf_id": "c3po-ai/edgar-corpus",
        "note": "SEC EDGAR text — RAG / analysis, not primary RLVR",
    },
]


def _role_root(role: str) -> Path:
    root = project_root()
    mapping = {
        "train": root / "datasets",
        "eval": root / "evals",
        "benchmark": root / "benchmarks",
        "reference": root / "datasets" / "_references",
    }
    path = mapping[role]
    path.mkdir(parents=True, exist_ok=True)
    return path


def _dest_for(entry: HubEntry) -> Path:
    return _role_root(entry.role) / entry.key / entry.split


def _log(msg: str) -> None:
    print(msg, flush=True)


def _download_one(entry: HubEntry, force: bool) -> dict[str, Any]:
    from datasets import load_dataset

    dest = _dest_for(entry)
    marker = dest / "dataset_info.json"
    if dest.exists() and marker.exists() and not force:
        _log(f"SKIP {entry.role}/{entry.key}:{entry.split} (exists)")
        return {
            "key": entry.key,
            "role": entry.role,
            "status": "skipped",
            "path": str(dest),
            **asdict(entry),
        }

    _log(f"DOWNLOAD {entry.role}/{entry.key} <- {entry.hf_id} [{entry.split}]")
    t0 = time.time()
    token = __import__("os").environ.get("HF_TOKEN") or None
    kwargs: dict[str, Any] = {"token": token} if token else {}
    if entry.config:
        ds = load_dataset(entry.hf_id, entry.config, split=entry.split, **kwargs)
    else:
        ds = load_dataset(entry.hf_id, split=entry.split, **kwargs)

    # FinanceBench "eval" uses offset 100+ in Inferna; keep a contiguous slice here.
    if entry.key == "financebench" and entry.role in {"eval", "benchmark"}:
        start = 100
        end = start + (entry.max_rows or 150)
        ds = ds.select(range(start, min(end, len(ds))))
    elif entry.max_rows and len(ds) > entry.max_rows:
        ds = ds.select(range(entry.max_rows))

    dest.mkdir(parents=True, exist_ok=True)
    ds.save_to_disk(str(dest))
    meta = {
        **asdict(entry),
        "rows": len(ds),
        "columns": list(ds.column_names),
        "downloaded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "seconds": round(time.time() - t0, 1),
        "path": str(dest),
    }
    (dest / "finetuner_entry.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    _log(f"  OK {len(ds)} rows -> {dest} ({meta['seconds']}s)")
    return {"status": "downloaded", **meta}


def _write_catalog(results: list[dict[str, Any]]) -> None:
    root = project_root()
    catalog = {
        "objective": "Best trading-oriented LLM: analysis + risk + portfolio + market direction",
        "layout": {
            "datasets": "SFT / GRPO training corpora",
            "evals": "Held-out splits for iterative scoring",
            "benchmarks": "Frozen packs for final reporting",
        },
        "pipeline": [
            "1) SFT on matched trading + finance mix (movement, sentiment, FinQA, filings)",
            "2) GRPO/RLVR with verifiers (Rise/Fall, numeric match, risk constraints)",
            "3) Tool-use / agentic stage (quotes, portfolio sim, risk calc) with trajectory SFT + RL",
            "4) Eval on evals/ → fix data/rewards → retrain",
            "5) Final freeze score on benchmarks/ (no tuning on this split)",
        ],
        "entries": [asdict(e) for e in CATALOG],
        "market_data_references": MARKET_DATA_REFERENCES,
        "download_results": results,
    }
    for folder in ("datasets", "evals", "benchmarks"):
        path = root / folder
        path.mkdir(parents=True, exist_ok=True)
        (path / "CATALOG.json").write_text(json.dumps(catalog, indent=2), encoding="utf-8")

    pipeline_md = root / "datasets" / "TRADING_PIPELINE.md"
    pipeline_md.write_text(
        """# Trading model pipeline

## Is SFT → GRPO → agentic tools → eval → iterate → final benchmark correct?

**Yes — with one extra stage and a hard train/eval split.**

1. **SFT (foundation)** — Teach format + domain language on trading-heavy mix:
   stock movement, sentiment, FinQA/ConvFinQA, FinanceBench-style analysis,
   optional textbook-derived Q/A (see below).
2. **RLVR / GRPO (verifiable skills)** — Optimize what you can score automatically:
   Rise/Fall, numeric answers, risk-limit compliance, PnL/proxy rewards in a sim.
3. **Tool / agent stage** — Separate from pure text GRPO:
   - Trajectory SFT on (observation → tool call → result → answer)
   - Then RL in a paper-trading / portfolio gym (quotes, positions, risk checks)
4. **Iterative eval** — Score `evals/` often; change data/rewards, not the benchmark.
5. **Final benchmark** — Report once on frozen `benchmarks/`.

General finance (filings QA, accounting) **helps** as support skills; keep the
**majority of tokens and reward weight on trading tasks** (direction, sentiment,
risk, portfolio actions).

## Do textbooks help?

Yes, if you convert them into **supervised pairs** or **verified problems**:
definitions, risk formulas, portfolio constraints, worked examples → Q/A or
“compute VaR / Sharpe / position size” with numeric ground truth.
Raw PDF dump into context without targets is weak for SFT/GRPO.

Suggested textbook extraction targets:
- position sizing / Kelly / risk parity
- factor models, beta, drawdown, VaR/CVaR
- options greeks (if in scope)
- portfolio optimization constraints

Put extracted JSONL under `datasets/textbooks/` (not auto-downloaded).

## Folders

| Path | Use |
|------|-----|
| `datasets/` | Train corpora |
| `evals/` | Dev / iteration scoring |
| `benchmarks/` | Final report only |
""",
        encoding="utf-8",
    )
    _log(f"Wrote catalog + {pipeline_md}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true")
    parser.add_argument(
        "--only",
        type=str,
        default="",
        help="Comma-separated keys (e.g. flare-sm-acl,financebench)",
    )
    parser.add_argument(
        "--roles",
        type=str,
        default="train,eval,benchmark",
        help="Comma-separated roles to download",
    )
    args = parser.parse_args()

    load_env_file()
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    roles = {x.strip() for x in args.roles.split(",") if x.strip()}

    selected = [
        e
        for e in CATALOG
        if e.role in roles and (not only or e.key in only)
    ]
    _log(f"Preparing {len(selected)} hub entries under {project_root()}")
    results: list[dict[str, Any]] = []
    errors: list[str] = []
    for entry in selected:
        try:
            results.append(_download_one(entry, force=args.force))
        except Exception as exc:  # noqa: BLE001 — continue catalog on partial failure
            msg = f"FAIL {entry.role}/{entry.key}: {exc}"
            _log(msg)
            errors.append(msg)
            results.append({**asdict(entry), "status": "error", "error": str(exc)})

    _write_catalog(results)
    ref_path = _role_root("reference") / "market_data.json"
    ref_path.write_text(json.dumps(MARKET_DATA_REFERENCES, indent=2), encoding="utf-8")
    _log(f"Reference market datasets listed at {ref_path}")

    if errors:
        _log(f"Completed with {len(errors)} error(s).")
        return 1
    _log("All selected downloads OK.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
