"""Operator product-on soak runner (Wave91).

Arms inventoried dual-write→off flags **only** under an isolated
``PROMETHEUS_DATA_DIR`` + process env. Does **not**:

- flip product yaml / shipping defaults to on
- claim operator product-default-on decision complete
- claim S0–S5 / G0–G6 Go, leap, or Actions remote green
- mutate the live checkout ``user_data/`` or packaged ``%APPDATA%\\Prometheus``

Wave88 closed soak *foundations*; this module is the operator-facing runner
that makes an isolated env-armed soak repeatable without shipping defaults-on.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Optional
from unittest.mock import patch

from runtime.product_flag_soak import (
    CUTOVER_FLAG_PAIRS,
    arm_cutover_flag_env,
    clear_cutover_flag_env,
    run_multi_store_smoke,
    run_product_flag_soak,
)

# Explicit opt-in for the CLI / script path (tests pass force=True).
OPERATOR_SOAK_ENV = "PROMETHEUS_OPERATOR_PRODUCT_ON_SOAK"


def _empty_cutover_settings() -> dict[str, Any]:
    cfg: dict[str, Any] = {}
    for pair in CUTOVER_FLAG_PAIRS:
        cfg[pair.sqlite_setting] = False
        cfg[pair.off_setting] = False
    return cfg


def assert_isolated_data_dir(path: Path) -> None:
    """Refuse known live/shipping data roots; allow temp or explicit lab dirs."""
    try:
        resolved = path.resolve()
    except OSError as exc:
        raise ValueError(f"unresolvable data dir: {path}: {exc}") from exc

    name = resolved.name.lower()
    joined = str(resolved).lower()
    parts_lower = [p.lower() for p in resolved.parts]

    # Live markers always refused (even if nested under Temp).
    if name == "user_data" or "user_data" in parts_lower:
        raise ValueError(
            f"refusing checkout user_data for operator soak: {resolved} "
            "(pass a temp or lab-only PROMETHEUS_DATA_DIR)"
        )
    if name == "prometheus" and "appdata" in joined:
        raise ValueError(
            f"refusing packaged AppData Prometheus root for operator soak: {resolved}"
        )

    # System temp (and children) are acceptable lab roots.
    try:
        resolved.relative_to(Path(tempfile.gettempdir()).resolve())
        return
    except ValueError:
        pass
    # Explicit non-temp lab dirs are allowed when they do not match live markers.


@contextmanager
def isolated_operator_env(
    data_dir: Path,
    *,
    arm_flags: bool = True,
) -> Iterator[dict[str, str]]:
    """Set PROMETHEUS_DATA_DIR (+ optional cutover env) and restore on exit."""
    data_dir = Path(data_dir)
    assert_isolated_data_dir(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    prev_data = os.environ.get("PROMETHEUS_DATA_DIR")
    applied: dict[str, str] = {}
    try:
        os.environ["PROMETHEUS_DATA_DIR"] = str(data_dir.resolve())
        applied["PROMETHEUS_DATA_DIR"] = os.environ["PROMETHEUS_DATA_DIR"]
        if arm_flags:
            applied.update(arm_cutover_flag_env(sqlite=True, off=True))
        yield applied
    finally:
        clear_cutover_flag_env()
        if prev_data is None:
            os.environ.pop("PROMETHEUS_DATA_DIR", None)
        else:
            os.environ["PROMETHEUS_DATA_DIR"] = prev_data


def _probe_both_on_while_armed() -> list[dict[str, Any]]:
    """Read every pair while env is already armed (empty yaml settings)."""
    import config as cfg

    out: list[dict[str, Any]] = []
    with patch("config._merged_config", return_value=_empty_cutover_settings()):
        for pair in CUTOVER_FLAG_PAIRS:
            sqlite_fn = getattr(cfg, pair.sqlite_fn_name)
            off_fn = getattr(cfg, pair.off_fn_name)
            sqlite_on = bool(sqlite_fn())
            off_on = bool(off_fn())
            ok = sqlite_on and off_on
            out.append(
                {
                    "kind": pair.kind,
                    "gate": pair.gate,
                    "ok": ok,
                    "detail": "both_on_isolated" if ok else "both_on_isolated_failed",
                    "sqlite_on": sqlite_on,
                    "off_on": off_on,
                }
            )
    return out


def _yaml_defaults_on_written(root: Path) -> list[str]:
    """Detect if soak wrote cutover keys as true into isolated yaml."""
    cfg_path = root / "prometheus-config.yaml"
    if not cfg_path.is_file():
        return []
    try:
        text = cfg_path.read_text(encoding="utf-8")
    except OSError as exc:
        return [f"yaml_read_exc:{exc}"]
    hits: list[str] = []
    for pair in CUTOVER_FLAG_PAIRS:
        if f"{pair.sqlite_setting}: true" in text or f"{pair.off_setting}: true" in text:
            hits.append(f"yaml_defaults_written:{pair.kind}")
    return hits


@dataclass
class OperatorProductOnSoakReport:
    ok: bool
    code: str
    pair_count: int = 0
    isolated_data_dir: str = ""
    env_armed: dict[str, str] = field(default_factory=dict)
    foundations: Optional[dict[str, Any]] = None
    both_on_under_isolation: list[dict[str, Any]] = field(default_factory=list)
    multi_store: Optional[dict[str, Any]] = None
    errors: list[str] = field(default_factory=list)
    # Honesty — never flip these to claim shipping Go.
    operator_product_on_soak_runner: bool = True
    product_defaults_flipped: bool = False
    shipping_defaults_on: bool = False
    operator_product_on_decision: str = "open"
    gates_go: bool = False
    actions_remote_touched: bool = False
    ci_yml_retouched: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "code": self.code,
            "pair_count": self.pair_count,
            "isolated_data_dir": self.isolated_data_dir,
            "env_armed_count": len(self.env_armed),
            "env_armed_keys": sorted(self.env_armed.keys()),
            "foundations": self.foundations,
            "both_on_under_isolation": list(self.both_on_under_isolation),
            "multi_store": self.multi_store,
            "errors": list(self.errors),
            "operator_product_on_soak_runner": True,
            "product_defaults_flipped": False,
            "shipping_defaults_on": False,
            "operator_product_on_decision": "open",
            "gates_go": False,
            "s0_s5_go": False,
            "leap_committed": False,
            "actions_remote_touched": False,
            "ci_yml_retouched": False,
            "note": (
                "Isolated PROMETHEUS_DATA_DIR + env-armed soak only; "
                "product yaml defaults remain off; shipping product-on "
                "decision still open; Actions remote still Not Go."
            ),
        }


def _ensure_opt_in(*, force: bool) -> None:
    if force:
        return
    raw = (os.environ.get(OPERATOR_SOAK_ENV) or "").strip().lower()
    if raw not in {"1", "true", "yes", "on"}:
        raise RuntimeError(
            f"refusing operator soak without {OPERATOR_SOAK_ENV}=1 "
            "(or force=True in tests); does not flip shipping defaults"
        )


def run_operator_product_on_soak(
    data_dir: Optional[Path] = None,
    *,
    force: bool = False,
    keep_data_dir: bool = False,
) -> OperatorProductOnSoakReport:
    """Run isolated env-armed product-on soak (no yaml defaults flip).

    When ``data_dir`` is None a temporary directory is created (deleted unless
    ``keep_data_dir``). Live checkout/packaged roots are refused.
    """
    _ensure_opt_in(force=force)
    errors: list[str] = []
    cleanup_tmp = False

    if data_dir is None:
        root = Path(tempfile.mkdtemp(prefix="prometheus-op-soak-"))
        cleanup_tmp = not keep_data_dir
    else:
        root = Path(data_dir)
        assert_isolated_data_dir(root)
        root.mkdir(parents=True, exist_ok=True)

    env_armed: dict[str, str] = {}
    foundations: Optional[dict[str, Any]] = None
    both_on_rows: list[dict[str, Any]] = []
    multi: Optional[dict[str, Any]] = None

    try:
        # Foundations first (clean env) — prove defaults still off before arming.
        foundations_report = run_product_flag_soak(root, include_multi_store=False)
        foundations = foundations_report.as_dict()
        if not foundations_report.ok:
            errors.append("foundations_failed")
            errors.extend(list(foundations_report.errors))

        with isolated_operator_env(root, arm_flags=True) as applied:
            env_armed = dict(applied)
            both_on_rows = _probe_both_on_while_armed()
            if not all(bool(r.get("ok")) for r in both_on_rows):
                errors.append("both_on_under_isolation_failed")

            multi = run_multi_store_smoke(root)
            if not multi.get("ok"):
                errors.append("multi_store_failed")
                errors.extend(list(multi.get("errors") or []))

            errors.extend(_yaml_defaults_on_written(root))
    except Exception as exc:
        errors.append(f"operator_soak_exc:{type(exc).__name__}:{exc}")
    finally:
        clear_cutover_flag_env()
        isolated_path = str(root.resolve()) if root.exists() else str(root)
        if cleanup_tmp:
            shutil.rmtree(root, ignore_errors=True)

    ok = not errors
    return OperatorProductOnSoakReport(
        ok=ok,
        code="operator_product_on_soak_ok" if ok else "operator_product_on_soak_failed",
        pair_count=len(CUTOVER_FLAG_PAIRS),
        isolated_data_dir=isolated_path,
        env_armed=env_armed,
        foundations=foundations,
        both_on_under_isolation=both_on_rows,
        multi_store=multi,
        errors=errors,
    )


def main(argv: Optional[list[str]] = None) -> int:
    """CLI: ``python -m runtime.operator_product_on_soak`` (requires opt-in env)."""
    import argparse

    parser = argparse.ArgumentParser(
        description=(
            "Isolated operator product-on soak (env + PROMETHEUS_DATA_DIR only; "
            "does not flip shipping defaults)."
        )
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="Isolated data dir (default: temp). Refuses live user_data/AppData.",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="Keep temp data dir (ignored when --data-dir is set).",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Write report JSON to this path.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Bypass PROMETHEUS_OPERATOR_PRODUCT_ON_SOAK=1 (tests/dev only).",
    )
    args = parser.parse_args(argv)

    report = run_operator_product_on_soak(
        args.data_dir,
        force=bool(args.force),
        keep_data_dir=bool(args.keep),
    )
    blob = report.as_dict()
    text = json.dumps(blob, indent=2, sort_keys=True)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report.ok else 1


__all__ = [
    "OPERATOR_SOAK_ENV",
    "OperatorProductOnSoakReport",
    "assert_isolated_data_dir",
    "isolated_operator_env",
    "main",
    "run_operator_product_on_soak",
]


if __name__ == "__main__":
    raise SystemExit(main())
