"""Launch-hardening unit tests (no display / network)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class LocalTokenTests(unittest.TestCase):
    def test_verify_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "prometheus-api-token"
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_API_TOKEN": "", "PROMETHEUS_API_TOKEN_PATH": str(path)},
                clear=False,
            ):
                import auth.local_token as lt

                lt._TOKEN = None
                token = lt.get_or_create_token()
                self.assertTrue(lt.verify_token(token))
                self.assertFalse(lt.verify_token("nope"))
                self.assertFalse(lt.verify_token(""))
                again = lt.get_or_create_token()
                self.assertEqual(token, again)
                lt._TOKEN = None
                self.assertFalse(lt.request_has_valid_token(type("R", (), {"headers": {}, "query_params": {"token": token}})()))
                self.assertTrue(
                    lt.request_has_valid_token(
                        type("R", (), {"headers": {}, "query_params": {"token": token}})(),
                        allow_query=True,
                    )
                )
                lt._TOKEN = None

    def test_a_huge_token_file_is_not_loaded(self):
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "prometheus-api-token" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "prometheus-api-token"
            path.write_text("KEEP" + ("A" * 80) + "SECRET-TAIL", encoding="utf-8")
            before = path.read_bytes()
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_API_TOKEN": "", "PROMETHEUS_API_TOKEN_PATH": str(path)},
                clear=False,
            ):
                import auth.local_token as lt

                lt._TOKEN = None
                with patch("auth.local_token._TOKEN_MAX", 40), patch.object(Path, "open", wrapped):
                    got = lt.get_or_create_token()
                self.assertEqual(got, "")
                self.assertFalse(lt.verify_token("KEEP"))
                self.assertEqual(reads, [])
                self.assertEqual(path.read_bytes(), before)
                self.assertNotIn("SECRET-TAIL", got)
                lt._TOKEN = None

class SecretBoxTests(unittest.TestCase):
    def test_software_seal_open(self):
        from auth.secret_box import open_json, seal_json

        payload = {"users": {"x": {"tokens": {"access_token": "secret-token"}}}}
        boxed = seal_json(payload)
        self.assertIn("blob", boxed)
        opened = open_json(boxed)
        self.assertEqual(opened, payload)

    def test_tamper_fails(self):
        from auth.secret_box import open_json, seal_json

        boxed = seal_json({"a": 1})
        blob = boxed["blob"]
        boxed["blob"] = ("A" if blob[0] != "A" else "B") + blob[1:]
        self.assertIsNone(open_json(boxed))


class DpiMappingTests(unittest.TestCase):
    def test_125_percent_windows(self):
        from agents.computer_use.perception import dpi_mouse_mapping

        sx, sy, ox, oy = dpi_mouse_mapping(1920, 1080, 0, 0, 1536, 864)
        self.assertAlmostEqual(sx, 1536 / 1920, places=4)
        self.assertAlmostEqual(sy, 864 / 1080, places=4)
        self.assertEqual(ox, 0)
        self.assertEqual(oy, 0)

    def test_near_identity_snaps(self):
        from agents.computer_use.perception import dpi_mouse_mapping

        sx, sy, ox, oy = dpi_mouse_mapping(1920, 1080, 100, 40, 1920, 1080)
        self.assertEqual(sx, 1.0)
        self.assertEqual(sy, 1.0)
        self.assertEqual(ox, 100)
        self.assertEqual(oy, 40)


class StartRunCancelTests(unittest.TestCase):
    def test_reuse_does_not_clear_cancel(self):
        from agents.run_control import cancel_run, is_cancelled, start_run

        rec = start_run(chat_id="c")
        rid = rec["run_id"]
        cancel_run(rid, "user_stop")
        start_run(chat_id="c", run_id=rid)
        self.assertTrue(is_cancelled(rid))


class RateLimitTests(unittest.TestCase):
    def test_bucket(self):
        from observability.rate_limit import allow

        key = "test.bucket"
        self.assertTrue(allow(key, limit=2, window_sec=30))
        self.assertTrue(allow(key, limit=2, window_sec=30))
        self.assertFalse(allow(key, limit=2, window_sec=30))


class ResumeRunIdTests(unittest.TestCase):
    def test_prefers_http_run_id(self):
        from agents.agent_state import resume_run

        task = {
            "id": "t1",
            "run_id": "old-run",
            "goal": "x",
            "plan": [],
            "chat_id": "",
            "status": "active",
        }
        st = resume_run("", task, preferred_run_id="http-run")
        self.assertEqual(st["run_id"], "http-run")


class StopReasonTests(unittest.TestCase):
    def test_cancel_and_spend(self):
        from agents.run_control import cancel_run, start_run, stop_reason

        rec = start_run(chat_id="t")
        rid = rec["run_id"]
        self.assertIsNone(stop_reason(rid))
        cancel_run(rid, "user_stop")
        self.assertEqual(stop_reason(rid), "Stopped by user.")

    def test_budget_stop_parks_one_resume(self):
        from agents.run_control import add_tokens, start_run, stop_reason
        from tools.product_asks import take_due_parked

        with tempfile.TemporaryDirectory() as td:
            parked = Path(td)
            with patch("tools.product_asks._park_dir", return_value=parked):
                rec = start_run(chat_id="budget-chat")
                rid = rec["run_id"]
                add_tokens(rid, 2_000_000, 0)
                self.assertIn("token budget", stop_reason(rid) or "")
                self.assertIn("token budget", stop_reason(rid) or "")
                due = take_due_parked(10**12)
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["chat_id"], "budget-chat")
        self.assertIn("Resume the task", due[0]["prompt"])

    def test_phone_message_parks_onto_a_chat(self):
        from tools.product_asks import queue_remote_message, take_due_parked

        with tempfile.TemporaryDirectory() as td:
            with patch("tools.product_asks._park_dir", return_value=Path(td)):
                queued = queue_remote_message("check the build", "phone-chat")
                self.assertTrue(queued.get("ok"))
                due = take_due_parked(10**12)
        self.assertEqual(due[0]["chat_id"], "phone-chat")
        self.assertEqual(due[0]["prompt"], "check the build")
        self.assertEqual(due[0]["reason"], "phone")

    def test_phone_message_without_a_chat_id_uses_the_open_chat(self):
        from tools.product_asks import queue_remote_message

        with tempfile.TemporaryDirectory() as td:
            with (
                patch("tools.product_asks._park_dir", return_value=Path(td)),
                patch("memory.chat_log.get_current_chat_id", return_value="open-chat"),
            ):
                queued = queue_remote_message("status?", "")
        self.assertEqual(queued.get("chat_id"), "open-chat")
        self.assertEqual(queued.get("reason"), "phone")

    def test_phone_page_shows_the_session_and_escapes_it(self):
        import memory.chat_log as chat_log
        from tools.product_asks import remote_page_html

        with tempfile.TemporaryDirectory() as td:
            chats = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=chats):
                chat_log._CHATS_ROOT = None
                chat_log._CHATS_ROOT_KEY = None
                chat_log.append_chat_log("user", "check the build", "phone-chat")
                chat_log.append_chat_log("assistant", "build is green <script>", "phone-chat")
                page = remote_page_html("phone-chat", "Sent. Waiting for the desktop session to answer.")
        self.assertIn("check the build", page)
        self.assertIn("build is green", page)
        self.assertNotIn("<script>", page)
        self.assertIn("Waiting for the desktop session", page)
        self.assertIn('name=view value=page', page)
        secret = remote_page_html("phone-chat", "Sent. Waiting for the desktop session to answer.", token="super-secret-token")
        self.assertNotIn("super-secret-token", secret)
        self.assertNotIn("token=", secret)
        self.assertIn('action="/remote/send"', secret)
        self.assertIn("no-referrer", secret)
        self.assertIn("/remote?chat=phone-chat", secret)

    def test_remote_cookie_does_not_open_the_rest_of_the_api(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "prometheus-api-token"
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_API_TOKEN": "", "PROMETHEUS_API_TOKEN_PATH": str(path)},
                clear=False,
            ):
                import auth.local_token as lt

                lt._TOKEN = None
                token = lt.get_or_create_token()
                req = type("R", (), {"cookies": {lt.REMOTE_COOKIE: token}})()
                self.assertTrue(lt.remote_cookie_ok(req, "/remote"))
                self.assertTrue(lt.remote_cookie_ok(req, "/remote/send"))
                self.assertFalse(lt.remote_cookie_ok(req, "/chat/send-message"))
                self.assertFalse(lt.remote_cookie_ok(req, "/auth/google/login"))
                self.assertFalse(lt.remote_cookie_ok(type("R", (), {"cookies": {}})(), "/remote"))
                lt._TOKEN = None

    def test_google_login_handoff_does_not_put_the_app_token_in_the_url(self):
        from fastapi.testclient import TestClient

        import auth.local_token as lt
        from main import app

        lt._TOKEN = None
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "prometheus-api-token"
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_API_TOKEN": "", "PROMETHEUS_API_TOKEN_PATH": str(path)},
                clear=False,
            ):
                lt._TOKEN = None
                token = lt.get_or_create_token()
                google = "https://accounts.google.com/o/oauth2/v2/auth?client_id=app"
                with patch("main.create_login_url", return_value=google):
                    client = TestClient(app)
                    res = client.get(
                        "/auth/google/login?next=/settings&handoff=1",
                        headers={"X-Prometheus-Token": token},
                    )
        lt._TOKEN = None
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json().get("url"), google)
        self.assertNotIn(token, res.text)
        self.assertNotIn("token=", str(res.request.url))

    def test_finished_run_keeps_a_published_cost(self):
        from agents.run_control import add_tokens, finish_run, recent_costs, start_run

        with (
            patch("config.get_llm_provider", return_value="openai"),
            patch("agents.models.effort.capability", return_value={"model": "gpt-5.4"}),
            patch("agents.tasks.update_task") as updated,
        ):
            rec = start_run(chat_id="cost-chat", task_id="task-1")
            add_tokens(rec["run_id"], 1_000_000, 0)
            done = finish_run(rec["run_id"], "complete")
        self.assertEqual(done.get("status"), "error")
        # F18: gpt-5.4 list rate is $2.50/M in (not the legacy flat $0.50).
        self.assertEqual(done.get("usd"), 2.5)
        self.assertEqual(recent_costs()[-1]["usd"], 2.5)
        self.assertEqual(recent_costs()[-1]["tokens_used"], 1_000_000)
        self.assertEqual(updated.call_args.kwargs["cost_usd"], 2.5)
        self.assertEqual(updated.call_args.args[0], "task-1")

    def test_profile_switch_tells_the_ui_to_reload(self):
        from tools.slash_runtime import run_slash

        with patch("tools.remaining.switch_profile", return_value={"ok": True, "profile": "work"}):
            out = run_slash("profile", "work", chat_id="c1")
        self.assertTrue(out.get("reload_runtime"))
        self.assertIn("work", out.get("markdown") or "")

    def test_budget_park_resumes_the_same_task(self):
        from agents.run_control import add_tokens, set_live_status, start_run, stop_reason
        from tools.product_asks import take_due_parked
        from tools.session_loops import _fire

        class Client:
            def chat(self, key, prompt, *_args):
                seen["prompt"] = prompt
                seen["system"] = _args[-1]
                return "continued the rename"

        seen: dict = {}
        with tempfile.TemporaryDirectory() as td:
            with (
                patch("tools.product_asks._park_dir", return_value=Path(td)),
                patch("agents.tasks.get_task", return_value={"goal": "rename the greeting"}),
            ):
                rec = start_run(chat_id="budget-chat", task_id="task-9")
                set_live_status(rec["run_id"], "tests running")
                add_tokens(rec["run_id"], 2_000_000, 0)
                self.assertIn("token budget", stop_reason(rec["run_id"]) or "")
                due = take_due_parked(10**12)
        self.assertEqual(due[0]["reason"], "token budget")
        self.assertIn("Resume the task", due[0]["prompt"])
        self.assertIn("rename the greeting", due[0]["prompt"])
        self.assertIn("tests running", due[0]["prompt"])
        with (
            patch("tools.session_loops.in_quiet_hours", return_value=False),
            patch("agents.models.get_llm_client", return_value=Client()),
            patch("config.get_llm_api_key", return_value="key"),
            patch("config.get_llm_provider", return_value="openai"),
            patch("agents.run_control.start_run", return_value={"run_id": "resume-1"}),
            patch("agents.run_control.stop_reason", return_value=None),
            patch("agents.run_control.finish_run"),
            patch("memory.chat_log.append_chat_log") as logged,
        ):
            _fire(due[0])
        self.assertIn("rename the greeting", seen["prompt"])
        self.assertIn("token window reset", seen["system"])
        self.assertNotIn("/loop", logged.call_args_list[0].args[1])

    def test_phone_message_is_answered_in_the_session(self):
        from tools.session_loops import _fire

        seen: dict = {}

        class Client:
            def chat(self, key, prompt, *_args):
                seen["prompt"] = prompt
                seen["system"] = _args[-1]
                return "build is green"

        with (
            patch("tools.session_loops.in_quiet_hours", return_value=False),
            patch("agents.models.get_llm_client", return_value=Client()),
            patch("config.get_llm_api_key", return_value="key"),
            patch("config.get_llm_provider", return_value="openai"),
            patch("agents.run_control.start_run", return_value={"run_id": "r1"}),
            patch("agents.run_control.stop_reason", return_value=None),
            patch("agents.run_control.finish_run"),
            patch("memory.chat_log.append_chat_log") as logged,
        ):
            _fire({"prompt": "check the build", "chat_id": "phone-chat", "reason": "phone", "interval_sec": 0})
        self.assertEqual(seen["prompt"], "check the build")
        self.assertIn("phone", seen["system"].lower())
        roles = [call.args[0] for call in logged.call_args_list]
        texts = [call.args[1] for call in logged.call_args_list]
        self.assertEqual(roles, ["user", "assistant"])
        self.assertEqual(texts[0], "check the build")
        self.assertIn("build is green", texts[1])
        self.assertNotIn("/loop", texts[0])

    def test_a2a_task_is_completed_with_the_reply(self):
        from tools.product_asks import get_a2a_task, submit_a2a_task
        from tools.session_loops import _fire

        class Client:
            def chat(self, key, prompt, *_args):
                return "renamed the greeting"

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("tools.product_asks._a2a_dir", return_value=root / "a2a"),
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
                patch("tools.session_loops.in_quiet_hours", return_value=False),
                patch("agents.models.get_llm_client", return_value=Client()),
                patch("config.get_llm_api_key", return_value="key"),
                patch("config.get_llm_provider", return_value="openai"),
                patch("agents.run_control.start_run", return_value={"run_id": "r1"}),
                patch("agents.run_control.stop_reason", return_value=None),
                patch("agents.run_control.finish_run"),
                patch("memory.chat_log.append_chat_log"),
            ):
                (root / "parked").mkdir()
                (root / "a2a").mkdir()
                submitted = submit_a2a_task("rename the greeting", "agent-chat")
                self.assertEqual(submitted.get("state"), "submitted")
                _fire(
                    {
                        "prompt": "rename the greeting",
                        "chat_id": "agent-chat",
                        "reason": "a2a",
                        "task_id": submitted["id"],
                        "interval_sec": 0,
                    }
                )
                done = get_a2a_task(submitted["id"])
        self.assertEqual(done.get("state"), "completed")
        self.assertIn("renamed the greeting", done.get("reply") or "")

    def test_a_huge_a2a_task_is_not_loaded(self):
        from tools.product_asks import get_a2a_task

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "task_big.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / "task_big.json"
            path.write_text(
                '{"id":"task_big","message":"KEEP' + ("A" * 80) + 'SECRET-TAIL","state":"submitted"}',
                encoding="utf-8",
            )
            before = path.read_bytes()
            with (
                patch("tools.product_asks._a2a_dir", return_value=root),
                patch("tools.product_asks._A2A_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                got = get_a2a_task("task_big")
            self.assertFalse(got["ok"])
            self.assertEqual(got["error"], "unreadable task")
            self.assertEqual(reads, [])
            self.assertEqual(path.read_bytes(), before)
            self.assertNotIn("SECRET-TAIL", str(got))

    def test_an_a2a_task_id_cannot_leave_the_task_directory(self):
        from tools.product_asks import complete_a2a_task, get_a2a_task

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            outside = root / "secret.json"
            outside.write_text(
                json.dumps({"id": "x", "message": "KEEP", "state": "submitted", "reply": ""}),
                encoding="utf-8",
            )
            (root / "a2a").mkdir()
            task_id = "..\\secret"
            with patch("config.data_root", return_value=root):
                got = get_a2a_task(task_id)
                wrote = complete_a2a_task(task_id, "changed")
            self.assertFalse(got["ok"])
            self.assertFalse(wrote["ok"])
            self.assertEqual(json.loads(outside.read_text(encoding="utf-8"))["message"], "KEEP")

    def test_a2a_rpc_returns_the_reply_to_the_other_agent(self):
        from tools.product_asks import complete_a2a_task, handle_a2a_rpc

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("tools.product_asks._a2a_dir", return_value=root / "a2a"),
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
            ):
                (root / "a2a").mkdir()
                (root / "parked").mkdir()
                sent = handle_a2a_rpc(
                    {
                        "jsonrpc": "2.0",
                        "id": "1",
                        "method": "message/send",
                        "params": {
                            "contextId": "agent-chat",
                            "message": {
                                "role": "user",
                                "parts": [{"kind": "text", "text": "rename the greeting"}],
                            },
                        },
                    }
                )
                task_id = sent["result"]["id"]
                complete_a2a_task(task_id, "renamed the greeting")
                got = handle_a2a_rpc(
                    {"jsonrpc": "2.0", "id": "2", "method": "tasks/get", "params": {"id": task_id}}
                )
        self.assertEqual(sent["id"], "1")
        self.assertEqual(sent["result"]["status"]["state"], "submitted")
        self.assertEqual(got["result"]["status"]["state"], "completed")
        self.assertEqual(got["result"]["status"]["message"]["parts"][0]["text"], "renamed the greeting")
        self.assertEqual(got["result"]["contextId"], "agent-chat")

    def test_cancel_does_not_overwrite_complete(self):
        from agents.run_control import cancel_run, finish_run, get_run, start_run

        rec = start_run(chat_id="done")
        rid = rec["run_id"]
        finish_run(rid, "complete")
        cancel_run(rid, "stale_stop")
        self.assertEqual(get_run(rid)["status"], "complete")

    def test_writeback_skips_cancelled(self):
        from agents.run_control import cancel_run, set_current_ids, start_run
        from memory.writeback import schedule_write_back

        rec = start_run(chat_id="wb")
        set_current_ids(run_id=rec["run_id"], chat_id="wb")
        try:
            cancel_run(rec["run_id"], "user_stop")
            # Must not raise; cancelled runs should be skippable by callers.
            schedule_write_back(chat_id="wb", user_message="I prefer dark mode always", assistant_reply="")
        finally:
            set_current_ids(run_id="", chat_id="")


class OauthStoreEncryptTests(unittest.TestCase):
    def test_save_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "google-oauth-store.json"
            with patch.dict("os.environ", {"GOOGLE_OAUTH_STORE_PATH": str(store)}, clear=False):
                from auth import google_oauth as go

                data = go._empty_store()
                data["users"]["sub1"] = {"tokens": {"access_token": "tok", "refresh_token": "rt"}}
                go._save_store(data)
                raw = json.loads(store.read_text(encoding="utf-8"))
                self.assertIn("blob", raw)
                self.assertNotIn("tok", store.read_text(encoding="utf-8"))
                loaded = go._load_store()
                self.assertEqual(loaded["users"]["sub1"]["tokens"]["access_token"], "tok")


class ReactionTests(unittest.TestCase):
    def test_up_down_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            with patch("memory.reactions.data_root", return_value=Path(td)), patch(
                "config.data_root", return_value=Path(td)
            ):
                from memory.reactions import add_reaction, format_recent_for_prompt, votes_for_chat

                self.assertTrue(add_reaction("c1", "up", "hello world")["ok"])
                self.assertTrue(add_reaction("c1", "down", "bad answer")["ok"])
                from memory import reactions as reaction_mod

                shown = reaction_mod._iter_records()
                shown[0]["vote"] = "down"
                shown[0]["excerpt"] = "CHANGED"
                votes = votes_for_chat("c1")
                self.assertEqual(votes.get("hello world"), "up")
                self.assertEqual(votes.get("bad answer"), "down")
                self.assertNotIn("CHANGED", format_recent_for_prompt())
                self.assertIn("unhelpful", format_recent_for_prompt())

    def test_a_long_reaction_line_is_not_loaded(self):
        import memory.reactions as reactions
        from memory.reactions import format_recent_for_prompt

        previous = reactions._CACHE
        previous_stamp = reactions._CACHE_STAMP
        seen = {"n": 0}
        real_open = Path.open

        class _Count:
            def __init__(self, raw):
                self.raw = raw

            def read(self, n=-1):
                data = self.raw.read(n)
                seen["n"] += len(data)
                return data

            def seek(self, *args, **kwargs):
                return self.raw.seek(*args, **kwargs)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.raw.close()
                return False

        def wrapped(self, *args, **kwargs):
            raw = real_open(self, *args, **kwargs)
            if self.name == "reactions.jsonl":
                return _Count(raw)
            return raw

        keep = '{"vote":"up","chat_id":"c1","excerpt":"KEEP"}\n'
        long = '{"vote":"down","chat_id":"c1","excerpt":"SECRET-TAIL' + ("B" * 80) + '"}\n'
        head = ("SECRET-TAIL" + ("A" * 20000) + "\n").encode()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                folder = root / "prometheus-observability"
                folder.mkdir()
                path = folder / "reactions.jsonl"
                path.write_bytes(head + long.encode() + keep.encode())
                reactions._CACHE = None
                reactions._CACHE_STAMP = None
                with (
                    patch("memory.reactions.data_root", return_value=root),
                    patch("memory.reactions._CACHE_MAX", 5),
                    patch("memory.reactions._REACTION_LINE_MAX", 80),
                    patch.object(Path, "open", wrapped),
                ):
                    text = format_recent_for_prompt()
                size = path.stat().st_size
            self.assertIn("KEEP", text)
            self.assertNotIn("SECRET-TAIL", text)
            self.assertLessEqual(seen["n"], 6000)
            self.assertGreater(size, seen["n"])
        finally:
            reactions._CACHE = previous
            reactions._CACHE_STAMP = previous_stamp


class HardwareSnapshotTests(unittest.TestCase):
    def test_snapshot_does_not_spawn_probe(self):
        import agents.hardware as hw

        with patch.object(hw, "schedule_hardware_probe") as sched, patch.object(
            hw, "_read_disk_cache", return_value=None
        ), patch.object(hw, "_run") as run, patch.object(hw, "_ps") as ps:
            hw._CACHE = None
            hw._CACHE_AT = 0.0
            snap = hw.hardware_snapshot(refresh=True)
            self.assertIsInstance(snap, dict)
            sched.assert_called_once()
            run.assert_not_called()
            ps.assert_not_called()
            hw._CACHE = None

    def test_a_snapshot_edit_does_not_change_the_cached_probe(self):
        import time

        import agents.hardware as hw

        previous = hw._CACHE
        previous_at = hw._CACHE_AT
        try:
            hw._CACHE = {
                "cpu": "KEEP",
                "probe": "done",
                "devices": [{"name": "GPU", "kind": "gpu"}],
            }
            hw._CACHE_AT = time.time()
            snap = hw.hardware_snapshot(refresh=False)
            snap["cpu"] = "CHANGED"
            snap["devices"][0]["name"] = "CHANGED"
            snap["devices"].append({"name": "extra"})
            again = hw.hardware_snapshot(refresh=False)
            self.assertEqual(again["cpu"], "KEEP")
            self.assertEqual(again["devices"], [{"name": "GPU", "kind": "gpu"}])
            self.assertEqual(hw._CACHE["cpu"], "KEEP")
        finally:
            hw._CACHE = previous
            hw._CACHE_AT = previous_at

    def test_a_long_probe_is_not_kept(self):
        import agents.hardware as hw

        class Text:
            def __init__(self, text: str) -> None:
                self.text = text
                self.i = 0

            def read(self, n: int = 8192) -> str:
                if self.i >= len(self.text):
                    return ""
                part = self.text[self.i : self.i + n]
                self.i += len(part)
                return part

            def close(self) -> None:
                return None

        class Proc:
            returncode = 0

            def __init__(self, text: str) -> None:
                self.stdout = Text(text)

            def wait(self, timeout=None):
                return 0

            def kill(self) -> None:
                return None

        with patch("tools.win_subprocess.popen_hidden", return_value=Proc("A" * 80 + "SECRET-TAIL")), patch.object(
            hw, "_PROBE_OUT_MAX", 40
        ):
            huge = hw._run(["probe"])
        self.assertEqual(huge, "")
        with patch("tools.win_subprocess.popen_hidden", return_value=Proc("NVIDIA GeForce")):
            short = hw._run(["probe"])
        self.assertEqual(short, "NVIDIA GeForce")


class LocalModelIndexTests(unittest.TestCase):
    def test_a_huge_model_index_is_not_loaded(self):
        from agents.local_models import _read_index, _write_index, installed_record

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "index.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("agents.local_models.data_root", return_value=root):
                index = root / "models" / "index.json"
                index.parent.mkdir()
                index.write_text('{"installed":{"KEEP":{"id":"KEEP","path":"model.gguf"}}}', encoding="utf-8")
                self.assertEqual(installed_record("KEEP")["id"], "KEEP")
                index.write_text(
                    '{"installed":{"KEEP":{"id":"KEEP","note":"' + ("A" * 80) + 'SECRET-TAIL"}}}',
                    encoding="utf-8",
                )
                before = index.read_bytes()
                with (
                    patch("agents.local_models._INDEX_MAX", 40),
                    patch.object(Path, "open", wrapped),
                ):
                    loaded = _read_index()
                    found = installed_record("KEEP")
                    _write_index({"installed": {"other": {"id": "other"}}})
                after = index.read_bytes()
        self.assertEqual(loaded, {"installed": {}})
        self.assertIsNone(found)
        self.assertEqual(reads, [])
        self.assertEqual(after, before)
        self.assertNotIn("SECRET-TAIL", str(loaded) + str(found))


class LlamaRuntimeTests(unittest.TestCase):
    def test_a_huge_runtime_marker_is_not_loaded(self):
        from agents.llama_cpp_bin import binary_path

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "current.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            runtime = root / "models" / "llama-cpp"
            runtime.mkdir(parents=True)
            exe = runtime / "llama-server.exe"
            exe.write_bytes(b"exe")
            marker = runtime / "current.json"
            marker.write_text(json.dumps({"exe": str(exe), "tag": "KEEP"}), encoding="utf-8")
            with patch("agents.llama_cpp_bin.data_root", return_value=root):
                # resolve() expands 8.3 TEMP (RUNNER~1) on Actions.
                self.assertEqual(binary_path(), exe.resolve())
                exe.unlink()
                marker.write_text('{"exe":"KEEP' + ("A" * 80) + 'SECRET-TAIL"}', encoding="utf-8")
                before = marker.read_bytes()
                with (
                    patch("agents.llama_cpp_bin._MARKER_MAX", 40),
                    patch.object(Path, "open", wrapped),
                ):
                    found = binary_path()
                after = marker.read_bytes()
        self.assertIsNone(found)
        self.assertEqual(reads, [])
        self.assertEqual(after, before)
        self.assertNotIn("SECRET-TAIL", str(found))

    def test_a_marker_cannot_launch_a_program_outside_the_runtime_dir(self):
        from agents.llama_cpp_bin import binary_path

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            runtime = root / "models" / "llama-cpp"
            runtime.mkdir(parents=True)
            outside = root / "outside.exe"
            outside.write_bytes(b"exe")
            (runtime / "current.json").write_text(
                json.dumps({"exe": str(outside)}),
                encoding="utf-8",
            )
            with patch("agents.llama_cpp_bin.data_root", return_value=root):
                found = binary_path()
        self.assertIsNone(found)

    def test_a_release_name_cannot_leave_the_runtime_dir(self):
        from agents.llama_cpp_bin import archive_path, github_asset_url, release_dir

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("agents.llama_cpp_bin.data_root", return_value=root):
                escaped = archive_path("../outside.zip")
                kept = archive_path("llama-b1-bin-win-cpu-x64.zip")
                tag = release_dir("../outside")
                folder = release_dir("b1234")
        root_r = root.resolve()
        self.assertIsNone(escaped)
        self.assertIsNone(tag)
        self.assertIsNotNone(kept)
        self.assertTrue(str(kept.resolve()).startswith(str(root_r)))
        self.assertIsNotNone(folder)
        self.assertTrue(str(folder.resolve()).startswith(str(root_r)))
        self.assertEqual(github_asset_url("https://evil.example/llama.zip"), "")
        self.assertEqual(github_asset_url("http://github.com/ggml-org/llama.cpp/a.zip"), "")
        self.assertTrue(
            github_asset_url("https://github.com/ggml-org/llama.cpp/releases/download/b1/a.zip")
        )

    def test_a_huge_hardware_file_is_not_loaded(self):
        import agents.hardware as hw

        previous = hw._CACHE
        previous_at = hw._CACHE_AT
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "hardware.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                path = root / "hardware.json"
                path.write_text('{"cpu":"KEEP"}', encoding="utf-8")
                hw._CACHE = None
                hw._CACHE_AT = 0.0
                with patch("config.data_root", return_value=root):
                    small = hw._read_disk_cache()
                    path.write_text('{"cpu":"KEEP' + ("A" * 80) + 'SECRET-TAIL"}', encoding="utf-8")
                    before = path.read_bytes()
                    hw._CACHE = None
                    with (
                        patch("agents.hardware._HARDWARE_FILE_MAX", 40),
                        patch.object(Path, "open", wrapped),
                    ):
                        loaded = hw._read_disk_cache()
                        snap = hw.hardware_snapshot(refresh=False)
                    after = path.read_bytes()
            self.assertEqual(small["cpu"], "KEEP")
            self.assertIsNone(loaded)
            self.assertNotIn("SECRET-TAIL", str(snap))
            self.assertEqual(reads, [])
            self.assertEqual(after, before)
        finally:
            hw._CACHE = previous
            hw._CACHE_AT = previous_at

    def test_a_large_runtime_archive_is_not_extracted(self):
        import io
        import zipfile

        from agents.llama_cpp_bin import _extract

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            archive = root / "llama.zip"
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as packed:
                packed.writestr("llama-server.exe", b"KEEP")
            archive.write_bytes(buf.getvalue())
            small = root / "small"
            _extract(archive, small)
            self.assertEqual((small / "llama-server.exe").read_bytes(), b"KEEP")
            huge = root / "huge"
            with patch("agents.llama_cpp_bin._EXTRACT_MEMBER_MAX", 3):
                with self.assertRaises(RuntimeError):
                    _extract(archive, huge)
            self.assertFalse((huge / "llama-server.exe").exists())
            self.assertNotIn(b"SECRET-TAIL", archive.read_bytes())

    def test_snapdragon_prefers_cpu_runtime_over_adreno_opencl(self):
        from agents.hardware import _runtime_hint
        from agents.llama_cpp_bin import _asset_preferences, _friendly_load_error, _marker_prefers_refresh

        devices = [{"kind": "gpu", "name": "Adreno(TM) GPU", "vendor": "qualcomm", "memory_shared": True}]
        with (
            patch("agents.hardware.sys.platform", "win32"),
            patch("agents.hardware.platform.machine", return_value="ARM64"),
        ):
            self.assertEqual(_runtime_hint(devices), "win-cpu-arm64")
        with (
            patch("agents.llama_cpp_bin._is_arm64", return_value=True),
            patch("agents.llama_cpp_bin._hw_devices", return_value=devices),
            patch("agents.llama_cpp_bin.sys.platform", "win32"),
            patch(
                "agents.hardware.hardware_snapshot",
                return_value={"recommended_runtime": "win-cpu-arm64", "devices": devices},
            ),
        ):
            prefs = _asset_preferences()
            self.assertEqual(prefs[0], "win-cpu-arm64")
            self.assertIn("win-opencl-adreno-arm64", prefs)
            self.assertTrue(
                _marker_prefers_refresh(
                    {"asset": "llama-b1-bin-win-opencl-adreno-arm64.zip"}
                )
            )
            self.assertFalse(
                _marker_prefers_refresh(
                    {
                        "asset": "llama-b1-bin-win-opencl-adreno-arm64.zip",
                        "cpu_refresh_attempted": True,
                    }
                )
            )
        self.assertIn(
            "free memory",
            _friendly_load_error(
                "ggml_backend_cpu_buffer_type_alloc_buffer: failed to allocate buffer"
            ).lower(),
        )
        self.assertIn(
            "opencl",
            _friendly_load_error(
                "ggml_backend_opencl_buffer_type_alloc_buffer: failed to allocate OpenCL buffer"
            ).lower(),
        )


class HiddenSubprocessTests(unittest.TestCase):
    def test_hidden_kwargs_on_windows(self):
        from tools.win_subprocess import hidden_popen_kwargs

        kwargs = hidden_popen_kwargs()
        if __import__("sys").platform == "win32":
            self.assertIn("creationflags", kwargs)
            self.assertIn("startupinfo", kwargs)
        else:
            self.assertEqual(kwargs, {})


class WorkspaceTreeListTests(unittest.TestCase):
    def test_list_tree_paths_includes_hidden_and_dirs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".agents").mkdir()
            (root / ".agents" / "skill.md").write_text("ok", encoding="utf-8")
            (root / ".env").write_text("SECRET=1", encoding="utf-8")
            (root / "readme.md").write_text("hi", encoding="utf-8")
            (root / "node_modules").mkdir()
            (root / "node_modules" / "pkg.js").write_text("x", encoding="utf-8")
            (root / "empty").mkdir()
            with patch("tools.workspace_io.get_workspace_root", return_value=str(root)):
                from tools.workspace_io import list_rel_paths, list_tree_paths

                hidden = list_rel_paths()
                self.assertIn("readme.md", hidden)
                self.assertNotIn(".env", hidden)
                tree = list_tree_paths()
                self.assertIn(".env", tree)
                self.assertIn(".agents/", tree)
                self.assertIn(".agents/skill.md", tree)
                self.assertIn("empty/", tree)
                self.assertIn("readme.md", tree)
                self.assertFalse(any(p.startswith("node_modules") for p in tree))

    def test_editing_the_path_list_does_not_change_the_cache(self):
        from tools import workspace_io

        workspace_io._PATHS_CACHE = None
        workspace_io._TREE_CACHE = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "readme.md").write_text("hi", encoding="utf-8")
            with patch("tools.workspace_io.get_workspace_root", return_value=str(root)):
                first = workspace_io.list_rel_paths()
                first.append("SECRET-TAIL")
                second = workspace_io.list_rel_paths()
                tree = workspace_io.list_tree_paths()
                tree.append("NOPE/")
                again = workspace_io.list_tree_paths()
        self.assertIn("readme.md", second)
        self.assertNotIn("SECRET-TAIL", second)
        self.assertIn("readme.md", again)
        self.assertNotIn("NOPE/", again)
        workspace_io._PATHS_CACHE = None
        workspace_io._TREE_CACHE = None

    def test_tree_stamp_changes_when_file_added(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.txt").write_text("1", encoding="utf-8")
            with patch("tools.workspace_io.get_workspace_root", return_value=str(root)):
                from tools.workspace_io import tree_stamp

                first = tree_stamp()["stamp"]
                (root / "b.txt").write_text("2", encoding="utf-8")
                second = tree_stamp()["stamp"]
                self.assertNotEqual(first, second)


class BrandEnvAliasTests(unittest.TestCase):
    def test_oauth_packaged_reads_prometheus(self):
        with patch.dict("os.environ", {"PROMETHEUS_PACKAGED": "1"}, clear=False):
            import importlib

            import auth.google_oauth as go

            importlib.reload(go)
            self.assertTrue(go._is_packaged())

    def test_desktop_armed_reads_prometheus(self):
        with patch.dict("os.environ", {"PROMETHEUS_DESKTOP_ARMED": "1"}, clear=False):
            with patch("config._merged_config", return_value={"desktop_armed": False}):
                from config import is_desktop_armed

                self.assertTrue(is_desktop_armed())

    def test_missing_key_message_is_for_a_person(self):
        from config import get_openai_api_key, get_xai_api_key

        env = {"OPENAI_API_KEY": "", "XAI_API_KEY": "", "xAI_API_KEY": ""}
        with patch.dict("os.environ", env, clear=False):
            with patch("config._key_from_store", return_value=""):
                with self.assertRaises(ValueError) as openai_err:
                    get_openai_api_key()
                with self.assertRaises(ValueError) as xai_err:
                    get_xai_api_key()
        for err in (openai_err, xai_err):
            text = str(err.exception)
            self.assertNotIn(".env", text)
            self.assertIn("Settings", text)
            self.assertIn("local model", text)

    def test_remote_page_requires_the_app_token(self):
        from tools.product_asks import route_skips_api_token

        self.assertFalse(route_skips_api_token("/remote", "GET"))
        self.assertFalse(route_skips_api_token("/remote/send", "POST"))
        self.assertTrue(route_skips_api_token("/health", "GET"))
        self.assertFalse(route_skips_api_token("/ready", "GET"))
        self.assertTrue(route_skips_api_token("/auth/google/callback", "GET"))

    def test_remote_page_keeps_the_token_out_of_the_html(self):
        from auth.local_token import REMOTE_COOKIE, get_or_create_token, query_token_allowed, remote_cookie_ok
        from tools.product_asks import remote_page_html

        token = "keep-me-out-of-html"
        page = remote_page_html("phone-chat", "Sent. Waiting for the desktop session to answer.", token=token)
        self.assertNotIn(token, page)
        self.assertNotIn("token=", page)
        self.assertIn('action="/remote/send"', page)
        self.assertIn("no-referrer", page)
        self.assertTrue(query_token_allowed("GET", "/remote"))
        self.assertTrue(query_token_allowed("POST", "/remote/send"))
        self.assertFalse(query_token_allowed("GET", "/settings"))

        class Req:
            cookies = {REMOTE_COOKIE: get_or_create_token()}

        self.assertTrue(remote_cookie_ok(Req(), "/remote/send"))
        self.assertFalse(remote_cookie_ok(Req(), "/settings"))

    def test_packaged_shell_follows_the_settings_switch(self):
        from tools.shell_runner import is_shell_enabled

        env = {
            "PROMETHEUS_ENABLE_SHELL": "",
            "PROMETHEUS_DISABLE_SHELL": "",
        }
        with patch.dict("os.environ", env, clear=False):
            with patch("config.is_packaged", return_value=True):
                with patch("config.get_shell_enabled_pref", return_value=False):
                    self.assertFalse(is_shell_enabled())
                with patch("config.get_shell_enabled_pref", return_value=True):
                    self.assertTrue(is_shell_enabled())

    def test_shell_fallback_reads_prometheus_packaged(self):
        env = {
            "PROMETHEUS_PACKAGED": "1",
            "PROMETHEUS_ENABLE_SHELL": "",
            "PROMETHEUS_DISABLE_SHELL": "",
        }
        with patch.dict("os.environ", env, clear=False):
            with patch("config.is_packaged", side_effect=RuntimeError("no config")):
                from tools.shell_runner import is_shell_enabled

                self.assertFalse(is_shell_enabled())

    def test_shell_workdir_defaults_to_prometheus(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_SHELL_WORKDIR": ""},
                clear=False,
            ):
                with patch("config.data_root", return_value=root):
                    from tools.shell_runner import get_shell_workdir

                    wd = get_shell_workdir()
                    self.assertEqual(wd, (root / "prometheus-shell-work").resolve())

    def test_chats_config_path_is_prometheus(self):
        from config import chats_config_path

        self.assertTrue(str(chats_config_path()).replace("\\", "/").endswith("prometheus-chats-dir.txt"))

    def test_a_huge_path_pointer_is_not_read(self):
        from config import chats_dir, get_workspace_root, invalidate_chats_dir_cache

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name in {"prometheus-chats-dir.txt", "prometheus-workspace-root.txt"} and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        invalidate_chats_dir_cache()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                data = root / "data"
                data.mkdir()
                chats = root / "kept-chats"
                chats.mkdir()
                pointer = data / "prometheus-chats-dir.txt"
                marker = data / "prometheus-workspace-root.txt"
                pointer.write_text(str(chats), encoding="utf-8")
                marker.write_text(str(chats), encoding="utf-8")
                empty = root / "empty"
                empty.mkdir()
                with (
                    patch("config.data_root", return_value=data),
                    patch("config._REPO_ROOT", empty),
                    patch("config._merged_config", return_value={}),
                ):
                    invalidate_chats_dir_cache()
                    self.assertEqual(chats_dir(), chats.resolve())
                    self.assertEqual(get_workspace_root(), str(chats))
                    huge = "KEEP" + ("A" * 80) + "SECRET-TAIL"
                    pointer.write_text(huge, encoding="utf-8")
                    marker.write_text(huge, encoding="utf-8")
                    before_pointer = pointer.read_bytes()
                    before_marker = marker.read_bytes()
                    invalidate_chats_dir_cache()
                    with (
                        patch("config._POINTER_MAX", 40),
                        patch.object(Path, "open", wrapped),
                    ):
                        found = chats_dir()
                        workspace = get_workspace_root()
                    after_pointer = pointer.read_bytes()
                    after_marker = marker.read_bytes()
            self.assertEqual(found, data / "chats")
            self.assertEqual(workspace, "")
            self.assertEqual(reads, [])
            self.assertEqual(after_pointer, before_pointer)
            self.assertEqual(after_marker, before_marker)
            self.assertNotIn("SECRET-TAIL", str(found) + workspace)
        finally:
            invalidate_chats_dir_cache()

    def test_a_huge_settings_file_is_not_loaded(self):
        from config import (
            _invalidate_config_cache,
            get_llm_provider,
            get_settings_repair,
            set_llm_provider,
        )

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "prometheus-config.yaml" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        _invalidate_config_cache()
        try:
            with tempfile.TemporaryDirectory() as td:
                path = Path(td) / "prometheus-config.yaml"
                path.write_text("llm_provider: xai\nmark: KEEP\n", encoding="utf-8")
                with patch("config._config_yaml_path", return_value=path):
                    _invalidate_config_cache()
                    self.assertEqual(get_llm_provider(), "xai")
                    path.write_text(
                        "llm_provider: xai\nmark: KEEP" + ("A" * 80) + "SECRET-TAIL\n",
                        encoding="utf-8",
                    )
                    before = path.read_bytes()
                    _invalidate_config_cache()
                    with (
                        patch("config._SETTINGS_MAX", 40),
                        patch.object(Path, "open", wrapped),
                    ):
                        provider = get_llm_provider()
                    # Setter runs after the size gate so recovered defaults stay readable.
                    set_llm_provider("local")
                    after = path.read_bytes()
                    corrupt = Path(td) / "prometheus-config.yaml.corrupt"
                    # F25: too-large live file is quarantined; defaults apply (openai).
                    self.assertEqual(provider, "openai")
                    self.assertEqual(reads, [])
                    self.assertNotEqual(after, before)
                    self.assertTrue(corrupt.is_file())
                    self.assertEqual(corrupt.read_bytes(), before)
                    self.assertIsNotNone(get_settings_repair())
                    self.assertNotIn("SECRET-TAIL", provider)
                    self.assertNotIn("SECRET-TAIL", after.decode("utf-8", errors="replace"))
        finally:
            _invalidate_config_cache()

    def test_a_corrupt_settings_file_is_not_replaced(self):
        from config import _invalidate_config_cache, get_settings_repair, set_run_mode

        _invalidate_config_cache()
        try:
            with tempfile.TemporaryDirectory() as td:
                path = Path(td) / "prometheus-config.yaml"
                before = b"llm_provider: xai\nmark: keep\n: broken\n"
                path.write_bytes(before)
                with patch("config._config_yaml_path", return_value=path):
                    _invalidate_config_cache()
                    # F25 recovers instead of blocking the setter.
                    set_run_mode("agent")
                    corrupt = Path(td) / "prometheus-config.yaml.corrupt"
                    self.assertTrue(corrupt.is_file())
                    self.assertEqual(corrupt.read_bytes(), before)
                    self.assertNotEqual(path.read_bytes(), before)
                    self.assertIsNotNone(get_settings_repair())
        finally:
            _invalidate_config_cache()

    def test_a_huge_legacy_provider_file_is_not_read(self):
        from config import _invalidate_config_cache, get_llm_provider

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "prometheus-llm-provider.txt" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        _invalidate_config_cache()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                provider = root / "prometheus-llm-provider.txt"
                provider.write_text("xai\n", encoding="utf-8")
                missing = root / "missing.yaml"
                with (
                    patch("config._config_yaml_path", return_value=missing),
                    patch("config._LLM_PROVIDER_FILES", (provider,)),
                    patch("config._GREP_ROOT_FILES", ()),
                ):
                    _invalidate_config_cache()
                    self.assertEqual(get_llm_provider(), "xai")
                    provider.write_text("KEEP" + ("A" * 80) + "SECRET-TAIL\n", encoding="utf-8")
                    before = provider.read_bytes()
                    _invalidate_config_cache()
                    with (
                        patch("config._POINTER_MAX", 40),
                        patch.object(Path, "open", wrapped),
                    ):
                        found = get_llm_provider()
                    after = provider.read_bytes()
            self.assertEqual(found, "openai")
            self.assertEqual(reads, [])
            self.assertEqual(after, before)
            self.assertNotIn("SECRET-TAIL", found)
        finally:
            _invalidate_config_cache()

    def test_a_huge_chats_pointer_is_not_retargeted(self):
        from config import _retarget_chats_pointer

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "prometheus-chats-dir.txt" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "repo"
            dest = root / "data"
            (repo / "chats").mkdir(parents=True)
            dest.mkdir()
            pointer = dest / "prometheus-chats-dir.txt"
            pointer.write_text(str((repo / "chats").resolve()), encoding="utf-8")
            _retarget_chats_pointer(repo, dest)
            moved = pointer.read_text(encoding="utf-8").strip()
            pointer.write_text("KEEP" + ("A" * 80) + "SECRET-TAIL", encoding="utf-8")
            before = pointer.read_bytes()
            with patch("config._POINTER_MAX", 40), patch.object(Path, "open", wrapped):
                _retarget_chats_pointer(repo, dest)
            after = pointer.read_bytes()
        self.assertEqual(moved, str((dest / "chats").resolve()))
        self.assertEqual(reads, [])
        self.assertEqual(after, before)
        self.assertNotIn("SECRET-TAIL", moved)

    def test_checkout_user_data_migration(self):
        from config import _migrate_checkout_user_data

        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / "memory").mkdir()
            (repo / "memory" / "strength.json").write_text("{}", encoding="utf-8")
            (repo / "identity").mkdir()
            (repo / "identity" / "USER.md").write_text("hi", encoding="utf-8")
            (repo / ".secrets").mkdir()
            (repo / ".secrets" / "prometheus-api-token").write_text("tok", encoding="utf-8")
            (repo / ".voice-logs").mkdir()
            (repo / "backend").mkdir()
            (repo / "backend" / "prometheus-config.yaml").write_text(
                "llm_provider: xai\n", encoding="utf-8"
            )
            (repo / ".env").write_text("X=1\n", encoding="utf-8")
            (repo / "hardware.json").write_text("{}\n", encoding="utf-8")
            dest = repo / "user_data"
            dest.mkdir()
            _migrate_checkout_user_data(repo, dest)
            self.assertEqual((dest / "memory" / "strength.json").read_text(encoding="utf-8"), "{}")
            self.assertFalse((repo / "memory").exists())
            self.assertTrue((dest / "identity" / "USER.md").is_file())
            self.assertEqual(
                (dest / "secrets" / "prometheus-api-token").read_text(encoding="utf-8"), "tok"
            )
            self.assertFalse((repo / ".secrets").exists())
            self.assertTrue((dest / "voice-logs").is_dir())
            self.assertFalse((repo / ".voice-logs").exists())
            self.assertIn("xai", (dest / "prometheus-config.yaml").read_text(encoding="utf-8"))
            self.assertFalse((repo / "backend" / "prometheus-config.yaml").exists())
            self.assertTrue((repo / "backend").is_dir())
            self.assertTrue((repo / ".env").is_file())
            self.assertFalse((dest / ".env").exists())
            self.assertTrue((dest / "hardware.json").is_file())
            (dest / "memory" / "strength.json").write_text('{"kept":1}', encoding="utf-8")
            (repo / "memory").mkdir()
            (repo / "memory" / "strength.json").write_text("{}", encoding="utf-8")
            _migrate_checkout_user_data(repo, dest)
            self.assertIn("kept", (dest / "memory" / "strength.json").read_text(encoding="utf-8"))


class WorkspaceWriteTests(unittest.TestCase):
    def test_creates_missing_parent_dirs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("tools.workspace_io.get_workspace_root", return_value=str(root)):
                from tools.workspace_io import write_file_raw

                r = write_file_raw("pkg/new/hello.py", "print(1)\n")
                self.assertTrue(r.get("ok"), r)
                self.assertEqual((root / "pkg" / "new" / "hello.py").read_text(encoding="utf-8"), "print(1)\n")

    def test_rejects_parent_escape(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("tools.workspace_io.get_workspace_root", return_value=str(root)):
                from tools.workspace_io import write_file_raw

                r = write_file_raw("../outside.py", "x")
                self.assertFalse(r.get("ok"))

    def test_a_large_file_is_not_loaded_into_the_checkpoint(self):
        from tools import workspace_io

        captured: dict = {}

        def fake_record(*_args, **kwargs):
            captured["payload"] = kwargs.get("payload")
            return {"id": "c1"}

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "big.txt").write_text("KEEP" + ("A" * 80) + "SECRET-TAIL", encoding="utf-8")
            (root / "small.txt").write_text("old\n", encoding="utf-8")
            (root / "bin.dat").write_bytes(b"hello\x00SECRET-TAIL")
            reads: list[str] = []
            real_open = Path.open

            def wrapped(self, *args, **kwargs):
                mode = args[0] if args else kwargs.get("mode", "r")
                if self.name == "big.txt" and "w" not in str(mode) and "a" not in str(mode):
                    reads.append(self.name)
                return real_open(self, *args, **kwargs)

            with (
                patch("tools.workspace_io.get_workspace_root", return_value=str(root)),
                patch("tools.workspace_io._WRITE_SNAPSHOT_MAX", 40),
                patch("agents.execution_policy.deny_if_blocked", return_value=None),
                patch("agents.run_control.record_checkpoint", fake_record),
                patch.object(Path, "open", wrapped),
            ):
                big = workspace_io.write_file("big.txt", "next\n")
                self.assertTrue(big.get("ok"), big)
                self.assertEqual(reads, [])
                self.assertTrue(captured["payload"].get("skipped"))
                self.assertIsNone(captured["payload"].get("before"))
                self.assertNotIn("after", captured["payload"])
                self.assertNotIn("SECRET-TAIL", str(captured))
                small = workspace_io.write_file("small.txt", "new\n")
                self.assertTrue(small.get("ok"), small)
                self.assertEqual(captured["payload"].get("before"), "old\n")
                self.assertEqual(captured["payload"].get("after"), "new\n")
                self.assertNotIn("skipped", captured["payload"])
                binary = workspace_io.write_file("bin.dat", "text\n")
                self.assertTrue(binary.get("ok"), binary)
                self.assertTrue(captured["payload"].get("skipped"))
                self.assertNotIn("SECRET-TAIL", str(captured))
            self.assertEqual((root / "big.txt").read_text(encoding="utf-8"), "next\n")
            self.assertEqual((root / "small.txt").read_text(encoding="utf-8"), "new\n")


class WorkspaceRunTests(unittest.TestCase):
    def test_command_for_python(self):
        from tools.workspace_run import command_for_path

        spec = command_for_path(Path("hello.py"))
        self.assertEqual(spec["runtime"], "Python")
        self.assertEqual(Path(spec["argv"][-1]).name, "hello.py")

    def test_refuses_blocked_exe(self):
        from tools.workspace_run import command_for_path

        with self.assertRaises(ValueError):
            command_for_path(Path("evil.exe"))

    def test_refuses_unsupported_ext(self):
        from tools.workspace_run import command_for_path

        with self.assertRaises(ValueError):
            command_for_path(Path("notes.md"))

    def test_runs_python_file(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "hi.py").write_text("print('hello-prometheus')\n", encoding="utf-8")
            with patch("tools.workspace_io.get_workspace_root", return_value=str(root)):
                from tools.workspace_run import run_workspace_file

                r = run_workspace_file("hi.py", timeout_sec=15)
                self.assertTrue(r["ok"], r)
                self.assertIn("hello-prometheus", r.get("stdout") or "")
                self.assertEqual(r.get("runtime"), "Python")

    def test_path_escape_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("tools.workspace_io.get_workspace_root", return_value=str(root)):
                from tools.workspace_run import run_workspace_file

                r = run_workspace_file("../hi.py")
                self.assertFalse(r["ok"])
                self.assertIn("path", (r.get("error") or "").lower())


class EnvFileTests(unittest.TestCase):
    def test_a_huge_env_file_is_not_rewritten(self):
        import os

        from config import write_api_keys

        reads: list[str] = []
        real_open = Path.open
        seen: dict = {}

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == ".env" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        def fake_set_keys(**kwargs):
            seen["keys"] = kwargs

        saved = os.environ.get("OPENAI_API_KEY")
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                env = root / ".env"
                env.write_text("OTHER=keep\n" + ("A" * 80) + "SECRET-TAIL\n", encoding="utf-8")
                before = env.read_bytes()
                with (
                    patch("config.is_packaged", return_value=False),
                    patch("config._REPO_ROOT", root),
                    patch("auth.key_store.set_keys", fake_set_keys),
                    patch("config._ENV_MAX", 40),
                    patch.object(Path, "open", wrapped),
                ):
                    write_api_keys(openai_key="sk-new")
                self.assertEqual(env.read_bytes(), before)
                self.assertEqual(reads, [])
                self.assertEqual(seen["keys"]["openai"], "sk-new")
                self.assertEqual(os.environ.get("OPENAI_API_KEY"), "sk-new")
                self.assertNotIn("SECRET-TAIL", str(seen))
        finally:
            if saved is None:
                os.environ.pop("OPENAI_API_KEY", None)
            else:
                os.environ["OPENAI_API_KEY"] = saved

    def test_a_small_env_keeps_other_settings(self):
        import os

        from config import write_api_keys

        def fake_set_keys(**kwargs):
            return None

        saved = os.environ.get("OPENAI_API_KEY")
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                env = root / ".env"
                env.write_text("# note\nOTHER=keep\nOPENAI_API_KEY=old\n", encoding="utf-8")
                with (
                    patch("config.is_packaged", return_value=False),
                    patch("config._REPO_ROOT", root),
                    patch("auth.key_store.set_keys", fake_set_keys),
                ):
                    write_api_keys(openai_key="sk-new")
                text = env.read_text(encoding="utf-8")
            self.assertIn("# note", text)
            self.assertIn('OTHER="keep"', text)
            self.assertNotIn("sk-new", text)
            self.assertNotIn("old", text)
            self.assertEqual(os.environ.get("OPENAI_API_KEY"), "sk-new")
        finally:
            if saved is None:
                os.environ.pop("OPENAI_API_KEY", None)
            else:
                os.environ["OPENAI_API_KEY"] = saved


if __name__ == "__main__":
    unittest.main()
