"""Session daemon FIFO call queue + timeout-retire scope (U-16, M2).

Two behaviours pinned here (offline, stub project/host; no GX Works3 today):

* **FIFO fairness.**  The daemon's global host lock is wrapped in a FIFO ticket
  order: every call registers in ``_call_queue`` on arrival and only the call
  at the head may take ``self.lock``; the head is removed when its worker
  finishes.  A long queue of readers behind one long writer is therefore
  served in arrival order (no RLock-race overtaking / starvation).
* **Queued timeout does not retire the host.**  A call that times out while
  still ``phase == "queued"`` never reached the host: the healthy running call
  ahead of it is untouched, the host stays cached, and only the queued call is
  marked timed-out (later skipped and recorded in ``skipped_calls``).  A call
  that times out while actually RUNNING still retires the host and marks the
  session unknown (the previously documented behaviour).
"""
from __future__ import annotations

import os
import shutil
import threading
import time
import unittest

try:
    from .helpers import temp_project, temp_state
except ImportError:  # discovery with -s tests
    from helpers import temp_project, temp_state

from gxw3ctl import session, state
from gxw3ctl.errors import Gx3Error


class _Project:
    """Stub project: ``save`` blocks on a gate, every executed op appends to
    ``order`` (the payload marker for ``info``)."""

    def __init__(self, path, *, gate=None, started=None):
        self.path = path
        self.readonly = False
        self.closed = False
        self.calls = []
        self.order = []
        self.gate = gate
        self.started = started

    def save(self, **kwargs):
        if self.started is not None:
            self.started.set()
        if self.gate is not None:
            self.gate.wait(15)
        self.order.append("save")
        return {"saved": True}

    def info(self, **kwargs):
        self.order.append("info:%s" % kwargs.get("marker"))
        return {"plc_type": {"name": "FX5U"}, "marker": kwargs.get("marker")}

    def close(self):
        self.closed = True


class _StubHost:
    pid = 4242

    def __init__(self, **kwargs):
        self.closed_flag = False
        self.close_calls = 0
        self.mark_dead_calls = 0

    @property
    def closed(self):
        return self.closed_flag

    @property
    def is_dead(self):
        return self.mark_dead_calls > 0

    def mark_dead(self, reason=None):
        self.mark_dead_calls += 1

    def close(self):
        self.close_calls += 1
        self.closed_flag = True

    def check(self, op, allow=(), timeout=None, **fields):
        return {} if op == "close" else {"id": "p1", "readonly": False}


class _Base(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))

    def _daemon(self, project, *, host=None):
        daemon = session.SessionDaemon()
        if host is not None:
            daemon.host = host
            daemon.host_pid = host.pid
        daemon.sessions["s1"] = {
            "session_id": "s1", "project": project,
            "project_path": self.path,
            "canonical_path": state.canonical_path(self.path),
            "mode": "copy", "readonly": False, "owner": {},
            "host_pid": getattr(host, "pid", 4242), "sha256": None,
            "target": "project", "state": "open", "started_at": state.now_iso(),
            "target_binding": {"mode": "project",
                               "path": state.canonical_path(self.path),
                               "real_plc": False},
        }
        return daemon

    def _start_call(self, daemon, key, results, payload):
        def run():
            try:
                results[key] = daemon._handle_call(payload)
            except Exception as exc:  # noqa: BLE001 - recorded for assertions
                results[key] = exc

        thread = threading.Thread(target=run, name="call-" + str(key), daemon=True)
        thread.start()
        return thread


class FifoQueueTest(_Base):
    def test_queue_is_served_in_arrival_order(self):
        gate = threading.Event()
        started = threading.Event()
        project = _Project(self.path, gate=gate, started=started)
        daemon = self._daemon(project)
        row = daemon.sessions["s1"]
        results = {}

        writer = self._start_call(
            daemon, "save", results,
            {"session_id": "s1", "method": "save", "timeout": 30.0})
        self.assertTrue(started.wait(2))
        order = ["save"]
        threads = [writer]
        # start each queued reader only after the previous one is registered in
        # the per-call inflight map -> arrival order is deterministic.
        for i in range(1, 6):
            marker = str(i)
            thread = self._start_call(
                daemon, "info%s" % marker, results,
                {"session_id": "s1", "method": "info",
                 "kwargs": {"marker": marker}, "timeout": 30.0})
            deadline = time.time() + 3
            while time.time() < deadline:
                with daemon._state_lock:
                    if len(row.get("inflight") or {}) == i + 1:
                        break
                time.sleep(0.005)
            else:
                self.fail("queued call %s never registered" % marker)
            order.append("info:" + marker)
            threads.append(thread)
        # while the writer blocks, no queued reader may have executed yet
        self.assertEqual(project.order, [], "queued calls must wait for the head")
        with daemon._state_lock:
            queued = [c["phase"] for c in row["inflight"].values()]
        self.assertEqual(sorted(queued),
                         sorted(["running"] + ["queued"] * 5))
        gate.set()
        for thread in threads:
            thread.join(10)
            self.assertFalse(thread.is_alive())
        self.assertEqual(project.order, order, "FIFO arrival order must hold")
        for i in range(1, 6):
            self.assertTrue(results["info%s" % i]["ok"])
        self.assertTrue(results["save"]["ok"])
        self.assertEqual(row["state"], "open")
        with daemon._state_lock:
            self.assertEqual(list(daemon._call_queue), [])

    def test_close_while_held_skips_queued_call_in_fifo_queue(self):
        # the existing close-before-dequeue path (daemon.lock held, row closed)
        # must still work with the FIFO queue: the queued worker is at the head
        # but blocks on self.lock, sees row['closed'] after release and skips.
        project = _Project(self.path)
        daemon = self._daemon(project)
        row = daemon.sessions["s1"]
        results = {}
        daemon.lock.acquire()
        try:
            thread = self._start_call(
                daemon, "info", results,
                {"session_id": "s1", "method": "info",
                 "kwargs": {"marker": "after-close"}, "timeout": 30.0})
            deadline = time.time() + 3
            while time.time() < deadline and not row.get("inflight"):
                time.sleep(0.005)
            self.assertEqual(len(row.get("inflight") or {}), 1)
            closed = daemon.close_session("s1")
            self.assertEqual(closed["closed"], ["s1"])
        finally:
            daemon.lock.release()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertIsInstance(results["info"], Gx3Error)
        self.assertEqual(results["info"].code, "SESSION_ERROR")
        self.assertEqual(project.order, [], "no op after close")
        with daemon._state_lock:
            self.assertEqual(list(daemon._call_queue), [])


