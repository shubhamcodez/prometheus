"""Backward-compatible SFT entry point."""

from py_worker.ml_core.training.runner import train, train_sft

__all__ = ["train", "train_sft"]
