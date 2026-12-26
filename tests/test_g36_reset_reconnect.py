"""G36 regression tests: post-RESET link drop and read classification.

Live evidence (tools/live_g36_probe.py, 2026-12-26, GX Works3 1.130.0.1 /
FX5U / GX Simulator3): right after a committed RESET click ``is_online``
reports ``online: false`` and ``ReadDeviceRandom`` returns rc=0x01808201
(hr=1) for about 0.5-1.5 s; the link then returns on its own (no
online_open needed).  So:

* ``read_devices`` retries only on rc=0x01808201 until the link is back;
* ``plc_reset`` waits for ``is_online`` to report true after the click
  (a warning -- never a rejected receipt -- when it does not);
* a daemon session treats a raw ``GxError`` from a READ-ONLY method as a
  mapped host error (``GX_LINK_DOWN``), NOT as ``OUTCOME_UNKNOWN``: the
  session stays open and the host is not retired.  A raw ``GxError`` from a
  mutating method stays ``OUTCOME_UNKNOWN`` (unchanged safety rule).

Offline only: FakeHost + FakeSimBackend, in-process loopback daemon.
"""
from __future__ import annotations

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
    from helpers import (FakeSimBackend, fixture_text, sim_window, temp_project,
                         temp_state)
    from fakes.host import FakeHost

import gxw3ctl.api as api_module
from gxw3ctl import session, simui, state
from gxw3ctl.api import GxWorks3
from gxw3ctl.errors import EXIT_FAILURE, Gx3Error
from gxw3ctl.host import GxError

ENV_KEYS = ("GX3_ATTACH", "GX3_SESSION_PORT", "GX3_SESSION_TOKEN",
            "GXW3HOST_PORT", "GXW3HOST_TOKEN")
LINK_DOWN = 0x01808201


class _SimBackend(FakeSimBackend):
    """FakeSimBackend with a working ``visible()`` window predicate."""

    def __init__(self, windows=None, **kwargs):
        super().__init__(windows, **kwargs)
        self._visible_map = self.visible
        del self.visible

    def visible(self, hwnd):
        return self._visible_map.get(int(hwnd),
                                      bool(self.windows.get(int(hwnd))))


class _LinkHost(FakeHost):
    """FakeHost whose device reads fail with the G36 link-down code."""

    def __init__(self, export_text, project_path=None, *, failures=0,
                 always_fail=False, **kwargs):
        super().__init__(export_text, project_path, **kwargs)
        self.failures = failures
        self.always_fail = always_fail
        self.read_attempts = 0

    def check(self, op, allow=(), timeout=None, **fields):
        if op == "read_devices":
            self.read_attempts += 1
            if self.always_fail or self.read_attempts <= self.failures:
                raise GxError("read_devices", LINK_DOWN, 1, {})
            if not self.always_fail and self.read_attempts > self.failures:
                # SD203, K4SM400 (SM403 = bit 3), SD0 -> [0, 8, 0]
                return {"values": [0, 8, 0]}
        return super().check(op, allow=allow, timeout=timeout, **fields)


class _FlappingHost(FakeHost):
    """FakeHost whose ``is_online`` is false for the first N probes."""

    def __init__(self, export_text, project_path=None, *, false_probes=2,
                 always_false=False, **kwargs):
        super().__init__(export_text, project_path, **kwargs)
        self.false_probes = false_probes
        self.always_false = always_false
        self.online_calls = 0

    def check(self, op, allow=(), timeout=None, **fields):
        if op == "is_online":
            self.online_calls += 1
            online = not self.always_false and self.online_calls > self.false_probes
            return {"online": online, "simulation": True,
                    "plc_type": "FX5U" if online else ""}
        return super().check(op, allow=allow, timeout=timeout, **fields)


class _GxErrorHost(FakeHost):
    """FakeHost whose ``read_devices`` always fails with a structured GxError."""

    def check(self, op, allow=(), timeout=None, **fields):
        if op == "read_devices":
            raise GxError("read_devices", LINK_DOWN, 1, {})
        return super().check(op, allow=allow, timeout=timeout, **fields)


class _Daemon:
    """Real SessionDaemon on loopback in a thread, with an injected GxWorks3."""

    def __init__(self, gx, idle_timeout=120.0):
        self.daemon = session.SessionDaemon(idle_timeout=idle_timeout)
        self.gx = gx
        self._thread = None

    def __enter__(self):
        self.daemon._gx = lambda: self.gx
        self._thread = threading.Thread(target=self.daemon.serve,
                                        name="gx3d-g36", daemon=True)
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


