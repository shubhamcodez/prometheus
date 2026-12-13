"""Real measured inference benches via llama.cpp (no estimates / mocks / cloud keys).

Hardware target: Windows ARM64 CPU (Snapdragon X Elite). Uses llama-bench for
tok/s sweeps and llama-server + OpenAI-compatible HTTP for TTFT / speculative /
prefix-cache. Writes scripts/bench_real_results.json + scripts/BENCH_REAL_RESULTS.md.
"""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_JSON = ROOT / "scripts" / "bench_real_results.json"
OUT_MD = ROOT / "scripts" / "BENCH_REAL_RESULTS.md"

BENCH_HOME = Path.home() / ".finetuner" / "bench"
LLAMA_DIR = BENCH_HOME / "llama-b11064-cpu-arm64"
MODEL = BENCH_HOME / "models" / "qwen2.5-0.5b-instruct-q4_k_m.gguf"
MOE_MODEL = BENCH_HOME / "models" / "OLMoE-1B-7B-0924-Instruct-Q2_K.gguf"

N_PROMPT = 128
N_GEN = 128
REPS = 3
THREADS = 8
NGL = 0  # CPU-only Adreno / no CUDA
CTX = 2048
SERVER_PORT = 18765
FIXED_PROMPT = (
    "Write a clear technical explanation of tokens-per-second in LLM inference. "
    "Cover prompt processing versus generation, and why batch size matters."
)


def _find_exe(name: str) -> Path:
    matches = list(LLAMA_DIR.rglob(name))
    if not matches:
        raise FileNotFoundError(f"{name} not found under {LLAMA_DIR}")
    return matches[0]


def _rss_mb(pid: int) -> float | None:
    try:
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"(Get-Process -Id {pid}).WorkingSet64 / 1MB",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode == 0 and completed.stdout.strip():
            return round(float(completed.stdout.strip()), 1)
    except Exception:
        return None
    return None


def _percentile(samples: list[float], p: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = max(0, min(len(ordered) - 1, int(round(p * (len(ordered) - 1)))))
    return ordered[idx]


def _stats(samples: list[float]) -> dict:
    if not samples:
        return {"n": 0}
    return {
        "n": len(samples),
        "mean": round(statistics.mean(samples), 3),
        "p50": round(statistics.median(samples), 3),
        "p95": round(_percentile(samples, 0.95), 3),
        "min": round(min(samples), 3),
        "max": round(max(samples), 3),
    }


def run_llama_bench(
    *,
    model: Path,
    label: str,
    extra: list[str] | None = None,
    n_prompt: int = N_PROMPT,
    n_gen: int = N_GEN,
) -> dict:
    bench = _find_exe("llama-bench.exe")
    cmd = [
        str(bench),
        "-m",
        str(model),
        "-p",
        str(n_prompt),
        "-n",
        str(n_gen),
        "-r",
        str(REPS),
        "-t",
        str(THREADS),
        "-ngl",
        str(NGL),
        "-o",
        "json",
        "--progress",
    ]
    if extra:
        cmd.extend(extra)
    print(">", " ".join(cmd), flush=True)
    t0 = time.perf_counter()
    completed = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
        cwd=str(LLAMA_DIR),
    )
    elapsed = time.perf_counter() - t0
    payload: dict = {
        "label": label,
        "command": cmd,
        "returncode": completed.returncode,
        "wall_s": round(elapsed, 3),
        "stderr_tail": (completed.stderr or "")[-4000:],
    }
    stdout = completed.stdout or ""
    try:
        # llama-bench JSON is a list of result objects
        start = stdout.find("[")
        end = stdout.rfind("]")
        if start >= 0 and end > start:
            rows = json.loads(stdout[start : end + 1])
        else:
            rows = json.loads(stdout)
        payload["raw"] = rows
        # Aggregate by test kind (pp / tg)
        by_kind: dict[str, list[float]] = {}
        for row in rows:
            samples = row.get("samples_ts")
            if isinstance(samples, list) and samples:
                vals = [float(v) for v in samples]
            elif row.get("avg_ts") is not None:
                vals = [float(row["avg_ts"])]
            else:
                continue
            if int(row.get("n_gen") or 0) > 0 and int(row.get("n_prompt") or 0) == 0:
                kind = "tg"
            elif int(row.get("n_prompt") or 0) > 0 and int(row.get("n_gen") or 0) == 0:
                kind = "pp"
            else:
                kind = f"pp{row.get('n_prompt', 0)}_tg{row.get('n_gen', 0)}"
            by_kind.setdefault(kind, []).extend(vals)
            # Capture measured memory-ish fields when present
            payload.setdefault("model_size_bytes", row.get("model_size"))
            payload.setdefault("backends", row.get("backends"))
            payload.setdefault("cpu_info", row.get("cpu_info"))
            payload.setdefault("type_k", row.get("type_k"))
            payload.setdefault("type_v", row.get("type_v"))
            payload.setdefault("flash_attn", row.get("flash_attn"))
        summary = {}
        for kind, vals in by_kind.items():
            summary[kind] = _stats(vals)
            summary[f"{kind}_samples"] = [round(v, 3) for v in vals]
        payload["summary"] = summary
        if "tg" in summary:
            payload["tok_s_mean"] = summary["tg"]["mean"]
            payload["tok_s_p50"] = summary["tg"]["p50"]
            payload["tok_s_p95"] = summary["tg"]["p95"]
            payload["pp_tok_s_mean"] = (summary.get("pp") or {}).get("mean")
            payload["phase"] = "tg"
        elif summary:
            first = next(k for k in summary if not k.endswith("_samples"))
            payload["tok_s_mean"] = summary[first]["mean"]
            payload["tok_s_p50"] = summary[first]["p50"]
            payload["tok_s_p95"] = summary[first]["p95"]
            payload["phase"] = first
    except Exception as exc:
        payload["parse_error"] = str(exc)
        payload["stdout_tail"] = stdout[-4000:]
    return payload


