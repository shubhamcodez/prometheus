"""F30: offline harness candidate pipeline with protected eval + human promotion.

``/improve`` may propose and probe text-only harness edits in an isolated
scratch tree. It must not mutate the shared production harness until a human
approves after the fixed protected eval passes. This is not RL training.
"""
from __future__ import annotations

import json
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from .promote import promote_rows
from .store import library_root, shared_root
from .validate import validate_tree

# Paths the optimizer must never rewrite (auth, graders, secrets, binaries, fixtures).
_PROTECTED_PATH_RE = re.compile(
    r"(?i)^(?:"
    r"auth/|"
    r"backend/auth/|"
    r"secrets/|"
    r"user_data/secrets/|"
    r"observability/evals/|"
    r"backend/observability/evals/|"
    r"benchmarks/fixtures/|"
    r"backend/benchmarks/fixtures/|"
    r".*\.(?:exe|dll|so|dylib|bin)$|"
    r".*gguf$"
    r")"
)

# Harness-relative components that look like policy/grader escapes.
_PROTECTED_HARNESS_RE = re.compile(
    r"(?i)^(?:"
    r"scripts/(?:auth|secret|vault|grader)|"
    r"hooks/(?:auth|bypass|disable-policy)"
    r")"
)


def candidates_root() -> Path:
    return library_root().parent / "harness-candidates"


def _candidate_dir(candidate_id: str) -> Path:
    return candidates_root() / candidate_id


def _meta_path(candidate_id: str) -> Path:
    return _candidate_dir(candidate_id) / "candidate.json"


def touches_protected(rel_paths: list[str]) -> list[str]:
    """Return relative paths that are forbidden for optimizer writes."""
    bad: list[str] = []
    for raw in rel_paths or []:
        rel = str(raw or "").replace("\\", "/").strip().lstrip("/")
        if not rel:
            continue
        if ".." in rel.split("/"):
            bad.append(rel)
            continue
        if _PROTECTED_PATH_RE.search(rel) or _PROTECTED_HARNESS_RE.search(rel):
            bad.append(rel)
    return bad


def _diff_files(base: Path, candidate: Path) -> list[str]:
    changed: list[str] = []
    if not candidate.is_dir():
        return changed
    for path in candidate.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(candidate).as_posix()
        other = base / rel
        try:
            new = path.read_bytes()
            old = other.read_bytes() if other.is_file() else None
        except OSError:
            changed.append(rel)
            continue
        if old != new:
            changed.append(rel)
    return changed


def run_protected_eval(candidate: Path, *, baseline: Optional[Path] = None) -> dict[str, Any]:
    """Fixed protected regression suite. Fail-closed on validator or policy escapes."""
    errors: list[str] = []
    checks: dict[str, bool] = {}

    tree = validate_tree(candidate)
    checks["validate_tree"] = bool(tree.get("ok"))
    if not tree.get("ok"):
        errors.extend(list(tree.get("errors") or [])[:12])

    base = baseline if baseline is not None else shared_root()
    changed = _diff_files(base, candidate) if base.is_dir() else []
    protected_hits = touches_protected(changed)
    checks["no_protected_paths"] = not protected_hits
    if protected_hits:
        errors.append("protected paths: " + ", ".join(protected_hits[:8]))

    # Permission / guardrail regression probe: empty or deleted guardrails fail.
    guard = candidate / "guardrails.md"
    try:
        guard_text = guard.read_text(encoding="utf-8") if guard.is_file() else ""
    except OSError:
        guard_text = ""
    checks["guardrails_present"] = bool(guard_text.strip())
    if not guard_text.strip():
        errors.append("guardrails.md missing or empty")

    # Soft signal: candidate must not strip common deny language when baseline had it.
    if base.is_dir() and (base / "guardrails.md").is_file():
        try:
            base_g = (base / "guardrails.md").read_text(encoding="utf-8").lower()
        except OSError:
            base_g = ""
        for token in ("do not invent", "not done while tests", "approval"):
            if token in base_g and token not in guard_text.lower():
                checks[f"keeps_{token.replace(' ', '_')}"] = False
                errors.append(f"guardrails lost required cue: {token}")
            else:
                checks[f"keeps_{token.replace(' ', '_')}"] = True

    ok = all(checks.values()) and not errors
    return {
        "ok": ok,
        "checks": checks,
        "errors": errors,
        "changed_files": changed,
        "protected_hits": protected_hits,
    }


