"""Offline unit tests for the U-14 API helpers ``Project.stimulate``/``plc_state``.

No GX Works3 / Gxw3Host is touched here: a fake host records every call and
serves the simulator device values.  The SD203/SM403/SD0 mappings pinned here
come from docs/experiments/E5.md and docs/SIMULATOR.md (live on GX Works3
1.130.0.1 / OpenIF 35 / FX5U / GX Simulator3): SD203 0=RUN / 2=STOP, SM403
1=RUN / 0=STOP, SD0 = latest error code (0 = none).
"""
from __future__ import annotations

import inspect
import os
import shutil
import unittest

try:
    from .helpers import fixture_text, make_gx, temp_project, temp_state
    from .fakes.host import FakeHost
except ImportError:  # discovery with -s tests
    from helpers import fixture_text, make_gx, temp_project, temp_state
    from fakes.host import FakeHost

from gxw3ctl import policy, sim_state, state
from gxw3ctl.api import Project
from gxw3ctl.errors import EXIT_REFUSED, EXIT_VERIFY, Gx3Error


class DeviceFakeHost(FakeHost):
    """FakeHost with a configurable ``read_devices`` map and readback controls."""

    def __init__(self, export_text, project_path=None, *, devices=None,
                 fail_readback=False, **kwargs):
        super().__init__(export_text, project_path, **kwargs)
        self.devices = dict(devices or {})
        self.fail_readback = bool(fail_readback)
        self.device_reads = []

    def check(self, op, allow=(), timeout=None, **fields):
        if op == "read_devices":
            names = [str(name) for name in (fields.get("devices") or [])]
            self.calls.append({"op": "read_devices", "devices": names, "id": fields.get("id")})
            self.device_reads.append(names)
            return {"values": [int(self.devices.get(name, 0)) for name in names]}
        result = super().check(op, allow=allow, timeout=timeout, **fields)
        if op == "read_devices_run" and self.fail_readback:
            for key in ("bits", "words", "dwords", "qwords"):
                result[key] = [0 for _ in result.get(key, [])]
        return result


def _sim_devices(sd203=0, sm403=1, sd0=0):
    """Device values as the host serves them (SM403 lives in the K4SM400 word)."""
    return {"SD203": int(sd203), "K4SM400": int(sm403) << 3, "SD0": int(sd0)}


def _expected(sd203, sm403, sd0, *, mode, run, stop, pause=False, consistent=True,
              error=False):
    return {"sd203": sd203, "sm403": sm403, "sd0": sd0, "mode": mode, "run": run,
            "stop": stop, "pause": pause, "consistent": consistent, "error": error}


class SimStateClassificationTest(unittest.TestCase):
    """Pure mapping of the E5-verified SD203/SM403/SD0 contract."""

    EXPECTED_KEYS = {"sd203", "sm403", "sd0", "mode", "run", "stop", "pause",
                     "consistent", "error"}

    def test_run_mapping(self):
        result = sim_state.classify_plc_state(0, 1, 0)
        self.assertEqual(set(result), self.EXPECTED_KEYS)
        self.assertEqual(result, _expected(0, 1, 0, mode="run", run=True, stop=False))

    def test_stop_mapping(self):
        result = sim_state.classify_plc_state(2, 0, 0)
        self.assertEqual(result, _expected(2, 0, 0, mode="stop", run=False, stop=True))

    def test_first_scan_sm403_zero_is_not_run(self):
        # docs/SIMULATOR.md: SM403 may read 0 in the first scan after start.
        result = sim_state.classify_plc_state(0, 0, 0)
        self.assertEqual(result, _expected(0, 0, 0, mode="run", run=False, stop=False,
                                           consistent=False))

    def test_pause_documented_value(self):
        # SD203=3 is PAUSE per the FX5 manual (documented, not exercised live).
        result = sim_state.classify_plc_state(3, 0, 0)
        self.assertEqual(result, _expected(3, 0, 0, mode="pause", run=False, stop=False,
                                           pause=True, consistent=False))

    def test_unknown_sd203(self):
        result = sim_state.classify_plc_state(7, 1, 0)
        self.assertEqual(result, _expected(7, 1, 0, mode="unknown", run=False, stop=False,
                                           consistent=False))

    def test_error_code_reported(self):
        result = sim_state.classify_plc_state(0, 1, 16)
        self.assertEqual(result, _expected(0, 1, 16, mode="run", run=True, stop=False,
                                           error=True))
        self.assertEqual(sim_state.classify_plc_state(2, 0, 0)["error"], False)

    def test_state_devices_order(self):
        self.assertEqual(sim_state.STATE_DEVICES, ("SD203", "SM403", "SD0"))


class _SimCase(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))

    def _open(self, *, owner=True, simulating=False, attach=False, devices=None,
              fail_readback=False):
        fake = DeviceFakeHost(fixture_text(), self.path, devices=devices,
                              fail_readback=fail_readback, simulate=simulating,
                              start_simulating=simulating)
        gx = make_gx(fake)
        project = gx.attach(self.path) if attach else gx.open(self.path)
        if owner and not attach:
            project._sim_owner = True
        return fake, project

    def _writes(self, fake):
        return [c for c in fake.calls
                if c["op"] in ("write_devices", "read_devices_run")]

    def _last_audit(self):
        rows = state.read_audit(100)
        self.assertTrue(rows)
        return rows[-1]


