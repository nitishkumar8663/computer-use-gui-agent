"""Tests: the plan runner against the fake browser."""

import json
import tempfile
import unittest
from pathlib import Path

from guia.runner import Runner
from fake_browser import FakeBrowser

DEMO_PLAN = [
    {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
    {"action": "screenshot", "name": "before"},
    {"action": "find", "role": "textbox", "name": "Name",
     "as": "name_field"},
    {"action": "type", "target": "name_field", "text": "Ada Lovelace"},
    {"action": "find", "role": "button", "text": "Show details",
     "as": "show_btn"},
    {"action": "click", "target": "show_btn"},
    {"action": "wait_for", "text": "Details visible.", "timeout": 5},
    {"action": "verify", "text": "Details for Ada Lovelace"},
    {"action": "screenshot", "name": "after"},
    {"action": "diff", "before": "before", "after": "after",
     "expect": "changed"},
]


class TestRunnerHappyPath(unittest.TestCase):
    def test_demo_plan_completes(self):
        browser = FakeBrowser()
        with tempfile.TemporaryDirectory() as tmp:
            result = Runner(browser, run_dir=tmp, run_id="t1").run(DEMO_PLAN)
        self.assertTrue(result.ok, result.transcript())
        self.assertEqual(result.status, "completed")
        self.assertEqual(len(result.steps), len(DEMO_PLAN))
        self.assertTrue(all(s.status == "ok" for s in result.steps))
        self.assertEqual(browser.typed, ["Ada Lovelace"])
        self.assertTrue(browser.snapshot().text_present(
            "Details for Ada Lovelace"))

    def test_evidence_written(self):
        browser = FakeBrowser()
        with tempfile.TemporaryDirectory() as tmp:
            result = Runner(browser, run_dir=tmp).run(DEMO_PLAN)
            run_dir = Path(tmp)
            self.assertTrue((run_dir / "step_log.jsonl").exists())
            self.assertTrue((run_dir / "result.json").exists())
            self.assertTrue((run_dir / "transcript.txt").exists())
            self.assertTrue((run_dir / "before.png").exists())
            self.assertTrue((run_dir / "after.png").exists())
            self.assertTrue((run_dir / "diff.json").exists())
            diff = json.loads((run_dir / "diff.json").read_text())
            self.assertTrue(diff["changed"])
            self.assertGreater(diff["changed_pixels"], 0)
            log_lines = (run_dir / "step_log.jsonl").read_text().splitlines()
            self.assertEqual(len(log_lines), len(DEMO_PLAN))

    def test_diff_expect_unchanged_fails_after_change(self):
        plan = DEMO_PLAN[:-1] + [
            {"action": "diff", "before": "before", "after": "after",
             "expect": "unchanged"}]
        result = Runner(FakeBrowser()).run(plan)
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, len(plan) - 1)
        self.assertIn("page changed", result.error)

    def test_diff_expect_unchanged_passes_without_change(self):
        plan = [
            {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
            {"action": "screenshot", "name": "a"},
            {"action": "screenshot", "name": "b"},
            {"action": "diff", "before": "a", "after": "b",
             "expect": "unchanged"},
        ]
        result = Runner(FakeBrowser()).run(plan)
        self.assertTrue(result.ok, result.transcript())


class TestRunnerFailureStopsRun(unittest.TestCase):
    def test_failing_verification_stops_run(self):
        browser = FakeBrowser()
        plan = [
            {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
            {"action": "verify", "text": "This text is not on the page"},
            # Must never execute: it would type into the field.
            {"action": "find", "role": "textbox", "name": "Name",
             "as": "name_field"},
            {"action": "type", "target": "name_field", "text": "SHOULD NOT"},
        ]
        result = Runner(browser).run(plan)
        self.assertFalse(result.ok)
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.failed_step, 1)
        self.assertEqual(len(result.steps), 2)  # goto ok, verify failed
        self.assertEqual(browser.typed, [])  # type step never ran
        self.assertIn("not found on the page", result.error)

    def test_click_missing_element_fails_run(self):
        plan = [
            {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
            {"action": "click", "role": "button", "text": "No such button"},
        ]
        result = Runner(FakeBrowser()).run(plan)
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, 1)

    def test_unknown_action_fails_step(self):
        plan = [{"action": "teleport", "url": "http://x/"}]
        result = Runner(FakeBrowser()).run(plan)
        self.assertFalse(result.ok)
        self.assertIn("unknown action", result.error)

    def test_unknown_target_fails_step(self):
        plan = [{"action": "click", "target": "never_bound"}]
        result = Runner(FakeBrowser()).run(plan)
        self.assertFalse(result.ok)
        self.assertIn("unknown target", result.error)

    def test_wait_for_timeout_fails(self):
        plan = [
            {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
            {"action": "wait_for", "text": "Never appears", "timeout": 0.5},
        ]
        result = Runner(FakeBrowser()).run(plan)
        self.assertFalse(result.ok)
        self.assertIn("timed out", result.error)

    def test_verify_absent_step(self):
        plan = [
            {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
            {"action": "verify_absent", "text": "Details for"},
        ]
        result = Runner(FakeBrowser()).run(plan)
        self.assertTrue(result.ok, result.transcript())

    def test_click_with_expect_verified_after_click(self):
        plan = [
            {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
            {"action": "click", "role": "button", "text": "Show details",
             "expect": {"text": "Details visible."}},
        ]
        result = Runner(FakeBrowser()).run(plan)
        self.assertTrue(result.ok, result.transcript())

    def test_click_with_unmet_expect_fails(self):
        plan = [
            {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
            {"action": "click", "role": "button", "text": "Show details",
             "expect": {"text": "This never appears"}},
        ]
        result = Runner(FakeBrowser()).run(plan)
        self.assertFalse(result.ok)


if __name__ == "__main__":
    unittest.main()
