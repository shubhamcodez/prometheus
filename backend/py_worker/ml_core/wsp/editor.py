"""Weight editors for the WSP loop: weightspace LLM or offline scripted fallback."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from py_worker.ml_core.wsp.providers import ResolvedEditor, apply_provider_env, resolve_provider


@dataclass
class EditResult:
    """Outcome of one weight-edit session."""

    answer: str = ""
    weights_changed: int = 0
    forward_passes: int = 0
    backend: str = "none"
    provider_id: str = ""
    raw: Any = None


def resolve_editor_llm(
    configured: str,
    *,
    openai_api_key: str = "",
    anthropic_api_key: str = "",
    xai_api_key: str = "",
    kimi_api_key: str = "",
    deepseek_api_key: str = "",
) -> str:
    """Pick a weightspace LLM id (or 'scripted') from the UI provider choice."""
    return resolve_provider(
        configured,
        openai_api_key=openai_api_key,
        anthropic_api_key=anthropic_api_key,
        xai_api_key=xai_api_key,
        kimi_api_key=kimi_api_key,
        deepseek_api_key=deepseek_api_key,
    ).weightspace_llm


def resolve_editor(
    configured: str,
    *,
    openai_api_key: str = "",
    anthropic_api_key: str = "",
    xai_api_key: str = "",
    kimi_api_key: str = "",
    deepseek_api_key: str = "",
) -> ResolvedEditor:
    return resolve_provider(
        configured,
        openai_api_key=openai_api_key,
        anthropic_api_key=anthropic_api_key,
        xai_api_key=xai_api_key,
        kimi_api_key=kimi_api_key,
        deepseek_api_key=deepseek_api_key,
    )


def _scripted_improve(model: Any, goal: str, log: Callable[[str], None]) -> EditResult:
    """Offline editor: apply a tiny, tracked MLP scale so the loop is testable without APIs."""
    import torch

    changed = 0
    touched = 0
    with torch.no_grad():
        for name, param in model.named_parameters():
            if not param.requires_grad and param.ndim < 2:
                continue
            if "mlp" not in name.lower() and "down_proj" not in name.lower():
                continue
            if param.ndim < 2:
                continue
            cols = min(8, param.shape[-1])
            before = param[..., :cols].detach().clone()
            param[..., :cols].mul_(0.999)
            changed += int((param[..., :cols] != before).sum().item())
            touched += 1
            if touched >= 2:
                break
    log(
        f"Scripted WSP editor: localized scale on MLP weights "
        f"({changed} values touched) for goal: {goal[:120]}"
    )
    return EditResult(
        answer="scripted localized mlp scale",
        weights_changed=changed,
        forward_passes=0,
        backend="scripted",
        provider_id="scripted",
    )


def improve_weights(
    model: Any,
    goal: str,
    *,
    llm: str,
    probes: list | None = None,
    forward_budget: int = 50,
    context: str = "",
    openai_api_key: str = "",
    anthropic_api_key: str = "",
    xai_api_key: str = "",
    kimi_api_key: str = "",
    deepseek_api_key: str = "",
    log: Callable[[str], None] | None = None,
    save_dir: str | None = None,
) -> EditResult:
    """Edit `model` in place toward `goal`. Uses weightspace when llm != scripted."""
    log = log or (lambda _m: None)
    resolved = resolve_editor(
        llm,
        openai_api_key=openai_api_key,
        anthropic_api_key=anthropic_api_key,
        xai_api_key=xai_api_key,
        kimi_api_key=kimi_api_key,
        deepseek_api_key=deepseek_api_key,
    )
    apply_provider_env(resolved)

    if resolved.weightspace_llm == "scripted" or resolved.provider_id == "scripted":
        return _scripted_improve(model, goal, log)

    if resolved.provider_id in {"gpt", "claude", "xai", "kimi", "deepseek"} and not resolved.api_key:
        raise RuntimeError(
            f"No API key for {resolved.label}. Add it in Settings, or pick another editor."
        )

    try:
        import weightspace as wsp
    except ImportError as exc:
        raise ImportError(
            "weightspace is required for LLM weight-space programming. "
            'Install with: pip install "weightspace[hf,openai,anthropic]"'
        ) from exc

    log(
        f"WSP editor: {resolved.label} → {resolved.weightspace_llm} "
        f"(forward budget {forward_budget})"
    )
    kwargs: dict[str, Any] = {
        "llm": resolved.weightspace_llm,
        "context": context or None,
        "forward_budget": max(1, int(forward_budget)),
        "verbose": True,
    }
    if probes:
        kwargs["probes"] = probes
    try:
        res = wsp.improve(model, goal, **kwargs)
    except TypeError:
        kwargs.pop("verbose", None)
        res = wsp.improve(model, goal, **{k: v for k, v in kwargs.items() if v is not None})

    if save_dir:
        try:
            res.save(save_dir)
            log(f"WSP session artifacts: {save_dir}")
        except Exception as exc:
            log(f"Could not save WSP session artifacts: {exc}")

    weights_changed = 0
    forward_passes = 0
    answer = ""
    if res is not None:
        answer = str(getattr(res, "answer", "") or getattr(res, "summary", "") or "")
        weights_changed = int(
            getattr(res, "weights_changed", None)
            or getattr(res, "n_changed", None)
            or 0
        )
        forward_passes = int(
            getattr(res, "forward_passes", None)
            or getattr(res, "forwards_used", None)
            or 0
        )
        if not weights_changed and hasattr(res, "diff"):
            try:
                diff = res.diff()
                weights_changed = int(getattr(diff, "n_changed", 0) or 0)
            except Exception:
                pass

    return EditResult(
        answer=answer,
        weights_changed=weights_changed,
        forward_passes=forward_passes,
        backend="weightspace",
        provider_id=resolved.provider_id,
        raw=res,
    )
