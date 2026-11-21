"""Product coding → preview → browser wire foundations (V4-CM-01 / XMO-01/02).

In-slice only: binds a coding candidate to an approved sandbox preview origin,
drives an in-process preview browser fixture (no Playwright), and grades with
independent state. Does **not** claim S3 Go, installer Chromium, live Google,
or desktop VM E2E.
"""
from __future__ import annotations

import hashlib
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import urlparse

from cross_modal.leases import ResourceLeaseStore
from cross_modal.preview import (
    PreviewBind,
    PreviewVerdict,
    bind_preview,
    grade_preview_against_revision,
    revision_digest,
)

_PREVIEW_TAG_RE = re.compile(
    r"^PROMETHEUS_PREVIEW_(HTML|SVG|MERMAID):\s*(.*)\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_FENCE_RE = re.compile(
    r"```(?:html|svg|mermaid|preview|prometheus-preview)\s*\n(.*?)```",
    re.IGNORECASE | re.DOTALL,
)
_OK_MARKERS = (
    'data-prometheus-preview="ok"',
    "data-prometheus-preview='ok'",
    'data-preview-ok="true"',
    "data-preview-ok='true'",
    "prometheus-preview-ok",
)

_lock = threading.RLock()
_HANDOFFS: dict[str, "CodingPreviewHandoff"] = {}
_LEASES = ResourceLeaseStore()


@dataclass(frozen=True)
class CodingPreviewHandoff:
    """Durable-in-process handoff from a coding step to a preview browser step."""

    task_id: str
    run_id: str
    candidate: dict[str, Any]
    revision: str
    origin: str
    markup: str
    allow_hosts: tuple[str, ...] = ()
    published_at: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "run_id": self.run_id,
            "candidate": dict(self.candidate),
            "revision": self.revision,
            "origin": self.origin,
            "markup": self.markup,
            "allow_hosts": list(self.allow_hosts),
            "published_at": self.published_at,
            "meta": dict(self.meta),
        }


@dataclass
class ProductWireResult:
    ok: bool
    code: str
    task_id: str = ""
    revision: str = ""
    origin: str = ""
    bind: Optional[PreviewBind] = None
    verdict: Optional[PreviewVerdict] = None
    independent_state: dict[str, Any] = field(default_factory=dict)
    detail: str = ""
    lease_resource: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "code": self.code,
            "task_id": self.task_id,
            "revision": self.revision,
            "origin": self.origin,
            "bind": self.bind.as_dict() if self.bind is not None else None,
            "verdict": self.verdict.as_dict() if self.verdict is not None else None,
            "independent_state": dict(self.independent_state),
            "detail": self.detail,
            "lease_resource": self.lease_resource,
        }


def clear_preview_handoffs() -> None:
    with _lock:
        _HANDOFFS.clear()
    _LEASES.clear()


def extract_preview_markup(*, stdout: str = "", files: Optional[dict[str, str]] = None) -> str:
    """Pull HTML/SVG/Mermaid preview payload from coding stdout or candidate files."""
    text = stdout or ""
    for match in _PREVIEW_TAG_RE.finditer(text):
        payload = (match.group(2) or "").strip()
        if not payload:
            continue
        try:
            import base64

            decoded = base64.b64decode(payload).decode("utf-8", errors="replace")
            if "<" in decoded:
                payload = decoded
        except Exception:
            pass
        if payload:
            return payload
    fence = _FENCE_RE.search(text)
    if fence:
        body = (fence.group(1) or "").strip()
        if body:
            return body
    for name, body in (files or {}).items():
        low = str(name or "").lower()
        if low.endswith((".html", ".htm", ".svg")) and str(body or "").strip():
            return str(body).strip()
        if low in {"index.html", "preview.html", "preview.svg"} and str(body or "").strip():
            return str(body).strip()
    return ""


