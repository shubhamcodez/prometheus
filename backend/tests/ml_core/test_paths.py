from __future__ import annotations

import shutil

from py_worker.ml_core.core.paths import data_dir, models_dir, project_root, runs_dir, safe_component


def test_untrusted_names_cannot_escape_run_directory():
    component = safe_component("../../outside\\model:C")
    assert "/" not in component
    assert "\\" not in component
    assert ":" not in component
    assert component not in {".", ".."}


def test_path_components_are_stable_and_collision_resistant():
    assert safe_component("a/b") == safe_component("a/b")
    assert safe_component("a/b") != safe_component("a\\b")


def test_weights_default_to_project_root(monkeypatch):
    monkeypatch.delenv("FINETUNER_DATA_DIR", raising=False)
    monkeypatch.delenv("FINETUNER_HOME", raising=False)
    root = project_root()
    assert data_dir() == root
    assert models_dir() == root / "models"
    assert runs_dir() == root / "runs"


def test_weights_honor_data_dir_override(monkeypatch):
    override = project_root() / "_test_data_dir_override"
    if override.exists():
        shutil.rmtree(override)
    monkeypatch.setenv("FINETUNER_DATA_DIR", str(override))
    try:
        assert data_dir() == override.resolve()
        assert models_dir() == override.resolve() / "models"
        assert runs_dir() == override.resolve() / "runs"
    finally:
        if override.exists():
            shutil.rmtree(override)
