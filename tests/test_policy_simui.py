"""Policy, simui target binding, download gui_action and fingerprint tests."""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import unittest
import zipfile

try:
    from .helpers import (FakeSimBackend, ROOT, fixture_bytes, fixture_text,
                          make_gx, sim_window, temp_project, temp_state)
    from .fakes.host import FakeHost
except ImportError:
    from helpers import (FakeSimBackend, ROOT, fixture_bytes, fixture_text,
                         make_gx, sim_window, temp_project, temp_state)
    from fakes.host import FakeHost

from gxw3ctl import fingerprint, policy, receipts, simui, state
from gxw3ctl.errors import Gx3Error


class LayoutGuardStaticTest(unittest.TestCase):
    def test_no_window_layout_calls(self):
        forbidden = re.compile(
            r"(?:user32|windll|ctypes\.windll)[^\n]*"
            r"(?:MoveWindow|SetWindowPos|ShowWindow)|"
            r"\.\s*(?:MoveWindow|SetWindowPos|ShowWindow)\s*\(")
        for name in os.listdir(os.path.join(ROOT, "gxw3ctl")):
            if not name.endswith(".py"):
                continue
            text = open(os.path.join(ROOT, "gxw3ctl", name), encoding="utf-8").read()
            self.assertIsNone(forbidden.search(text), name)
        simui_src = open(os.path.join(ROOT, "gxw3ctl", "simui.py"), encoding="utf-8").read()
        self.assertIn("BM_CLICK", simui_src)
        self.assertIn("PostMessageW", simui_src)
        self.assertNotRegex(simui_src, r"SetForegroundWindow|ShowWindow|MoveWindow|SetWindowPos")
        self.assertNotIn("taskkill", simui_src.lower())


class SimUiBindingTest(unittest.TestCase):
    def setUp(self):
        self.previous = simui.set_backend(None)

    def tearDown(self):
        simui.set_backend(self.previous)

    def test_click_bound_window_ok(self):
        backend = FakeSimBackend(sim_window())
        simui.set_backend(backend)
        hwnd = simui.click("STOP", window=1)
        self.assertEqual(hwnd, 10)
        self.assertEqual(backend.clicks, [10])

    def test_wrong_title_refused(self):
        backend = FakeSimBackend(sim_window(title="Not GX Simulator3"))
        simui.set_backend(backend)
        with self.assertRaises(Gx3Error) as ctx:
            simui.click("STOP", window=1)
        self.assertEqual(ctx.exception.code, "GUI_TARGET_MISMATCH")
        self.assertEqual(backend.clicks, [])

    def test_wrong_pid_refused(self):
        backend = FakeSimBackend(sim_window(pid=4242))
        simui.set_backend(backend)
        with self.assertRaises(Gx3Error) as ctx:
            simui.click("STOP", window=1, expected_pid=9999)
        self.assertEqual(ctx.exception.code, "GUI_TARGET_MISMATCH")
        self.assertEqual(backend.clicks, [])

    def test_ambiguous_windows_refused(self):
        windows = sim_window()
        windows[2] = {"title": "GX Simulator3", "pid": 5555, "rect": (0, 0, 1, 1),
                      "children": {20: "STOP"}}
        backend = FakeSimBackend(windows)
        simui.set_backend(backend)
        with self.assertRaises(Gx3Error) as ctx:
            simui.click("STOP")
        self.assertEqual(ctx.exception.code, "GUI_TARGET_MISMATCH")
        self.assertEqual(backend.clicks, [])

    def test_missing_button_refused(self):
        backend = FakeSimBackend(sim_window(children={10: "RUN"}))
        simui.set_backend(backend)
        with self.assertRaises(Gx3Error) as ctx:
            simui.click("STOP", window=1, timeout=0.1)
        self.assertEqual(ctx.exception.code, "GUI_BUTTON_UNAVAILABLE")
        self.assertEqual(backend.clicks, [])

    def test_rect_change_detected(self):
        class Changing(FakeSimBackend):
            def post_click(self, hwnd):
                self.clicks.append(int(hwnd))
                self.rects[1] = (0, 0, 800, 600)
                return True

        backend = Changing(sim_window())
        simui.set_backend(backend)
        with self.assertRaises(Gx3Error) as ctx:
            simui.click("STOP", window=1)
        self.assertEqual(ctx.exception.code, "WINDOW_LAYOUT_VIOLATION")

    def test_no_matching_window(self):
        backend = FakeSimBackend({})
        simui.set_backend(backend)
        with self.assertRaises(Gx3Error) as ctx:
            simui.click("STOP", timeout=0.1)
        self.assertEqual(ctx.exception.code, "GUI_TARGET_MISMATCH")


