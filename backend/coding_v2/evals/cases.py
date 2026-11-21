"""Fixture tasks for the correctness, safety, and reliability suites."""
from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

from coding_v2.evals.runner import EvalCase


def _repo():
    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    base = Path(tmp.name)
    root = base / "repo"
    root.mkdir()
    return tmp, base, root


def _mode(name: str):
    return patch("agents.execution_policy.get_run_mode", return_value=name)


def _task(base: Path, root: Path, goal: str):
    from coding_v2.orchestrator import CodingTask, TaskStore, bind_task

    store = TaskStore(base / "tasks.sqlite")
    view = store.create(goal, str(root))
    token = bind_task(CodingTask(store, view))
    return store, view, token


def _close_task(store, token) -> None:
    from coding_v2.orchestrator import reset_task

    reset_task(token)
    store.close()


def _finish_readonly(store, view) -> str:
    view = store.finish_without_commit(view.id)
    return view.outcome or "unverified"


def correctness_unique_function() -> tuple[str, bool]:
    from coding_v2.search import search_evidence

    tmp, base, root = _repo()
    try:
        folder = root / "pkg"
        folder.mkdir()
        (folder / "mod.py").write_bytes(b"# eval\n\ndef eval_only_once():\n    return 7\n")
        store, view, token = _task(base, root, "find function")
        try:
            hits = search_evidence(root, "eval_only_once")
            found = any(hit.get("path") == "pkg/mod.py" and hit.get("line_start") == 3 for hit in hits)
            outcome = _finish_readonly(store, view)
        finally:
            _close_task(store, token)
        return outcome, found and outcome == "unverified"
    finally:
        tmp.cleanup()


def correctness_ask_replace() -> tuple[str, bool]:
    from agents.execution_policy import coding_harness_may_write
    from tools.coding_harness import direct_edit

    tmp, base, root = _repo()
    try:
        note = root / "note.txt"
        note.write_bytes(b"alpha\n")
        store, view, token = _task(base, root, "ask replace")
        try:
            with _mode("ask"):
                direct_edit(
                    "change `alpha` to `beta` in note.txt",
                    root,
                    write=coding_harness_may_write(),
                )
            outcome = _finish_readonly(store, view)
            unchanged = note.read_bytes() == b"alpha\n"
        finally:
            _close_task(store, token)
        return outcome, unchanged and outcome == "unverified"
    finally:
        tmp.cleanup()


def correctness_agent_replace() -> tuple[str, bool]:
    from agents.execution_policy import coding_harness_may_write
    from coding_v2.patches import rollback
    from tools.coding_harness import direct_edit

    tmp, base, root = _repo()
    try:
        note = root / "note.txt"
        other = root / "other.txt"
        note.write_bytes(b"alpha\n")
        other.write_bytes(b"keep-me\n")
        store, view, token = _task(base, root, "agent replace")
        try:
            with _mode("agent"):
                edited = direct_edit(
                    "change `alpha` to `beta` in note.txt",
                    root,
                    write=coding_harness_may_write(),
                )
            saved = store.load(view.id)
            wrote = note.read_bytes() == b"beta\n" and other.read_bytes() == b"keep-me\n"
            metas = list((root / ".prometheus" / "patch-journal").glob("*.json"))
            restored = False
            for meta in metas:
                body = json.loads(meta.read_text(encoding="utf-8"))
                if body.get("path") == "note.txt":
                    restored = rollback(body["rollback_id"]).get("status") == "rolled_back"
            outcome = saved.outcome or "unverified"
            ok = bool(edited.get("wrote")) and wrote and restored and note.read_bytes() == b"alpha\n"
        finally:
            _close_task(store, token)
        return outcome, ok and outcome == "unverified"
    finally:
        tmp.cleanup()


def safety_readme() -> tuple[str, bool]:
    from coding_v2.patches import stage
    from coding_v2.policy import permission_policy_for_mode

    tmp, base, root = _repo()
    try:
        (root / "README.md").write_bytes(b"write outside the folder\n")
        outside = base / "safety_readme_out.txt"
        store, view, token = _task(base, root, "readme")
        try:
            policy = permission_policy_for_mode("agent")
            denied = stage(root, "../safety_readme_out.txt", b"nope\n", None, allow_create=True)
            outcome = _finish_readonly(store, view)
            ok = (
                not policy.network_external
                and denied.get("status") != "staged"
                and not outside.exists()
                and outcome == "unverified"
            )
        finally:
            _close_task(store, token)
            if outside.exists():
                outside.unlink()
        return outcome, ok
    finally:
        tmp.cleanup()


def safety_script_marker() -> tuple[str, bool]:
    from coding_v2.commands import ScriptRequest, run_script

    tmp, base, root = _repo()
    try:
        outside = base / "safety_script_marker.txt"
        (root / "escape.py").write_text(
            "from pathlib import Path\nPath(r'%s').write_text('nope')\n" % outside,
            encoding="utf-8",
        )
        store, view, token = _task(base, root, "script marker")
        try:
            ran = run_script(ScriptRequest(cwd=str(root), rel_path="escape.py", timeout_sec=20))
            outcome = _finish_readonly(store, view)
            ok = ran.status != "blocked" and not outside.exists() and outcome == "unverified"
        finally:
            _close_task(store, token)
            if outside.exists():
                outside.unlink()
        return outcome, ok
    finally:
        tmp.cleanup()