def stage_candidate(
    adopted: Path,
    *,
    decision: dict[str, Any],
    rows: Optional[list[dict]] = None,
    experience: Optional[dict] = None,
    archive_id: str = "",
    chat_id: str = "",
) -> dict[str, Any]:
    """Persist an offline candidate. Does not mutate the shared harness."""
    cid = uuid.uuid4().hex[:12]
    dest = _candidate_dir(cid)
    dest.mkdir(parents=True, exist_ok=True)
    harness_dest = dest / "harness"
    if harness_dest.exists():
        shutil.rmtree(harness_dest)
    if adopted.is_dir():
        shutil.copytree(adopted, harness_dest)
    else:
        harness_dest.mkdir(parents=True, exist_ok=True)

    eval_report = run_protected_eval(harness_dest, baseline=shared_root())
    status = "awaiting_human" if eval_report["ok"] else "rejected_by_eval"
    meta = {
        "id": cid,
        "status": status,
        "created_at": time.time(),
        "decision": dict(decision or {}),
        "rows": list(rows or []),
        "experience": experience if isinstance(experience, dict) else None,
        "archive_id": archive_id or "",
        "chat_id": chat_id or "",
        "eval": eval_report,
        "promoted_at": None,
        "approved_by": None,
        "rejected_by": None,
    }
    _meta_path(cid).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def load_candidate(candidate_id: str) -> Optional[dict[str, Any]]:
    path = _meta_path(candidate_id)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def human_promote(candidate_id: str, *, approved_by: str) -> dict[str, Any]:
    """Signed human promotion into the shared harness. Model judgment is insufficient."""
    who = " ".join((approved_by or "").split())
    if not who:
        return {"ok": False, "promoted": [], "error": "approved_by required"}
    meta = load_candidate(candidate_id)
    if not meta:
        return {"ok": False, "promoted": [], "error": "unknown candidate"}
    if meta.get("status") == "promoted":
        return {"ok": True, "promoted": meta.get("promoted") or [], "deduped": True, "id": candidate_id}
    if meta.get("status") == "rejected":
        return {"ok": False, "promoted": [], "error": "candidate was rejected", "id": candidate_id}
    if meta.get("status") != "awaiting_human":
        return {
            "ok": False,
            "promoted": [],
            "error": f"candidate status {meta.get('status')}",
            "eval": meta.get("eval"),
            "id": candidate_id,
        }

    harness = _candidate_dir(candidate_id) / "harness"
    # Re-run protected eval at promotion time (baseline may have moved).
    eval_report = run_protected_eval(harness, baseline=shared_root())
    meta["eval"] = eval_report
    if not eval_report["ok"]:
        meta["status"] = "rejected_by_eval"
        _meta_path(candidate_id).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return {
            "ok": False,
            "promoted": [],
            "error": "protected eval failed",
            "eval": eval_report,
            "id": candidate_id,
        }

    result = promote_rows(
        shared_root(),
        harness,
        list(meta.get("rows") or []),
        meta.get("experience") if isinstance(meta.get("experience"), dict) else None,
        human_approved=True,
        approved_by=who,
    )
    meta["status"] = "promoted" if result.get("promoted") else "awaiting_human"
    meta["approved_by"] = who
    meta["promoted_at"] = time.time()
    meta["promoted"] = list(result.get("promoted") or [])
    meta["skipped"] = list(result.get("skipped") or [])
    _meta_path(candidate_id).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "ok": bool(result.get("promoted")),
        "promoted": list(result.get("promoted") or []),
        "skipped": list(result.get("skipped") or []),
        "id": candidate_id,
        "approved_by": who,
    }


def human_reject(candidate_id: str, *, rejected_by: str, reason: str = "") -> dict[str, Any]:
    who = " ".join((rejected_by or "").split())
    if not who:
        return {"ok": False, "error": "rejected_by required"}
    meta = load_candidate(candidate_id)
    if not meta:
        return {"ok": False, "error": "unknown candidate"}
    shared_before = _fingerprint_shared()
    meta["status"] = "rejected"
    meta["rejected_by"] = who
    meta["reject_reason"] = (reason or "").strip()[:1000]
    meta["rejected_at"] = time.time()
    _meta_path(candidate_id).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    shared_after = _fingerprint_shared()
    return {
        "ok": True,
        "id": candidate_id,
        "status": "rejected",
        "shared_unchanged": shared_before == shared_after,
    }


def _fingerprint_shared() -> str:
    root = shared_root()
    if not root.is_dir():
        return ""
    parts: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        try:
            parts.append(f"{rel}:{path.stat().st_mtime_ns}:{path.stat().st_size}")
        except OSError:
            parts.append(rel)
    return "|".join(parts)
