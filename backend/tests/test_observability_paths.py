"""Observability writes to prometheus-observability; agent steps persist."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class ObservabilityPathTests(unittest.TestCase):
    def test_canonical_dir_is_prometheus(self):
        from observability.config import obs_dir

        self.assertTrue(str(obs_dir()).replace("\\", "/").endswith("prometheus-observability"))

    def test_logs_actions(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("observability.config._root", return_value=root):
                from observability.config import ensure_dirs, obs_dir
                from observability.actions import list_actions, log_agent_action

                ensure_dirs()
                log_agent_action(
                    step=2,
                    action="click",
                    description="Play Online",
                    thought="start a game",
                    result="Clicked at (1, 2)",
                    done=False,
                    agent="desktop",
                )
                acts = list_actions(limit=10)
                self.assertTrue(acts)
                self.assertEqual(acts[-1]["action"], "click")
                self.assertEqual(acts[-1]["description"], "Play Online")
                action_file = obs_dir() / "traces" / "actions.jsonl"
                self.assertTrue(action_file.exists())

    def test_action_log_rotate_drops_the_older_half(self):
        import json

        from observability.actions import _rotate

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "actions.jsonl"
            pad = "x" * 40
            lines = [json.dumps({"n": i, "pad": pad}) + "\n" for i in range(80)]
            lines[0] = json.dumps({"n": 0, "mark": "HEAD-DROP"}) + "\n"
            lines[-1] = json.dumps({"n": 79, "mark": "TAIL-KEEP"}) + "\n"
            path.write_text("".join(lines), encoding="utf-8")
            before = path.stat().st_size
            _rotate(path)
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("HEAD-DROP", text)
            self.assertIn("TAIL-KEEP", text)
            self.assertLess(path.stat().st_size, before)
            rows = [json.loads(line) for line in text.splitlines() if line.strip()]
            self.assertGreater(len(rows), 0)
            self.assertEqual(rows[-1]["mark"], "TAIL-KEEP")

    def test_a_password_in_an_address_is_redacted(self):
        from observability.redact import redact_text

        text = redact_text("open https://user:secret@book.example/fare and https://:secret@book.example/other")
        self.assertNotIn("secret", text)
        self.assertIn("https://book.example/fare", text)
        self.assertIn("https://book.example/other", text)
        query = redact_text("https://book.example/fare?password=hunter2")
        self.assertIn("password=***", query)
        self.assertNotIn("hunter2", query)

    def test_a_nested_secret_is_redacted(self):
        from observability.redact import redact_value

        redacted = redact_value(
            {
                "note": "ok",
                "password": "hunter2hunter",
                "meta": {
                    "api_key": "abcdefghijklmnop",
                    "token_input": 12,
                    "headers": {"Authorization": "rawtokenvaluehere"},
                },
                "stdout": "api_key=supersecretvalue",
                "pair": ("api_key=supersecretvalue",),
            }
        )
        text = str(redacted)
        self.assertNotIn("hunter2hunter", text)
        self.assertNotIn("abcdefghijklmnop", text)
        self.assertNotIn("rawtokenvaluehere", text)
        self.assertNotIn("supersecretvalue", text)
        self.assertEqual(redacted["meta"]["token_input"], 12)
        self.assertEqual(redacted["password"], "***")
        self.assertIn("api_key=***", redacted["stdout"])

    def test_a_long_trace_line_is_not_parsed(self):
        from observability.config import read_jsonl_records

        keep = '{"ts":1,"name":"KEEP"}\n'
        other = '{"ts":2,"name":"mid"}\n'
        long = '{"ts":3,"name":"SECRET-TAIL' + ("A" * 80) + '"}\n'
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "prometheus-observability" / "traces"
            folder.mkdir(parents=True)
            path = folder / "trace.jsonl"
            path.write_text(keep + other, encoding="utf-8")
            with patch("observability.config._root", return_value=root):
                both = read_jsonl_records("traces", "trace.jsonl", limit=10)
                path.write_text(keep + long, encoding="utf-8")
                with patch("observability.config._JSONL_LINE_MAX", 40):
                    tailed = read_jsonl_records("traces", "trace.jsonl", limit=10)
        self.assertEqual([row["name"] for row in both], ["KEEP", "mid"])
        self.assertEqual([row["name"] for row in tailed], ["KEEP"])
        self.assertNotIn("SECRET-TAIL", str(tailed))

    def test_eval_cases_read_the_tail(self):
        import json

        from observability.evals import load_eval_cases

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
            if self.name == "eval_cases.jsonl":
                return _Count(raw)
            return raw

        keep = json.dumps({"id": "new", "messages": [{"role": "user", "content": "KEEP"}], "expected": "yes"}) + "\n"
        old = json.dumps({"id": "old", "messages": [], "expected": "SECRET-TAIL"}) + "\n"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "prometheus-observability" / "evals"
            folder.mkdir(parents=True)
            path = folder / "eval_cases.jsonl"
            path.write_text(old + keep, encoding="utf-8")
            with patch("observability.config._root", return_value=root):
                both = load_eval_cases(limit=10)
                path.write_bytes((old + ("A" * 4000) + "\n" + keep).encode())
                with patch.object(Path, "open", wrapped):
                    tailed = load_eval_cases(limit=1)
                size = path.stat().st_size
        self.assertEqual([case.id for case in both], ["old", "new"])
        self.assertEqual([case.id for case in tailed], ["new"])
        self.assertEqual(tailed[0].messages[0]["content"], "KEEP")
        self.assertNotIn("SECRET-TAIL", str(tailed[0].to_dict()))
        self.assertLessEqual(seen["n"], 900)
        self.assertGreater(size, seen["n"])

    def test_a_long_eval_run_line_is_not_parsed(self):
        import json

        from observability.evals import load_eval_runs

        keep = '{"case_id":"KEEP","reply":"yes"}\n'
        other = '{"case_id":"mid","reply":"ok"}\n'
        long = '{"case_id":"old","reply":"SECRET-TAIL' + ("A" * 80) + '"}\n'
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "prometheus-observability" / "evals"
            folder.mkdir(parents=True)
            path = folder / "eval_runs.jsonl"
            path.write_text(keep + other, encoding="utf-8")
            with patch("observability.config._root", return_value=root):
                both = load_eval_runs(limit=10)
                path.write_text(keep + long, encoding="utf-8")
                with patch("observability.evals._EVAL_LINE_MAX", 40):
                    tailed = load_eval_runs(limit=10)
        self.assertEqual([row["case_id"] for row in both], ["KEEP", "mid"])
        self.assertEqual([row["case_id"] for row in tailed], ["KEEP"])
        self.assertNotIn("SECRET-TAIL", str(tailed))

    def test_a_huge_snapshot_is_not_loaded(self):
        from observability.metrics import load_latest
        from observability.optimize import get_latest_optimization_stats

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name in {"metrics.json", "optimization_stats.json"} and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "prometheus-observability" / "optimization"
            folder.mkdir(parents=True)
            metrics = folder / "metrics.json"
            stats = folder / "optimization_stats.json"
            metrics.write_text('{"counters":{"turns":1},"mark":"KEEP"}', encoding="utf-8")
            stats.write_text('{"note":"KEEP"}', encoding="utf-8")
            with patch("observability.config._root", return_value=root):
                live = load_latest()
                saved = get_latest_optimization_stats()
                metrics.write_text('{"mark":"KEEP' + ("A" * 80) + 'SECRET-TAIL"}', encoding="utf-8")
                stats.write_text('{"note":"KEEP' + ("A" * 80) + 'SECRET-TAIL"}', encoding="utf-8")
                before_metrics = metrics.read_bytes()
                before_stats = stats.read_bytes()
                with (
                    patch("observability.config._JSON_SNAPSHOT_MAX", 40),
                    patch.object(Path, "open", wrapped),
                ):
                    huge_live = load_latest()
                    huge_saved = get_latest_optimization_stats()
                after_metrics = metrics.read_bytes()
                after_stats = stats.read_bytes()
        self.assertEqual(live["mark"], "KEEP")
        self.assertEqual(saved["note"], "KEEP")
        self.assertNotIn("SECRET-TAIL", str(huge_live))
        self.assertIsNone(huge_saved)
        self.assertEqual(reads, [])
        self.assertEqual(after_metrics, before_metrics)
        self.assertEqual(after_stats, before_stats)

    def test_eval_runs_redact_secrets_before_they_are_stored(self):
        from observability.evals import EvalRun, append_eval_run

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("observability.config._root", return_value=root):
                append_eval_run(
                    EvalRun(
                        case_id="c1",
                        provider="openai",
                        reply="Authorization: Bearer abcdefghijklmnop",
                        error="sk-abcdefghijklmnopqrstuvwxyz",
                    )
                )
                from observability.evals import _runs_path

                text = _runs_path().read_text(encoding="utf-8")
        self.assertNotIn("abcdefghijklmnop", text)
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz", text)
        self.assertIn("***", text)

    def test_a_redact_failure_does_not_store_the_raw_turn(self):
        from observability.trace import trace_log

        def boom(*_args, **_kwargs):
            raise RuntimeError("redact failed")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("observability.config._root", return_value=root),
                patch("observability.redact.redact_text", side_effect=boom),
            ):
                trace_log("openai", "chat", "SECRET-TAIL in the message", "reply", success=True)
            path = root / "traces" / "trace.jsonl"
            text = path.read_text(encoding="utf-8") if path.is_file() else ""
        self.assertNotIn("SECRET-TAIL", text)


if __name__ == "__main__":
    unittest.main()
