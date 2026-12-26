"""Offline helpers for ``tools/live_daemon_fairness.py`` (U-16, M2)."""
from __future__ import annotations

import importlib.util
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
SCRIPT = os.path.join(ROOT, "tools", "live_daemon_fairness.py")
_spec = importlib.util.spec_from_file_location("live_daemon_fairness", SCRIPT)
MOD = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(MOD)


class FifoCheckTest(unittest.TestCase):
    def test_strictly_increasing_is_ok(self):
        arrival = ["c1", "c2", "c3"]
        results = {"c1": {"ok": True, "exec_order": 1},
                   "c2": {"ok": True, "exec_order": 2},
                   "c3": {"ok": True, "exec_order": 3}}
        report = MOD.fifo_check(arrival, results)
        self.assertTrue(report["ok"], report)
        self.assertTrue(report["strictly_increasing"])
        self.assertEqual(report["exec_orders"], [1, 2, 3])

    def test_overtaking_order_is_a_problem(self):
        arrival = ["c1", "c2", "c3"]
        results = {"c1": {"ok": True, "exec_order": 1},
                   "c2": {"ok": True, "exec_order": 3},
                   "c3": {"ok": True, "exec_order": 2}}
        report = MOD.fifo_check(arrival, results)
        self.assertFalse(report["ok"])
        self.assertFalse(report["strictly_increasing"])

    def test_failed_or_missing_call_is_a_problem(self):
        arrival = ["c1", "c2"]
        results = {"c1": {"ok": True, "exec_order": 1},
                   "c2": {"ok": False, "exec_order": 2, "error": "boom"}}
        report = MOD.fifo_check(arrival, results)
        self.assertFalse(report["ok"])
        self.assertTrue(any("failed" in p for p in report["problems"]))
        report2 = MOD.fifo_check(arrival, {"c1": {"ok": True, "exec_order": 1}})
        self.assertFalse(report2["ok"])
        self.assertTrue(any("missing" in p for p in report2["problems"]))

    def test_verdict_lists_failed_checks(self):
        verdict = MOD.run_verdict({"a": True, "b": False, "c": None})
        self.assertFalse(verdict["ok"])
        self.assertEqual(verdict["failed"], ["b", "c"])
        self.assertTrue(MOD.run_verdict({"a": True})["ok"])


if __name__ == "__main__":
    unittest.main()
