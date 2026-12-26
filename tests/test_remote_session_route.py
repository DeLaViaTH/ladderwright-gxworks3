"""G35 fix: ``remote --sim`` routes through the session daemon that owns the sim.

A one-shot CLI invocation opens a fresh ``Project`` and can never own an
already-running simulator, so the direct path refused every ``remote --sim``
(SIMULATOR_NOT_RUNNING / SIMULATOR_FOREIGN).  When a live session daemon has an
open session for the project, the CLI now routes the click through that
session's ``Project`` (the daemon keeps the owning instance alive):

* ``run``/``reset`` first ensure an owned simulator (``sim_start`` when none is
  running); a foreign simulator is still refused ``SIMULATOR_FOREIGN``;
* ``stop`` needs a running simulator owned by the session (it never starts
  one);
* the committed receipt path comes back from the daemon response
  (``request(..., full=True)``) and the clicks stay target-bound (FakeSimBackend);
* the daemon is spawned without the wrapper's per-launch ``GXW3HOST_PORT`` /
  ``GXW3HOST_TOKEN`` so it always owns its host.

Offline only: FakeHost + FakeSimBackend, real loopback SessionDaemon in-process.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import threading
import time
import unittest
from unittest import mock

try:
    from .helpers import (FakeSimBackend, fixture_text, sim_window, temp_project,
                          temp_state)
    from .fakes.host import FakeHost
except ImportError:  # discovery with -s tests
    from helpers import FakeSimBackend, fixture_text, sim_window, temp_project, temp_state
    from fakes.host import FakeHost

import gxw3ctl.__main__ as cli
from gxw3ctl import session, simui, state
from gxw3ctl.__main__ import main
from gxw3ctl.api import GxWorks3
from gxw3ctl.errors import EXIT_OK, EXIT_REFUSED, Gx3Error

ENV_KEYS = ("GX3_ATTACH", "GX3_SESSION_PORT", "GX3_SESSION_TOKEN",
            "GXW3HOST_PORT", "GXW3HOST_TOKEN")


class _SimBackend(FakeSimBackend):
    """FakeSimBackend with a working ``visible()`` window predicate."""

    def __init__(self, windows=None, **kwargs):
        super().__init__(windows, **kwargs)
        self._visible_map = self.visible
        del self.visible

    def visible(self, hwnd):
        return self._visible_map.get(int(hwnd),
                                      bool(self.windows.get(int(hwnd))))


class _Daemon:
    """Real SessionDaemon on loopback in a thread, with an injected GxWorks3."""

    def __init__(self, gx, idle_timeout=120.0):
        self.daemon = session.SessionDaemon(idle_timeout=idle_timeout)
        self.gx = gx
        self._thread = None

    def __enter__(self):
        self.daemon._gx = lambda: self.gx
        self._thread = threading.Thread(target=self.daemon.serve,
                                        name="gx3d-remote-route", daemon=True)
        self._thread.start()
        deadline = time.time() + 10.0
        while time.time() < deadline:
            info = session.read_daemon()
            if (info and self.daemon.port and self.daemon.token
                    and info.get("port") == self.daemon.port):
                return self.daemon
            time.sleep(0.02)
        raise RuntimeError("in-process daemon did not register")

    def __exit__(self, *exc):
        self.daemon._running = False
        try:
            if self.daemon.server is not None:
                self.daemon.server.close()
        except Exception:  # noqa: BLE001
            pass
        if self._thread is not None:
            self._thread.join(10.0)
        try:
            path = session.daemon_path()
            if os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass
        return False


class RemoteSessionRouteTest(unittest.TestCase):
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

    def _run(self, argv):
        """Run the CLI with the direct GxWorks3 factory poisoned.

        A routed ``remote --sim`` must never open a direct host; reaching the
        factory is a failure of the routing.
        """
        original = cli.GxWorks3

        def poison(*args, **kwargs):
            raise AssertionError(
                "remote routed through the daemon must not build a direct GxWorks3")

        cli.GxWorks3 = poison
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stdout(buffer):
                code = main(argv)
        finally:
            cli.GxWorks3 = original
        raw = buffer.getvalue()
        lines = raw.strip().splitlines()
        self.assertEqual(len(lines), 1, "stdout must be one JSON envelope: %r" % raw)
        return code, json.loads(lines[0])

    def _env(self, **kwargs):
        gx = GxWorks3(host=FakeHost(self.text, self.path, **kwargs))
        daemon = _Daemon(gx)
        return gx, daemon

    def _open_session(self, daemon):
        opened = session.request({"op": "open", "path": self.path,
                                  "readonly": False})
        self.assertTrue(opened["session_id"].startswith("s-"))
        return opened["session_id"]

    # -- routed success paths ---------------------------------------------
    def test_remote_run_routes_through_daemon_and_owns_simulator(self):
        gx, daemon = self._env()
        run_dir = os.path.join(self.state_dir, "remote_run")
        with daemon as daemon:
            sid = self._open_session(daemon)
            code, env = self._run(
                ["remote", "run", "--sim", self.path, "--run-dir", run_dir])
            self.assertEqual(code, EXIT_OK, env)
            self.assertTrue(env["ok"], env)
            self.assertEqual(env["command"], "remote")
            self.assertEqual(env["data"]["action"], "run")
            self.assertEqual(env["data"]["label"], "RUN")
            self.assertEqual(env["data"]["window"], 11)
            self.assertEqual(env["data"]["via"], "session")
            self.assertEqual(env["data"]["session_id"], sid)
            self.assertIs(env["data"]["sim_started"], True)
            self.assertEqual(self.backend.clicks, [11],
                             "the bound RUN button must be the only click")
            receipt_path = env["receipt"]["path"]
            self.assertEqual(os.path.abspath(receipt_path),
                             os.path.join(run_dir, "receipt.json"))
            receipt = state.read_json(receipt_path)
            self.assertEqual(receipt["outcome"], "committed")
            self.assertEqual(receipt["op"], "plc_run")
            self.assertEqual(receipt["gui_actions"][0]["action"], "run")
            # the daemon session's Project now owns the simulator; stop it so
            # the fake window is left clean for the next test
            self.assertTrue(daemon.sessions[sid]["project"]._sim_owner)
            stopped = session.request({"op": "call", "session_id": sid,
                                       "method": "sim_stop", "kwargs": {}})
            self.assertIsNotNone(stopped)

    def test_remote_stop_and_reset_route_and_commit_receipts(self):
        gx, daemon = self._env()
        with daemon as daemon:
            sid = self._open_session(daemon)
            # run first: this is what starts + owns the simulator
            code, env = self._run(["remote", "run", "--sim", self.path])
            self.assertEqual(code, EXIT_OK, env)
            sid_run = sid
            for action, label, hwnd in (("stop", "STOP", 10),
                                        ("reset", "RESET", 12)):
                with self.subTest(action=action):
                    self.backend.clicks[:] = []
                    run_dir = os.path.join(self.state_dir, "remote_" + action)
                    code, env = self._run(
                        ["remote", action, "--sim", self.path,
                         "--run-dir", run_dir])
                    self.assertEqual(code, EXIT_OK, env)
                    self.assertEqual(env["data"]["action"], action)
                    self.assertEqual(env["data"]["label"], label)
                    self.assertEqual(env["data"]["window"], hwnd)
                    self.assertEqual(env["data"]["via"], "session")
                    self.assertEqual(env["data"]["session_id"], sid_run)
                    self.assertEqual(self.backend.clicks, [hwnd])
                    receipt = state.read_json(env["receipt"]["path"])
                    self.assertEqual(receipt["op"], "plc_" + action)
                    self.assertEqual(receipt["outcome"], "committed")
                    self.assertEqual(receipt["gui_actions"][0]["action"], action)
                    self.assertNotIn("sim_started", env["data"])

    def test_remote_stop_does_not_start_a_simulator(self):
        gx, daemon = self._env()
        with daemon as daemon:
            sid = self._open_session(daemon)
            code, env = self._run(["remote", "stop", "--sim", self.path])
            self.assertEqual(code, EXIT_REFUSED, env)
            self.assertEqual(env["error"]["code"], "SIMULATOR_NOT_RUNNING")
            self.assertEqual(self.backend.clicks, [])
            self.assertFalse(daemon.sessions[sid]["project"]._sim_owner)
            self.assertIsNone(env.get("receipt"))

    def test_foreign_simulator_is_refused_through_the_daemon(self):
        gx, daemon = self._env(start_simulating=True)
        with daemon as daemon:
            sid = self._open_session(daemon)
            for action in ("run", "stop"):
                with self.subTest(action=action):
                    code, env = self._run(["remote", action, "--sim", self.path])
                    self.assertEqual(code, EXIT_REFUSED, env)
                    self.assertEqual(env["error"]["code"], "SIMULATOR_FOREIGN")
                    self.assertEqual(self.backend.clicks, [],
                                     "a foreign simulator must never be clicked")
                    self.assertFalse(
                        daemon.sessions[sid]["project"]._sim_owner)
                    self.assertIsNone(env.get("receipt"))

    # -- daemon host ownership --------------------------------------------
    def test_start_daemon_strips_wrapper_host_env(self):
        os.environ["GXW3HOST_PORT"] = "5599"
        os.environ["GXW3HOST_TOKEN"] = "wrapper-token"
        os.environ["GX3_ATTACH"] = "1"
        captured = {}

        class _Proc:
            pid = 4242

            def poll(self):
                return 0

        def fake_popen(cmd, **kwargs):
            captured["env"] = dict(kwargs.get("env") or {})
            captured["cmd"] = list(cmd)
            return _Proc()

        with mock.patch.object(session.subprocess, "Popen", side_effect=fake_popen):
            with self.assertRaises(Gx3Error):
                session.start_daemon(wait=0.05)
        env = captured["env"]
        self.assertNotIn("GXW3HOST_PORT", env)
        self.assertNotIn("GXW3HOST_TOKEN", env)
        self.assertEqual(env.get("GX3_ATTACH"), "1",
                         "only the wrapper host vars are stripped")
        self.assertIn("PYTHONPATH", env)
        self.assertIn("--serve", captured["cmd"])


if __name__ == "__main__":
    unittest.main()
