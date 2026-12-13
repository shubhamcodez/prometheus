from __future__ import annotations

from types import SimpleNamespace

import pytest

from py_worker.ml_core.wsp.editor import improve_weights, resolve_editor_llm


def test_resolve_editor_respects_configured_value():
    assert resolve_editor_llm("anthropic:claude-sonnet-4-5") == "anthropic:claude-sonnet-4-5"


def test_missing_weightspace_raises_for_remote_llm(monkeypatch):
    class _Boom(SimpleNamespace):
        def named_parameters(self):
            return iter([])

    import builtins

    real_import = builtins.__import__

    def _fake_import(name, *args, **kwargs):
        if name == "weightspace" or name.startswith("weightspace."):
            raise ImportError("no weightspace")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _fake_import)
    with pytest.raises(ImportError, match="weightspace"):
        improve_weights(_Boom(), "math", llm="openai:gpt-5")


def test_scripted_editor_changes_weights():
    torch = pytest.importorskip("torch")
    nn = torch.nn

    class _TinyLM(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.layers = nn.ModuleList(
                [nn.ModuleDict({"mlp": nn.ModuleDict({"down_proj": nn.Linear(8, 8)})})]
            )

    model = _TinyLM()
    before = model.layers[0]["mlp"]["down_proj"].weight.detach().clone()
    logs: list[str] = []
    result = improve_weights(
        model,
        "Improve math",
        llm="scripted",
        log=logs.append,
    )
    after = model.layers[0]["mlp"]["down_proj"].weight.detach()
    assert result.backend == "scripted"
    assert result.weights_changed > 0
    assert not torch.equal(before, after)
    assert logs
