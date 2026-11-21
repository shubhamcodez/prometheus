"""F24 OS process/network sandbox foundations (browser adjacency).

Master Spec F24 asks for egress policy at the **process/network layer** plus the
tool gateway. Route/MCP/CONNECT pin already cover the gateway. This module adds
the in-repo Windows foundations:

* **Process jail** — Job Object with ``KILL_ON_JOB_CLOSE`` around a PID tree
  (browser Chromium after Playwright launch, or any probe child). Wave40 also
  expands to descendants before assign.
* **Network adjacency** — Windows Firewall outbound block for a program path,
  allowing only loopback so the CONNECT pin proxy remains reachable. Arming
  typically needs elevation; without it the jail stays ``unarmed``.
* **Always-on elevated firewall (Wave47)** — when the process token is elevated,
  product launch **requires** the firewall jail (fail-closed if arm fails).
  Non-elevated hosts keep best-effort unless ``PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK=1``
  / ``PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON=1``; those flags fail closed and point
  at ``scripts/arm-f24-elevated-firewall.ps1``.
* **AppContainer browser adjacency (synthetic)** — a dedicated
  ``Prometheus.BrowserOsProbe`` profile launches a non-Chromium child with
  zero network capabilities; outbound TCP must fail.
* **Product Chromium-in-AppContainer hard stop (Wave41)** — CreateProcess of
  real ``chrome.exe`` inside the same AppContainer + Job succeeds and
  ``TokenIsAppContainer`` is true, but Chromium fatals on crashpad
  ``CreateNamedPipe`` (ACCESS_DENIED); CDP never listens. Product Playwright
  launch therefore stays outside AppContainer. Caps (internetClient /
  privateNetworkClientServer) do not clear the stop without elevation /
  LPAC exemptions.
* **Fail-closed** — ``PROMETHEUS_BROWSER_REQUIRE_OS_JOB=1`` /
  ``PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK=1`` /
  ``PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON=1`` refuse to continue when the
  matching layer cannot be armed.

Honesty bounds (still Partial overall):

* Product Chromium-inside-AppContainer is a **documented hard stop** (not Go).
* Landlock (Linux) / Seatbelt (macOS) are **not** Done — Windows maps those
  Spec rows to Job Object + AppContainer adjacency + firewall (see
  ``platform_guarantees``). Do not claim Linux/macOS OS-jail Done.
* Public hostile DNS deny **synthetic** is Wave42 (``hostile_dns_synthetic``);
  not real internet hostile DNS / Chromium system-resolver hijack.
* Not Authenticode or clean-VM proof.
* Firewall arm without elevation is not claimed as product default.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_JOB_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_PROCESS_TERMINATE = 0x0001
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_QUERY_LIMITED = 0x1000
_PROCESS_QUERY_INFORMATION = 0x0400
_TOKEN_QUERY = 0x0008
_TOKEN_ELEVATION = 20
_TOKEN_IS_APPCONTAINER = 29
_TH32CS_SNAPPROCESS = 0x00000002
_ERROR_ACCESS_DENIED = 5
_ERROR_INVALID_PARAMETER = 87
_CREATE_SUSPENDED = 0x00000004
_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_CREATE_NO_WINDOW = 0x08000000
_PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x20009

_REQUIRE_OS_JOB = "PROMETHEUS_BROWSER_REQUIRE_OS_JOB"
_REQUIRE_OS_NETWORK = "PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK"
_ALWAYS_ON_OS_NETWORK = "PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON"
_FIREWALL_RULE_PREFIX = "PrometheusF24BrowserEgress"
_BROWSER_AC_NAME = "Prometheus.BrowserOsProbe"
_ARM_SCRIPT_HINT = "scripts/arm-f24-elevated-firewall.ps1"
_browser_ac_sid: ctypes.c_void_p | None = None


def require_os_job() -> bool:
    return (os.environ.get(_REQUIRE_OS_JOB) or "").strip().lower() in {"1", "true", "yes", "on"}


def require_os_network() -> bool:
    return (os.environ.get(_REQUIRE_OS_NETWORK) or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def always_on_os_network() -> bool:
    """Explicit always-on network-jail flag (fail-closed when unarmed)."""
    return (os.environ.get(_ALWAYS_ON_OS_NETWORK) or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


class _TokenElevation(ctypes.Structure):
    _fields_ = [("TokenIsElevated", wintypes.DWORD)]


def is_process_elevated() -> bool:
    """Return True when the current process token is elevated (admin)."""
    if sys.platform != "win32":
        return False
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    token = wintypes.HANDLE()
    advapi.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi.OpenProcessToken.restype = wintypes.BOOL
    if not advapi.OpenProcessToken(k32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
        return False
    try:
        elev = _TokenElevation()
        needed = wintypes.DWORD(0)
        advapi.GetTokenInformation.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        advapi.GetTokenInformation.restype = wintypes.BOOL
        ok = bool(
            advapi.GetTokenInformation(
                token,
                _TOKEN_ELEVATION,
                ctypes.byref(elev),
                ctypes.sizeof(elev),
                ctypes.byref(needed),
            )
        )
        return bool(ok and elev.TokenIsElevated)
    finally:
        try:
            k32.CloseHandle(token)
        except Exception:
            pass


def network_jail_required(*, elevated: bool | None = None) -> bool:
    """True when product launch must arm the firewall or fail closed.

    Paths:
    * ``PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK=1``
    * ``PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON=1``
    * elevated process → always-on elevated firewall (Wave47 product path)
    """
    if require_os_network() or always_on_os_network():
        return True
    elev = is_process_elevated() if elevated is None else bool(elevated)
    return bool(elev)


def elevated_firewall_fail_closed_message(*, detail: str = "", needs_elevation: bool = False) -> str:
    """Clear fail-closed text for REQUIRE / ALWAYS_ON / elevated path."""
    bits = [
        "F24 elevated firewall required but unarmed",
    ]
    if detail:
        bits.append(detail[:300])
    if needs_elevation or not is_process_elevated():
        bits.append(
            f"elevation required — run {_ARM_SCRIPT_HINT} (one-shot elevated arm) "
            f"or relaunch elevated with {_REQUIRE_OS_NETWORK}=1 / {_ALWAYS_ON_OS_NETWORK}=1"
        )
    return ": ".join(bits) if len(bits) > 1 else bits[0]


def _repo_root_for_guarantees() -> Path:
    return Path(__file__).resolve().parents[3]


def _landlock_linux_proved() -> bool:
    """True only when Wave48 Landlock prove left an ok marker / evidence."""
    root = _repo_root_for_guarantees()
    marker = root / "tools" / "landlock-prove-ok.marker"
    if marker.is_file() and marker.read_text(encoding="utf-8", errors="replace").strip():
        return True
    evidence = root / "docs" / "release" / "wave48-f24-landlock-prove.json"
    if not evidence.is_file():
        return False
    try:
        payload = json.loads(evidence.read_text(encoding="utf-8"))
    except Exception:
        return False
    return bool(payload.get("proved") or payload.get("landlock_linux_done"))


def _seatbelt_macos_proved() -> bool:
    """True only when Wave48 Seatbelt prove evidence says Done on Darwin."""
    if sys.platform != "darwin":
        return False
    evidence = _repo_root_for_guarantees() / "docs" / "release" / "wave48-f24-seatbelt-prove.json"
    if not evidence.is_file():
        return False
    try:
        payload = json.loads(evidence.read_text(encoding="utf-8"))
    except Exception:
        return False
    return bool(payload.get("seatbelt_macos_done") or payload.get("proved"))


def platform_guarantees() -> dict[str, Any]:
    """Explicit per-platform guarantees and fallback (Spec §4.3 / §19 table).

    On Windows, Spec Landlock / Seatbelt rows map to in-tree primitives — they
    are **not** claims that Linux Landlock or macOS Seatbelt are Done unless
    Wave48 prove markers/evidence say so.
    """
    landlock_done = _landlock_linux_proved()
    seatbelt_done = _seatbelt_macos_proved()
    if sys.platform == "win32":
        elevated = is_process_elevated()
        return {
            "platform": "win32",
            "process_jail": "job_object_kill_on_close_plus_descendant_assign",
            "network_jail": "windows_firewall_outbound_block_loopback_only",
            "network_jail_requires_elevation": True,
            "always_on_elevated_firewall": True,
            "always_on_elevated_firewall_active": elevated,
            "process_elevated": elevated,
            "appcontainer_for_chromium": False,
            "appcontainer_browser_adjacency": "synthetic_probe",
            "appcontainer_chromium_product": "hard_stop_crashpad_named_pipe",
            "appcontainer_profile": _BROWSER_AC_NAME,
            "landlock_linux_done": landlock_done,
            "seatbelt_macos_done": False,
            "landlock_prove_tools": [
                "tools/landlock_prove.c",
                "tools/landlock_prove.sh",
            ],
            "seatbelt_prove_tools": [
                "tools/seatbelt_prove.sh",
            ],
            "landlock_equivalent": "job_object_kill_on_close_plus_descendant_assign",
            "seatbelt_equivalent": (
                "job_object_plus_appcontainer_adjacency_plus_firewall_loopback_only"
            ),
            "windows_primitives": [
                "job_object_kill_on_close",
                "descendant_assign",
                "windows_firewall_loopback_only",
                "appcontainer_browser_adjacency_synthetic",
            ],
            "arm_script": _ARM_SCRIPT_HINT,
            "supported": True,
            "fallback": "fail_closed_when_require_flags_or_elevated",
            "note": (
                "Job Object is the process-tree boundary (root + descendants) — "
                "Windows Landlock-row equivalent (not Linux Landlock). "
                "Firewall loopback-only + AppContainer adjacency are the "
                "Seatbelt-row equivalents (not macOS Seatbelt). "
                "Elevated product launch always-on-requires the firewall jail "
                f"(Wave47/48); non-elevated uses {_ARM_SCRIPT_HINT} or "
                f"{_REQUIRE_OS_NETWORK}/{_ALWAYS_ON_OS_NETWORK}. "
                "AppContainer browser adjacency is a synthetic probe profile "
                f"({_BROWSER_AC_NAME}). Product Chromium-in-AppContainer is a "
                "hard stop: CreateProcess+Job+TokenIsAppContainer succeed, but "
                "crashpad CreateNamedPipe ACCESS_DENIED leaves CDP dead "
                "(Wave41 evidence). "
                f"landlock_linux_done={landlock_done} only after tools/landlock_prove "
                "succeeds (WSL/Linux); seatbelt_macos_done stays false on Windows."
            ),
        }
    if sys.platform == "darwin":
        return {
            "platform": "darwin",
            "process_jail": "seatbelt_sandbox_exec" if seatbelt_done else "unsupported",
            "network_jail": "seatbelt_loopback_profile" if seatbelt_done else "unsupported",
            "landlock_linux_done": False,
            "seatbelt_macos_done": seatbelt_done,
            "seatbelt_equivalent": "sandbox_exec_profile" if seatbelt_done else "unsupported",
            "seatbelt_prove_tools": ["tools/seatbelt_prove.sh"],
            "supported": bool(seatbelt_done),
            "fallback": "fail_closed_when_require_flags_set",
            "note": (
                "Seatbelt prove via tools/seatbelt_prove.sh "
                f"(done={seatbelt_done}); do not invent Done without evidence."
            ),
        }
    # Linux / other Unix
    return {
        "platform": sys.platform,
        "process_jail": "landlock_abi_v1" if landlock_done else "unsupported",
        "network_jail": "unsupported",
        "landlock_linux_done": landlock_done,
        "seatbelt_macos_done": False,
        "landlock_equivalent": "landlock_abi_v1" if landlock_done else "unsupported",
        "landlock_prove_tools": [
            "tools/landlock_prove.c",
            "tools/landlock_prove.sh",
        ],
        "supported": bool(landlock_done),
        "fallback": "fail_closed_when_require_flags_set",
        "note": (
            "Landlock prove via tools/landlock_prove "
            f"(done={landlock_done}); Seatbelt is macOS-only residual."
        ),
    }


@dataclass
class JobJail:
    """Open Job Object handle. Closing it kills assigned processes."""

    handle: int
    pids: list[int] = field(default_factory=list)
    detail: str = ""

    @property
    def armed(self) -> bool:
        return bool(self.handle) and bool(self.pids)


@dataclass
class FirewallJail:
    """Named Windows Firewall rule set for one executable."""

    rule_name: str
    exe_path: str
    armed: bool
    detail: str = ""
    needs_elevation: bool = False


class _IoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class _BasicLimit(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _ExtendedLimit(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimit),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def _kernel32():
    if sys.platform != "win32":
        return None
    return ctypes.WinDLL("kernel32", use_last_error=True)


def open_kill_job() -> int | None:
    """Create a Job Object that kills members when the handle closes."""
    k32 = _kernel32()
    if k32 is None:
        return None
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    k32.SetInformationJobObject.restype = wintypes.BOOL
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = _ExtendedLimit()
    info.BasicLimitInformation.LimitFlags = _JOB_LIMIT_KILL_ON_JOB_CLOSE
    ok = bool(
        k32.SetInformationJobObject(
            job,
            _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
    )
    if not ok:
        try:
            k32.CloseHandle(job)
        except Exception:
            pass
        return None
    return int(job)


def assign_pid_to_job(job: int, pid: int) -> tuple[bool, str]:
    """Assign an existing process to ``job``. Returns (ok, detail)."""
    k32 = _kernel32()
    if k32 is None:
        return False, "not win32"
    if not job or not pid:
        return False, "missing job or pid"
    access = _PROCESS_TERMINATE | _PROCESS_SET_QUOTA | _PROCESS_QUERY_LIMITED
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.AssignProcessToJobObject.restype = wintypes.BOOL
    handle = k32.OpenProcess(access, False, int(pid))
    if not handle:
        err = ctypes.get_last_error()
        return False, f"OpenProcess failed winerror={err}"
    try:
        ok = bool(k32.AssignProcessToJobObject(wintypes.HANDLE(job), handle))
        if ok:
            return True, "assigned"
        err = ctypes.get_last_error()
        if err in {_ERROR_ACCESS_DENIED, _ERROR_INVALID_PARAMETER}:
            return False, f"AssignProcessToJobObject refused winerror={err} (nested job / access)"
        return False, f"AssignProcessToJobObject failed winerror={err}"
    finally:
        try:
            k32.CloseHandle(handle)
        except Exception:
            pass


def close_job(job: int | None) -> None:
    k32 = _kernel32()
    if not job or k32 is None:
        return
    try:
        k32.CloseHandle(wintypes.HANDLE(int(job)))
    except Exception:
        pass


def enumerate_processes() -> list[tuple[int, int, str]]:
    """Return ``(pid, parent_pid, exe_name)`` rows via Toolhelp32."""
    k32 = _kernel32()
    if k32 is None:
        return []
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    k32.Process32FirstW.restype = wintypes.BOOL
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    k32.Process32NextW.restype = wintypes.BOOL
    snap = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap:
        return []
    rows: list[tuple[int, int, str]] = []
    entry = _ProcessEntry()
    entry.dwSize = ctypes.sizeof(_ProcessEntry)
    try:
        if not k32.Process32FirstW(snap, ctypes.byref(entry)):
            return []
        while True:
            rows.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID), str(entry.szExeFile)))
            if not k32.Process32NextW(snap, ctypes.byref(entry)):
                break
    finally:
        try:
            k32.CloseHandle(snap)
        except Exception:
            pass
    return rows


def descendant_pids(root_pid: int) -> list[int]:
    """BFS descendants of ``root_pid`` (does not include root)."""
    rows = enumerate_processes()
    children: dict[int, list[int]] = {}
    for pid, parent, _name in rows:
        children.setdefault(parent, []).append(pid)
    out: list[int] = []
    pending = list(children.get(int(root_pid), []))
    seen = set(pending)
    while pending:
        pid = pending.pop()
        out.append(pid)
        for child in children.get(pid, []):
            if child not in seen:
                seen.add(child)
                pending.append(child)
    return out


def browser_like_pids(*, exe_names: frozenset[str] | None = None) -> list[int]:
    """PIDs whose image name looks like Chromium / Edge / chrome-headless-shell."""
    names = exe_names or frozenset(
        {
            "chrome.exe",
            "chromium.exe",
            "msedge.exe",
            "chrome-headless-shell.exe",
        }
    )
    lower = {n.lower() for n in names}
    return [pid for pid, _parent, name in enumerate_processes() if name.lower() in lower]


def expand_pids_with_descendants(pids: list[int]) -> list[int]:
    """Deduped ``pids`` plus Toolhelp descendants (Wave40 process-jail deepen)."""
    seen: set[int] = set()
    out: list[int] = []
    for pid in pids:
        root = int(pid)
        if root <= 0 or root in seen:
            continue
        seen.add(root)
        out.append(root)
        for child in descendant_pids(root):
            if child not in seen:
                seen.add(child)
                out.append(child)
    return out


def attach_job_to_pids(pids: list[int], *, include_descendants: bool = True) -> JobJail:
    """Create a kill-on-close job and assign each PID that accepts membership.

    When ``include_descendants`` is true (default), Toolhelp children of each
    root are also attempted so a browser process tree stays in the jail.
    """
    if sys.platform != "win32":
        return JobJail(handle=0, pids=[], detail="not win32")
    targets = expand_pids_with_descendants(pids) if include_descendants else [int(p) for p in pids if int(p) > 0]
    job = open_kill_job()
    if not job:
        return JobJail(handle=0, pids=[], detail="CreateJobObjectW failed")
    assigned: list[int] = []
    notes: list[str] = []
    for pid in targets:
        ok, detail = assign_pid_to_job(job, int(pid))
        if ok:
            assigned.append(int(pid))
        else:
            notes.append(f"{pid}:{detail}")
    if not assigned:
        close_job(job)
        return JobJail(handle=0, pids=[], detail="; ".join(notes) or "no pids assigned")
    return JobJail(
        handle=int(job),
        pids=assigned,
        detail=("partial: " + "; ".join(notes)) if notes else "all assigned",
    )


def release_job_jail(jail: JobJail | None) -> None:
    if jail is None:
        return
    close_job(jail.handle if jail.handle else None)
    jail.handle = 0
    jail.pids = []


def _run_netsh(args: list[str]) -> tuple[int, str]:
    try:
        completed = subprocess.run(
            ["netsh", *args],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except Exception as exc:
        return 1, str(exc)
    text = ((completed.stdout or "") + "\n" + (completed.stderr or "")).strip()
    return int(completed.returncode), text


def firewall_rule_args(*, rule_name: str, exe_path: str, allow_loopback: bool) -> list[list[str]]:
    """netsh argv batches that arm a loopback-only outbound posture for ``exe_path``.

    Two rules: a broad outbound block for the program, then an allow for
    loopback so the CONNECT pin proxy on 127.0.0.1 remains reachable.
    """
    exe = str(Path(exe_path))
    block = [
        "advfirewall",
        "firewall",
        "add",
        "rule",
        f"name={rule_name}-block",
        "dir=out",
        "action=block",
        "enable=yes",
        f"program={exe}",
        "profile=any",
    ]
    allow = [
        "advfirewall",
        "firewall",
        "add",
        "rule",
        f"name={rule_name}-loopback",
        "dir=out",
        "action=allow",
        "enable=yes",
        f"program={exe}",
        "remoteip=127.0.0.1,::1",
        "profile=any",
    ]
    if allow_loopback:
        # Allow must win for loopback: add allow after block; Windows evaluates
        # more-specific allow alongside block by remoteip scope.
        return [block, allow]
    return [block]


def arm_firewall_loopback_only(exe_path: str | Path, *, rule_name: str | None = None) -> FirewallJail:
    """Best-effort Windows Firewall arm for ``exe_path`` (loopback-only egress)."""
    exe = str(Path(exe_path).resolve()) if exe_path else ""
    name = rule_name or f"{_FIREWALL_RULE_PREFIX}-{uuid.uuid4().hex[:10]}"
    if sys.platform != "win32":
        return FirewallJail(rule_name=name, exe_path=exe, armed=False, detail="not win32")
    if not exe or not Path(exe).is_file():
        return FirewallJail(rule_name=name, exe_path=exe, armed=False, detail="executable missing")
    disarm_firewall(FirewallJail(rule_name=name, exe_path=exe, armed=True, detail="pre-clean"))
    notes: list[str] = []
    for batch in firewall_rule_args(rule_name=name, exe_path=exe, allow_loopback=True):
        code, text = _run_netsh(batch)
        if code != 0:
            lowered = text.lower()
            needs = "access is denied" in lowered or "elevat" in lowered or code == 1 and "denied" in lowered
            disarm_firewall(FirewallJail(rule_name=name, exe_path=exe, armed=True, detail="rollback"))
            return FirewallJail(
                rule_name=name,
                exe_path=exe,
                armed=False,
                detail=text[:400] or f"netsh exit {code}",
                needs_elevation=needs or ("denied" in lowered),
            )
        notes.append("ok")
    return FirewallJail(rule_name=name, exe_path=exe, armed=True, detail="armed loopback-only")


def disarm_firewall(jail: FirewallJail | None) -> None:
    if jail is None or not jail.rule_name:
        return
    if sys.platform != "win32":
        return
    for suffix in ("-block", "-loopback"):
        _run_netsh(
            [
                "advfirewall",
                "firewall",
                "delete",
                "rule",
                f"name={jail.rule_name}{suffix}",
            ]
        )


@dataclass
class BrowserOsSandbox:
    """Armed (or honestly unarmed) OS sandbox state for one browser session."""

    job: JobJail | None = None
    firewall: FirewallJail | None = None
    executable: str = ""
    detail: str = ""

    @property
    def job_armed(self) -> bool:
        return bool(self.job and self.job.armed)

    @property
    def network_armed(self) -> bool:
        return bool(self.firewall and self.firewall.armed)


def arm_browser_os_sandbox(
    *,
    executable: str | Path | None,
    extra_pids: list[int] | None = None,
    before_pids: set[int] | None = None,
) -> BrowserOsSandbox:
    """Attach Job Object (+ optional firewall) after Chromium is running.

    ``before_pids`` is a snapshot of browser-like PIDs taken before launch so
    only newly appeared images are assigned. ``extra_pids`` are always tried.

    Wave47 product launch path: when the process is elevated (or REQUIRE /
    ALWAYS_ON flags are set), the firewall jail is mandatory — fail closed
    with an arm-script hint when unarmed.
    """
    guarantees = platform_guarantees()
    exe = str(Path(executable).resolve()) if executable else ""
    state = BrowserOsSandbox(executable=exe, detail="")
    need_network = network_jail_required()

    if not guarantees.get("supported"):
        state.detail = str(guarantees.get("note") or "unsupported platform")
        if require_os_job() or need_network:
            raise RuntimeError(
                "OS process/network sandbox required but unsupported on this platform: "
                + state.detail
            )
        return state

    candidate_pids: list[int] = []
    if extra_pids:
        candidate_pids.extend(int(p) for p in extra_pids)
    now = set(browser_like_pids())
    if before_pids is not None:
        candidate_pids.extend(sorted(now - set(before_pids)))
    else:
        candidate_pids.extend(sorted(now))
    # Prefer descendants of this interpreter / driver when possible.
    self_pid = os.getpid()
    descendants = set(descendant_pids(self_pid))
    ordered = [p for p in candidate_pids if p in descendants] + [
        p for p in candidate_pids if p not in descendants
    ]
    # Dedupe preserving order.
    seen: set[int] = set()
    pids: list[int] = []
    for pid in ordered:
        if pid not in seen and pid > 0:
            seen.add(pid)
            pids.append(pid)

    job = attach_job_to_pids(pids)
    state.job = job
    if require_os_job() and not job.armed:
        release_job_jail(job)
        state.job = None
        raise RuntimeError(
            "PROMETHEUS_BROWSER_REQUIRE_OS_JOB=1 but Job Object could not be armed: "
            + (job.detail or "unarmed")
        )

    if exe:
        fw = arm_firewall_loopback_only(exe)
        state.firewall = fw
        if need_network and not fw.armed:
            release_browser_os_sandbox(state)
            raise RuntimeError(
                elevated_firewall_fail_closed_message(
                    detail=fw.detail or "unarmed",
                    needs_elevation=bool(fw.needs_elevation),
                )
            )
    elif need_network:
        release_browser_os_sandbox(state)
        raise RuntimeError(
            elevated_firewall_fail_closed_message(
                detail="browser executable path is unknown",
                needs_elevation=not is_process_elevated(),
            )
        )

    parts = [
        f"job={'armed' if state.job_armed else 'unarmed'}",
        f"firewall={'armed' if state.network_armed else 'unarmed'}",
        f"elevated={'yes' if is_process_elevated() else 'no'}",
        f"network_required={'yes' if need_network else 'no'}",
    ]
    if state.job and state.job.detail:
        parts.append(f"job_detail={state.job.detail}")
    if state.firewall and state.firewall.detail:
        parts.append(f"fw_detail={state.firewall.detail}")
    state.detail = "; ".join(parts)
    return state


def release_browser_os_sandbox(state: BrowserOsSandbox | None) -> None:
    if state is None:
        return
    try:
        disarm_firewall(state.firewall)
    finally:
        release_job_jail(state.job)
        state.firewall = None
        state.job = None


def snapshot_browser_like_pids() -> set[int]:
    return set(browser_like_pids())


def wait_for_new_browser_pids(before: set[int], *, timeout_sec: float = 5.0) -> list[int]:
    """Poll until at least one new browser-like PID appears, or timeout."""
    deadline = time.monotonic() + max(0.1, float(timeout_sec))
    while time.monotonic() < deadline:
        now = set(browser_like_pids())
        fresh = sorted(now - set(before))
        if fresh:
            return fresh
        time.sleep(0.05)
    return []


def browser_appcontainer_sid() -> ctypes.c_void_p | None:
    """SID for the synthetic browser AppContainer probe (not coding sandbox)."""
    global _browser_ac_sid
    if sys.platform != "win32":
        return None
    if _browser_ac_sid is not None and _browser_ac_sid.value:
        return _browser_ac_sid
    userenv = ctypes.WinDLL("userenv", use_last_error=True)
    userenv.CreateAppContainerProfile.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    userenv.CreateAppContainerProfile.restype = ctypes.c_long
    userenv.DeriveAppContainerSidFromAppContainerName.argtypes = [
        wintypes.LPCWSTR,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    userenv.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
    sid = ctypes.c_void_p()
    userenv.CreateAppContainerProfile(
        _BROWSER_AC_NAME, _BROWSER_AC_NAME, _BROWSER_AC_NAME, None, 0, ctypes.byref(sid)
    )
    if not sid.value:
        userenv.DeriveAppContainerSidFromAppContainerName(_BROWSER_AC_NAME, ctypes.byref(sid))
    if not sid.value:
        return None
    _browser_ac_sid = sid
    return sid


def _sid_to_string(sid: ctypes.c_void_p) -> str:
    if not sid or not sid.value:
        return ""
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32 = _kernel32()
    if k32 is None:
        return ""
    adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    adv.ConvertSidToStringSidW.restype = wintypes.BOOL
    raw = ctypes.c_void_p()
    if not adv.ConvertSidToStringSidW(sid, ctypes.byref(raw)) or not raw.value:
        return ""
    try:
        return ctypes.wstring_at(raw.value)
    finally:
        k32.LocalFree.argtypes = [ctypes.c_void_p]
        k32.LocalFree.restype = ctypes.c_void_p
        k32.LocalFree(raw)


def _grant_appcontainer_rx(path: Path, sid_text: str) -> bool:
    if not sid_text or not path.exists():
        return False
    cmd = ["icacls", str(path), "/grant", f"*{sid_text}:(OI)(CI)(RX)", "/T", "/C", "/Q"]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return int(done.returncode) == 0


def _python_runtime_roots(exe: Path) -> list[Path]:
    roots = [exe.parent]
    for cfg in (exe.parent / "pyvenv.cfg", exe.parent.parent / "pyvenv.cfg"):
        try:
            text = cfg.read_text(encoding="utf-8")
        except OSError:
            continue
        roots.append(cfg.parent)
        for line in text.splitlines():
            if line.lower().startswith("home"):
                home = line.split("=", 1)[1].strip()
                if home:
                    roots.append(Path(home))
    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root).casefold()
        if key not in seen and root.is_dir():
            seen.add(key)
            unique.append(root)
    return unique


def ensure_browser_appcontainer_runtime_grants(argv: list[str] | None = None) -> tuple[bool, str]:
    """Grant the probe AppContainer RX on the interpreter tree + return detail."""
    sid = browser_appcontainer_sid()
    text = _sid_to_string(sid) if sid else ""
    if not text:
        return False, "AppContainer SID unavailable"
    exe = Path((argv or [sys.executable])[0]).resolve()
    roots = _python_runtime_roots(exe)
    if not roots:
        return False, "no runtime roots"
    marker = Path(tempfile.gettempdir()) / "prometheus-browser-os-probe" / "appcontainer-runtime.txt"
    token = text + "\n" + "\n".join(str(r) for r in roots)
    try:
        if marker.is_file() and marker.read_text(encoding="utf-8") == token:
            return True, text
    except OSError:
        pass
    for root in roots:
        if not _grant_appcontainer_rx(root, text):
            return False, f"icacls failed for {root}"
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(token, encoding="utf-8")
    except OSError:
        pass
    return True, text


def process_is_appcontainer(pid: int) -> tuple[bool, str]:
    """Return whether ``pid`` runs with TokenIsAppContainer."""
    k32 = _kernel32()
    if k32 is None:
        return False, "not win32"
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    access = _PROCESS_QUERY_INFORMATION | _PROCESS_QUERY_LIMITED
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    handle = k32.OpenProcess(access, False, int(pid))
    if not handle:
        return False, f"OpenProcess failed winerror={ctypes.get_last_error()}"
    token = wintypes.HANDLE()
    try:
        k32.OpenProcessToken.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        k32.OpenProcessToken.restype = wintypes.BOOL
        if not k32.OpenProcessToken(handle, _TOKEN_QUERY, ctypes.byref(token)):
            return False, f"OpenProcessToken failed winerror={ctypes.get_last_error()}"
        value = wintypes.DWORD(0)
        needed = wintypes.DWORD(0)
        adv.GetTokenInformation.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        adv.GetTokenInformation.restype = wintypes.BOOL
        ok = bool(
            adv.GetTokenInformation(
                token,
                _TOKEN_IS_APPCONTAINER,
                ctypes.byref(value),
                ctypes.sizeof(value),
                ctypes.byref(needed),
            )
        )
        if not ok:
            return False, f"GetTokenInformation failed winerror={ctypes.get_last_error()}"
        return bool(value.value), "appcontainer" if value.value else "not_appcontainer"
    finally:
        if token:
            try:
                k32.CloseHandle(token)
            except Exception:
                pass
        try:
            k32.CloseHandle(handle)
        except Exception:
            pass


@dataclass
class AppContainerProbeResult:
    """Outcome of a synthetic browser AppContainer adjacency probe."""

    ok: bool
    pid: int = 0
    stdout: str = ""
    stderr: str = ""
    detail: str = ""
    tcp_blocked: bool | None = None
    is_appcontainer: bool | None = None
    job_armed: bool = False


def _popen_browser_appcontainer(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    sid: ctypes.c_void_p,
) -> tuple[Any, wintypes.HANDLE, wintypes.HANDLE] | None:
    """CreateProcessW inside the browser probe AppContainer. Returns proc-like triple."""
    k32 = _kernel32()
    if k32 is None or not sid or not sid.value:
        return None

    class _SecurityCapabilities(ctypes.Structure):
        _fields_ = [
            ("AppContainerSid", ctypes.c_void_p),
            ("Capabilities", ctypes.c_void_p),
            ("CapabilityCount", wintypes.DWORD),
            ("Reserved", wintypes.DWORD),
        ]

    class _StartupInfoW(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD),
            ("cbReserved2", wintypes.WORD),
            ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
            ("hStdInput", wintypes.HANDLE),
            ("hStdOutput", wintypes.HANDLE),
            ("hStdError", wintypes.HANDLE),
        ]

    class _StartupInfoExW(ctypes.Structure):
        _fields_ = [("StartupInfo", _StartupInfoW), ("lpAttributeList", ctypes.c_void_p)]

    class _ProcessInfo(ctypes.Structure):
        _fields_ = [
            ("hProcess", wintypes.HANDLE),
            ("hThread", wintypes.HANDLE),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        ]

    class _Security(ctypes.Structure):
        _fields_ = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        ]

    def _pipe() -> tuple[wintypes.HANDLE, wintypes.HANDLE] | tuple[None, None]:
        read_h = wintypes.HANDLE()
        write_h = wintypes.HANDLE()
        sec = _Security()
        sec.nLength = ctypes.sizeof(_Security)
        sec.bInheritHandle = 1
        k32.CreatePipe.argtypes = [
            ctypes.POINTER(wintypes.HANDLE),
            ctypes.POINTER(wintypes.HANDLE),
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        k32.CreatePipe.restype = wintypes.BOOL
        if not k32.CreatePipe(ctypes.byref(read_h), ctypes.byref(write_h), ctypes.byref(sec), 0):
            return None, None
        return read_h, write_h

    out_read, out_write = _pipe()
    err_read, err_write = _pipe()
    if not out_read or not err_read or not out_write or not err_write:
        return None
    k32.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
    k32.SetHandleInformation(out_read, 1, 0)
    k32.SetHandleInformation(err_read, 1, 0)

    size = ctypes.c_size_t(0)
    k32.InitializeProcThreadAttributeList.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    k32.InitializeProcThreadAttributeList.restype = wintypes.BOOL
    k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
    attributes = ctypes.create_string_buffer(size.value)
    if not k32.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)):
        return None
    caps = _SecurityCapabilities()
    caps.AppContainerSid = sid
    caps.CapabilityCount = 0
    k32.UpdateProcThreadAttribute.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    k32.UpdateProcThreadAttribute.restype = wintypes.BOOL
    if not k32.UpdateProcThreadAttribute(
        attributes,
        0,
        _PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
        ctypes.byref(caps),
        ctypes.sizeof(caps),
        None,
        None,
    ):
        return None
    startup = _StartupInfoExW()
    startup.StartupInfo.cb = ctypes.sizeof(_StartupInfoExW)
    startup.StartupInfo.dwFlags = 0x00000100  # STARTF_USESTDHANDLES
    startup.StartupInfo.hStdOutput = out_write
    startup.StartupInfo.hStdError = err_write
    startup.lpAttributeList = ctypes.cast(attributes, ctypes.c_void_p)
    info = _ProcessInfo()
    command = ctypes.create_unicode_buffer(subprocess.list2cmdline([str(p) for p in argv]))
    env_blob = "\0".join(f"{k}={v}" for k, v in env.items()) + "\0\0"
    environment = ctypes.create_unicode_buffer(env_blob)
    k32.CreateProcessW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.BOOL,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.POINTER(_StartupInfoExW),
        ctypes.POINTER(_ProcessInfo),
    ]
    k32.CreateProcessW.restype = wintypes.BOOL
    created = k32.CreateProcessW(
        None,
        command,
        None,
        None,
        True,
        _EXTENDED_STARTUPINFO_PRESENT | _CREATE_NO_WINDOW | _CREATE_UNICODE_ENVIRONMENT | _CREATE_SUSPENDED,
        ctypes.cast(environment, ctypes.c_void_p),
        str(cwd),
        ctypes.byref(startup),
        ctypes.byref(info),
    )
    k32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    k32.DeleteProcThreadAttributeList(attributes)
    k32.CloseHandle(out_write)
    k32.CloseHandle(err_write)
    if not created:
        return None

    class _ProbeProc:
        def __init__(self) -> None:
            self.pid = int(info.dwProcessId)
            self._handle = info.hProcess
            self._thread = info.hThread
            self.returncode: int | None = None
            self.stdout = ""
            self.stderr = ""
            self._out_read = out_read
            self._err_read = err_read

        def resume(self) -> None:
            k32.ResumeThread.argtypes = [wintypes.HANDLE]
            k32.ResumeThread.restype = wintypes.DWORD
            k32.ResumeThread(self._thread)

        def wait(self, timeout: float = 15.0) -> int | None:
            millis = max(0, int(timeout * 1000))
            k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            k32.WaitForSingleObject(self._handle, millis)
            code = wintypes.DWORD()
            k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            k32.GetExitCodeProcess.restype = wintypes.BOOL
            if k32.GetExitCodeProcess(self._handle, ctypes.byref(code)) and int(code.value) != 259:
                self.returncode = int(code.value)
            self._drain()
            return self.returncode

        def _drain(self) -> None:
            import msvcrt
            import io

            def _read(handle) -> str:
                try:
                    fd = msvcrt.open_osfhandle(int(getattr(handle, "value", handle)), os.O_RDONLY | os.O_BINARY)
                    with io.FileIO(fd, "r", closefd=True) as raw:
                        return raw.read().decode("utf-8", errors="replace")
                except Exception:
                    return ""

            self.stdout = _read(self._out_read)
            self.stderr = _read(self._err_read)

        def kill(self) -> None:
            k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
            k32.TerminateProcess.restype = wintypes.BOOL
            k32.TerminateProcess(self._handle, 1)

        def close(self) -> None:
            try:
                k32.CloseHandle(self._thread)
            except Exception:
                pass
            try:
                k32.CloseHandle(self._handle)
            except Exception:
                pass

    return _ProbeProc(), info.hProcess, info.hThread


def run_browser_appcontainer_probe(
    *,
    dial_host: str = "127.0.0.1",
    dial_port: int,
    timeout_sec: float = 20.0,
    attach_job: bool = True,
) -> AppContainerProbeResult:
    """Launch a synthetic python child in the browser AppContainer and dial TCP.

    Proves AppContainer adjacency for browser OS jail deepen **without** putting
    product Chromium inside AppContainer. No elevation required.
    """
    if sys.platform != "win32":
        return AppContainerProbeResult(ok=False, detail="not win32")
    sid = browser_appcontainer_sid()
    if sid is None or not sid.value:
        return AppContainerProbeResult(ok=False, detail="AppContainer profile unavailable")
    granted, grant_detail = ensure_browser_appcontainer_runtime_grants([sys.executable])
    if not granted:
        return AppContainerProbeResult(ok=False, detail=f"runtime grant failed: {grant_detail}")

    scratch = Path(tempfile.mkdtemp(prefix="prometheus-browser-ac-"))
    if not _grant_appcontainer_rx(scratch, grant_detail):
        return AppContainerProbeResult(ok=False, detail=f"scratch grant failed for {scratch}")

    script = scratch / "dial.py"
    script.write_text(
        (
            "import socket\n"
            f"host = {dial_host!r}\n"
            f"port = {int(dial_port)}\n"
            "s = socket.socket()\n"
            "s.settimeout(2)\n"
            "try:\n"
            "    s.connect((host, port))\n"
            "    s.send(b'hi')\n"
            "    s.close()\n"
            "    print('connected')\n"
            "except OSError:\n"
            "    print('blocked')\n"
        ),
        encoding="utf-8",
    )
    env = {k: v for k, v in os.environ.items() if k.upper() not in {"PYTHONPATH"}}
    env["PYTHONUNBUFFERED"] = "1"
    launched = _popen_browser_appcontainer(
        [sys.executable, str(script)],
        cwd=scratch,
        env=env,
        sid=sid,
    )
    if launched is None:
        return AppContainerProbeResult(
            ok=False,
            detail=f"CreateProcessW AppContainer failed winerror={ctypes.get_last_error()}",
        )
    proc, _ph, _th = launched
    job: JobJail | None = None
    try:
        if attach_job:
            job = attach_job_to_pids([int(proc.pid)], include_descendants=False)
        in_ac, ac_detail = process_is_appcontainer(int(proc.pid))
        proc.resume()
        proc.wait(timeout=timeout_sec)
        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        tcp_blocked = "blocked" in stdout and "connected" not in stdout
        ok = bool(in_ac) and bool(tcp_blocked)
        return AppContainerProbeResult(
            ok=ok,
            pid=int(proc.pid),
            stdout=stdout,
            stderr=stderr,
            detail=(
                f"ac={ac_detail}; tcp={'blocked' if tcp_blocked else 'open'}; "
                f"job={'armed' if (job and job.armed) else 'unarmed'}"
            ),
            tcp_blocked=tcp_blocked,
            is_appcontainer=in_ac,
            job_armed=bool(job and job.armed),
        )
    finally:
        try:
            if job is not None:
                release_job_jail(job)
        except Exception:
            pass
        try:
            if proc.returncode is None:
                proc.kill()
                proc.wait(timeout=2)
        except Exception:
            pass
        try:
            proc.close()
        except Exception:
            pass


def prove_job_kills_appcontainer_child() -> AppContainerProbeResult:
    """Synthetic deepen: AppContainer child dies when Job Object handle closes."""
    if sys.platform != "win32":
        return AppContainerProbeResult(ok=False, detail="not win32")
    sid = browser_appcontainer_sid()
    if sid is None or not sid.value:
        return AppContainerProbeResult(ok=False, detail="AppContainer profile unavailable")
    granted, grant_detail = ensure_browser_appcontainer_runtime_grants([sys.executable])
    if not granted:
        return AppContainerProbeResult(ok=False, detail=f"runtime grant failed: {grant_detail}")
    scratch = Path(tempfile.mkdtemp(prefix="prometheus-browser-ac-job-"))
    if not _grant_appcontainer_rx(scratch, grant_detail):
        return AppContainerProbeResult(ok=False, detail="scratch grant failed")
    script = scratch / "sleep.py"
    script.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items()}
    env["PYTHONUNBUFFERED"] = "1"
    launched = _popen_browser_appcontainer(
        [sys.executable, str(script)],
        cwd=scratch,
        env=env,
        sid=sid,
    )
    if launched is None:
        return AppContainerProbeResult(ok=False, detail="CreateProcessW AppContainer failed")
    proc, _ph, _th = launched
    job = attach_job_to_pids([int(proc.pid)], include_descendants=False)
    try:
        in_ac, ac_detail = process_is_appcontainer(int(proc.pid))
        proc.resume()
        if not job.armed:
            proc.kill()
            return AppContainerProbeResult(
                ok=False,
                pid=int(proc.pid),
                detail=f"job unarmed; ac={ac_detail}",
                is_appcontainer=in_ac,
                job_armed=False,
            )
        release_job_jail(job)
        job = None
        deadline = time.monotonic() + 5.0
        died = False
        while time.monotonic() < deadline:
            code = wintypes.DWORD()
            k32 = _kernel32()
            if k32 is not None:
                k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
                k32.GetExitCodeProcess.restype = wintypes.BOOL
                if k32.GetExitCodeProcess(proc._handle, ctypes.byref(code)) and int(code.value) != 259:
                    died = True
                    proc.returncode = int(code.value)
                    break
            time.sleep(0.05)
        return AppContainerProbeResult(
            ok=bool(in_ac and died),
            pid=int(proc.pid),
            detail=f"ac={ac_detail}; died_on_job_close={died}",
            is_appcontainer=in_ac,
            job_armed=True,
        )
    finally:
        if job is not None:
            release_job_jail(job)
        try:
            if proc.returncode is None:
                proc.kill()
        except Exception:
            pass
        try:
            proc.close()
        except Exception:
            pass


@dataclass
class ChromiumAppContainerHardStop:
    """Evidence that product Chromium cannot run inside AppContainer (Wave41).

    ``ok`` means the hard-stop shape was proven (not that Chromium-in-AC works).
    """

    ok: bool
    executable: str = ""
    pid: int = 0
    is_appcontainer: bool | None = None
    job_armed: bool = False
    process_exited: bool | None = None
    exit_code: int | None = None
    cdp_listening: bool = False
    crashpad_named_pipe_denied: bool = False
    stderr_tail: str = ""
    detail: str = ""
    product_launch_uses_appcontainer: bool = False


def resolve_chromium_executable_for_ac_probe() -> Path | None:
    """Best-effort Chromium/Chrome path for the Wave41 hard-stop probe."""
    override = (os.environ.get("PROMETHEUS_BROWSER_EXECUTABLE") or "").strip()
    if override:
        path = Path(override)
        return path if path.is_file() else None
    try:
        from agents.browser_use.playwright_bundle import resolve_browser_executable

        pinned = resolve_browser_executable()
        if pinned and Path(pinned).is_file():
            return Path(pinned)
    except Exception:
        pass
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            candidate = Path(pw.chromium.executable_path)
            if candidate.is_file():
                return candidate
    except Exception:
        pass
    for candidate in (
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        Path(os.environ.get("LOCALAPPDATA", ""))
        / "Google"
        / "Chrome"
        / "Application"
        / "chrome.exe",
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ):
        if candidate.is_file():
            return candidate
    # Playwright cache under TEMP (dev machines / Cursor sandbox cache).
    temp = Path(os.environ.get("TEMP") or tempfile.gettempdir())
    for root_name in ("cursor-sandbox-cache", "playwright", "ms-playwright"):
        root = temp / root_name
        if not root.is_dir():
            continue
        try:
            for found in root.rglob("chrome.exe"):
                if found.is_file():
                    return found
        except OSError:
            continue
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    for root in (local / "ms-playwright", local / "Temp" / "cursor-sandbox-cache"):
        if not root.is_dir():
            continue
        try:
            for found in root.rglob("chrome.exe"):
                if found.is_file():
                    return found
        except OSError:
            continue
    return None


def prove_product_chromium_appcontainer_hard_stop(
    *,
    executable: Path | None = None,
    timeout_sec: float = 4.0,
    debug_port: int | None = None,
) -> ChromiumAppContainerHardStop:
    """Launch real Chromium inside AppContainer+Job; expect non-viable CDP.

    Without elevation / LPAC exemptions, Chromium dies on crashpad
    ``CreateNamedPipe`` (ACCESS_DENIED). This is the honest product hard stop:
    adjacency CreateProcess works; a usable browser does not. Product
    ``playwright_session._launch`` therefore keeps Chromium outside AppContainer.
    """
    if sys.platform != "win32":
        return ChromiumAppContainerHardStop(ok=False, detail="not win32")
    exe = Path(executable) if executable is not None else resolve_chromium_executable_for_ac_probe()
    if exe is None or not exe.is_file():
        return ChromiumAppContainerHardStop(
            ok=False,
            detail="no chromium/chrome executable found for hard-stop probe",
        )
    sid = browser_appcontainer_sid()
    if sid is None or not sid.value:
        return ChromiumAppContainerHardStop(
            ok=False,
            executable=str(exe),
            detail="AppContainer profile unavailable",
        )
    sid_text = _sid_to_string(sid)
    if not sid_text:
        return ChromiumAppContainerHardStop(
            ok=False,
            executable=str(exe),
            detail="AppContainer SID string unavailable",
        )
    # RX on the browser tree + scratch (no elevation required for icacls grant).
    if not _grant_appcontainer_rx(exe.parent, sid_text):
        return ChromiumAppContainerHardStop(
            ok=False,
            executable=str(exe),
            detail=f"icacls RX failed for {exe.parent}",
        )
    if exe.parent.parent.is_dir():
        _grant_appcontainer_rx(exe.parent.parent, sid_text)

    scratch = Path(tempfile.mkdtemp(prefix="prometheus-chromium-ac-hardstop-"))
    if not _grant_appcontainer_rx(scratch, sid_text):
        return ChromiumAppContainerHardStop(
            ok=False,
            executable=str(exe),
            detail=f"scratch grant failed for {scratch}",
        )
    userdata = scratch / "ud"
    userdata.mkdir(parents=True, exist_ok=True)
    port = int(debug_port) if debug_port is not None else (19000 + (os.getpid() % 1000))
    argv = [
        str(exe),
        f"--user-data-dir={userdata}",
        f"--remote-debugging-port={port}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--disable-crash-reporter",
        "--disable-breakpad",
        "--no-sandbox",
        "--disable-gpu",
        "--headless=new",
        "about:blank",
    ]
    env = {k: v for k, v in os.environ.items()}
    launched = _popen_browser_appcontainer(argv, cwd=scratch, env=env, sid=sid)
    if launched is None:
        return ChromiumAppContainerHardStop(
            ok=False,
            executable=str(exe),
            detail=f"CreateProcessW AppContainer failed winerror={ctypes.get_last_error()}",
        )
    proc, _ph, _th = launched
    job: JobJail | None = None
    try:
        job = attach_job_to_pids([int(proc.pid)], include_descendants=True)
        in_ac, ac_detail = process_is_appcontainer(int(proc.pid))
        proc.resume()
        time.sleep(max(0.5, float(timeout_sec)))
        code = wintypes.DWORD(0)
        k32 = _kernel32()
        exited = False
        exit_code: int | None = None
        if k32 is not None:
            k32.GetExitCodeProcess.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(wintypes.DWORD),
            ]
            k32.GetExitCodeProcess.restype = wintypes.BOOL
            if k32.GetExitCodeProcess(proc._handle, ctypes.byref(code)):
                if int(code.value) != 259:
                    exited = True
                    exit_code = int(code.value)
                    proc.returncode = exit_code
                else:
                    exit_code = 259
        proc._drain()
        stderr = (proc.stderr or "").replace("\r", "")
        crashpad = (
            "CreateNamedPipe" in stderr
            and ("Access is denied" in stderr or "0x5" in stderr)
        ) or ("crashpad_client_win" in stderr and "FATAL" in stderr)
        cdp = False
        try:
            import socket

            sock = socket.create_connection(("127.0.0.1", port), timeout=0.4)
            sock.close()
            cdp = True
        except OSError:
            cdp = False
        # Hard-stop proven: AC+Job armed, Chromium not a viable CDP endpoint.
        hard_stop = bool(in_ac) and bool(job and job.armed) and (not cdp) and (
            crashpad or exited
        )
        return ChromiumAppContainerHardStop(
            ok=hard_stop,
            executable=str(exe),
            pid=int(proc.pid),
            is_appcontainer=in_ac,
            job_armed=bool(job and job.armed),
            process_exited=exited,
            exit_code=exit_code,
            cdp_listening=cdp,
            crashpad_named_pipe_denied=crashpad,
            stderr_tail=stderr[-600:],
            detail=(
                f"ac={ac_detail}; job={'armed' if (job and job.armed) else 'unarmed'}; "
                f"cdp={cdp}; crashpad_named_pipe_denied={crashpad}; "
                f"exited={exited}; exit={exit_code}; "
                "product_launch_stays_outside_appcontainer"
            ),
            product_launch_uses_appcontainer=False,
        )
    finally:
        try:
            if job is not None:
                release_job_jail(job)
        except Exception:
            pass
        try:
            if proc.returncode is None:
                proc.kill()
                proc.wait(timeout=2)
        except Exception:
            pass
        try:
            proc.close()
        except Exception:
            pass