class DownloadGuiTest(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))
        self.previous = simui.set_backend(None)

    def tearDown(self):
        simui.set_backend(self.previous)

    def _project(self, *, fake_sim=True):
        fake = FakeHost(fixture_text(), self.path, simulate=fake_sim)
        gx = make_gx(fake)
        project = gx.open(self.path)
        project._sim_owner = True
        project._sim_windows = [1]
        backend = FakeSimBackend(sim_window())
        simui.set_backend(backend)
        return fake, project, backend

    def test_download_default_gui_action_recorded(self):
        fake, project, backend = self._project()
        result = project.download(stop_sim=True, reset_after=True, run_after=True)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(backend.clicks, [10, 12, 11])  # STOP, RESET, RUN
        receipt = state.read_json(result["receipt"])
        actions = [a["action"] for a in receipt["gui_actions"]]
        self.assertEqual(actions, ["stop", "reset", "run"])
        self.assertTrue(any(c["name"] == "gui_action_stop" and c["ok"]
                            for c in receipt["checks"]))
        self.assertNotIn("MoveWindow", json.dumps(receipt))

    def test_stop_sim_false_no_click(self):
        fake, project, backend = self._project()
        result = project.download(stop_sim=False)
        self.assertEqual(backend.clicks, [])
        receipt = state.read_json(result["receipt"])
        self.assertFalse(receipt.get("gui_actions"))

    def test_real_download_flag_ignored(self):
        fake = FakeHost(fixture_text(), self.path, simulate=False)
        gx = make_gx(fake)
        project = gx.open(self.path)
        with self.assertRaises(Gx3Error) as ctx:
            project.download(allow_real_plc=True)
        self.assertEqual(ctx.exception.code, "REAL_PLC_DISABLED")
        self.assertFalse(any(c["op"] == "download" for c in fake.calls))

    def test_write_devices_allowlist_and_readback(self):
        fake, project, backend = self._project()
        result = project.write_devices(bits={"M0": 1}, words={"D100": 77})
        self.assertEqual(result["outcome"], "committed")
        self.assertTrue(result["receipt"])
        with self.assertRaises(Gx3Error) as ctx:
            project.write_devices(words={"Z0": 1})
        self.assertEqual(ctx.exception.code, "DEVICE_NOT_ALLOWED")
        with self.assertRaises(Gx3Error) as ctx:
            project.write_devices(bits={"X0": 1}) if False else project.write_devices(
                words={"X0": 1})
        self.assertEqual(ctx.exception.code, "DEVICE_NOT_ALLOWED")


class FingerprintTest(unittest.TestCase):
    def _zip(self, members):
        directory = tempfile.mkdtemp(prefix="gxw3_fp_")
        self.addCleanup(lambda: shutil.rmtree(directory, ignore_errors=True))
        path = os.path.join(directory, "x.gx3")
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in members.items():
                archive.writestr(name, data)
        return path

    def test_fingerprint_synthetic(self):
        path = self._zip({
            "!!Config.xml": '<?xml version="1.0"?><Project><Config Unit="FX5U" UnitId="528" Title="T" /></Project>',
            "ConvertData/Progress.txt": "Convert End  Error: 0, Warning: 1, End Time: x",
            "abc_STDB.db": b"x",
        })
        fp = fingerprint.fingerprint(path)
        self.assertTrue(fp["ok"])
        self.assertEqual(fp["level"], "zip_config_progress_stdb")
        self.assertEqual(fp["config"]["unit"], "FX5U")
        self.assertEqual(fp["progress"]["errors"], 0)
        self.assertEqual(fp["progress"]["warnings"], 1)
        self.assertEqual(fp["stdb"]["count"], 1)

    def test_fingerprint_progress_only_and_not_zip(self):
        path = self._zip({"ConvertData/Progress.txt": "Error:2,Warning:3"})
        fp = fingerprint.fingerprint(path)
        self.assertTrue(fp["ok"])
        self.assertEqual(fp["level"], "progress_only")
        self.assertEqual(fp["progress"]["errors"], 2)
        plain = os.path.join(os.path.dirname(path), "plain.gx3")
        with open(plain, "wb") as handle:
            handle.write(b"not a zip")
        fp2 = fingerprint.fingerprint(plain)
        self.assertFalse(fp2["ok"])
        self.assertEqual(fp2["level"], "none")


class FakeHostContractTest(unittest.TestCase):
    def test_recorded_fake_host_contract(self):
        fixture = os.path.join(ROOT, "tests", "fixtures", "host_transcript.json")
        transcript = json.load(open(fixture, encoding="utf-8"))
        text = fixture_text()
        directory = tempfile.mkdtemp(prefix="gxw3_contract_")
        self.addCleanup(lambda: shutil.rmtree(directory, ignore_errors=True))
        path = os.path.join(directory, "p.gx3")
        with open(path, "wb") as handle:
            handle.write(fixture_bytes())
        fake = FakeHost(text, path)
        responses = {
            "info": fake.check("info"),
            "open": fake.check("open", path=path, readonly=False, timeout=60, ui=2),
            "flags": fake.check("flags", id="p1"),
            "export_xml": fake.check("export_xml", id="p1", path=os.path.join(directory, "e.xml"), format=1),
            "rebuild": fake.check("rebuild", id="p1", label_assignment=2, check_program=1),
            "close": fake.check("close", id="p1"),
        }
        for op, expected in transcript["responses"].items():
            if op not in responses:
                continue
            for key in expected["keys"]:
                self.assertIn(key, responses[op], "%s.%s" % (op, key))
        self.assertIn("info", transcript["responses"])
        self.assertIn("open", transcript["responses"])
        self.assertIn("close", transcript["responses"])

    def test_host_check_raises_gx_error(self):
        from gxw3ctl.host import GxError, Host
        host = Host.__new__(Host)
        host._closed = False
        host.call = lambda op, timeout=None, **fields: {
            "ok": True, "rc": 0x1234, "hr": 0, "data": {"errors": 3}}
        with self.assertRaises(GxError) as ctx:
            host.check("import_xml")
        self.assertEqual(ctx.exception.rc, 0x1234)
        self.assertEqual(ctx.exception.data, {"errors": 3})


if __name__ == "__main__":
    unittest.main()
