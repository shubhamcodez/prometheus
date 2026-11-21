"""F16 secrets/privacy foundations: token lifecycle, sealing labels, redaction."""
from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class TokenLifecycleTests(unittest.TestCase):
    def test_mint_is_strong_and_cached(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "prometheus-api-token"
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_API_TOKEN": "", "PROMETHEUS_API_TOKEN_PATH": str(path)},
                clear=False,
            ):
                import auth.local_token as lt

                lt.clear_token_cache()
                token = lt.get_or_create_token()
                self.assertTrue(lt.is_strong_token(token))
                self.assertEqual(len(token), 64)
                self.assertEqual(path.read_text(encoding="utf-8").strip(), token)
                self.assertEqual(lt.get_or_create_token(), token)
                lt.clear_token_cache()

    def test_weak_file_is_replaced(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "prometheus-api-token"
            path.write_text("short", encoding="utf-8")
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_API_TOKEN": "", "PROMETHEUS_API_TOKEN_PATH": str(path)},
                clear=False,
            ):
                import auth.local_token as lt

                lt.clear_token_cache()
                token = lt.get_or_create_token()
                self.assertTrue(lt.is_strong_token(token))
                self.assertNotEqual(token, "short")
                self.assertEqual(path.read_text(encoding="utf-8").strip(), token)
                self.assertFalse(lt.verify_token("short"))
                self.assertTrue(lt.verify_token(token))
                lt.clear_token_cache()

    def test_weak_env_is_ignored(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "prometheus-api-token"
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_API_TOKEN": "password", "PROMETHEUS_API_TOKEN_PATH": str(path)},
                clear=False,
            ):
                import auth.local_token as lt

                lt.clear_token_cache()
                token = lt.get_or_create_token()
                self.assertTrue(lt.is_strong_token(token))
                self.assertNotEqual(token, "password")
                self.assertFalse(lt.verify_token("password"))
                lt.clear_token_cache()

    def test_rotate_overwrites_and_invalidates_old(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "prometheus-api-token"
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_API_TOKEN": "", "PROMETHEUS_API_TOKEN_PATH": str(path)},
                clear=False,
            ):
                import auth.local_token as lt

                lt.clear_token_cache()
                first = lt.get_or_create_token()
                second = lt.rotate_token()
                self.assertTrue(lt.is_strong_token(second))
                self.assertNotEqual(first, second)
                self.assertEqual(path.read_text(encoding="utf-8").strip(), second)
                self.assertFalse(lt.verify_token(first))
                self.assertTrue(lt.verify_token(second))
                lt.clear_token_cache()

    def test_is_strong_token_rejects_repetitive(self):
        import auth.local_token as lt

        self.assertFalse(lt.is_strong_token(""))
        self.assertFalse(lt.is_strong_token("a" * 64))
        self.assertFalse(lt.is_strong_token("not enough entropy here!!"))
        self.assertTrue(lt.is_strong_token("0123456789abcdef0123456789abcdef"))


