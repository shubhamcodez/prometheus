"""QA-36: local context scales with the model and memory instead of a fixed 4096."""
from agents import local_context as lc

LLAMA8B = {"id": "llama31-8b-q4", "repo_id": "bartowski/Meta-Llama-3.1-8B-Instruct-GGUF", "size_gb": 4.9}
SMOL = {"id": "smollm2-360m-q8", "size_gb": 0.4}


def test_32gb_pc_gets_16k(monkeypatch):
    monkeypatch.delenv("PROMETHEUS_LOCAL_NCTX", raising=False)
    assert lc.local_context_tokens(LLAMA8B, ram_gb=31.6) == 16384


def test_small_ram_scales_down(monkeypatch):
    monkeypatch.delenv("PROMETHEUS_LOCAL_NCTX", raising=False)
    n16 = lc.local_context_tokens(LLAMA8B, ram_gb=16)
    n8 = lc.local_context_tokens(LLAMA8B, ram_gb=8)
    assert 4096 <= n16 < 16384
    assert n8 == lc.FLOOR


def test_capped_by_model_max(monkeypatch):
    monkeypatch.delenv("PROMETHEUS_LOCAL_NCTX", raising=False)
    assert lc.local_context_tokens(SMOL, ram_gb=64) == 8192
    assert lc.local_context_tokens({"id": "x", "context_tokens": 4096}, ram_gb=64) == 4096


def test_vram_budget_wins_when_offloaded(monkeypatch):
    monkeypatch.delenv("PROMETHEUS_LOCAL_NCTX", raising=False)
    assert lc.local_context_tokens(LLAMA8B, ram_gb=64, vram_gb=8) < 16384


def test_env_override(monkeypatch):
    monkeypatch.setenv("PROMETHEUS_LOCAL_NCTX", "6000")
    assert lc.local_context_tokens(LLAMA8B, ram_gb=8) == 6000


def test_geniex_passes_nctx_and_falls_back(monkeypatch):
    from agents import geniex_bin

    calls = []

    def fake_once(compute, nctx):
        calls.append(nctx)
        if nctx > 4096:
            raise RuntimeError("too big")
        return "http://127.0.0.1:1/v1"

    monkeypatch.setattr(geniex_bin, "_start_server_once", fake_once)
    assert geniex_bin.start_server("npu", nctx=16384).endswith("/v1")
    assert calls == [16384, 4096]


def test_llama_server_args_use_nctx(monkeypatch):
    from agents import llama_cpp_bin
    import inspect

    src = inspect.getsource(llama_cpp_bin.start_server)
    assert '"-c"' in src and "str(n_ctx)" in src