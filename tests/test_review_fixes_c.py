"""Regression tests for the ``remote`` CLI defect (review fix C).

The non-slmp ``remote`` action used to call ``simui.click(a.action)`` directly:
no Project/session context, no policy check, no ownership check, no receipt and
no audit.  ``remote stop --sim`` could therefore BM_CLICK a foreign GX
Simulator3 window that ``plc_stop`` refuses as ``SIMULATOR_FOREIGN``, and still
exit 0 with ``receipt: null``.

The fix routes ``remote run|stop|reset --sim PROJECT`` through the owned
Project's ``plc_run``/``plc_stop``/``plc_reset`` (the same Pipeline that gates
the API buttons), so:

* a foreign / not-running simulator is refused before any BM_CLICK with the
  same code and exit code as ``plc_stop``;
* the owned path writes a committed receipt carrying ``gui_actions`` plus the
  policy/audit rows;
* a refusal leaves no committed receipt;
* ``--sim`` is now a real target selector (a PROJECT is required), while
  ``--slmp`` stays C4-off and ``pause`` stays ``GUI_BUTTON_UNAVAILABLE``.

Offline only: FakeHost + FakeSimBackend, no live GX Works3.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import unittest

try:
    from .helpers import (FakeSimBackend, fixture_text, sim_window, temp_project,
                          temp_state)
    from .fakes.host import FakeHost
except ImportError:  # discovery with -s tests
    from helpers import FakeSimBackend, fixture_text, sim_window, temp_project, temp_state
    from fakes.host import FakeHost

import gxw3ctl.__main__ as cli
from gxw3ctl import receipts, simui, state
from gxw3ctl.__main__ import main
from gxw3ctl.api import GxWorks3
from gxw3ctl.errors import EXIT_REFUSED, EXIT_OK

ENV_KEYS = ("GX3_ATTACH", "GX3_SESSION_PORT", "GX3_SESSION_TOKEN")


class _SimBackend(FakeSimBackend):
    """FakeSimBackend with a working ``visible()`` window predicate.

    The shared helper stores ``self.visible = {...}`` in ``__init__``, shadowing
    its own ``visible(hwnd)`` method, so ``simui.simulator_windows()`` cannot
    enumerate the fake window.  Re-expose the method locally (test-only; no
    production behavior is mocked).
    """

    def __init__(self, windows=None, **kwargs):
        super().__init__(windows, **kwargs)
        self._visible_map = self.visible
        del self.visible

    def visible(self, hwnd):
        return self._visible_map.get(int(hwnd),
                                      bool(self.windows.get(int(hwnd))))


class RemoteCliPolicyTest(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.path, self.dir = temp_project()
        self.text = fixture_text()
        for name in ENV_KEYS:
            os.environ.pop(name, None)
        self.backend = _SimBackend(sim_window())
        previous = simui.set_backend(self.backend)
        self.addCleanup(lambda: simui.set_backend(previous))
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        shutil.rmtree(self.state_dir, ignore_errors=True)
        shutil.rmtree(self.dir, ignore_errors=True)
        for name in ENV_KEYS:
            os.environ.pop(name, None)

    # -- helpers -----------------------------------------------------------
    def _run(self, argv, *, start_simulating=False, owned=False):
        """Run ``main(argv)`` against a FakeHost-backed GxWorks3.

        ``owned=True`` makes the opened project start its own simulator (the
        real ``Project.sim_start`` ownership path), so the invocation owns the
        bound window exactly as a live simulator session would.
        """
        text, path = self.text, self.path
        original = cli.GxWorks3
        created = []

        class _CliGx(GxWorks3):
            def open(self, project_path, *args, **kwargs):
                project = super().open(project_path, *args, **kwargs)
                if owned:
                    project.sim_start()
                return project

        def factory(*args, **kwargs):
            created.append(True)
            return _CliGx(
                host=FakeHost(text, path, start_simulating=start_simulating),
                **kwargs)

        cli.GxWorks3 = factory
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stdout(buffer):
                code = main(argv)
        finally:
            cli.GxWorks3 = original
        raw = buffer.getvalue()
        lines = raw.strip().splitlines()
        self.assertEqual(len(lines), 1, "stdout must be one JSON envelope: %r" % raw)
        self.created = created
        return code, json.loads(lines[0])

    def _receipt_files(self):
        found = []
        for root, _dirs, files in os.walk(self.state_dir):
            for name in files:
                if name == "receipt.json":
                    found.append(os.path.join(root, name))
        return found

    def _audit(self):
        return state.read_audit(100)

    # -- foreign / unowned: refuse before any click ------------------------
    def test_foreign_simulator_refused_before_click_and_without_receipt(self):
        code, env = self._run(
            ["remote", "stop", "--sim", self.path], start_simulating=True)
        self.assertEqual(code, EXIT_REFUSED)
        self.assertFalse(env["ok"])
        self.assertEqual(env["command"], "remote")
        self.assertEqual(env["error"]["code"], "SIMULATOR_FOREIGN")
        self.assertEqual(env["error"]["stage"], "policy")
        self.assertEqual(self.backend.clicks, [],
                         "a foreign simulator must never be BM_CLICKed")
        self.assertEqual(self._receipt_files(), [],
                         "a policy refusal must not write a committed receipt")
        self.assertIsNone(env.get("receipt"))

    def test_not_running_simulator_refused_before_click(self):
        code, env = self._run(["remote", "run", "--sim", self.path])
        self.assertEqual(code, EXIT_REFUSED)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "SIMULATOR_NOT_RUNNING")
        self.assertEqual(env["error"]["stage"], "policy")
        self.assertEqual(self.backend.clicks, [])
        self.assertEqual(self._receipt_files(), [])

    def test_refused_remote_matches_plc_stop_refusal_code(self):
        """The CLI refusal is the same code/exit the API plc_stop would raise."""
        fake = FakeHost(self.text, self.path, start_simulating=True)
        gx = GxWorks3(host=fake)
        project = gx.open(self.path)
        api_code = api_exit = None
        try:
            project.plc_stop()
        except Exception as exc:  # Gx3Error
            api_code = exc.code
            api_exit = exc.exit_code
        finally:
            project.close()
            gx.close()
        code, env = self._run(
            ["remote", "stop", "--sim", self.path], start_simulating=True)
        self.assertEqual(env["error"]["code"], api_code)
        self.assertEqual(code, api_exit)
        self.assertEqual(self.backend.clicks, [])

    # -- owned: committed receipt + bound click ----------------------------
    def test_owned_simulator_clicks_bound_label_and_commits_receipt(self):
        run_dir = os.path.join(self.state_dir, "remote_run")
        code, env = self._run(
            ["remote", "stop", "--sim", self.path, "--run-dir", run_dir],
            owned=True)
        self.assertEqual(code, EXIT_OK, env)
        self.assertTrue(env["ok"])
        self.assertIsNone(env["error"])
        self.assertEqual(env["command"], "remote")
        self.assertEqual(env["data"]["action"], "stop")
        self.assertEqual(env["data"]["label"], "STOP")
        self.assertEqual(env["data"]["window"], 10,
                         "STOP button child hwnd of the bound window")
        self.assertEqual(self.backend.clicks, [10])
        receipt_path = env["receipt"]["path"]
        self.assertTrue(receipt_path)
        self.assertEqual(os.path.abspath(receipt_path),
                         os.path.join(run_dir, "receipt.json"))
        self.assertTrue(os.path.isfile(receipt_path))
        receipt = state.read_json(receipt_path)
        self.assertEqual(receipt["outcome"], "committed")
        self.assertEqual(receipt["op"], "plc_stop")
        self.assertEqual(receipt["level"], "C5")
        self.assertEqual(receipts.validate_receipt(receipt), [])
        actions = receipt.get("gui_actions") or []
        self.assertEqual(len(actions), 1, "receipt must carry gui_actions")
        self.assertEqual(actions[0]["action"], "stop")
        self.assertEqual(actions[0]["button"], 10)
        self.assertEqual(actions[0]["window"], 1)
        self.assertEqual(actions[0]["title"], simui.SIM_TITLE)
        audit = self._audit()
        self.assertTrue(any(row["op"] == "plc_stop"
                            and row["decision"] == "allowed" for row in audit))
        self.assertTrue(any(row["op"] == "simui_click"
                            and row["decision"] == "allowed"
                            and "gui_action:STOP" in row.get("reason", "")
                            for row in audit))

    def test_owned_run_and_reset_map_to_their_labels(self):
        for action, label, hwnd in (("run", "RUN", 11), ("reset", "RESET", 12)):
            with self.subTest(action=action):
                self.backend.clicks[:] = []
                code, env = self._run(
                    ["remote", action, "--sim", self.path], owned=True)
                self.assertEqual(code, EXIT_OK, env)
                self.assertTrue(env["ok"], env)
                self.assertEqual(env["data"]["label"], label)
                self.assertEqual(env["data"]["window"], hwnd)
                self.assertEqual(self.backend.clicks, [hwnd])
                receipt = state.read_json(env["receipt"]["path"])
                self.assertEqual(receipt["op"], "plc_" + action)
                self.assertEqual(receipt["outcome"], "committed")
                self.assertEqual(receipt["gui_actions"][0]["action"], action)

    # -- CLI contract ------------------------------------------------------
    def test_remote_requires_sim_target_and_project(self):
        before = self._receipt_files()
        code, env = self._run(["remote", "stop", self.path])
        self.assertEqual(code, EXIT_REFUSED)
        self.assertEqual(env["error"]["code"], "INVALID_INPUT")
        self.assertEqual(self.backend.clicks, [])
        self.assertEqual(self.created, [],
                         "an unbound remote must not open a project/host")
        self.assertEqual(self._receipt_files(), before)

        code, env = self._run(["remote", "stop", "--sim"])
        self.assertEqual(code, EXIT_REFUSED)
        self.assertEqual(env["error"]["code"], "INVALID_INPUT")
        self.assertEqual(self.backend.clicks, [])
        self.assertEqual(self.created, [],
                         "remote --sim without PROJECT must not open a host")
        self.assertEqual(self._receipt_files(), before)

    def test_pause_still_gui_button_unavailable(self):
        code, env = self._run(["remote", "pause", "--sim", self.path])
        self.assertEqual(code, EXIT_REFUSED)
        self.assertEqual(env["error"]["code"], "GUI_BUTTON_UNAVAILABLE")
        self.assertEqual(self.backend.clicks, [])
        self.assertEqual(self._receipt_files(), [])

    def test_slmp_remote_stays_real_plc_disabled_without_project(self):
        code, env = self._run(["remote", "run", "--slmp", "127.0.0.1:5511"])
        self.assertEqual(code, EXIT_REFUSED)
        self.assertEqual(env["error"]["code"], "REAL_PLC_DISABLED")
        self.assertEqual(env["error"]["stage"], "policy")
        self.assertEqual(self.backend.clicks, [])
        self.assertEqual(self.created, [],
                         "--slmp is refused before opening a project/host")
        self.assertEqual(self._receipt_files(), [])


if __name__ == "__main__":
    unittest.main()
