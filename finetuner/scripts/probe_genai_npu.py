"""Load an ONNX-GenAI package through the shared QNN/NPU loader and run one prompt.

Uses finetuner.inference.qnn_npu (the same code path as the served app), so the HTP
option block lives in one place. Prints the node-placement evidence (ORT profile tally).

Usage: python scripts/probe_genai_npu.py [model_dir] [--prompt TEXT] [--raw] [--profile-dir DIR]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DEFAULT_DIR = Path(__file__).resolve().parents[1] / "models" / "qwen2.5-0.5b-instruct-onnx-genai"
LEGACY_DIR = Path.home() / ".finetuner" / "bench" / "models" / "qwen2.5-0.5b-instruct-onnx-genai"


def chatml(user: str) -> str:
    return f"<|im_start|>user\n{user}<|im_end|>\n<|im_start|>assistant\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("model_dir", nargs="?", default="")
    parser.add_argument("--prompt", default="Reply with one word: ready")
    parser.add_argument("--raw", action="store_true", help="send the prompt without the ChatML wrapper")
    parser.add_argument("--max-tokens", type=int, default=16)
    parser.add_argument("--profile-dir", default="")
    parser.add_argument("--json-out", default="")
    args = parser.parse_args()
    if args.profile_dir:
        os.environ["FINETUNER_NPU_PROFILE_DIR"] = args.profile_dir
    model_dir = Path(args.model_dir) if args.model_dir else (DEFAULT_DIR if DEFAULT_DIR.is_dir() else LEGACY_DIR)

    from finetuner.inference.qnn_npu import find_qnn_npu_device, load_onnx_model

    print("QNN NPU device:", find_qnn_npu_device())
    started = time.perf_counter()
    loaded = load_onnx_model(str(model_dir), log=print)
    load_ms = 1000 * (time.perf_counter() - started)
    print(f"loaded in {load_ms:.0f} ms")
    print("evidence:", loaded.evidence())
    for warning in loaded.warnings:
        print("warning:", warning)
    prompt = args.prompt if args.raw else chatml(args.prompt)
    started = time.perf_counter()
    text = loaded.generate(prompt, args.max_tokens)
    gen_ms = 1000 * (time.perf_counter() - started)
    print(f"generated in {gen_ms:.0f} ms: {text!r}")
    result = {
        "prompt": args.prompt,
        "chatml": not args.raw,
        "response": text,
        "load_ms": round(load_ms),
        "generate_ms": round(gen_ms),
        "runtime": loaded.runtime,
        "device": loaded.device,
        "providers": loaded.providers,
        "genai_device_type": loaded.genai_device_type,
        "placement": loaded.placement,
        "warnings": loaded.warnings,
    }
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