class LlamaServer:
    def __init__(self, model: Path, extra: list[str] | None = None, port: int = SERVER_PORT):
        self.model = model
        self.extra = extra or []
        self.port = port
        self.proc: subprocess.Popen | None = None
        self.cmd: list[str] = []

    def start(self) -> None:
        server = _find_exe("llama-server.exe")
        self.cmd = [
            str(server),
            "-m",
            str(self.model),
            "--host",
            "127.0.0.1",
            "--port",
            str(self.port),
            "-c",
            str(CTX),
            "-t",
            str(THREADS),
            "-ngl",
            str(NGL),
            "--jinja",
        ]
        self.cmd.extend(self.extra)
        print(">", " ".join(self.cmd), flush=True)
        self.proc = subprocess.Popen(
            self.cmd,
            cwd=str(LLAMA_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        deadline = time.time() + 180
        last_err = ""
        while time.time() < deadline:
            if self.proc.poll() is not None:
                out = self.proc.stdout.read() if self.proc.stdout else ""
                raise RuntimeError(f"llama-server exited early:\n{out[-2000:]}")
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{self.port}/health", timeout=2
                ) as resp:
                    if resp.status == 200:
                        return
            except Exception as exc:
                last_err = str(exc)
                time.sleep(0.5)
        raise TimeoutError(f"llama-server health check failed: {last_err}")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None

    def chat(
        self, prompt: str, max_tokens: int = 64, stream: bool = True
    ) -> dict:
        body = json.dumps(
            {
                "model": "local",
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": max_tokens,
                "temperature": 0.0,
                "stream": stream,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/v1/chat/completions",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.perf_counter()
        ttft = None
        tokens = 0
        text_parts: list[str] = []
        with urllib.request.urlopen(req, timeout=300) as resp:
            if stream:
                for raw in resp:
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
                    content = delta.get("content")
                    if content:
                        if ttft is None:
                            ttft = (time.perf_counter() - t0) * 1000.0
                        tokens += 1
                        text_parts.append(content)
            else:
                payload = json.loads(resp.read().decode("utf-8"))
                content = (payload.get("choices") or [{}])[0].get("message", {}).get(
                    "content", ""
                )
                text_parts.append(content)
                # Approximate token count from usage if present
                usage = payload.get("usage") or {}
                tokens = int(usage.get("completion_tokens") or max(1, len(content.split())))
                ttft = (time.perf_counter() - t0) * 1000.0
        total_ms = (time.perf_counter() - t0) * 1000.0
        gen_ms = max(0.001, total_ms - (ttft or 0.0))
        return {
            "tokens": tokens,
            "ttft_ms": round(ttft or total_ms, 3),
            "total_ms": round(total_ms, 3),
            "tok_s": round(tokens / (gen_ms / 1000.0), 3) if tokens else 0.0,
            "text": "".join(text_parts)[:200],
        }


def bench_server_suite(
    label: str, extra: list[str] | None = None, max_tokens: int = 64, rounds: int = REPS
) -> dict:
    server = LlamaServer(MODEL, extra=extra)
    result: dict = {"label": label, "extra": extra or [], "rounds": []}
    try:
        server.start()
        result["command"] = server.cmd
        result["rss_mb_after_load"] = (
            _rss_mb(server.proc.pid) if server.proc else None
        )
        # warmup
        server.chat(FIXED_PROMPT, max_tokens=16, stream=True)
        samples_tps: list[float] = []
        samples_ttft: list[float] = []
        samples_lat: list[float] = []
        for i in range(rounds):
            row = server.chat(FIXED_PROMPT, max_tokens=max_tokens, stream=True)
            result["rounds"].append(row)
            samples_tps.append(row["tok_s"])
            samples_ttft.append(row["ttft_ms"])
            samples_lat.append(row["total_ms"])
            print(
                f"  [{label}] round {i+1}: {row['tok_s']} tok/s  TTFT {row['ttft_ms']} ms  "
                f"total {row['total_ms']} ms  tokens={row['tokens']}",
                flush=True,
            )
        result["tok_s"] = _stats(samples_tps)
        result["ttft_ms"] = _stats(samples_ttft)
        result["latency_ms"] = _stats(samples_lat)
        result["rss_mb_after_runs"] = (
            _rss_mb(server.proc.pid) if server.proc else None
        )
        result["ok"] = True
    except Exception as exc:
        result["ok"] = False
        result["error"] = str(exc)
        print(f"  [{label}] FAILED: {exc}", flush=True)
    finally:
        server.stop()
        time.sleep(1.0)
    return result


def bench_prefix_cache() -> dict:
    """Measure repeated identical long prompt with cache-prompt on vs off.

    llama.cpp b11064 removed --prompt-cache-all; use --cache-prompt /
    --no-cache-prompt (and optional --slot-save-path for disk checkpoints).
    """
    long_prompt = (FIXED_PROMPT + " ") * 20
    slot_dir = Path(tempfile.gettempdir()) / "finetuner_slot_cache"
    slot_dir.mkdir(parents=True, exist_ok=True)

    def _run(label: str, extra: list[str]) -> dict:
        server = LlamaServer(MODEL, extra=extra)
        out: dict = {"label": label, "extra": extra, "passes": []}
        try:
            server.start()
            out["command"] = server.cmd
            out["rss_mb_after_load"] = (
                _rss_mb(server.proc.pid) if server.proc else None
            )
            for i in range(3):
                row = server.chat(long_prompt, max_tokens=32, stream=True)
                out["passes"].append(row)
                print(
                    f"  [prefix:{label}] pass {i+1}: TTFT {row['ttft_ms']} ms  "
                    f"{row['tok_s']} tok/s  total {row['total_ms']} ms",
                    flush=True,
                )
            out["ttft_ms"] = _stats([p["ttft_ms"] for p in out["passes"]])
            out["tok_s"] = _stats([p["tok_s"] for p in out["passes"]])
            if len(out["passes"]) >= 2:
                cold = out["passes"][0]["ttft_ms"]
                warm = statistics.mean([p["ttft_ms"] for p in out["passes"][1:]])
                out["ttft_speedup_warm_vs_cold"] = (
                    round(cold / warm, 3) if warm > 0 else None
                )
            out["rss_mb_after_runs"] = (
                _rss_mb(server.proc.pid) if server.proc else None
            )
            out["ok"] = True
        except Exception as exc:
            out["ok"] = False
            out["error"] = str(exc)
            print(f"  [prefix:{label}] FAILED: {exc}", flush=True)
        finally:
            server.stop()
            time.sleep(1.0)
        return out

    off = _run("prefix_off", ["--no-cache-prompt"])
    on = _run(
        "prefix_on",
        ["--cache-prompt", "--slot-save-path", str(slot_dir)],
    )
    return {"off": off, "on": on, "slot_save_path": str(slot_dir)}


def bench_kv_rss() -> list[dict]:
    """Measure process RSS under different KV cache dtypes via llama-server."""
    rows: list[dict] = []
    cases = [
        ("kv_rss_fp16", ["-ctk", "f16", "-ctv", "f16", "-fa", "on"]),
        ("kv_rss_q8_0", ["-ctk", "q8_0", "-ctv", "q8_0", "-fa", "on"]),
        ("kv_rss_k8v4", ["-ctk", "q8_0", "-ctv", "q4_0", "-fa", "on"]),
    ]
    long_prompt = (FIXED_PROMPT + " ") * 30
    for label, extra in cases:
        server = LlamaServer(MODEL, extra=extra)
        row: dict = {"label": label, "extra": extra}
        try:
            server.start()
            row["command"] = server.cmd
            row["rss_mb_after_load"] = (
                _rss_mb(server.proc.pid) if server.proc else None
            )
            # Fill context with a long generation to materialize KV
            chat = server.chat(long_prompt, max_tokens=128, stream=True)
            row["chat"] = chat
            row["rss_mb_after_gen"] = (
                _rss_mb(server.proc.pid) if server.proc else None
            )
            row["ok"] = True
            print(
                f"  [{label}] RSS load={row['rss_mb_after_load']} MiB  "
                f"after_gen={row['rss_mb_after_gen']} MiB  "
                f"tok/s={chat['tok_s']}",
                flush=True,
            )
        except Exception as exc:
            row["ok"] = False
            row["error"] = str(exc)
            print(f"  [{label}] FAILED: {exc}", flush=True)
        finally:
            server.stop()
            time.sleep(1.0)
        rows.append(row)
    return rows


def hardware_probe() -> dict:
    info: dict = {
        "os": os.name,
        "platform": sys.platform,
        "python": sys.version.split()[0],
        "arch": os.environ.get("PROCESSOR_ARCHITECTURE"),
        "cpu": None,
        "ram_gb": None,
        "gpu": None,
        "nvidia_smi": False,
    }
    try:
        cpu = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-CimInstance Win32_Processor).Name",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        info["cpu"] = (cpu.stdout or "").strip()
        ram = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "[math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory/1GB,2)",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        info["ram_gb"] = float((ram.stdout or "0").strip() or 0)
        gpu = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-CimInstance Win32_VideoController).Name -join '; '",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        info["gpu"] = (gpu.stdout or "").strip()
    except Exception as exc:
        info["probe_error"] = str(exc)
    info["nvidia_smi"] = (
        subprocess.run(["where", "nvidia-smi"], capture_output=True).returncode == 0
    )
    return info


def md_table(results: dict) -> str:
    lines = [
        "# Real inference bench results (measured only)",
        "",
        f"Generated: {results['timestamp']}",
        "",
        "## Hardware",
        "",
        f"- CPU: {results['hardware'].get('cpu')}",
        f"- Arch: {results['hardware'].get('arch')}",
        f"- RAM: {results['hardware'].get('ram_gb')} GB",
        f"- GPU: {results['hardware'].get('gpu')}",
        f"- nvidia-smi: {results['hardware'].get('nvidia_smi')}",
        f"- Engine: llama.cpp b11064 win-cpu-arm64 (`{LLAMA_DIR}`)",
        f"- Model: `{MODEL}` (Qwen2.5-0.5B-Instruct Q4_K_M)",
        f"- Threads: {THREADS}, ngl: {NGL}, ctx: {CTX}, prompt={N_PROMPT}, gen={N_GEN}, reps={REPS}",
        "",
        "## Results",
        "",
        "| experiment | config | tok/s (mean / p50 / p95) | latency / TTFT | memory | notes |",
        "|---|---|---|---|---|---|",
    ]

    def add(exp, cfg, tps, lat, mem, notes):
        lines.append(f"| {exp} | {cfg} | {tps} | {lat} | {mem} | {notes} |")

    for row in results.get("llama_bench", []):
        tps = "n/a"
        if row.get("tok_s_mean") is not None:
            tps = f"{row['tok_s_mean']} / {row.get('tok_s_p50')} / {row.get('tok_s_p95')}"
        note = row.get("phase", "")
        if row.get("returncode") not in (0, None):
            note = f"rc={row.get('returncode')}; {row.get('parse_error') or ''}"
        add(
            "llama-bench",
            row.get("label"),
            tps,
            f"wall {row.get('wall_s')}s",
            "n/a (bench process)",
            note.replace("|", "/"),
        )

    for row in results.get("server", []):
        if not row.get("ok"):
            err = " ".join(str(row.get("error", "")).split())[:160].replace("|", "/")
            add("server", row.get("label"), "FAILED", "-", "-", err)
            continue
        t = row["tok_s"]
        tt = row["ttft_ms"]
        lat = row["latency_ms"]
        add(
            "server",
            row.get("label"),
            f"{t['mean']} / {t['p50']} / {t['p95']}",
            f"TTFT {tt['mean']} ms; total {lat['mean']} ms",
            f"RSS {row.get('rss_mb_after_runs')} MiB",
            "streamed /v1/chat/completions",
        )

    prefix = results.get("prefix_cache") or {}
    for key in ("off", "on"):
        row = prefix.get(key) or {}
        if not row:
            continue
        if not row.get("ok"):
            err = " ".join(str(row.get("error", "")).split())[:120]
            add("prefix-cache", key, "FAILED", "-", "-", err)
            continue
        t = row["tok_s"]
        tt = row["ttft_ms"]
        note = ""
        if row.get("ttft_speedup_warm_vs_cold") is not None:
            note = f"warm/cold TTFT speedup {row['ttft_speedup_warm_vs_cold']}x"
        mem = f"RSS {row.get('rss_mb_after_runs')} MiB"
        add(
            "prefix-cache",
            key,
            f"{t['mean']} / {t['p50']} / {t['p95']}",
            f"TTFT mean {tt['mean']} ms (cold {row['passes'][0]['ttft_ms']} / warm mean {round(statistics.mean([p['ttft_ms'] for p in row['passes'][1:]]), 3) if len(row.get('passes', [])) > 1 else 'n/a'})",
            mem,
            note,
        )

    for row in results.get("kv_rss") or []:
        if not row.get("ok"):
            err = " ".join(str(row.get("error", "")).split())[:120]
            add("kv-rss", row.get("label"), "FAILED", "-", "-", err)
            continue
        chat = row.get("chat") or {}
        add(
            "kv-rss",
            row.get("label"),
            f"{chat.get('tok_s')} (1 streamed run)",
            f"TTFT {chat.get('ttft_ms')} ms; total {chat.get('total_ms')} ms",
            f"RSS load {row.get('rss_mb_after_load')} / after_gen {row.get('rss_mb_after_gen')} MiB",
            "process WorkingSet64; no nvidia-smi on Adreno",
        )

    skipped = results.get("skipped") or []
    if skipped:
        lines.extend(["", "## Skipped / blocked", ""])
        for item in skipped:
            reason = " ".join(str(item.get("reason", "")).split())
            lines.append(f"- **{item['name']}**: {reason}")

    lines.extend(
        [
            "",
            "## Exact commands",
            "",
            "See `command` fields in `scripts/bench_real_results.json`.",
            "",
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> int:
    if not MODEL.exists():
        print(f"Missing model: {MODEL}", file=sys.stderr)
        return 1
    if not LLAMA_DIR.exists():
        print(f"Missing llama dir: {LLAMA_DIR}", file=sys.stderr)
        return 1

    results: dict = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "hardware": hardware_probe(),
        "model": {
            "path": str(MODEL),
            "quant": "Q4_K_M",
            "repo": "Qwen/Qwen2.5-0.5B-Instruct-GGUF",
            "bytes": MODEL.stat().st_size,
        },
        "engine": {
            "build": "llama.cpp b11064 bin-win-cpu-arm64",
            "path": str(LLAMA_DIR),
            "ngl": NGL,
            "threads": THREADS,
            "n_prompt": N_PROMPT,
            "n_gen": N_GEN,
            "reps": REPS,
            "ctx": CTX,
        },
        "llama_bench": [],
        "server": [],
        "prefix_cache": None,
        "skipped": [
            {
                "name": "cloud draft-then-verify / API speculative",
                "reason": "Skipped by request (requires OpenAI/Anthropic/xAI API keys).",
            }
        ],
    }

    # --- 1) Baseline ---
    print("\n=== BASELINE ===", flush=True)
    results["llama_bench"].append(
        run_llama_bench(model=MODEL, label="baseline_f16kv_fa-auto", extra=["-fa", "auto"])
    )

    # --- 2) KV cache variants ---
    print("\n=== KV CACHE ===", flush=True)
    kv_cases = [
        ("kv_fp16", ["-ctk", "f16", "-ctv", "f16", "-fa", "on"]),
        ("kv_q8_0", ["-ctk", "q8_0", "-ctv", "q8_0", "-fa", "on"]),
        ("kv_k8v4", ["-ctk", "q8_0", "-ctv", "q4_0", "-fa", "on"]),
    ]
    for label, extra in kv_cases:
        results["llama_bench"].append(
            run_llama_bench(model=MODEL, label=label, extra=extra)
        )

    # --- 3) FlashAttention on vs off ---
    print("\n=== FLASH ATTENTION ===", flush=True)
    for label, fa in (("fa_on", "on"), ("fa_off", "off")):
        results["llama_bench"].append(
            run_llama_bench(
                model=MODEL,
                label=label,
                extra=["-fa", fa, "-ctk", "f16", "-ctv", "f16"],
            )
        )

    # --- 4) Server baseline + TTFT + local speculative ---
    print("\n=== SERVER BASELINE / TTFT ===", flush=True)
    results["server"].append(
        bench_server_suite("baseline_server", extra=["-fa", "on"], max_tokens=64)
    )

    print("\n=== SPECULATIVE (local) ===", flush=True)
    results["server"].append(
        bench_server_suite("spec_off", extra=["-fa", "on", "--spec-type", "none"], max_tokens=64)
    )
    results["server"].append(
        bench_server_suite(
            "spec_ngram_simple",
            extra=[
                "-fa",
                "on",
                "--spec-type",
                "ngram-simple",
                "--spec-ngram-simple-size-n",
                "12",
                "--spec-ngram-simple-size-m",
                "48",
            ],
            max_tokens=64,
        )
    )
    results["server"].append(
        bench_server_suite(
            "spec_ngram_mod",
            extra=[
                "-fa",
                "on",
                "--spec-type",
                "ngram-mod",
                "--spec-ngram-mod-n-min",
                "8",
                "--spec-ngram-mod-n-max",
                "32",
                "--spec-ngram-mod-n-match",
                "12",
            ],
            max_tokens=64,
        )
    )
    # MTP: Qwen2.5-0.5B has no MTP heads — attempt and record failure/no-op.
    mtp = bench_server_suite(
        "spec_mtp",
        extra=["-fa", "on", "--spec-type", "draft-mtp", "--spec-draft-n-max", "3"],
        max_tokens=64,
    )
    results["server"].append(mtp)
    if not mtp.get("ok"):
        results["skipped"].append(
            {
                "name": "MTP speculative (draft-mtp)",
                "reason": (
                    "Attempted --spec-type draft-mtp on Qwen2.5-0.5B-Instruct Q4_K_M; "
                    f"server failed: {mtp.get('error')}. Model has no MTP/nextn heads. "
                    "No small MTP GGUF acquired for this ARM64 CPU-only run."
                ),
            }
        )
    else:
        results["skipped"].append(
            {
                "name": "MTP speculative (meaningful)",
                "reason": (
                    "draft-mtp server started, but Qwen2.5-0.5B has no MTP heads — "
                    "numbers are not a real MTP acceptance measurement."
                ),
            }
        )

    # --- 5) MoE CPU offload ---
    print("\n=== MoE ===", flush=True)
    if MOE_MODEL.exists():
        results["moe_model"] = {
            "path": str(MOE_MODEL),
            "bytes": MOE_MODEL.stat().st_size,
            "quant": "Q2_K",
            "repo": "tensorblock/OLMoE-1B-7B-0924-Instruct-GGUF",
        }
        for label, extra in (
            ("moe_ncmoe0", ["-ncmoe", "0", "-fa", "on"]),
            ("moe_ncmoe4", ["-ncmoe", "4", "-fa", "on"]),
            ("moe_ncmoe_all", ["-ncmoe", "99", "-fa", "on"]),
        ):
            results["llama_bench"].append(
                run_llama_bench(
                    model=MOE_MODEL,
                    label=label,
                    extra=extra,
                    n_prompt=64,
                    n_gen=64,
                )
            )
    else:
        results["skipped"].append(
            {
                "name": "MoE CPU offload",
                "reason": f"MoE GGUF not present at {MOE_MODEL} after download attempt.",
            }
        )

    # --- 6) Prefix cache ---
    print("\n=== PREFIX CACHE ===", flush=True)
    results["prefix_cache"] = bench_prefix_cache()

    # --- 7) KV RSS (measured process memory; no nvidia-smi on this machine) ---
    print("\n=== KV RSS ===", flush=True)
    results["kv_rss"] = bench_kv_rss()

    OUT_JSON.write_text(json.dumps(results, indent=2), encoding="utf-8")
    OUT_MD.write_text(md_table(results), encoding="utf-8")
    print(f"\nWrote {OUT_JSON}")
    print(f"Wrote {OUT_MD}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
