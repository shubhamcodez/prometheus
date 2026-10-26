"""Debug terminal buffer and the windowed model-download path."""
import os
import unittest
from types import SimpleNamespace
from unittest import mock


class DebugLogTests(unittest.TestCase):
    def test_a_broken_console_write_does_not_raise(self):
        from observability.debug_log import DebugStream

        class Broken:
            def write(self, data):
                raise OSError(22, "Invalid argument")

            def flush(self):
                raise OSError(22, "Invalid argument")

        stream = DebugStream(Broken(), "stderr")
        self.assertEqual(stream.write("hello"), 5)
        stream.flush()
        with self.assertRaises(OSError):
            stream.fileno()

    def test_lines_after_returns_only_newer_rows(self):
        from observability import debug_log

        with debug_log._LOCK:
            debug_log._LINES.clear()
            debug_log._NEXT = 1
        debug_log.record("one")
        debug_log.record("two\nthree")
        rows = debug_log.lines_after(1)
        self.assertEqual([row["text"] for row in rows], ["two", "three"])

    def test_record_access_skips_debug_poll_and_marks_errors(self):
        from observability import debug_log

        with debug_log._LOCK:
            debug_log._LINES.clear()
            debug_log._NEXT = 1
        debug_log.record_access("GET", "/debug/output", 200, 1.2)
        debug_log.record_access(
            "POST",
            "/chat/send-message",
            200,
            42.4,
            client="127.0.0.1:51234",
        )
        debug_log.record_access(
            "POST",
            "/settings/keys",
            403,
            3.1,
            detail="Unauthorized",
        )
        rows = debug_log.lines_after(0)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["level"], "INFO")
        self.assertIn('POST /chat/send-message', rows[0]["text"])
        self.assertIn("200", rows[0]["text"])
        self.assertEqual(rows[1]["level"], "ERROR")
        self.assertIn("403", rows[1]["text"])
        self.assertIn("Unauthorized", rows[1]["text"])

    def test_record_http_respects_debug_flag(self):
        from observability import debug_log

        with debug_log._LOCK:
            debug_log._LINES.clear()
            debug_log._NEXT = 1
        request = SimpleNamespace(
            method="POST",
            url=SimpleNamespace(path="/chat/stream"),
            client=SimpleNamespace(host="127.0.0.1", port=9),
        )
        response = SimpleNamespace(status_code=200, body=b"")
        with mock.patch("config.get_debug_enabled", return_value=False):
            debug_log.record_http(request, response, 10.0)
        self.assertEqual(debug_log.lines_after(0), [])
        with mock.patch("config.get_debug_enabled", return_value=True):
            debug_log.record_http(request, response, 10.0)
        rows = debug_log.lines_after(0)
        self.assertEqual(len(rows), 1)
        self.assertIn("POST /chat/stream", rows[0]["text"])
        self.assertIn("200", rows[0]["text"])

    def test_hub_progress_moves_the_download_bar(self):
        from agents.local_models import _HubProgress, job_status

        bar = _HubProgress(total=100, desc="phi.gguf")
        bar.update(50)
        status = job_status()
        self.assertEqual(status["progress"], 50)
        self.assertEqual(status["received"], 50)
        self.assertEqual(status["total"], 100)
        self.assertIn("phi.gguf", status["message"])
        bar.close()

    def test_hub_download_disables_xet_and_console_bars(self):
        from agents.local_models import _prepare_hub_download
        import huggingface_hub.constants as constants

        _prepare_hub_download()
        self.assertTrue(constants.HF_HUB_DISABLE_XET)
        self.assertEqual(os.environ.get("HF_HUB_DISABLE_XET"), "1")
        self.assertEqual(os.environ.get("HF_HUB_DISABLE_PROGRESS_BARS"), "1")


if __name__ == "__main__":
    unittest.main()
