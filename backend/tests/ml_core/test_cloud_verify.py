from __future__ import annotations

import io
import json
from urllib.error import HTTPError

import pytest

from py_worker.ml_core.inference.cloud_verify import (
    build_credentials,
    cloud_verify_rewrite,
    default_cloud_model,
    resolve_cloud_api_key,
    wrap_draft_backend,
)
from py_worker.ml_core.inference.http_server import CallbackBackend
from py_worker.ml_core.inference.serve import inject_cloud_api_keys, uses_cloud_verify
from py_worker.ml_core.inference.specs import InferenceOptimizationConfig
from py_worker.ml_core.core.job import ProjectConfig


def test_resolve_cloud_api_key_prefers_memory_then_env(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "env-openai")
    assert resolve_cloud_api_key("openai", openai_api_key="mem-openai") == "mem-openai"
    assert resolve_cloud_api_key("openai") == "env-openai"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "env-ant")
    assert resolve_cloud_api_key("anthropic") == "env-ant"
    monkeypatch.setenv("XAI_API_KEY", "env-xai")
    assert resolve_cloud_api_key("xai") == "env-xai"


def test_build_credentials_requires_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        build_credentials("openai", "gpt-4.1")
    creds = build_credentials("openai", "gpt-4.1", openai_api_key="sk-test")
    assert creds.provider == "openai"
    assert creds.model == "gpt-4.1"


def test_cloud_verify_rewrite_openai_compatible(monkeypatch):
    captured: dict = {}

    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(
                {"choices": [{"message": {"content": "verified answer"}}]}
            ).encode("utf-8")

    def fake_open(request, timeout=120):
        captured["url"] = request.full_url
        captured["body"] = json.loads(request.data.decode("utf-8"))
        captured["auth"] = request.headers.get("Authorization") or request.headers.get("authorization")
        return _Response()

    creds = build_credentials("xai", "grok-2", xai_api_key="xai-secret")
    text = cloud_verify_rewrite("What is 2+2?", "maybe 5", creds, opener=fake_open)
    assert text == "verified answer"
    assert captured["url"] == "https://api.x.ai/v1/chat/completions"
    assert captured["auth"] == "Bearer xai-secret"
    assert "Local draft" in captured["body"]["messages"][-1]["content"]


def test_cloud_verify_rewrite_anthropic(monkeypatch):
    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({"content": [{"type": "text", "text": "ok"}]}).encode("utf-8")

    def fake_open(request, timeout=120):
        assert "anthropic.com" in request.full_url
        headers = {key.lower(): value for key, value in request.headers.items()}
        assert headers.get("x-api-key") == "ant-secret"
        return _Response()

    creds = build_credentials("anthropic", "claude-sonnet-4", anthropic_api_key="ant-secret")
    assert cloud_verify_rewrite("q", "draft", creds, opener=fake_open) == "ok"


def test_wrap_draft_backend_chains_verify():
    draft = CallbackBackend(lambda prompt, max_tokens: f"draft:{prompt}", "local-draft")
    calls: list[str] = []

    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(
                {"choices": [{"message": {"content": "final"}}]}
            ).encode("utf-8")

    def fake_open(request, timeout=120):
        calls.append(request.full_url)
        return _Response()

    creds = build_credentials("openai", "gpt-4.1", openai_api_key="sk")
    wrapped = wrap_draft_backend(draft, creds, opener=fake_open)
    assert wrapped.generate("hello", 16) == "final"
    assert calls and "openai.com" in calls[0]
    assert "openai:gpt-4.1" in wrapped.model_id()


def test_inject_cloud_api_keys_into_extras():
    config = InferenceOptimizationConfig(
        speculative_enabled=True,
        speculative_mode="cloud_verify",
        speculative_cloud_provider="openai",
        speculative_cloud_model="gpt-4.1",
    )
    assert uses_cloud_verify(config)
    project = ProjectConfig(openai_api_key="sk-live")
    inject_cloud_api_keys(config, project)
    assert config.extra_options["openai_api_key"] == "sk-live"


def test_default_cloud_models_cover_providers():
    assert default_cloud_model("openai").startswith("gpt")
    assert "claude" in default_cloud_model("anthropic")
    assert "grok" in default_cloud_model("xai")


def test_cloud_verify_http_error_surfaces(monkeypatch):
    def fake_open(request, timeout=120):
        raise HTTPError(
            request.full_url,
            401,
            "Unauthorized",
            hdrs=None,  # type: ignore[arg-type]
            fp=io.BytesIO(b'{"error":"bad key"}'),
        )

    creds = build_credentials("openai", "gpt-4.1", openai_api_key="bad")
    with pytest.raises(RuntimeError, match="401"):
        cloud_verify_rewrite("q", "d", creds, opener=fake_open)


def test_cloud_verify_empty_draft_still_calls_provider():
    seen: list[str] = []

    class _Resp:
        def read(self):
            return json.dumps(
                {"choices": [{"message": {"content": "answered"}}]}
            ).encode()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_open(request, timeout=120):
        seen.append(request.data.decode())
        assert timeout == 30
        return _Resp()

    creds = build_credentials("openai", "gpt-4.1", openai_api_key="sk")
    text = cloud_verify_rewrite("question?", "  ", creds, opener=fake_open, timeout_s=30)
    assert text == "answered"
    assert "local draft was empty" in seen[0]
