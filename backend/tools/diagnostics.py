"""Deterministic compile + test sensors. The model does not get to declare victory."""
from __future__ import annotations

import atexit
import json
import os
import py_compile
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional

from tools.lsp_client import run_lsp_diagnostics
from tools.overlay_workspace import OverlayWorkspace


def syntax_check_python(workspace: OverlayWorkspace, rel_paths: Optional[list[str]] = None) -> dict[str, Any]:
    paths = rel_paths or [p for p in workspace.changed_paths() if p.endswith(".py")]
    errors: list[dict[str, str]] = []
    checked = 0
    for rel in paths:
        if not rel.endswith(".py"):
            continue
        try:
            text = workspace.raw_text(rel)
        except (OSError, FileNotFoundError, ValueError):
            continue
        checked += 1
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tmp:
            tmp.write(text)
            tmp_path = tmp.name
        try:
            py_compile.compile(tmp_path, doraise=True)
        except py_compile.PyCompileError as e:
            errors.append({"path": rel, "error": str(e)})
        finally:
            Path(tmp_path).unlink(missing_ok=True)
    return {"ok": not errors, "checked": checked, "errors": errors}


def lsp_check_python(workspace: OverlayWorkspace, rel_paths: Optional[list[str]] = None) -> dict[str, Any]:
    """Language-server diagnostics after edits. Falls back to bundled prometheus-pylsp."""
    try:
        result = run_lsp_diagnostics(workspace, rel_paths)
    except Exception as e:
        result = {"ok": True, "engine": "off", "error": str(e), "diagnostics": [], "checked": 0}
    try:
        from tools.lsp_detect import install_missing

        result["servers"] = install_missing(workspace.root)
        result["diagnostics"] = list(result.get("diagnostics") or []) + _missing_server_notes(
            workspace,
            rel_paths,
        )
        extra = _installed_language_diagnostics(workspace, rel_paths)
        result["diagnostics"] = list(result.get("diagnostics") or []) + extra
        if any(row.get("severity") == "error" for row in extra):
            result["ok"] = False
    except Exception:
        result["servers"] = []
    return result


def _missing_server_notes(workspace: OverlayWorkspace, rel_paths: Optional[list[str]]) -> list[dict[str, Any]]:
    """Name the server a non-Python file needs when that server is not installed."""
    from tools.lsp_detect import language_for_path, server_for_path

    paths = list(rel_paths or [])
    if not paths:
        paths = [p for p in workspace.changed_paths() if language_for_path(p) not in ("", "python")]
    notes: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rel in paths:
        language = language_for_path(rel)
        if not language or language == "python" or language in seen:
            continue
        row = server_for_path(workspace.root, rel)
        if not row or row.get("installed"):
            continue
        seen.add(language)
        install = " ".join(str(part) for part in (row.get("install") or []))
        message = f"{row.get('binary')} is not installed for {language}."
        if install:
            message += f" Install with: {install}"
        notes.append(
            {
                "path": rel.replace("\\", "/"),
                "line": 1,
                "col": 1,
                "severity": "warning",
                "message": message,
                "source": "lsp-detect",
            }
        )
    return notes


