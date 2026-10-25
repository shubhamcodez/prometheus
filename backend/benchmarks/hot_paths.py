"""Local latency baselines for hot paths that do not need an LLM key.

Run from backend/:

    python -m benchmarks.hot_paths

Writes JSON to benchmarks/data/last_hot_paths.json and prints a summary.
"""
from __future__ import annotations

import json
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import patch


def _ms(samples: list[float]) -> dict[str, float]:
    return {
        "n": len(samples),
        "p50_ms": round(statistics.median(samples) * 1000, 3),
        "mean_ms": round(statistics.fmean(samples) * 1000, 3),
        "p95_ms": round(sorted(samples)[max(0, int(len(samples) * 0.95) - 1)] * 1000, 3),
    }


def _time(fn, *, warm: int = 2, runs: int = 40) -> dict[str, float]:
    for _ in range(warm):
        fn()
    samples: list[float] = []
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - t0)
    return _ms(samples)


def bench_prompt_assembly() -> dict[str, float]:
    from memory.prompt_assembly import assemble_turn_context

    history = []
    for i in range(12):
        history.append({"role": "user", "content": f"message {i} about the build and deploy"})
        history.append({"role": "assistant", "content": f"reply {i} keeping it short"})
    memory = "\n".join(f"- fact {i}: prefers dark mode and pytest" for i in range(20))

    def once():
        pack = assemble_turn_context(
            user_message="what did we decide about the deploy window?",
            history=history,
            memory_context=memory,
            project_rules="Prefer apply_patch. Do not invent credentials.",
            untrusted_tools=True,
        )
        assert pack.system and pack.user_message
        return pack

    return _time(once, warm=3, runs=50)


def bench_retrieval() -> dict[str, float]:
    from memory.store import Chunk, MemoryStore
    from memory.retrieval import retrieve

    store = MemoryStore()
    store.persist = lambda: None
    for i in range(120):
        store.add(
            Chunk(
                chunk_id=f"c{i}",
                content=f"deploy window weekday morning item {i} pytest overlay",
                source_type="chat",
                source_id="bench",
            ),
            [float((i % 7) + 1), float((i % 5) + 1), float((i % 3) + 1)],
        )

    def once():
        hits = retrieve(store, "bench-key", "deploy window weekday morning", top_k=8, min_score=0.0)
        assert hits
        return hits

    with patch("memory.retrieval.embed_single", return_value=[2.0, 1.0, 1.0]):
        return _time(once, warm=3, runs=60)


def bench_tree_stamp() -> dict[str, float]:
    from tools.workspace_io import tree_stamp

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for i in range(80):
            folder = root / f"pkg{i % 8}"
            folder.mkdir(exist_ok=True)
            (folder / f"f{i}.txt").write_text("x" * (i + 1), encoding="utf-8")
        (root / "node_modules").mkdir()
        (root / "node_modules" / "skip.js").write_text("no", encoding="utf-8")

        with patch("tools.workspace_io._root", return_value=root):
            return _time(tree_stamp, warm=3, runs=80)


def bench_localize() -> dict[str, float]:
    from tools.localize import localize
    from tools.overlay_workspace import OverlayWorkspace

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "app.py").write_text(
            "def tax(amount):\n    return amount * 0.1\n\ndef main():\n    print(tax(10))\n",
            encoding="utf-8",
        )
        (root / "util.py").write_text("VALUE = 7\n", encoding="utf-8")
        (root / "README.md").write_text("tax helper\n", encoding="utf-8")
        ws = OverlayWorkspace(root)

        def once():
            out = localize(ws, "fix the tax helper in app.py", max_files=4)
            assert out.get("files") or out.get("ok") is not False
            return out

        return _time(once, warm=2, runs=30)


def bench_browser_sandbox_snapshot() -> dict[str, float]:
    from agents.browser_use.sandbox import SandboxSession

    session = SandboxSession()
    session.goto("search")

    def once():
        snap = session.snapshot()
        assert snap.elements
        return snap

    return _time(once, warm=5, runs=200)


def main() -> dict[str, dict[str, float]]:
    results = {
        "prompt_assembly": bench_prompt_assembly(),
        "retrieval_120": bench_retrieval(),
        "tree_stamp_80": bench_tree_stamp(),
        "localize_small": bench_localize(),
        "browser_sandbox_snapshot": bench_browser_sandbox_snapshot(),
    }
    out = Path(__file__).resolve().parent / "data" / "last_hot_paths.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {"ts": time.time(), "paths": results}
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2))
    print(f"Wrote {out}")
    return results


if __name__ == "__main__":
    main()
