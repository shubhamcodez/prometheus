from __future__ import annotations

from py_worker.ml_core.wsp.providers import apply_provider_env, provider_list, resolve_provider


def test_provider_list_includes_requested_apis():
    ids = {p.provider_id for p in provider_list()}
    assert {"gpt", "claude", "xai", "kimi", "deepseek", "auto", "scripted"} <= ids


def test_resolve_explicit_gpt(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    resolved = resolve_provider("gpt", openai_api_key="sk-test")
    assert resolved.provider_id == "gpt"
    assert resolved.weightspace_llm.startswith("openai:")
    assert resolved.api_key == "sk-test"


def test_resolve_auto_prefers_first_available_key(monkeypatch):
    for name in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "XAI_API_KEY",
        "MOONSHOT_API_KEY",
        "KIMI_API_KEY",
        "DEEPSEEK_API_KEY",
        "WSP_LLM",
        "WSP_USE_LOCAL",
    ):
        monkeypatch.delenv(name, raising=False)
    resolved = resolve_provider(
        "auto",
        anthropic_api_key="ant-key",
        deepseek_api_key="ds-key",
    )
    assert resolved.provider_id == "claude"
    resolved = resolve_provider("auto", deepseek_api_key="ds-key")
    assert resolved.provider_id == "deepseek"
    assert "deepseek.com" in resolved.weightspace_llm


def test_resolve_auto_falls_back_to_scripted(monkeypatch):
    for name in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "XAI_API_KEY",
        "MOONSHOT_API_KEY",
        "KIMI_API_KEY",
        "DEEPSEEK_API_KEY",
        "WSP_LLM",
        "WSP_USE_LOCAL",
    ):
        monkeypatch.delenv(name, raising=False)
    resolved = resolve_provider("auto")
    assert resolved.provider_id == "scripted"
    assert resolved.weightspace_llm == "scripted"


def test_apply_provider_env_sets_compat_base(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    resolved = resolve_provider("deepseek", deepseek_api_key="ds-secret")
    apply_provider_env(resolved)
    import os

    assert os.environ["OPENAI_API_KEY"] == "ds-secret"
    assert "deepseek.com" in os.environ["OPENAI_BASE_URL"]
    assert os.environ["DEEPSEEK_API_KEY"] == "ds-secret"


def test_kimi_and_xai_weightspace_targets():
    kimi = resolve_provider("kimi", kimi_api_key="k")
    assert "moonshot" in kimi.weightspace_llm
    xai = resolve_provider("xai", xai_api_key="x")
    assert "x.ai" in xai.weightspace_llm
