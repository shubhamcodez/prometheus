"""
Runs in a child process (see python_sandbox.py). Restricted builtins + import whitelist.
Not a cryptographic sandbox; intended for model-generated snippets with timeout isolation.
"""
from __future__ import annotations

import builtins as b
import contextlib
import importlib
import importlib.util
import io
import json
import os
import stat
import sys
import traceback
import types
from pathlib import Path

# Stdlib-safe modules for small scripts
_CORE_STDLIB = frozenset(
    {
        "math",
        "json",
        "itertools",
        "functools",
        "collections",
        "statistics",
        "datetime",
        "decimal",
        "fractions",
        "string",
        "random",
        "re",
        "operator",
        "copy",
        "base64",
        "csv",
        "hashlib",
        "bisect",
        "heapq",
        "weakref",
        "types",
        "typing",
        "enum",
        "warnings",
        "textwrap",
        "unicodedata",
        # Used by requests / urllib3 inside yfinance (HTTP from sandbox).
        "email",
        "xml",
        "xmlrpc",
        "gzip",
        "zlib",
        "binascii",
        "struct",
        "select",
        "hmac",
    }
)

# Coding agent: charts + numeric analysis + market data (same process as yfinance HTTP).
# Root package names only (_safe_import checks the first segment).
_DATA_VIZ_FINANCE = frozenset(
    {
        "numpy",
        "pandas",
        "matplotlib",
        "mpl_toolkits",
        "pylab",  # legacy alias; some snippets use it
        "yfinance",
        "idna",
        "certifi",
        "charset_normalizer",
        "dateutil",
        "bs4",
        "lxml",
        "html5lib",
        "webencodings",
        "soupsieve",
        "multitasking",
        "platformdirs",
        "pytz",
        "tzdata",
        "frozendict",
        "peewee",
        "curl_cffi",
        "cffi",
        "pycparser",
        "_cffi_backend",
        "typing_extensions",
        "protobuf",
        "google",
        "websockets",
        "kiwisolver",
        "packaging",
        "pyparsing",
        "cycler",
        "contourpy",
        "fontTools",
        "PIL",
        "zoneinfo",
    }
)

# Office files. Top-level imports only. fitz, os, subprocess, and socket stay blocked.
# Libraries may import their own pure-Python deps through the real importer.
_OFFICE = frozenset(
    {
        "pptx",
        "docx",
        "openpyxl",
    }
)

ALLOWED_MODULES = _CORE_STDLIB | _DATA_VIZ_FINANCE | _OFFICE

SAFE_BUILTINS: dict = {
    "abs": abs,
    "all": all,
    "any": any,
    "ascii": ascii,
    "bin": bin,
    "bool": bool,
    "bytearray": bytearray,
    "bytes": bytes,
    "chr": chr,
    "dict": dict,
    "divmod": divmod,
    "enumerate": enumerate,
    "filter": filter,
    "float": float,
    "format": format,
    "frozenset": frozenset,
    "hash": hash,
    "hex": hex,
    "int": int,
    "isinstance": isinstance,
    "issubclass": issubclass,
    "iter": iter,
    "len": len,
    "list": list,
    "map": map,
    "max": max,
    "min": min,
    "next": next,
    "oct": oct,
    "ord": ord,
    "pow": pow,
    "print": print,
    "range": range,
    "repr": repr,
    "reversed": reversed,
    "round": round,
    "set": set,
    "slice": slice,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    # `class` statements need __build_class__; the class body reads __name__.
    "__build_class__": b.__build_class__,
    "object": object,
    "super": super,
    "property": property,
    "staticmethod": staticmethod,
    "classmethod": classmethod,
    "callable": callable,
    "True": True,
    "False": False,
    "None": None,
    "Exception": Exception,
    "ArithmeticError": ArithmeticError,
    "AssertionError": AssertionError,
    "BufferError": BufferError,
    "EOFError": EOFError,
    "FloatingPointError": FloatingPointError,
    "ImportError": ImportError,
    "IndexError": IndexError,
    "KeyError": KeyError,
    "LookupError": LookupError,
    "MemoryError": MemoryError,
    "NameError": NameError,
    "NotImplementedError": NotImplementedError,
    "OSError": OSError,
    "OverflowError": OverflowError,
    "RecursionError": RecursionError,
    "RuntimeError": RuntimeError,
    "StopIteration": StopIteration,
    "SyntaxError": SyntaxError,
    "SystemError": SystemError,
    "TypeError": TypeError,
    "ValueError": ValueError,
    "ZeroDivisionError": ZeroDivisionError,
}


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = name.split(".", 1)[0]
    if root not in ALLOWED_MODULES:
        raise ImportError(f"module {name!r} is not allowed in the sandbox")
    return b.__import__(name, globals, locals, fromlist, level)


SAFE_GLOBALS = {**SAFE_BUILTINS, "__import__": _safe_import}

# Snippet frames. Libraries that an allowlisted import loads (gzip, yfinance)
# keep using the real importer; the snippet must not.
_USER_CODE_FRAMES = frozenset({"<sandbox>", "<string>", "<stdin>"})
_WORKER_FILE = os.path.normcase(__file__)
_PROCESS_MODULES = ("os", "nt", "posix")
_SUBPROCESS_FUNCS = frozenset(
    {"Popen", "call", "run", "check_call", "check_output", "getoutput", "getstatusoutput"}
)
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
_PROCESS_AUDIT = frozenset(
    {
        "subprocess.Popen",
        "os.system",
        "os.exec",
        "os.spawn",
        "os.posix_spawn",
        "os.fork",
    }
)
# (dict size, code objects that actually belong to that module). A snippet can
# point a new code object at a library filename; those objects are not in this set.
_MODULE_CODES: dict[int, tuple[int, frozenset]] = {}
_SCRATCH_ROOT: Path | None = None
_AUDIT_INSTALLED = False


def _skip_frame(frame) -> bool:
    filename = frame.f_code.co_filename
    g = frame.f_globals
    mod_name = str(g.get("__name__") or "") if isinstance(g, dict) else ""
    frozen = filename.replace("\\", "/")
    if (
        mod_name == "importlib"
        or mod_name.startswith("importlib.")
        or mod_name.startswith("_frozen_importlib")
        or mod_name == "zipimport"
        or mod_name in {"zipfile", "io", "_io"}
        or mod_name.startswith("zipfile.")
        or "importlib" in frozen
    ):
        return True
    return os.path.normcase(filename) == _WORKER_FILE


def _remember_code(code, found: set) -> None:
    if code in found:
        return
    found.add(code)
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            _remember_code(const, found)


def _codes_for(mod) -> frozenset:
    """Code objects defined by this module, including nested functions."""
    try:
        values = list(mod.__dict__.values())
    except Exception:
        return frozenset()
    cached = _MODULE_CODES.get(id(mod))
    if cached is not None and cached[0] == len(values):
        return cached[1]
    found: set = set()

    def take(obj, depth: int) -> None:
        if depth > 4 or obj is None or obj is mod:
            return
        code = None
        if isinstance(obj, types.FunctionType):
            code = obj.__code__
        elif isinstance(obj, types.MethodType):
            func = getattr(obj, "__func__", None)
            code = getattr(func, "__code__", None)
        elif isinstance(obj, (classmethod, staticmethod)):
            func = getattr(obj, "__func__", None)
            code = getattr(func, "__code__", None)
        elif isinstance(obj, type) and obj is not type:
            try:
                nested = list(obj.__dict__.values())
            except Exception:
                nested = []
            for value in nested:
                take(value, depth + 1)
            return
        if isinstance(code, types.CodeType):
            _remember_code(code, found)

    for value in values:
        take(value, 0)
    frozen = frozenset(found)
    _MODULE_CODES[id(mod)] = (len(values), frozen)
    return frozen


