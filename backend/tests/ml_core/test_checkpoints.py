from __future__ import annotations

from py_worker.ml_core.core.job import TrainingConfig
from py_worker.ml_core.training.common import latest_checkpoint, resolve_save_steps


def test_resolve_save_steps_auto_and_explicit():
    assert resolve_save_steps(TrainingConfig(max_steps=1000, save_steps=0)) == 50
    assert resolve_save_steps(TrainingConfig(max_steps=100, save_steps=0)) == 25
    assert resolve_save_steps(TrainingConfig(max_steps=40, save_steps=0)) == 25
    assert resolve_save_steps(TrainingConfig(max_steps=200, save_steps=40)) == 40
    assert resolve_save_steps(TrainingConfig(max_steps=30, save_steps=100)) == 30


def test_latest_checkpoint_picks_highest_step():
    from pathlib import Path

    root = Path(__file__).resolve().parent / "_ckpt_probe"
    if root.exists():
        for child in root.iterdir():
            if child.is_dir():
                child.rmdir()
        root.rmdir()
    root.mkdir()
    try:
        assert latest_checkpoint(root) is None
        (root / "checkpoint-50").mkdir()
        (root / "checkpoint-150").mkdir()
        (root / "checkpoint-100").mkdir()
        (root / "checkpoint-interrupt-120").mkdir()
        assert latest_checkpoint(root).endswith("checkpoint-150")
    finally:
        for child in root.iterdir():
            if child.is_dir():
                child.rmdir()
        root.rmdir()


def test_training_config_roundtrip_keeps_checkpoint_fields():
    from py_worker.ml_core.core.job import ProjectConfig

    config = ProjectConfig()
    config.training.save_steps = 75
    config.training.save_total_limit = 6
    config.training.resume_from_checkpoint = False
    restored = ProjectConfig.from_dict(config.to_dict())
    assert restored.training.save_steps == 75
    assert restored.training.save_total_limit == 6
    assert restored.training.resume_from_checkpoint is False
