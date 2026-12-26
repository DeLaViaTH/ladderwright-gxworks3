"""Offline tests for host transport liveness (host-only kill detection).

The hidden GX Works3 child can inherit the host's socket, so killing only
Gxw3Host.exe can leave the TCP connection open.  The transport must notice
that the host process itself is gone instead of waiting for the full per-op
timeout.  A real timeout (live process, no reply) still maps to HOST_TIMEOUT.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest

from gxw3ctl.errors import EXIT_TIMEOUT, Gx3Error
from gxw3ctl.host import Host, HostError, _proc_stat_is_zombie


class _HangingServer:
    """Accepts one connection and reads requests without ever replying."""

    def __init__(self):
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.port = self.listener.getsockname()[1]
        self.received = []
        self._conn = None
        self._reader = None
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        try:
            conn, _addr = self.listener.accept()
        except OSError:
            return
        self._conn = conn
        try:
            self._reader = conn.makefile("rb")
            while True:
                line = self._reader.readline()
                if not line:
                    break
                self.received.append(json.loads(line.decode("utf-8")))
        except (OSError, ValueError):
            pass

    def close(self):
        for obj in (self._reader, self._conn, self.listener):
            if obj is not None:
                try:
                    obj.close()
                except OSError:
                    pass


def _sleeping_child():
    """A harmless live subprocess that stands in for a host process."""
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdin=subprocess.DEVNULL)


class _Base(unittest.TestCase):
    def setUp(self):
        self._saved_token = os.environ.pop("GXW3HOST_TOKEN", None)
        self._saved_port = os.environ.pop("GXW3HOST_PORT", None)

    def tearDown(self):
        os.environ.pop("GXW3HOST_TOKEN", None)
        os.environ.pop("GXW3HOST_PORT", None)
        if self._saved_token is not None:
            os.environ["GXW3HOST_TOKEN"] = self._saved_token
        if self._saved_port is not None:
            os.environ["GXW3HOST_PORT"] = self._saved_port


class HostLivenessTest(_Base):
    def test_host_only_kill_is_detected_without_waiting_for_the_timeout(self):
        server = _HangingServer()
        self.addCleanup(server.close)
        proc = _sleeping_child()
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait()))
        host = Host(port=server.port)
        self.addCleanup(host.close)
        host._proc = proc  # this object's host process
        threading.Timer(0.4, proc.kill).start()
        started = time.monotonic()
        with self.assertRaises(HostError) as ctx:
            host.call("ping", timeout=10.0)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 5.0,
                        "a dead host process must not wait for the full timeout")
        self.assertIn("exited", str(ctx.exception))
        self.assertTrue(host.is_dead)
        self.assertEqual([req["op"] for req in server.received], ["ping"])

    def test_adopted_host_death_is_detected(self):
        server = _HangingServer()
        self.addCleanup(server.close)
        proc = _sleeping_child()
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait()))
        host = Host(port=server.port)
        self.addCleanup(host.close)
        host._proc = None
        host._external_pid = proc.pid
        host._adopted = True
        threading.Timer(0.4, proc.kill).start()
        started = time.monotonic()
        with self.assertRaises(HostError) as ctx:
            host.call("ping", timeout=10.0)
        self.assertLess(time.monotonic() - started, 5.0)
        self.assertIn("exited", str(ctx.exception))
        self.assertTrue(host.is_dead)

    def test_real_timeout_still_maps_to_host_timeout(self):
        server = _HangingServer()
        self.addCleanup(server.close)
        host = Host(port=server.port)
        self.addCleanup(host.close)
        started = time.monotonic()
        with self.assertRaises(Gx3Error) as ctx:
            host.call("ping", timeout=0.4)
        elapsed = time.monotonic() - started
        self.assertEqual(ctx.exception.code, "HOST_TIMEOUT")
        self.assertEqual(ctx.exception.exit_code, EXIT_TIMEOUT)
        self.assertGreaterEqual(elapsed, 0.3)
        self.assertLess(elapsed, 4.0)
        self.assertTrue(host.is_dead)

    def test_proc_stat_zombie_states_are_not_running(self):
        self.assertTrue(_proc_stat_is_zombie(
            "1234 (python3) Z 1 2 3 4 5 6 7 8 9 10 11 12 13 14 0 0 0"))
        self.assertTrue(_proc_stat_is_zombie("1234 (weird)name) X 0 0"))
        self.assertFalse(_proc_stat_is_zombie(
            "1234 (python3) S 1 2 3 4 5 6 7 8 9 10 11 12 13 14 0 0 0"))
        self.assertFalse(_proc_stat_is_zombie("not a proc stat line"))
        self.assertFalse(_proc_stat_is_zombie(""))

    def test_posix_zombie_and_live_pid_check(self):
        from unittest import mock
        import gxw3ctl.host as host_module
        with mock.patch.object(host_module.os, "kill") as kill, \
                mock.patch("builtins.open", mock.mock_open(
                    read_data="1234 (python3) Z 1 2 3 4")):
            self.assertFalse(host_module._posix_pid_running(1234))
            kill.assert_called_once_with(1234, 0)
        with mock.patch.object(host_module.os, "kill"), \
                mock.patch("builtins.open", mock.mock_open(
                    read_data="1234 (python3) S 1 2 3 4")):
            self.assertTrue(host_module._posix_pid_running(1234))

    def test_endpoint_reports_pid_port_and_token(self):
        server = _HangingServer()
        self.addCleanup(server.close)
        proc = _sleeping_child()
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait()))
        host = Host(port=server.port)
        self.addCleanup(host.close)
        host.token = "tok"
        self.assertIsNone(host.endpoint, "no pid (external wrapper host): no endpoint")
        host._proc = proc
        self.assertEqual(host.endpoint, {"pid": proc.pid, "port": server.port,
                                         "token": "tok"})


if __name__ == "__main__":
    unittest.main()