class PostResetReadRetryTest(unittest.TestCase):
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

    def _project(self, host):
        gx = GxWorks3(host=host)
        project = gx.open(self.path)
        self._sim_starts = getattr(self, "_sim_starts", 0) + 1
        project.sim_start(run_dir=os.path.join(
            self.state_dir, "sim_start_%d" % self._sim_starts))
        return gx, project

    def test_read_devices_retries_link_down_until_success(self):
        host = _LinkHost(self.text, self.path, failures=2)
        gx, project = self._project(host)
        with mock.patch.object(api_module, "LINK_RECOVERY_POLL", 0.001), \
                mock.patch.object(api_module, "LINK_RECOVERY_TIMEOUT", 2.0):
            values = project.read_devices(["SD203", "SM403", "SD0"])
        self.assertEqual(values, [0, 1, 0])
        self.assertEqual(host.read_attempts, 3,
                         "two link-down reads then the third succeeds")
        self.assertEqual(host.read_attempts, 3)

    def test_read_devices_raises_after_the_retry_window_and_other_codes_at_once(self):
        host = _LinkHost(self.text, self.path, always_fail=True)
        gx, project = self._project(host)
        with mock.patch.object(api_module, "LINK_RECOVERY_POLL", 0.001), \
                mock.patch.object(api_module, "LINK_RECOVERY_TIMEOUT", 0.03):
            with self.assertRaises(GxError) as ctx:
                project.read_devices(["SD0"])
        self.assertEqual(ctx.exception.rc, LINK_DOWN)
        self.assertGreaterEqual(host.read_attempts, 2,
                                "the link-down code is retried before giving up")

        class _OtherErrorHost(_LinkHost):
            def check(self, op, allow=(), timeout=None, **fields):
                if op == "read_devices":
                    raise GxError("read_devices", 0xDEADBEEF, 1, {})
                return FakeHost.check(self, op, allow=allow, timeout=timeout, **fields)

        host2 = _OtherErrorHost(self.text, self.path)
        gx2, project2 = self._project(host2)
        with mock.patch.object(api_module, "LINK_RECOVERY_POLL", 0.001), \
                mock.patch.object(api_module, "LINK_RECOVERY_TIMEOUT", 2.0):
            with self.assertRaises(GxError):
                project2.read_devices(["SD0"])

    def test_reset_click_waits_for_online_before_returning(self):
        host = _FlappingHost(self.text, self.path, false_probes=2)
        gx, project = self._project(host)
        run_dir = os.path.join(self.state_dir, "reset")
        with mock.patch.object(api_module, "LINK_RECOVERY_POLL", 0.001), \
                mock.patch.object(api_module, "LINK_RECOVERY_TIMEOUT", 2.0):
            hwnd = project.plc_reset(run_dir=run_dir)
        self.assertEqual(hwnd, 12)
        self.assertEqual(host.online_calls, 3,
                         "is_online false twice, true on the third probe")
        receipt = state.read_json(os.path.join(run_dir, "receipt.json"))
        self.assertEqual(receipt["outcome"], "committed")
        self.assertEqual(receipt["op"], "plc_reset")
        self.assertEqual(receipt.get("warnings") or [], [])

    def test_reset_still_commits_with_a_warning_when_link_never_returns(self):
        host = _FlappingHost(self.text, self.path, always_false=True)
        gx, project = self._project(host)
        run_dir = os.path.join(self.state_dir, "reset_offline")
        with mock.patch.object(api_module, "LINK_RECOVERY_POLL", 0.001), \
                mock.patch.object(api_module, "LINK_RECOVERY_TIMEOUT", 0.03):
            hwnd = project.plc_reset(run_dir=run_dir)
        self.assertEqual(hwnd, 12, "the RESET click itself still commits")
        receipt = state.read_json(os.path.join(run_dir, "receipt.json"))
        self.assertEqual(receipt["outcome"], "committed")
        self.assertTrue(any("not observed online" in w
                            for w in receipt.get("warnings") or []),
                        receipt.get("warnings"))


class SessionReadErrorClassificationTest(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.path, self.dir = temp_project()
        self.text = fixture_text()
        for name in ENV_KEYS:
            os.environ.pop(name, None)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        shutil.rmtree(self.state_dir, ignore_errors=True)
        shutil.rmtree(self.dir, ignore_errors=True)
        for name in ENV_KEYS:
            os.environ.pop(name, None)

    def test_read_gx_error_is_mapped_and_keeps_session_open_and_host(self):
        gx = GxWorks3(host=_GxErrorHost(self.text, self.path))
        with _Daemon(gx) as daemon:
            opened = session.request({"op": "open", "path": self.path,
                                      "readonly": False})
            sid = opened["session_id"]
            with mock.patch.object(api_module, "LINK_RECOVERY_POLL", 0.001), \
                    mock.patch.object(api_module, "LINK_RECOVERY_TIMEOUT", 0.02):
                with self.assertRaises(Gx3Error) as ctx:
                    session.request({"op": "call", "session_id": sid,
                                     "method": "plc_state", "kwargs": {}})
            err = ctx.exception
            self.assertEqual(err.code, "GX_LINK_DOWN")
            self.assertEqual(err.exit_code, EXIT_FAILURE)
            self.assertEqual(err.details.get("rc"), LINK_DOWN)
            self.assertNotEqual(err.code, "OUTCOME_UNKNOWN")
            self.assertEqual(daemon.sessions[sid]["state"], "open",
                             "a read failure must not mark the session unknown")
            self.assertIsNone(daemon.host_dead_reason,
                              "the host must not be retired by a read error")

    def test_mutating_method_raw_gx_error_stays_outcome_unknown(self):
        class _MutatingProject:
            readonly = False

            def save(self, **kwargs):
                raise GxError("save", 0x01808201, 1, {})

        with _Daemon(None) as daemon:
            daemon.sessions["s-mut"] = {
                "session_id": "s-mut", "project": _MutatingProject(),
                "project_path": self.path,
                "canonical_path": state.canonical_path(self.path),
                "sha256": None, "mode": "copy", "readonly": False,
                "owner": {}, "host_pid": None, "target": "project",
                "started_at": state.now_iso(), "state": "open",
                "target_binding": {"mode": "project",
                                   "path": state.canonical_path(self.path),
                                   "real_plc": False}}
            with self.assertRaises(Gx3Error) as ctx:
                session.request({"op": "call", "session_id": "s-mut",
                                 "method": "save", "kwargs": {}})
            self.assertEqual(ctx.exception.code, "OUTCOME_UNKNOWN")
            self.assertEqual(ctx.exception.exit_code, EXIT_FAILURE)
            self.assertEqual(daemon.sessions["s-mut"]["state"], "unknown")


if __name__ == "__main__":
    unittest.main()
