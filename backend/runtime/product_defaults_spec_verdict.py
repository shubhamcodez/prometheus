"""Wave102 — Spec verdict on shipping dual-write / JSON-off product defaults.

Master Spec for the 0.2.0 launch slice:

- §20: land safe vertical slices **behind feature flags**
- §18.3: migrate with feature flags; rollback-safe; no silent destructive cutover
- §21(13): deployment feature flag and **canary decision** (operator/canary, not a
  mandate that shipping yaml defaults flip on)
- §20.2 S1 Go: crash/reconnect/conflict/denial correct (behavioral)
- §20.2 S2 Go: zero duplicate external sends in **supported simulated fixtures**

Therefore shipping dual-write / JSON(L)/md-off flags stay **opt-in (default off)**
for this launch slice. Wave88 soak foundations + Wave91 operator soak runner are
the accepted path. Flipping product yaml defaults to on is an **optional post-slice
operator canary**, not a Spec requirement for S1/S2 Go.

This module never flips product defaults and never claims S0–S5 Go.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from runtime.product_flag_soak import (
    CUTOVER_FLAG_PAIRS,
    catalog_as_dict,
    probe_defaults_off,
    run_product_flag_soak,
)

SPEC_VERDICT = "opt_in_only"
SPEC_REFS = (
    "Master Spec §20 (feature flags)",
    "Master Spec §18.3 (migration flags)",
    "Master Spec §21(13) (deployment flag + canary decision)",
    "Master Spec §20.2 S1/S2 Go criteria",
    "Wave88 product flag soak foundations",
    "Wave91 operator product-on soak runner",
)
REPORT_KIND = "product_defaults_spec_verdict"
REPORT_SCHEMA_VERSION = 1


@dataclass
class ProductDefaultsSpecVerdict:
    """Machine-readable Wave102 Spec verdict (defaults stay off)."""

    schema_version: int = REPORT_SCHEMA_VERSION
    kind: str = REPORT_KIND
    spec_verdict: str = SPEC_VERDICT
    shipping_defaults_required_for_s1_s2_go: bool = False
    shipping_defaults_on: bool = False
    product_defaults_flipped: bool = False
    operator_opt_in_soak_accepted: bool = True
    optional_canary_shipping_defaults_on: bool = True
    pair_count: int = 0
    defaults_off_ok: bool = False
    soak_ok: bool = False
    gates_go: bool = False
    s0_s5_go_claimed: bool = False
    spec_refs: tuple[str, ...] = SPEC_REFS
    errors: list[str] = field(default_factory=list)
    note: str = (
        "0.2.0 launch slice keeps dual-write/json-off flags default off (opt-in). "
        "Shipping defaults-on is optional operator canary, not Spec-required for S1/S2 Go."
    )

    @property
    def ok(self) -> bool:
        return (
            self.spec_verdict == SPEC_VERDICT
            and not self.shipping_defaults_required_for_s1_s2_go
            and not self.shipping_defaults_on
            and not self.product_defaults_flipped
            and not self.gates_go
            and not self.s0_s5_go_claimed
            and self.defaults_off_ok
            and self.soak_ok
            and not self.errors
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": REPORT_SCHEMA_VERSION,
            "kind": REPORT_KIND,
            "ok": self.ok,
            "spec_verdict": SPEC_VERDICT,
            "shipping_defaults_required_for_s1_s2_go": False,
            "shipping_defaults_on": False,
            "product_defaults_flipped": False,
            "operator_opt_in_soak_accepted": True,
            "optional_canary_shipping_defaults_on": True,
            "pair_count": int(self.pair_count),
            "defaults_off_ok": bool(self.defaults_off_ok),
            "soak_ok": bool(self.soak_ok),
            "gates_go": False,
            "s0_s5_go_claimed": False,
            "spec_refs": list(SPEC_REFS),
            "errors": list(self.errors),
            "note": self.note,
        }


def evaluate_product_defaults_spec_verdict() -> ProductDefaultsSpecVerdict:
    """Prove defaults stay off and record Spec opt-in verdict (no yaml flip)."""
    errors: list[str] = []
    defaults = probe_defaults_off()
    defaults_off_ok = all(r.ok for r in defaults) and all(
        (not r.sqlite_on) and (not r.off_on) for r in defaults
    )
    if not defaults_off_ok:
        errors.append("defaults_off_probe_failed")

    cat = catalog_as_dict()
    if cat.get("product_defaults_flipped"):
        errors.append("catalog_claims_product_defaults_flipped")
    if cat.get("gates_go"):
        errors.append("catalog_must_not_claim_gates_go")

    soak = run_product_flag_soak(include_multi_store=False)
    soak_ok = bool(soak.ok)
    if not soak_ok:
        errors.append(f"soak_report_not_ok:{soak.errors}")
    if soak.gates_go or soak.product_defaults_flipped or soak.operator_product_on:
        errors.append("soak_honesty_fields_must_stay_false")

    if len(CUTOVER_FLAG_PAIRS) != 16:
        errors.append(f"pair_count:{len(CUTOVER_FLAG_PAIRS)}")

    return ProductDefaultsSpecVerdict(
        pair_count=len(CUTOVER_FLAG_PAIRS),
        defaults_off_ok=defaults_off_ok,
        soak_ok=soak_ok,
        errors=errors,
    )
