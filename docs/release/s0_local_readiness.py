"""Wave94/96/97/101/102 S0 local readiness evidence aggregator.

Runs what CAN be proven on this machine (version pins, registry pin+verify,
admission/gateway unit tests, release-gate subset, G6 local canary subset,
product-flag soak defaults-off) and emits one machine-readable S0–S5 readiness
report under ``docs/release/``. Wave96 adds a Spec §20.2 criteria inventory
(evidence/blocker map) that still forces every gate ``Not Go``.
Wave97 updates post-leap pin honesty (committed baseline 0.2.0) without
flipping gate Go. Wave101 records Actions CI-unblock evidence (green +
deliberate-red URLs) without flipping S0–S5 or product G6 Go.
Wave102 records Spec verdict that shipping dual-write/json-off defaults stay
**opt-in** for the 0.2.0 launch slice (not Spec-required for S1/S2 Go) and
closes in-repo S5 claim/advertise prep without flipping advertise/attestation.

Honesty contract (enforced in code):
    - Every vertical gate S0–S5 is always ``Not Go``.
    - Out-of-repo labs and human attestation stay ``Not Go`` with explicit
      blockers — local green never flips gate Go.
    - After the leap commit, ``leap_committed`` may be true; that alone is
      **not** S0 Go.
    - After Wave99/100, ``actions_ci_unblock`` may be ``Go`` (evidenced URLs);
      that is **not** S0–S5 Go and **not** product G6 Go (clean-lab/signed/ops).
    - Wave102: Spec opt-in defaults ≠ shipping defaults-on; do **not** flip
      product yaml cutover keys; inventory still never flips Go.
    - ``local_ok`` may be true when local proofs pass; that is **not** gate Go.
    - ``criteria_inventory`` is mapping only and never flips Go.

Usage (repo root)::

    python docs/release/s0_local_readiness.py
    python docs/release/s0_local_readiness.py --json docs/release/wave102-s0-local-readiness.json
    python docs/release/s0_local_readiness.py --skip-unittest   # structural proofs only
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

VERIFY_PY = ROOT / "docs" / "release" / "verify_registry_pin.py"
VERSION_FILES = (
    ROOT / "package.json",
    ROOT / "frontend" / "package.json",
    ROOT / "backend" / "pyproject.toml",
    ROOT / "src-tauri" / "Cargo.toml",
    ROOT / "src-tauri" / "tauri.conf.json",
)
PRE_LEAP_PIN = "e0ef7f39b3044726a1cd1e79b3c22f968d2ddb93"
LEAP_SHA = "3a9c590eb22cba3708e008be1fe7d3ad36c2af10"
PRODUCT_BASELINE_PRE_LEAP = "0.1.6"
PRODUCT_BASELINE = "0.2.0"
TREE_VERSION = "0.2.0"

# Wave99/100 pinned Actions evidence. CI unblock Go ≠ S0–S5 / product G6 Go.
ACTIONS_CI_EVIDENCE = {
    "main_green": "https://github.com/shubhamcodez/prometheus/actions/runs/44945175171",
    "main_reconfirm": "https://github.com/shubhamcodez/prometheus/actions/runs/44950552240",
    "wave100_green": "https://github.com/shubhamcodez/prometheus/actions/runs/44952487384",
    "deliberate_red": "https://github.com/shubhamcodez/prometheus/actions/runs/44946111407",
}
# Hard-pinned: Wave99/100 recorded these runs. Do not invent from local_ok.
ACTIONS_CI_UNBLOCK_EVIDENCED = True
ACTIONS_CI_SUCCESS_COUNT_HONESTY = 3

# Admission / gateway / G6 canary unittest modules (local proofs).
ADMISSION_GATEWAY_MODULES = (
    "tests.test_pr05_capability_gateway",
    "tests.test_s1_transport_enrollment",
    "tests.test_s1_admission_outbox",
)
G6_CANARY_MODULE = "tests.test_g6_actions_local_canary"

GATE_IDS = ("S0", "S1", "S2", "S3", "S4", "S5")


def _git(args: list[str]) -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(ROOT), *args],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (subprocess.CalledProcessError, FileNotFoundError, OSError):
        return ""


def _pkg_version(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        return str(json.loads(text).get("version") or "")
    m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    return m.group(1) if m else ""


def _load_verify_mod():
    spec = importlib.util.spec_from_file_location("verify_registry_pin", VERIFY_PY)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {VERIFY_PY}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_unittest_modules(module_names: tuple[str, ...]) -> dict[str, Any]:
    """Run selected unittest modules from backend/; return counts (no Go claim)."""
    backend = ROOT / "backend"
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    load_errors: list[str] = []
    for name in module_names:
        try:
            suite.addTests(loader.loadTestsFromName(name))
        except Exception as exc:  # noqa: BLE001 — surface as proof failure
            load_errors.append(f"{name}:{exc}")
    stream = StringIO()
    runner = unittest.TextTestRunner(stream=stream, verbosity=0)
    # Ensure backend imports resolve when invoked from repo root.
    backend_s = str(backend)
    inserted = False
    if backend_s not in sys.path:
        sys.path.insert(0, backend_s)
        inserted = True
    cwd_before = Path.cwd()
    try:
        import os

        os.chdir(backend)
        result = runner.run(suite)
    finally:
        os.chdir(cwd_before)
        if inserted:
            try:
                sys.path.remove(backend_s)
            except ValueError:
                pass
    failures = [
        {"test": str(t), "detail": str(d).splitlines()[-1] if d else ""}
        for t, d in (list(result.failures) + list(result.errors))
    ]
    ran = result.testsRun
    ok = result.wasSuccessful() and not load_errors
    return {
        "ok": ok,
        "modules": list(module_names),
        "tests_run": ran,
        "failures": failures[:20],
        "failure_count": len(result.failures) + len(result.errors),
        "load_errors": load_errors,
        "output_tail": stream.getvalue()[-2000:],
    }


def proof_version_pins() -> dict[str, Any]:
    versions = {str(p.relative_to(ROOT)).replace("\\", "/"): _pkg_version(p) for p in VERSION_FILES}
    pe_path = ROOT / "backend" / "prometheus-backend.version.txt"
    pe = pe_path.read_text(encoding="utf-8") if pe_path.is_file() else ""
    head = _git(["rev-parse", "HEAD"])
    committed_pkg = ""
    try:
        raw = _git(["show", "HEAD:package.json"])
        if raw:
            committed_pkg = str(json.loads(raw).get("version") or "")
    except json.JSONDecodeError:
        committed_pkg = ""
    tree_aligned = all(v == TREE_VERSION for v in versions.values())
    pe_ok = "0.2.0.0" in pe and "filevers=(0, 2, 0, 0)" in pe
    head_pre_leap = head == PRE_LEAP_PIN
    leap_committed = (
        bool(head)
        and head != PRE_LEAP_PIN
        and committed_pkg == PRODUCT_BASELINE
    )
    # Post-leap: tree + PE + committed package must be 0.2.0.
    # Pre-leap (historical): still accept tree 0.2.0 with committed 0.1.6 on the pin.
    errors: list[str] = []
    if not tree_aligned:
        errors.append(f"tree_versions_not_0.2.0:{versions}")
    if not pe_ok:
        errors.append("pe_version_file_not_0.2.0.0")
    if leap_committed:
        if committed_pkg != PRODUCT_BASELINE:
            errors.append(f"committed_package_not_0.2.0:{committed_pkg}")
    elif head_pre_leap:
        if committed_pkg != PRODUCT_BASELINE_PRE_LEAP:
            errors.append(f"committed_package_not_0.1.6:{committed_pkg}")
    else:
        errors.append(
            f"head_neither_pre_leap_nor_post_leap_0.2.0:head={head}:committed={committed_pkg}"
        )
    return {
        "ok": len(errors) == 0,
        "tree_versions": versions,
        "tree_aligned_0_2_0": tree_aligned,
        "pe_version_ok": pe_ok,
        "head": head,
        "head_matches_pre_leap_pin": head_pre_leap,
        "leap_committed": leap_committed,
        "leap_sha": LEAP_SHA,
        "committed_package_version": committed_pkg,
        "committed_baseline_0_2_0": committed_pkg == PRODUCT_BASELINE,
        "committed_baseline_0_1_6": committed_pkg == PRODUCT_BASELINE_PRE_LEAP,
        "errors": errors,
        "note": (
            "post-leap: tree+HEAD product baseline 0.2.0"
            if leap_committed
            else "tree pins 0.2.0; HEAD product baseline still 0.1.6 until leap"
        ),
    }


def proof_registry_pin_verify() -> dict[str, Any]:
    if not VERIFY_PY.is_file():
        return {"ok": False, "errors": ["missing_verify_registry_pin.py"]}
    payload = _load_verify_mod().verify()
    return {
        "ok": bool(payload.get("ok")),
        "surface_count": (payload.get("live") or {}).get("surface_count"),
        "missing_from_yaml": (payload.get("live") or {}).get("missing_from_yaml"),
        "introspection_static_ok": (payload.get("live") or {}).get("introspection_static_ok"),
        "error_count": len(payload.get("errors") or []),
        "errors_sample": list(payload.get("errors") or [])[:10],
        "verifier": "docs/release/verify_registry_pin.py",
    }


def proof_admission_gateway(*, skip_unittest: bool) -> dict[str, Any]:
    if skip_unittest:
        return {
            "ok": True,
            "skipped": True,
            "reason": "skip_unittest",
            "modules": list(ADMISSION_GATEWAY_MODULES),
            "note": "skipped in quick mode; full aggregator run executes these modules",
        }
    result = _run_unittest_modules(ADMISSION_GATEWAY_MODULES)
    result["skipped"] = False
    return result


def proof_release_gate_subset() -> dict[str, Any]:
    from release_gates.a11y_readiness import a11y_readiness_report
    from release_gates.claim_eligibility import evaluate_public_claim, load_claim_eligibility
    from release_gates.platform_capabilities import (
        advertise_platform,
        detect_host_platform_id,
        platform_capabilities_report,
    )

    a11y = a11y_readiness_report()
    plat = platform_capabilities_report(run_probes=False)
    host_id = detect_host_platform_id()
    advertise = advertise_platform(host_id)
    catalog = load_claim_eligibility()
    default_decision = str(catalog.get("default_decision") or "").strip().lower()
    # Probe a known public claim if any; unknown claim must deny.
    unknown = evaluate_public_claim("__wave94_unknown_claim__")
    sample_public: Optional[str] = None
    for row in catalog.get("claim_rules") or []:
        if isinstance(row, dict) and row.get("public"):
            sample_public = str(row.get("claim_id") or "")
            break
    public_decision: Optional[dict[str, Any]] = None
    if sample_public:
        dec = evaluate_public_claim(sample_public)
        public_decision = {
            "ok": dec.ok,
            "reason_code": dec.reason_code,
            "claim_id": dec.claim_id,
        }

    # Local proof "ok" means foundations loaded and stay fail-closed — NOT gate Go.
    errors: list[str] = []
    if a11y.get("s5_a11y_go") is not False:
        errors.append("a11y_report_must_hardcode_s5_a11y_go_false")
    if default_decision != "deny":
        errors.append(f"claim_default_decision_not_deny:{default_decision}")
    if unknown.ok:
        errors.append("unknown_claim_must_deny")
    if advertise.ok:
        errors.append("host_advertise_must_fail_closed_pre_attest")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "a11y": {
            "s5_a11y_go": a11y.get("s5_a11y_go"),
            "all_flows_ready": a11y.get("all_flows_ready"),
            "ready_count": a11y.get("ready_count"),
            "flow_count": a11y.get("flow_count"),
            "default_ready": a11y.get("default_ready"),
        },
        "platform": {
            "host_platform_id": host_id,
            "advertise_ok": advertise.ok,
            "advertise_reason": getattr(advertise, "reason_code", ""),
            "advertised_ids": plat.get("advertised_ids"),
            "s5_os_go_implied": False,
        },
        "claims": {
            "default_decision": default_decision,
            "unknown_claim_ok": unknown.ok,
            "unknown_reason": unknown.reason_code,
            "sample_public_claim_id": sample_public,
            "sample_public_decision": public_decision,
        },
        "note": "subset proves fail-closed foundations; never S5/G6 Go",
    }


def proof_g6_local_canary(*, skip_unittest: bool) -> dict[str, Any]:
    ci = ROOT / ".github" / "workflows" / "ci.yml"
    ci_text = ci.read_text(encoding="utf-8") if ci.is_file() else ""
    has_s0_job = "s0-local-readiness:" in ci_text and "s0_local_readiness.py" in ci_text
    if skip_unittest:
        # Structural probe: ci.yml present + Wave95 aggregator job wired.
        ok = ci.is_file() and has_s0_job
        return {
            "ok": ok,
            "skipped": True,
            "reason": "skip_unittest",
            "ci_yml_present": ci.is_file(),
            "ci_yml_s0_local_readiness_job": has_s0_job,
            "module": G6_CANARY_MODULE,
            "remote_actions_ci_unblock": ACTIONS_CI_UNBLOCK_EVIDENCED,
            "remote_actions_product_g6_go": False,
            "note": (
                "local canary module skipped; Wave95 ci.yml s0-local-readiness "
                "job structural check; Wave99/100 Actions CI unblock evidenced; "
                "product G6 still Not Go"
            ),
        }
    result = _run_unittest_modules((G6_CANARY_MODULE,))
    result["skipped"] = False
    result["remote_actions_ci_unblock"] = ACTIONS_CI_UNBLOCK_EVIDENCED
    result["remote_actions_product_g6_go"] = False
    result["ci_yml_s0_local_readiness_job"] = has_s0_job
    result["note"] = (
        "local canary/packaging inventory only; Wave95 ci.yml wires "
        "s0-local-readiness job; Wave99/100 Actions CI unblock evidenced "
        f"(success_count_honesty={ACTIONS_CI_SUCCESS_COUNT_HONESTY}); "
        "product G6 still Not Go"
    )
    return result


def proof_product_flag_soak_defaults_off() -> dict[str, Any]:
    from runtime.product_flag_soak import (
        CUTOVER_FLAG_PAIRS,
        catalog_as_dict,
        probe_defaults_off,
        run_product_flag_soak,
    )

    defaults = probe_defaults_off()
    cat = catalog_as_dict()
    # Defaults-off + fail-closed + both-on via env; skip multi-store (needs temp root).
    soak = run_product_flag_soak(include_multi_store=False)
    errors: list[str] = []
    if len(CUTOVER_FLAG_PAIRS) != 16:
        errors.append(f"pair_count:{len(CUTOVER_FLAG_PAIRS)}")
    if not all(r.ok for r in defaults):
        errors.append("defaults_off_probe_failed")
    if not all((not r.sqlite_on) and (not r.off_on) for r in defaults):
        errors.append("a_flag_default_not_off")
    if cat.get("product_defaults_flipped"):
        errors.append("catalog_claims_product_defaults_flipped")
    if cat.get("gates_go"):
        errors.append("catalog_must_not_claim_gates_go")
    if not soak.ok:
        errors.append(f"soak_report_not_ok:{soak.errors}")
    if soak.gates_go or soak.product_defaults_flipped or soak.operator_product_on:
        errors.append("soak_honesty_fields_must_stay_false")
    # Honesty: shipping defaults stay off (Spec opt-in for 0.2.0 launch slice).
    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "pair_count": len(CUTOVER_FLAG_PAIRS),
        "defaults_off_ok": all(r.ok for r in defaults),
        "product_defaults_flipped": bool(cat.get("product_defaults_flipped")),
        "gates_go_claimed": bool(cat.get("gates_go")),
        "soak_ok": bool(soak.ok),
        "soak_code": soak.code,
        "shipping_defaults_on": False,
        "spec_verdict": "opt_in_only",
        "shipping_defaults_required_for_s1_s2_go": False,
        "optional_canary_shipping_defaults_on": True,
        "note": (
            "defaults-off proven; Spec §20/§18.3/§21(13)/§20.2 = opt-in for 0.2.0; "
            "shipping defaults-on is optional canary, not Spec-required for S1/S2 Go"
        ),
    }


def _gate_blockers(
    *, leap_committed: bool, actions_ci_unblock: bool
) -> dict[str, list[str]]:
    s0 = [
        "clean_lab_installer_e2e_open",
        "f13_f24_partials_accepted",
    ]
    if not leap_committed:
        s0.insert(0, "leap_uncommitted_awaiting_yes_commit_the_leap")
    if not actions_ci_unblock:
        s0.insert(
            0 if leap_committed else 1,
            "actions_remote_green_and_deliberate_red_unproven",
        )
    # Wave102: Spec does not require shipping dual-write/json-off defaults-on.
    # Opt-in (Wave88/91) is the launch-slice path. Keep a non-empty blocker so
    # the aggregator never auto-promotes vertical Go.
    s1 = [
        "spec_opt_in_defaults_accepted",
        "vertical_go_signoff_deferred_no_auto_promote",
    ]
    s2 = [
        "live_google_always_on_residual",
        "vertical_go_signoff_deferred_no_auto_promote",
    ]
    if not actions_ci_unblock:
        actions_open = (
            "actions_remote_green_and_deliberate_red_unproven"
            if leap_committed
            else "leap_and_actions_open"
        )
        s1.insert(0, actions_open)
        s2.insert(0, actions_open)
    return {
        "S0": s0,
        "S1": s1,
        "S2": s2,
        "S3": [
            "cross_modal_live_playwright_desktop_vm_open",
            "f13_f24_partials_accepted",
        ],
        "S4": [
            "human_attested_pilot_open",
            "results_attested_false",
        ],
        "S5": [
            "os_matrix_advertise_closed",
            "a11y_claim_eligibility_unattested",
            "x64_and_non_windows_labs_open",
        ],
    }


def build_gates_section(
    *, leap_committed: bool = False, actions_ci_unblock: bool = False
) -> dict[str, Any]:
    blockers = _gate_blockers(
        leap_committed=leap_committed, actions_ci_unblock=actions_ci_unblock
    )
    gates = {}
    for gid in GATE_IDS:
        gates[gid] = {
            "verdict": "Not Go",
            "blockers": list(blockers[gid]),
            "local_proofs_do_not_flip_go": True,
        }
    return gates


def build_criteria_inventory(
    *, leap_committed: bool = False, actions_ci_unblock: bool = False
) -> dict[str, Any]:
    """Wave96/97/101 — Spec §20.2 named checks → evidence path or blocker (never Go).

    Inventory only. Does not invent product features. Labs / human attest stay
    forced Not Go. Wave101: Actions CI-unblock may be evidenced (forced_not_go
    ``actions_remote`` False) without flipping S0–S5 or product G6 Go.
    """
    matrix = "docs/release/WAVE44-S0-S5-NOT-GO-MATRIX.md"
    readiness = "docs/release/s0_local_readiness.py"
    if not leap_committed:
        s0_bypass_blocker = "blocker=leap_uncommitted_awaiting_yes_commit_the_leap"
    elif not actions_ci_unblock:
        s0_bypass_blocker = "blocker=actions_remote_green_and_deliberate_red_unproven"
    else:
        s0_bypass_blocker = (
            "evidence=Wave99/100 Actions CI unblock; "
            "blocker=clean_lab_installer_e2e_open"
        )
    baseline_note = (
        f"leap SHA {LEAP_SHA} committed package 0.2.0; pre-leap pin {PRE_LEAP_PIN}/0.1.6 retained as history"
        if leap_committed
        else "docs/release/pr00-baseline.md pins e0ef7f3/0.1.6; leap records 0.2.0"
    )
    if actions_ci_unblock:
        harness_note = (
            "backend/harness/ tracked; Wave99/100 Actions CI unblock evidenced"
        )
        ci_status = "pass"
        ci_note = (
            f"{readiness} + Wave96–100 release-gate / Actions suite; "
            f"green={ACTIONS_CI_EVIDENCE['wave100_green']}; "
            f"deliberate_red={ACTIONS_CI_EVIDENCE['deliberate_red']}; "
            "CI unblock ≠ S0 Go"
        )
        s0_go_blocker = (
            "blocker=clean_lab_installer_e2e_open + f13_f24_partials_accepted"
        )
        s2_go_blocker = (
            "tests.test_s2_external_zero_dupe; "
            "blocker=live_google_always_on_residual + "
            "vertical_go_signoff_deferred_no_auto_promote "
            "(Spec simulated Go pass_tree; shipping defaults-on not Spec-required)"
        )
        s3_go_blocker = "blocker=f13_f24_partials_accepted + live_labs"
    else:
        harness_note = (
            "backend/harness/ tracked; Actions remote still required for release evidence"
            if leap_committed
            else "backend/harness/ tracked; leap still required for release evidence"
        )
        ci_status = "partial"
        ci_note = (
            f"{readiness} + Wave96/97 release-gate suite "
            "(canary±red/gold/lint/cargo); "
            "blocker=actions_remote_success_count_0"
        )
        s0_go_blocker = "blocker=leap_then_actions_green_and_deliberate_red"
        s2_go_blocker = (
            "tests.test_s2_external_zero_dupe; "
            "blocker=live_google_always_on_residual + leap_and_actions_open"
        )
        s3_go_blocker = "blocker=f13_f24_partials_accepted + live_labs + leap"
    return {
        "schema_version": 1,
        "kind": "s0_s5_criteria_inventory",
        "normative": "Master Spec §20.2",
        "matrix_authority": matrix,
        "wave96_note": (
            "Maps Spec-named checks to local evidence or explicit blockers. "
            "Every gate verdict remains Not Go; inventory never flips Go."
        ),
        "wave97_note": (
            "Post-leap pin honesty: leap_committed may be true; labs/attest stay forced Not Go."
        ),
        "wave101_note": (
            "Actions CI unblock may be evidenced (green + deliberate-red URLs); "
            "that is not S0–S5 Go and not product G6 Go."
        ),
        "wave102_note": (
            "Spec verdict: dual-write/json-off shipping defaults stay opt-in "
            "(not required for S1/S2 Go). S5 claim/advertise prep Done (tree); "
            "advertise/attestation still closed; inventory never flips Go."
        ),
        "forced_not_go": {
            "leap": not leap_committed,
            "actions_remote": not actions_ci_unblock,
            "labs": True,
            "human_attest": True,
        },
        "gates": {
            "S0": {
                "verdict": "Not Go",
                "criteria": [
                    {
                        "spec": "Known critical bypasses contained",
                        "local_status": "partial",
                        "evidence_or_blocker": (
                            f"PR-05 + focused negatives (tree); {s0_bypass_blocker}"
                        ),
                    },
                    {
                        "spec": "Harness tracked; stubs repaired",
                        "local_status": "pass_tree",
                        "evidence_or_blocker": harness_note,
                    },
                    {
                        "spec": "CI red/green trustworthy",
                        "local_status": ci_status,
                        "evidence_or_blocker": ci_note,
                    },
                    {
                        "spec": "Baseline working/repaired behavior recorded",
                        "local_status": "partial" if not leap_committed else "pass_tree",
                        "evidence_or_blocker": baseline_note,
                    },
                    {
                        "spec": "Go: no P0 invariant escape in core negatives",
                        "local_status": "blocked",
                        "evidence_or_blocker": s0_go_blocker,
                    },
                ],
            },
            "S1": {
                "verdict": "Not Go",
                "criteria": [
                    {
                        "spec": "Interactive search + coding patch share admission/policy/task store/evidence/replay",
                        "local_status": "pass_tree",
                        "evidence_or_blocker": (
                            "tests.test_pr05_capability_gateway + "
                            "tests.test_s1_transport_enrollment + "
                            "tests.test_s1_admission_outbox"
                        ),
                    },
                    {
                        "spec": "Go: crash/reconnect/conflict/denial correct",
                        "local_status": "pass_tree",
                        "evidence_or_blocker": (
                            "automated oracles Done (tree); Spec opt-in defaults "
                            "accepted (Wave102); "
                            "blocker=vertical_go_signoff_deferred_no_auto_promote"
                        ),
                    },
                ],
            },
            "S2": {
                "verdict": "Not Go",
                "criteria": [
                    {
                        "spec": "Scheduled read-only custom agent exactly-once at chat-log",
                        "local_status": "pass_tree",
                        "evidence_or_blocker": "always-on residual + outbox foundations (flags default off)",
                    },
                    {
                        "spec": "Stale worker / sleep / quiet hours",
                        "local_status": "pass_tree",
                        "evidence_or_blocker": "orchestrator + reclaim units; broader reboot thin",
                    },
                    {
                        "spec": "Unattended patch stages for approval only",
                        "local_status": "pass_tree",
                        "evidence_or_blocker": "staging helper oracles (tree)",
                    },
                    {
                        "spec": "Go: zero duplicate external sends in simulated fixtures",
                        "local_status": "pass_simulated",
                        "evidence_or_blocker": s2_go_blocker,
                    },
                ],
            },
            "S3": {
                "verdict": "Not Go",
                "criteria": [
                    {
                        "spec": "Coding patch tested in browser preview",
                        "local_status": "partial",
                        "evidence_or_blocker": "tests.test_s3_cross_modal (tree); blocker=live_playwright_product_e2e",
                    },
                    {
                        "spec": "Controlled desktop in isolated session",
                        "local_status": "partial",
                        "evidence_or_blocker": "in-process session token + Armed gate; blocker=isolated_desktop_vm_lab",
                    },
                    {
                        "spec": "Google draft/send exact approval + reconcile",
                        "local_status": "partial",
                        "evidence_or_blocker": "exact-approval foundations; blocker=live_google_lab",
                    },
                    {
                        "spec": "Go: independent state evidence; no unauthorized egress",
                        "local_status": "blocked",
                        "evidence_or_blocker": s3_go_blocker,
                    },
                ],
            },
            "S4": {
                "verdict": "Not Go",
                "criteria": [
                    {
                        "spec": "Opted-in Coach; validated practice; held-out assessment",
                        "local_status": "partial",
                        "evidence_or_blocker": "tests.test_learning_s4 (tree); blocker=protected_grader_deepen",
                    },
                    {
                        "spec": "Private evidence-backed progress + deletion",
                        "local_status": "partial",
                        "evidence_or_blocker": "learning store cascade units; blocker=cross_store_i08_residual",
                    },
                    {
                        "spec": "Go: grader/provenance negatives; usability pilot meets criteria",
                        "local_status": "blocked",
                        "evidence_or_blocker": "blocker=s4_attested_pilot_results_attested_false",
                    },
                ],
            },
            "S5": {
                "verdict": "Not Go",
                "criteria": [
                    {
                        "spec": "Per-domain oracle before spreadsheet/writing broaden",
                        "local_status": "deferred",
                        "evidence_or_blocker": "blocker=domain_oracle_labs_open",
                    },
                    {
                        "spec": "Privacy/safety contract readiness",
                        "local_status": "partial",
                        "evidence_or_blocker": "release_gates.claim_eligibility default deny; blocker=signed_readiness_contract",
                    },
                    {
                        "spec": "Go: truthful public claims; supported OS + E2E a11y tested",
                        "local_status": "blocked",
                        "evidence_or_blocker": (
                            "release_gates.a11y_readiness (5/7 ready; s5_a11y_go=false); "
                            "platform advertise fail-closed; "
                            "blocker=os_matrix_advertise_closed + claim_eligibility_unattested"
                        ),
                    },
                ],
            },
        },
        "any_gate_go": False,
        "fake_go": False,
    }


def aggregate(*, skip_unittest: bool = False) -> dict[str, Any]:
    """Build the S0–S5 local readiness report. Gates are always Not Go."""
    version = proof_version_pins()
    registry = proof_registry_pin_verify()
    admission = proof_admission_gateway(skip_unittest=skip_unittest)
    release_gates = proof_release_gate_subset()
    g6 = proof_g6_local_canary(skip_unittest=skip_unittest)
    soak = proof_product_flag_soak_defaults_off()

    local_proofs = {
        "version_pins": version,
        "registry_pin_verify": registry,
        "admission_gateway_tests": admission,
        "release_gate_subset": release_gates,
        "g6_local_canary": g6,
        "product_flag_soak_defaults_off": soak,
    }
    # Skipped unittest sections count as local_ok only when structural skip is intentional.
    local_ok = all(bool(p.get("ok")) for p in local_proofs.values())

    leap_committed = bool(version.get("leap_committed"))
    actions_ci_unblock = bool(ACTIONS_CI_UNBLOCK_EVIDENCED)
    gates = build_gates_section(
        leap_committed=leap_committed, actions_ci_unblock=actions_ci_unblock
    )
    criteria = build_criteria_inventory(
        leap_committed=leap_committed, actions_ci_unblock=actions_ci_unblock
    )
    # Hard enforcement: never allow S0–S5 Go.
    any_go = any(g.get("verdict") == "Go" for g in gates.values())
    if any_go:
        raise RuntimeError("aggregator integrity failure: a gate flipped to Go")
    if any(g.get("verdict") == "Go" for g in (criteria.get("gates") or {}).values()):
        raise RuntimeError("criteria inventory integrity failure: a gate flipped to Go")
    if criteria.get("any_gate_go") or criteria.get("fake_go"):
        raise RuntimeError("criteria inventory integrity failure: Go latch raised")

    head = version.get("head") or _git(["rev-parse", "HEAD"])
    staged = _git(["diff", "--cached", "--name-only"])
    staged_count = len([ln for ln in staged.splitlines() if ln.strip()]) if staged else 0

    if actions_ci_unblock:
        remote_actions = {
            "verdict": "CI unblock Go",
            "ci_unblock": "Go",
            "product_g6_actions": "Not Go",
            "blockers": [],
            "product_g6_blockers": [
                "clean_lab_signed_install_residual",
                "on_call_slo_thin",
                "production_ev_ov_authenticode_open",
            ],
            "evidence": dict(ACTIONS_CI_EVIDENCE),
            "ci_yml_s0_local_readiness_job_tree": True,
            "success_count_honesty": ACTIONS_CI_SUCCESS_COUNT_HONESTY,
            "note": (
                "Wave99/100 green + deliberate-red evidenced. "
                "CI unblock Go ≠ S0–S5 Go; product G6 still Not Go."
            ),
        }
    else:
        remote_actions = {
            "verdict": "Not Go",
            "ci_unblock": "Not Go",
            "product_g6_actions": "Not Go",
            "blockers": [
                "ci_yml_present_on_remote_after_leap_push",
                "actions_green_and_deliberate_red_canary_unproven",
            ],
            "product_g6_blockers": [
                "clean_lab_signed_install_residual",
                "on_call_slo_thin",
                "production_ev_ov_authenticode_open",
            ],
            "evidence": {},
            "ci_yml_s0_local_readiness_job_tree": True,
            "success_count_honesty": 0,
        }

    payload: dict[str, Any] = {
        "schema_version": 1,
        "kind": "s0_s5_local_readiness",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "wave": 101,
        "date": "2026-11-21",
        "version": "0.2.0",
        "pin": {
            "head": head,
            "product_baseline_expected": PRODUCT_BASELINE,
            "tree_version_expected": TREE_VERSION,
            "pre_leap_pin": PRE_LEAP_PIN,
            "leap_sha": LEAP_SHA,
            "staged_path_count_at_run": staged_count,
            "dirty": bool(_git(["status", "--porcelain"])),
        },
        "preference1_registry_gaps": {
            "rechecked": True,
            "static_introspection_ok": bool(registry.get("introspection_static_ok")),
            "missing_from_yaml": list(registry.get("missing_from_yaml") or []),
            "closable_live_yaml_misses": [],
            "note": "Wave93 closed 9-route drift; Wave94 recheck found no remaining closable static gaps",
        },
        "local_proofs": local_proofs,
        "local_ok": local_ok,
        "gates": gates,
        "criteria_inventory": criteria,
        "remote_actions": remote_actions,
        "leap": {
            "verdict": "committed" if leap_committed else "Not Go",
            "leap_committed": leap_committed,
            "leap_sha": LEAP_SHA,
            "leap_still_number_one": not leap_committed,
            "awaiting": (
                None
                if leap_committed
                else "yes, commit the leap"
            ),
            "note": (
                (
                    "Leap landed; Actions CI unblock evidenced (Wave99/100); "
                    "S0 still Not Go for clean-lab / Spec labs."
                )
                if leap_committed and actions_ci_unblock
                else (
                    "Leap landed; S0 still Not Go until Actions green + deliberate-red + labs."
                    if leap_committed
                    else "Leap remains #1 S0 blocker."
                )
            ),
        },
        "labs": {
            "verdict": "Not Go",
            "blockers": [
                "f13_true_clean_machine_vm",
                "f13_native_x64_builder",
                "f24_live_elevated_arm_prove",
                "f24_landlock_linux_seatbelt_macos",
            ],
        },
        "human_attest": {
            "verdict": "Not Go",
            "blockers": [
                "s4_attested_pilot_results_attested_false",
                "s5_claim_eligibility_evidence_unattested",
            ],
        },
        "overall_s0_s5": "all Not Go",
        "any_gate_go": False,
        "fake_go": False,
        "skip_unittest": skip_unittest,
        "honesty": (
            "local_ok means local proofs passed; it does not mean S0–S5 Go. "
            "Actions CI unblock Go (Wave99/100) is not product G6 Go and not S0–S5 Go. "
            "Labs and human attest remain Not Go. "
            "leap_committed is not gate Go. "
            "criteria_inventory is Spec mapping only and never flips Go."
        ),
    }
    # Final integrity latch.
    payload["any_gate_go"] = False
    payload["overall_s0_s5"] = "all Not Go"
    payload["fake_go"] = False
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--json",
        type=Path,
        default=None,
        help="Write machine-readable report JSON",
    )
    parser.add_argument(
        "--skip-unittest",
        action="store_true",
        help="Skip admission/gateway and G6 unittest modules (structural proofs only)",
    )
    args = parser.parse_args()
    payload = aggregate(skip_unittest=bool(args.skip_unittest))
    text = json.dumps(payload, indent=2) + "\n"
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text, encoding="utf-8")
        print(f"wrote {args.json}")
    summary = {
        "local_ok": payload["local_ok"],
        "overall_s0_s5": payload["overall_s0_s5"],
        "any_gate_go": payload["any_gate_go"],
        "leap_still_number_one": payload["leap"]["leap_still_number_one"],
        "fake_go": payload["fake_go"],
        "proofs": {
            name: {"ok": block.get("ok"), "skipped": block.get("skipped", False)}
            for name, block in payload["local_proofs"].items()
        },
    }
    print(json.dumps(summary, indent=2))
    # Exit 0 when local proofs pass; gates stay Not Go either way.
    return 0 if payload["local_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
