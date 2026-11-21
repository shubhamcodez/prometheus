"""
One process spawner for the coding sandbox and workspace Run.

Python snippets still go through the restricted worker in python_sandbox.py.
JavaScript goes through Node's permission model (filesystem jail, no network,
no child processes). Other interpreters are rejected.

On Windows the child is placed in a Job Object with KILL_ON_JOB_CLOSE so the
process tree dies when the job handle closes. When the caller requires that
job, the process is dropped to low integrity and runs in an AppContainer
with no network capability. It uses a scratch copy. Only that copy is labeled
low, and the copy is deleted before the spawn returns, so the linked project's
security descriptor is not changed. Outbound TCP is denied by the AppContainer.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any, Optional

MAX_CODE_BYTES = 100_000
DEFAULT_TIMEOUT_SEC = 15.0
MAX_TIMEOUT_SEC = 60.0
MAX_OUTPUT_CHARS = 32_000

# Languages the coding agent may execute. python -> restricted worker.
# javascript -> node --permission, only when `node` is on PATH.
_LANGUAGE_ALIASES = {
    "python": "python",
    "py": "python",
    "javascript": "javascript",
    "js": "javascript",
    "node": "javascript",
    "mjs": "javascript",
    "cjs": "javascript",
}

# Present on a typical Windows host, and intentionally not a coding-sandbox
# interpreter. Shell scripts stay on the shell agent / explicit workspace Run.
_DENIED_INTERPRETERS = frozenset(
    {
        "powershell",
        "pwsh",
        "cmd",
        "bat",
        "batch",
        "bash",
        "sh",
        "exe",
        "com",
        "ruby",
        "perl",
        "php",
        "go",
        "lua",
        "r",
        "rscript",
        "deno",
        "bun",
        "dotnet",
    }
)

_JOB_LIMIT_ACTIVE_PROCESS = 0x00000008
_JOB_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_JOB_LIMIT_JOB_MEMORY = 0x00000200
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9

if sys.platform == "win32":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _IOCounters(ctypes.Structure):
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
            ("IoInfo", _IOCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
else:
    _kernel32 = None
    _ExtendedLimit = None  # type: ignore[misc, assignment]


def clamp_timeout(timeout_sec: float, *, default: float = DEFAULT_TIMEOUT_SEC, maximum: float = MAX_TIMEOUT_SEC) -> float:
    try:
        t = float(timeout_sec)
    except (TypeError, ValueError):
        t = default
    return max(1.0, min(t, maximum))


def normalize_language(language: str | None) -> str:
    return (language or "python").strip().lower()


def language_allowed(language: str | None) -> str | None:
    """Return the canonical language, or None when the interpreter is refused."""
    lang = normalize_language(language)
    if not lang or lang in _DENIED_INTERPRETERS:
        return None
    return _LANGUAGE_ALIASES.get(lang)


def reject_escape(filename: str | None) -> None:
    """Raise ValueError when a relative script name leaves the jail."""
    if filename is None:
        return
    raw = str(filename).strip().replace("\\", "/")
    if not raw or raw.startswith("/") or raw.startswith("~"):
        raise ValueError("path escapes the sandbox directory")
    if ":" in raw:
        raise ValueError("path escapes the sandbox directory")
    parts = Path(raw).parts
    if not parts or ".." in parts:
        raise ValueError("path escapes the sandbox directory")


def resolve_inside(root: Path, relative: str) -> Path:
    """Resolve relative under root. Raises ValueError on escape."""
    reject_escape(relative)
    base = Path(root).resolve()
    target = (base / relative).resolve()
    target.relative_to(base)
    return target


def _minimal_env(scratch: Path) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PATHEXT": os.environ.get("PATHEXT", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "WINDIR": os.environ.get("WINDIR", ""),
        "SYSTEMDRIVE": os.environ.get("SYSTEMDRIVE", ""),
        "TEMP": str(scratch),
        "TMP": str(scratch),
        "LANG": os.environ.get("LANG", "C"),
    }
    return {k: v for k, v in env.items() if v}


def node_executable() -> str | None:
    return shutil.which("node")


# The only extra Node flag the workspace Run path may add. Permission-widening
# flags are dropped even if a caller passes them.
_NODE_EXTRA_ALLOW = frozenset({"--experimental-strip-types"})


def _node_extra(extra: list[str] | None) -> list[str]:
    kept: list[str] = []
    for arg in extra or []:
        text = str(arg).strip()
        if text in _NODE_EXTRA_ALLOW:
            kept.append(text)
    return kept


def _windows_path_forms(path: Path) -> list[str]:
    """Long, mixed-TEMP, and 8.3 forms so Node ``--allow-fs-*`` matches cwd.

    ``Path.resolve()`` expands 8.3 TEMP (``RUNNER~1``) to the long name, but
    the child cwd often keeps the short profile segment with a long leaf
    (``...\\RUNNER~1\\...\\prometheus-sandbox-...``). ``GetShortPathNameW``
    alone shortens every component (``PROMET~1``), so Node still denies
    ``mkdirSync`` / writes. Remount only the jail leaf under each TEMP/TMP
    spelling and add the ``\\?\\`` extended forms Node reports in
    ``ERR_ACCESS_DENIED``. Never grant TEMP itself.
    """
    forms: list[str] = []
    seen: set[str] = set()

    def add(raw: str) -> None:
        text = (raw or "").strip()
        if not text:
            return
        key = os.path.normcase(text)
        if key in seen:
            return
        seen.add(key)
        forms.append(text)

    def short_long(candidate: str) -> list[str]:
        out: list[str] = []
        if os.name != "nt":
            return out
        try:
            get_short = ctypes.windll.kernel32.GetShortPathNameW
            get_long = ctypes.windll.kernel32.GetLongPathNameW
        except AttributeError:
            return out
        buf = ctypes.create_unicode_buffer(512)
        n = int(get_short(candidate, buf, 512) or 0)
        if n:
            out.append(buf.value)
        buf = ctypes.create_unicode_buffer(1024)
        n = int(get_long(candidate, buf, 1024) or 0)
        if n:
            out.append(buf.value)
        return out

    add(str(path))
    resolved: Path | None = None
    try:
        resolved = Path(path).resolve()
        add(str(resolved))
    except OSError:
        resolved = None
    for candidate in list(forms):
        for alt in short_long(candidate):
            add(alt)

    if os.name == "nt":
        target = resolved if resolved is not None else Path(path)
        root_forms: list[Path] = []
        root_seen: set[str] = set()

        def add_root(raw: str) -> None:
            text = (raw or "").strip()
            if not text:
                return
            key = os.path.normcase(text)
            if key in root_seen:
                return
            root_seen.add(key)
            root_forms.append(Path(text))

        for key in ("TEMP", "TMP"):
            raw = (os.environ.get(key) or "").strip()
            if not raw:
                continue
            add_root(raw)
            try:
                add_root(str(Path(raw).resolve()))
            except OSError:
                pass
            for alt in short_long(raw):
                add_root(alt)
        for root in root_forms:
            try:
                root_res = root.resolve()
            except OSError:
                root_res = root
            rel = None
            for base in (root_res, root):
                try:
                    rel = target.relative_to(base)
                    break
                except ValueError:
                    continue
            if rel is None:
                continue
            # Jail leaf only — never add the TEMP root itself.
            add(str(root / rel))
            add(str(root_res / rel))

        for form in list(forms):
            if form.startswith("\\\\?\\") or form.startswith("\\\\"):
                continue
            add("\\\\?\\" + form)
    return forms


def node_argv(script: Path, jail: Path, extra: list[str] | None = None) -> list[str]:
    """
    Node with the permission system enabled.

    Filesystem read/write are limited to jail. Network and child processes
    stay denied: --allow-net, --allow-child-process, and any other extra flag
    except ``--experimental-strip-types`` are not passed.
    """
    jail_r = Path(jail).resolve()
    script_r = Path(script).resolve()
    if script_r != jail_r and jail_r not in script_r.parents:
        raise ValueError("script escapes the sandbox directory")
    node = node_executable()
    if not node:
        raise FileNotFoundError("Node.js is not on PATH. Install Node to run JavaScript.")
    jail_forms = _windows_path_forms(jail_r)
    if not jail_forms:
        jail_forms = [str(jail_r)]
    script_s = str(script_r)
    argv = [node, "--permission"]
    for form in jail_forms:
        argv.append(f"--allow-fs-read={form}")
        argv.append(f"--allow-fs-write={form}")
    argv.extend(_node_extra(extra))
    argv.append(script_s)
    return argv


# FILE_ATTRIBUTE_REPARSE_POINT. A junction is not a hard link. Do not walk it.
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def _javascript_scratch_hard_link(
    root: Path,
    *,
    skip_dir_names: frozenset[str] | None = None,
) -> str | None:
    """Refuse when a regular file under ``root`` has another name.

    ``--allow-fs-read`` is that directory. A hard link's path is inside it, so
    Node allows the path and the read uses the other inode. ``os.lstat`` sees
    ``st_nlink`` before Node starts. ``FileNotFoundError`` is a new file, not
    a hard link. The body is not read, and the extra name is not removed.

    ``skip_dir_names`` is optional. Workspace Run passes the tree-walk junk
    names so those directories are not entered. The scratch call omits it, and
    a hard link at the scratch root stays refused. A hard link whose path is
    under a skipped directory is not scanned. That includes one whose other
    name is outside the project.
    """
    denied = "sandbox file access stays inside the scratch directory"
    skipped = skip_dir_names or frozenset()
    pending = [Path(root)]
    while pending:
        current = pending.pop()
        try:
            scanned = os.scandir(current)
        except FileNotFoundError:
            continue
        except OSError:
            return denied
        with scanned:
            for entry in scanned:
                try:
                    info = os.lstat(entry.path)
                except FileNotFoundError:
                    continue
                except OSError:
                    return denied
                attrs = getattr(info, "st_file_attributes", 0) or 0
                if stat.S_ISLNK(info.st_mode) or attrs & _FILE_ATTRIBUTE_REPARSE_POINT:
                    continue
                if stat.S_ISDIR(info.st_mode):
                    if entry.name in skipped:
                        continue
                    pending.append(Path(entry.path))
                    continue
                if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                    return denied
    return None


def _open_kill_job(*, active_process_limit: int | None = None, job_memory_bytes: int | None = None):
    """Job that ends the process tree when the handle closes.

    An optional active-process cap and job memory cap are resource limits.
    They do not restrict files, the registry, or the network. If the extra
    limits are rejected, the kill-on-close job is kept.
    """
    if _kernel32 is None or _ExtendedLimit is None:
        return None
    job = _kernel32.CreateJobObjectW(None, None)
    if not job:
        return None

    def _apply(flags: int, processes: int, memory: int) -> bool:
        info = _ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = flags
        info.BasicLimitInformation.ActiveProcessLimit = processes
        info.JobMemoryLimit = memory
        return bool(
            _kernel32.SetInformationJobObject(
                job,
                _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
        )

    flags = _JOB_LIMIT_KILL_ON_JOB_CLOSE
    processes = 0
    memory = 0
    if active_process_limit and int(active_process_limit) > 0:
        flags |= _JOB_LIMIT_ACTIVE_PROCESS
        processes = int(active_process_limit)
    if job_memory_bytes and int(job_memory_bytes) > 0:
        flags |= _JOB_LIMIT_JOB_MEMORY
        memory = int(job_memory_bytes)
    if _apply(flags, processes, memory):
        return job
    if flags != _JOB_LIMIT_KILL_ON_JOB_CLOSE and _apply(_JOB_LIMIT_KILL_ON_JOB_CLOSE, 0, 0):
        return job
    _kernel32.CloseHandle(job)
    return None


_CREATE_SUSPENDED = 0x00000004
_LOW_INTEGRITY = "S-1-16-4096"
_MEDIUM_INTEGRITY = "S-1-16-8192"


def _arm_low_workspace(root: Path) -> bool:
    """Label ``root`` low so a low-integrity child may write inside it and not outside.

    Returns False when the directory label cannot be set. The process must not start.
    """
    if _kernel32 is None or not root.is_dir():
        return False
    if root.is_symlink():
        return False
    if not _set_integrity_label(root, _LOW_INTEGRITY):
        return False
    for path in _integrity_paths(root):
        if path == root:
            continue
        _set_integrity_label(path, _LOW_INTEGRITY)
    return True


def read_integrity_label(path: Path) -> str | None:
    """The mandatory integrity SID on ``path``, or None when it has no label."""
    if _kernel32 is None:
        return None
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    descriptor = ctypes.c_void_p()
    sacl = ctypes.c_void_p()
    adv.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    adv.GetNamedSecurityInfoW.restype = wintypes.DWORD
    error = adv.GetNamedSecurityInfoW(
        str(path), 1, 0x10, None, None, None, ctypes.byref(sacl), ctypes.byref(descriptor)
    )
    if error:
        return None
    try:
        present = wintypes.BOOL()
        defaulted = wintypes.BOOL()
        sacl_out = ctypes.c_void_p()
        adv.GetSecurityDescriptorSacl.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(wintypes.BOOL),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.BOOL),
        ]
        adv.GetSecurityDescriptorSacl.restype = wintypes.BOOL
        if not adv.GetSecurityDescriptorSacl(
            descriptor, ctypes.byref(present), ctypes.byref(sacl_out), ctypes.byref(defaulted)
        ):
            return None
        if not present.value or not sacl_out.value:
            return None

        class _AclHead(ctypes.Structure):
            _fields_ = [
                ("AclRevision", ctypes.c_ubyte),
                ("Sbz1", ctypes.c_ubyte),
                ("AclSize", wintypes.WORD),
                ("AceCount", wintypes.WORD),
                ("Sbz2", wintypes.WORD),
            ]

        count = ctypes.cast(sacl_out, ctypes.POINTER(_AclHead)).contents.AceCount
        adv.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
        adv.GetAce.restype = wintypes.BOOL
        adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        adv.ConvertSidToStringSidW.restype = wintypes.BOOL
        _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        _kernel32.LocalFree.restype = ctypes.c_void_p
        for index in range(int(count)):
            ace = ctypes.c_void_p()
            if not adv.GetAce(sacl_out, index, ctypes.byref(ace)) or not ace.value:
                continue
            if ctypes.cast(ace, ctypes.POINTER(ctypes.c_ubyte)).contents.value != 0x11:
                continue
            text = ctypes.c_void_p()
            if not adv.ConvertSidToStringSidW(ctypes.c_void_p(ace.value + 8), ctypes.byref(text)):
                return None
            try:
                return ctypes.wstring_at(text.value) if text.value else None
            finally:
                _kernel32.LocalFree(text)
        return None
    finally:
        if descriptor:
            _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            _kernel32.LocalFree.restype = ctypes.c_void_p
            _kernel32.LocalFree(descriptor)


def _prepare_script_scratch(root: Path) -> Path | None:
    """Copy ``root`` to a temp directory. The copy is the only tree that gets a low label."""
    if not root.is_dir() or root.is_symlink():
        return None
    try:
        scratch = Path(tempfile.mkdtemp(prefix="prometheus-script-"))
    except OSError:
        return None
    if not _copy_script_tree(root, scratch):
        shutil.rmtree(scratch, ignore_errors=True)
        return None
    return scratch


def _copy_script_tree(src: Path, dest: Path) -> bool:
    skip = {".git", "node_modules", "__pycache__", ".venv", "venv", ".prometheus"}
    try:
        from tools.workspace_io import linked_dir
    except Exception:
        linked_dir = None
    stack = [(src, dest)]
    while stack:
        current, out = stack.pop()
        try:
            out.mkdir(parents=True, exist_ok=True)
            entries = list(os.scandir(current))
        except OSError:
            return False
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                target = out / entry.name
                if entry.is_dir(follow_symlinks=False):
                    if entry.name in skip:
                        continue
                    if linked_dir is not None and linked_dir(entry.path):
                        continue
                    stack.append((Path(entry.path), target))
                    continue
                info = entry.stat(follow_symlinks=False)
            except OSError:
                return False
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                continue
            try:
                shutil.copyfile(entry.path, target)
            except OSError:
                return False
    return True


def _sync_scratch_writes(scratch: Path, root: Path) -> None:
    """Journal scratch edits back into the workspace when this mode may live-write.

    Ask, Plan, and Architect do not copy changes back. A bound task is moved to
    COMMITTING for the commit and is not left there. No task still uses the journal.
    """
    from agents.execution_policy import coding_harness_may_write

    if not coding_harness_may_write():
        return
    from coding_v2.patches import commit, stage
    from coding_v2.verify import live_verification_report

    changes: list[tuple[str, bytes, bool]] = []
    for path in _integrity_paths(scratch):
        if not path.is_file():
            continue
        try:
            rel = path.relative_to(scratch).as_posix()
            data = path.read_bytes()
        except (OSError, ValueError):
            continue
        if not rel or rel.startswith(".prometheus/"):
            continue
        dest = root / rel
        try:
            if dest.is_symlink():
                continue
            if dest.is_file() and dest.read_bytes() == data:
                continue
        except OSError:
            continue
        changes.append((rel, data, not dest.exists()))
    if not changes:
        return

    task = None
    attempt = None
    try:
        from coding_v2.orchestrator import _TERMINAL, current_task

        task = current_task()
        if task is not None:
            task.refresh()
            if task.view.state in _TERMINAL:
                return
            attempt = task.store.prepare_commit(task.id, "")
            task.refresh()
    except Exception:
        return

    committed = False
    conflict = False
    for rel, data, creating in changes:
        staged = stage(root, rel, data, None, allow_create=creating)
        if staged.get("status") != "staged":
            conflict = conflict or staged.get("status") == "conflict"
            continue
        report = live_verification_report(root, staged)
        digest = str(staged.get("new_hash") or "")
        if not report.passed or str(report.candidate_digest or "").lower() != digest.lower():
            continue
        done = commit(
            staged,
            live_write=True,
            digest=digest,
            report=report,
            task_id=task.id if task is not None else None,
            attempt_id=attempt,
        )
        if done.get("status") == "committed":
            committed = True
        elif done.get("status") == "conflict":
            conflict = True
    if task is None or not attempt:
        return
    if conflict and not committed:
        status = "conflict"
    elif committed:
        status = "committed"
    else:
        status = "rejected"
    try:
        task.view = task.store.observe_commit(
            task.id,
            attempt,
            status,
            "",
            outcome="unverified" if status == "committed" else "",
        )
    except Exception:
        return


def _discard_script_scratch(scratch: Path | None) -> None:
    if scratch is None:
        return
    shutil.rmtree(scratch, ignore_errors=True)


def _retarget_argv(argv: list[str], root: Path, scratch: Path) -> list[str]:
    base = root.resolve()
    retargeted: list[str] = []
    for arg in argv:
        text = str(arg)
        try:
            path = Path(text)
            rel = path.resolve().relative_to(base) if path.is_absolute() else None
        except (OSError, ValueError):
            rel = None
        retargeted.append(str(scratch / rel) if rel is not None else text)
    return retargeted


_APPCONTAINER_NAME = "Prometheus.CodingSandbox"
_FILE_GENERIC_READ_EXECUTE = 0x1200A9
_FILE_ALL_ACCESS = 0x1F01FF
_container_sid: ctypes.c_void_p | None = None


def _appcontainer_sid() -> ctypes.c_void_p | None:
    """The coding AppContainer SID. No network capabilities are attached to it."""
    global _container_sid
    if _container_sid is not None and _container_sid.value:
        return _container_sid
    if _kernel32 is None:
        return None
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
        _APPCONTAINER_NAME, _APPCONTAINER_NAME, _APPCONTAINER_NAME, None, 0, ctypes.byref(sid)
    )
    if not sid.value:
        userenv.DeriveAppContainerSidFromAppContainerName(_APPCONTAINER_NAME, ctypes.byref(sid))
    if not sid.value:
        return None
    _container_sid = sid
    return sid


def _sid_text(sid: ctypes.c_void_p) -> str:
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    adv.ConvertSidToStringSidW.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p
    raw = ctypes.c_void_p()
    if not adv.ConvertSidToStringSidW(sid, ctypes.byref(raw)) or not raw.value:
        return ""
    try:
        return ctypes.wstring_at(raw.value)
    finally:
        _kernel32.LocalFree(raw)


def _grant_container(path: Path, sid: ctypes.c_void_p, mask: int) -> bool:
    """Add an allow ACE for the AppContainer. Existing ACEs stay in place."""
    if _kernel32 is None or not path.exists():
        return False
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    adv.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    adv.GetNamedSecurityInfoW.restype = wintypes.DWORD
    adv.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    adv.SetNamedSecurityInfoW.restype = wintypes.DWORD
    dacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    error = adv.GetNamedSecurityInfoW(str(path), 1, 0x4, None, None, ctypes.byref(dacl), None, ctypes.byref(descriptor))
    if error:
        return False

    class _AclHead(ctypes.Structure):
        _fields_ = [
            ("AclRevision", ctypes.c_ubyte),
            ("Sbz1", ctypes.c_ubyte),
            ("AclSize", wintypes.WORD),
            ("AceCount", wintypes.WORD),
            ("Sbz2", wintypes.WORD),
        ]

    try:
        info = _AclHead()
        if dacl.value:
            info = ctypes.cast(dacl, ctypes.POINTER(_AclHead)).contents
        buf = ctypes.create_string_buffer(max(int(info.AclSize), 8) + 128)
        adv.InitializeAcl.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
        adv.InitializeAcl.restype = wintypes.BOOL
        adv.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
        adv.GetAce.restype = wintypes.BOOL
        adv.AddAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        adv.AddAce.restype = wintypes.BOOL
        adv.AddAccessAllowedAceEx.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
        ]
        adv.AddAccessAllowedAceEx.restype = wintypes.BOOL
        if not adv.InitializeAcl(buf, ctypes.sizeof(buf), 2):
            return False
        if dacl.value and info.AceCount:
            first = ctypes.c_void_p()
            if not adv.GetAce(dacl, 0, ctypes.byref(first)):
                return False
            if not adv.AddAce(buf, 2, 0, first, max(0, int(info.AclSize) - 8)):
                return False
        # OBJECT_INHERIT | CONTAINER_INHERIT so files created in this directory are included.
        if not adv.AddAccessAllowedAceEx(buf, 2, 0x3, mask, sid):
            return False
        return adv.SetNamedSecurityInfoW(str(path), 1, 0x4, None, None, buf, None) == 0
    finally:
        if descriptor:
            _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            _kernel32.LocalFree.restype = ctypes.c_void_p
            _kernel32.LocalFree(descriptor)


def _grant_tree(root: Path, sid: ctypes.c_void_p, mask: int) -> bool:
    if not _grant_container(root, sid, mask):
        return False
    for path in _integrity_paths(root):
        if path == root:
            continue
        if not _grant_container(path, sid, mask):
            return False
    return True


def _runtime_roots(argv: list[str]) -> list[Path]:
    """Directories the AppContainer must read for argv[0] to start.

    A venv ``python.exe`` lives under ``Scripts/`` (or ``bin/``) while
    ``pyvenv.cfg`` sits on the venv root one level up. Granting only
    ``Scripts/`` and the base ``home=`` interpreter left that cfg
    unreadable → ``failed to locate pyvenv.cfg: Access is denied.``
    """
    exe = Path(argv[0]).resolve() if argv else Path(sys.executable).resolve()
    roots = [exe.parent]
    for cfg in (exe.parent / "pyvenv.cfg", exe.parent.parent / "pyvenv.cfg"):
        try:
            text = cfg.read_text(encoding="utf-8")
        except OSError:
            continue
        # Venv root (contains pyvenv.cfg + Lib/site-packages).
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


def _argv_is_python(argv: list[str]) -> bool:
    if not argv:
        return False
    name = Path(str(argv[0])).name.lower()
    return name in {
        "python",
        "python.exe",
        "python3",
        "python3.exe",
        "pythonw",
        "pythonw.exe",
        "py",
        "py.exe",
    }


def _grant_python_runtime(sid: ctypes.c_void_p, argv: list[str]) -> bool:
    """Let the AppContainer read the interpreter. The linked project is not modified."""
    text = _sid_text(sid)
    roots = _runtime_roots(argv)
    if not text or not roots:
        return False
    try:
        from config import data_root

        marker = data_root() / "coding_v2" / "appcontainer-runtime.txt"
    except Exception:
        marker = Path(tempfile.gettempdir()) / "prometheus-coding" / "appcontainer-runtime.txt"
    token = text + "\n" + "\n".join(str(root) for root in roots)
    try:
        if marker.is_file() and marker.read_text(encoding="utf-8") == token:
            return True
    except OSError:
        pass
    for root in roots:
        cmd = ["icacls", str(root), "/grant", f"*{text}:(OI)(CI)(RX)", "/T", "/C", "/Q"]
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return False
        if done.returncode != 0:
            return False
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(token, encoding="utf-8")
    except OSError:
        pass
    return True


class _ContainedProcess:
    """A CreateProcess handle pair with the poll/kill/pipe surface spawn_limited uses."""

    def __init__(self, process, thread, pid: int, stdout, stderr, stdin):
        self._handle = process
        self._main_thread = thread
        self.pid = pid
        self.stdout = stdout
        self.stderr = stderr
        self.stdin = stdin
        self.returncode: int | None = None

    def poll(self):
        if self.returncode is not None:
            return self.returncode
        if _kernel32 is None:
            return None
        code = wintypes.DWORD()
        _kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        _kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        if not _kernel32.GetExitCodeProcess(self._handle, ctypes.byref(code)):
            return None
        if int(code.value) == 259:
            return None
        self.returncode = int(code.value)
        return self.returncode

    def kill(self) -> None:
        if _kernel32 is None:
            return
        _kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        _kernel32.TerminateProcess.restype = wintypes.BOOL
        _kernel32.TerminateProcess(self._handle, 1)
        self.poll()

    def wait(self, timeout: float | None = None):
        if _kernel32 is None:
            return None
        millis = 0xFFFFFFFF if timeout is None else max(0, int(timeout * 1000))
        _kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        _kernel32.WaitForSingleObject(self._handle, millis)
        return self.poll()


def _as_handle_int(handle) -> int:
    value = getattr(handle, "value", handle)
    return int(value)


def _pipe_text(handle, scratch: Path | None, root: Path | None, *, write: bool = False):
    import io
    import msvcrt

    flag = os.O_WRONLY | os.O_BINARY if write else os.O_RDONLY | os.O_BINARY
    fd = msvcrt.open_osfhandle(_as_handle_int(handle), flag)
    stream = io.FileIO(fd, "w" if write else "r", closefd=True)
    buffered = io.BufferedWriter(stream) if write else io.BufferedReader(stream)
    raw = io.TextIOWrapper(buffered, encoding="utf-8", errors="replace")
    if scratch is None or root is None:
        return raw
    return _RemappedText(raw, scratch, root)


class _RemappedText:
    """Show scratch paths as the real workspace so a traceback names the project file."""

    def __init__(self, raw, scratch: Path, root: Path):
        self._raw = raw
        self._pairs = (
            (str(scratch), str(root)),
            (str(scratch).replace("\\", "/"), str(root).replace("\\", "/")),
        )

    def read(self, size: int = -1) -> str:
        return self._remap(self._raw.read(size))

    def write(self, text: str) -> int:
        return self._raw.write(text)

    def close(self) -> None:
        self._raw.close()

    def _remap(self, text: str) -> str:
        for src, dest in self._pairs:
            text = text.replace(src, dest)
        return text


def _inheritable_nul():
    if _kernel32 is None:
        return None
    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
    handle = _kernel32.CreateFileW("NUL", 0x80000000, 1, None, 3, 0, None)
    if int(handle) == -1 or not handle:
        return None
    _kernel32.SetHandleInformation(handle, 1, 1)
    return handle


def _inheritable_pipe():
    if _kernel32 is None:
        return None, None
    read_h = wintypes.HANDLE()
    write_h = wintypes.HANDLE()

    class _Security(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL)]

    sec = _Security()
    sec.nLength = ctypes.sizeof(_Security)
    sec.bInheritHandle = 1
    _kernel32.CreatePipe.argtypes = [
        ctypes.POINTER(wintypes.HANDLE),
        ctypes.POINTER(wintypes.HANDLE),
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _kernel32.CreatePipe.restype = wintypes.BOOL
    if not _kernel32.CreatePipe(ctypes.byref(read_h), ctypes.byref(write_h), ctypes.byref(sec), 0):
        return None, None
    return read_h, write_h


def _popen_appcontainer(argv: list[str], cwd: Path, env: dict[str, str], sid: ctypes.c_void_p, stdin_text: str | None, scratch: Path, root: Path):
    """Start a suspended AppContainer process. None means the network block was not armed."""
    if _kernel32 is None or not sid or not sid.value:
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

    out_read, out_write = _inheritable_pipe()
    err_read, err_write = _inheritable_pipe()
    if stdin_text is None:
        in_read = _inheritable_nul()
        in_write = None
    else:
        in_read, in_write = _inheritable_pipe()
    if not out_read or not err_read or not in_read:
        return None
    # The child inherits the write ends. The parent keeps the read ends.
    _kernel32.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
    _kernel32.SetHandleInformation(out_read, 1, 0)
    _kernel32.SetHandleInformation(err_read, 1, 0)
    if in_write:
        _kernel32.SetHandleInformation(in_write, 1, 0)

    size = ctypes.c_size_t(0)
    _kernel32.InitializeProcThreadAttributeList.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    _kernel32.InitializeProcThreadAttributeList.restype = wintypes.BOOL
    _kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
    attributes = ctypes.create_string_buffer(size.value)
    if not _kernel32.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)):
        return None
    caps = _SecurityCapabilities()
    caps.AppContainerSid = sid
    caps.CapabilityCount = 0
    _kernel32.UpdateProcThreadAttribute.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    _kernel32.UpdateProcThreadAttribute.restype = wintypes.BOOL
    if not _kernel32.UpdateProcThreadAttribute(
        attributes, 0, 0x20009, ctypes.byref(caps), ctypes.sizeof(caps), None, None
    ):
        return None
    startup = _StartupInfoExW()
    startup.StartupInfo.cb = ctypes.sizeof(_StartupInfoExW)
    startup.StartupInfo.dwFlags = 0x00000100
    startup.StartupInfo.hStdInput = in_read
    startup.StartupInfo.hStdOutput = out_write
    startup.StartupInfo.hStdError = err_write
    startup.lpAttributeList = ctypes.cast(attributes, ctypes.c_void_p)
    info = _ProcessInfo()
    command = ctypes.create_unicode_buffer(subprocess.list2cmdline([str(part) for part in argv]))
    env_blob = "\0".join(f"{key}={value}" for key, value in env.items()) + "\0\0"
    environment = ctypes.create_unicode_buffer(env_blob)
    _kernel32.CreateProcessW.argtypes = [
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
    _kernel32.CreateProcessW.restype = wintypes.BOOL
    created = _kernel32.CreateProcessW(
        None,
        command,
        None,
        None,
        True,
        0x00080000 | 0x08000000 | 0x00000400 | _CREATE_SUSPENDED,
        ctypes.cast(environment, ctypes.c_void_p),
        str(cwd),
        ctypes.byref(startup),
        ctypes.byref(info),
    )
    _kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    _kernel32.DeleteProcThreadAttributeList(attributes)
    _kernel32.CloseHandle(out_write)
    _kernel32.CloseHandle(err_write)
    _kernel32.CloseHandle(in_read)
    if not created:
        if in_write:
            _kernel32.CloseHandle(in_write)
        return None
    return _ContainedProcess(
        info.hProcess,
        info.hThread,
        int(info.dwProcessId),
        _pipe_text(out_read, scratch, root),
        _pipe_text(err_read, scratch, root),
        _pipe_text(in_write, None, None, write=True) if in_write else None,
    )


def _integrity_paths(root: Path) -> list[Path]:
    skip = {".git", "node_modules", "__pycache__", ".venv", "venv"}
    try:
        from tools.workspace_io import linked_dir
    except Exception:
        linked_dir = None
    paths = [root]
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name in skip:
                        continue
                    if linked_dir is not None and linked_dir(entry.path):
                        continue
                    child = Path(entry.path)
                    stack.append(child)
                    paths.append(child)
                    continue
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                continue
            paths.append(Path(entry.path))
    return paths


def _set_integrity_label(path: Path, sid_text: str) -> bool:
    if _kernel32 is None:
        return False
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    label_sid = ctypes.c_void_p()
    adv.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    adv.ConvertStringSidToSidW.restype = wintypes.BOOL
    if not adv.ConvertStringSidToSidW(sid_text, ctypes.byref(label_sid)):
        return False
    try:
        acl = ctypes.create_string_buffer(256)
        adv.InitializeAcl.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
        adv.InitializeAcl.restype = wintypes.BOOL
        adv.AddMandatoryAce.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
        ]
        adv.AddMandatoryAce.restype = wintypes.BOOL
        adv.SetNamedSecurityInfoW.argtypes = [
            wintypes.LPWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        adv.SetNamedSecurityInfoW.restype = wintypes.DWORD
        if not adv.InitializeAcl(acl, ctypes.sizeof(acl), 2):
            return False
        # OBJECT_INHERIT | CONTAINER_INHERIT, SYSTEM_MANDATORY_LABEL_NO_WRITE_UP.
        if not adv.AddMandatoryAce(acl, 2, 0x3, 0x1, label_sid):
            return False
        error = adv.SetNamedSecurityInfoW(str(path), 1, 0x10, None, None, None, acl)
        return error == 0
    finally:
        _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        _kernel32.LocalFree.restype = ctypes.c_void_p
        _kernel32.LocalFree(label_sid)


def _drop_integrity(proc: subprocess.Popen) -> bool:
    """Lower a suspended process to low integrity. False means it must not be resumed."""
    if _kernel32 is None:
        return False
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    token = wintypes.HANDLE()
    _kernel32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    _kernel32.OpenProcessToken.restype = wintypes.BOOL
    handle = getattr(proc, "_handle", None)
    if handle is None:
        return False
    if not _kernel32.OpenProcessToken(wintypes.HANDLE(_as_handle_int(handle)), 0x0080 | 0x0008, ctypes.byref(token)):
        return False
    label_sid = ctypes.c_void_p()
    adv.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    adv.ConvertStringSidToSidW.restype = wintypes.BOOL
    if not adv.ConvertStringSidToSidW(_LOW_INTEGRITY, ctypes.byref(label_sid)):
        _kernel32.CloseHandle(token)
        return False

    class _SidAttributes(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

    class _MandatoryLabel(ctypes.Structure):
        _fields_ = [("Label", _SidAttributes)]

    try:
        mandatory = _MandatoryLabel()
        mandatory.Label.Sid = label_sid
        mandatory.Label.Attributes = 0x20
        adv.SetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        adv.SetTokenInformation.restype = wintypes.BOOL
        return bool(adv.SetTokenInformation(token, 25, ctypes.byref(mandatory), ctypes.sizeof(mandatory)))
    finally:
        _kernel32.CloseHandle(token)
        _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        _kernel32.LocalFree.restype = ctypes.c_void_p
        _kernel32.LocalFree(label_sid)


def _resume_suspended(proc) -> bool:
    thread = getattr(proc, "_main_thread", None)
    if thread and _kernel32 is not None:
        _kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
        _kernel32.ResumeThread.restype = wintypes.DWORD
        if _kernel32.ResumeThread(thread) != 0xFFFFFFFF:
            return True
    if _kernel32 is None or getattr(proc, "pid", None) is None:
        return False
    _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _kernel32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenThread.restype = wintypes.HANDLE
    _kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
    _kernel32.ResumeThread.restype = wintypes.DWORD

    class _ThreadEntry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ThreadID", wintypes.DWORD),
            ("th32OwnerProcessID", wintypes.DWORD),
            ("tpBasePri", ctypes.c_long),
            ("tpDeltaPri", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
        ]

    _kernel32.Thread32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ThreadEntry)]
    _kernel32.Thread32First.restype = wintypes.BOOL
    _kernel32.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ThreadEntry)]
    _kernel32.Thread32Next.restype = wintypes.BOOL
    for _ in range(10):
        snap = _kernel32.CreateToolhelp32Snapshot(0x4, 0)
        if not snap:
            time.sleep(0.01)
            continue
        entry = _ThreadEntry()
        entry.dwSize = ctypes.sizeof(_ThreadEntry)
        found = False
        try:
            if _kernel32.Thread32First(snap, ctypes.byref(entry)):
                while True:
                    if entry.th32OwnerProcessID == proc.pid:
                        thread = _kernel32.OpenThread(0x0002, False, entry.th32ThreadID)
                        if thread:
                            previous = _kernel32.ResumeThread(thread)
                            _kernel32.CloseHandle(thread)
                            if previous != 0xFFFFFFFF:
                                found = True
                                break
                    if not _kernel32.Thread32Next(snap, ctypes.byref(entry)):
                        break
        finally:
            _kernel32.CloseHandle(snap)
        if found:
            return True
        time.sleep(0.01)
    return False


def _sandbox_blocked(message: str) -> dict[str, Any]:
    return {
        "ok": False,
        "returncode": -1,
        "stdout": "",
        "stderr": "",
        "error": message,
        "containment": "blocked",
        "timed_out": False,
        "cancelled": False,
    }


def _assign_job(job, proc: subprocess.Popen) -> bool:
    if not job or _kernel32 is None:
        return False
    try:
        handle = getattr(proc, "_handle", None)
        if handle is None:
            return False
        return bool(_kernel32.AssignProcessToJobObject(job, wintypes.HANDLE(_as_handle_int(handle))))
    except Exception:
        return False


def _close_job(job) -> None:
    if job and _kernel32 is not None:
        try:
            _kernel32.CloseHandle(job)
        except Exception:
            pass


def _release_job_handle(holder: list[Any]) -> None:
    """Close ``holder[0]`` once and clear it when that close returns.

    Same contract as ``spawn_limited``'s ``_release_job``. ``_close_job`` is
    the success close. When that call raises before ``CloseHandle``,
    ``CloseHandle`` runs once and the exception still propagates. A returned
    ``_close_job`` does not close the handle again. When that ``CloseHandle``
    also fails, the handle stays in ``holder[0]``.
    """
    if not holder:
        return
    held = holder[0]
    if not held:
        return
    closed = False
    try:
        _close_job(held)
        closed = True
    finally:
        if not closed and _kernel32 is not None:
            try:
                _kernel32.CloseHandle(held)
                closed = True
            except Exception:
                closed = False
        if closed:
            holder[0] = None


def _kill_proc(proc: subprocess.Popen) -> None:
    try:
        proc.kill()
    except Exception:
        pass
    try:
        proc.wait(timeout=2)
    except Exception:
        pass


def _cancelled(run_id: Optional[str]) -> bool:
    """True when this spawn's latch is set.

    An explicit run id and the current run are both checked. No id at all
    is not a stop: a missing argument does not cancel the child.
    """
    ids: list[str] = []
    if run_id:
        ids.append(run_id)
    try:
        from agents.run_control import current_run_id, is_cancelled

        current = current_run_id()
        if current and current not in ids:
            ids.append(current)
        if not ids:
            return False
        return any(bool(is_cancelled(rid)) for rid in ids)
    except Exception:
        return False


def _stopped_spawn_reason(run_id: Optional[str]) -> Optional[str]:
    """Why this spawn must not start, or None when it may.

    An explicit run id and the current run are both checked. No id at all is
    not a stop: the user sandbox, workspace Run, and tests pass none.
    """
    ids: list[str] = []
    if run_id:
        ids.append(run_id)
    try:
        from agents.run_control import current_run_id, stop_reason

        current = current_run_id()
        if current and current not in ids:
            ids.append(current)
        for rid in ids:
            halt = stop_reason(rid)
            if halt:
                return halt
    except Exception:
        return None
    return None


def spawn_limited(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout_sec: float,
    stdin_text: str | None = None,
    run_id: Optional[str] = None,
    max_output: int = 2_000_000,
    active_process_limit: int | None = None,
    job_memory_bytes: int | None = None,
    require_job: bool = False,
) -> dict[str, Any]:
    """
    Run argv with cwd, a stripped env supplied by the caller, and a timeout.

    Stdout and stderr are kept up to max_output characters. The rest is discarded
    so a long print cannot fill memory, and the kept text ends with a truncated note.
    """
    from tools.win_subprocess import popen_hidden

    halt = _stopped_spawn_reason(run_id)
    if halt:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": halt,
            "containment": "none",
            "timed_out": False,
            "cancelled": True,
        }
    if require_job:
        from config import sandbox_enforced

        if not sandbox_enforced():
            return _sandbox_blocked("The sandbox is off, so the process was not started.")
    job = _open_kill_job(
        active_process_limit=active_process_limit,
        job_memory_bytes=job_memory_bytes,
    )
    if require_job and not job:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": "The process job could not be assigned.",
            "containment": "blocked",
            "timed_out": False,
            "cancelled": False,
        }
    containment = "job" if job else "subprocess"
    proc: subprocess.Popen | None = None
    script_scratch: Path | None = None
    script_root: Path | None = None
    owned_script_scratch = False

    def _release_job() -> None:
        nonlocal job
        # Hold the handle until a close returns. Clearing it first drops the
        # only reference when _close_job raises before CloseHandle, and the
        # finally close cannot retry. A returned _close_job is the one close.
        # The fallback runs only when that call does not return, so the
        # success path does not close the handle twice.
        held = job
        if not held:
            return
        closed = False
        try:
            _close_job(held)
            closed = True
        finally:
            if not closed and _kernel32 is not None:
                try:
                    _kernel32.CloseHandle(held)
                    closed = True
                except Exception:
                    closed = False
            if closed:
                job = None

    try:
        child_argv = list(argv)
        child_cwd = cwd
        # AppContainer + ACL grants are for the Python interpreter (venv
        # pyvenv.cfg / site-packages). Node already jails via --permission and
        # typically lives under Program Files where AppContainer grants fail
        # without elevation — keep the Job Object only for non-Python.
        if require_job and _argv_is_python(argv):
            script_root = Path(cwd).resolve()
            # Snippet sandbox already owns a throwaway tree (PROMETHEUS_SANDBOX=1).
            # Arm it in place: a second copy would make absolute paths under the
            # planted scratch look outside the jail (hard-link / symlink oracles).
            # Workspace Run still copies so the linked project is never labeled.
            if str(env.get("PROMETHEUS_SANDBOX") or "") == "1":
                script_scratch = script_root
            else:
                script_scratch = _prepare_script_scratch(script_root)
                owned_script_scratch = script_scratch is not None
            if script_scratch is None or not _arm_low_workspace(script_scratch):
                if owned_script_scratch:
                    _discard_script_scratch(script_scratch)
                return _sandbox_blocked("The workspace sandbox could not be armed.")
            container = _appcontainer_sid()
            child_argv = (
                list(argv)
                if not owned_script_scratch
                else _retarget_argv(argv, script_root, script_scratch)
            )
            if (
                container is None
                or not _grant_tree(script_scratch, container, _FILE_ALL_ACCESS)
                or not _grant_python_runtime(container, child_argv)
            ):
                if owned_script_scratch:
                    _discard_script_scratch(script_scratch)
                return _sandbox_blocked("The network sandbox could not be armed.")
            child_cwd = script_scratch
            env = dict(env)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["TEMP"] = str(script_scratch)
            env["TMP"] = str(script_scratch)
        if script_scratch is not None:
            proc = _popen_appcontainer(
                child_argv,
                Path(child_cwd),
                env,
                _appcontainer_sid(),
                stdin_text,
                script_scratch,
                script_root,
            )
            if proc is None:
                return _sandbox_blocked("The network sandbox could not be armed.")
        else:
            proc = popen_hidden(
                child_argv,
                stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                cwd=str(child_cwd),
            )
        if script_scratch is not None and not _drop_integrity(proc):
            _kill_proc(proc)
            for stream in (proc.stdout, proc.stderr, proc.stdin):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
            try:
                _release_job()
            except Exception:
                pass
            return _sandbox_blocked("The process integrity level could not be lowered.")
        if job and not _assign_job(job, proc):
            if require_job:
                # Close the unused job first so a raising _close_job still
                # CloseHandles once; then reap the child that never joined.
                close_err: BaseException | None = None
                try:
                    _release_job()
                except BaseException as exc:
                    close_err = exc
                _kill_proc(proc)
                for stream in (proc.stdout, proc.stderr, proc.stdin):
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass
                if close_err is not None:
                    raise close_err
                return {
                    "ok": False,
                    "returncode": -1,
                    "stdout": "",
                    "stderr": "",
                    "error": "The process job could not be assigned.",
                    "containment": "blocked",
                    "timed_out": False,
                    "cancelled": False,
                }
            containment = "subprocess"
            # Callers that do not require a job keep the child. A raising
            # _close_job still CloseHandles once.
            try:
                _release_job()
            except Exception:
                pass
        if script_scratch is not None and not _resume_suspended(proc):
            try:
                _release_job()
            except Exception:
                pass
            _kill_proc(proc)
            for stream in (proc.stdout, proc.stderr, proc.stdin):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
            return _sandbox_blocked("The sandboxed process could not be started.")
        if stdin_text is not None and proc.stdin is not None:
            try:
                proc.stdin.write(stdin_text)
                proc.stdin.close()
            except Exception:
                pass
        deadline = time.monotonic() + float(timeout_sec)
        limit = max(1, int(max_output))
        stdout_parts: list[str] = []
        stderr_parts: list[str] = []
        truncated = {"stdout": False, "stderr": False}

        def _read_capped(stream, sink: list[str], flag: str) -> None:
            if stream is None:
                return
            total = 0
            try:
                while True:
                    block = stream.read(8192)
                    if not block:
                        break
                    if total < limit:
                        room = limit - total
                        sink.append(block[:room])
                        total += min(len(block), room)
                        if len(block) > room:
                            truncated[flag] = True
                    else:
                        truncated[flag] = True
                    if truncated[flag]:
                        while stream.read(8192):
                            pass
                        break
            except Exception:
                return

        import threading

        out_thread = threading.Thread(target=_read_capped, args=(proc.stdout, stdout_parts, "stdout"), daemon=True)
        err_thread = threading.Thread(target=_read_capped, args=(proc.stderr, stderr_parts, "stderr"), daemon=True)
        out_thread.start()
        err_thread.start()
        timed_out = False
        cancelled = False
        poll_error = ""
        job_close_error: BaseException | None = None
        try:
            while proc.poll() is None:
                if _cancelled(run_id):
                    cancelled = True
                    # Close the job before pipe teardown. TerminateProcess on a
                    # shell leaves the process it started, and that grandchild
                    # holds the stdout pipe until it exits.
                    try:
                        _release_job()
                    except BaseException as exc:
                        job_close_error = exc
                    _kill_proc(proc)
                    break
                if time.monotonic() >= deadline:
                    timed_out = True
                    # Close the job before pipe teardown. TerminateProcess on a
                    # shell leaves the process it started, and that grandchild
                    # can still write after the deadline. This is a timeout:
                    # cancelled stays false.
                    try:
                        _release_job()
                    except BaseException as exc:
                        job_close_error = exc
                    _kill_proc(proc)
                    break
                time.sleep(0.05)
        except Exception as e:
            poll_error = f"subprocess failed: {type(e).__name__}: {e}"
            # Close the job before pipe teardown. TerminateProcess on a
            # shell leaves the process it started, and that grandchild
            # holds the stdout pipe until it exits. This is a poll error:
            # timed_out and cancelled stay false.
            try:
                _release_job()
            except BaseException as exc:
                job_close_error = exc
            _kill_proc(proc)
        # A child can exit 0 in the same slice that Stop latches. That exit
        # is not a success. Kill only if this call's process is still alive.
        if not cancelled and not timed_out and not poll_error and _cancelled(run_id):
            cancelled = True
            try:
                _release_job()
            except BaseException as exc:
                job_close_error = exc
            if proc.poll() is None:
                _kill_proc(proc)
        out_thread.join(timeout=2)
        err_thread.join(timeout=2)
        # Normal exit: close the job before pipes (same grandchild rule).
        if job_close_error is None:
            try:
                _release_job()
            except BaseException as exc:
                job_close_error = exc
        for stream in (proc.stdout, proc.stderr, proc.stdin):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        if job_close_error is not None:
            raise job_close_error

        def _bounded(parts: list[str], hit: bool) -> str:
            text = "".join(parts)
            if not hit:
                return text
            marker = "\n…[truncated]…"
            keep = max(0, limit - len(marker))
            return text[:keep] + marker

        stdout = _bounded(stdout_parts, truncated["stdout"])
        stderr = _bounded(stderr_parts, truncated["stderr"])
        if poll_error or cancelled or timed_out:
            if cancelled:
                error = "Stopped by user."
            elif timed_out:
                error = f"timeout after {timeout_sec}s"
            else:
                error = poll_error
            return {
                "ok": False,
                "error": error,
                "stdout": stdout,
                "stderr": stderr,
                "returncode": -1,
                "timed_out": timed_out,
                "cancelled": cancelled,
                "containment": containment,
            }
        code = int(proc.returncode if proc.returncode is not None else -1)
        return {
            "ok": code == 0,
            "stdout": stdout,
            "stderr": stderr,
            "returncode": code,
            "error": None if code == 0 else (stderr or "").strip() or f"exited with code {code}",
            "timed_out": False,
            "cancelled": False,
            "containment": containment,
        }
    except Exception as e:
        # A raising _close_job must still surface after CloseHandle (no second kill).
        if "job close failed" in str(e):
            raise
        if proc is not None:
            _kill_proc(proc)
        return {
            "ok": False,
            "error": f"subprocess failed: {type(e).__name__}: {e}",
            "stdout": "",
            "stderr": "",
            "returncode": -1,
            "timed_out": False,
            "cancelled": False,
            "containment": containment,
        }
    finally:
        # Normal exit has not released yet. A job already released by cancel,
        # timeout, the poll error, or assign failure is a no-op, so this does
        # not close the handle twice.
        try:
            _release_job()
        except Exception:
            pass
        if script_scratch is not None and owned_script_scratch:
            try:
                if script_root is not None and proc is not None:
                    _sync_scratch_writes(script_scratch, script_root)
            finally:
                _discard_script_scratch(script_scratch)


def _clip(text: str) -> str:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + f"\n… truncated ({len(text)} chars)"


def run_sandboxed_code(
    language: str | None,
    code: str,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    *,
    run_id: Optional[str] = None,
    filename: str | None = None,
    office_dest: str | Path | None = None,
) -> dict[str, Any]:
    """
    Execute one snippet.

    Python uses the restricted worker (import allowlist, plot path).
    JavaScript uses Node's permission model inside a fresh directory.
    """
    text = (code or "").strip()
    if not text:
        return {"ok": False, "error": "no code provided"}
    if len(text.encode("utf-8")) > MAX_CODE_BYTES:
        return {"ok": False, "error": f"code exceeds {MAX_CODE_BYTES} bytes"}

    try:
        reject_escape(filename)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "language": normalize_language(language)}

    canonical = language_allowed(language)
    if canonical is None:
        shown = normalize_language(language) or language
        return {
            "ok": False,
            "error": f"interpreter {shown!r} is not allowed",
            "language": normalize_language(language),
        }

    t = clamp_timeout(timeout_sec)
    if canonical == "python":
        from tools.python_sandbox import run_sandboxed_python

        return run_sandboxed_python(
            text,
            timeout_sec=t,
            run_id=run_id,
            office_dest=Path(office_dest) if office_dest else None,
        )

    if not node_executable():
        return {
            "ok": False,
            "error": "Node.js is not on PATH. Install Node to run JavaScript.",
            "language": "javascript",
            "runtime": "Node",
        }

    name = filename or "main.js"
    scratch = Path(tempfile.mkdtemp(prefix="prometheus-sandbox-"))
    office_reports: list[dict[str, Any]] = []
    try:
        try:
            script = resolve_inside(scratch, name)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "language": "javascript"}
        script.parent.mkdir(parents=True, exist_ok=True)
        refused = _javascript_scratch_hard_link(scratch)
        if refused:
            return {
                "ok": False,
                "error": refused,
                "stdout": "",
                "stderr": "",
                "language": "javascript",
                "runtime": "Node",
                "network": False,
            }
        script.write_text(text, encoding="utf-8")
        spawned = spawn_limited(
            node_argv(script, scratch),
            cwd=scratch,
            env=_minimal_env(scratch),
            timeout_sec=t,
            run_id=run_id,
            # Resource caps for one snippet. Not a filesystem or network sandbox.
            active_process_limit=8,
            job_memory_bytes=512 * 1024 * 1024,
            require_job=True,
        )
        from tools.office_check import harvest_office_files

        office_reports = harvest_office_files(scratch, office_dest)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    stdout = _clip(spawned.get("stdout") or "")
    stderr = _clip(spawned.get("stderr") or "")
    result = {
        "ok": bool(spawned.get("ok")),
        "stdout": stdout,
        "stderr": stderr,
        "returncode": spawned.get("returncode", -1),
        "language": "javascript",
        "runtime": "Node",
        "network": False,
        "containment": spawned.get("containment") or "subprocess",
    }
    if spawned.get("error") and not spawned.get("ok"):
        result["error"] = spawned.get("error")
    from tools.office_check import merge_office_checks

    return merge_office_checks(result, office_reports)
