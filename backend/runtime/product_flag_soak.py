"""Product dual-write→off flag soak foundations (Wave88).

Catalog + harness that exercises inventoried MigrationStore cutover flags
**together** with fail-closed, without flipping product defaults or claiming
S0–S5 Go / operator product-on.

Does **not**:
- change yaml / product defaults to on
- wipe existing JSON/JSONL/md files
- claim leap, Actions, clean-lab, or attested pilot
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Optional
from unittest.mock import patch

# ---------------------------------------------------------------------------
# Catalog — inventoried dual-write → off pairs (launch-slice)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CutoverFlagPair:
    """One SQLite dual-write flag + its fail-closed off sibling."""

    kind: str
    gate: str  # s1 | s2 | s4
    sqlite_setting: str
    sqlite_env: str
    sqlite_fn_name: str
    off_setting: str
    off_env: str
    off_fn_name: str
    off_mode: str  # json_off | jsonl_off | md_off


CUTOVER_FLAG_PAIRS: tuple[CutoverFlagPair, ...] = (
    CutoverFlagPair(
        "task_store",
        "s1",
        "task_store_sqlite",
        "PROMETHEUS_TASK_STORE_SQLITE",
        "task_store_sqlite_enabled",
        "task_store_json_off",
        "PROMETHEUS_TASK_STORE_JSON_OFF",
        "task_store_json_off_enabled",
        "json_off",
    ),
    CutoverFlagPair(
        "conversation_outbox",
        "s1",
        "conversation_outbox_sqlite",
        "PROMETHEUS_CONVERSATION_OUTBOX_SQLITE",
        "conversation_outbox_sqlite_enabled",
        "conversation_outbox_json_off",
        "PROMETHEUS_CONVERSATION_OUTBOX_JSON_OFF",
        "conversation_outbox_json_off_enabled",
        "json_off",
    ),
    CutoverFlagPair(
        "chat_log",
        "s1",
        "chat_log_sqlite",
        "PROMETHEUS_CHAT_LOG_SQLITE",
        "chat_log_sqlite_enabled",
        "chat_log_jsonl_off",
        "PROMETHEUS_CHAT_LOG_JSONL_OFF",
        "chat_log_jsonl_off_enabled",
        "jsonl_off",
    ),
    CutoverFlagPair(
        "approvals",
        "s1",
        "approvals_sqlite",
        "PROMETHEUS_APPROVALS_SQLITE",
        "approvals_sqlite_enabled",
        "approvals_json_off",
        "PROMETHEUS_APPROVALS_JSON_OFF",
        "approvals_json_off_enabled",
        "json_off",
    ),
    CutoverFlagPair(
        "memory_items",
        "s1",
        "memory_items_sqlite",
        "PROMETHEUS_MEMORY_ITEMS_SQLITE",
        "memory_items_sqlite_enabled",
        "memory_items_jsonl_off",
        "PROMETHEUS_MEMORY_ITEMS_JSONL_OFF",
        "memory_items_jsonl_off_enabled",
        "jsonl_off",
    ),
    CutoverFlagPair(
        "memory_strength",
        "s1",
        "memory_strength_sqlite",
        "PROMETHEUS_MEMORY_STRENGTH_SQLITE",
        "memory_strength_sqlite_enabled",
        "memory_strength_json_off",
        "PROMETHEUS_MEMORY_STRENGTH_JSON_OFF",
        "memory_strength_json_off_enabled",
        "json_off",
    ),
    CutoverFlagPair(
        "bookmarks",
        "s1",
        "bookmarks_sqlite",
        "PROMETHEUS_BOOKMARKS_SQLITE",
        "bookmarks_sqlite_enabled",
        "bookmarks_json_off",
        "PROMETHEUS_BOOKMARKS_JSON_OFF",
        "bookmarks_json_off_enabled",
        "json_off",
    ),
    CutoverFlagPair(
        "agent_state",
        "s1",
        "agent_state_sqlite",
        "PROMETHEUS_AGENT_STATE_SQLITE",
        "agent_state_sqlite_enabled",
        "agent_state_json_off",
        "PROMETHEUS_AGENT_STATE_JSON_OFF",
        "agent_state_json_off_enabled",
        "json_off",
    ),
    CutoverFlagPair(
        "task_snapshots",
        "s1",
        "task_snapshots_sqlite",
        "PROMETHEUS_TASK_SNAPSHOTS_SQLITE",
        "task_snapshots_sqlite_enabled",
        "task_snapshots_json_off",
        "PROMETHEUS_TASK_SNAPSHOTS_JSON_OFF",
        "task_snapshots_json_off_enabled",
        "json_off",
    ),
    CutoverFlagPair(
        "task_events",
        "s1",
        "task_events_sqlite",
        "PROMETHEUS_TASK_EVENTS_SQLITE",
        "task_events_sqlite_enabled",
        "task_events_jsonl_off",
        "PROMETHEUS_TASK_EVENTS_JSONL_OFF",
        "task_events_jsonl_off_enabled",
        "jsonl_off",
    ),
    CutoverFlagPair(
        "prompts",
        "s1",
        "prompts_sqlite",
        "PROMETHEUS_PROMPTS_SQLITE",
        "prompts_sqlite_enabled",
        "prompts_md_off",
        "PROMETHEUS_PROMPTS_MD_OFF",
        "prompts_md_off_enabled",
        "md_off",
    ),
    CutoverFlagPair(
        "learning",
        "s4",
        "learning_sqlite",
        "PROMETHEUS_LEARNING_SQLITE",
        "learning_sqlite_enabled",
        "learning_jsonl_off",
        "PROMETHEUS_LEARNING_JSONL_OFF",
        "learning_jsonl_off_enabled",
        "jsonl_off",
    ),
    CutoverFlagPair(
        "learning_consent",
        "s4",
        "learning_consent_sqlite",
        "PROMETHEUS_LEARNING_CONSENT_SQLITE",
        "learning_consent_sqlite_enabled",
        "learning_consent_json_off",
        "PROMETHEUS_LEARNING_CONSENT_JSON_OFF",
        "learning_consent_json_off_enabled",
        "json_off",
    ),
    CutoverFlagPair(
        "effect_ledger",
        "s2",
        "effect_ledger_sqlite",
        "PROMETHEUS_EFFECT_LEDGER_SQLITE",
        "effect_ledger_sqlite_enabled",
        "effect_ledger_jsonl_off",
        "PROMETHEUS_EFFECT_LEDGER_JSONL_OFF",
        "effect_ledger_jsonl_off_enabled",
        "jsonl_off",
    ),
    CutoverFlagPair(
        "orchestrator_schedules",
        "s2",
        "orchestrator_schedules_sqlite",
        "PROMETHEUS_ORCHESTRATOR_SCHEDULES_SQLITE",
        "orchestrator_schedules_sqlite_enabled",
        "orchestrator_schedules_json_off",
        "PROMETHEUS_ORCHESTRATOR_SCHEDULES_JSON_OFF",
        "orchestrator_schedules_json_off_enabled",
        "json_off",
    ),
    CutoverFlagPair(
        "schedule_offers",
        "s2",
        "schedule_offers_sqlite",
        "PROMETHEUS_SCHEDULE_OFFERS_SQLITE",
        "schedule_offers_sqlite_enabled",
        "schedule_offers_json_off",
        "PROMETHEUS_SCHEDULE_OFFERS_JSON_OFF",
        "schedule_offers_json_off_enabled",
        "json_off",
    ),
)


def _resolve_fn(name: str) -> Callable[[], bool]:
    import config as cfg

    fn = getattr(cfg, name, None)
    if not callable(fn):
        raise AttributeError(f"config.{name} missing")
    return fn


def all_cutover_env_names() -> tuple[str, ...]:
    names: list[str] = []
    for pair in CUTOVER_FLAG_PAIRS:
        names.append(pair.sqlite_env)
        names.append(pair.off_env)
    return tuple(names)


def clear_cutover_flag_env() -> None:
    """Drop soak env overrides so product defaults stay observable."""
    for name in all_cutover_env_names():
        os.environ.pop(name, None)


def arm_cutover_flag_env(
    *,
    sqlite: bool = True,
    off: bool = True,
    kinds: Optional[set[str]] = None,
) -> dict[str, str]:
    """Set env for selected pairs. Does **not** write prometheus-config.yaml."""
    applied: dict[str, str] = {}
    for pair in CUTOVER_FLAG_PAIRS:
        if kinds is not None and pair.kind not in kinds:
            continue
        if sqlite:
            os.environ[pair.sqlite_env] = "1"
            applied[pair.sqlite_env] = "1"
        else:
            os.environ.pop(pair.sqlite_env, None)
        if off:
            os.environ[pair.off_env] = "1"
            applied[pair.off_env] = "1"
        else:
            os.environ.pop(pair.off_env, None)
    return applied


def _empty_cutover_config() -> dict[str, Any]:
    cfg: dict[str, Any] = {}
    for pair in CUTOVER_FLAG_PAIRS:
        cfg[pair.sqlite_setting] = False
        cfg[pair.off_setting] = False
    return cfg


@dataclass
class PairProbe:
    kind: str
    gate: str
    ok: bool
    detail: str = ""
    sqlite_on: Optional[bool] = None
    off_on: Optional[bool] = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "gate": self.gate,
            "ok": self.ok,
            "detail": self.detail,
            "sqlite_on": self.sqlite_on,
            "off_on": self.off_on,
        }


@dataclass
class ProductFlagSoakReport:
    ok: bool
    code: str
    pair_count: int = 0
    defaults_off: list[dict[str, Any]] = field(default_factory=list)
    fail_closed: list[dict[str, Any]] = field(default_factory=list)
    both_on: list[dict[str, Any]] = field(default_factory=list)
    multi_store: Optional[dict[str, Any]] = None
    errors: list[str] = field(default_factory=list)
    product_flag_soak: bool = True
    product_defaults_flipped: bool = False
    operator_product_on: bool = False
    gates_go: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "code": self.code,
            "pair_count": self.pair_count,
            "defaults_off": list(self.defaults_off),
            "fail_closed": list(self.fail_closed),
            "both_on": list(self.both_on),
            "multi_store": self.multi_store,
            "errors": list(self.errors),
            "product_flag_soak": True,
            "product_defaults_flipped": False,
            "operator_product_on": False,
            "gates_go": False,
            "s0_s5_go": False,
            "leap_committed": False,
        }


def probe_defaults_off() -> list[PairProbe]:
    """Every sqlite + off flag must read False with clean env + empty settings."""
    clear_cutover_flag_env()
    out: list[PairProbe] = []
    with patch("config._merged_config", return_value=_empty_cutover_config()):
        for pair in CUTOVER_FLAG_PAIRS:
            sqlite_fn = _resolve_fn(pair.sqlite_fn_name)
            off_fn = _resolve_fn(pair.off_fn_name)
            sqlite_on = bool(sqlite_fn())
            off_on = bool(off_fn())
            ok = (not sqlite_on) and (not off_on)
            out.append(
                PairProbe(
                    kind=pair.kind,
                    gate=pair.gate,
                    ok=ok,
                    detail="defaults_off" if ok else "default_not_off",
                    sqlite_on=sqlite_on,
                    off_on=off_on,
                )
            )
    return out


def probe_fail_closed() -> list[PairProbe]:
    """Off env alone must not arm off (fail-closed without sqlite)."""
    out: list[PairProbe] = []
    for pair in CUTOVER_FLAG_PAIRS:
        clear_cutover_flag_env()
        cfg = _empty_cutover_config()
        with patch("config._merged_config", return_value=cfg):
            os.environ[pair.off_env] = "1"
            off_fn = _resolve_fn(pair.off_fn_name)
            sqlite_fn = _resolve_fn(pair.sqlite_fn_name)
            sqlite_on = bool(sqlite_fn())
            off_on = bool(off_fn())
            ok = (not sqlite_on) and (not off_on)
            out.append(
                PairProbe(
                    kind=pair.kind,
                    gate=pair.gate,
                    ok=ok,
                    detail="fail_closed" if ok else "off_without_sqlite",
                    sqlite_on=sqlite_on,
                    off_on=off_on,
                )
            )
        clear_cutover_flag_env()
    return out


def probe_both_on() -> list[PairProbe]:
    """sqlite+off env together must arm both (opt-in soak path)."""
    out: list[PairProbe] = []
    for pair in CUTOVER_FLAG_PAIRS:
        clear_cutover_flag_env()
        with patch("config._merged_config", return_value=_empty_cutover_config()):
            os.environ[pair.sqlite_env] = "1"
            os.environ[pair.off_env] = "1"
            sqlite_fn = _resolve_fn(pair.sqlite_fn_name)
            off_fn = _resolve_fn(pair.off_fn_name)
            sqlite_on = bool(sqlite_fn())
            off_on = bool(off_fn())
            ok = sqlite_on and off_on
            out.append(
                PairProbe(
                    kind=pair.kind,
                    gate=pair.gate,
                    ok=ok,
                    detail="both_on" if ok else "both_on_failed",
                    sqlite_on=sqlite_on,
                    off_on=off_on,
                )
            )
        clear_cutover_flag_env()
    return out


@contextmanager
def _multi_store_patches(root: Path, db: Path) -> Iterator[None]:
    """Patch data roots + migration db for a temp soak tree."""
    with (
        patch("config.data_root", return_value=root),
        patch("memory.bookmarks.data_root", return_value=root),
        patch("agents.hitl.data_root", return_value=root),
        patch(
            "runtime.store_migration.default_migration_db_path",
            return_value=db,
        ),
        patch("config.bookmarks_sqlite_enabled", return_value=True),
        patch("config.bookmarks_json_off_enabled", return_value=True),
        patch("config.approvals_sqlite_enabled", return_value=True),
        patch("config.approvals_json_off_enabled", return_value=True),
        patch("config.schedule_offers_sqlite_enabled", return_value=True),
        patch("config.schedule_offers_json_off_enabled", return_value=True),
    ):
        yield


def run_multi_store_smoke(root: Path) -> dict[str, Any]:
    """Write bookmarks + approvals + schedule offers under json_off together.

    Proves three stores skip JSON while SQLite mirrors hold rows. Does **not**
    flip product defaults or claim gate Go.
    """
    from agents.hitl import clear_approvals_for_tests, enqueue_approval
    from agents.orchestrator_schedule import (
        clear_schedules_for_tests,
        remember_offer,
    )
    from memory.bookmarks import add_bookmark, clear_bookmarks_for_tests, list_bookmarks
    from runtime.store_migration import MigrationStore, close_all_for_tests

    root = Path(root)
    (root / "memory").mkdir(parents=True, exist_ok=True)
    db = root / "runtime" / "store_migration.sqlite"
    db.parent.mkdir(parents=True, exist_ok=True)

    bookmarks_json = root / "memory" / "bookmarks.json"
    approvals_json = root / "memory" / "pending_approvals.json"
    offers_json = root / "memory" / "schedule_offers.json"

    # Stale JSON must be ignored under json_off.
    bookmarks_json.write_text("[]", encoding="utf-8")
    approvals_json.write_text("[]", encoding="utf-8")
    offers_json.write_text("{}", encoding="utf-8")

    clear_bookmarks_for_tests()
    clear_approvals_for_tests()
    clear_schedules_for_tests()
    close_all_for_tests()
    errors: list[str] = []
    bookmark_id = ""
    approval_id = ""
    try:
        with _multi_store_patches(root, db):
            rec = add_bookmark("soak-chat", "soak bookmark", title="soak")
            bookmark_id = str(rec.get("id") or "")
            if not bookmark_id:
                errors.append("bookmark_missing_id")

            appr = enqueue_approval(
                kind="shell",
                summary="soak approval",
                args={"op": "echo", "cmd": "soak"},
                chat_id="soak-chat",
            )
            approval_id = str(appr.get("id") or "")
            if not approval_id:
                errors.append("approval_missing_id")

            remember_offer("keep an eye on the deploy", chat_id="soak-chat")

            listed = list_bookmarks()
            if not any(r.get("id") == bookmark_id for r in listed):
                errors.append("bookmark_reload_miss")

            # JSON files must not gain the new product rows.
            bm_body = bookmarks_json.read_text(encoding="utf-8") if bookmarks_json.exists() else ""
            if "soak bookmark" in bm_body:
                errors.append("bookmarks_json_wrote_bookmark")
            ap_body = approvals_json.read_text(encoding="utf-8") if approvals_json.exists() else ""
            if approval_id and approval_id in ap_body:
                errors.append("approvals_json_wrote_approval")
            of_body = offers_json.read_text(encoding="utf-8") if offers_json.exists() else ""
            if "soak-chat" in of_body and "keep an eye" in of_body:
                errors.append("offers_json_wrote_offer")

            close_all_for_tests()
            mig = MigrationStore(db)
            try:
                bm = mig.get_bookmark(bookmark_id) if bookmark_id else None
                if not bm:
                    errors.append("sqlite_bookmark_miss")
                offers = mig.list_product_schedule_offers(limit=50)
                if "soak-chat" not in offers:
                    errors.append("sqlite_offer_miss")
                pending = mig.list_pending_approvals(limit=50)
                if approval_id and not any(
                    isinstance(r, dict) and r.get("id") == approval_id for r in pending
                ):
                    errors.append("sqlite_approval_miss")
            finally:
                mig.close()
    except Exception as exc:
        errors.append(f"smoke_exc:{type(exc).__name__}:{exc}")
    finally:
        clear_bookmarks_for_tests()
        clear_approvals_for_tests()
        clear_schedules_for_tests()
        close_all_for_tests()

    return {
        "ok": not errors,
        "errors": errors,
        "bookmark_id": bookmark_id,
        "approval_id": approval_id,
        "stores": ["bookmarks", "approvals", "schedule_offers"],
        "json_skipped_check": True,
        "product_defaults_flipped": False,
    }


def run_product_flag_soak(
    root: Optional[Path] = None,
    *,
    include_multi_store: bool = True,
) -> ProductFlagSoakReport:
    """Run defaults-off + fail-closed + both-on (+ optional multi-store smoke)."""
    errors: list[str] = []
    defaults = probe_defaults_off()
    fail_closed = probe_fail_closed()
    both_on = probe_both_on()

    if not all(p.ok for p in defaults):
        errors.append("defaults_not_off")
    if not all(p.ok for p in fail_closed):
        errors.append("fail_closed_failed")
    if not all(p.ok for p in both_on):
        errors.append("both_on_failed")

    multi: Optional[dict[str, Any]] = None
    if include_multi_store:
        if root is None:
            errors.append("multi_store_needs_root")
        else:
            multi = run_multi_store_smoke(Path(root))
            if not multi.get("ok"):
                errors.append("multi_store_failed")
                errors.extend(list(multi.get("errors") or []))

    clear_cutover_flag_env()
    ok = not errors
    return ProductFlagSoakReport(
        ok=ok,
        code="product_flag_soak_ok" if ok else "product_flag_soak_failed",
        pair_count=len(CUTOVER_FLAG_PAIRS),
        defaults_off=[p.as_dict() for p in defaults],
        fail_closed=[p.as_dict() for p in fail_closed],
        both_on=[p.as_dict() for p in both_on],
        multi_store=multi,
        errors=errors,
    )


def catalog_as_dict() -> dict[str, Any]:
    return {
        "pair_count": len(CUTOVER_FLAG_PAIRS),
        "pairs": [
            {
                "kind": p.kind,
                "gate": p.gate,
                "sqlite_env": p.sqlite_env,
                "off_env": p.off_env,
                "off_mode": p.off_mode,
            }
            for p in CUTOVER_FLAG_PAIRS
        ],
        "product_defaults_flipped": False,
        "operator_product_on": False,
        "gates_go": False,
        "note": (
            "Inventoried dual-write→off launch-slice pairs; soak arms via env "
            "only and never flips product yaml defaults."
        ),
    }