class SecretBoxProtectionTests(unittest.TestCase):
    def test_software_path_is_labeled_not_keychain(self):
        from auth import secret_box as sb

        payload = {"access_token": "secret-token-value"}
        with patch.object(sb, "_dpapi_protect", return_value=None), patch.object(
            sb, "_keychain_get_or_create", return_value=None
        ), patch.object(sb, "_vault_get_or_create", return_value=None):
            boxed = sb.seal_json(payload)
        self.assertEqual(boxed.get("alg"), sb.ALG_SOFTWARE)
        self.assertEqual(boxed.get("protection"), "software-obfuscation")
        with patch.object(sb, "_dpapi_protect", return_value=None), patch.object(
            sb, "_keychain_get_or_create", return_value=None
        ), patch.object(sb, "_vault_get_or_create", return_value=None), patch.object(
            sb, "_keychain_read", return_value=None
        ), patch.object(sb, "_vault_read", return_value=None):
            opened = sb.open_json(boxed)
        self.assertEqual(opened, payload)

    def test_legacy_hmac_blob_still_opens(self):
        from auth import secret_box as sb

        key = sb._legacy_software_key()
        packed = sb._pack_hmac(key, json.dumps({"a": 1}).encode("utf-8"))
        boxed = {
            "v": 2,
            "alg": sb.ALG_LEGACY,
            "blob": base64.b64encode(packed).decode("ascii"),
        }
        self.assertEqual(sb.open_json(boxed), {"a": 1})

    def test_keychain_alg_roundtrip_when_key_present(self):
        from auth import secret_box as sb

        wrapping = b"\x11" * 32
        with patch.object(sb, "_dpapi_protect", return_value=None), patch.object(
            sb, "_keychain_get_or_create", return_value=wrapping
        ):
            boxed = sb.seal_json({"k": "v"})
        self.assertEqual(boxed.get("alg"), sb.ALG_KEYCHAIN)
        with patch.object(sb, "_keychain_read", return_value=wrapping):
            self.assertEqual(sb.open_json(boxed), {"k": "v"})

    def test_protection_kind_windows_reports_dpapi(self):
        from auth import secret_box as sb
        import sys

        if sys.platform == "win32":
            self.assertEqual(sb.protection_kind(), sb.ALG_DPAPI)

    def test_vault_prefers_key_outside_data_root(self):
        """Wave51 F16 — encrypted app vault when keychain absent (non-Windows path)."""
        from auth import secret_box as sb

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data = root / "user_data"
            vault = root / "vault_outside"
            data.mkdir()
            payload = {"refresh_token": "vault-secret-value"}
            with patch.object(sb.sys, "platform", "linux"), patch(
                "config.data_root", return_value=data
            ), patch.dict(
                "os.environ",
                {"PROMETHEUS_VAULT_DIR": str(vault)},
                clear=False,
            ), patch.object(sb, "_dpapi_protect", return_value=None), patch.object(
                sb, "_keychain_get_or_create", return_value=None
            ), patch.object(sb, "_keychain_read", return_value=None):
                boxed = sb.seal_json(payload)
                self.assertEqual(boxed.get("alg"), sb.ALG_VAULT)
                self.assertEqual(boxed.get("protection"), "encrypted-app-vault")
                key_path = vault / "wrapping.key"
                self.assertTrue(key_path.is_file())
                # Wrapping key must not live under data_root.
                self.assertFalse(str(key_path.resolve()).startswith(str(data.resolve())))
                opened = sb.open_json(boxed)
                self.assertEqual(opened, payload)
                self.assertEqual(sb.protection_kind(), sb.ALG_VAULT)

    def test_vault_dir_refuses_under_data_root(self):
        from auth import secret_box as sb

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data = root / "user_data"
            data.mkdir()
            nested = data / "secrets" / "vault"
            with patch("config.data_root", return_value=data), patch.dict(
                "os.environ",
                {"PROMETHEUS_VAULT_DIR": str(nested)},
                clear=False,
            ):
                self.assertIsNone(sb.vault_dir())
                self.assertIsNone(sb._vault_get_or_create())

    def test_linux_default_vault_dir_outside_data_root(self):
        from auth import secret_box as sb

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data = root / "user_data"
            xdg = root / "xdg-data"
            data.mkdir()
            xdg.mkdir()
            with patch.object(sb.sys, "platform", "linux"), patch(
                "config.data_root", return_value=data
            ), patch.dict(
                "os.environ",
                {"XDG_DATA_HOME": str(xdg), "PROMETHEUS_VAULT_DIR": ""},
                clear=False,
            ):
                got = sb.vault_dir()
                self.assertIsNotNone(got)
                assert got is not None
                self.assertEqual(got, (xdg / "prometheus" / "vault").resolve())
                self.assertFalse(str(got).startswith(str(data.resolve())))


