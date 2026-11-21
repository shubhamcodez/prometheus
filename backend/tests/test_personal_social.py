"""Personal info keeps passwords sealed, and posts prefer a plugin over that login."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch


class _Driver:
    def __init__(self, challenge_on_click=False):
        self.calls = []
        self.body = ""
        self.challenge_on_click = challenge_on_click

    def goto(self, url):
        self.calls.append(("goto", url))

    def wait(self, _ms):
        return None

    def body_text(self):
        return self.body

    def fill_first(self, _selectors, value):
        self.calls.append(("fill", value))
        return True

    def click_first(self, selectors):
        self.calls.append(("click", selectors[0] if selectors else ""))
        if self.challenge_on_click:
            self.body = "Enter the verification code"
        return True

    def set_files(self, _selectors, path):
        self.calls.append(("file", path))
        return True


class PersonalSocialTests(unittest.TestCase):
    def test_saved_login_is_sealed_and_omitted_from_the_public_row(self):
        from personal.service import save_account, snapshot
        from personal.vault import get_secret

        with tempfile.TemporaryDirectory() as tmp:
            with patch("config.data_root", return_value=Path(tmp)):
                saved = save_account(
                    {
                        "channel": "linkedin",
                        "username": "ada@example.com",
                        "password": "correct-horse",
                        "label": "Work",
                    }
                )
                raw = (Path(tmp) / "secrets" / "personal-logins.json").read_text(encoding="utf-8")
                self.assertNotIn("correct-horse", raw)
                self.assertNotIn("correct-horse", json.dumps(saved))
                account = saved["accounts"][0]
                self.assertEqual(account["username"], "ada@example.com")
                self.assertTrue(account["has_password"])
                self.assertNotIn("password", account)
                self.assertEqual(get_secret(account["id"])["password"], "correct-horse")
                again = snapshot()
                self.assertNotIn("correct-horse", json.dumps(again))
                names = [row["name"] for row in again["channels"]]
                self.assertIn("LinkedIn", names)
                self.assertIn("X", names)
                self.assertIn("Instagram", names)

    def test_blank_password_keeps_the_saved_one(self):
        from personal.vault import get_secret, save_login

        with tempfile.TemporaryDirectory() as tmp:
            with patch("config.data_root", return_value=Path(tmp)):
                first = save_login({"channel": "x", "username": "ada", "password": "secret-pass"})
                second = save_login({"id": first["id"], "channel": "x", "username": "ada", "password": ""})
                self.assertEqual(get_secret(second["id"])["password"], "secret-pass")

    def test_plugin_posts_and_does_not_receive_the_password(self):
        from personal.service import publish
        from personal.vault import save_login

        calls = {}

        def fake_call(_root, server, tool, arguments):
            calls["server"] = server
            calls["tool"] = tool
            calls["arguments"] = arguments
            return {"ok": True, "result": {"content": [{"text": "sent"}]}}

        plugin = {
            "id": "plg_x",
            "name": "X",
            "enabled": True,
            "tools": ["create_post", "list_mentions"],
        }
        with tempfile.TemporaryDirectory() as tmp:
            with patch("config.data_root", return_value=Path(tmp)), patch(
                "personal.publish._plugins", return_value=[plugin]
            ), patch("tools.remaining.call_mcp_tool", side_effect=fake_call):
                account = save_login({"channel": "x", "username": "ada", "password": "secret-pass"})
                result = publish({"text": "Hello from Prometheus", "accounts": [account["id"]]})
        self.assertEqual(result["post"]["status"], "posted")
        self.assertEqual(calls["tool"], "create_post")
        self.assertEqual(calls["arguments"]["channel"], "x")
        self.assertNotIn("secret-pass", json.dumps(calls["arguments"]))
        self.assertNotIn("secret-pass", json.dumps(result))
        self.assertEqual(result["post"]["results"][0]["route"], "plugin")

    def test_bluesky_uses_the_saved_login_when_no_plugin_matches(self):
        from personal.service import publish
        from personal.vault import save_login

        seen = []

        def http(method, url, payload=None, headers=None, form=False):
            seen.append({"url": url, "payload": payload, "headers": headers})
            if url.endswith("createSession"):
                return 200, {"accessJwt": "jwt-value", "did": "did:plc:ada"}
            self.assertEqual(headers["Authorization"], "Bearer jwt-value")
            self.assertEqual(payload["record"]["text"], "Hello sky")
            return 200, {"uri": "at://did:plc:ada/app.bsky.feed.post/1"}

        with tempfile.TemporaryDirectory() as tmp:
            with patch("config.data_root", return_value=Path(tmp)), patch("personal.publish._plugins", return_value=[]):
                account = save_login(
                    {"channel": "bluesky", "username": "ada.bsky.social", "password": "app-password"}
                )
                result = publish({"text": "Hello sky", "accounts": [account["id"]]}, http=http)
        self.assertEqual(result["post"]["status"], "posted")
        self.assertEqual(seen[0]["payload"]["password"], "app-password")
        self.assertNotIn("app-password", json.dumps(result))
        self.assertNotIn("jwt-value", json.dumps(result))

    def test_mastodon_token_posts_without_a_username(self):
        from personal.service import publish
        from personal.vault import save_login

        def http(method, url, payload=None, headers=None, form=False):
            self.assertIn("/api/v1/statuses", url)
            self.assertEqual(headers["Authorization"], "Bearer token-value")
            return 200, {"id": "1"}

        with tempfile.TemporaryDirectory() as tmp:
            with patch("config.data_root", return_value=Path(tmp)), patch("personal.publish._plugins", return_value=[]):
                account = save_login(
                    {
                        "channel": "mastodon",
                        "username": "",
                        "password": "token-value",
                        "instance": "https://mastodon.social",
                    }
                )
                result = publish({"text": "Toot", "accounts": [account["id"]]}, http=http)
        self.assertEqual(result["post"]["results"][0]["detail"], "Posted to Mastodon.")
        self.assertNotIn("token-value", json.dumps(result))

    def test_browser_login_stops_when_the_site_asks_for_a_check(self):
        from personal.publish import create_post
        from personal.vault import save_login

        driver = _Driver(challenge_on_click=True)
        with tempfile.TemporaryDirectory() as tmp:
            with patch("config.data_root", return_value=Path(tmp)), patch("personal.publish._plugins", return_value=[]):
                account = save_login({"channel": "linkedin", "username": "ada@example.com", "password": "secret-pass"})
                result = create_post(
                    "Hello LinkedIn",
                    [account["id"]],
                    driver_factory=lambda: driver,
                )
        self.assertEqual(result["status"], "error")
        self.assertIn("extra check", result["results"][0]["detail"])
        self.assertNotIn("secret-pass", json.dumps(result))
        clicked = [item[1] for item in driver.calls if item[0] == "click"]
        self.assertNotIn("button.share-actions__primary-action", clicked)

    def test_instagram_needs_a_picture_and_then_attaches_it(self):
        from personal.publish import create_post, save_media
        from personal.vault import save_login

        with tempfile.TemporaryDirectory() as tmp:
            with patch("config.data_root", return_value=Path(tmp)), patch("personal.publish._plugins", return_value=[]):
                account = save_login({"channel": "instagram", "username": "ada", "password": "secret-pass"})

                def forbid():
                    raise AssertionError("browser should not open")

                missing = create_post("A picture", [account["id"]], driver_factory=forbid)
                self.assertEqual(missing["status"], "error")
                self.assertIn("picture", missing["results"][0]["detail"])
                media = save_media(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8, "shot.png")
                driver = _Driver()
                posted = create_post(
                    "A picture",
                    [account["id"]],
                    media_id=media["id"],
                    driver_factory=lambda: driver,
                )
        self.assertEqual(posted["status"], "posted")
        self.assertTrue(any(item[0] == "file" for item in driver.calls))
        self.assertNotIn("secret-pass", json.dumps(posted))

    def test_a_password_error_is_redacted(self):
        from personal.publish import create_post
        from personal.vault import save_login

        class Boom(_Driver):
            def __init__(self):
                super().__init__()
                self.fills = 0

            def fill_first(self, selectors, value):
                self.fills += 1
                if self.fills > 1:
                    raise RuntimeError(f"field failed {value}")
                return super().fill_first(selectors, value)

        with tempfile.TemporaryDirectory() as tmp:
            with patch("config.data_root", return_value=Path(tmp)), patch("personal.publish._plugins", return_value=[]):
                account = save_login({"channel": "linkedin", "username": "ada@example.com", "password": "secret-pass"})
                result = create_post("Hi", [account["id"]], driver_factory=Boom)
        self.assertNotIn("secret-pass", json.dumps(result))
        self.assertIn("••••", result["results"][0]["detail"])

    def test_a_future_post_waits_and_a_due_post_runs(self):
        from personal.publish import create_post, run_due
        from personal.vault import save_login

        seen = {"n": 0}

        def http(method, url, payload=None, headers=None, form=False):
            seen["n"] += 1
            if url.endswith("createSession"):
                return 200, {"accessJwt": "jwt-value", "did": "did:plc:ada"}
            return 200, {"uri": "at://post"}

        later = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            with patch("config.data_root", return_value=Path(tmp)), patch("personal.publish._plugins", return_value=[]):
                account = save_login(
                    {"channel": "bluesky", "username": "ada.bsky.social", "password": "app-password"}
                )
                waiting = create_post("Later", [account["id"]], post_at=later, http=http)
                self.assertEqual(waiting["status"], "scheduled")
                self.assertEqual(seen["n"], 0)
                self.assertEqual(run_due(datetime.now(timezone.utc), http=http), 0)
                from personal.posts import add_post

                add_post(
                    {
                        "id": "post_" + ("ab" * 16),
                        "text": "Due now",
                        "targets": [account["id"]],
                        "media_id": "",
                        "status": "scheduled",
                        "post_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
                        "created_at": datetime.now(timezone.utc).isoformat(),
                        "results": [],
                    }
                )
                self.assertEqual(run_due(http=http), 1)
                self.assertGreater(seen["n"], 0)

    def test_other_login_is_stored_and_refused_as_a_post(self):
        from personal.publish import create_post
        from personal.vault import delete_login, list_accounts, save_login

        with tempfile.TemporaryDirectory() as tmp:
            with patch("config.data_root", return_value=Path(tmp)):
                account = save_login({"channel": "other", "username": "ada", "password": "secret-pass", "label": "Bank"})
                with self.assertRaises(ValueError):
                    save_login({"channel": "other", "username": "ada", "password": "secret-pass", "label": ""})
                result = create_post("Hi", [account["id"]])
                self.assertEqual(result["status"], "error")
                delete_login(account["id"])
                self.assertEqual(list_accounts(), [])

    def test_profile_round_trip(self):
        from personal.profile import read_profile, write_profile

        with tempfile.TemporaryDirectory() as tmp:
            with patch("config.data_root", return_value=Path(tmp)):
                saved = write_profile(
                    {"name": "Ada Lovelace", "email": "ada@example.com", "phone": "555", "timezone": "America/Los_Angeles", "about": "Hello"}
                )
                self.assertEqual(read_profile()["name"], "Ada Lovelace")
                self.assertEqual(saved["email"], "ada@example.com")
                with self.assertRaises(ValueError):
                    write_profile({"email": "not-an-email"})


if __name__ == "__main__":
    unittest.main()
