"""ANSI-colored training / pipeline console output (no extra deps)."""

from __future__ import annotations

import os
import sys
from typing import Any


def _want_color() -> bool:
    if os.environ.get("NO_COLOR", "").strip():
        return False
    if os.environ.get("FORCE_COLOR", "").strip():
        return True
    return bool(getattr(sys.stdout, "isatty", lambda: False)())


_VT_READY = False


def _color_on() -> bool:
    return _want_color()


def enable_windows_vt() -> None:
    """Enable Virtual Terminal sequences on Windows consoles."""
    global _VT_READY
    if _VT_READY or not _color_on() or os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
        _VT_READY = True
    except Exception:
        pass


def c(text: str, *codes: str) -> str:
    if not _color_on() or not codes:
        return text
    enable_windows_vt()
    return f"\033[{';'.join(codes)}m{text}\033[0m"


# Styles
DIM = "2"
BOLD = "1"
RED = "31"
GREEN = "32"
YELLOW = "33"
BLUE = "34"
MAGENTA = "35"
CYAN = "36"
WHITE = "37"
BRIGHT_GREEN = "92"
BRIGHT_CYAN = "96"
BRIGHT_YELLOW = "93"
BRIGHT_MAGENTA = "95"


def paint_log(message: str) -> str:
    """Color common pipeline / trainer status lines."""
    lower = message.lower()
    if message.startswith("TRAIN "):
        return c(message, BOLD, BRIGHT_CYAN)
    if message.startswith("STAGE_RESULT") or "SMOKE OK" in message or "FULL RUN" in message:
        return c(message, BOLD, BRIGHT_GREEN)
    if "traceback" in lower or "failed" in lower or "error" in lower:
        return c(message, BOLD, RED)
    if "warning" in lower or "falling back" in lower or "skipped" in lower:
        return c(message, YELLOW)
    if message.startswith("Loading") or message.startswith("Reusing"):
        return c(message, CYAN)
    if "complete" in lower or "saved" in lower or "figure:" in lower:
        return c(message, GREEN)
    if message.startswith("Quality recipe") or message.startswith("Training method"):
        return c(message, DIM)
    if message.startswith("Checkpoints") or message.startswith("Logged loss"):
        return c(message, DIM)
    if message.startswith("Pipeline root") or message.startswith("Mode:"):
        return c(message, BOLD, WHITE)
    return message


def format_train_step(step: int, total: int, logs: dict[str, Any], *, loss_ema: float | None = None) -> str:
    """Compact colored one-liner for SFT / GRPO step logs."""
    head = c(f"▸ {step}/{total}" if total else f"▸ {step}", BOLD, BRIGHT_CYAN)

    chunks: list[str] = [head]

    loss = logs.get("loss")
    if loss is not None:
        chunks.append(c("loss", DIM) + c(f" {float(loss):.4f}", BRIGHT_YELLOW))
        if loss_ema is not None:
            chunks.append(c("ema", DIM) + c(f" {loss_ema:.4f}", YELLOW))

    reward = logs.get("reward")
    if reward is not None:
        chunks.append(c("reward", DIM) + c(f" {float(reward):.3f}", BRIGHT_GREEN))
        rstd = logs.get("reward_std")
        if rstd is not None:
            chunks.append(c("±", DIM) + c(f"{float(rstd):.3f}", GREEN))

    clipped = logs.get("completions/clipped_ratio")
    if clipped is not None:
        color = RED if float(clipped) > 0.5 else MAGENTA
        chunks.append(c("clip", DIM) + c(f" {float(clipped):.0%}", color))

    mean_len = logs.get("completions/mean_length")
    if mean_len is not None:
        chunks.append(c("len", DIM) + c(f" {float(mean_len):.0f}", WHITE))

    acc = logs.get("mean_token_accuracy")
    if acc is not None:
        chunks.append(c("acc", DIM) + c(f" {float(acc):.3f}", BRIGHT_GREEN))

    lr = logs.get("learning_rate")
    if lr is not None:
        chunks.append(c("lr", DIM) + c(f" {float(lr):.2e}", BRIGHT_MAGENTA))

    step_time = logs.get("step_time")
    if step_time is not None:
        chunks.append(c(f"{float(step_time):.1f}s", DIM))

    sep = c(" · ", DIM)
    return sep.join(chunks)


def banner(title: str, detail: str = "") -> str:
    line = "─" * max(24, min(56, len(title) + 8))
    top = c(f"╭{line}╮", DIM)
    mid = c("│ ", DIM) + c(title, BOLD, BRIGHT_CYAN) + (c(f"  {detail}", DIM) if detail else "")
    bot = c(f"╰{line}╯", DIM)
    return f"{top}\n{mid}\n{bot}"
