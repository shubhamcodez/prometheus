"""Try session variants on the QNN NPU and report node placement (ORT profile) or the exact error."""

from __future__ import annotations

import collections
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import onnxruntime as ort  # noqa: E402

from finetuner.inference.qnn_npu import find_qnn_npu_device, htp_provider_options  # noqa: E402

MODEL = Path(__file__).resolve().parents[1] / "models" / "qwen2.5-0.5b-instruct-onnx-genai" / "model.onnx"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("npu_profile")
OUT.mkdir(parents=True, exist_ok=True)


def feeds(session, past: int, seq: int = 1):
    out = {}
    for item in session.get_inputs():
        name = item.name
        if name == "input_ids":
            out[name] = np.ones((1, seq), dtype=np.int64)
        elif name == "attention_mask":
            out[name] = np.ones((1, past + seq), dtype=np.int64)
        elif name == "position_ids":
            out[name] = np.arange(past, past + seq, dtype=np.int64).reshape(1, -1)
        else:
            dt = np.float16 if "float16" in item.type else np.float32
            out[name] = np.zeros((1, 2, past, 64), dtype=dt)
    return out


def run_variant(label, *, overrides=None, config=None, provider_extra=None, past=8):
    print(f"\n=== {label} ===", flush=True)
    options = ort.SessionOptions()
    options.log_severity_level = 3
    options.enable_profiling = True
    options.profile_file_prefix = str(OUT / f"variant_{label}")
    for key, value in (config or {}).items():
        options.add_session_config_entry(key, value)
    for name, value in (overrides or {}).items():
        options.add_free_dimension_override_by_name(name, value)
    opts = htp_provider_options()
    opts.update(provider_extra or {})
    options.add_provider_for_devices([find_qnn_npu_device()], opts)
    started = time.perf_counter()
    try:
        session = ort.InferenceSession(str(MODEL), sess_options=options)
    except Exception as exc:
        msg = f"{type(exc).__name__}: {exc}"
        print("SESSION ERROR:", msg[:1500])
        return {"label": label, "error": msg[:3000]}
    load = time.perf_counter() - started
    print(f"loaded {load:.1f}s providers={session.get_providers()}")
    try:
        session.run(None, feeds(session, past))
        session.run(None, feeds(session, past))
    except Exception as exc:
        msg = f"{type(exc).__name__}: {exc}"
        print("RUN ERROR:", msg[:1500])
        return {"label": label, "load_s": load, "run_error": msg[:3000]}
    events = json.loads(Path(session.end_profiling()).read_text(encoding="utf-8"))
    tally = collections.defaultdict(collections.Counter)
    for e in events:
        if e.get("cat") == "Node" and e.get("name", "").endswith("_kernel_time"):
            a = e["args"]
            tally[a.get("provider", "?")][a.get("op_name", "?")] += 1
    summary = {p: {"events": sum(c.values()), "ops": dict(c.most_common(8))} for p, c in tally.items()}
    print(json.dumps(summary, indent=1))
    return {"label": label, "load_s": load, "providers": session.get_providers(), "placement": summary}


if __name__ == "__main__":
    ort.register_execution_provider_library("QNNExecutionProvider", __import__("onnxruntime_qnn").get_library_path())
    inp = ort.InferenceSession(str(MODEL), providers=["CPUExecutionProvider"])
    print([(i.name, i.shape) for i in inp.get_inputs()[:4]], [(o.name, o.shape) for o in inp.get_outputs()[:3]])
    results = []
    which = sys.argv[2:] or ["nofallback", "static"]
    if "nofallback" in which:
        results.append(run_variant("nofallback", config={"session.disable_cpu_ep_fallback": "1"}))
    if "static" in which:
        results.append(run_variant("static", overrides={"batch_size": 1, "sequence_length": 1, "past_sequence_length": 8, "total_sequence_length": 9}))
    (OUT / "variants.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