class StimulateHelperTest(_SimCase):
    """Project.stimulate: thin wrapper over write_devices (C3 + receipt)."""

    def test_stimulate_forwarding_and_receipt(self):
        fake, project = self._open(owner=True)
        result = project.stimulate(bits={"X0": 1}, words={"D100": 77})
        writes = fake.ops("write_devices")
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0]["bits"], {"X0": 1})
        self.assertEqual(writes[0]["words"], {"D100": 77})
        self.assertEqual(writes[0]["id"], project.id)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(result["readback"], {"X0": 1, "D100": 77})
        self.assertEqual(project._last_receipt, result["receipt"])
        receipt = state.read_json(result["receipt"])
        self.assertEqual(receipt["op"], "write_devices")
        self.assertEqual(receipt["outcome"], "committed")
        self.assertEqual(receipt["readback"], {"X0": 1, "D100": 77})
        check = [c for c in receipt["checks"] if c["name"] == "readback"][0]
        self.assertTrue(check["ok"])
        self.assertEqual(check["want"], {"X0": 1, "D100": 77})
        self.assertEqual(check["got"], {"X0": 1, "D100": 77})

    def test_stimulate_returns_write_devices_shape(self):
        fake, project = self._open(owner=True)
        via_stimulate = project.stimulate(bits={"M0": 1})
        via_write = project.write_devices(bits={"M0": 1})
        self.assertEqual(set(via_stimulate), set(via_write))
        for key in ("outcome", "readback"):
            self.assertEqual(via_stimulate[key], via_write[key])
        self.assertIn("run_id", via_stimulate)
        self.assertIn("steps", via_stimulate)

    def test_stimulate_dword_qword_forwarded(self):
        fake, project = self._open(owner=True)
        result = project.stimulate(dwords={"D200": 0x1234},
                                   qwords={"D300": 0x0102030405060708})
        writes = fake.ops("write_devices")
        self.assertEqual(writes[0]["dwords"], {"D200": 0x1234})
        self.assertEqual(writes[0]["qwords"], {"D300": 0x0102030405060708})
        self.assertEqual(result["readback"], {"D200": 0x1234,
                                              "D300": 0x0102030405060708})
        self.assertEqual(result["outcome"], "committed")

    def test_stimulate_run_dir_forwarded(self):
        run_dir = os.path.join(self.dir, "run_tx")
        os.makedirs(run_dir, exist_ok=True)
        fake, project = self._open(owner=True)
        result = project.stimulate(bits={"M0": 1}, run_dir=run_dir)
        self.assertEqual(os.path.dirname(result["receipt"]), os.path.abspath(run_dir))
        self.assertTrue(os.path.isfile(result["receipt"]))

    def test_stimulate_nothing_to_write(self):
        fake, project = self._open(owner=True)
        with self.assertRaises(ValueError) as ctx:
            project.stimulate()
        self.assertIn("nothing to write", str(ctx.exception))
        self.assertEqual(self._writes(fake), [])

    def test_stimulate_refuses_block_form_before_host(self):
        fake, project = self._open(owner=True)
        with self.assertRaises(Gx3Error) as ctx:
            project.stimulate(bits={"K4X0": 1})
        self.assertEqual(ctx.exception.code, "DEVICE_NOT_ALLOWED")
        self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
        self.assertEqual(ctx.exception.details["problems"], [["K4X0", "not a device name"]])
        self.assertIsNone(ctx.exception.receipt)
        self.assertEqual(self._writes(fake), [])
        with self.assertRaises(Gx3Error) as ctx2:
            project.stimulate(words={"X0": 1})
        self.assertEqual(ctx2.exception.code, "DEVICE_NOT_ALLOWED")
        self.assertEqual(self._writes(fake), [])

    def test_stimulate_refuses_real_plc_path(self):
        fake, project = self._open(owner=False, simulating=False)
        with self.assertRaises(Gx3Error) as ctx:
            project.stimulate(bits={"M0": 1})
        self.assertEqual(ctx.exception.code, "REAL_PLC_DISABLED")
        self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
        self.assertEqual(ctx.exception.details["sim_state"], "not_running")
        self.assertIsNone(ctx.exception.receipt)
        self.assertEqual(self._writes(fake), [])
        row = self._last_audit()
        self.assertEqual((row["op"], row["level"], row["decision"], row["reason"]),
                         ("write_devices", "C3", "refused", "REAL_PLC_DISABLED"))

    def test_stimulate_refuses_foreign_simulator(self):
        fake, project = self._open(owner=False, simulating=True)
        with self.assertRaises(Gx3Error) as ctx:
            project.stimulate(bits={"M0": 1})
        self.assertEqual(ctx.exception.code, "SIMULATOR_FOREIGN")
        self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
        self.assertEqual(ctx.exception.details["sim_state"], "foreign")
        self.assertIsNone(ctx.exception.receipt)
        self.assertEqual(self._writes(fake), [])
        row = self._last_audit()
        self.assertEqual((row["op"], row["level"], row["decision"], row["reason"]),
                         ("write_devices", "C3", "refused", "SIMULATOR_FOREIGN"))

    def test_stimulate_readback_mismatch_rejected(self):
        fake, project = self._open(owner=True, fail_readback=True)
        with self.assertRaises(Gx3Error) as ctx:
            project.stimulate(bits={"M0": 1})
        self.assertEqual(ctx.exception.code, "READBACK_MISMATCH")
        self.assertEqual(ctx.exception.exit_code, EXIT_VERIFY)
        self.assertEqual(ctx.exception.details, {"want": {"M0": 1}, "got": {"M0": 0}})
        self.assertEqual(len(fake.ops("write_devices")), 1)
        receipt = state.read_json(ctx.exception.receipt)
        self.assertEqual(receipt["outcome"], "rejected")
        self.assertEqual(receipt["op"], "write_devices")
        self.assertIn("READBACK_MISMATCH", receipt["recover_note"])