def _installed_language_diagnostics(workspace: OverlayWorkspace, rel_paths: Optional[list[str]]) -> list[dict[str, Any]]:
    """Ask an installed non-Python language server for diagnostics on these files."""
    from tools.lsp_client import LspClient, uri_to_path
    from tools.lsp_detect import language_for_path, server_for_path

    groups: dict[str, list[tuple[str, str]]] = {}
    for rel in list(rel_paths or []):
        language = language_for_path(rel)
        if not language or language == "python":
            continue
        row = server_for_path(workspace.root, rel)
        if not row or not row.get("installed"):
            continue
        groups.setdefault(str(row.get("binary") or ""), []).append((rel, language))
    found: list[dict[str, Any]] = []
    for binary, files in groups.items():
        if not binary:
            continue
        client = LspClient([binary], workspace.root, timeout_sec=2.0)
        try:
            client.initialize()
            opened = 0
            for rel, language in files[:8]:
                try:
                    text = workspace.raw_text(rel)
                except (OSError, FileNotFoundError, ValueError):
                    continue
                client.did_open(rel, text, language)
                opened += 1
            if opened and hasattr(client, "wait_diagnostics"):
                client.wait_diagnostics(expected=opened, timeout=1.5)
            for uri, items in (getattr(client, "diagnostics", None) or {}).items():
                try:
                    rel_s = str(Path(uri_to_path(uri)).resolve().relative_to(workspace.root.resolve())).replace("\\", "/")
                except Exception:
                    rel_s = Path(uri_to_path(uri)).name
                for item in list(items or [])[:20]:
                    start = ((item.get("range") or {}).get("start") or {})
                    found.append(
                        {
                            "path": rel_s,
                            "line": int(start.get("line") or 0) + 1,
                            "col": int(start.get("character") or 0) + 1,
                            "severity": "error" if int(item.get("severity") or 1) <= 1 else "warning",
                            "message": str(item.get("message") or "")[:240],
                            "source": binary,
                        }
                    )
        except Exception:
            continue
        finally:
            try:
                client.close()
            except Exception:
                pass
    return found


def _no_test_suite(root: Path, path: str = "") -> bool:
    """A folder with no tests is not a failed run. A named test path still runs."""
    if (path or "").strip():
        return False
    if discover_test_target(root):
        return False
    if _npm_test_cmd(root):
        return False
    if (root / "Cargo.toml").is_file() and shutil.which("cargo"):
        return False
    if (root / "go.mod").is_file() and shutil.which("go"):
        return False
    return True


def discover_test_target(root: Path) -> Optional[str]:
    if (root / "tests").is_dir():
        return "tests"
    if (root / "test").is_dir():
        return "test"
    py_tests = list(root.glob("test_*.py")) + list(root.glob("*_test.py"))
    if py_tests:
        return str(py_tests[0].name)
    return None


_PACKAGE_MAX = 256_000


def _npm_test_cmd(root: Path) -> Optional[list[str]]:
    pkg = root / "package.json"
    if not pkg.is_file() or not shutil.which("npm"):
        return None
    try:
        if pkg.stat().st_size > _PACKAGE_MAX:
            return None
        with pkg.open("r", encoding="utf-8") as handle:
            text = handle.read(_PACKAGE_MAX)
            if handle.read(1):
                return None
        data = json.loads(text)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    scripts = data.get("scripts") or {}
    if not isinstance(scripts, dict) or "test" not in scripts:
        return None
    return ["npm", "test", "--silent"]


_PYTEST_FUNC = re.compile(r"^def test_\w+", re.M)
_PYTEST_MARK = re.compile(r"^\s*@pytest\.", re.M)
_WORKER_LOCK = threading.Lock()
_WORKER: subprocess.Popen[str] | None = None
_WORKER_JOB: Any = None
_TEST_RUN_ID: str | None = None


def _read_test_head(path: Path) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            return handle.read(80_000)
    except OSError:
        return ""


def _file_is_stdlib_unittest(path: Path) -> bool:
    """True when the file is unittest.TestCase and does not need pytest."""
    text = _read_test_head(path)
    if not text or "TestCase" not in text:
        return False
    if "import pytest" in text or "from pytest" in text:
        return False
    if _PYTEST_FUNC.search(text) or _PYTEST_MARK.search(text):
        return False
    return True


def _collect_test_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    from tools.workspace_io import walk_tree

    found: list[Path] = []
    for dirpath, _dirnames, filenames in walk_tree(directory):
        for name in filenames:
            if not (name.startswith("test_") or name.endswith("_test.py")) or not name.endswith(".py"):
                continue
            found.append(Path(dirpath) / name)
            if len(found) >= 40:
                return found
    return found