def _frame_is_library(frame) -> bool:
    """True when this frame is a function the loaded module actually defined.

    Rewriting co_filename, or calling a snippet function with a library's
    globals, does not make the frame part of that module.
    """
    g = frame.f_globals
    if not isinstance(g, dict):
        return False
    name = g.get("__name__")
    if not isinstance(name, str) or not name or name in {"__main__", "builtins"}:
        return False
    mod = sys.modules.get(name)
    if mod is None or getattr(mod, "__dict__", None) is not g:
        return False
    code = frame.f_code
    file = getattr(mod, "__file__", None)
    if file and os.path.normcase(code.co_filename) != os.path.normcase(str(file)):
        return False
    # A module body is still that module. Treating it as the snippet made
    # every nested import look like the user's code.
    if code.co_name == "<module>":
        return True
    return code in _codes_for(mod)


def _module_name(frame) -> str:
    g = frame.f_globals
    if not isinstance(g, dict):
        return ""
    name = g.get("__name__")
    return name if isinstance(name, str) else ""


def _caller_is_user() -> bool:
    """True when this call came from the snippet, not from a library or importlib."""
    return _snippet_past(())


def _snippet_from(frame, prefixes: tuple[str, ...] = ()) -> bool:
    """True when this frame, skipping helper modules, is the snippet."""
    if _IMPORT_DEPTH > 0:
        return False
    while frame is not None:
        if _skip_frame(frame):
            frame = frame.f_back
            continue
        name = _module_name(frame)
        if any(name == prefix or name.startswith(prefix + ".") for prefix in prefixes):
            frame = frame.f_back
            continue
        if frame.f_code.co_filename in _USER_CODE_FRAMES:
            return True
        if _frame_is_library(frame):
            return False
        return True
    return True


def _snippet_past(prefixes: tuple[str, ...] = ()) -> bool:
    """True when the first frame outside these helper modules is the snippet.

    ctypes and curl_cffi are real libraries, so the first frame of CDLL or
    Curl.perform is not the snippet. Skipping those modules shows who called them.
    A library such as yfinance stays allowed. An import in progress stays allowed.
    """
    return _snippet_from(sys._getframe(1).f_back, prefixes)


def _process_launcher_name(name: str) -> bool:
    if name in {"system", "popen", "startfile", "kill", "killpg", "fork", "forkpty"}:
        return True
    return name.startswith(("spawn", "exec", "posix_spawn"))


def _always_blocked(*_args, **_kwargs):
    raise PermissionError("process launch is not allowed in the sandbox")


_always_blocked._prometheus_blocked_process = True


def _block_for_snippet(func):
    """Libraries may call this. The snippet may not."""
    if getattr(func, "_prometheus_blocked_process", False):
        return func

    def wrapped(*args, **kwargs):
        if _caller_is_user():
            raise PermissionError("process launch is not allowed in the sandbox")
        return func(*args, **kwargs)

    wrapped._prometheus_blocked_process = True
    return wrapped


def _block_callables(module, predicate) -> None:
    for name in dir(module):
        if not predicate(name):
            continue
        current = getattr(module, name, None)
        if not callable(current) or getattr(current, "_prometheus_blocked_process", False):
            continue
        try:
            setattr(module, name, _always_blocked)
        except (AttributeError, TypeError):
            continue


def _block_subprocess(module) -> None:
    """Keep Popen a class. asyncio subclasses it while curl_cffi imports."""
    popen = getattr(module, "Popen", None)
    if isinstance(popen, type):
        init = getattr(popen, "__init__", None)
        if init is not None and not getattr(init, "_prometheus_blocked_process", False):
            try:
                popen.__init__ = _block_for_snippet(init)
            except (AttributeError, TypeError):
                pass
    for name in _SUBPROCESS_FUNCS:
        if name == "Popen":
            continue
        current = getattr(module, name, None)
        if callable(current) and not getattr(current, "_prometheus_blocked_process", False):
            try:
                setattr(module, name, _block_for_snippet(current))
            except (AttributeError, TypeError):
                continue


def _install_process_block() -> None:
    """Drop host process launchers already imported by this worker or by a library.

    `import os` is refused, but an allowlisted module such as gzip exposes the
    same `os` module. Replacing the launcher on both `os` and `nt`/`posix`
    closes that path. CreateProcess stays callable for libraries such as
    subprocess, and is refused when the snippet calls it.
    """
    for name in _PROCESS_MODULES:
        mod = sys.modules.get(name)
        if mod is not None:
            _block_callables(mod, _process_launcher_name)
    winapi = sys.modules.get("_winapi")
    if winapi is not None:
        for name in dir(winapi):
            if not name.startswith("CreateProcess"):
                continue
            current = getattr(winapi, name, None)
            if callable(current) and not getattr(current, "_prometheus_blocked_process", False):
                try:
                    setattr(winapi, name, _block_for_snippet(current))
                except (AttributeError, TypeError):
                    continue
    sub = sys.modules.get("subprocess")
    if sub is not None:
        _block_subprocess(sub)
    # cffi's load_library is a builtin. Replacing it drops the snippet's
    # normal path. The original stays inside the extension, but the snippet
    # cannot import gc to recover it, and a rewritten filename is not a
    # library frame. Libraries already finished this import before the replace.
    backend = sys.modules.get("_cffi_backend")
    if backend is not None:
        current = getattr(backend, "load_library", None)
        if callable(current) and not getattr(current, "_prometheus_blocked_process", False):
            try:
                setattr(backend, "load_library", _always_blocked)
            except (AttributeError, TypeError):
                pass
    _guard_curl_perform()


_CURL_NET = frozenset(
    {
        "curl_easy_init",
        "curl_easy_perform",
        "curl_easy_impersonate",
        "_curl_easy_setopt",
    }
)


def _guard_curl_perform() -> None:
    """A snippet must not open a connection through curl_cffi.

    yfinance calls the same library. Its frame is outside curl_cffi, so the
    fetch stays available. The snippet's frame does not. The raw libcurl
    handle is not a writable attribute, so the module global becomes a proxy.
    """
    mod = sys.modules.get("curl_cffi.curl")
    if mod is None:
        return
    # Read the module dict. A proxy's __getattribute__ must not run here.
    real_lib = mod.__dict__.get("lib")
    if real_lib is not None and type(real_lib).__name__ != "_CurlLib":
        proxy = _curl_lib_proxy(real_lib)
        for name in ("curl_cffi.curl", "curl_cffi._wrapper", "curl_cffi"):
            holder = sys.modules.get(name)
            if holder is not None and getattr(holder, "lib", None) is real_lib:
                try:
                    holder.lib = proxy
                except (AttributeError, TypeError):
                    pass
    curl_cls = getattr(mod, "Curl", None)
    perform = getattr(curl_cls, "perform", None) if isinstance(curl_cls, type) else None
    if not callable(perform) or getattr(perform, "_prometheus_net_guard", False):
        return

    def wrapped(self, clear_headers: bool = True):
        if _snippet_past(("curl_cffi",)):
            raise PermissionError("network access is not allowed in the sandbox")
        lib = sys.modules["curl_cffi.curl"].lib
        self._ensure_cacert()
        ret = lib.curl_easy_perform(self._curl)
        try:
            self._check_error(ret, "perform")
        finally:
            self.clean_after_perform(clear_headers)

    wrapped._prometheus_net_guard = True
    try:
        curl_cls.perform = wrapped
    except (AttributeError, TypeError):
        return


