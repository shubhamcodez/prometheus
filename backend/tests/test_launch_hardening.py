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

        task = {"id": "t1", "run_id": "old-run", "goal": "x", "plan": [], "chat_id": ""}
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

    def test_finished_run_keeps_a_published_cost(self):
        from agents.run_control import add_tokens, finish_run, recent_costs, start_run

        with patch("agents.tasks.update_task") as updated:
            rec = start_run(chat_id="cost-chat", task_id="task-1")
            add_tokens(rec["run_id"], 1_000_000, 0)
            done = finish_run(rec["run_id"], "complete")
        self.assertEqual(done.get("usd"), 0.5)
        self.assertEqual(recent_costs()[-1]["usd"], 0.5)
        self.assertEqual(recent_costs()[-1]["tokens_used"], 1_000_000)
        self.assertEqual(updated.call_args.kwargs["cost_usd"], 0.5)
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
        cancel_run(rec["run_id"], "user_stop")
        # Must not raise; cancelled runs should be skippable by callers.
        schedule_write_back(chat_id="wb", user_message="I prefer dark mode always", assistant_reply="")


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
                "memory.facts.data_root", return_value=Path(td)
            ):
                from memory.reactions import add_reaction, format_recent_for_prompt, votes_for_chat

                self.assertTrue(add_reaction("c1", "up", "hello world")["ok"])
                self.assertTrue(add_reaction("c1", "down", "bad answer")["ok"])
                votes = votes_for_chat("c1")
                self.assertEqual(votes.get("hello world"), "up")
                self.assertEqual(votes.get("bad answer"), "down")
                self.assertIn("unhelpful", format_recent_for_prompt())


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
        self.assertTrue(route_skips_api_token("/auth/google/callback", "GET"))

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


if __name__ == "__main__":
    unittest.main()