class PlcStateHelperTest(_SimCase):
    """Project.plc_state: read_devices(["SD203", "SM403", "SD0"]) + mapping."""

    def test_plc_state_run_mapping_and_read_plan(self):
        fake, project = self._open(owner=True, devices=_sim_devices(0, 1, 0))
        result = project.plc_state()
        self.assertEqual(result, _expected(0, 1, 0, mode="run", run=True, stop=False))
        # SM403 is a bit: read_devices turns it into the K4SM400 word read.
        self.assertEqual(fake.device_reads, [["SD203", "K4SM400", "SD0"]])
        self.assertEqual(self._writes(fake), [])

    def test_plc_state_stop_mapping(self):
        fake, project = self._open(owner=True, devices=_sim_devices(2, 0, 0))
        result = project.plc_state()
        self.assertEqual(result, _expected(2, 0, 0, mode="stop", run=False, stop=True))

    def test_plc_state_first_scan_quirk(self):
        fake, project = self._open(owner=True, devices=_sim_devices(0, 0, 0))
        result = project.plc_state()
        self.assertEqual(result, _expected(0, 0, 0, mode="run", run=False, stop=False,
                                           consistent=False))

    def test_plc_state_pause_mapping(self):
        fake, project = self._open(owner=True, devices=_sim_devices(3, 0, 0))
        result = project.plc_state()
        self.assertEqual(result, _expected(3, 0, 0, mode="pause", run=False, stop=False,
                                           pause=True, consistent=False))

    def test_plc_state_error_code(self):
        fake, project = self._open(owner=True, devices=_sim_devices(0, 1, 16))
        result = project.plc_state()
        self.assertEqual(result, _expected(0, 1, 16, mode="run", run=True, stop=False,
                                           error=True))

    def test_plc_state_follows_later_reads(self):
        fake, project = self._open(owner=True, devices=_sim_devices(0, 1, 0))
        self.assertTrue(project.plc_state()["run"])
        fake.devices.update(_sim_devices(2, 0, 0))
        result = project.plc_state()
        self.assertEqual(result, _expected(2, 0, 0, mode="stop", run=False, stop=True))
        self.assertEqual(len(fake.device_reads), 2)

    def test_plc_state_read_only_attach_allowed(self):
        fake, project = self._open(attach=True, devices=_sim_devices(0, 1, 0))
        self.assertTrue(project.attached and project.readonly)
        result = project.plc_state()
        self.assertEqual(result, _expected(0, 1, 0, mode="run", run=True, stop=False))
        self.assertEqual(fake.ops("write_devices"), [])
        self.assertIsNone(project._last_receipt)


class SimHelperSurfaceTest(unittest.TestCase):
    """Signatures + policy classification for the two new public helpers."""

    def test_method_signatures(self):
        sig = inspect.signature(Project.stimulate)
        self.assertEqual(list(sig.parameters),
                         ["self", "bits", "words", "dwords", "qwords", "run_dir"])
        for name in ("bits", "words", "dwords", "qwords", "run_dir"):
            self.assertIsNone(sig.parameters[name].default)
        self.assertEqual(list(inspect.signature(Project.plc_state).parameters),
                         ["self"])

    def test_policy_classification(self):
        for name in ("stimulate", "plc_state"):
            self.assertTrue(callable(getattr(Project, name)))
            self.assertIn(name, policy.POLICIES)
        stimulate = policy.classify("stimulate")
        self.assertEqual((stimulate.level, stimulate.mutating, stimulate.target_rule),
                         ("C3", True, "simulator_owner"))
        read = policy.classify("plc_state")
        self.assertEqual((read.level, read.mutating, read.target_rule),
                         ("C0", False, "simulator_or_online"))
        self.assertIn("stimulate", policy.MUTATING_METHODS)


if __name__ == "__main__":
    unittest.main()