def _curl_lib_proxy(real):
    class _CurlLib:
        _prometheus_net_guard = True

        def __getattribute__(self, name):
            if name in _CURL_NET and _snippet_past(("curl_cffi",)):
                raise PermissionError("network access is not allowed in the sandbox")
            return getattr(real, name)

    return _CurlLib()


# Nested imports while an already-allowed import is loading. gzip's import of
# `_io` has no gzip frame on the stack (the interpreter imports it from C), so
# the only Python frames are this worker and the snippet. Depth keeps that
# load allowed without letting the snippet import `_io` itself afterwards.
_IMPORT_DEPTH = 0

# platformdirs / yfinance load these at import time from a class body that is
# not yet indexed by _frame_is_library. Allow only while a real import is in
# flight (_IMPORT_DEPTH > 0); snippet ctypes.dlopen stays blocked.
_SYSTEM_CTYPES_DLLS = frozenset(
    {
        "ole32",
        "shell32",
        "kernel32",
        "advapi32",
        "user32",
        "ntdll",
        "shlwapi",
        "rpcrt4",
    }
)


def _ctypes_system_dll_during_import(event: str, args) -> bool:
    """Allow platformdirs/yfinance WinDLL use while a real import is in flight.

    ``ctypes.dlopen`` / ``cdll`` args name the DLL; ``ctypes.dlsym`` args are
    ``(handle, symbol)`` so only the import-depth gate applies there.
    """
    if _IMPORT_DEPTH <= 0:
        return False
    if event == "ctypes.dlsym":
        return True
    if not args:
        return False
    name = Path(str(args[0])).name.lower()
    if name.endswith(".dll"):
        name = name[:-4]
    return name in _SYSTEM_CTYPES_DLLS


def _install_import_guard():
    """Return the previous builtins.__import__. Library imports stay allowed."""
    global _IMPORT_DEPTH
    real = b.__import__
    if getattr(real, "_prometheus_import_guard", False):
        return real

    def _guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        global _IMPORT_DEPTH
        root = str(name or "").split(".", 1)[0]
        if root and root not in ALLOWED_MODULES and _IMPORT_DEPTH == 0 and _caller_is_user():
            raise ImportError(f"module {name!r} is not allowed in the sandbox")
        _IMPORT_DEPTH += 1
        try:
            loaded = real(name, globals, locals, fromlist, level)
        finally:
            _IMPORT_DEPTH -= 1
        _install_process_block()
        return loaded

    _guarded_import._prometheus_import_guard = True
    b.__import__ = _guarded_import
    _IMPORT_DEPTH = 0
    return real


def _block_user_module(name: str) -> None:
    root = str(name or "").split(".", 1)[0]
    if root and root not in ALLOWED_MODULES and _IMPORT_DEPTH == 0 and _caller_is_user():
        raise ImportError(f"module {name!r} is not allowed in the sandbox")


class _BlockedModuleFinder:
    """Refuse a snippet import that goes through importlib instead of builtins.__import__."""

    def find_spec(self, fullname, path, target=None):
        _block_user_module(fullname)
        return None


def _install_importlib_guard():
    """Wrap importlib entry points. Returns a callable that restores them."""
    real_module = importlib.import_module
    bootstrap = importlib._bootstrap
    real_gcd = bootstrap._gcd_import
    real_find = importlib.util.find_spec
    finder = _BlockedModuleFinder()

    def _guarded_import_module(name, package=None):
        _block_user_module(name)
        if package is None:
            return real_module(name)
        return real_module(name, package)

    def _guarded_gcd(name, package=None, level=0):
        _block_user_module(name)
        return real_gcd(name, package, level)

    def _guarded_find_spec(name, package=None):
        _block_user_module(name)
        return real_find(name, package)

    importlib.import_module = _guarded_import_module
    bootstrap._gcd_import = _guarded_gcd
    importlib.util.find_spec = _guarded_find_spec
    sys.meta_path.insert(0, finder)

    def _restore() -> None:
        importlib.import_module = real_module
        bootstrap._gcd_import = real_gcd
        importlib.util.find_spec = real_find
        try:
            sys.meta_path.remove(finder)
        except ValueError:
            pass

    return _restore


