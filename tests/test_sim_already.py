"""G21: already-simulating return codes and the already-owned receipt path.

Offline only (fake host); no GX Works3 / Gxw3Host is started.
"""
from __future__ import annotations

import os
import shutil
import unittest

try:
    from .helpers import fixture_text, make_gx, temp_project, temp_state
    from .fakes.host import FakeHost
except ImportError:  # discovery with -s tests
    from helpers import fixture_text, make_gx, temp_project, temp_state
    from fakes.host import FakeHost

from gxw3ctl import errors, state
from gxw3ctl.api import ALREADY_SIMULATING, ALREADY_SIMULATING_CODES, GxWorks3


class AlreadySimHost(FakeHost):
    """Fake host whose StartSimulator returns an already-running rc."""

    def __init__(self, *args, rc=0x1015, **kwargs):
        super().__init__(*args, **kwargs)
        self.sim_start_rc = rc
        self.sim_start_calls = 0

    def call(self, op, timeout=None, **fields):
        if op == "sim_start":
            self.sim_start_calls += 1
            self.sim = True
            return {"ok": True, "rc": self.sim_start_rc,
                    "hr": 1 if self.sim_start_rc == 0x1015 else 0,
                    "data": {"session_status": 1, "session_checked": True}}
        return super().call(op, timeout=timeout, **fields)


class AlreadySimulatingTest(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.text = fixture_text()

    def test_second_start_codes_are_both_accepted(self):
        self.assertEqual(ALREADY_SIMULATING, 0x1026)
        self.assertEqual(ALREADY_SIMULATING_CODES, frozenset({0x1026, 0x1015}))
        self.assertEqual(
            errors.error_for_gx("sim_start", 0x1015, 1, {}).code,
            "GX_ALREADY_SIMULATING")
        self.assertEqual(
            errors.error_for_gx("sim_start", 0x1026, 0, {}).code,
            "GX_ALREADY_SIMULATING")
        for rc in (0x1015, 0x1026):
            with self.subTest(rc=hex(rc)):
                fake = AlreadySimHost(self.text, self.path, rc=rc)
                gx = GxWorks3(host=fake)
                project = gx.open(self.path)
                run = os.path.join(self.dir, "run_sim_%x" % rc)
                self.assertTrue(project.sim_start(wait=1.0, run_dir=run))
                self.assertEqual(fake.sim_start_calls, 1)
                self.assertTrue(project._sim_owner)
                self.assertTrue(project.is_simulating())
                receipt = state.read_json(project._last_receipt)
                self.assertEqual(receipt["op"], "sim_start")
                self.assertEqual(receipt["outcome"], "committed")
                self.assertTrue(receipt.get("already_simulating"))

    def test_owner_early_path_updates_last_receipt(self):
        fake = AlreadySimHost(self.text, self.path, rc=0x1015)
        gx = GxWorks3(host=fake)
        project = gx.open(self.path)
        project._sim_owner = True
        run = os.path.join(self.dir, "run_sim_owned")
        self.assertTrue(project.sim_start(wait=1.0, run_dir=run))
        self.assertEqual(fake.sim_start_calls, 0,
                         "the owner early path must not call the host")
        self.assertEqual(os.path.dirname(os.path.abspath(project._last_receipt)),
                         os.path.abspath(run))
        receipt = state.read_json(project._last_receipt)
        self.assertEqual(receipt["outcome"], "committed")
        self.assertTrue(receipt.get("already_simulating"))


if __name__ == "__main__":
    unittest.main()