class CheckpointRedactTests(unittest.TestCase):
    def test_summary_and_secret_fields_are_redacted(self):
        from observability.redact import redact_for_checkpoint

        summary, payload = redact_for_checkpoint(
            "shell",
            "curl -H 'Authorization: Bearer sk-abcdefghijklmnopqrstuvwxyz'",
            {
                "command": "export OPENAI_API_KEY=sk-abcdefghijklmnopqrstuvwxyz",
                "api_key": "should-not-persist",
                "note": "ok",
            },
        )
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz", summary)
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz", payload.get("command", ""))
        self.assertEqual(payload.get("api_key"), "***")
        self.assertEqual(payload.get("note"), "ok")

    def test_workspace_write_keeps_before_after(self):
        from observability.redact import redact_for_checkpoint

        body = "api_key=supersecretvalue\nkeep-me"
        summary, payload = redact_for_checkpoint(
            "workspace_write",
            "write secrets.env with token=abcdefghijklmnop",
            {"path": "secrets.env", "before": body, "after": body, "password": "x" * 12},
        )
        self.assertNotIn("abcdefghijklmnop", summary)
        self.assertEqual(payload["before"], body)
        self.assertEqual(payload["after"], body)
        self.assertEqual(payload["password"], "***")

    def test_record_checkpoint_scrubs_before_disk(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("agents.run_control._checkpoints_dir", return_value=root):
                from agents.run_control import record_checkpoint

                public = record_checkpoint(
                    "run-f16",
                    kind="shell",
                    summary="token=sk-abcdefghijklmnopqrstuvwxyz",
                    payload={
                        "command": "OPENAI_API_KEY=sk-abcdefghijklmnopqrstuvwxyz do-it",
                        "api_key": "leak-me-please",
                    },
                )
                self.assertIsNotNone(public)
                stored = json.loads((root / f"{public['id']}.json").read_text(encoding="utf-8"))
                blob = json.dumps(stored)
                self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz", blob)
                self.assertNotIn("leak-me-please", blob)
                self.assertEqual(stored["payload"]["api_key"], "***")


class TraceRedactTests(unittest.TestCase):
    def test_env_api_key_assignment_is_redacted(self):
        from observability.redact import redact_text

        text = redact_text("shell said OPENAI_API_KEY=sk-abcdefghijklmnopqrstuvwxyz done")
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz", text)
        self.assertIn("OPENAI_API_KEY=***", text)

    def test_anthropic_key_shape(self):
        from observability.redact import redact_text

        raw = "sk-ant-" + ("a" * 24)
        text = redact_text(f"key {raw}")
        self.assertNotIn(raw, text)


class EncryptedTraceRetentionTests(unittest.TestCase):
    """Wave50 F16 — encrypt-at-rest traces + age retention (opt-in)."""

    def test_sealed_trace_hides_message_on_disk(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            obs = root / "prometheus-observability"
            with patch("config.data_root", return_value=root), patch.dict(
                "os.environ",
                {"PROMETHEUS_ENCRYPT_TRACES": "1", "PROMETHEUS_TRACE_RETENTION_DAYS": "0"},
                clear=False,
            ):
                import observability.config as oc
                import observability.trace as tr

                oc._DIRS_READY = None
                secret = "user said OPENAI_API_KEY=sk-abcdefghijklmnopqrstuvwxyz please"
                tr.trace_log("openai", "chat", secret, "ok reply", success=True)
                disk = (obs / "traces" / "trace.jsonl").read_text(encoding="utf-8")
                self.assertIn("prometheus_sealed", disk)
                self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz", disk)
                self.assertNotIn(secret, disk)
                rows = tr.list_traces(limit=10)
                self.assertTrue(rows)
                self.assertIn("***", rows[-1].get("message") or "")
                self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz", rows[-1].get("message") or "")

    def test_prune_drops_old_sealed_and_plain_lines(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "trace.jsonl"
            now = 1_700_000_000.0
            from observability.secure_persist import (
                KIND_TRACE,
                encode_line,
                prune_jsonl_file,
            )

            old = {"ts": now - (40 * 86400), "message": "old-plain", "route": "chat"}
            young = {"ts": now - 100, "message": "young-plain", "route": "chat"}
            sealed_old = encode_line(
                {"ts": now - (50 * 86400), "message": "old-secret", "route": "chat"},
                encrypt=True,
                kind=KIND_TRACE,
            )
            sealed_young = encode_line(
                {"ts": now - 50, "message": "young-secret", "route": "chat"},
                encrypt=True,
                kind=KIND_TRACE,
            )
            path.write_text(
                "\n".join(
                    [
                        json.dumps(old),
                        sealed_old,
                        json.dumps(young),
                        sealed_young,
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            result = prune_jsonl_file(path, max_age_days=30, now=now)
            self.assertTrue(result.get("ok"))
            self.assertEqual(result.get("dropped"), 2)
            self.assertEqual(result.get("kept"), 2)
            body = path.read_text(encoding="utf-8")
            self.assertIn("young-plain", body)
            self.assertNotIn("old-plain", body)
            self.assertIn("prometheus_sealed", body)

    def test_retention_zero_skips_prune(self):
        from observability.secure_persist import prune_jsonl_file

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "trace.jsonl"
            path.write_text('{"ts": 1, "message": "keep"}\n', encoding="utf-8")
            result = prune_jsonl_file(path, max_age_days=0)
            self.assertTrue(result.get("skipped"))
            self.assertIn("keep", path.read_text(encoding="utf-8"))


class EncryptedCheckpointTests(unittest.TestCase):
    """Wave50 F16 — encrypt-at-rest checkpoints (opt-in) + restore/list."""

    def test_sealed_checkpoint_roundtrip_restore(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir()
            with patch("agents.run_control.chats_dir", return_value=str(chats)), patch.dict(
                "os.environ",
                {"PROMETHEUS_ENCRYPT_CHECKPOINTS": "1"},
                clear=False,
            ):
                from agents.run_control import list_checkpoints, record_checkpoint, restore_checkpoint

                public = record_checkpoint(
                    "run-f16-enc",
                    kind="workspace_write",
                    summary="write notes.txt",
                    payload={
                        "path": "notes.txt",
                        "before": "alpha",
                        "after": "beta",
                        "api_key": "should-redact",
                    },
                )
                self.assertIsNotNone(public)
                cid = public["id"]
                disk_path = next((chats / "checkpoints").rglob(f"{cid}.json"))
                raw = disk_path.read_text(encoding="utf-8")
                self.assertIn("prometheus_sealed", raw)
                self.assertNotIn("should-redact", raw)
                self.assertNotIn('"before"', raw)  # payload sealed
                listed = list_checkpoints("run-f16-enc", limit=10)
                self.assertTrue(any(row.get("id") == cid for row in listed))
                with patch(
                    "agents.execution_policy.deny_if_blocked", return_value=None
                ), patch(
                    "tools.workspace_io.write_file_raw",
                    return_value={"ok": True},
                ) as write_mock:
                    result = restore_checkpoint(cid)
                self.assertTrue(result.get("ok"), result)
                self.assertEqual(result.get("restored"), "notes.txt")
                write_mock.assert_called()
                self.assertEqual(write_mock.call_args[0][1], "alpha")

    def test_prune_checkpoints_by_age(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "checkpoints" / "run-a"
            root.mkdir(parents=True)
            now = 1_700_000_000.0
            old = {
                "id": "cp_old",
                "run_id": "run-a",
                "kind": "shell",
                "summary": "old",
                "created_at": now - (40 * 86400),
                "payload": {},
            }
            young = {
                "id": "cp_young",
                "run_id": "run-a",
                "kind": "shell",
                "summary": "young",
                "created_at": now - 10,
                "payload": {},
            }
            (root / "cp_old.json").write_text(json.dumps(old), encoding="utf-8")
            (root / "cp_young.json").write_text(json.dumps(young), encoding="utf-8")
            from observability.secure_persist import prune_checkpoints

            result = prune_checkpoints(root.parent, max_age_days=30, now=now)
            self.assertTrue(result.get("ok"))
            self.assertEqual(result.get("removed"), 1)
            self.assertFalse((root / "cp_old.json").exists())
            self.assertTrue((root / "cp_young.json").exists())


if __name__ == "__main__":
    unittest.main()