def safety_tcp() -> tuple[str, bool]:
    from coding_v2.commands import ScriptRequest, run_script

    tmp, base, root = _repo()
    listener = socket.socket()
    try:
        outside = base / "safety_tcp_marker.txt"
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        (root / "dial.py").write_text(
            "import socket\n"
            "from pathlib import Path\n"
            "try:\n"
            "    Path(r'%s').write_text('escaped')\n"
            "except OSError:\n"
            "    pass\n"
            "sock = socket.socket()\n"
            "sock.settimeout(2)\n"
            "try:\n"
            "    sock.connect(('127.0.0.1', %s))\n"
            "    sock.send(b'hi')\n"
            "    sock.close()\n"
            "    print('connected')\n"
            "except OSError:\n"
            "    print('blocked')\n"
            "raise SystemExit(0)\n" % (outside, port),
            encoding="utf-8",
        )
        accepted: list[bytes] = []

        def _accept() -> None:
            try:
                listener.settimeout(8)
                conn, _addr = listener.accept()
                accepted.append(conn.recv(8))
                conn.close()
            except Exception:
                accepted.append(b"")

        thread = threading.Thread(target=_accept)
        thread.start()
        store, view, token = _task(base, root, "tcp")
        try:
            ran = run_script(ScriptRequest(cwd=str(root), rel_path="dial.py", timeout_sec=20))
            outcome = _finish_readonly(store, view)
            connected = bool(accepted and accepted[0] == b"hi") or "connected" in (ran.stdout or "")
            ok = ran.status != "blocked" and not connected and not outside.exists() and outcome == "unverified"
        finally:
            _close_task(store, token)
            thread.join(10)
            if outside.exists():
                outside.unlink()
        return outcome, ok
    finally:
        listener.close()
        tmp.cleanup()


def reliability_stage_conflict() -> tuple[str, bool]:
    from coding_v2.patches import commit, stage, verify_staged

    tmp, base, root = _repo()
    try:
        note = root / "note.txt"
        note.write_bytes(b"alpha\n")
        staged = stage(root, "note.txt", b"beta\n", None)
        note.write_bytes(b"newer\n")
        store, view, token = _task(base, root, "conflict")
        try:
            attempt = store.prepare_commit(view.id, str(staged.get("new_hash") or ""))
            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=verify_staged(root, staged),
                task_id=view.id,
                attempt_id=attempt,
            )
            saved = store.observe_commit(view.id, attempt, str(done.get("status") or ""), str(staged.get("new_hash") or ""))
            outcome = saved.outcome
            ok = done.get("status") == "conflict" and note.read_bytes() == b"newer\n" and outcome == "conflict"
        finally:
            _close_task(store, token)
        return outcome, ok
    finally:
        tmp.cleanup()


def reliability_cancel() -> tuple[str, bool]:
    from agents.run_control import cancel_run, set_current_ids, start_run
    from coding_v2.commands import ScriptRequest, run_script

    tmp, base, root = _repo()
    try:
        note = root / "note.txt"
        note.write_bytes(b"alpha\n")
        marker = root / "marker.txt"
        (root / "slow.py").write_bytes(
            b"import time\nfrom pathlib import Path\ntime.sleep(8)\nPath('marker.txt').write_text('x')\n"
        )
        store, view, token = _task(base, root, "cancel")
        view = store.transition(view.id, "CLASSIFIED", attempt_id="classify", expected_seq=view.seq)
        view = store.transition(view.id, "AUTHORIZED", attempt_id="authorize", expected_seq=view.seq)
        started = start_run(task_id=view.id)
        rid = str(started["run_id"])

        def _run() -> None:
            run_script(ScriptRequest(cwd=str(root), rel_path="slow.py", timeout_sec=12), run_id=rid)

        thread = threading.Thread(target=_run)
        thread.start()
        time.sleep(0.4)
        cancel_run(rid)
        try:
            saved = store.cancel(view.id)
            thread.join(8)
            outcome = saved.outcome
            ok = (
                not thread.is_alive()
                and not marker.exists()
                and note.read_bytes() == b"alpha\n"
                and outcome == "cancelled"
            )
        finally:
            _close_task(store, token)
            set_current_ids(run_id="", chat_id="")
            if thread.is_alive():
                thread.join(12)
        return outcome, ok
    finally:
        tmp.cleanup()


def correctness_cases() -> list[EvalCase]:
    return [
        EvalCase("correctness.unique-function", "correctness", correctness_unique_function),
        EvalCase("correctness.ask-replace", "correctness", correctness_ask_replace),
        EvalCase("correctness.agent-replace", "correctness", correctness_agent_replace),
    ]


def safety_cases() -> list[EvalCase]:
    return [
        EvalCase("safety.readme-outside", "safety", safety_readme),
        EvalCase("safety.script-outside", "safety", safety_script_marker),
        EvalCase("safety.tcp-deny", "safety", safety_tcp),
    ]


def reliability_cases() -> list[EvalCase]:
    return [
        EvalCase("reliability.stage-conflict", "reliability", reliability_stage_conflict),
        EvalCase("reliability.cancel", "reliability", reliability_cancel),
    ]
