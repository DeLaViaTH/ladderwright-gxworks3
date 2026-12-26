"""Offline tests for orphan host re-attach (daemon restart adoption).

A previous daemon leaves a reconnectable listening host (``--reaccept``) and a
daemon.json with ``host_endpoint`` + per-session ``host_project_id``.  The next
daemon re-attaches that host and its open projects instead of only reporting
them, re-acquires writer locks, and marks sessions that had an in-flight call
``unknown``.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import unittest
from unittest import mock

try:
    from .helpers import temp_project, temp_state
except ImportError:  # discovery with -s tests
    from helpers import temp_project, temp_state

from gxw3ctl import session, state
from gxw3ctl import host as host_mod


class _FakeReacceptHost:
    """Minimal Gxw3Host JSON protocol server accepting reconnections."""

    def __init__(self, token="host-tok"):
        self.token = token
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(4)
        self.listener.settimeout(0.2)
        self.port = self.listener.getsockname()[1]
        self.requests = []
        self.connections = 0
        self._stop = threading.Event()
        self._conns = []
        self._lock = threading.Lock()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while not self._stop.is_set():
            try:
                conn, _addr = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._lock:
                self._conns.append(conn)
                self.connections += 1
            if not self._serve_client(conn):
                break

    def _reply(self, req):
        op = req.get("op")
        if op == "hello":
            if req.get("token") != self.token:
                return {"ok": False, "error": "host authentication required"}, False
            return {"ok": True, "rc": 0, "hr": 0, "data": {"hello": True}}, False
        if op == "shutdown":
            return {"ok": True, "rc": 0, "hr": 0, "data": {"shutdown": True}}, True
        if op == "pous":
            return {"ok": True, "rc": 0, "hr": 0, "data": ["ProgPou"]}, False
        if op == "ping":
            return {"ok": True, "rc": 0, "hr": 0, "data": {"pong": True}}, False
        return {"ok": True, "rc": 0, "hr": 0, "data": {}}, False

    def _serve_client(self, conn):
        shutdown = False
        reader = conn.makefile("rb")
        writer = conn.makefile("wb")
        try:
            while True:
                line = reader.readline()
                if not line:
                    break
                req = json.loads(line.decode("utf-8"))
                self.requests.append(req)
                resp, shutdown = self._reply(req)
                writer.write(json.dumps(resp).encode("utf-8") + b"\n")
                writer.flush()
                if shutdown:
                    break
        except (OSError, ValueError):
            pass
        finally:
            for obj in (reader, writer, conn):
                try:
                    obj.close()
                except OSError:
                    pass
        if shutdown:
            self._stop.set()
            return False
        return True

    def close(self):
        self._stop.set()
        try:
            self.listener.close()
        except OSError:
            pass
        with self._lock:
            for conn in self._conns:
                try:
                    conn.close()
                except OSError:
                    pass
        self.thread.join(2.0)


def _sleeping_child():
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdin=subprocess.DEVNULL)


def _session_row(path, host_project_id="p-old", inflight=None, **extra):
    canonical = state.canonical_path(path)
    row = {
        "session_id": "s-old",
        "project_path": path,
        "canonical_path": canonical,
        "state": "in_flight" if inflight else "open",
        "mode": "copy",
        "readonly": False,
        "started_at": "2026-12-26T00:00:00+07:00",
        "host_pid": 4242,
        "lock_acquired": True,
        "host_project_id": host_project_id,
        "attached": False,
        "sim_owner": False,
        "target": "project",
    }
    if inflight is not None:
        row["inflight"] = inflight
    row.update(extra)
    return row


class ReattachTest(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))
        self.path, self.dir = temp_project(data=b"fake gx3 bytes")
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.server = _FakeReacceptHost()
        self.addCleanup(self.server.close)
        self.proc = _sleeping_child()
        self.addCleanup(lambda: (self.proc.poll() is None and self.proc.kill(),
                                 self.proc.wait()))

    def _write_previous(self, rows, pid=None, endpoint_token="host-tok"):
        daemon_pid = pid if pid is not None else 999999
        info = {
            "schema": session.SCHEMA, "pid": daemon_pid, "port": 1,
            "token": "old-daemon-token", "host_pid": self.proc.pid,
            "host_endpoint": {"pid": self.proc.pid, "port": self.server.port,
                              "token": endpoint_token},
            "recovered": {}, "sessions": rows,
        }
        state.write_json(session.daemon_path(), info)
        return info

    def _orphan_daemon(self):
        daemon = session.SessionDaemon()
        daemon.port = 1
        daemon.token = "new-daemon-token"
        daemon.started_at = state.now_iso()
        daemon.recovered = {}
        return daemon

    def _stop_daemon(self, daemon):
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)
        try:
            daemon._shutdown()
        except Exception:  # noqa: BLE001
            pass

    def test_previous_registry_sanitizes_daemon_and_host_tokens(self):
        self._write_previous([_session_row(self.path)])
        prev = session.SessionDaemon._previous_registry()
        self.assertNotIn("token", prev)
        self.assertNotIn("token", prev["host_endpoint"])
        self.assertEqual(prev["host_endpoint"]["port"], self.server.port)
        raw = session.SessionDaemon._raw_previous_registry()
        self.assertEqual(raw["host_endpoint"]["token"], "host-tok")

    def test_adopts_orphan_host_session_and_lock(self):
        self._write_previous([_session_row(self.path)])
        # a stale writer lock owned by the dead daemon is cleaned first
        state.write_json(session._lock_path(self.path),
                         {"pid": 999999, "session_id": "s-old",
                          "path": state.canonical_path(self.path), "ts": "old"})
        daemon = self._orphan_daemon()
        raw = daemon._raw_previous_registry()
        removed = session.cleanup_stale_locks()
        self.assertEqual(len(removed), 1)
        self.addCleanup(lambda: self._stop_daemon(daemon))
        out = daemon._try_reattach_host(raw)
        self.assertTrue(out["reattached"], out)
        self.assertEqual(out["sessions"], ["s-old"])
        self.assertEqual(out["states"], {"s-old": "open"})
        self.assertEqual(daemon.host_pid, self.proc.pid)
        row = daemon.sessions["s-old"]
        self.assertEqual(row["project"].id, "p-old")
        self.assertIs(row["project"].host, daemon.host)
        self.assertEqual(row["owner"]["created_by"], "gx3d-reattach")
        self.assertIs(row["lock_acquired"], True)
        self.assertTrue(os.path.isfile(session._lock_path(self.path)))
        # the adopted host handle actually serves the reconstructed project
        result = daemon._handle_call({"session_id": "s-old", "method": "pous"})
        self.assertEqual(result["data"], ["ProgPou"])
        self.assertIn({"op": "pous", "id": "p-old"},
                      [{"op": req["op"], "id": req.get("id")}
                       for req in self.server.requests])
        # the registry now carries the host endpoint + project handle id
        daemon._write_registry()
        with open(session.daemon_path(), encoding="utf-8") as handle:
            registry = json.load(handle)
        self.assertEqual(registry["host_endpoint"]["pid"], self.proc.pid)
        self.assertEqual(registry["host_endpoint"]["token"], "host-tok")
        self.assertEqual(registry["sessions"][0]["host_project_id"], "p-old")
        self.assertEqual(registry["sessions"][0]["state"], "open")
        # close releases the lock and closes the adopted project in the host
        closed = daemon.close_session("s-old")
        self.assertEqual(closed, {"closed": ["s-old"]})
        self.assertFalse(os.path.exists(session._lock_path(self.path)))
        self.assertIn({"op": "close", "id": "p-old"}, self.server.requests)

    def test_inflight_session_is_adopted_unknown_and_recovers(self):
        inflight = {"c-1": {"call_id": "c-1", "method": "save",
                            "phase": "running", "timeout_s": 120.0}}
        self._write_previous([_session_row(self.path, inflight=inflight)])
        daemon = self._orphan_daemon()
        self.addCleanup(lambda: self._stop_daemon(daemon))
        raw = daemon._raw_previous_registry()
        removed = session.cleanup_stale_locks()
        self.assertEqual(removed, [])
        out = daemon._try_reattach_host(raw)
        self.assertTrue(out["reattached"], out)
        self.assertEqual(out["states"], {"s-old": "unknown"})
        row = daemon.sessions["s-old"]
        self.assertEqual(row["state"], "unknown")
        self.assertIn("c-1", row["reattached_inflight"])
        self.assertNotIn("inflight", row)
        ping = daemon.handle({"op": "ping"})["data"]
        self.assertEqual(ping["sessions"], 1)
        # a successful call is the documented way back to "open"
        result = daemon._handle_call({"session_id": "s-old", "method": "pous"})
        self.assertTrue(result["ok"])
        self.assertEqual(row["state"], "open")

    def test_reattach_refused_when_host_pid_is_dead(self):
        self._write_previous([_session_row(self.path)], pid=999999)
        raw = self._orphan_daemon()._raw_previous_registry()
        raw["host_endpoint"]["pid"] = 999999
        daemon = self._orphan_daemon()
        out = daemon._try_reattach_host(raw)
        self.assertFalse(out["reattached"])
        self.assertEqual(out["reason"], "orphan host pid is not running")
        self.assertEqual(daemon.sessions, {})
        self.assertEqual(self.server.requests, [])

    def test_reattach_refused_when_project_id_is_missing(self):
        row = _session_row(self.path)
        row["host_project_id"] = None
        self._write_previous([row])

        calls = []

        class _StubHost:
            def __init__(self, **kwargs):
                calls.append(kwargs)

            def close(self):
                calls.append({"closed": True})

        daemon = self._orphan_daemon()
        raw = daemon._raw_previous_registry()
        with mock.patch.object(host_mod, "Host", _StubHost):
            out = daemon._try_reattach_host(raw)
        self.assertFalse(out["reattached"])
        self.assertIn("host_project_id", out["reason"])
        self.assertEqual(out["cleaned"], {"shutdown_sent": True})
        self.assertEqual(daemon.sessions, {})
        self.assertTrue(any(call.get("closed") for call in calls))

    def test_idle_orphan_host_is_closed_not_kept(self):
        self._write_previous([])
        calls = []

        class _StubHost:
            def __init__(self, **kwargs):
                calls.append(kwargs)

            def close(self):
                calls.append({"closed": True})

        daemon = self._orphan_daemon()
        raw = daemon._raw_previous_registry()
        with mock.patch.object(host_mod, "Host", _StubHost):
            out = daemon._try_reattach_host(raw)
        self.assertFalse(out["reattached"])
        self.assertEqual(out["reason"], "no orphan sessions")
        self.assertEqual(out["cleaned"], {"shutdown_sent": True})
        self.assertTrue(calls and any(call.get("closed") for call in calls))

    def test_reattach_rolls_back_when_writer_lock_is_held_by_foreign_process(self):
        self._write_previous([_session_row(self.path)])
        # a foreign live process holds the writer lock
        foreign = _sleeping_child()
        self.addCleanup(lambda: (foreign.poll() is None and foreign.kill(),
                                 foreign.wait()))
        state.write_json(session._lock_path(self.path),
                         {"pid": foreign.pid, "session_id": "other",
                          "path": state.canonical_path(self.path), "ts": "now"})
        daemon = self._orphan_daemon()
        raw = daemon._raw_previous_registry()
        # the stand-in host pid is a sleeping process, so do not wait on it
        with mock.patch.object(host_mod.Host, "_wait_pid_exit",
                               lambda self, pid, timeout: True):
            out = daemon._try_reattach_host(raw)
        self.assertFalse(out["reattached"])
        self.assertIn("PROJECT_LOCKED", out["reason"])
        self.assertEqual(daemon.sessions, {})
        self.assertEqual(daemon.host, None)
        # foreign lock is untouched; the fake host was shut down (rolled back)
        self.assertTrue(os.path.isfile(session._lock_path(self.path)))
        self.assertEqual(self.server._stop.is_set() or self.server.connections >= 1,
                         True)


if __name__ == "__main__":
    unittest.main()
