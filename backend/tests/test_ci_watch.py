"""CI failure watches wake a chat with backoff."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def _run(run_id, conclusion="failure", status="completed", **extra):
    row = {
        "databaseId": run_id,
        "status": status,
        "conclusion": conclusion,
        "displayTitle": extra.get("title") or "CI",
        "headBranch": extra.get("branch") or "main",
        "url": extra.get("url") or "https://example.test/run",
        "workflowName": extra.get("workflow") or "CI",
    }
    return row


class CiWatchTests(unittest.TestCase):
    def test_baseline_does_not_wake_then_new_failure_does(self):
        from tools.ci_watch import add_watch, evaluate_run_update, poll_watches

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            parked: list[dict] = []

            def park(chat_id, prompt, delay_sec=1, reason="ci"):
                parked.append({"chat_id": chat_id, "prompt": prompt, "reason": reason})
                return {"ok": True, "id": f"park_{len(parked)}"}

            with patch("config.data_root", return_value=root):
                created = add_watch("chat1", "acme/app", branch="main")
                self.assertTrue(created.get("ok"), created)

                def fetch_first(repo, branch="", workflow="", limit=5):
                    return {"ok": True, "runs": [_run(101, conclusion="failure")]}

                first = poll_watches(fetch=fetch_first, park=park)
                self.assertEqual(first.get("woke"), 0)
                self.assertEqual(parked, [])

                def fetch_second(repo, branch="", workflow="", limit=5):
                    return {"ok": True, "runs": [_run(202, conclusion="failure", title="Broken build")]}

                second = poll_watches(fetch=fetch_second, park=park)
                self.assertEqual(second.get("woke"), 1)
                self.assertEqual(len(parked), 1)
                self.assertIn("Broken build", parked[0]["prompt"])
                self.assertEqual(parked[0]["reason"], "ci")

    def test_backoff_skips_2nd_failure_notifies_3rd(self):
        from tools.ci_watch import evaluate_run_update

        watch = {
            "id": "ci_x",
            "chat_id": "c",
            "repo": "acme/app",
            "last_run_id": "1",
            "last_status": "success",
            "fail_streak": 0,
            "notified_for_run": "",
        }
        # First new failure after success → streak 1 → notify
        d1 = evaluate_run_update(watch, [_run(2, conclusion="failure")])
        self.assertTrue(d1["notify"])
        self.assertEqual(d1["watch"]["fail_streak"], 1)
        # Second failure → streak 2 → no notify (backoff)
        d2 = evaluate_run_update(d1["watch"], [_run(3, conclusion="failure")])
        self.assertFalse(d2["notify"])
        self.assertEqual(d2["watch"]["fail_streak"], 2)
        # Third → notify
        d3 = evaluate_run_update(d2["watch"], [_run(4, conclusion="failure")])
        self.assertTrue(d3["notify"])
        self.assertEqual(d3["watch"]["fail_streak"], 3)

    def test_slash_ci_watch_and_list(self):
        from tools.slash_runtime import run_slash

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            with patch("config.data_root", return_value=root):
                made = run_slash("ci", "watch acme/app branch=main", chat_id="c1")
                self.assertTrue(made.get("ok"), made)
                listed = run_slash("ci", "list", chat_id="c1")
                self.assertIn("acme/app", listed.get("markdown") or "")
                wid = None
                for line in (listed.get("markdown") or "").splitlines():
                    if "acme/app" in line and "`ci_" in line:
                        wid = line.split("`")[1]
                        break
                self.assertTrue(wid)
                stopped = run_slash("ci", f"stop {wid}", chat_id="c1")
                self.assertTrue(stopped.get("ok"), stopped)


if __name__ == "__main__":
    unittest.main()
