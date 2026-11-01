"""Daily usage log: categories, difficulty, languages, and range totals."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch


def _record(**kwargs):
    from observability.usage_daily import record_turn

    kwargs.setdefault("sample", False)
    return record_turn(**kwargs)


class UsageDailyTests(unittest.TestCase):
    def test_categories_are_a_fixed_set(self):
        from observability.usage_daily import CATEGORIES, DIFFICULTIES

        ids = [key for key, _label in CATEGORIES]
        self.assertEqual(
            ids,
            [
                "chat",
                "coding",
                "desktop",
                "browser",
                "shell",
                "finance",
                "google",
                "office",
                "research",
                "schedule",
                "voice",
                "other",
            ],
        )
        self.assertEqual(DIFFICULTIES, ("easy", "medium", "hard"))

    def test_a_short_chat_is_easy_and_names_no_language(self):
        from observability.usage_daily import classify_task

        label = classify_task("chat", "Hello there", step_count=None, duration_sec=1)
        self.assertEqual(label["category"], "chat")
        self.assertEqual(label["difficulty"], "easy")
        self.assertEqual(label["languages"], [])

    def test_a_specialist_route_keeps_its_category(self):
        from observability.usage_daily import classify_task

        label = classify_task("run_desktop", "remind me to refactor app.py", step_count=2, duration_sec=3)
        self.assertEqual(label["category"], "desktop")
        self.assertEqual(label["languages"], ["python"])

    def test_chat_text_picks_a_category_and_languages(self):
        from observability.usage_daily import classify_task

        label = classify_task(
            "chat",
            "refactor app.py and src/main.rs\n```javascript\nconst n = 1\n```",
            step_count=4,
            duration_sec=20,
        )
        self.assertEqual(label["category"], "coding")
        self.assertEqual(label["difficulty"], "hard")
        self.assertEqual(label["languages"], ["javascript", "python", "rust"])

    def test_debug_is_coding_and_a_store_errand_is_not_go(self):
        from observability.usage_daily import classify_task, languages_in

        self.assertEqual(classify_task("chat", "debug the login", step_count=1, duration_sec=2)["category"], "coding")
        self.assertEqual(languages_in("go to the store and get milk"), [])
        self.assertEqual(languages_in("write this in golang"), ["go"])

    def test_a_reminder_is_a_schedule_task(self):
        from observability.usage_daily import classify_task

        label = classify_task("chat", "remind me at 5pm", step_count=1, duration_sec=1)
        self.assertEqual(label["category"], "schedule")
        self.assertEqual(label["difficulty"], "easy")

    def test_days_roll_up_across_a_week(self):
        from observability.usage_daily import usage_report

        with tempfile.TemporaryDirectory() as td:
            with patch("observability.config._root", return_value=Path(td)):
                _record(
                    route="chat",
                    message="Hello",
                    success=True,
                    step_count=None,
                    duration_sec=2,
                    token_input=10,
                    token_output=5,
                    provider="openai",
                    day="2026-10-20",
                    resources={"cpu_percent": 10, "mem_percent": 40, "mem_used_gb": 8, "mem_total_gb": 16, "gpus": []},
                )
                _record(
                    route="run_coding",
                    message="fix the failing test in app.py",
                    success=False,
                    step_count=9,
                    duration_sec=50,
                    token_input=100,
                    token_output=40,
                    provider="xai",
                    day="2026-10-24",
                    resources={
                        "cpu_percent": 30,
                        "mem_percent": 60,
                        "mem_used_gb": 10,
                        "mem_total_gb": 16,
                        "gpus": [{"name": "RTX", "util_percent": 20, "mem_used_gb": 1.5, "mem_total_gb": 8}],
                    },
                )
                report = usage_report("week", today=date(2026, 10, 24), include_now=False)
                self.assertEqual(report["days"], 7)
                self.assertEqual(report["start"], "2026-10-18")
                self.assertEqual(report["end"], "2026-10-24")
                self.assertEqual(report["totals"]["requests"], 2)
                self.assertEqual(report["totals"]["success"], 1)
                self.assertEqual(report["totals"]["failure"], 1)
                self.assertEqual(report["totals"]["tokens"], 155)
                from tools.product_wave2 import task_cost

                priced = task_cost(110, 45)
                self.assertEqual(report["totals"]["cost_usd"], priced["usd"])
                self.assertEqual(report["totals"]["cost_per_finished_task_usd"], priced["usd"])
                self.assertEqual(
                    report["totals"]["cost_per_request_usd"],
                    round(priced["usd"] / 2, 6),
                )
                self.assertEqual(report["totals"]["steps_total"], 10)
                self.assertEqual(report["difficulty"]["easy"], 1)
                self.assertEqual(report["difficulty"]["hard"], 1)
                counts = {row["id"]: row["count"] for row in report["categories"]}
                self.assertEqual(counts["chat"], 1)
                self.assertEqual(counts["coding"], 1)
                self.assertEqual(counts["browser"], 0)
                self.assertEqual(report["languages"], [{"id": "python", "label": "Python", "count": 1}])
                buckets = {row["id"]: row["count"] for row in report["steps"]["buckets"]}
                self.assertEqual(buckets["1"], 1)
                self.assertEqual(buckets["8+"], 1)
                self.assertEqual(report["resources"]["cpu_percent_avg"], 20.0)
                self.assertEqual(report["resources"]["cpu_percent_max"], 30.0)
                self.assertEqual(report["resources"]["gpus"][0]["name"], "RTX")
                self.assertEqual(report["resources"]["gpus"][0]["util_avg"], 20.0)
                by_day = {row["date"]: row["requests"] for row in report["series"]}
                self.assertEqual(by_day["2026-10-20"], 1)
                self.assertEqual(by_day["2026-10-21"], 0)
                self.assertEqual(by_day["2026-10-24"], 1)

    def test_all_covers_the_logged_span_and_rejects_an_unknown_range(self):
        from observability.usage_daily import UsageRangeError, usage_report

        with tempfile.TemporaryDirectory() as td:
            with patch("observability.config._root", return_value=Path(td)):
                _record(route="chat", message="Hi", success=True, day="2026-10-22")
                report = usage_report("all", today=date(2026, 10, 24), include_now=False)
                self.assertEqual(report["start"], "2026-10-22")
                self.assertEqual(report["days"], 3)
                self.assertEqual(report["logged_days"], 1)
                self.assertEqual(usage_report("year", today=date(2026, 10, 24), include_now=False)["days"], 365)
                self.assertEqual(usage_report("quarter", today=date(2026, 10, 24), include_now=False)["days"], 90)
                self.assertEqual(usage_report("month", today=date(2026, 10, 24), include_now=False)["days"], 30)
                self.assertEqual(usage_report("day", today=date(2026, 10, 24), include_now=False)["days"], 1)
                with self.assertRaises(UsageRangeError):
                    usage_report("hour", include_now=False)

    def test_a_broken_day_file_does_not_drop_the_next_turn(self):
        from observability.usage_daily import usage_report

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("observability.config._root", return_value=root):
                path = root / "prometheus-observability" / "usage" / "2026-10-24.json"
                path.parent.mkdir(parents=True)
                path.write_text("{not json", encoding="utf-8")
                _record(route="chat", message="Hello", success=True, token_input=3, token_output=4, day="2026-10-24")
                report = usage_report("day", today=date(2026, 10, 24), include_now=False)
                self.assertEqual(report["totals"]["requests"], 1)
                self.assertEqual(report["totals"]["tokens"], 7)

    def test_the_same_language_counts_once_per_task(self):
        from observability.usage_daily import usage_report

        with tempfile.TemporaryDirectory() as td:
            with patch("observability.config._root", return_value=Path(td)):
                _record(
                    route="chat",
                    message="python again, and also python in app.py",
                    success=True,
                    day="2026-10-24",
                )
                report = usage_report("day", today=date(2026, 10, 24), include_now=False)
                self.assertEqual(report["languages"], [{"id": "python", "label": "Python", "count": 1}])

    def test_nvidia_csv_and_cpu_deltas(self):
        from observability.usage_daily import cpu_percent_from_ticks, parse_nvidia_csv

        rows = parse_nvidia_csv('NVIDIA GeForce RTX 3060, 12, 1024, 8192\nname, [N/A], N/A, 4096\n')
        self.assertEqual(rows[0]["name"], "NVIDIA GeForce RTX 3060")
        self.assertEqual(rows[0]["util_percent"], 12.0)
        self.assertEqual(rows[0]["mem_used_gb"], 1.0)
        self.assertEqual(rows[0]["mem_total_gb"], 8.0)
        self.assertIsNone(rows[1]["util_percent"])
        self.assertEqual(cpu_percent_from_ticks(100, 1000, 150, 1100), 50.0)
        self.assertIsNone(cpu_percent_from_ticks(1, 5, 1, 5))

    def test_a_trace_keeps_plan_steps_and_writes_the_day(self):
        from observability.trace import trace_log
        from observability.usage_daily import usage_report

        with tempfile.TemporaryDirectory() as td:
            with patch("observability.config._root", return_value=Path(td)):
                trace_log(
                    provider="openai",
                    route="run_coding",
                    message="refactor app.py",
                    reply="done",
                    success=True,
                    duration_sec=12,
                    token_input=8,
                    token_output=9,
                    extra={"step_count": 4, "note": "keep"},
                )
                from observability.config import obs_dir

                lines = (obs_dir() / "traces" / "trace.jsonl").read_text(encoding="utf-8").splitlines()
                row = json.loads(lines[-1])
                self.assertEqual(row["step_count"], 4)
                self.assertEqual(row["category"], "coding")
                self.assertEqual(row["difficulty"], "hard")
                self.assertEqual(row["languages"], ["python"])
                self.assertEqual(row["note"], "keep")
                report = usage_report("day", include_now=False)
                self.assertEqual(report["totals"]["requests"], 1)
                self.assertEqual(report["totals"]["steps_total"], 4)
                self.assertEqual(report["totals"]["tokens"], 17)

    def test_opening_the_report_logs_one_resource_sample(self):
        import observability.usage_daily as usage

        reading = {
            "cpu_percent": 25.0,
            "mem_percent": 50.0,
            "mem_used_gb": 4.0,
            "mem_total_gb": 8.0,
            "gpus": [{"name": "Arc", "util_percent": 5, "mem_used_gb": 0.5, "mem_total_gb": 4}],
            "sampled_at": 1,
        }
        with tempfile.TemporaryDirectory() as td:
            with patch("observability.config._root", return_value=Path(td)):
                usage._PAGE_SAMPLE_AT = 0.0
                with patch.object(usage, "sample_resources", return_value=reading):
                    report = usage.usage_report("day", today=date(2026, 10, 24), include_now=True)
                    again = usage.usage_report("day", today=date(2026, 10, 24), include_now=True)
        self.assertEqual(report["totals"]["requests"], 0)
        self.assertEqual(report["now"]["cpu_percent"], 25.0)
        self.assertEqual(report["resources"]["cpu_percent_avg"], 25.0)
        self.assertEqual(report["resources"]["gpus"][0]["util_avg"], 5.0)
        self.assertEqual(again["resources"]["samples"], 1)

    def test_windows_memory_sample_is_a_number(self):
        if sys.platform != "win32":
            self.skipTest("windows counters")
        from observability.usage_daily import sample_resources

        sample = sample_resources(settle_cpu=True, include_inventory=False, probe_gpu=False)
        if sample["cpu_percent"] is None:
            sample = sample_resources(settle_cpu=False, include_inventory=False, probe_gpu=False)
        self.assertIsInstance(sample["cpu_percent"], float)
        self.assertGreaterEqual(sample["cpu_percent"], 0)
        self.assertLessEqual(sample["cpu_percent"], 100)
        self.assertIsInstance(sample["mem_percent"], float)
        self.assertGreater(sample["mem_total_gb"], 0)

    def test_a_corrupt_usage_day_is_quarantined_not_silently_overwritten(self):
        from observability.usage_daily import usage_report

        with tempfile.TemporaryDirectory() as td:
            with patch("observability.config._root", return_value=Path(td)):
                path = Path(td) / "prometheus-observability" / "usage" / "2026-10-24.json"
                path.parent.mkdir(parents=True)
                before = b'{"requests": 4, "note": "keep"} trailing\n'
                path.write_bytes(before)
                _record(
                    route="chat",
                    message="Hello",
                    success=True,
                    step_count=1,
                    duration_sec=1,
                    day="2026-10-24",
                )
                quarantined = path.with_suffix(path.suffix + ".corrupt")
                self.assertTrue(quarantined.is_file())
                self.assertEqual(quarantined.read_bytes(), before)
                self.assertNotEqual(path.read_bytes(), before)
                report = usage_report("day", today=date(2026, 10, 24), include_now=False)
                self.assertEqual(report["totals"]["requests"], 1)


if __name__ == "__main__":
    unittest.main()
