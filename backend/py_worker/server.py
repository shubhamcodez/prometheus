"""Minimal Python leaf worker for irreducibly Python ML & tool ecosystems.

Invoked lazily by the C++26 Prometheus backend over loopback JSON-RPC / HTTP:
  - ML post-training & distillation (torch, transformers, trl, peft, bitsandbytes, unsloth, weightspace)
  - Model evals & representation analysis (lighteval, scikit-learn, umap-learn)
  - Optimum quantization (openvino, onnxruntime, awq)
  - Hard-Python JARVIS tools (playwright, python-pptx/docx/openpyxl, yfinance, python sandbox)
  - Strangler-fig ASGI dispatch for any long-tail route still migrating to C++26
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
import uuid
from dataclasses import asdict, is_dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

# Ensure backend/ is on sys.path
_BACKEND_DIR = str(Path(__file__).resolve().parent.parent)
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)


_JOBS_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}


def _json_default(obj: Any) -> Any:
    if is_dataclass(obj) and not isinstance(obj, type):
        return asdict(obj)
    if isinstance(obj, Path):
        return str(obj)
    if hasattr(obj, "value"):
        return obj.value
    if hasattr(obj, "to_dict") and callable(obj.to_dict):
        return obj.to_dict()
    return str(obj)


def _record_job(job_id: str, **updates: Any) -> dict[str, Any]:
    with _JOBS_LOCK:
        job = _JOBS.setdefault(
            job_id,
            {
                "id": job_id,
                "status": "queued",
                "logs": [],
                "metrics": {},
                "artifacts": {},
                "error": "",
                "started_at": time.time(),
                "finished_at": None,
            },
        )
        if "log" in updates:
            line = str(updates.pop("log"))
            job["logs"].append({"ts": time.time(), "message": line})
            if len(job["logs"]) > 500:
                job["logs"] = job["logs"][-500:]
        job.update(updates)
        return dict(job)


def _spawn_ml_job(kind: str, fn, params: dict[str, Any]) -> dict[str, Any]:
    job_id = f"{kind}_{uuid.uuid4().hex[:10]}"
    cancel_flag = threading.Event()
    _record_job(job_id, kind=kind, status="running", params=params, _cancel=cancel_flag)

    def _run() -> None:
        def _log(msg: str) -> None:
            _record_job(job_id, log=msg)

        try:
            res = fn(params, _log, cancel_flag.is_set)
            _record_job(
                job_id,
                status="completed",
                result=res,
                finished_at=time.time(),
            )
        except Exception as exc:
            _record_job(
                job_id,
                status="failed",
                error=f"{type(exc).__name__}: {exc}",
                traceback=traceback.format_exc()[-2000:],
                finished_at=time.time(),
            )

    t = threading.Thread(target=_run, name=f"py-worker-{job_id}", daemon=True)
    t.start()
    return {"ok": True, "job_id": job_id, "status": "running", "kind": kind}


def _handle_ml_methods(_params: dict[str, Any]) -> dict[str, Any]:
    from py_worker.ml_core.training.methods import list_methods

    return {
        "methods": [
            {
                "id": m.id,
                "name": m.name,
                "description": m.description,
                "requires_preferences": getattr(m, "requires_preferences", False),
                "requires_reward": getattr(m, "requires_reward", False),
            }
            for m in list_methods()
        ]
    }


def _handle_ml_eval_tasks(_params: dict[str, Any]) -> dict[str, Any]:
    from py_worker.ml_core.eval.tasks import EVAL_TASKS

    return {
        "tasks": [
            {
                "id": tid,
                "name": task.name,
                "description": getattr(task, "description", ""),
                "metric": getattr(task, "metric", "acc"),
                "category": getattr(task, "category", "general"),
            }
            for tid, task in EVAL_TASKS.items()
        ]
    }


def _handle_ml_datasets(_params: dict[str, Any]) -> dict[str, Any]:
    from py_worker.ml_core.datasets.presets import DATASET_PRESETS

    return {
        "presets": [
            {
                "id": pid,
                "name": getattr(p, "name", pid),
                "description": getattr(p, "description", ""),
                "hf_id": getattr(p, "hf_id", ""),
                "format": getattr(p, "format", "sft"),
            }
            for pid, p in DATASET_PRESETS.items()
        ]
    }


def _handle_ml_recommend(params: dict[str, Any]) -> dict[str, Any]:
    from py_worker.ml_core.recommend.advice import build_advice

    return {"advice": build_advice(**params)}


def _handle_ml_quantize_specs(_params: dict[str, Any]) -> dict[str, Any]:
    from py_worker.ml_core.quantization.specs import GGUF_QUANT_TYPES, backend_specs

    return {
        "backends": [asdict(b) for b in backend_specs()],
        "gguf_quant_types": dict(GGUF_QUANT_TYPES),
    }


def _handle_ml_train_start(params: dict[str, Any]) -> dict[str, Any]:
    def _runner(p: dict[str, Any], log, _is_cancelled):
        from py_worker.ml_core.core.job import TrainingConfig
        from py_worker.ml_core.training.runner import train

        cfg_data = dict(p.get("training") or {})
        valid_fields = {f.name for f in TrainingConfig.__dataclass_fields__.values()}
        cfg = TrainingConfig(**{k: v for k, v in cfg_data.items() if k in valid_fields})
        out_dir = str(p.get("output_dir") or Path(_BACKEND_DIR).parent / "user_data" / "lab_runs" / f"train_{int(time.time())}")
        trained = train(
            model_path=str(p.get("model_path") or ""),
            output_dir=out_dir,
            training=cfg,
            dataset_path=str(p.get("dataset_path") or ""),
            log_callback=log,
        )
        return {"output_path": trained, "method": cfg.training_method}

    return _spawn_ml_job("train", _runner, params)


def _handle_ml_distill_start(params: dict[str, Any]) -> dict[str, Any]:
    def _runner(p: dict[str, Any], log, _is_cancelled):
        from py_worker.ml_core.core.job import TrainingConfig
        from py_worker.ml_core.distillation.config import DistillationConfig
        from py_worker.ml_core.distillation.runner import run_distillation

        d_cfg = DistillationConfig.from_dict(p.get("distillation") or {})
        t_data = dict(p.get("training") or {})
        valid_fields = {f.name for f in TrainingConfig.__dataclass_fields__.values()}
        t_cfg = TrainingConfig(**{k: v for k, v in t_data.items() if k in valid_fields})
        out_dir = str(p.get("output_dir") or Path(_BACKEND_DIR).parent / "user_data" / "lab_runs" / f"distill_{int(time.time())}")
        student, manifest = run_distillation(
            dataset_path=str(p.get("dataset_path") or ""),
            output_dir=out_dir,
            config=d_cfg,
            training=t_cfg,
            log_callback=log,
        )
        return {"student_path": student, "manifest": manifest}

    return _spawn_ml_job("distill", _runner, params)


def _handle_ml_wsp_start(params: dict[str, Any]) -> dict[str, Any]:
    def _runner(p: dict[str, Any], log, is_cancelled):
        from py_worker.ml_core.core.job import TrainingConfig
        from py_worker.ml_core.wsp.agent import OneClickWSPAgent

        t_data = dict(p.get("training") or {})
        valid_fields = {f.name for f in TrainingConfig.__dataclass_fields__.values()}
        t_cfg = TrainingConfig(**{k: v for k, v in t_data.items() if k in valid_fields})
        out_dir = str(p.get("output_dir") or Path(_BACKEND_DIR).parent / "user_data" / "lab_runs" / f"wsp_{int(time.time())}")
        agent = OneClickWSPAgent(
            model_path=str(p.get("model_path") or ""),
            output_dir=out_dir,
            training=t_cfg,
            subject=str(p.get("subject") or t_cfg.wsp_subject or "mathematics"),
            openai_api_key=str(p.get("openai_api_key") or os.environ.get("OPENAI_API_KEY", "")),
            anthropic_api_key=str(p.get("anthropic_api_key") or os.environ.get("ANTHROPIC_API_KEY", "")),
            xai_api_key=str(p.get("xai_api_key") or os.environ.get("XAI_API_KEY", "")),
            log=log,
            is_cancelled=is_cancelled,
        )
        res = agent.run()
        return asdict(res) if is_dataclass(res) else str(res)

    return _spawn_ml_job("wsp", _runner, params)


def _handle_ml_eval_start(params: dict[str, Any]) -> dict[str, Any]:
    def _runner(p: dict[str, Any], log, _is_cancelled):
        suite = str(p.get("suite") or "")
        if suite in ("gold", "swe", "general", "humaneval", "gsm8k", "all"):
            from benchmarks.runner import run_suite

            log(f"Running JARVIS benchmark suite: {suite}")
            return run_suite(suite)
        from py_worker.ml_core.eval.runner import run_evals

        results = run_evals(
            model_path=str(p.get("model_path") or ""),
            task_ids=list(p.get("task_ids") or []),
            max_samples=int(p.get("max_samples") or 50),
            log_callback=log,
        )
        return {"results": [asdict(r) for r in results]}

    return _spawn_ml_job("eval", _runner, params)


def _handle_ml_analyze_start(params: dict[str, Any]) -> dict[str, Any]:
    def _runner(p: dict[str, Any], log, _is_cancelled):
        from py_worker.ml_core.analysis.config import AnalysisConfig
        from py_worker.ml_core.analysis.runner import run_analysis

        a_data = dict(p.get("analysis") or {})
        valid_fields = {f.name for f in AnalysisConfig.__dataclass_fields__.values()}
        cfg = AnalysisConfig(**{k: v for k, v in a_data.items() if k in valid_fields})
        out_dir = str(p.get("output_dir") or Path(_BACKEND_DIR).parent / "user_data" / "lab_runs" / f"analysis_{int(time.time())}")
        artifact = run_analysis(
            model_path=str(p.get("model_path") or ""),
            dataset_path=str(p.get("dataset_path") or ""),
            output_dir=out_dir,
            config=cfg,
            reference_model_path=p.get("reference_model_path") or None,
            log_callback=log,
        )
        return {"artifact_path": str(artifact)}

    return _spawn_ml_job("analyze", _runner, params)


def _handle_ml_quantize_start(params: dict[str, Any]) -> dict[str, Any]:
    def _runner(p: dict[str, Any], log, _is_cancelled):
        from py_worker.ml_core.quantization.runner import quantize_model
        from py_worker.ml_core.quantization.specs import QuantizationConfig

        q_data = dict(p.get("quantization") or {})
        valid_fields = {f.name for f in QuantizationConfig.__dataclass_fields__.values()}
        cfg = QuantizationConfig(**{k: v for k, v in q_data.items() if k in valid_fields})
        out_dir = str(p.get("output_dir") or Path(_BACKEND_DIR).parent / "user_data" / "lab_runs" / f"quant_{int(time.time())}")
        out_path = quantize_model(
            model_path=str(p.get("model_path") or ""),
            output_dir=out_dir,
            config=cfg,
            log_callback=log,
        )
        return {"output_path": str(out_path)}

    return _spawn_ml_job("quantize", _runner, params)


def _handle_tool_python_sandbox(params: dict[str, Any]) -> dict[str, Any]:
    from tools.python_sandbox import run_python

    return run_python(
        code=str(params.get("code") or ""),
        timeout_sec=int(params.get("timeout_sec") or 15),
        language=str(params.get("language") or "python"),
    )


def _handle_tool_office_check(params: dict[str, Any]) -> dict[str, Any]:
    from tools.office_check import check_office_file

    return check_office_file(str(params.get("path") or ""))


def _handle_tool_finance(params: dict[str, Any]) -> dict[str, Any]:
    from tools.finance_data import fetch_finance_bundle

    return fetch_finance_bundle(
        tickers=list(params.get("tickers") or []),
        period=str(params.get("period") or "6mo"),
    )


def _handle_tool_browser(params: dict[str, Any]) -> dict[str, Any]:
    from agents.browser_use.agent import run_browser_task

    return run_browser_task(
        goal=str(params.get("goal") or ""),
        start_url=str(params.get("url") or ""),
    )


def _handle_ml_telemetry(_params: dict[str, Any]) -> dict[str, Any]:
    from py_worker.ml_core.monitor.stats import StatsCollector

    return StatsCollector.collect().to_dict()


def _handle_jobs_list(_params: dict[str, Any]) -> dict[str, Any]:
    with _JOBS_LOCK:
        items = [
            {k: v for k, v in j.items() if not k.startswith("_")}
            for j in sorted(_JOBS.values(), key=lambda x: x.get("started_at", 0), reverse=True)
        ]
    return {"jobs": items}


def _handle_jobs_cancel(params: dict[str, Any]) -> dict[str, Any]:
    jid = str(params.get("job_id") or "")
    with _JOBS_LOCK:
        job = _JOBS.get(jid)
        if not job:
            return {"ok": False, "error": "job not found"}
        ev = job.get("_cancel")
        if ev is not None:
            ev.set()
        job["status"] = "cancelling"
    return {"ok": True, "job_id": jid, "status": "cancelling"}


_METHODS = {
    "health": lambda _p: {"ok": True, "worker": "prometheus-py-worker", "version": "0.5.0"},
    "ml.methods": _handle_ml_methods,
    "ml.eval_tasks": _handle_ml_eval_tasks,
    "ml.datasets": _handle_ml_datasets,
    "ml.recommend": _handle_ml_recommend,
    "ml.quantize_specs": _handle_ml_quantize_specs,
    "ml.train.start": _handle_ml_train_start,
    "ml.distill.start": _handle_ml_distill_start,
    "ml.wsp.start": _handle_ml_wsp_start,
    "ml.eval.start": _handle_ml_eval_start,
    "ml.analyze.start": _handle_ml_analyze_start,
    "ml.quantize.start": _handle_ml_quantize_start,
    "ml.telemetry": _handle_ml_telemetry,
    "jobs.list": _handle_jobs_list,
    "jobs.cancel": _handle_jobs_cancel,
    "tool.python_sandbox": _handle_tool_python_sandbox,
    "tool.office_check": _handle_tool_office_check,
    "tool.finance": _handle_tool_finance,
    "tool.browser": _handle_tool_browser,
}


class _RpcHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, _fmt: str, *_args: Any) -> None:
        return

    def _send_json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, default=_json_default, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send_json(200, _METHODS["health"]({}))
            return
        self._send_json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            req = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": f"invalid json: {exc}"})
            return
        method = str(req.get("method") or "")
        params = req.get("params") if isinstance(req.get("params"), dict) else {}
        fn = _METHODS.get(method)
        if fn is None:
            self._send_json(404, {"ok": False, "error": f"unknown method: {method}"})
            return
        try:
            result = fn(params)
            self._send_json(200, {"ok": True, "result": result})
        except Exception as exc:
            self._send_json(
                500,
                {
                    "ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                    "traceback": traceback.format_exc()[-1500:],
                },
            )


def serve(host: str = "127.0.0.1", port: int = 8011) -> None:
    httpd = ThreadingHTTPServer((host, port), _RpcHandler)
    print(f"prometheus-py-worker listening on http://{host}:{port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    p = int(os.environ.get("PROMETHEUS_PY_WORKER_PORT", "8011"))
    serve(port=p)
