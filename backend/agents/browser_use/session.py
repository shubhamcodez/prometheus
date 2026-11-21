"""One disposable browser session: a fresh boundary, a policy, and an audit log.

The practice site and Playwright still own the page. This object owns the
session around them. It refuses metadata and private addresses, optional
off-list hosts, and a session that has run out of navigations, tabs, download
bytes, or time. The model key never enters this object. Pay, buy, and delete
stay refused in the action layer; a block is recorded here.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from urllib.parse import urlparse

from tools.web_research import _without_userinfo, host_resolves_public, public_web_url

from agents.lifecycles.browser_sandbox import (
    BrowserSandboxPhase,
    set_browser_sandbox_phase,
)

_METADATA_HOSTS = frozenset(
    {
        "169.254.169.254",
        "metadata.google.internal",
        "metadata.goog",
    }
)
_AUDIT_LIMIT = 40


@dataclass(frozen=True)
class SandboxPolicy:
    """Limits for one session. An empty host list allows any public host."""

    max_tabs: int = 4
    max_navigations: int = 24
    max_download_bytes: int = 8 * 1024 * 1024
    session_seconds: float = 180.0
    allow_hosts: tuple[str, ...] = ()
    practice_only: bool = False


def policy_for(session, goal: str = "") -> SandboxPolicy:
    """Practice goals stay on sandbox://. A live page gets the web policy."""
    if getattr(session, "practice_site", False):
        return SandboxPolicy(practice_only=True)
    text = (goal or "").lower()
    if "sandbox://" in text and "http://" not in text and "https://" not in text:
        return SandboxPolicy(practice_only=True)
    return SandboxPolicy()


def _host_key(host: str) -> str:
    name = (host or "").lower().rstrip(".")
    if name.startswith("www."):
        name = name[4:]
    return name


def _metadata_host(host: str) -> bool:
    name = (host or "").lower().rstrip(".")
    if name in _METADATA_HOSTS:
        return True
    return name.endswith(".metadata.google.internal")


def classify_navigation(url: str, policy: SandboxPolicy) -> tuple[str, str]:
    """Return ``(cleaned_url, reason)``. An empty reason means the address is allowed.

    The cleaned URL has no user name or password. ``reason`` is an audit kind:
    scheme, practice, metadata, private, or allowlist.
    """
    cleaned = _without_userinfo((url or "").strip())
    if not cleaned:
        return "", "scheme"
    low = cleaned.lower()
    if low.startswith("sandbox://"):
        if policy.practice_only:
            return cleaned, ""
        return "", "practice"
    if policy.practice_only:
        return "", "practice"
    if not (low.startswith("https://") or low.startswith("http://")):
        return "", "scheme"
    host = (urlparse(cleaned).hostname or "").lower().rstrip(".")
    if not host or _metadata_host(host):
        return "", "metadata" if host else "scheme"
    if not public_web_url(cleaned):
        return "", "private"
    allowed = {_host_key(item) for item in policy.allow_hosts if str(item).strip()}
    if allowed and _host_key(host) not in allowed:
        return "", "allowlist"
    if not host_resolves_public(cleaned):
        return "", "private"
    return cleaned, ""


class BrowserSandbox:
    """The session boundary around one practice site or one browser context."""

    def __init__(
        self,
        session,
        policy: SandboxPolicy | None = None,
        *,
        owns: bool = False,
        now=None,
    ) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.policy = policy or SandboxPolicy()
        self.audit: list[dict[str, str]] = []
        self._session = session
        self._owns = owns
        self._now = now or time.monotonic
        self._started = self._now()
        self._navigations = 0
        self._download_bytes = 0
        self._phase = BrowserSandboxPhase.CREATED

    @property
    def phase(self) -> BrowserSandboxPhase:
        return self._phase

    @classmethod
    def attach(
        cls,
        session,
        goal: str = "",
        *,
        policy: SandboxPolicy | None = None,
        owns: bool = False,
        now=None,
    ) -> BrowserSandbox:
        """Open a sandbox on ``session``, or return the one already open."""
        existing = getattr(session, "sandbox", None)
        if isinstance(existing, BrowserSandbox) and existing.phase != BrowserSandboxPhase.CLOSED:
            return existing
        box = cls(session, policy or policy_for(session, goal), owns=owns, now=now)
        session.sandbox = box
        box._phase = set_browser_sandbox_phase(box._phase, BrowserSandboxPhase.OPEN)
        box.note("open", box.id)
        return box

    def note(self, kind: str, detail: str = "") -> None:
        from tools.web_research import redact_url_secrets

        text = redact_url_secrets(str(detail or ""))[:240]
        self.audit.append({"kind": str(kind or "")[:40], "detail": text})
        del self.audit[:-_AUDIT_LIMIT]

    def expired(self) -> bool:
        limit = float(self.policy.session_seconds or 0)
        if limit <= 0:
            return False
        return (self._now() - self._started) >= limit

    def _open_for(self, detail: str) -> bool:
        if self._phase != BrowserSandboxPhase.OPEN:
            self.note("closed", detail)
            return False
        if self.expired():
            self.note("deadline", detail)
            return False
        return True

    def inspect(self, url: str) -> str | None:
        """Check a navigation without counting it. A refusal is audited."""
        if not self._open_for((url or "")[:200]):
            return None
        if self._navigations >= int(self.policy.max_navigations):
            self.note("navigations", (url or "")[:200])
            return None
        cleaned, reason = classify_navigation(url, self.policy)
        if reason:
            self.note(reason, (url or "")[:200])
            return None
        return cleaned

    def commit_navigation(self, url: str) -> str | None:
        """Count one navigation. The returned URL is safe to open."""
        cleaned = self.inspect(url)
        if cleaned is None:
            return None
        self._navigations += 1
        self.note("navigate", cleaned)
        return cleaned

    def commit_tab(self, open_tabs: int) -> bool:
        """True when another tab still fits in this session."""
        if not self._open_for(str(open_tabs)):
            return False
        try:
            opened = int(open_tabs)
        except (TypeError, ValueError):
            opened = self.policy.max_tabs
        if opened >= int(self.policy.max_tabs):
            self.note("tabs", str(opened))
            return False
        return True

    def commit_download(self, size: int) -> bool:
        """True when this download still fits in the byte budget."""
        if not self._open_for(str(size)):
            return False
        try:
            nbytes = int(size)
        except (TypeError, ValueError):
            nbytes = -1
        if nbytes < 0:
            self.note("download", "unreadable")
            return False
        if self._download_bytes + nbytes > int(self.policy.max_download_bytes):
            self.note("download", str(nbytes))
            return False
        self._download_bytes += nbytes
        self.note("downloaded", str(nbytes))
        return True

    def reject_landed(self, url: str) -> str:
        """Audit a redirect that landed somewhere this session cannot keep.

        An empty string means the landed address is still allowed. This does
        not spend a navigation; the request that caused the redirect already did.
        """
        cleaned, reason = classify_navigation(url, self.policy)
        if reason:
            self.note(reason, (url or cleaned or "")[:200])
            return reason
        return ""

    def close(self) -> None:
        """Close the session once. A second call does nothing."""
        if self._phase == BrowserSandboxPhase.CLOSED:
            return
        self._phase = set_browser_sandbox_phase(self._phase, BrowserSandboxPhase.CLOSED)
        self.note("close", self.id)
        if not self._owns:
            return
        closer = getattr(self._session, "close", None)
        if closer is None:
            return
        try:
            closer()
        except Exception:
            return