class TimeoutRetireScopeTest(_Base):
    def test_queued_timeout_does_not_retire_host(self):
        gate = threading.Event()
        started = threading.Event()
        project = _Project(self.path, gate=gate, started=started)
        host = _StubHost()
        daemon = self._daemon(project, host=host)
        row = daemon.sessions["s1"]
        results = {}
        writer = self._start_call(
            daemon, "save", results,
            {"session_id": "s1", "method": "save", "timeout": 30.0})
        self.assertTrue(started.wait(2))
        with self.assertRaises(Gx3Error) as ctx:
            daemon._handle_call({"session_id": "s1", "method": "info",
                                 "timeout": 0.05})
        err = ctx.exception
        self.assertEqual(err.code, "HOST_TIMEOUT")
        self.assertEqual(err.exit_code, session.EXIT_TIMEOUT)
        self.assertEqual(err.details["outcome"], "outcome_unknown")
        # the running call is still healthy: host NOT retired, host_pid kept
        self.assertIs(daemon.host, host)
        self.assertIsNone(daemon.host_dead_reason)
        self.assertEqual(host.close_calls, 0)
        self.assertEqual(host.mark_dead_calls, 0)
        self.assertEqual(row["host_pid"], host.pid)
        self.assertEqual(row["state"], "unknown",
                         "a queued timeout is still unknown for its caller")
        # release the running save: it completes normally and reopens the row
        gate.set()
        writer.join(10)
        self.assertFalse(writer.is_alive())
        self.assertTrue(results["save"]["ok"])
        deadline = time.time() + 5
        while time.time() < deadline and row.get("inflight"):
            time.sleep(0.005)
        self.assertEqual(project.order, ["save"],
                         "the timed-out queued info must never execute")
        self.assertEqual(row["state"], "open")
        self.assertNotIn("inflight", row)
        skips = row.get("skipped_calls") or []
        self.assertEqual([s["method"] for s in skips], ["info"])
        self.assertEqual(skips[0]["reason"], "timeout")
        self.assertIs(daemon.host, host, "the healthy host stays cached")
        self.assertFalse(host.closed_flag)

    def test_running_timeout_retires_host_and_marks_unknown(self):
        gate = threading.Event()
        started = threading.Event()
        project = _Project(self.path, gate=gate, started=started)
        host = _StubHost()
        daemon = self._daemon(project, host=host)
        row = daemon.sessions["s1"]
        with self.assertRaises(Gx3Error) as ctx:
            daemon._handle_call({"session_id": "s1", "method": "save",
                                 "timeout": 0.05})
        self.assertEqual(ctx.exception.code, "HOST_TIMEOUT")
        self.assertTrue(started.wait(2))
        # the RUNNING timed-out call retired the host and marked sessions unknown
        self.assertIsNone(daemon.host)
        self.assertIsNone(daemon.host_pid)
        self.assertTrue(host.closed_flag)
        self.assertGreaterEqual(host.close_calls, 1)
        self.assertEqual(row["state"], "unknown")
        self.assertIsNone(row["host_pid"])
        gate.set()
        deadline = time.time() + 5
        while time.time() < deadline and row.get("inflight"):
            time.sleep(0.01)
        self.assertNotIn("inflight", row)
        # late completion keeps the state unknown; recovery marker recorded
        self.assertEqual(row["state"], "unknown")
        self.assertIn("recovered_after_timeout", row)
        self.assertEqual(row["recovered_after_timeout"]["method"], "save")
        with daemon._state_lock:
            self.assertEqual(list(daemon._call_queue), [])


class ReadDaemonRetryTest(unittest.TestCase):
    def test_transient_registry_read_error_is_retried(self):
        import builtins
        import json
        from unittest import mock

        state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(state_dir, ignore_errors=True))
        path = session.daemon_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        body = json.dumps({"schema": session.SCHEMA, "port": 1234,
                           "pid": os.getpid(), "token": "t", "sessions": []})
        state.write_bytes(path, body.encode("utf-8"))
        real_open = builtins.open
        calls = {"n": 0}

        def flaky(file, *args, **kwargs):
            if os.path.abspath(str(file)) == os.path.abspath(path):
                calls["n"] += 1
                if calls["n"] <= 3:
                    raise PermissionError("sharing violation during replace")
            return real_open(file, *args, **kwargs)

        with mock.patch.object(builtins, "open", side_effect=flaky):
            info = session.read_daemon()
        self.assertIsNotNone(info, "a transient daemon.json read error must retry")
        self.assertEqual(info.get("port"), 1234)
        self.assertGreaterEqual(calls["n"], 4)

    def test_missing_registry_still_returns_none(self):
        state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(state_dir, ignore_errors=True))
        self.assertIsNone(session.read_daemon())


if __name__ == "__main__":
    unittest.main()
