"""Regression tests for the B1-B5 code-review fixes (session daemon + Host).

B1  daemon ``call`` only invokes whitelisted Project operations; ``close``
    (and other lifecycle/private names) is refused with INVALID_INPUT and the
    session row/lock stay intact.
B2  a write open that comes back read-only from the host (GX3_ATTACH or a
    host-forced readonly project) records ``lock_acquired``/real readonly and
    close_session releases the per-project lock.
B3  a socket timeout (or broken stream) permanently retires the Host: the
    stream/socket are closed, ``host.closed``/``is_dead`` are true, and a
    later call raises immediately without writing anything to the server.
B4  a HostError/HostUnreachable or an unexpected exception from a project
    method marks the session ``unknown`` and surfaces OUTCOME_UNKNOWN (exit 1);
    ValueError/TypeError/INVALID_INPUT stay ordinary errors.
B5  the daemon owns/closes its Host, retires a dead cached Host so the next
    open creates a fresh instance, marks affected sessions unknown and stops
    advertising the dead host_pid in ping/daemon.json.

All tests are offline: stub projects, stub hosts and a slow loopback dummy
server only.  No GX Works3, no Gxw3Host.exe.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import threading
import time
import unittest
from unittest import mock

try:
    from .helpers import fixture_text, make_gx, temp_project, temp_state
    from .fakes.host import FakeHost
except ImportError:  # discovery with -s tests
    from helpers import fixture_text, make_gx, temp_project, temp_state
    from fakes.host import FakeHost

import gxw3ctl.host as host_mod
from gxw3ctl import mcp_server, session, state
from gxw3ctl.api import Project
from gxw3ctl.errors import EXIT_FAILURE, EXIT_REFUSED, EXIT_TIMEOUT, Gx3Error
from gxw3ctl.host import Host, HostError, HostUnreachable


def _row(daemon, session_id, project, path):
    row = {
        "session_id": session_id, "project": project, "project_path": path,
        "canonical_path": state.canonical_path(path), "sha256": None,
        "mode": "copy", "readonly": bool(getattr(project, "readonly", False)),
        "owner": {}, "host_pid": None, "target": "project",
        "started_at": state.now_iso(), "state": "open",
        "target_binding": {"mode": "project",
                           "path": state.canonical_path(path),
                           "real_plc": False},
    }
    daemon.sessions[session_id] = row
    return row


class _Base(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.addCleanup(lambda: os.environ.pop("GX3_ATTACH", None))


# ---------------------------------------------------------------------------
# B1: daemon-callable method whitelist
# ---------------------------------------------------------------------------
class DaemonMethodWhitelistTest(_Base):
    def test_close_is_refused_and_session_stays_open_and_usable(self):
        class _Project:
            path = self.path
            readonly = False

            def __init__(self):
                self.close_calls = 0

            def info(self):
                return {"plc_type": {"name": "FX5U"}}

            def close(self):
                self.close_calls += 1

        project = _Project()
        daemon = session.SessionDaemon()
        row = _row(daemon, "s1", project, self.path)

        with self.assertRaises(Gx3Error) as ctx:
            daemon._handle_call({"session_id": "s1", "method": "close"})
        self.assertEqual(ctx.exception.code, "INVALID_INPUT")
        self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
        self.assertEqual(project.close_calls, 0,
                         "the daemon must never reach Project.close")
        self.assertEqual(row["state"], "open")
        self.assertFalse(row.get("inflight"))
        self.assertIs(daemon.sessions["s1"], row)

        # lifecycle / private / non-method attribute names are refused too
        for name in ("open", "attach", "_call", "__init__", "host", "close"):
            with self.subTest(method=name):
                with self.assertRaises(Gx3Error) as ctx:
                    daemon._handle_call({"session_id": "s1", "method": name})
                self.assertEqual(ctx.exception.code, "INVALID_INPUT")
        self.assertEqual(project.close_calls, 0)
        self.assertEqual(row["state"], "open")

        # a legitimate whitelisted method still runs through the host lock
        data = daemon._handle_call({"session_id": "s1", "method": "info"})
        self.assertTrue(data["ok"])
        self.assertEqual(data["data"], {"plc_type": {"name": "FX5U"}})
        self.assertEqual(row["state"], "open")
        self.assertFalse(row.get("inflight"))
        self.assertIn("s1", daemon.sessions)
        self.assertEqual(project.close_calls, 0)

    def test_whitelist_covers_mcp_tools_and_excludes_lifecycle(self):
        exposed = {method for (_cap, method, _params, _mutating, _readonly)
                   in mcp_server.TOOL_MAP.values()}
        self.assertTrue(exposed <= session.DAEMON_METHODS,
                        sorted(exposed - session.DAEMON_METHODS))
        for name in session.DAEMON_METHODS:
            self.assertFalse(name.startswith("_"), name)
            self.assertNotIn(name, ("close", "open", "attach"), name)
            self.assertTrue(callable(getattr(Project, name, None)), name)


# ---------------------------------------------------------------------------
# B2: per-project lock release when a write open returns a read-only project
# ---------------------------------------------------------------------------
class ReadonlyProjectLockReleaseTest(_Base):
    def _daemon_returning_readonly(self):
        daemon = session.SessionDaemon()
        opened = []

        class _Project:
            def __init__(self, path):
                self.path = path
                self.readonly = True
                self.closed = False

            def info(self):
                return {"plc_type": {"name": "FX5U"}}

            def close(self):
                self.closed = True

        class _Gx:
            def open(self, path, readonly=False):
                project = _Project(path)
                opened.append(project)
                return project

            def close(self):
                pass

        daemon._gx = lambda: _Gx()
        return daemon, opened

    def test_host_forced_readonly_records_lock_and_releases_on_close(self):
        daemon, opened = self._daemon_returning_readonly()
        lock = session._lock_path(self.path)
        pub = daemon.open_session(self.path, readonly=False)
        sid = pub["session_id"]
        self.assertTrue(os.path.isfile(lock),
                        "the write open acquired the per-project lock")
        self.assertTrue(pub["readonly"], "row readonly follows project.readonly")
        self.assertEqual(pub["mode"], "readonly")
        self.assertIs(pub["lock_acquired"], True)
        row = daemon.sessions[sid]
        self.assertTrue(row["readonly"])
        self.assertEqual(row["mode"], "readonly")
        self.assertIs(row["lock_acquired"], True)
        self.assertEqual(row["state"], "open")
        closed = daemon.close_session(sid)
        self.assertEqual(closed["closed"], [sid])
        self.assertFalse(os.path.exists(lock),
                         "close_session must release the lock it acquired even "
                         "when the project came back read-only")
        self.assertTrue(opened[0].closed)

    def test_gx3_attach_write_open_releases_lock_on_close(self):
        os.environ["GX3_ATTACH"] = "1"
        fake = FakeHost(fixture_text(), self.path)
        daemon = session.SessionDaemon()
        daemon.gx = make_gx(fake)
        lock = session._lock_path(self.path)
        pub = daemon.open_session(self.path, readonly=False)
        sid = pub["session_id"]
        self.assertTrue(os.path.isfile(lock))
        self.assertTrue(pub["readonly"])
        self.assertEqual(pub["mode"], "readonly")
        self.assertIs(pub["lock_acquired"], True)
        daemon.close_session(sid)
        self.assertFalse(os.path.exists(lock),
                         "GX3_ATTACH write open must not leak the project lock")

    def test_open_failure_releases_acquired_lock(self):
        daemon = session.SessionDaemon()
        lock = session._lock_path(self.path)

        class _Gx:
            def open(self, path, readonly=False):
                raise HostError("host died during open")

            def close(self):
                pass

        daemon._gx = lambda: _Gx()
        with self.assertRaises(HostError):
            daemon.open_session(self.path, readonly=False)
        self.assertFalse(os.path.exists(lock),
                         "a failing open must release the acquired lock")
        self.assertEqual(daemon.sessions, {})


# ---------------------------------------------------------------------------
# B3: Host timeout retires the transport permanently
# ---------------------------------------------------------------------------
class HostTimeoutRetireTest(unittest.TestCase):
    def setUp(self):
        self._saved_timeout = os.environ.pop("GX3_TIMEOUT", None)
        self.addCleanup(self._restore_timeout)

    def _restore_timeout(self):
        if self._saved_timeout is None:
            os.environ.pop("GX3_TIMEOUT", None)
        else:
            os.environ["GX3_TIMEOUT"] = self._saved_timeout

    def test_timeout_marks_host_dead_and_later_call_writes_nothing(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        received = []
        lock = threading.Lock()
        done = threading.Event()

        def serve():
            try:
                conn, _addr = listener.accept()
            except OSError:
                done.set()
                return
            reader = conn.makefile("rb")
            try:
                while True:
                    line = reader.readline()
                    if not line:
                        break
                    with lock:
                        received.append(json.loads(line.decode("utf-8")))
            except OSError:
                pass
            finally:
                try:
                    reader.close()
                except OSError:
                    pass
                try:
                    conn.close()
                except OSError:
                    pass
                done.set()

        server = threading.Thread(target=serve, daemon=True)
        server.start()
        host = Host(port=port)
        try:
            with self.assertRaises(Gx3Error) as ctx:
                host.call("ping", timeout=0.1)
            self.assertEqual(ctx.exception.code, "HOST_TIMEOUT")
            self.assertEqual(ctx.exception.exit_code, EXIT_TIMEOUT)
            self.assertTrue(host.is_dead)
            self.assertTrue(host.closed)

            # The second call must fail fast with no new request on the wire.
            started = time.time()
            with self.assertRaises(HostError) as ctx2:
                host.call("ping", timeout=0.1)
            self.assertLess(time.time() - started, 0.5,
                            "a dead host must fail immediately")
            self.assertIn("dead", str(ctx2.exception).lower())
            with lock:
                self.assertEqual(len(received), 1,
                                 "the server must see exactly one request")
            time.sleep(0.05)
            with lock:
                self.assertEqual(len(received), 1)
            # close() stays idempotent after the transport was retired
            host.close()
            host.close()
        finally:
            host.close()
            listener.close()
            server.join(2.0)
        self.assertEqual(len(received), 1)

    def test_broken_stream_also_retires_host(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]

        def serve():
            try:
                conn, _addr = listener.accept()
            except OSError:
                return
            # a broken pipe / EOF with no response
            try:
                conn.close()
            except OSError:
                pass

        server = threading.Thread(target=serve, daemon=True)
        server.start()
        host = Host(port=port)
        try:
            with self.assertRaises(HostError):
                host.call("ping", timeout=1.0)
            self.assertTrue(host.is_dead)
            self.assertTrue(host.closed)
            with self.assertRaises(HostError):
                host.call("ping", timeout=1.0)
        finally:
            host.close()
            listener.close()
            server.join(2.0)


# ---------------------------------------------------------------------------
# B4: host death during a project method => unknown outcome, not SESSION_ERROR
# ---------------------------------------------------------------------------
class HostDeathOutcomeUnknownTest(_Base):
    def _daemon_with_project(self, project):
        daemon = session.SessionDaemon()
        row = _row(daemon, "s1", project, self.path)
        return daemon, row

    def test_host_error_and_unreachable_are_outcome_unknown(self):
        for exc_factory, label in (
                (lambda: HostError("host channel closed"), "HostError"),
                (lambda: HostUnreachable("host gone"), "HostUnreachable")):
            with self.subTest(error=label):
                class _Project:
                    path = self.path
                    readonly = False

                    def info(self):
                        raise exc_factory()

                    def close(self):
                        pass

                daemon, row = self._daemon_with_project(_Project())
                with self.assertRaises(Gx3Error) as ctx:
                    daemon._handle_call({"session_id": "s1", "method": "info"})
                err = ctx.exception
                self.assertEqual(err.code, "OUTCOME_UNKNOWN")
                self.assertEqual(err.exit_code, EXIT_FAILURE)
                self.assertEqual(err.stage, "host")
                self.assertEqual(row["state"], "unknown")
                self.assertFalse(row.get("inflight"))
                self.assertEqual(err.details["outcome"], "outcome_unknown")
                self.assertEqual(err.details["leave_state"],
                                 {"modified": "unknown",
                                  "compiled": "unknown"})
                self.assertEqual(err.details["method"], "info")
                self.assertEqual(err.details["session_id"], "s1")
                self.assertTrue(err.details["call_id"])
                self.assertIn(label, str(err))

    def test_unexpected_runtime_error_is_outcome_unknown(self):
        class _Project:
            path = self.path
            readonly = False

            def info(self):
                raise RuntimeError("kaboom")

            def close(self):
                pass

        daemon, row = self._daemon_with_project(_Project())
        with self.assertRaises(Gx3Error) as ctx:
            daemon._handle_call({"session_id": "s1", "method": "info"})
        self.assertEqual(ctx.exception.code, "OUTCOME_UNKNOWN")
        self.assertEqual(ctx.exception.exit_code, EXIT_FAILURE)
        self.assertEqual(row["state"], "unknown")

    def test_value_error_and_gx3_invalid_input_stay_ordinary_errors(self):
        class _Project:
            path = self.path
            readonly = False

            def __init__(self):
                self.fail = "value"

            def flags(self):
                if self.fail == "value":
                    raise ValueError("bad value")
                raise Gx3Error("INVALID_INPUT", "bad input",
                               exit_code=EXIT_REFUSED)

            def close(self):
                pass

        project = _Project()
        daemon, row = self._daemon_with_project(project)
        with self.assertRaises(ValueError):
            daemon._handle_call({"session_id": "s1", "method": "flags"})
        self.assertEqual(row["state"], "open")
        self.assertFalse(row.get("inflight"))
        project.fail = "gx3"
        with self.assertRaises(Gx3Error) as ctx:
            daemon._handle_call({"session_id": "s1", "method": "flags"})
        self.assertEqual(ctx.exception.code, "INVALID_INPUT")
        self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
        self.assertEqual(row["state"], "open")
        self.assertFalse(row.get("inflight"))


# ---------------------------------------------------------------------------
# B5: daemon host lifecycle / dead-host invalidation
# ---------------------------------------------------------------------------
class DaemonHostLifecycleTest(_Base):
    def _exercise_host_failure(self, fail_kind):
        created = []

        class _StubHost:
            def __init__(self, **kwargs):
                self.pid = 5000 + len(created)
                self.close_calls = 0
                self.closed_flag = False
                created.append(self)

            @property
            def closed(self):
                return self.closed_flag

            def check(self, op, allow=(), timeout=None, **fields):
                if op == "open":
                    return {"id": "p1", "readonly": False}
                if op == "close":
                    return {}
                if op == "plc_type":
                    if fail_kind == "host_error":
                        raise HostError("host channel died")
                    raise Gx3Error(
                        "HOST_TIMEOUT", "plc_type timed out", stage="host",
                        exit_code=EXIT_TIMEOUT,
                        details={"op": "plc_type", "outcome_unknown_possible": True})
                raise AssertionError(op)

            def close(self):
                self.close_calls += 1
                self.closed_flag = True

        with mock.patch.object(host_mod, "Host", _StubHost):
            daemon = session.SessionDaemon()
            # make _write_registry persist daemon.json for inspection
            daemon.port = 1
            daemon.token = "tok"
            daemon.started_at = state.now_iso()
            daemon.recovered = {}
            pub = daemon.open_session(self.path, readonly=False)
            sid = pub["session_id"]
            self.assertEqual(len(created), 1)
            self.assertEqual(pub["host_pid"], 5000)
            self.assertEqual(daemon.host_pid, 5000)

            with self.assertRaises(Gx3Error) as ctx:
                daemon._handle_call({"session_id": sid, "method": "plc_type"})
            err = ctx.exception
            if fail_kind == "host_error":
                self.assertEqual(err.code, "OUTCOME_UNKNOWN")
                self.assertEqual(err.exit_code, EXIT_FAILURE)
            else:
                self.assertEqual(err.code, "HOST_TIMEOUT")
                self.assertEqual(err.exit_code, EXIT_TIMEOUT)

            # cached host/GxWorks3 were retired and the old host was closed
            self.assertIsNone(daemon.gx)
            self.assertIsNone(daemon.host)
            self.assertIsNone(daemon.host_pid)
            self.assertTrue(created[0].closed_flag)
            self.assertGreaterEqual(created[0].close_calls, 1)
            # the affected session is unknown; ping/daemon.json no dead pid
            row = daemon.sessions[sid]
            self.assertEqual(row["state"], "unknown")
            self.assertIsNone(row["host_pid"])
            ping = daemon.handle({"op": "ping"})["data"]
            self.assertIsNone(ping["host_pid"])
            listed = daemon.handle({"op": "list"})["data"]
            self.assertIsNone(listed["host_pid"])
            with open(session.daemon_path(), encoding="utf-8") as handle:
                info = json.load(handle)
            self.assertIsNone(info["host_pid"])
            self.assertIsNone(info["sessions"][0]["host_pid"])
            self.assertEqual(info["sessions"][0]["state"], "unknown")
            # per-project lock stays with the still-open (unknown) session
            self.assertTrue(os.path.isfile(session._lock_path(self.path)))
            closed = daemon.close_session(sid)
            self.assertEqual(closed["closed"], [sid])
            self.assertFalse(os.path.exists(session._lock_path(self.path)))

            # next open creates a fresh host instance, not the dead one
            pub2 = daemon.open_session(self.path, readonly=False)
            self.assertEqual(len(created), 2)
            self.assertIsNot(created[0], created[1])
            self.assertEqual(pub2["host_pid"], 5001)
            self.assertEqual(daemon.host_pid, 5001)
            self.assertIs(daemon.host, created[1])
            self.assertFalse(created[1].closed_flag)

            # shutdown closes the daemon-owned host (GxWorks3._owns_host=False)
            daemon._shutdown()
            self.assertTrue(created[1].closed_flag)
            self.assertEqual(daemon.sessions, {})
            self.assertFalse(os.path.exists(session.daemon_path()))

    def test_host_error_retires_host_and_next_open_uses_fresh_host(self):
        self._exercise_host_failure("host_error")

    def test_host_timeout_retires_host_and_next_open_uses_fresh_host(self):
        self._exercise_host_failure("host_timeout")

    def test_shutdown_closes_daemon_owned_host(self):
        created = []

        class _StubHost:
            def __init__(self, **kwargs):
                self.pid = 6000 + len(created)
                self.closed_flag = False
                created.append(self)

            @property
            def closed(self):
                return self.closed_flag

            def check(self, op, allow=(), timeout=None, **fields):
                return {} if op == "close" else {"id": "p1", "readonly": False}

            def close(self):
                self.closed_flag = True

        with mock.patch.object(host_mod, "Host", _StubHost):
            daemon = session.SessionDaemon()
            pub = daemon.open_session(self.path, readonly=False)
            self.assertEqual(len(created), 1)
            self.assertFalse(created[0].closed_flag)
            # GxWorks3(host=host) does not own the host; gx.close() alone is a
            # no-op, but the daemon closes its stored host at shutdown.
            daemon._shutdown()
            self.assertTrue(created[0].closed_flag)
            self.assertEqual(daemon.sessions, {})
            del pub


if __name__ == "__main__":
    unittest.main()
