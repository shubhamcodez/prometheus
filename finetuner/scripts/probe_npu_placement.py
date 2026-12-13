"""Show which ORT execution provider ran each node of a QNN-bound session (profile-based).

Usage: python scripts/probe_npu_placement.py [model_dir] [--out DIR] [--prompt TEXT]
Creates the session through finetuner.inference.qnn_npu with ORT profiling enabled, runs one
short generation, ends the profile, and prints a per-provider node/op tally.
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DEFAULT_DIR = Path(__file__).resolve().parents[1] / "models" / "qwen2.5-0.5b-instruct-onnx-genai"


def summarize_profile(path: Path) -> dict:
    events = json.loads(path.read_text(encoding="utf-8"))
    by_provider: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    time_us: dict[str, int] = collections.defaultdict(int)
    for event in events:
        if event.get("cat") != "Node" or not event.get("name", "").endswith("_kernel_time"):
            continue
        args = event.get("args", {})
        provider = args.get("provider", "?")
        by_provider[provider][args.get("op_name", "?")] += 1
        time_us[provider] += int(event.get("dur", 0))
    return {
        "profile_file": str(path),
        "node_events_by_provider": {p: sum(c.values()) for p, c in by_provider.items()},
        "kernel_time_us_by_provider": dict(time_us),
        "top_ops_by_provider": {p: c.most_common(12) for p, c in by_provider.items()},
        "matmul_gemm_by_provider": {
            p: {op: n for op, n in c.items() if op in ("MatMul", "Gemm", "MatMulNBits", "MatMulInteger")}
            for p, c in by_provider.items()
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("model_dir", nargs="?", default=str(DEFAULT_DIR))
    parser.add_argument("--out", default="npu_profile")
    parser.add_argument("--prompt", default="Reply with one word: ready")
    args = parser.parse_args()

    import onnxruntime as ort

    from finetuner.inference.qnn_npu import (
        _make_tokenizer,
        _session_generate_fn,
        find_qnn_npu_device,
        onnx_model_file,
        open_qnn_session,
    )

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    model_dir = Path(args.model_dir)
    options = ort.SessionOptions()
    options.enable_profiling = True
    options.profile_file_prefix = str(out / "ort_profile")
    started = time.perf_counter()
    session = open_qnn_session(onnx_model_file(str(model_dir)), session_options=options, device=find_qnn_npu_device())
    print(f"session created in {time.perf_counter() - started:.1f}s providers={session.get_providers()}")
    tokenizer, _ = _make_tokenizer(model_dir, None)
    generate = _session_generate_fn(session, model_dir, tokenizer)
    started = time.perf_counter()
    text = generate(args.prompt, 8)
    print(f"generated in {1000 * (time.perf_counter() - started):.0f} ms: {text!r}")
    profile = Path(session.end_profiling())
    summary = summarize_profile(profile)
    (out / "placement_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