def _dir_is_stdlib_unittest(directory: Path) -> bool:
    files = _collect_test_files(directory)
    if not files:
        return False
    # unittest discover's default pattern misses *_test.py. Keep pytest for those.
    if any(not path.name.startswith("test_") for path in files):
        return False
    return all(_file_is_stdlib_unittest(path) for path in files)


def unittest_discover_args(root: Path, path: str = "") -> Optional[tuple[str, str]]:
    """
    (start_dir, pattern) when this tree can be executed with stdlib unittest.

    Pytest-style tests, npm/cargo/go projects, and mixed trees return None so the
    existing command is unchanged.
    """
    explicit = (path or "").strip().replace("\\", "/")
    if explicit and explicit not in (".", "tests", "test"):
        try:
            (root / explicit).resolve().relative_to(Path(root).resolve())
        except (OSError, ValueError):
            return None
    if (root / "pytest.ini").is_file() or (root / "conftest.py").is_file():
        return None
    if explicit.endswith(".py"):
        file = root / explicit
        if not file.is_file() or not _file_is_stdlib_unittest(file):
            return None
        parent = Path(explicit).parent.as_posix()
        start = "." if parent in ("", ".") else parent
        return start, Path(explicit).name
    if explicit and explicit not in (".", "tests", "test"):
        candidate = root / explicit
        if not candidate.is_dir() or not _dir_is_stdlib_unittest(candidate):
            return None
        return explicit, "test*.py"
    target = explicit or discover_test_target(root) or "tests"
    if target in ("", "."):
        directory = root
        label = "."
    else:
        directory = root / target
        label = target
    if not _dir_is_stdlib_unittest(directory):
        return None
    return label, "test*.py"


def _venv_python(folder: Path) -> Optional[str]:
    for rel in (Path("Scripts") / "python.exe", Path("bin") / "python", Path("python.exe")):
        candidate = folder / rel
        if candidate.is_file():
            return str(candidate)
    return None


