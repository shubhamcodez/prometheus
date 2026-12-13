"""Strip finetuner's nested .git, PySide6 UI, and standalone packaging, relocating core ML modules."""
from __future__ import annotations

import os
import re
import shutil
import stat
from pathlib import Path


def _on_rm_error(func, path, exc_info):
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _rewrite_imports(text: str) -> str:
    text = re.sub(r"\bfrom\s+finetuner\.", "from py_worker.ml_core.", text)
    text = re.sub(r"\bfrom\s+finetuner\s+import\b", "from py_worker.ml_core import", text)
    text = re.sub(r"\bimport\s+finetuner\.", "import py_worker.ml_core.", text)
    text = text.replace('"finetuner.', '"py_worker.ml_core.')
    text = text.replace("'finetuner.", "'py_worker.ml_core.")
    return text


def main() -> None:
    repo = Path(__file__).resolve().parent.parent
    ft_root = repo / "finetuner"
    if not ft_root.is_dir():
        print("finetuner/ already removed")
        return

    git_dir = ft_root / ".git"
    if git_dir.exists():
        shutil.rmtree(git_dir, onerror=_on_rm_error)
        print("Removed finetuner/.git")

    src_pkg = ft_root / "finetuner"
    dst_root = repo / "backend" / "py_worker"
    dst_pkg = dst_root / "ml_core"
    dst_root.mkdir(parents=True, exist_ok=True)
    if dst_pkg.exists():
        shutil.rmtree(dst_pkg, onerror=_on_rm_error)
    dst_pkg.mkdir(parents=True, exist_ok=True)
    (dst_root / "__init__.py").write_text(
        '"""Minimal Python leaf worker for ML post-training and Python-only tools."""\n',
        encoding="utf-8",
    )

    skip_dirs = {"ui", "__pycache__"}
    skip_files = {"app.py", "__main__.py", "reloader.py", "download_worker.py"}

    copied = 0
    for dp, dns, fns in os.walk(src_pkg):
        dns[:] = [d for d in dns if d not in skip_dirs]
        rel_dir = Path(dp).relative_to(src_pkg)
        out_dir = dst_pkg / rel_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        for fn in fns:
            if fn in skip_files or fn.endswith(".pyc"):
                continue
            sp = Path(dp) / fn
            tp = out_dir / fn
            if fn.endswith(".py"):
                raw = sp.read_text(encoding="utf-8", errors="replace")
                tp.write_text(_rewrite_imports(raw), encoding="utf-8", newline="\n")
            else:
                shutil.copy2(sp, tp)
            copied += 1
    print(f"Relocated {copied} non-UI finetuner files into {dst_pkg}")

    # Copy non-UI tests
    src_tests = ft_root / "tests"
    dst_tests = repo / "backend" / "tests" / "ml_core"
    if dst_tests.exists():
        shutil.rmtree(dst_tests, onerror=_on_rm_error)
    dst_tests.mkdir(parents=True, exist_ok=True)
    (dst_tests / "__init__.py").write_text("", encoding="utf-8")
    t_copied = 0
    if src_tests.is_dir():
        for f in sorted(src_tests.glob("*.py")):
            raw = f.read_text(encoding="utf-8", errors="replace")
            if any(tok in raw for tok in ("PySide6", "qtbot", "QApplication", "finetuner.ui")):
                continue
            (dst_tests / f.name).write_text(_rewrite_imports(raw), encoding="utf-8", newline="\n")
            t_copied += 1
    print(f"Relocated {t_copied} non-UI finetuner tests into {dst_tests}")

    # Strip PySide6 UI, standalone build artifacts, .venv, caches from finetuner/
    for dead in (
        ft_root / "finetuner" / "ui",
        ft_root / ".venv",
        ft_root / ".github",
        ft_root / ".pytest_cache",
        ft_root / ".ruff_cache",
        ft_root / "unsloth_compiled_cache",
        ft_root / "finetuner.spec",
        ft_root / "inferna-logo.png",
        ft_root / "debug.log",
        ft_root / "nofallback.log",
        ft_root / ".pytest-out.txt",
    ):
        if dead.is_dir():
            shutil.rmtree(dead, onerror=_on_rm_error)
            print(f"Removed {dead.relative_to(repo)}")
        elif dead.is_file():
            dead.unlink(missing_ok=True)
            print(f"Removed {dead.relative_to(repo)}")


if __name__ == "__main__":
    main()
