"""
Runs in a child process (see python_sandbox.py). Restricted builtins + import whitelist.
Not a cryptographic sandbox; intended for model-generated snippets with timeout isolation.
"""
from __future__ import annotations

import builtins as b
import contextlib
import io
import json
import os
import sys
import traceback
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
    root = Path.cwd().resolve()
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
        if isinstance(file, (str, bytes, os.PathLike)) and _mode_writes(mode):
            file = inside(file)
        return real_open(file, mode, *args, **kwargs)

    write_flags = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC

    def guarded_os_open(path, flags, mode=0o777, *, dir_fd=None):
        if dir_fd is None and flags & write_flags:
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
    for name in ("remove", "unlink", "mkdir", "rmdir"):
        current = getattr(os, name, None)
        if current is not None:
            setattr(os, name, guard_one(current))
    for name in ("rename", "replace"):
        current = getattr(os, name, None)
        if current is not None:
            setattr(os, name, guard_two(current))


def _run(code: str) -> dict:
    _install_file_jail()
    limit = _capture_limit()
    stdout_buf = _CappedText(limit)
    stderr_buf = _CappedText(min(limit, 32_000))
    g: dict = {"__builtins__": SAFE_GLOBALS, "__name__": "__main__"}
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
