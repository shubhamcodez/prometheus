"""Debug terminal buffer and the windowed model-download path."""
import os
import unittest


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