def _poetry_env(root: Path) -> Optional[str]:
    """`poetry env info -p` for a Poetry project (QA-50). Cached per root; 8 s cap."""
    key = str(root)
    if key in _POETRY_CACHE:
        return _POETRY_CACHE[key]
    try:
        from agents.run_control import active_stop_reason

        if active_stop_reason():
            return None
    except Exception:
        pass
    found = None
    try:
        text = (root / "pyproject.toml").read_text(encoding="utf-8", errors="replace")
        if "[tool.poetry" in text and shutil.which("poetry"):
            proc = subprocess.run(
                ["poetry", "env", "info", "-p"], cwd=str(root), capture_output=True, text=True, timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            line = (proc.stdout or "").strip().splitlines()[-1:] or [""]
            if proc.returncode == 0 and line[0]:
                found = _venv_python(Path(line[0].strip()))
    except Exception:
        found = None
    _POETRY_CACHE[key] = found
    return found


_POETRY_CACHE: dict = {}


def project_python(root: Path) -> str:
    """Interpreter that already has this checkout installed, when one exists.

    QA-50: ./.venv, ./venv, ./env, ./.env, then $VIRTUAL_ENV / $CONDA_PREFIX when they
    belong to this checkout, then the Poetry env.
    """
    root = Path(root)
    for name in (".venv", "venv", "env", ".env"):
        if (root / name).is_dir():
            found = _venv_python(root / name)
            if found:
                return found
    for var in ("VIRTUAL_ENV", "CONDA_PREFIX"):
        raw = (os.environ.get(var) or "").strip()
        if raw:
            try:
                Path(raw).resolve().relative_to(root.resolve())
            except (OSError, ValueError):
                continue
            found = _venv_python(Path(raw))
            if found:
                return found
    poetry = _poetry_env(root)
    if poetry:
        return poetry
    if getattr(sys, "frozen", False):
        # A packaged sidecar's sys.executable is the server itself. `-m pytest`
        # would boot a second server, so use a Python on PATH instead.
        for name in ("python", "python3", "py"):
            found = shutil.which(name)
            if found and "WindowsApps" not in found:
                return found
    return sys.executable


def _unittest_command(start: str, pattern: str) -> list[str]:
    return [
        sys.executable,
        "-m",
        "unittest",
        "discover",
        "-s",
        start,
        "-p",
        pattern,
        "-t",
        ".",
        "-q",
    ]


def discover_test_command(root: Path, path: str = "") -> list[str]:
    parts = (path or "").split()
    if len(parts) > 1 and all(p.endswith(".py") and (Path(root) / p).is_file() for p in parts):
        return [sys.executable, "-m", "pytest", *parts, "-q", "--tb=short", "-p", "no:cacheprovider"]
    unit = unittest_discover_args(root, path)
    if unit is not None:
        return _unittest_command(unit[0], unit[1])
    explicit = (path or "").strip()
    if explicit.endswith(".py") or (explicit and explicit not in (".", "tests", "test")):
        try:
            (root / explicit).resolve().relative_to(Path(root).resolve())
        except (OSError, ValueError):
            explicit = ""
        else:
            return [sys.executable, "-m", "pytest", explicit, "-q", "--tb=short", "-p", "no:cacheprovider"]
    npm = _npm_test_cmd(root)
    if npm and not (root / "pytest.ini").is_file() and not (root / "tests").is_dir() and not list(root.glob("test_*.py")):
        return npm
    if (root / "Cargo.toml").is_file() and shutil.which("cargo") and not (root / "tests").is_dir():
        return ["cargo", "test", "--quiet"]
    if (root / "go.mod").is_file() and shutil.which("go") and not (root / "tests").is_dir():
        return ["go", "test", "./..."]
    target = explicit or discover_test_target(root) or "tests"
    try:
        import pytest  # noqa: F401

        has_pytest = True
    except Exception:
        has_pytest = bool(shutil.which("pytest"))
    if has_pytest:
        return [sys.executable, "-m", "pytest", target, "-q", "--tb=short", "-p", "no:cacheprovider", "--continue-on-collection-errors"]
    start = target if target not in ("", ".") else "."
    return [sys.executable, "-m", "unittest", "discover", "-s", start, "-t", ".", "-q"]


def _unittest_args_from_cmd(cmd: list[str]) -> Optional[tuple[str, str]]:
    if "unittest" not in cmd or "discover" not in cmd:
        return None
    start = "."
    pattern = "test*.py"
    if "-s" in cmd:
        start = cmd[cmd.index("-s") + 1]
    if "-p" in cmd:
        pattern = cmd[cmd.index("-p") + 1]
    return start, pattern


def _take_worker_job() -> Any:
    global _WORKER_JOB
    job = _WORKER_JOB
    _WORKER_JOB = None
    return job


def _close_job_handle(job: Any) -> None:
    if not job:
        return
    from tools.code_exec import _release_job_handle

    # _close_job is the success close. A raise before CloseHandle still
    # closes this handle once. A returned close is not closed again.
    _release_job_handle([job])


def _arm_worker_job(proc: subprocess.Popen[str]) -> None:
    """Put the warm worker in the same kill-on-close job spawn_limited uses.

    Assignment happens before any unittest line is sent, so a process the
    test starts later is in the job. Closing the handle reaps that tree.
    """
    global _WORKER_JOB
    from tools.code_exec import _assign_job, _open_kill_job, _release_job_handle

    job = _open_kill_job()
    if job and not _assign_job(job, proc):
        # The process is not in the job. Close the handle and leave it off
        # this worker. A raising _close_job still CloseHandles once.
        holder = [job]
        _release_job_handle(holder)
        job = holder[0]
    _WORKER_JOB = job


def shutdown_test_worker() -> None:
    """Stop the warm unittest interpreter, if one is running."""
    global _WORKER
    with _WORKER_LOCK:
        proc = _WORKER
        _WORKER = None
        job = _take_worker_job()
    # Close the job first so a grandchild this worker already started dies with it.
    _close_job_handle(job)
    if proc is None:
        return
    try:
        if proc.poll() is None and proc.stdin is not None:
            proc.stdin.write('{"cmd":"stop"}\n')
            proc.stdin.flush()
    except Exception:
        pass
    try:
        proc.wait(timeout=1.0)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _kill_test_worker() -> None:
    global _WORKER
    proc = _WORKER
    _WORKER = None
    # Close the job first so a grandchild this worker already started dies with it.
    _close_job_handle(_take_worker_job())
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.kill()
    except Exception:
        pass
    try:
        proc.wait(timeout=2)
    except Exception:
        pass
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass


def _ensure_test_worker() -> subprocess.Popen[str]:
    global _WORKER
    if _WORKER is not None and _WORKER.poll() is None and _WORKER.stdin and _WORKER.stdout:
        return _WORKER
    old = _WORKER
    _WORKER = None
    _close_job_handle(_take_worker_job())
    if old is not None and old.poll() is None:
        try:
            old.kill()
        except Exception:
            pass
    from tools.win_subprocess import popen_hidden

    script = Path(__file__).with_name("test_worker.py")
    env = os.environ.copy()
    env["JARVIS_TEST_PARENT_PID"] = str(os.getpid())
    if getattr(sys, "frozen", False):
        # Packaged: the sidecar exe runs tools.test_worker when this is set
        # (prometheus_sidecar.py). There is no test_worker.py on disk.
        env["PROMETHEUS_TEST_WORKER"] = "1"
        argv = [sys.executable]
    else:
        argv = [sys.executable, str(script)]
    _WORKER = popen_hidden(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        cwd=tempfile.gettempdir(),
    )
    _arm_worker_job(_WORKER)
    return _WORKER


def _read_worker_line(proc: subprocess.Popen[str], sink: queue.Queue[str]) -> None:
    try:
        if proc.stdout is None:
            sink.put("")
            return
        sink.put(proc.stdout.readline())
    except Exception:
        sink.put("")


def _worker_request(job: dict[str, str], timeout: float) -> dict[str, Any]:
    """Run one unittest job. Restarts the worker if it dies before the job."""
    payload = json.dumps(job) + "\n"
    with _WORKER_LOCK:
        proc = _ensure_test_worker()
        try:
            assert proc.stdin is not None
            proc.stdin.write(payload)
            proc.stdin.flush()
        except Exception:
            _kill_test_worker()
            proc = _ensure_test_worker()
            assert proc.stdin is not None
            proc.stdin.write(payload)
            proc.stdin.flush()
        deadline = time.monotonic() + timeout
        extra: list[str] = []
        line_q: queue.Queue[str] = queue.Queue()

        def _arm() -> None:
            threading.Thread(target=_read_worker_line, args=(proc, line_q), daemon=True).start()

        def _halted() -> dict[str, Any] | None:
            # The suite prints one JSON line when it finishes. A blocking read
            # would let that child keep writing after Stop.
            if not _TEST_RUN_ID:
                return None
            halt = _stopped_test_run(_TEST_RUN_ID)
            if not halt:
                return None
            _kill_test_worker()
            return {
                "ok": False,
                "passed": False,
                "skipped": True,
                "error": halt,
                "summary": halt,
            }

        _arm()
        while True:
            halted = _halted()
            if halted is not None:
                return halted
            remain = deadline - time.monotonic()
            if remain <= 0:
                _kill_test_worker()
                return {"ok": False, "passed": False, "error": "tests timed out", "summary": "tests timed out"}
            try:
                line = line_q.get(timeout=min(0.05, remain))
            except queue.Empty:
                continue
            halted = _halted()
            if halted is not None:
                return halted
            if line == "":
                _kill_test_worker()
                summary = "\n".join(extra).strip() or "test worker exited"
                return {"ok": False, "passed": False, "returncode": 1, "error": summary, "summary": summary}
            stripped = line.strip()
            if stripped.startswith("{") and stripped.endswith("}"):
                try:
                    data = json.loads(stripped)
                except json.JSONDecodeError:
                    extra.append(stripped)
                    _arm()
                    continue
                if isinstance(data, dict) and "passed" in data:
                    if extra:
                        data["summary"] = ("\n".join(extra) + "\n" + str(data.get("summary") or ""))[-2500:]
                    return data
            extra.append(stripped)
            _arm()


atexit.register(shutdown_test_worker)


def _run_unittest_sandboxed(
    dest: Path,
    start: str,
    pattern: str,
    timeout: float,
    env: dict[str, str] | None,
    python: str,
) -> dict[str, Any]:
    """One unittest job in the require_job spawn. The loader walks the scratch copy."""
    from tools.code_exec import spawn_limited

    placed = dest / "_prometheus_test_worker.py"
    placed.write_bytes(Path(__file__).with_name("test_worker.py").read_bytes())
    payload = json.dumps({"root": ".", "start": start or ".", "pattern": pattern or "test*.py"}) + "\n"
    run_env = dict(env) if env else os.environ.copy()
    run_env.pop("JARVIS_TEST_PARENT_PID", None)
    run_env.pop("PROMETHEUS_TEST_WORKER", None)
    spawned = spawn_limited(
        [python or sys.executable, str(placed)],
        cwd=Path(dest),
        env=run_env,
        timeout_sec=timeout,
        stdin_text=payload,
        run_id=_TEST_RUN_ID,
        require_job=True,
    )
    if str(spawned.get("containment") or "") == "blocked":
        message = str(spawned.get("error") or "The sandbox could not be armed.")
        return {
            "ok": False,
            "passed": False,
            "returncode": -1,
            "summary": message,
            "error": message,
            "containment": "blocked",
        }
    if spawned.get("cancelled"):
        message = str(spawned.get("error") or "Stopped by user.")
        return {
            "ok": False,
            "passed": False,
            "skipped": True,
            "error": message,
            "summary": message,
            "containment": spawned.get("containment") or "job",
        }
    text = str(spawned.get("stdout") or "")
    parsed: dict[str, Any] | None = None
    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if not (stripped.startswith("{") and stripped.endswith("}")):
            continue
        try:
            candidate = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, dict) and "passed" in candidate:
            parsed = candidate
            break
    if parsed is None:
        detail = (text + "\n" + str(spawned.get("stderr") or "")).strip()
        detail = detail or str(spawned.get("error") or "test worker exited")
        return {
            "ok": False,
            "passed": False,
            "returncode": 1,
            "error": detail[-2500:],
            "summary": detail[-2500:],
            "containment": spawned.get("containment") or "job",
        }
    parsed["containment"] = spawned.get("containment") or "job"
    return parsed


