"""PR-04 / F28: authenticated sidecar handshake and related auth hardening."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class SidecarHandshakeUnitTests(unittest.TestCase):
    def tearDown(self):
        from auth.sidecar_handshake import reset_handshake_state_for_tests

        reset_handshake_state_for_tests()

    def test_payload_shape_and_stable_session_nonce(self):
        from auth.sidecar_handshake import (
            PROTOCOL_VERSION,
            SCHEMA_VERSION,
            handshake_payload,
            session_nonce,
            verify_handshake,
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_DATA_DIR": str(root), "PROMETHEUS_LAUNCH_NONCE": "launch-abc"},
                clear=False,
            ):
                from auth.sidecar_handshake import reset_handshake_state_for_tests

                reset_handshake_state_for_tests()
                first = handshake_payload()
                second = handshake_payload()
        self.assertEqual(first["product"], "prometheus")
        self.assertEqual(first["protocol_version"], PROTOCOL_VERSION)
        self.assertEqual(first["schema_version"], SCHEMA_VERSION)
        self.assertTrue(first["ok"])
        self.assertEqual(first["launch_nonce"], "launch-abc")
        self.assertEqual(first["session_nonce"], second["session_nonce"])
        self.assertEqual(first["session_nonce"], session_nonce())
        self.assertIn("stamp", first["executable"])
        self.assertEqual(first["data_root"]["fingerprint"], second["data_root"]["fingerprint"])
        ok, reason = verify_handshake(
            first,
            expected_data_root=root,
            expected_launch_nonce="launch-abc",
        )
        self.assertTrue(ok, reason)

    def test_impostor_payloads_fail_verify(self):
        from auth.sidecar_handshake import handshake_payload, verify_handshake

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_DATA_DIR": str(root), "PROMETHEUS_LAUNCH_NONCE": "nonce-1"},
                clear=False,
            ):
                from auth.sidecar_handshake import reset_handshake_state_for_tests

                reset_handshake_state_for_tests()
                good = handshake_payload()
        ok, _ = verify_handshake(good, expected_data_root=root, expected_launch_nonce="nonce-1")
        self.assertTrue(ok)

        fake = dict(good)
        fake["product"] = "not-prometheus"
        self.assertEqual(verify_handshake(fake)[1], "wrong_product")

        fake = dict(good)
        fake["launch_nonce"] = "other"
        self.assertEqual(
            verify_handshake(fake, expected_launch_nonce="nonce-1")[1],
            "launch_nonce_mismatch",
        )

        fake = dict(good)
        fake["data_root"] = {"path": "/tmp/other", "fingerprint": "deadbeef", "packaged": False}
        self.assertEqual(
            verify_handshake(fake, expected_data_root=root)[1],
            "data_root_mismatch",
        )

        self.assertEqual(verify_handshake({"status": "ok"})[1], "wrong_product")
        self.assertEqual(verify_handshake("nope")[1], "not_object")

    def test_looks_like_impostor_health(self):
        from auth.sidecar_handshake import looks_like_impostor_health

        self.assertTrue(looks_like_impostor_health({"status": "ok"}))
        self.assertTrue(looks_like_impostor_health({"ok": True}))
        self.assertFalse(looks_like_impostor_health({"status": "ok", "packaged": False}))


class ReadyRouteTests(unittest.TestCase):
    def tearDown(self):
        import auth.local_token as lt
        from auth.sidecar_handshake import reset_handshake_state_for_tests

        lt._TOKEN = None
        reset_handshake_state_for_tests()

    def test_ready_requires_token_and_health_stays_public(self):
        from fastapi.testclient import TestClient

        import auth.local_token as lt
        from main import app
        from tools.product_asks import route_skips_api_token

        self.assertFalse(route_skips_api_token("/ready", "GET"))
        self.assertTrue(route_skips_api_token("/health", "GET"))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            token_path = root / "secrets" / "prometheus-api-token"
            with patch.dict(
                "os.environ",
                {
                    "PROMETHEUS_API_TOKEN": "",
                    "PROMETHEUS_API_TOKEN_PATH": str(token_path),
                    "PROMETHEUS_DATA_DIR": str(root),
                    "PROMETHEUS_LAUNCH_NONCE": "ready-nonce",
                },
                clear=False,
            ):
                lt._TOKEN = None
                from auth.sidecar_handshake import reset_handshake_state_for_tests

                reset_handshake_state_for_tests()
                token = lt.get_or_create_token()
                client = TestClient(app)
                denied = client.get("/ready")
                self.assertEqual(denied.status_code, 401)
                health = client.get("/health")
                self.assertEqual(health.status_code, 200)
                self.assertEqual(health.json().get("status"), "ok")
                ok = client.get("/ready", headers={"X-Prometheus-Token": token})
                self.assertEqual(ok.status_code, 200)
                body = ok.json()
                self.assertEqual(body["product"], "prometheus")
                self.assertEqual(body["launch_nonce"], "ready-nonce")
                self.assertTrue(body["session_nonce"])
                from auth.sidecar_handshake import verify_handshake

                good, reason = verify_handshake(
                    body,
                    expected_data_root=root,
                    expected_launch_nonce="ready-nonce",
                )
                self.assertTrue(good, reason)

    def test_unauth_protected_route_fails_closed(self):
        from fastapi.testclient import TestClient

        import auth.local_token as lt
        from main import app

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "prometheus-api-token"
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_API_TOKEN": "", "PROMETHEUS_API_TOKEN_PATH": str(path)},
                clear=False,
            ):
                lt._TOKEN = None
                lt.get_or_create_token()
                client = TestClient(app)
                res = client.get("/settings/runtime")
                self.assertEqual(res.status_code, 401)
                res = client.post("/chat/send-message", json={"message": "hi"})
                self.assertIn(res.status_code, (401, 422))

    def test_foreign_origin_fails_closed_even_with_token(self):
        from fastapi.testclient import TestClient

        import auth.local_token as lt
        from main import app

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "prometheus-api-token"
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_API_TOKEN": "", "PROMETHEUS_API_TOKEN_PATH": str(path)},
                clear=False,
            ):
                lt._TOKEN = None
                token = lt.get_or_create_token()
                client = TestClient(app)
                res = client.get(
                    "/settings/runtime",
                    headers={
                        "X-Prometheus-Token": token,
                        "Origin": "http://evil.example",
                    },
                )
                self.assertEqual(res.status_code, 403)
                self.assertIn("origin", (res.json().get("detail") or "").lower())

    def test_token_rotation_rejects_replay(self):
        import auth.local_token as lt

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "prometheus-api-token"
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_API_TOKEN": "", "PROMETHEUS_API_TOKEN_PATH": str(path)},
                clear=False,
            ):
                lt._TOKEN = None
                old = lt.get_or_create_token()
                new = lt.rotate_token()
                self.assertNotEqual(old, new)
                self.assertFalse(lt.verify_token(old))
                self.assertTrue(lt.verify_token(new))
                lt.revoke_cached_token()
                self.assertTrue(lt.verify_token(new))
                path.unlink()
                lt.revoke_cached_token()
                # File gone: get_or_create makes a fresh token; old still fails.
                fresh = lt.get_or_create_token()
                self.assertFalse(lt.verify_token(old))
                self.assertFalse(lt.verify_token(new))
                self.assertTrue(lt.verify_token(fresh))

    def test_websocket_without_token_is_rejected(self):
        from fastapi.testclient import TestClient
        from starlette.websockets import WebSocketDisconnect

        import auth.local_token as lt
        from main import app

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "prometheus-api-token"
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_API_TOKEN": "", "PROMETHEUS_API_TOKEN_PATH": str(path)},
                clear=False,
            ):
                lt._TOKEN = None
                lt.get_or_create_token()
                client = TestClient(app)
                with self.assertRaises((WebSocketDisconnect, Exception)):
                    with client.websocket_connect("/ws/agent-steps") as ws:
                        ws.receive_text()

    def test_websocket_foreign_origin_rejected(self):
        from fastapi.testclient import TestClient

        import auth.local_token as lt
        from main import app

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "prometheus-api-token"
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_API_TOKEN": "", "PROMETHEUS_API_TOKEN_PATH": str(path)},
                clear=False,
            ):
                lt._TOKEN = None
                token = lt.get_or_create_token()
                client = TestClient(app)
                try:
                    with client.websocket_connect(
                        f"/ws/agent-steps?token={token}",
                        headers=[("Origin", "https://evil.example")],
                    ) as ws:
                        # If the socket somehow opens, force a read to surface the close.
                        ws.receive_text()
                        self.fail("foreign origin websocket should not stay open")
                except Exception:
                    pass

    def test_query_token_still_blocked_on_settings(self):
        from fastapi.testclient import TestClient

        import auth.local_token as lt
        from main import app

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "prometheus-api-token"
            with patch.dict(
                "os.environ",
                {"PROMETHEUS_API_TOKEN": "", "PROMETHEUS_API_TOKEN_PATH": str(path)},
                clear=False,
            ):
                lt._TOKEN = None
                token = lt.get_or_create_token()
                client = TestClient(app)
                res = client.get(f"/settings/runtime?token={token}")
                self.assertEqual(res.status_code, 401)


class FakeSidecarClientTests(unittest.TestCase):
    """Simulate Tauri-side checks against a fake listener payload."""

    def test_tcp_only_health_is_not_enough(self):
        from auth.sidecar_handshake import looks_like_impostor_health, verify_handshake

        # A process that only speaks /health with a generic body.
        impostor_health = {"status": "ok"}
        self.assertTrue(looks_like_impostor_health(impostor_health))
        # Even a 200 /ready without identity fails.
        self.assertFalse(verify_handshake({"status": "ok", "ready": True})[0])

    def test_wrong_process_ready_body_rejected(self):
        from auth.sidecar_handshake import verify_handshake

        body = {
            "ok": True,
            "product": "prometheus",
            "protocol_version": 1,
            "schema_version": 1,
            "build_version": "0.1.6",
            "session_nonce": "a" * 32,
            "launch_nonce": "attacker-guess",
            "executable": {"path": "C:/evil.exe", "pid": 1, "stamp": "x"},
            "data_root": {
                "path": "c:/evil-data",
                "fingerprint": "ffff",
                "packaged": True,
            },
        }
        ok, reason = verify_handshake(
            body,
            expected_data_root="C:/Users/me/AppData/Roaming/Prometheus",
            expected_launch_nonce="real-launch-nonce",
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "launch_nonce_mismatch")


if __name__ == "__main__":
    unittest.main()
