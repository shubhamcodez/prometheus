"""Resource lease fencing for competing modalities (XMO-17).

Typed and scheduled tasks competing for the same tab/window must fence with a
single holder. Foundations only — not a full browser driver lock E2E.
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class LeaseDecision:
    allowed: bool
    code: str
    lease_id: str = ""
    holder: str = ""
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "code": self.code,
            "lease_id": self.lease_id,
            "holder": self.holder,
            "detail": self.detail,
        }


@dataclass
class _Lease:
    id: str
    resource_id: str
    holder: str
    fence_token: int
    expires_at: float
    meta: dict[str, Any] = field(default_factory=dict)


class ResourceLeaseStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_resource: dict[str, _Lease] = {}
        self._fence = 0

    def clear(self) -> None:
        with self._lock:
            self._by_resource.clear()
            self._fence = 0

    def acquire(
        self,
        *,
        resource_id: str,
        holder: str,
        ttl_sec: float = 60.0,
        now: Optional[float] = None,
        meta: Optional[dict[str, Any]] = None,
    ) -> LeaseDecision:
        rid = (resource_id or "").strip()
        hid = (holder or "").strip()
        if not rid or not hid:
            return LeaseDecision(False, "missing_resource_or_holder")
        clock = time.time() if now is None else float(now)
        with self._lock:
            cur = self._by_resource.get(rid)
            if cur is not None and clock <= float(cur.expires_at) and cur.holder != hid:
                return LeaseDecision(
                    False,
                    "lease_held",
                    lease_id=cur.id,
                    holder=cur.holder,
                    detail=f"resource {rid} held by {cur.holder}",
                )
            self._fence += 1
            lease = _Lease(
                id=str(uuid.uuid4()),
                resource_id=rid,
                holder=hid,
                fence_token=self._fence,
                expires_at=clock + max(1.0, float(ttl_sec or 60)),
                meta=dict(meta or {}),
            )
            self._by_resource[rid] = lease
            return LeaseDecision(True, "acquired", lease_id=lease.id, holder=hid)

    def release(self, *, resource_id: str, holder: str) -> LeaseDecision:
        rid = (resource_id or "").strip()
        hid = (holder or "").strip()
        with self._lock:
            cur = self._by_resource.get(rid)
            if cur is None:
                return LeaseDecision(True, "already_free", holder=hid)
            if cur.holder != hid:
                return LeaseDecision(
                    False,
                    "not_holder",
                    lease_id=cur.id,
                    holder=cur.holder,
                )
            self._by_resource.pop(rid, None)
            return LeaseDecision(True, "released", lease_id=cur.id, holder=hid)

    def check(
        self,
        *,
        resource_id: str,
        holder: str,
        now: Optional[float] = None,
    ) -> LeaseDecision:
        rid = (resource_id or "").strip()
        hid = (holder or "").strip()
        clock = time.time() if now is None else float(now)
        with self._lock:
            cur = self._by_resource.get(rid)
            if cur is None or clock > float(cur.expires_at):
                if cur is not None and clock > float(cur.expires_at):
                    self._by_resource.pop(rid, None)
                return LeaseDecision(False, "no_lease")
            if cur.holder != hid:
                return LeaseDecision(False, "lease_held", lease_id=cur.id, holder=cur.holder)
            return LeaseDecision(True, "holding", lease_id=cur.id, holder=hid)


_DEFAULT = ResourceLeaseStore()


def clear_leases() -> None:
    _DEFAULT.clear()


def default_store() -> ResourceLeaseStore:
    return _DEFAULT