class _CappedText(io.TextIOBase):
    """Stop keeping output once the sandbox has enough text for the caller."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.parts: list[str] = []
        self.total = 0
        self.truncated = False

    def write(self, text: str) -> int:
        if not text:
            return 0
        if self.truncated:
            return len(text)
        room = self.limit - self.total
        if len(text) <= room:
            self.parts.append(text)
            self.total += len(text)
            return len(text)
        if room > 0:
            self.parts.append(text[:room])
            self.total += room
        self.parts.append("\n…[truncated]…")
        self.truncated = True
        return len(text)

    def getvalue(self) -> str:
        return "".join(self.parts)


def _capture_limit() -> int:
    try:
        return max(32, int(os.environ.get("PROMETHEUS_SANDBOX_MAX_OUTPUT") or "1000000"))
    except (TypeError, ValueError):
        return 1_000_000


def _mode_writes(mode: object) -> bool:
    return isinstance(mode, str) and any(flag in mode for flag in ("w", "a", "x", "+"))


def _install_file_jail() -> None:
    """Allow library reads. Refuse writes that leave the scratch directory."""
    global _SCRATCH_ROOT
    root = Path.cwd().resolve()
    _SCRATCH_ROOT = root
    real_open = b.open
    real_os_open = os.open

    def inside(file) -> Path:
        raw = os.fsdecode(file)
        target = Path(raw)
        if not target.is_absolute():
            target = root / target
        try:
            resolved = target.resolve()
        except OSError as exc:
            raise PermissionError("sandbox file access stays inside the scratch directory") from exc
        if resolved != root and root not in resolved.parents:
            raise PermissionError("sandbox file access stays inside the scratch directory")
        return resolved

    def guarded_open(file, mode="r", *args, **kwargs):
        if isinstance(file, int):
            raise PermissionError("sandbox file access stays inside the scratch directory")
        if isinstance(file, (str, bytes, os.PathLike)) and _mode_writes(mode):
            file = inside(file)
        return real_open(file, mode, *args, **kwargs)

    write_flags = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC

    def guarded_os_open(path, flags, mode=0o777, *, dir_fd=None):
        # A directory fd would make the path relative to somewhere outside the scratch root.
        if dir_fd is not None and flags & write_flags:
            raise PermissionError("sandbox file access stays inside the scratch directory")
        if flags & write_flags:
            path = inside(path)
            return real_os_open(path, flags, mode)
        if dir_fd is None:
            return real_os_open(path, flags, mode)
        return real_os_open(path, flags, mode, dir_fd=dir_fd)

    def guard_one(func):
        def wrapped(path, *args, **kwargs):
            if isinstance(path, (str, bytes, os.PathLike)):
                path = inside(path)
            return func(path, *args, **kwargs)

        return wrapped

    def guard_two(func):
        def wrapped(src, dst, *args, **kwargs):
            return func(inside(src), inside(dst), *args, **kwargs)

        return wrapped

    b.open = guarded_open
    io.open = guarded_open
    os.open = guarded_os_open
    # os.open is the same builtin as nt.open. Rebinding os.open leaves nt.open
    # pointed at the original, which is how a snippet writes outside the scratch dir.
    for mod_name in ("nt", "posix"):
        mod = sys.modules.get(mod_name)
        if mod is not None and getattr(mod, "open", None) is real_os_open:
            try:
                mod.open = guarded_os_open
            except (AttributeError, TypeError):
                pass
    # gzip (and other allowlisted modules) expose the real interpreter `open`
    # on `_io`. That object is not `builtins.open`, so the snippet can call it
    # through `sys.modules` unless it is the same guard.
    try:
        import _io
    except ImportError:
        _io = None
    if _io is not None and hasattr(_io, "open"):
        _io.open = guarded_open
    real_fileio = getattr(_io, "FileIO", None) if _io is not None else None
    if isinstance(real_fileio, type):

        class _GuardedFileIO(real_fileio):
            def __init__(self, file, mode="r", closefd=True, opener=None):
                if isinstance(file, int) or opener is not None:
                    raise PermissionError("sandbox file access stays inside the scratch directory")
                if _mode_writes(mode):
                    file = inside(file)
                super().__init__(file, mode, closefd, opener)

        _io.FileIO = _GuardedFileIO
        # `io` did `from _io import FileIO` before this jail. That name is the
        # original class. The subclass does not replace it.
        io.FileIO = _GuardedFileIO
    for name in ("remove", "unlink", "mkdir", "rmdir"):
        current = getattr(os, name, None)
        if current is not None:
            wrapped = guard_one(current)
            setattr(os, name, wrapped)
            for mod_name in ("nt", "posix"):
                mod = sys.modules.get(mod_name)
                if mod is not None and getattr(mod, name, None) is current:
                    try:
                        setattr(mod, name, wrapped)
                    except (AttributeError, TypeError):
                        pass
    for name in ("rename", "replace"):
        current = getattr(os, name, None)
        if current is not None:
            wrapped = guard_two(current)
            setattr(os, name, wrapped)
            for mod_name in ("nt", "posix"):
                mod = sys.modules.get(mod_name)
                if mod is not None and getattr(mod, name, None) is current:
                    try:
                        setattr(mod, name, wrapped)
                    except (AttributeError, TypeError):
                        pass


def _open_is_write(mode, flags) -> bool:
    if isinstance(mode, str) and _mode_writes(mode):
        return True
    if isinstance(mode, int) and mode & _WRITE_FLAGS:
        return True
    return isinstance(flags, int) and bool(flags & _WRITE_FLAGS)


def _strip_extended_path(key: str) -> str:
    """Drop a ``\\\\?\\`` / ``\\\\?\\UNC\\`` prefix after case-folding."""
    folded = key.lower() if os.name == "nt" else key
    if folded.startswith("\\\\?\\unc\\"):
        return os.path.normcase("\\\\" + key[8:])
    if folded.startswith("\\\\?\\"):
        return os.path.normcase(key[4:])
    return key


def _plain_path_key(text: str) -> str:
    """Compare paths with ``\\\\?\\`` removed, 8.3 names expanded, case folded.

    Windows CI often mixes ``RUNNER~1`` short TEMP paths with long
    ``runneradmin`` Poetry venv paths. ``nt._getfinalpathname`` expands both
    so interpreter read roots match the paths importlib opens.
    """
    raw = os.path.abspath(text)
    if os.name == "nt":
        nt = sys.modules.get("nt")
        final = getattr(nt, "_getfinalpathname", None) if nt is not None else None
        if final is not None:
            probe = raw
            while True:
                try:
                    raw = final(probe)
                    break
                except OSError:
                    parent = os.path.dirname(probe)
                    if parent == probe:
                        break
                    probe = parent
    key = _strip_extended_path(os.path.normcase(raw))
    if os.name == "nt":
        key = os.path.normcase(os.path.normpath(key))
    return key


def _interpreter_read_roots() -> tuple[str, ...]:
    """Stdlib and site-packages. The user profile and the repo are not roots."""
    found: list[str] = []
    try:
        import sysconfig

        for name in ("stdlib", "platstdlib", "purelib", "platlib"):
            raw = sysconfig.get_path(name)
            if raw:
                found.append(raw)
    except Exception:
        pass
    for raw in (getattr(sys, "base_prefix", ""), getattr(sys, "prefix", "")):
        if raw:
            found.append(raw)
    exe = getattr(sys, "executable", "") or ""
    if exe:
        found.append(os.path.dirname(exe))
    roots: list[str] = []
    for raw in found:
        try:
            key = _plain_path_key(raw)
        except OSError:
            continue
        if key and key not in roots:
            roots.append(key)
        # Also keep the non-final abspath form when it differs (short vs long).
        try:
            alt = _strip_extended_path(os.path.normcase(os.path.abspath(raw)))
            if os.name == "nt":
                alt = os.path.normcase(os.path.normpath(alt))
        except OSError:
            alt = ""
        if alt and alt not in roots:
            roots.append(alt)
    return tuple(roots)


# Computed at import, before any audit hook. A later open must not rebuild this
# by reading the interpreter tree from inside the hook.
_INTERPRETER_READ_ROOTS = _interpreter_read_roots()


def _under_root(key: str, root: str) -> bool:
    if key == root:
        return True
    prefix = root if root.endswith(("\\", "/")) else root + "\\"
    return key.startswith(prefix) or key.startswith(root + "/")


# Import still opens these. A new ``.txt`` under site-packages is not one of them.
_MODULE_READ_SUFFIXES = (".py", ".pyc", ".pyo", ".pyd")


def _module_suffix(key: str) -> bool:
    return key.endswith(_MODULE_READ_SUFFIXES)


def _package_read_root(module_file: str) -> str | None:
    """Directory of one installed package, not the whole prefix or site-packages.

    A top-level module such as ``gzip.py`` has no package directory. Its folder
    is the stdlib root, and that root must not become a read root of its own.
    """
    try:
        key = _plain_path_key(module_file)
    except OSError:
        return None
    bases = [root for root in _INTERPRETER_READ_ROOTS if _under_root(key, root)]
    if not bases:
        return None
    base = max(bases, key=len)
    boundary = base if base.endswith(("\\", "/")) else base + "\\"
    if key.startswith(boundary):
        rel = key[len(boundary):]
    elif key.startswith(base + "/"):
        rel = key[len(base) + 1:]
    else:
        return None
    parts = [part for part in rel.replace("/", "\\").split("\\") if part]
    if len(parts) < 2 or not parts[0]:
        return None
    return boundary + parts[0]


def _opener_package_allows(key: str) -> bool:
    """True when the library doing this open owns the file's package directory.

    Importlib frames are skipped so ``certifi`` can still reach its own data
    through ``importlib.resources``. Stdlib helpers such as ``zipfile`` open
    package data for a site-packages caller further up the stack (``docx``
    templates, ``pptx``), so those frames are skipped when they have no
    package directory of their own. ``pathlib`` and ``gzip`` do not own a
    file that was only dropped in site-packages.
    """
    frame = sys._getframe(1)
    while frame is not None:
        if _skip_frame(frame):
            frame = frame.f_back
            continue
        if frame.f_code.co_filename in _USER_CODE_FRAMES:
            return False
        if _frame_is_library(frame):
            g = frame.f_globals
            file = g.get("__file__") if isinstance(g, dict) else None
            if isinstance(file, str):
                root = _package_read_root(file)
                if root is not None and _under_root(key, root):
                    return True
                # Top-level stdlib (zipfile, io) — keep walking for the
                # site-packages package that triggered the open.
                if root is None:
                    frame = frame.f_back
                    continue
            return False
        return False
    return False


def _allowlisted_package_data(key: str) -> bool:
    """True for data files under an allowlisted site-packages package.

    ``docx`` / ``pptx`` open templates through ``zipfile`` and lazy descriptors
    that fail the strict library-frame check. The path must still sit under
    ``site-packages/<allowlisted>/`` so a loose file in site-packages stays blocked.
    """
    low = key.replace("/", "\\").lower()
    marker = "\\site-packages\\"
    if marker not in low:
        return False
    rel = low.split(marker, 1)[1]
    parts = [part for part in rel.split("\\") if part]
    if len(parts) < 2:
        return False
    return parts[0] in ALLOWED_MODULES


def _read_blocked(file) -> bool:
    """True when a read must be refused.

    Inside the scratch directory is allowed. A resolved path outside the
    interpreter prefix and outside site-packages is refused. A file that only
    sits under those roots is refused unless it is a module the importer
    opens, or data inside the package that is reading it.
    """
    if isinstance(file, int) or not isinstance(file, (str, bytes, os.PathLike)):
        return True
    if not _outside_scratch(file):
        return False
    try:
        raw = os.fsdecode(file)
        target = Path(raw)
        if not target.is_absolute():
            root = _SCRATCH_ROOT
            if root is None:
                return True
            target = root / target
        key = _plain_path_key(str(target.resolve()))
    except OSError:
        return True
    if not any(_under_root(key, root) for root in _INTERPRETER_READ_ROOTS):
        return True
    if _module_suffix(key):
        return False
    if _allowlisted_package_data(key):
        return False
    return not _opener_package_allows(key)


def _outside_scratch(file) -> bool:
    root = _SCRATCH_ROOT
    if root is None:
        return True
    try:
        target = Path(os.fsdecode(file))
        if not target.is_absolute():
            target = root / target
        resolved = target.resolve()
    except Exception:
        return True
    return resolved != root and root not in resolved.parents


def _audit_filename(filename: object) -> None:
    """Block snippet compile/exec that pretends to be a library file."""
    if _IMPORT_DEPTH > 0:
        return
    if isinstance(filename, bytes):
        text = filename.decode("utf-8", "replace")
    else:
        text = str(filename or "")
    if text in _USER_CODE_FRAMES:
        return
    if _caller_is_user():
        raise PermissionError("dynamic code is not allowed in the sandbox")


def _audit(event, args) -> None:
    """Last line for opens and spawns that bypass the Python wrappers.

    FileIO's base class and a closure-extracted builtin open call the C
    implementation directly. Those still emit the open audit event. cffi is
    not covered here; load_library is replaced when that module loads.
    """
    if event in _PROCESS_AUDIT or event.startswith(("os.exec", "os.spawn", "os.posix_spawn", "os.fork")):
        raise PermissionError("process launch is not allowed in the sandbox")
    if event in {"ctypes.dlopen", "ctypes.dlsym", "ctypes.cdll"}:
        if _ctypes_system_dll_during_import(event, args):
            return
        # CDLL's own frame is ctypes, so the snippet is one frame further up.
        if _snippet_past(("ctypes",)):
            raise PermissionError("process launch is not allowed in the sandbox")
        return
    if event in {"socket.__new__", "socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg"}:
        # Skip the transport stack so http.client, urllib, and ssl do not
        # look like a trusted library sitting between the snippet and the socket.
        if _snippet_past(_NETWORK_PREFIXES):
            raise PermissionError("network access is not allowed in the sandbox")
        return
    if event == "compile":
        _audit_filename(args[1] if len(args) > 1 else "")
        return
    if event == "exec":
        code = args[0] if args else None
        _audit_filename(getattr(code, "co_filename", ""))
        return
    if event != "open":
        return
    path = args[0] if args else None
    mode = args[1] if len(args) > 1 else None
    flags = args[2] if len(args) > 2 else 0
    writing = _open_is_write(mode, flags)
    if not writing and not _read_blocked(path):
        return
    if isinstance(path, int) or not isinstance(path, (str, bytes, os.PathLike)) or (
        writing and _outside_scratch(path)
    ) or (not writing and _read_blocked(path)):
        raise PermissionError("sandbox file access stays inside the scratch directory")


def _install_audit_hook() -> None:
    global _AUDIT_INSTALLED
    if _AUDIT_INSTALLED:
        return
    sys.addaudithook(_audit)
    sys.addaudithook(_sealed_audit_hook(_SCRATCH_ROOT))
    _AUDIT_INSTALLED = True


# Second hook. It does not read the module globals the snippet can rebind
# (_SCRATCH_ROOT, _IMPORT_DEPTH, _MONITORING) and it is not stored on the module.
# MAXIMUM_ALLOWED (0x02000000) grants write without naming the write bits.
# CreateFile refuses every path outside the scratch directory, so it does not
# consult this mask.
_WIN_WRITE_ACCESS = (
    0x40000000 | 0x10000000 | 0x02000000 | 0x0002 | 0x0004 | 0x0010 | 0x0100 | 0x00010000
)
_WIN_OPEN_EXISTING = 3
# Frames that only carry a connection. The caller above them decides.
# yfinance stays off this list so its own fetch still runs.
_NETWORK_PREFIXES = (
    "socket",
    "_socket",
    "ssl",
    "_ssl",
    "http",
    "urllib",
    "urllib3",
    "requests",
    "websockets",
    "asyncio",
    "_asyncio",
    "selectors",
    "xmlrpc",
    "curl_cffi",
    "email",
    "idna",
    "charset_normalizer",
    "certifi",
)
_CURL_DRIVER_CALLS = frozenset(
    {
        "curl_easy_perform",
        "curl_easy_init",
        "curl_easy_impersonate",
        "_curl_easy_setopt",
        "curl_easy_setopt",
        "curl_multi_perform",
        "curl_multi_socket_action",
        "curl_multi_socket",
        "curl_easy_send",
        "curl_easy_recv",
        "curl_ws_send",
        "curl_ws_recv",
        "curl_easy_upkeep",
    }
)
_PROCESS_CALL_NAMES = frozenset(
    {
        "WinExec",
        "CreateProcessW",
        "CreateProcessA",
        "ShellExecuteW",
        "ShellExecuteA",
        "ShellExecuteExW",
        "ShellExecuteExA",
        "system",
        "_wsystem",
        "_system",
        "popen",
        "_popen",
        "_wpopen",
    }
)


def _sealed_audit_hook(root: Path | None):
    """Audit hook whose path root and stack walk are closed over, not globals."""
    final = None
    nt = sys.modules.get("nt")
    if nt is not None:
        final = getattr(nt, "_getfinalpathname", None)
    norm = os.path.normcase
    normpath = os.path.normpath
    join = os.path.join
    dirname = os.path.dirname
    basename = os.path.basename
    isabs = os.path.isabs
    fsdecode = os.fsdecode
    root_text = str(root) if root is not None else ""
    try:
        root_real = final(root_text) if final and root_text else root_text
    except OSError:
        root_real = root_text
    root_key = norm(root_real)
    read_roots = tuple(_INTERPRETER_READ_ROOTS)
    allowed = ALLOWED_MODULES
    user_frames = _USER_CODE_FRAMES
    worker_file = _WORKER_FILE
    write_flags = _WRITE_FLAGS
    skip_mod = _skip_frame
    is_library = _frame_is_library
    mod_name = _module_name
    # Closed over so a snippet cannot rebind the module globals these used to read.
    net_prefixes = _NETWORK_PREFIXES
    lstat = os.lstat
    is_reg = stat.S_ISREG
    getcwd = os.getcwd

    def _plain(key: str) -> str:
        text = norm(key)
        folded = text.lower() if os.name == "nt" else text
        if folded.startswith("\\\\?\\unc\\"):
            text = norm("\\\\" + text[8:])
        elif folded.startswith("\\\\?\\"):
            text = norm(text[4:])
        # ``\\?\`` skips Win32 ``..`` collapsing. After the prefix is removed,
        # a path that only starts with the interpreter root must not stay allowed.
        return norm(normpath(text))

    scratch_key = _plain(root_key)
    # Short (RUNNER~1) and long forms of the same TEMP folder must both count
    # as inside. Capture abspath alongside finalpathname when they differ.
    scratch_keys = [scratch_key]
    if root_text:
        try:
            alt = _plain(normpath(os.path.abspath(root_text)))
        except OSError:
            alt = ""
        if alt and alt not in scratch_keys:
            scratch_keys.append(alt)

    def _is_reparse(path: str) -> bool:
        # Junctions and symlinks. Walking up after GetFinalPathName fails would
        # rebuild a lexical name under scratch and treat an outside target as inside.
        try:
            info = lstat(path)
        except OSError:
            return False
        attrs = getattr(info, "st_file_attributes", 0)
        return bool(attrs & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT

    def resolved_key(file) -> str | None:
        if isinstance(file, int) or not isinstance(file, (str, bytes, os.PathLike)):
            return None
        raw = fsdecode(file)
        if raw == "":
            return None
        if not isabs(raw):
            raw = join(root_text, raw)
        probe = raw
        tail: list[str] = []
        resolved = None
        while True:
            try:
                resolved = final(probe) if final else probe
                break
            except OSError:
                # Unresolved reparse point → outside (fail closed). Do not fall
                # back to a lexical scratch path for junctions/symlinks.
                if not tail and _is_reparse(probe):
                    return None
                parent = dirname(probe)
                if parent == probe:
                    # AppContainer / ACL can refuse GetFinalPathName. Fall back
                    # to abspath so interpreter module reads still match roots.
                    try:
                        return _plain(normpath(os.path.abspath(raw)))
                    except OSError:
                        return None
                if _is_reparse(probe):
                    return None
                tail.append(basename(probe))
                probe = parent
        for part in reversed(tail):
            resolved = join(resolved, part)
        return _plain(resolved)

    def under(key: str, root: str) -> bool:
        if key == root:
            return True
        prefix = root if root.endswith(("\\", "/")) else root + "\\"
        return key.startswith(prefix) or key.startswith(root + "/")

    def under_scratch(key: str) -> bool:
        return any(under(key, base) for base in scratch_keys)

    def outside(file) -> bool:
        key = resolved_key(file)
        if key is None:
            return True
        if under_scratch(key):
            return False
        # Short (RUNNER~1) vs long path: finalpathname can disagree with the
        # captured scratch keys. Fall back to Path.resolve membership.
        # Symlinks to outside still resolve outside the scratch tree.
        if isinstance(file, (str, bytes, os.PathLike)) and root_text:
            try:
                raw = fsdecode(file)
                if raw and not isabs(raw):
                    raw = join(root_text, raw)
                target = Path(raw).resolve()
                base = Path(root_text).resolve()
                if target == base or base in target.parents:
                    return False
            except (OSError, ValueError, TypeError):
                pass
        return True

    def outside_key(key: str | None) -> bool:
        # Interpreter roots stay reachable so importlib can read the stdlib
        # while it loads an allowlisted module. Every other final path is outside.
        if key is None:
            return True
        if under_scratch(key):
            return False
        return not any(under(key, root) for root in read_roots)

    def listing_outside(file) -> bool:
        # Same final path as outside(). A relative path is joined to the scratch
        # root captured when this hook was built, not to the process cwd.
        return outside_key(resolved_key(file))

    def lists_cwd(file) -> bool:
        # os.listdir() and os.scandir() audit None. os.listdir('.') audits '.'.
        # Both mean the process current directory. b'.' decodes to the same '.'.
        if file is None:
            return True
        if isinstance(file, int) or not isinstance(file, (str, bytes, os.PathLike)):
            return False
        try:
            raw = fsdecode(file)
        except (TypeError, ValueError):
            return False
        return raw == "."

    def process_cwd_outside() -> bool:
        # getcwd() is the junction path after chdir into one. final() on that
        # path is the directory outside the scratch root.
        try:
            raw = getcwd()
        except OSError:
            return True
        return outside_key(resolved_key(raw))

    def chdir_outside(file) -> bool:
        # Relative targets are joined to the process cwd, then final(). A
        # junction's final path is the outside directory, not the link path.
        if isinstance(file, int) or not isinstance(file, (str, bytes, os.PathLike)):
            return True
        try:
            raw = fsdecode(file)
        except (TypeError, ValueError):
            return True
        if raw == "":
            return True
        if not isabs(raw):
            try:
                raw = join(getcwd(), raw)
            except OSError:
                return True
        return outside_key(resolved_key(raw))

    def owned(key: str, module_file: str) -> bool:
        # No ``final()`` here. That opens the module file and re-enters this hook.
        lib = _plain(module_file)
        bases = [root for root in read_roots if under(lib, root)]
        if not bases:
            return False
        base = max(bases, key=len)
        boundary = base if base.endswith(("\\", "/")) else base + "\\"
        if lib.startswith(boundary):
            rel = lib[len(boundary):]
        elif lib.startswith(base + "/"):
            rel = lib[len(base) + 1:]
        else:
            return False
        parts = [part for part in rel.replace("/", "\\").split("\\") if part]
        if len(parts) < 2 or not parts[0]:
            return False
        return under(key, boundary + parts[0])

    def package_data(key: str) -> bool:
        frame = sys._getframe(1)
        while frame is not None:
            if skip_mod(frame):
                frame = frame.f_back
                continue
            if frame.f_code.co_filename in user_frames:
                return False
            if is_library(frame):
                g = frame.f_globals
                file = g.get("__file__") if isinstance(g, dict) else None
                if isinstance(file, str) and owned(key, file):
                    return True
                # zipfile/io open package data for a site-packages caller
                # further up (docx templates). Keep walking when this frame
                # has no package directory of its own.
                if isinstance(file, str):
                    lib = _plain(file)
                    bases = [root for root in read_roots if under(lib, root)]
                    if bases:
                        base = max(bases, key=len)
                        boundary = base if base.endswith(("\\", "/")) else base + "\\"
                        if lib.startswith(boundary):
                            rel = lib[len(boundary) :]
                        elif lib.startswith(base + "/"):
                            rel = lib[len(base) + 1 :]
                        else:
                            rel = ""
                        parts = [part for part in rel.replace("/", "\\").split("\\") if part]
                        if len(parts) < 2:
                            frame = frame.f_back
                            continue
                return False
            return False
        return False

    def soft_interpreter_module(key: str) -> bool:
        """True for stdlib/site-packages modules when short/long roots disagree.

        AppContainer + 8.3 TEMP paths can make ``under(key, root)`` miss even
        when the file is the real interpreter tree. Module suffixes under Lib
        or site-packages on the same drive as a known root stay readable.
        """
        if not key.endswith((".py", ".pyc", ".pyo", ".pyd")):
            return False
        low = key.replace("/", "\\").lower()
        if "\\lib\\" not in low and "\\dlls\\" not in low and "\\site-packages\\" not in low:
            return False
        for root in read_roots:
            if under(key, root):
                return True
            rlow = root.replace("/", "\\").lower()
            if not rlow or not key:
                continue
            # Same volume (drive letter or UNC share) as a captured interpreter root.
            if low[0] == rlow[0] and (
                "\\pypoetry\\" in low
                or "\\hostedtoolcache\\" in low
                or "\\python" in low
                or "\\virtualenvs\\" in low
            ):
                return True
        return False

    def read_blocked(file) -> bool:
        # Closed over the interpreter roots. Rebinding sys.prefix does not widen this.
        # A resolved path outside those roots is refused. So is a non-module file
        # under them when the opener is the snippet, pathlib, or gzip.
        key = resolved_key(file)
        if key is None:
            return True
        if under_scratch(key):
            return False
        if soft_interpreter_module(key):
            return False
        if not any(under(key, root) for root in read_roots):
            return True
        if key.endswith((".py", ".pyc", ".pyo", ".pyd")):
            return False
        # Allowlisted package data (docx/pptx templates) without relying on
        # zipfile / lazyproperty frames passing the strict library check.
        low = key.replace("/", "\\").lower()
        marker = "\\site-packages\\"
        if marker in low:
            rel = low.split(marker, 1)[1]
            parts = [part for part in rel.split("\\") if part]
            if len(parts) >= 2 and parts[0] in allowed:
                return False
        return not package_data(key)

    def extra_name(file) -> bool:
        # final() stays on a hard link, so the path prefix still looks inside.
        # os.lstat sees the extra name before this open reads or writes the inode.
        if isinstance(file, int) or not isinstance(file, (str, bytes, os.PathLike)):
            return False
        if outside(file):
            return False
        try:
            raw = fsdecode(file)
        except (TypeError, ValueError):
            return True
        if raw == "":
            return True
        if not isabs(raw):
            raw = join(root_text, raw)
        try:
            info = lstat(raw)
        except FileNotFoundError:
            return False
        except OSError:
            return True
        return is_reg(info.st_mode) and info.st_nlink > 1

    def is_snippet(frame, prefixes: tuple[str, ...] = ()) -> bool:
        # Deliberately ignores _IMPORT_DEPTH. The snippet can set that global.
        while frame is not None:
            if skip_mod(frame) or os.path.normcase(frame.f_code.co_filename) == worker_file:
                frame = frame.f_back
                continue
            name = mod_name(frame)
            if any(name == prefix or name.startswith(prefix + ".") for prefix in prefixes):
                frame = frame.f_back
                continue
            filename = frame.f_code.co_filename
            if filename in user_frames:
                return True
            if is_library(frame):
                return False
            return True
        return True

    def link_outside(args, index: int, fd_indexes: tuple[int, ...] = ()) -> bool:
        for fd_index in fd_indexes:
            if len(args) > fd_index and isinstance(args[fd_index], int) and args[fd_index] != -1:
                return True
        if len(args) <= index:
            return True
        return outside(args[index])

    def hook(event, args):
        if event == "_winapi.CreateProcess":
            raise PermissionError("process launch is not allowed in the sandbox")
        if event == "_winapi.CreateFile":
            # CreateFile is the Windows path for many opens (including importlib).
            # Writes still stay inside the scratch directory. Reads may use the
            # interpreter roots the same way the ``open`` audit event does.
            if len(args) < 1:
                raise PermissionError("sandbox file access stays inside the scratch directory")
            path = args[0]
            access = args[1] if len(args) > 1 and isinstance(args[1], int) else 0
            # GENERIC_WRITE|GENERIC_ALL|WRITE_DATA|APPEND|WRITE_EA|WRITE_ATTRIBUTES|DELETE
            writing = bool(access & (0x40000000 | 0x10000000 | 0x0002 | 0x0004 | 0x0010 | 0x0100 | 0x00010000))
            if writing and outside(path):
                raise PermissionError("sandbox file access stays inside the scratch directory")
            if not writing and read_blocked(path):
                raise PermissionError("sandbox file access stays inside the scratch directory")
            if extra_name(path):
                raise PermissionError("sandbox file access stays inside the scratch directory")
            return
        if event == "_winapi.CopyFile2":
            # Audit is source, destination, flags. Index 1 stays the destination.
            # Index 0 is the source: outside(), or a hard link inside the scratch.
            if link_outside(args, 1) or not args or outside(args[0]) or extra_name(args[0]):
                raise PermissionError("sandbox file access stays inside the scratch directory")
            return
        if event == "_winapi.CreateJunction":
            # Audit is existing directory, then new junction. Index 1 stays the new path.
            # Index 0 is the existing directory: refuse it when that directory is outside.
            if link_outside(args, 1) or not args or outside(args[0]):
                raise PermissionError("sandbox file access stays inside the scratch directory")
            return
        if event == "os.symlink":
            # Audit is target, then new link, then dir_fd. Index 1 stays the new path.
            # Index 0 is the target: refuse it when that path is outside.
            if link_outside(args, 1, (2,)) or not args or outside(args[0]):
                raise PermissionError("sandbox file access stays inside the scratch directory")
            return
        if event == "os.link":
            # Destination was already refused. A link inside the scratch dir whose
            # source is outside aliases that outside file, and writing the inside
            # name does not change the final path.
            if link_outside(args, 1, (2, 3)) or (
                is_snippet(sys._getframe(1)) and link_outside(args, 0)
            ):
                raise PermissionError("sandbox file access stays inside the scratch directory")
            return
        if event == "os.rename":
            if is_snippet(sys._getframe(1)) and (
                link_outside(args, 0) or link_outside(args, 1, (2, 3))
            ):
                raise PermissionError("sandbox file access stays inside the scratch directory")
            return
        if event in {"os.remove", "os.unlink", "os.rmdir"}:
            if is_snippet(sys._getframe(1)) and link_outside(args, 0, (1,)):
                raise PermissionError("sandbox file access stays inside the scratch directory")
            return
        if event in {"os.mkdir", "os.chmod"}:
            if is_snippet(sys._getframe(1)) and link_outside(args, 0, (2,)):
                raise PermissionError("sandbox file access stays inside the scratch directory")
            return
        if event == "os.truncate":
            if is_snippet(sys._getframe(1)) and link_outside(args, 0):
                raise PermissionError("sandbox file access stays inside the scratch directory")
            return
        if event == "os.utime":
            if is_snippet(sys._getframe(1)) and link_outside(args, 0, (3,)):
                raise PermissionError("sandbox file access stays inside the scratch directory")
            return
        if event == "os.chdir":
            # One argument, the path the caller passed. The audit runs before
            # the process current directory changes. A junction qualifies as
            # outside. An interpreter read root stays allowed.
            if not args or chdir_outside(args[0]):
                raise PermissionError("sandbox file access stays inside the scratch directory")
            return
        if event in {"os.listdir", "os.scandir"}:
            # Index 0 is the directory, or None when the caller omits it.
            # None and '.' follow the process cwd's final path. Joining '.'
            # onto the captured scratch root stays inside while that cwd is a
            # junction. Any other path, including 'junc', still uses listing_outside.
            target = args[0] if args else None
            if lists_cwd(target):
                refused = process_cwd_outside()
            else:
                refused = listing_outside(target)
            if refused:
                raise PermissionError("sandbox file access stays inside the scratch directory")
            return
        if event == "import":
            name = args[0] if args else ""
            root_name = str(name or "").split(".", 1)[0]
            if root_name and root_name not in allowed and is_snippet(sys._getframe(1)):
                raise ImportError(f"module {name!r} is not allowed in the sandbox")
            return
        if event in {"ctypes.dlopen", "ctypes.dlsym", "ctypes.cdll"}:
            if _ctypes_system_dll_during_import(event, args):
                return
            if is_snippet(sys._getframe(1), ("ctypes",)):
                raise PermissionError("process launch is not allowed in the sandbox")
            return
        if event in {"socket.__new__", "socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg"}:
            if is_snippet(sys._getframe(1), net_prefixes):
                raise PermissionError("network access is not allowed in the sandbox")
            return
        if event == "open":
            path = args[0] if args else None
            mode = args[1] if len(args) > 1 else None
            flags = args[2] if len(args) > 2 else 0
            writing = isinstance(mode, str) and any(flag in mode for flag in ("w", "a", "x", "+"))
            if isinstance(mode, int) and mode & write_flags:
                writing = True
            if isinstance(flags, int) and flags & write_flags:
                writing = True
            if writing and outside(path):
                raise PermissionError("sandbox file access stays inside the scratch directory")
            if not writing and read_blocked(path):
                raise PermissionError("sandbox file access stays inside the scratch directory")
            if extra_name(path):
                raise PermissionError("sandbox file access stays inside the scratch directory")
            return
        return

    return hook


# Names of C calls that open a connection or start a process. The callable
# object can be peeled out of a proxy; the call itself still shows up here.
_MONITORED_CALLS = frozenset(
    {
        "curl_easy_perform",
        "curl_easy_init",
        "curl_easy_impersonate",
        "_curl_easy_setopt",
        "curl_multi_perform",
        "curl_easy_send",
        "curl_easy_recv",
        "WinExec",
        "CreateProcessW",
        "CreateProcessA",
        "ShellExecuteW",
        "ShellExecuteA",
        "_wsystem",
    }
)
_MONITORING = False
_MONITOR_INSTALLED = False


def _install_call_monitor() -> None:
    """Register a call monitor the snippet cannot switch off.

    The callback closes over its own reentry flag. Rebinding the module global
    `_MONITORING`, or replacing `sys.monitoring.set_events`, does not reach it.
    yfinance still calls libcurl from a curl_cffi frame that sits under yfinance,
    not under the snippet.
    """
    global _MONITOR_INSTALLED
    if _MONITOR_INSTALLED:
        return
    state = [False]
    deny = PermissionError
    getframe = sys._getframe
    process_names = _PROCESS_CALL_NAMES
    monitored = _MONITORED_CALLS
    curl_drivers = _CURL_DRIVER_CALLS

    def kind_of(func) -> str:
        name = getattr(func, "__name__", None)
        if name in process_names:
            return "process"
        qual = getattr(func, "__qualname__", None)
        mod = getattr(type(func), "__module__", "") or ""
        if mod == "ctypes" or mod.startswith("ctypes."):
            # WinExec/CreateProcess already classified above. Other CFuncPtr
            # calls (CLSIDFromString for platformdirs) are not process spawns;
            # keep a separate kind so site-packages import-time use can pass
            # while snippet ctypes stays blocked in the monitor.
            return "ctypes"
        if name in monitored or name in curl_drivers or name == "<cdata>":
            return "network"
        if isinstance(name, str) and (name.startswith("curl_") or name.startswith("_curl_")):
            return "network"
        if isinstance(qual, str) and qual.startswith("Lib."):
            return "network"
        return ""

    # Stack walk is local so a snippet cannot swap _snippet_from or set _IMPORT_DEPTH.
    user_frames = _USER_CODE_FRAMES
    worker_file = _WORKER_FILE
    skip_mod = _skip_frame
    is_library = _frame_is_library
    mod_name = _module_name
    drivers = _CURL_DRIVER_CALLS | _MONITORED_CALLS

    def is_snippet(frame, prefixes: tuple[str, ...] = ()) -> bool:
        while frame is not None:
            if skip_mod(frame) or os.path.normcase(frame.f_code.co_filename) == worker_file:
                frame = frame.f_back
                continue
            name = mod_name(frame)
            if any(name == prefix or name.startswith(prefix + ".") for prefix in prefixes):
                frame = frame.f_back
                continue
            if frame.f_code.co_filename in user_frames:
                return True
            if is_library(frame):
                return False
            return True
        return True

    def _sealed_monitor(code, offset, func, arg0):
        if state[0]:
            return None
        kind = kind_of(func)
        if not kind:
            return None
        state[0] = True
        try:
            frame = getframe(1)
            name = getattr(func, "__name__", None)
            if name in drivers:
                while frame is not None and (
                    mod_name(frame) == "curl_cffi" or str(mod_name(frame)).startswith("curl_cffi.")
                ):
                    frame = frame.f_back
            if is_snippet(frame):
                if kind == "ctypes":
                    # Class bodies under site-packages are not yet in
                    # _codes_for, so is_snippet is a false positive. Stdlib
                    # spoof (co_filename → gzip.__file__) has no site-packages.
                    path = ((frame.f_code.co_filename if frame else "") or "").replace("\\", "/").lower()
                    if "site-packages" in path:
                        return None
                    raise deny("process launch is not allowed in the sandbox")
                if kind == "process":
                    raise deny("process launch is not allowed in the sandbox")
                raise deny("network access is not allowed in the sandbox")
        finally:
            state[0] = False
        return None

    tool_id = 1
    sys.monitoring.use_tool_id(tool_id, "prometheus-sandbox")
    sys.monitoring.register_callback(tool_id, sys.monitoring.events.CALL, _sealed_monitor)
    sys.monitoring.set_events(tool_id, sys.monitoring.events.CALL)

    def _refuse_monitor_change(*_args, **_kwargs):
        raise PermissionError("sandbox monitoring cannot be changed")

    mon = sys.monitoring
    for method in (
        "set_events",
        "set_local_events",
        "register_callback",
        "free_tool_id",
        "restart_events",
        "use_tool_id",
        "clear_tool_id",
    ):
        try:
            setattr(mon, method, _refuse_monitor_change)
        except (AttributeError, TypeError):
            continue
    _MONITOR_INSTALLED = True


def _run(code: str) -> dict:
    _install_file_jail()
    _install_process_block()
    _install_audit_hook()
    _install_call_monitor()
    previous_import = _install_import_guard()
    restore_importlib = _install_importlib_guard()
    limit = _capture_limit()
    stdout_buf = _CappedText(limit)
    stderr_buf = _CappedText(min(limit, 32_000))
    g: dict = {"__builtins__": SAFE_GLOBALS, "__name__": "__main__"}
    try:
        try:
            with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
                exec(compile(code, "<sandbox>", "exec"), g, g)
        except Exception as e:
            return {
                "ok": False,
                "error": f"{type(e).__name__}: {e}",
                "traceback": traceback.format_exc(),
                "stdout": stdout_buf.getvalue(),
                "stderr": stderr_buf.getvalue(),
            }
        return {
            "ok": True,
            "stdout": stdout_buf.getvalue(),
            "stderr": stderr_buf.getvalue(),
        }
    finally:
        b.__import__ = previous_import
        restore_importlib()


def main() -> None:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw)
        code = payload.get("code", "")
    except Exception as e:
        print(json.dumps({"ok": False, "error": f"invalid worker input: {e}"}))
        return
    if not isinstance(code, str):
        print(json.dumps({"ok": False, "error": "code must be a string"}))
        return
    out = _run(code)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
