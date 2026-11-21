"""ArtifactService pipeline: open → inspect → propose → stage → validate → roundtrip.

P0 slice focuses on inspect/validate/roundtrip/security for each format.
Full transactional commit/export arrives with later PR-34 work.
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from artifacts.formats import get_adapter, supported_formats
from artifacts.security import sniff_format


@dataclass
class ArtifactSession:
    artifact_id: str
    path: str
    format: Optional[str] = None
    original_sha256: str = ""
    staged: Optional[bytes] = None
    inspection: dict[str, Any] = field(default_factory=dict)
    validation: dict[str, Any] = field(default_factory=dict)
    roundtrip: dict[str, Any] = field(default_factory=dict)
    proposed_edit: Optional[dict[str, Any]] = None
    errors: list[str] = field(default_factory=list)
    status: str = "opened"

    def as_dict(self) -> dict[str, Any]:
        return {
            "artifact_id": self.artifact_id,
            "path": self.path,
            "format": self.format,
            "original_sha256": self.original_sha256,
            "inspection": self.inspection,
            "validation": self.validation,
            "roundtrip": self.roundtrip,
            "proposed_edit": self.proposed_edit,
            "errors": list(self.errors),
            "status": self.status,
            "ok": not self.errors and self.status in {"validated", "roundtripped", "committed"},
        }


class ArtifactService:
    """Per-format artifact facade (F27)."""

    def open(self, path: str | Path) -> ArtifactSession:
        target = Path(path)
        data = target.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        sniffed = sniff_format(target, data)
        session = ArtifactSession(
            artifact_id=uuid.uuid4().hex[:16],
            path=str(target),
            format=sniffed.get("format"),
            original_sha256=digest,
            staged=data,
            status="opened",
        )
        if not sniffed.get("ok"):
            session.errors.extend(list(sniffed.get("errors") or ["sniff failed"]))
            session.status = "rejected"
        return session

    def inspect(self, session: ArtifactSession) -> ArtifactSession:
        if session.status == "rejected":
            return session
        adapter = get_adapter(session.format or "")
        if not adapter:
            session.errors.append(f"no adapter for format {session.format}")
            session.status = "rejected"
            return session
        report = adapter["inspect"](session.path, session.staged or b"")
        session.inspection = report
        if not report.get("ok"):
            session.errors.extend(list(report.get("errors") or ["inspect failed"]))
            session.status = "rejected"
        else:
            session.status = "inspected"
        return session

    def propose_edit(self, session: ArtifactSession, edit: dict[str, Any] | None = None) -> ArtifactSession:
        if session.status == "rejected":
            return session
        session.proposed_edit = dict(edit or {"op": "noop"})
        session.status = "proposed"
        return session

    def stage(self, session: ArtifactSession) -> ArtifactSession:
        if session.status == "rejected":
            return session
        # P0: staging keeps original bytes; structured edits land in later PR.
        if session.staged is None:
            session.errors.append("nothing staged")
            session.status = "rejected"
            return session
        session.status = "staged"
        return session

    def validate(self, session: ArtifactSession) -> ArtifactSession:
        if session.status == "rejected":
            return session
        adapter = get_adapter(session.format or "")
        if not adapter:
            session.errors.append(f"no adapter for format {session.format}")
            session.status = "rejected"
            return session
        report = adapter["validate"](session.path, session.staged or b"")
        session.validation = report
        if not report.get("ok"):
            session.errors.extend(list(report.get("errors") or ["validate failed"]))
            session.status = "rejected"
        else:
            session.status = "validated"
        return session

    def render_or_recalculate(self, session: ArtifactSession) -> ArtifactSession:
        """Roundtrip / semantic reopen stands in for render when soffice is absent."""
        return self.diff_roundtrip(session)

    def diff_roundtrip(self, session: ArtifactSession) -> ArtifactSession:
        if session.status == "rejected":
            return session
        adapter = get_adapter(session.format or "")
        if not adapter:
            session.errors.append(f"no adapter for format {session.format}")
            session.status = "rejected"
            return session
        report = adapter["roundtrip"](session.path, session.staged or b"")
        session.roundtrip = report
        if not report.get("ok"):
            session.errors.extend(list(report.get("errors") or ["roundtrip failed"]))
            session.status = "rejected"
        else:
            session.status = "roundtripped"
        return session

    def approve_commit(self, session: ArtifactSession) -> ArtifactSession:
        if session.status not in {"validated", "roundtripped"}:
            session.errors.append("commit requires validated/roundtripped session")
            return session
        session.status = "committed"
        return session

    def export_undo(self, session: ArtifactSession) -> dict[str, Any]:
        return {
            "artifact_id": session.artifact_id,
            "original_sha256": session.original_sha256,
            "status": session.status,
            "undo": "restore_original_bytes",
        }


def run_pipeline(path: str | Path, *, edit: dict[str, Any] | None = None) -> dict[str, Any]:
    """Convenience: open → inspect → propose → stage → validate → roundtrip."""
    svc = ArtifactService()
    session = svc.open(path)
    if session.status != "rejected":
        svc.inspect(session)
    if session.status != "rejected":
        svc.propose_edit(session, edit)
        svc.stage(session)
        svc.validate(session)
    if session.status != "rejected":
        svc.diff_roundtrip(session)
    result = session.as_dict()
    result["supported_formats"] = supported_formats()
    return result
