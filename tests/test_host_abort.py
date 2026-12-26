"""Host.abort (cross-thread retirement) + session retire path (offline)."""
from __future__ import annotations

import unittest

from gxw3ctl import session
from gxw3ctl.host import Host


class _Proc:
    def __init__(self, log):
        self.log = log
        self.exit = None
        self.pid = 1234

    def poll(self):
        return self.exit

    def kill(self):
        self.log.append("kill")
        self.exit = 0

    def wait(self, timeout=None):
        self.log.append("wait")
        return 0


class _Stream:
    def __init__(self, log):
        self.log = log

    def close(self):
        self.log.append("stream_close")


class HostAbortTest(unittest.TestCase):
    def test_abort_kills_own_process_before_closing_the_stream(self):
        log = []
        host = Host.__new__(Host)
        host._dead = False
        host._dead_reason = None
        host._closed = False
        host._external = False
        host._proc = _Proc(log)
        host._stream = _Stream(log)
        host._sock = None
        host._log = None
        host.gx_children = []
        host.abort("stuck")
        self.assertEqual(log[0], "kill",
                         "the process must be terminated before closing the "
                         "buffered stream a worker may still be reading")
        self.assertEqual(log[1], "wait")
        self.assertIn("stream_close", log)
        self.assertTrue(host.closed)
        self.assertTrue(host.is_dead)
        self.assertEqual(host.dead_reason, "stuck")

    def test_retire_host_prefers_abort_over_mark_and_close(self):
        class _H:
            pid = 77

            def __init__(self):
                self.aborted = 0
                self.marked = 0
                self.closed = 0

            def abort(self, reason=None):
                self.aborted += 1

            def mark_dead(self, reason=None):
                self.marked += 1

            def close(self):
                self.closed += 1

        daemon = session.SessionDaemon()
        stub = _H()
        daemon.host = stub
        daemon.host_pid = 77
        daemon.sessions["s1"] = {"session_id": "s1", "state": "open",
                                 "host_pid": 77, "closed": False}
        self.assertTrue(daemon._retire_host("stuck"))
        self.assertEqual(stub.aborted, 1)
        self.assertEqual(stub.marked, 0)
        self.assertEqual(stub.closed, 0)
        self.assertIsNone(daemon.host)
        self.assertIsNone(daemon.host_pid)
        row = daemon.sessions["s1"]
        self.assertEqual(row["state"], "unknown")
        self.assertIsNone(row["host_pid"])


if __name__ == "__main__":
    unittest.main()
