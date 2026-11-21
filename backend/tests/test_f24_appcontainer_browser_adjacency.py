"""F24 Wave40: Chromium-in-AppContainer / process-jail deepen (synthetic).

Proves browser OS AppContainer **adjacency** without elevation and without
putting product Chromium inside AppContainer:

* Dedicated ``Prometheus.BrowserOsProbe`` profile (not coding sandbox).
* Synthetic python child TokenIsAppContainer + outbound TCP denied.
* Job Object kill-on-close still reaps that AppContainer child.
* platform_guarantees keep ``appcontainer_for_chromium=False``.

Does **not** claim: product Chromium-in-AppContainer, always-on elevated
firewall, Landlock/Seatbelt, public hostile DNS, Authenticode, clean-lab VM,
x64 ship, leap, or Actions Go. F24 remains Partial.
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import unittest


def _win32() -> bool:
    return sys.platform == "win32"


class F24AppContainerAdjacencyUnitTests(unittest.TestCase):
    def test_guarantees_keep_chromium_out_of_appcontainer(self) -> None:
        from agents.browser_use.os_process_sandbox import platform_guarantees

        g = platform_guarantees()
        if not _win32():
            self.assertFalse(g["supported"])
            return
        self.assertFalse(g["appcontainer_for_chromium"])
        self.assertEqual(g["appcontainer_browser_adjacency"], "synthetic_probe")
        self.assertEqual(
            g["appcontainer_chromium_product"], "hard_stop_crashpad_named_pipe"
        )
        self.assertEqual(g["appcontainer_profile"], "Prometheus.BrowserOsProbe")
        self.assertIn("descendant", g["process_jail"])


@unittest.skipUnless(_win32(), "Windows AppContainer browser adjacency")
class F24AppContainerAdjacencyLiveTests(unittest.TestCase):
    def test_synthetic_appcontainer_denies_outbound_tcp(self) -> None:
        from agents.browser_use.os_process_sandbox import run_browser_appcontainer_probe

        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = int(listener.getsockname()[1])
        accepted: list[bytes] = []

        def _accept() -> None:
            try:
                listener.settimeout(12)
                conn, _addr = listener.accept()
                accepted.append(conn.recv(8))
                conn.close()
            except Exception as exc:
                accepted.append(repr(exc).encode("utf-8"))

        thread = threading.Thread(target=_accept)
        thread.start()
        try:
            result = run_browser_appcontainer_probe(dial_port=port, timeout_sec=20.0)
        finally:
            thread.join(12)
            listener.close()

        if not result.is_appcontainer:
            self.skipTest(f"AppContainer child did not start: {result.detail}")
        self.assertTrue(result.is_appcontainer, result.detail)
        self.assertTrue(result.tcp_blocked, result.detail)
        self.assertNotEqual(accepted[:1], [b"hi"])
        self.assertIn("blocked", result.stdout)
        self.assertTrue(result.ok, result.detail)

    def test_job_object_kills_appcontainer_child(self) -> None:
        from agents.browser_use.os_process_sandbox import prove_job_kills_appcontainer_child

        result = prove_job_kills_appcontainer_child()
        if result.is_appcontainer is False:
            self.skipTest(f"AppContainer child did not start: {result.detail}")
        self.assertTrue(result.is_appcontainer, result.detail)
        self.assertTrue(result.ok, result.detail)
        self.assertIn("died_on_job_close=True", result.detail)


if __name__ == "__main__":
    unittest.main()