def _format_worker_result(cmd: list[str], data: dict[str, Any]) -> dict[str, Any]:
    summary = str(data.get("summary") or data.get("error") or "")
    passed = bool(data.get("passed"))
    out: dict[str, Any] = {
        "ok": passed,
        "passed": passed,
        "returncode": int(data.get("returncode") if data.get("returncode") is not None else (0 if passed else 1)),
        "command": " ".join(cmd),
        "stdout": summary[-6000:],
        "stderr": "",
        "summary": summary[-2500:],
    }
    if data.get("error") and not passed:
        out["error"] = data.get("error")
    return out


def _read_tail(stream, limit: int, sink: list[str]) -> None:
    """Keep only the last `limit` characters. Earlier blocks are dropped."""
    if stream is None:
        return
    chunks: list[str] = []
    total = 0
    try:
        while True:
            block = stream.read(8192)
            if not block:
                break
            chunks.append(block)
            total += len(block)
            while total > limit + 8192 and len(chunks) > 1:
                total -= len(chunks[0])
                del chunks[0]
        text = "".join(chunks)
        sink.append(text[-limit:] if len(text) > limit else text)
    except Exception:
        sink.append("")


def _run_command(
    dest: Path,
    cmd: list[str],
    timeout_sec: float,
    env: dict[str, str] | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Run one test command in the same require_job spawn as run_script.

    The child is an AppContainer over a scratch copy. If that sandbox cannot
    be armed, this returns blocked and does not start a plain process.
    """
    from tools.code_exec import spawn_limited

    run_env = dict(env) if env else os.environ.copy()
    limit = max(5.0, min(float(timeout_sec), 120.0))
    try:
        spawned = spawn_limited(
            list(cmd),
            cwd=Path(dest),
            env=run_env,
            timeout_sec=limit,
            run_id=run_id or _TEST_RUN_ID,
            require_job=True,
        )
    except OSError as exc:
        return {
            "ok": False,
            "passed": False,
            "returncode": -1,
            "command": " ".join(cmd),
            "stdout": "",
            "stderr": "",
            "summary": str(exc),
            "error": str(exc),
            "containment": "blocked",
        }
    stdout = str(spawned.get("stdout") or "")[-6000:]
    stderr = str(spawned.get("stderr") or "")[-3000:]
    timed_out = bool(spawned.get("timed_out"))
    cancelled = bool(spawned.get("cancelled"))
    if timed_out:
        stderr = (stderr + "\n[timeout]")[-3000:]
    containment = str(spawned.get("containment") or "")
    if containment == "blocked":
        message = str(spawned.get("error") or "The sandbox could not be armed.")
        return {
            "ok": False,
            "passed": False,
            "returncode": -1,
            "command": " ".join(cmd),
            "stdout": stdout,
            "stderr": stderr,
            "summary": message,
            "error": message,
            "containment": "blocked",
        }
    code = spawned.get("returncode")
    combined = (stdout + "\n" + stderr).strip()
    if "unittest" in cmd and ("NO TESTS RAN" in combined or "Ran 0 tests" in combined):
        if "No tests ran" not in combined:
            combined = (combined + "\nNo tests ran.").strip()
        cancelled_text = ""
    else:
        cancelled_text = "Stopped by user." if cancelled else ""
    passed = (
        not timed_out
        and not cancelled
        and containment != "blocked"
        and code == 0
        and bool(spawned.get("ok"))
    )
    if "unittest" in cmd and "No tests ran" in combined:
        passed = False
    result = {
        "ok": passed,
        "passed": passed,
        "returncode": -1 if timed_out or cancelled else code,
        "command": " ".join(cmd),
        "stdout": stdout,
        "stderr": stderr,
        "summary": (cancelled_text or combined)[-2500:],
        "containment": containment or "job",
    }
    if cancelled:
        result["skipped"] = True
        result["error"] = str(spawned.get("error") or "Stopped by user.")
        result["passed"] = False
        result["ok"] = False
        result["summary"] = result["error"]
    elif timed_out:
        result["error"] = "timeout"
    elif not passed and spawned.get("error"):
        result["error"] = str(spawned.get("error"))
    return result


def related_tests(root: Path, changed: list[str], limit: int = 6) -> str:
    """Space-joined test files for changed modules (tests/test_<stem>.py, <dir>/test_<stem>.py).

    A whole large suite (pydantic: 4k tests, optional deps missing) times out or aborts on
    collection, so every run_tests after a patch read as a failure (QA-56).
    """
    picks: list[str] = []
    for rel in changed or []:
        p = Path(rel)
        if p.suffix != ".py" or p.name.startswith("test_") or p.name.endswith("_test.py"):
            if p.suffix == ".py" and (root / rel).is_file() and p.name.startswith("test_"):
                picks.append(rel.replace("\\", "/"))
            continue
        stem = p.stem.lstrip("_") or p.stem
        names = {f"test_{stem}.py", f"{stem}_test.py"}
        if stem in ("__init__", "init", "main"):
            names = {f"test_{p.parent.name}.py"} if p.parent.name else set()
        for tdir in ("tests", "test", str(p.parent / "tests"), str(p.parent)):
            for name in names:
                cand = root / tdir / name
                if cand.is_file():
                    picks.append(str(Path(tdir) / name).replace("\\", "/"))
    picks = list(dict.fromkeys(picks))[:limit]
    return " ".join(picks)


def _stopped_test_run(run_id: str | None = None) -> str | None:
    """A run that is already stopped must not start pytest, npm, cargo, or go."""
    try:
        from agents.run_control import current_run_id, stop_reason

        rid = run_id or current_run_id()
        if not rid:
            return None
        return stop_reason(rid)
    except Exception:
        return None


def run_python_tests(
    workspace: OverlayWorkspace,
    *,
    path: str = "",
    timeout_sec: float = 45.0,
    include_all: bool = True,
    run_id: str | None = None,
) -> dict[str, Any]:
    halt = _stopped_test_run(run_id)
    if halt:
        return {
            "ok": False,
            "passed": False,
            "skipped": True,
            "command": "",
            "summary": halt,
            "error": halt,
        }
    from agents.execution_policy import deny_if_blocked

    blocked = deny_if_blocked("host_exec")
    if blocked:
        err = str(blocked.get("error") or "Host execution blocked by run mode.")
        return {
            "ok": False,
            "passed": False,
            "skipped": True,
            "blocked": True,
            "run_mode": blocked.get("run_mode"),
            "command": "",
            "summary": err,
            "error": err,
        }
    global _TEST_RUN_ID
    previous_run = _TEST_RUN_ID
    _TEST_RUN_ID = run_id
    dest = Path(tempfile.mkdtemp(prefix="prometheus-swe-test-"))
    try:
        workspace.materialize(dest, include_all=include_all)
        halt = _stopped_test_run(run_id)
        if halt:
            return {
                "ok": False,
                "passed": False,
                "skipped": True,
                "command": "",
                "summary": halt,
                "error": halt,
            }
        if _no_test_suite(dest, path):
            return {
                "ok": True,
                "passed": True,
                "skipped": True,
                "command": "",
                "summary": "No test suite in this folder.",
            }
        if not (path or "").strip():
            path = related_tests(dest, workspace.changed_paths()) or ""
        cmd = discover_test_command(dest, path)
        py = project_python(Path(workspace.root))
        if cmd and cmd[0] == sys.executable and py != sys.executable:
            cmd = [py, *cmd[1:]]
        run_env = os.environ.copy()
        prefix = str(dest)
        if (dest / "src").is_dir():
            prefix = str(dest / "src") + os.pathsep + prefix
        prior = run_env.get("PYTHONPATH")
        if cmd and cmd[0] != sys.executable:
            # QA-50: the project's own interpreter must not inherit the server's
            # PYTHONPATH (its site-packages shadow the project's packages).
            prior = ""
        run_env["PYTHONPATH"] = prefix if not prior else prefix + os.pathsep + prior
        limit = max(5.0, min(float(timeout_sec), 120.0))
        unit = _unittest_args_from_cmd(cmd)
        if unit is not None:
            data = _run_unittest_sandboxed(dest, unit[0], unit[1], limit, run_env, cmd[0])
            if data.get("skipped") or data.get("containment") == "blocked":
                formatted = _format_worker_result(cmd, data)
                if data.get("skipped"):
                    formatted["skipped"] = True
                formatted["containment"] = data.get("containment") or "blocked"
                return formatted
            return _format_worker_result(cmd, data)
        return _run_command(dest, cmd, limit, env=run_env)
    except subprocess.TimeoutExpired:
        return {"ok": False, "passed": False, "error": "tests timed out"}
    except Exception as e:
        return {"ok": False, "passed": False, "error": str(e)}
    finally:
        _TEST_RUN_ID = previous_run
        shutil.rmtree(dest, ignore_errors=True)
