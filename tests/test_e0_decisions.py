"""Offline checks for the E0b/E0d decision record (G2) and ui forwarding (G1).

The live visible-GUI coexistence result is evidence data; these tests only
verify that the decision record, the policy text and the evidence file agree,
and that the hidden/visible UI mode is forwarded to the host request.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest

try:
    from .helpers import fixture_text, temp_project, temp_state
    from .fakes.host import FakeHost
except ImportError:  # discovery with -s tests
    from helpers import fixture_text, temp_project, temp_state
    from fakes.host import FakeHost

from gxw3ctl import policy, registry, state
from gxw3ctl.api import GxWorks3


class E0DecisionsTest(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))

    def test_registry_decisions_valid(self):
        self.assertEqual(registry.check_decisions(), [])
        rows = registry.load_decisions()
        self.assertEqual([row["id"] for row in rows], ["E0b", "E0d"])
        self.assertEqual(tuple((registry.DECISION_IDS)), ("E0b", "E0d"))

    def test_decisions_record_the_required_content(self):
        rows = {row["id"]: row for row in registry.load_decisions()}
        e0b = rows["E0b"]["decision"].lower()
        self.assertIn("cold reopen", e0b)
        self.assertIn("semantic export diff", e0b)
        self.assertIn("progress.txt", e0b)
        e0d = rows["E0d"]["decision"]
        for needle in ("ui=2", "separate", "AttachProject", "ATTACH_NOT_ALLOWED",
                       "PROJECT_LOCKED_BY_USER", "never minimized"):
            self.assertIn(needle, e0d)
        self.assertIn("docs/experiments/E0.md", rows["E0b"]["evidence"])
        self.assertIn("docs/experiments/data/E0-VISIBLE-COEXIST-live-results.json",
                      rows["E0d"]["evidence"])

    def test_policy_records_the_e0_decisions(self):
        doc = policy.__doc__ or ""
        for needle in ("E0b", "E0d", "cold reopen", "AttachProject",
                       "ATTACH_NOT_ALLOWED", "PROJECT_LOCKED_BY_USER"):
            self.assertIn(needle, doc)

    def test_check_decisions_reports_problems(self):
        directory = tempfile.mkdtemp(prefix="gxw3_dec_")
        self.addCleanup(lambda: shutil.rmtree(directory, ignore_errors=True))
        path = os.path.join(directory, "decisions.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"schema": "wrong/1", "decisions": []}, handle)
        self.assertTrue(any("schema" in p for p in registry.check_decisions(path)))
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"schema": "gxw3.decisions/1", "decisions": [
                {"id": "E0b", "title": "", "decision": "", "scope": "",
                 "date": "", "evidence": []}]}, handle)
        problems = registry.check_decisions(path)
        self.assertTrue(any("missing title" in p for p in problems))
        self.assertTrue(any("missing required decision: E0d" in p for p in problems))
        self.assertTrue(any("evidence must be a non-empty list" in p for p in problems))
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"schema": "gxw3.decisions/1", "decisions": [
                {"id": "E0b", "title": "t", "decision": "d", "scope": "s",
                 "date": "2026-12-26", "evidence": ["no/such/file.md"]},
                {"id": "E0d", "title": "t", "decision": "d", "scope": "s",
                 "date": "2026-12-26", "evidence": ["docs/experiments/E0.md"]}]}, handle)
        self.assertTrue(any("evidence path not found" in p
                            for p in registry.check_decisions(path)))

    def test_visible_coexist_evidence_is_green(self):
        path = os.path.join(registry.ROOT, "docs", "experiments", "data",
                            "E0-VISIBLE-COEXIST-live-results.json")
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        self.assertTrue(data.get("ok"))
        self.assertEqual(data.get("failed_checks"), [])
        for name in ("separate_host_pids", "separate_gx_processes",
                     "a_visible_gui_window", "b_hidden_no_visible_window",
                     "foreground_unchanged", "a_window_rects_unchanged",
                     "b_not_attached", "a_not_attached", "a_usable_after_b",
                     "no_gx_a_child_left", "no_gx_b_child_left", "no_host_left"):
            self.assertTrue(data["checks"].get(name), name)
        self.assertEqual(data["steps"]["b_open"]["ui"], 2)
        self.assertEqual(data["steps"]["a_open"]["ui"], 0)


class OpenUiModeForwardingTest(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.text = fixture_text()

    def test_open_forwards_ui_mode(self):
        fake = FakeHost(self.text, self.path)
        gx = GxWorks3(host=fake)
        project = gx.open(self.path, readonly=True, ui=0)
        self.assertEqual(fake.ops("open")[-1]["ui"], 0)
        project.close()
        project2 = gx.open(self.path, readonly=True)
        self.assertEqual(fake.ops("open")[-1]["ui"], 2)
        project2.close()

    def test_open_does_not_attach(self):
        fake = FakeHost(self.text, self.path)
        gx = GxWorks3(host=fake)
        project = gx.open(self.path, readonly=True, ui=0)
        self.assertFalse(project.attached)
        self.assertEqual(len(fake.ops("open")), 1)
        self.assertEqual(fake.ops("attach"), [])
        project.close()


if __name__ == "__main__":
    unittest.main()