def candidate_from_coding_output(
    *,
    stdout: str = "",
    files: Optional[dict[str, Any]] = None,
    patch: str = "",
    build: str = "",
    tool_used: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Content-addressed coding candidate for preview bind (XMO-02)."""
    tool = dict(tool_used or {})
    markup = extract_preview_markup(stdout=stdout, files={k: str(v) for k, v in (files or {}).items()})
    if not markup and isinstance(tool.get("preview_markup"), str):
        markup = tool["preview_markup"]
    file_map = {str(k): str(v) for k, v in (files or {}).items()} if files else {}
    if not file_map and isinstance(tool.get("files"), dict):
        file_map = {str(k): str(v) for k, v in tool["files"].items()}
    patch_text = (patch or tool.get("patch") or "").strip()
    build_id = (build or tool.get("build") or tool.get("verification") or "").strip()
    candidate: dict[str, Any] = {}
    if file_map:
        candidate["files"] = file_map
    if markup:
        candidate["preview_markup"] = markup
    if patch_text:
        candidate["patch"] = patch_text
    if build_id:
        candidate["build"] = build_id
    if not candidate:
        # Fall back to stable tool fingerprint so empty runs still bind deterministically.
        candidate["tool"] = {
            "name": tool.get("name") or "coding",
            "input": str(tool.get("input") or "")[:500],
            "result": str(tool.get("result") or "")[:500],
        }
    return candidate


def markup_signals_preview_ok(markup: str) -> bool:
    low = (markup or "").lower()
    if not low.strip():
        return False
    for marker in _OK_MARKERS:
        if marker in low:
            return True
    # Non-empty structural preview without an explicit fail marker counts as loaded.
    if "data-prometheus-preview=\"fail\"" in low or "data-preview-ok=\"false\"" in low:
        return False
    return bool(re.search(r"<(?:html|body|svg|h1|main|div)\b", low))


class CodingPreviewSession:
    """In-process preview browser fixture bound to a coding revision (sandbox only)."""

    practice_site = True

    def __init__(self, bind: PreviewBind, markup: str) -> None:
        self.bind = bind
        self.markup = markup or ""
        self.page = "preview"
        self.version = 1
        self.task_id = bind.task_id
        self.revision = bind.revision
        self.origin = bind.origin
        self._opened = False
        self._refuse_note = ""

    def open(self) -> str:
        self._opened = True
        self.version += 1
        return f"Opened {self.origin} (task_id={self.task_id})"

    def goto(self, url: str) -> str:
        raw = (url or "").strip()
        low = raw.lower()
        if not low:
            return "Missing URL"
        if low.startswith("sandbox://"):
            host = low.split("://", 1)[1].split("/", 1)[0]
            allowed = {"preview", (urlparse(self.bind.origin).path or "preview").strip("/")}
            # sandbox://preview and the bound origin's sandbox host are the only practice targets.
            bound_host = ""
            if self.bind.origin.lower().startswith("sandbox://"):
                bound_host = self.bind.origin.lower().split("://", 1)[1].split("/", 1)[0]
            if host not in allowed and host != bound_host:
                self._refuse_note = f"origin_refused:{host}"
                return f"Refusing sandbox host outside preview bind: {host}"
            self.page = host or "preview"
            self.origin = f"sandbox://{self.page}"
            self._opened = True
            self.version += 1
            return f"Opened {self.origin}"
        # http(s) only when host is on the bind allow-list.
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower()
        if parsed.scheme.lower() in {"http", "https"} and host and host in self.bind.allow_hosts:
            self.origin = raw
            self.page = "preview"
            self._opened = True
            self.version += 1
            return f"Opened {raw}"
        self._refuse_note = f"origin_refused:{host or raw}"
        return f"Refusing unapproved origin: {raw}"

    def get_independent_state(self) -> dict[str, Any]:
        ok = bool(self._opened) and markup_signals_preview_ok(self.markup) and not self._refuse_note
        return {
            "preview_ok": ok,
            "task_id": self.task_id,
            "revision": self.revision,
            "origin": self.origin,
            "page": self.page,
            "opened": self._opened,
            "refuse": self._refuse_note,
            "markup_digest": hashlib.sha256(self.markup.encode("utf-8")).hexdigest()[:16],
            "version": self.version,
        }


def publish_preview_handoff(handoff: CodingPreviewHandoff) -> None:
    key = (handoff.run_id or handoff.task_id or "").strip()
    if not key:
        return
    with _lock:
        _HANDOFFS[key] = handoff


def peek_preview_handoff(run_id: str) -> Optional[CodingPreviewHandoff]:
    key = (run_id or "").strip()
    if not key:
        return None
    with _lock:
        return _HANDOFFS.get(key)


def take_preview_handoff(run_id: str) -> Optional[CodingPreviewHandoff]:
    key = (run_id or "").strip()
    if not key:
        return None
    with _lock:
        return _HANDOFFS.pop(key, None)


def attach_preview_candidate_to_tool(
    tool_used: Optional[dict[str, Any]],
    *,
    task_id: str,
    run_id: str = "",
    stdout: str = "",
    files: Optional[dict[str, Any]] = None,
    patch: str = "",
    origin: str = "sandbox://preview",
    allow_hosts: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Stamp coding tool_used with cross-modal preview candidate + publish handoff."""
    out = dict(tool_used or {})
    tid = (task_id or run_id or "").strip() or "coding"
    rid = (run_id or tid).strip()
    candidate = candidate_from_coding_output(
        stdout=stdout,
        files=files,
        patch=patch,
        tool_used=out,
    )
    markup = str(candidate.get("preview_markup") or extract_preview_markup(stdout=stdout, files=files))
    if not markup and not candidate.get("files") and not candidate.get("patch"):
        # No preview surface — leave tool unchanged aside from explicit empty stamp skip.
        return out
    rev = revision_digest(candidate)
    hosts = tuple(h.strip().lower() for h in (allow_hosts or []) if str(h).strip())
    out["cross_modal"] = {
        "task_id": tid,
        "run_id": rid,
        "revision": rev,
        "origin": origin,
        "preview_markup": markup[:8000],
        "candidate": candidate,
        "allow_hosts": list(hosts),
    }
    if markup:
        out["preview_markup"] = markup[:8000]
    publish_preview_handoff(
        CodingPreviewHandoff(
            task_id=tid,
            run_id=rid,
            candidate=candidate,
            revision=rev,
            origin=origin,
            markup=markup,
            allow_hosts=hosts,
            published_at=time.time(),
            meta={"source": "coding_agent"},
        )
    )
    return out


def wants_preview_browser_verify(goal: str) -> bool:
    low = (goal or "").lower()
    if "preview" not in low:
        return False
    return any(
        cue in low
        for cue in (
            "browser",
            "verify",
            "verification",
            "preview browser",
            "ui preview",
            "sandbox://preview",
        )
    )


def start_coding_preview_browser(
    *,
    task_id: str,
    candidate: Any,
    markup: str = "",
    origin: str = "sandbox://preview",
    allow_hosts: Optional[list[str]] = None,
) -> tuple[Optional[PreviewBind], Optional[CodingPreviewSession], Optional[PreviewVerdict]]:
    """V4-CM-01: bind revision and open approved sandbox preview only."""
    bound = bind_preview(
        task_id=task_id,
        candidate=candidate,
        origin=origin,
        allow_hosts=allow_hosts,
    )
    if isinstance(bound, PreviewVerdict):
        return None, None, bound
    session = CodingPreviewSession(bound, markup or str((candidate or {}).get("preview_markup") or ""))
    session.open()
    return bound, session, None


def verify_coding_preview_session(
    *,
    bind: PreviewBind,
    candidate: Any,
    session: CodingPreviewSession,
    agent_trace: str = "",
    expected: Optional[dict[str, Any]] = None,
) -> PreviewVerdict:
    state = session.get_independent_state()
    # Task id must survive the wire (V4-CM-01).
    if str(state.get("task_id") or "") != bind.task_id:
        return PreviewVerdict(
            False,
            "task_id_not_preserved",
            revision=bind.revision,
            evidence={"state": state, "bound_task_id": bind.task_id},
            detail="Preview session lost the coding task id",
        )
    return grade_preview_against_revision(
        bind=bind,
        candidate=candidate,
        independent_state=state,
        expected=expected,
        agent_trace=agent_trace,
    )


def run_coding_to_preview_browser(
    *,
    task_id: str,
    stdout: str = "",
    files: Optional[dict[str, Any]] = None,
    patch: str = "",
    tool_used: Optional[dict[str, Any]] = None,
    origin: str = "sandbox://preview",
    allow_hosts: Optional[list[str]] = None,
    agent_trace: str = "",
    expected: Optional[dict[str, Any]] = None,
    run_id: str = "",
    acquire_lease: bool = True,
) -> ProductWireResult:
    """Full product foundation fixture: coding output → bind → sandbox preview → grade."""
    tid = (task_id or "").strip()
    if not tid:
        return ProductWireResult(False, "missing_task_id", detail="task_id required")
    candidate = candidate_from_coding_output(
        stdout=stdout,
        files=files,
        patch=patch,
        tool_used=tool_used,
    )
    markup = str(candidate.get("preview_markup") or "")
    lease_resource = f"tab:preview:{tid}"
    if acquire_lease:
        decision = _LEASES.acquire(resource_id=lease_resource, holder=f"typed:{run_id or tid}")
        if not decision.allowed:
            return ProductWireResult(
                False,
                decision.code or "lease_held",
                task_id=tid,
                detail="Preview tab lease held by another modality",
                lease_resource=lease_resource,
            )
    try:
        bind, session, denied = start_coding_preview_browser(
            task_id=tid,
            candidate=candidate,
            markup=markup,
            origin=origin,
            allow_hosts=allow_hosts,
        )
        if denied is not None:
            return ProductWireResult(
                False,
                denied.code,
                task_id=tid,
                revision=denied.revision,
                origin=origin,
                verdict=denied,
                detail=denied.detail,
                lease_resource=lease_resource,
            )
        assert bind is not None and session is not None
        verdict = verify_coding_preview_session(
            bind=bind,
            candidate=candidate,
            session=session,
            agent_trace=agent_trace,
            expected=expected,
        )
        state = session.get_independent_state()
        return ProductWireResult(
            bool(verdict.ok),
            verdict.code,
            task_id=tid,
            revision=bind.revision,
            origin=bind.origin,
            bind=bind,
            verdict=verdict,
            independent_state=state,
            detail=verdict.detail,
            lease_resource=lease_resource,
        )
    finally:
        if acquire_lease:
            _LEASES.release(resource_id=lease_resource, holder=f"typed:{run_id or tid}")


def run_preview_from_handoff(
    handoff: CodingPreviewHandoff,
    *,
    agent_trace: str = "",
    expected: Optional[dict[str, Any]] = None,
) -> ProductWireResult:
    """Consume a published coding handoff through the product preview wire."""
    return run_coding_to_preview_browser(
        task_id=handoff.task_id,
        tool_used={
            "preview_markup": handoff.markup,
            "files": handoff.candidate.get("files"),
            "patch": handoff.candidate.get("patch"),
            "build": handoff.candidate.get("build"),
            "cross_modal": handoff.as_dict(),
        },
        files=handoff.candidate.get("files") if isinstance(handoff.candidate.get("files"), dict) else None,
        patch=str(handoff.candidate.get("patch") or ""),
        origin=handoff.origin,
        allow_hosts=list(handoff.allow_hosts),
        agent_trace=agent_trace,
        expected=expected,
        run_id=handoff.run_id,
    )
