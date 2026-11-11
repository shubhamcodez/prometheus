"""Interactive PTY hosts for the chat terminal.

Windows uses ConPTY (CreatePseudoConsole) via ctypes — no extra package.
Unix uses the stdlib ``pty`` module. When neither works, callers fall back to
a plain stdin/stdout pipe session (not a real terminal).
"""
from __future__ import annotations

import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional


@dataclass
class PtyOpenResult:
    ok: bool
    host: Any = None
    backend: str = ""
    error: str = ""


def pty_forced_off() -> bool:
    raw = (os.environ.get("PROMETHEUS_FORCE_PIPE_SHELL") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def open_pty_host(
    argv: list[str],
    *,
    cwd: str | Path,
    cols: int = 80,
    rows: int = 24,
    env: Optional[dict[str, str]] = None,
) -> PtyOpenResult:
    """Start an interactive shell attached to a PTY when the OS allows it."""
    if pty_forced_off():
        return PtyOpenResult(ok=False, error="PTY forced off (PROMETHEUS_FORCE_PIPE_SHELL=1).")
    cols = max(20, min(int(cols or 80), 400))
    rows = max(5, min(int(rows or 24), 120))
    work = str(Path(cwd))
    if sys.platform == "win32":
        return _open_conpty(argv, cwd=work, cols=cols, rows=rows, env=env)
    return _open_unix_pty(argv, cwd=work, cols=cols, rows=rows, env=env)


class _BasePtyHost:
    backend = ""

    def __init__(self, *, cols: int, rows: int) -> None:
        self.cols = cols
        self.rows = rows
        self._lock = threading.Lock()
        self._closed = False

    def write(self, data: bytes) -> None:
        raise NotImplementedError

    def read_available(self, max_bytes: int = 65536) -> bytes:
        raise NotImplementedError

    def resize(self, cols: int, rows: int) -> bool:
        raise NotImplementedError

    def poll(self) -> Optional[int]:
        raise NotImplementedError

    def kill(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        self.kill()


def _open_unix_pty(
    argv: list[str],
    *,
    cwd: str,
    cols: int,
    rows: int,
    env: Optional[dict[str, str]],
) -> PtyOpenResult:
    import pty
    import subprocess

    try:
        master, slave = pty.openpty()
    except (OSError, AttributeError) as exc:
        return PtyOpenResult(ok=False, error=f"openpty failed: {exc}")
    try:
        import fcntl
        import termios

        winsize = _pack_winsize(rows, cols)
        fcntl.ioctl(slave, termios.TIOCSWINSZ, winsize)
    except Exception:
        pass
    child_env = dict(os.environ if env is None else env)
    child_env.setdefault("TERM", "xterm-256color")
    try:
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            env=child_env,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            start_new_session=True,
            close_fds=True,
        )
    except Exception as exc:
        try:
            os.close(master)
        except OSError:
            pass
        try:
            os.close(slave)
        except OSError:
            pass
        return PtyOpenResult(ok=False, error=str(exc))
    try:
        os.close(slave)
    except OSError:
        pass
    try:
        import fcntl as _fcntl

        flags = _fcntl.fcntl(master, _fcntl.F_GETFL)
        _fcntl.fcntl(master, _fcntl.F_SETFL, flags | os.O_NONBLOCK)
    except Exception:
        pass
    host = _UnixPtyHost(proc=proc, master=master, cols=cols, rows=rows)
    return PtyOpenResult(ok=True, host=host, backend="unix_pty")


def _pack_winsize(rows: int, cols: int) -> bytes:
    import struct

    return struct.pack("HHHH", rows, cols, 0, 0)


class _UnixPtyHost(_BasePtyHost):
    backend = "unix_pty"

    def __init__(self, *, proc: Any, master: int, cols: int, rows: int) -> None:
        super().__init__(cols=cols, rows=rows)
        self._proc = proc
        self._master = master

    def write(self, data: bytes) -> None:
        if self._closed or not data:
            return
        view = memoryview(data)
        while view:
            try:
                n = os.write(self._master, view)
            except InterruptedError:
                continue
            except OSError:
                return
            if n <= 0:
                return
            view = view[n:]

    def read_available(self, max_bytes: int = 65536) -> bytes:
        if self._closed:
            return b""
        chunks: list[bytes] = []
        budget = max(1, int(max_bytes))
        while budget > 0:
            try:
                chunk = os.read(self._master, min(8192, budget))
            except BlockingIOError:
                break
            except InterruptedError:
                continue
            except OSError:
                break
            if not chunk:
                break
            chunks.append(chunk)
            budget -= len(chunk)
            if len(chunk) < 8192:
                break
        return b"".join(chunks)

    def resize(self, cols: int, rows: int) -> bool:
        cols = max(20, min(int(cols or 80), 400))
        rows = max(5, min(int(rows or 24), 120))
        try:
            import fcntl
            import termios

            fcntl.ioctl(self._master, termios.TIOCSWINSZ, _pack_winsize(rows, cols))
            self.cols = cols
            self.rows = rows
            return True
        except Exception:
            return False

    def poll(self) -> Optional[int]:
        return self._proc.poll()

    def kill(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._proc.kill()
        except Exception:
            pass
        try:
            self._proc.wait(timeout=2)
        except Exception:
            pass
        try:
            os.close(self._master)
        except OSError:
            pass


def _winpty_console_host_ok() -> None:
    """QA-31: pywinpty's conpty.dll needs OpenConsole.exe beside it; fail fast if missing."""
    import winpty

    folder = Path(winpty.__file__).resolve().parent
    if (folder / "conpty.dll").is_file() and not (folder / "OpenConsole.exe").is_file():
        raise RuntimeError("pywinpty OpenConsole.exe missing next to conpty.dll")


def _survives_startup(host: Any, wait_s: float = 0.6) -> bool:
    """A shell that dies within the first moments is a broken console host, not a session."""
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if host.poll() is not None:
            return False
        time.sleep(0.05)
    return True


def _open_conpty(
    argv: list[str],
    *,
    cwd: str,
    cols: int,
    rows: int,
    env: Optional[dict[str, str]],
) -> PtyOpenResult:
    # Prefer pywinpty (real ConPTY). Fall back to a ctypes CreatePseudoConsole host.
    try:
        _winpty_console_host_ok()
        host = _WinptyHost(argv, cwd=cwd, cols=cols, rows=rows, env=env)
        if not _survives_startup(host):
            host.close()
            raise RuntimeError("winpty shell exited during startup")
        return PtyOpenResult(ok=True, host=host, backend="conpty")
    except Exception as winpty_exc:
        winpty_err = str(winpty_exc)
    try:
        host = _ConPtyHost(argv, cwd=cwd, cols=cols, rows=rows, env=env)
        return PtyOpenResult(ok=True, host=host, backend="conpty_ctypes")
    except OSError as exc:
        return PtyOpenResult(
            ok=False,
            error=f"ConPTY unavailable (winpty: {winpty_err}; ctypes: {exc})",
        )
    except Exception as exc:
        return PtyOpenResult(
            ok=False,
            error=f"ConPTY failed (winpty: {winpty_err}; ctypes: {exc})",
        )


class _WinptyHost(_BasePtyHost):
    """Windows ConPTY via the pywinpty package."""

    backend = "conpty"

    def __init__(
        self,
        argv: list[str],
        *,
        cwd: str,
        cols: int,
        rows: int,
        env: Optional[dict[str, str]],
    ) -> None:
        super().__init__(cols=cols, rows=rows)
        from winpty import PtyProcess

        child_env = dict(os.environ if env is None else env)
        child_env.setdefault("TERM", "xterm-256color")
        # dimensions are (rows, cols)
        self._proc = PtyProcess.spawn(
            argv,
            cwd=cwd or None,
            env=child_env,
            dimensions=(rows, cols),
        )
        self._buf = bytearray()
        self._buf_lock = threading.Lock()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        while not self._closed:
            try:
                chunk = self._proc.read(4096)
            except Exception:
                break
            if not chunk:
                if not self._proc.isalive():
                    break
                time.sleep(0.02)
                continue
            data = chunk.encode("utf-8", errors="replace") if isinstance(chunk, str) else bytes(chunk)
            with self._buf_lock:
                self._buf.extend(data)
                del self._buf[:-512_000]

    def write(self, data: bytes) -> None:
        if self._closed or not data:
            return
        try:
            self._proc.write(data.decode("utf-8", errors="replace"))
        except Exception:
            try:
                self._proc.write(data)
            except Exception:
                return

    def read_available(self, max_bytes: int = 65536) -> bytes:
        with self._buf_lock:
            if not self._buf:
                return b""
            n = min(len(self._buf), max(1, int(max_bytes)))
            out = bytes(self._buf[:n])
            del self._buf[:n]
            return out

    def resize(self, cols: int, rows: int) -> bool:
        cols = max(20, min(int(cols or 80), 400))
        rows = max(5, min(int(rows or 24), 120))
        try:
            self._proc.setwinsize(rows, cols)
            self.cols = cols
            self.rows = rows
            return True
        except Exception:
            return False

    def poll(self) -> Optional[int]:
        try:
            if self._proc.isalive():
                return None
            return int(getattr(self._proc, "exitstatus", 0) or 0)
        except Exception:
            return 0

    def kill(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._proc.terminate(force=True)
        except Exception:
            try:
                self._proc.close(force=True)
            except Exception:
                pass


class _ConPtyHost(_BasePtyHost):
    """Windows ConPTY (CreatePseudoConsole) session."""

    backend = "conpty"

    def __init__(
        self,
        argv: list[str],
        *,
        cwd: str,
        cols: int,
        rows: int,
        env: Optional[dict[str, str]],
    ) -> None:
        super().__init__(cols=cols, rows=rows)
        import ctypes
        from ctypes import wintypes

        self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._handles: list[int] = []
        self._hpcon = wintypes.HANDLE()
        self._proc_handle = wintypes.HANDLE()
        self._thread_handle = wintypes.HANDLE()
        self._attr_list = None
        self._our_write = None  # write into console input
        self._our_read = None  # read console output
        self._exit_code = None
        self._job = None
        self._k32.WriteFile.argtypes = [
            wintypes.HANDLE,
            wintypes.LPCVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPVOID,
        ]
        self._k32.WriteFile.restype = wintypes.BOOL
        self._k32.ReadFile.argtypes = [
            wintypes.HANDLE,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPVOID,
        ]
        self._k32.ReadFile.restype = wintypes.BOOL

        class SECURITY_ATTRIBUTES(ctypes.Structure):
            _fields_ = [
                ("nLength", wintypes.DWORD),
                ("lpSecurityDescriptor", wintypes.LPVOID),
                ("bInheritHandle", wintypes.BOOL),
            ]

        sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)

        # Pipe for console input: ConPTY reads from read_end; we write to write_end.
        h_con_in_read = wintypes.HANDLE()
        h_con_in_write = wintypes.HANDLE()
        # Pipe for console output: ConPTY writes to write_end; we read from read_end.
        h_con_out_read = wintypes.HANDLE()
        h_con_out_write = wintypes.HANDLE()

        if not self._k32.CreatePipe(
            ctypes.byref(h_con_in_read), ctypes.byref(h_con_in_write), ctypes.byref(sa), 0
        ):
            raise OSError(ctypes.get_last_error(), "CreatePipe input")
        if not self._k32.CreatePipe(
            ctypes.byref(h_con_out_read), ctypes.byref(h_con_out_write), ctypes.byref(sa), 0
        ):
            self._close_handle(h_con_in_read)
            self._close_handle(h_con_in_write)
            raise OSError(ctypes.get_last_error(), "CreatePipe output")

        # Our ends must not be inherited; ConPTY ends are duplicated inside CreatePseudoConsole.
        self._set_inherit(h_con_in_write, False)
        self._set_inherit(h_con_out_read, False)

        class COORD(ctypes.Structure):
            _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]

        size = COORD(cols, rows)
        CreatePseudoConsole = self._k32.CreatePseudoConsole
        CreatePseudoConsole.argtypes = [
            COORD,
            wintypes.HANDLE,
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        CreatePseudoConsole.restype = wintypes.HRESULT
        hr = CreatePseudoConsole(size, h_con_in_read, h_con_out_write, 0, ctypes.byref(self._hpcon))
        # ConPTY duplicated the handles it needs; close the originals we passed in.
        self._close_handle(h_con_in_read)
        self._close_handle(h_con_out_write)
        if hr != 0:
            self._close_handle(h_con_in_write)
            self._close_handle(h_con_out_read)
            raise OSError(hr, "CreatePseudoConsole")

        self._our_write = h_con_in_write
        self._our_read = h_con_out_read
        self._handles.extend(
            [
                self._handle_value(h_con_in_write),
                self._handle_value(h_con_out_read),
                self._handle_value(self._hpcon),
            ]
        )

        self._spawn(argv, cwd=cwd, env=env)

        # Reader thread fills a byte buffer so poll/read stay non-blocking for the API.
        self._buf = bytearray()
        self._buf_lock = threading.Lock()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _set_inherit(self, handle: Any, inherit: bool) -> None:
        import ctypes
        from ctypes import wintypes

        HANDLE_FLAG_INHERIT = 0x00000001
        if not self._k32.SetHandleInformation(handle, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT if inherit else 0):
            raise OSError(ctypes.get_last_error(), "SetHandleInformation")

    def _handle_value(self, handle: Any) -> int:
        if handle is None:
            return 0
        value = getattr(handle, "value", handle)
        if value is None:
            return 0
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0

    def _close_handle(self, handle: Any) -> None:
        try:
            if self._handle_value(handle):
                self._k32.CloseHandle(handle)
        except Exception:
            pass

    def _spawn(self, argv: list[str], *, cwd: str, env: Optional[dict[str, str]]) -> None:
        import ctypes
        from ctypes import wintypes

        # STARTUPINFOEXW + PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE
        PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016
        EXTENDED_STARTUPINFO_PRESENT = 0x00080000
        CREATE_UNICODE_ENVIRONMENT = 0x00000400

        class STARTUPINFOW(ctypes.Structure):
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
                ("lpReserved2", ctypes.POINTER(wintypes.BYTE)),
                ("hStdInput", wintypes.HANDLE),
                ("hStdOutput", wintypes.HANDLE),
                ("hStdError", wintypes.HANDLE),
            ]

        class STARTUPINFOEXW(ctypes.Structure):
            _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]

        class PROCESS_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("hProcess", wintypes.HANDLE),
                ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD),
                ("dwThreadId", wintypes.DWORD),
            ]

        size = ctypes.c_size_t(0)
        self._k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        buf = (ctypes.c_byte * size.value)()
        self._attr_list = buf
        if not self._k32.InitializeProcThreadAttributeList(buf, 1, 0, ctypes.byref(size)):
            raise OSError(ctypes.get_last_error(), "InitializeProcThreadAttributeList")
        # Windows copies sizeof(HPCON) from lpValue. Official samples pass the HPCON
        # handle bits as the PVOID (not &hPC); ctypes needs an explicit c_void_p.
        self._k32.UpdateProcThreadAttribute.argtypes = [
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.LPVOID,
            ctypes.c_size_t,
            wintypes.LPVOID,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        self._k32.UpdateProcThreadAttribute.restype = wintypes.BOOL
        ctypes.set_last_error(0)
        if not self._k32.UpdateProcThreadAttribute(
            buf,
            0,
            PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE,
            ctypes.c_void_p(self._handle_value(self._hpcon)),
            ctypes.sizeof(wintypes.HANDLE),
            None,
            None,
        ):
            raise OSError(ctypes.get_last_error(), "UpdateProcThreadAttribute")

        siex = STARTUPINFOEXW()
        siex.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
        siex.lpAttributeList = ctypes.cast(buf, ctypes.c_void_p)
        # The pseudoconsole attribute is not enough. Without STARTF_USESTDHANDLES
        # the client attaches to the parent console, writes its prompt there, and
        # exits (cmd /k and powershell -NoExit both do). The ConPTY pipe keeps only
        # the two mode sequences. Invalid standard handles keep the client on this
        # ConPTY. Do not close the HPCON here; kill() closes it once.
        STARTF_USESTDHANDLES = 0x00000100
        invalid = wintypes.HANDLE(ctypes.c_void_p(-1).value)
        siex.StartupInfo.dwFlags = STARTF_USESTDHANDLES
        siex.StartupInfo.hStdInput = invalid
        siex.StartupInfo.hStdOutput = invalid
        siex.StartupInfo.hStdError = invalid

        pi = PROCESS_INFORMATION()
        # CreateProcessW may write to the command line buffer — must be mutable.
        cmdline = ctypes.create_unicode_buffer(subprocess_list2cmdline(argv))
        env_block = _env_block(env)
        flags = EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT
        ok = self._k32.CreateProcessW(
            None,
            cmdline,
            None,
            None,
            False,
            flags,
            env_block,
            ctypes.c_wchar_p(cwd) if cwd else None,
            ctypes.byref(siex),
            ctypes.byref(pi),
        )
        if not ok:
            raise OSError(ctypes.get_last_error(), "CreateProcessW")
        self._proc_handle = pi.hProcess
        self._thread_handle = pi.hThread
        self._pid = int(pi.dwProcessId)
        # TerminateProcess on this process leaves the Python it started.
        # A kill-on-close job around the direct process reaps that grandchild
        # when the job handle is closed once from kill().
        self._assign_kill_job()

    def _assign_kill_job(self) -> None:
        from tools.code_exec import _assign_job, _open_kill_job, _release_job_handle

        class _JobProc:
            def __init__(self, handle: int) -> None:
                self._handle = handle

        job = _open_kill_job()
        if job is not None and _assign_job(job, _JobProc(self._handle_value(self._proc_handle))):
            self._job = job
            return
        # The process is not in the job. Close the handle and leave it off
        # this host. A raising _close_job still CloseHandles once. Do not
        # kill or close the pipes here.
        holder = [job]
        try:
            _release_job_handle(holder)
        finally:
            self._job = holder[0]

    def _release_kill_job(self) -> None:
        # Hold the handle until a close returns. Clearing it first drops the
        # only reference when _close_job raises before CloseHandle, and kill
        # cannot retry. A returned _close_job is the one close. This stays
        # before the pipes.
        from tools.code_exec import _release_job_handle

        holder = [getattr(self, "_job", None)]
        try:
            _release_job_handle(holder)
        finally:
            self._job = holder[0]

    def _read_loop(self) -> None:
        import ctypes
        from ctypes import wintypes

        buf = ctypes.create_string_buffer(4096)
        read = wintypes.DWORD(0)
        while not self._closed:
            ok = self._k32.ReadFile(self._our_read, buf, 4096, ctypes.byref(read), None)
            if not ok or read.value == 0:
                break
            with self._buf_lock:
                self._buf.extend(buf.raw[: read.value])
                del self._buf[:-512_000]

    def write(self, data: bytes) -> None:
        if self._closed or not data:
            return
        import ctypes
        from ctypes import wintypes

        written = wintypes.DWORD(0)
        view = memoryview(data)
        while view:
            chunk = bytes(view[:4096])
            ok = self._k32.WriteFile(self._our_write, chunk, len(chunk), ctypes.byref(written), None)
            if not ok:
                return
            view = view[written.value :]

    def read_available(self, max_bytes: int = 65536) -> bytes:
        with self._buf_lock:
            if not self._buf:
                return b""
            n = min(len(self._buf), max(1, int(max_bytes)))
            out = bytes(self._buf[:n])
            del self._buf[:n]
            return out

    def resize(self, cols: int, rows: int) -> bool:
        import ctypes
        from ctypes import wintypes

        cols = max(20, min(int(cols or 80), 400))
        rows = max(5, min(int(rows or 24), 120))

        class COORD(ctypes.Structure):
            _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]

        ResizePseudoConsole = self._k32.ResizePseudoConsole
        ResizePseudoConsole.argtypes = [wintypes.HANDLE, COORD]
        ResizePseudoConsole.restype = wintypes.HRESULT
        hr = ResizePseudoConsole(self._hpcon, COORD(cols, rows))
        if hr != 0:
            return False
        self.cols = cols
        self.rows = rows
        return True

    def poll(self) -> Optional[int]:
        import ctypes
        from ctypes import wintypes

        if self._exit_code is not None:
            return self._exit_code
        code = wintypes.DWORD(0)
        if not self._k32.GetExitCodeProcess(self._proc_handle, ctypes.byref(code)):
            return None
        STILL_ACTIVE = 259
        if int(code.value) == STILL_ACTIVE:
            return None
        self._exit_code = int(code.value)
        return self._exit_code

    def kill(self) -> None:
        if self._closed:
            return
        from ctypes import wintypes

        self._closed = True
        # Close the job once, before the pipes. That is what ends the
        # grandchild. TerminateProcess on the direct process does not.
        self._release_kill_job()
        # ReadFile is still blocked on the output pipe. Closing that handle, or
        # ClosePseudoConsole, waits behind it. Cancel the read first so the
        # reader thread leaves the pipe, then close the pseudoconsole once.
        try:
            cancel = self._k32.CancelIoEx
            cancel.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
            cancel.restype = wintypes.BOOL
            if self._handle_value(self._our_read):
                cancel(self._our_read, None)
        except Exception:
            pass
        reader = getattr(self, "_reader", None)
        if reader is not None and reader.is_alive() and reader is not threading.current_thread():
            reader.join(timeout=1)
        try:
            self._k32.TerminateProcess(self._proc_handle, 1)
        except Exception:
            pass
        for handle in (self._our_write, self._our_read):
            self._close_handle(handle)
        self._our_write = None
        self._our_read = None
        try:
            ClosePseudoConsole = self._k32.ClosePseudoConsole
            ClosePseudoConsole.argtypes = [wintypes.HANDLE]
            ClosePseudoConsole.restype = None
            ClosePseudoConsole(self._hpcon)
        except Exception:
            pass
        for handle in (self._proc_handle, self._thread_handle):
            self._close_handle(handle)
        try:
            if self._attr_list is not None:
                self._k32.DeleteProcThreadAttributeList(self._attr_list)
        except Exception:
            pass
        self._attr_list = None


def subprocess_list2cmdline(argv: list[str]) -> str:
    """Windows command line quoting (same rules as subprocess.list2cmdline)."""
    import subprocess

    return subprocess.list2cmdline(argv)


def _env_block(env: Optional[dict[str, str]]) -> Any:
    """CREATE_UNICODE_ENVIRONMENT wants a null-separated wchar block ending in \\0\\0."""
    import ctypes

    source = os.environ if env is None else env
    parts = [f"{k}={v}" for k, v in source.items()]
    text = "\0".join(parts) + "\0\0"
    return ctypes.create_unicode_buffer(text)
