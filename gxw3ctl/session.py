"""Session daemon (U-16, M2): one host + registry + queue + per-project locks.

The daemon (``gx3d``) keeps one ``GxWorks3``/host process alive and serves
JSON-line requests over loopback::

    {"token": "...", "op": "open", "path": "...", "readonly": false}
    {"token": "...", "op": "call", "session_id": "...", "method": "info", "kwargs": {}}
    {"token": "...", "op": "close", "session_id": "..."}
    {"token": "...", "op": "list"}
    {"token": "...", "op": "shutdown"}

All host calls are serialised by one global lock (the host accepts a single
client).  Every session records project path, sha256, mode, owner, host pid,
target, started_at and state.  The registry lives in
``%LOCALAPPDATA%\\gx3host\\sessions\\daemon.json``; per-project single-writer
locks live in ``locks/``.  A crashed daemon leaves a stale registry entry and
stale locks which the next start cleans up.
"""
from __future__ import annotations

import collections
import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid

from . import state
from .errors import EXIT_FAILURE, EXIT_REFUSED, EXIT_TIMEOUT, Gx3Error, error_for_gx
from .host import GxError, HostError, HostUnreachable

SCHEMA = "gx3.session/1"
IDLE_DEFAULT = 900.0
OP_TIMEOUT_DEFAULT = 120.0
OP_TIMEOUT_LONG = 300.0
LONG_METHODS = frozenset({
    "build", "rebuild", "import_xml", "apply_xml", "write_st", "write_ladder",
    "edit_ladder", "add_st_pou", "add_ladder_pou", "apply_model", "apply_comments",
    "download", "upload", "upload_project", "save_as", "import_plc_format",
})
# Explicit whitelist of Project methods the daemon may invoke via ``call``.
# It mirrors the MCP tool -> method table (gxw3ctl.mcp_server.TOOL_MAP: info,
# export_xml, validate, read_ladder, read_st, apply_xml, write_st, write_ladder,
# add_st_pou, add_ladder_pou, apply_model, apply_comments, save, read_devices,
# write_devices, sim_start, sim_stop, plc_run, plc_stop, plc_reset, download)
# plus the remaining public Project operations legitimate CLI/session clients
# use.  Lifecycle methods (open/attach/close) and private helpers are never
# callable: a ``call`` must not close the host project behind an open session
# row (which would leave the row open and the per-project lock held).
DAEMON_METHODS = frozenset({
    "add_ladder_pou", "add_st_pou", "add_st_pou_with_caller",
    "apply_comments", "apply_model", "apply_xml", "build",
    "change_plc_type", "comments", "delete_object", "download",
    "download_files", "edit_ladder", "error_message",
    "export_object_xml", "export_plc_format", "export_snapshot",
    "export_xml", "export_xml_text", "flags", "global_labels", "hardware",
    "import_plc_format", "import_xml", "info", "is_compiled", "is_modified",
    "is_online", "is_simulating", "logon", "monitor_all", "monitor_pou",
    "monitor_read", "online_close", "online_open", "plc_files", "plc_mode",
    "plc_reset", "plc_run", "plc_run_status", "plc_state", "plc_stop",
    "plc_type", "pous", "read_devices", "read_ladder", "read_st",
    "read_typed", "rebuild", "rename_object", "save", "save_as", "sdts",
    "set_run_status", "set_status_mode", "sim_buttons", "sim_start",
    "sim_stop", "status", "stimulate", "upload", "upload_project",
    "validate", "verify", "write_devices", "write_ladder", "write_st",
})
# methods whose ``path`` kwarg is a target, not a payload/read source
TARGET_PATH_METHODS = frozenset({"save_as"})
# Read-only Project methods (no file mutation): a raw GxError from one of them
# is a plain host error, not an unknown outcome -- it must not mark the session
# ``unknown`` or retire the host (G36: a RESET click drops the link for ~1 s, a
# read in that window returns rc=0x01808201 while the project is untouched).
READ_ONLY_METHODS = frozenset({
    "comments", "download_files", "error_message", "export_object_xml",
    "export_plc_format", "export_snapshot", "export_xml", "export_xml_text",
    "flags", "global_labels", "hardware", "info", "is_compiled",
    "is_modified", "is_online", "is_simulating", "monitor_read", "plc_files",
    "plc_mode", "plc_run_status", "plc_state", "plc_type", "pous",
    "read_devices", "read_ladder", "read_st", "read_typed", "sdts",
    "sim_buttons", "status", "validate", "verify",
})
# ops that answer without the host lock so health stays visible during a hung op
UNLOCKED_OPS = frozenset({"ping", "list", "shutdown"})
REAL_TARGETS = frozenset({"real", "real_plc"})


def method_timeout(method):
    """Per-op timeout: 300 s for build/import/save-as style ops, else 120 s."""
    return OP_TIMEOUT_LONG if (method or "") in LONG_METHODS else OP_TIMEOUT_DEFAULT


def sessions_dir():
    return os.path.join(state._ensure(os.path.join(state.state_dir(), "sessions")), "")


def daemon_path():
    return os.path.join(state.state_dir(), "sessions", "daemon.json")


def locks_dir():
    return state._ensure(os.path.join(state.state_dir(), "locks"))


def _pid_alive(pid):
    """True only for a live process (GetExitCodeProcess == STILL_ACTIVE).

    OpenProcess alone keeps returning a valid handle for a terminated process
    whose handle is still held by a parent, so liveness must check the exit
    code; otherwise a dead daemon could be treated as running.
    """
    if not pid:
        return False
    try:
        if os.name == "nt":
            import ctypes
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                return False
            try:
                code = ctypes.c_ulong(0)
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                return code.value == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False
    except Exception:  # noqa: BLE001
        return False


def read_daemon():
    path = daemon_path()
    # The daemon rewrites daemon.json on every state change (atomic replace).
    # On Windows a reader can transiently see a sharing violation or an empty
    # read while the replace is in flight; a single read must not turn that
    # into a spurious HOST_UNAVAILABLE ("no session daemon is running").
    info = None
    for attempt in range(12):
        if not os.path.isfile(path):
            if attempt == 11:
                return None
            time.sleep(0.01)
            continue
        try:
            with open(path, encoding="utf-8") as handle:
                candidate = json.load(handle)
        except (OSError, ValueError):
            if attempt == 11:
                return None
            time.sleep(0.01)
            continue
        if isinstance(candidate, dict) and _pid_alive(candidate.get("pid")):
            info = candidate
            break
        time.sleep(0.01)
    return info


def _lock_path(path):
    import hashlib
    key = hashlib.sha256(state.canonical_path(path).encode("utf-8")).hexdigest()[:16]
    return os.path.join(locks_dir(), key + ".lock")


def acquire_lock(path, session_id=None):
    lock = _lock_path(path)
    if os.path.isfile(lock):
        try:
            with open(lock, encoding="utf-8") as handle:
                info = json.load(handle)
        except (OSError, ValueError):
            info = {}
        if _pid_alive(info.get("pid")) and info.get("pid") != os.getpid():
            raise Gx3Error("PROJECT_LOCKED",
                           "project already opened by session %s (pid %s)"
                           % (info.get("session_id"), info.get("pid")),
                           stage="session", exit_code=EXIT_REFUSED,
                           details={"lock": lock, "holder": info})
    state.write_json(lock, {"pid": os.getpid(), "session_id": session_id,
                            "path": state.canonical_path(path), "ts": state.now_iso()})
    return lock


def release_lock(path):
    lock = _lock_path(path)
    try:
        os.remove(lock)
    except OSError:
        pass


def cleanup_stale_locks():
    removed = []
    directory = locks_dir()
    for name in os.listdir(directory):
        if not name.endswith(".lock"):
            continue
        full = os.path.join(directory, name)
        try:
            with open(full, encoding="utf-8") as handle:
                info = json.load(handle)
        except (OSError, ValueError):
            info = {}
        if not _pid_alive(info.get("pid")):
            try:
                os.remove(full)
                removed.append(full)
            except OSError:
                pass
    return removed


# ---------------------------------------------------------------------------
# Daemon
# ---------------------------------------------------------------------------
class SessionDaemon:
    def __init__(self, idle_timeout=IDLE_DEFAULT, host_exe=None):
        from .api import GxWorks3
        self.idle_timeout = float(idle_timeout)
        self.host_exe = host_exe
        self.token = None
        self.sessions = {}
        self.lock = threading.RLock()
        self._registry_lock = threading.Lock()
        # Guards the per-session state machine and the per-call ``inflight``
        # map.  Held only for brief bookkeeping (never while a host op runs).
        self._state_lock = threading.RLock()
        # FIFO ticket order of queued/running calls (call_id at the head is the
        # only worker allowed to take ``self.lock``).  A plain RLock acquisition
        # is not FIFO: under heavy contention a long queue could starve a writer.
        # The queue is protected by ``_call_queue_cond`` (bound to
        # ``_state_lock``); the head is removed when its worker finishes.
        self._call_queue = collections.deque()
        self._call_queue_cond = threading.Condition(self._state_lock)
        # Monotonic execution order of calls that actually reached the host
        # (assigned under _state_lock when a worker becomes the running call).
        self._exec_seq = 0
        self.last_activity = time.time()
        self.gx = None
        # The Host/GxWorks3 this daemon created (GxWorks3(host=host) does not
        # own the host, so the daemon records and closes it itself).
        self.host = None
        self.host_dead_reason = None
        self.server = None
        self.port = None
        self._running = True
        self.host_pid = None
        # {"pid", "port", "token"} of the reconnectable listening host owned by
        # this daemon; persisted in daemon.json so a restarted daemon can
        # re-attach the still-open host after an abrupt daemon death.
        self.host_endpoint = None
        self.started_at = None
        self.recovered = None

    # -- registry -----------------------------------------------------------
    def _cached_host_is_dead(self):
        hosts = []
        if self.host is not None:
            hosts.append(self.host)
        if self.gx is not None:
            cached = getattr(self.gx, "host", None)
            if cached is not None and cached is not self.host:
                hosts.append(cached)
        for host in hosts:
            try:
                if getattr(host, "is_dead", False) or getattr(host, "closed", False):
                    return True
            except Exception:  # noqa: BLE001 - defensive probe
                continue
        return False

    def _retire_host(self, reason):
        """Mark the cached host dead and drop the cached GxWorks3.

        Called when a call discovered host death/timeout: every live session
        that used this host becomes ``unknown`` (its project handle belongs to
        the retired host), the dead host_pid is no longer advertised by
        ping/daemon.json, and the next ``_gx()`` creates a fresh Host.  The old
        host is closed so its process and GX Works3 children are reaped.
        """
        old_gx = self.gx
        old_host = self.host
        host = old_host if old_host is not None else getattr(old_gx, "host", None)
        if old_gx is None and host is None:
            return False
        self.gx = None
        self.host = None
        self.host_pid = None
        self.host_endpoint = None
        self.host_dead_reason = str(reason) if reason else "host failed"
        with self._state_lock:
            for row in self.sessions.values():
                if row.get("closed"):
                    continue
                row["state"] = "unknown"
                row["host_pid"] = None
        aborted = False
        abort = getattr(host, "abort", None)
        if callable(abort):
            try:
                # Real Host: kill this daemon's process FIRST so its socket
                # closes and a worker blocked in readline() wakes; closing the
                # buffered stream from this thread first would deadlock on the
                # reader's buffer lock when the host truly never returns.
                abort(self.host_dead_reason)
                aborted = True
            except Exception:  # noqa: BLE001 - fall through to the best-effort path
                pass
        if not aborted:
            try:
                mark = getattr(host, "mark_dead", None)
                if callable(mark):
                    mark(self.host_dead_reason)
            except Exception:  # noqa: BLE001 - best effort
                pass
        try:
            if old_gx is not None:
                old_gx.close()
        except Exception:  # noqa: BLE001 - always close the old host
            pass
        if not aborted:
            try:
                close = getattr(host, "close", None)
                if callable(close):
                    close()
            except Exception:  # noqa: BLE001 - best effort
                pass
        self._write_registry()
        return True

    def _gx(self):
        if self.gx is not None and self._cached_host_is_dead():
            self._retire_host("cached host is dead")
        if self.gx is None:
            from .api import GxWorks3
            kwargs = {}
            if self.host_exe:
                kwargs["exe"] = self.host_exe
            # The daemon's own host listens on a loopback port and accepts a
            # fresh authenticated client after its current client disconnects
            # (--reaccept).  The endpoint is recorded in daemon.json so the next
            # daemon can re-attach the host and its open projects after an
            # abrupt daemon death.
            portfile = os.path.join(sessions_dir(), "host_%d.port" % os.getpid())
            from .host import Host
            host = Host(serve=True, portfile=portfile, **kwargs)
            self.host = host
            self.gx = GxWorks3(host=host)
            self.host_pid = host.pid
            self.host_endpoint = getattr(host, "endpoint", None)
            self.host_dead_reason = None
        return self.gx

    def _public_sessions(self):
        rows = []
        for sid, row in self.sessions.items():
            item = {k: v for k, v in row.items()
                    if k not in ("project", "token", "host")}
            if isinstance(item.get("inflight"), dict):
                item["inflight"] = {cid: dict(call) for cid, call
                                    in item["inflight"].items()}
            if isinstance(item.get("skipped_calls"), list):
                item["skipped_calls"] = [dict(rec)
                                         for rec in item["skipped_calls"]]
            rows.append(item)
        return rows

    def _registry_sessions(self):
        """Small registry copy of the open sessions (no project objects).

        Includes the per-call ``inflight`` map (call_id -> call) so a crashed
        daemon leaves the queued/running calls visible in daemon.json too.
        """
        rows = []
        for sid, row in list(self.sessions.items()):
            project = row.get("project")
            item = {"session_id": sid,
                    "project_path": row.get("project_path"),
                    "canonical_path": row.get("canonical_path"),
                    "state": row.get("state"),
                    "mode": row.get("mode"),
                    "readonly": row.get("readonly"),
                    "started_at": row.get("started_at"),
                    "host_pid": row.get("host_pid"),
                    "lock_acquired": row.get("lock_acquired"),
                    # The host's project-handle id is what a restarted daemon
                    # needs to re-attach this open project in the live host.
                    "host_project_id": getattr(project, "id", None),
                    "attached": bool(getattr(project, "attached", False)),
                    "sim_owner": bool(getattr(project, "_sim_owner", False)),
                    "target": row.get("target")}
            inflight = row.get("inflight")
            if isinstance(inflight, dict) and inflight:
                item["inflight"] = {cid: dict(call)
                                    for cid, call in inflight.items()}
            rows.append(item)
        return rows

    def _write_registry(self):
        """Refresh daemon.json (sessions included) while serving.

        A daemon killed with sessions open must leave enough in daemon.json for
        the next start to report those sessions as orphans; without this the
        registry only had the port/token snapshot from serve start.
        """
        if not self.port:
            return
        with self._state_lock:
            sessions = self._registry_sessions()
        with self._registry_lock:
            info = {"schema": SCHEMA, "port": self.port, "pid": os.getpid(),
                    "token": self.token, "started_at": self.started_at,
                    "idle_timeout": self.idle_timeout, "host_pid": self.host_pid,
                    "host_endpoint": self.host_endpoint,
                    "recovered": self.recovered,
                    "sessions": sessions}
            try:
                state.write_json(daemon_path(), info)
            except OSError:
                pass

    def open_session(self, path, readonly=False, session_id=None):
        """Open (or attach to) a session for ``path``.

        * Explicit re-attach: carrying ``session_id`` returns that same session
          without touching the lock (idempotent re-open path).
        * Read-only open: attaches to the live session for the canonical path
          when there is one (write or read-only).
        * Write open: a project that already has a live WRITE session in this
          daemon is refused with ``PROJECT_LOCKED`` (the second writer must
          close the session first or re-attach by ``session_id``).  Otherwise
          the per-project lock is acquired; a live foreign holder still raises
          ``PROJECT_LOCKED`` from ``acquire_lock``.
        """
        if not path and not session_id:
            raise Gx3Error("INVALID_INPUT", "open needs a path")
        canonical = state.canonical_path(path) if path else None
        if session_id:
            with self._state_lock:
                row = self.sessions.get(session_id)
            if row is None:
                raise Gx3Error("NOT_FOUND", "unknown session: %s" % session_id)
            if canonical is not None and row["canonical_path"] != canonical:
                raise Gx3Error(
                    "SESSION_TARGET_MISMATCH",
                    "session %s is bound to a different project" % session_id,
                    stage="session", exit_code=EXIT_REFUSED,
                    details={"session_target": {
                                 "mode": row.get("target", "project"),
                                 "path": row["canonical_path"],
                                 "real_plc": False},
                             "requested": {"path": canonical}})
            return self._public_session(session_id)
        with self._state_lock:
            write_row = None
            any_row = None
            for row in self.sessions.values():
                if row["canonical_path"] != canonical:
                    continue
                if any_row is None:
                    any_row = row
                # A row that actually acquired the per-project lock is a writer
                # even when the host forced the project read-only (GX3_ATTACH):
                # a second writer must still be refused rather than reusing the
                # lock file of this daemon.
                if not row.get("readonly") or row.get("lock_acquired"):
                    write_row = row
                    break
        if readonly and any_row is not None:
            # prefer the live write session when a read-only one also exists
            return self._public_session(
                (write_row or any_row)["session_id"])
        lock_acquired = False
        if not readonly:
            if write_row is not None:
                raise Gx3Error(
                    "PROJECT_LOCKED",
                    "project already has a live write session %s in this daemon; "
                    "close it or re-attach with its session_id"
                    % write_row["session_id"],
                    stage="session", exit_code=EXIT_REFUSED,
                    details={
                        "holder": {"session_id": write_row["session_id"],
                                   "pid": os.getpid(),
                                   "mode": write_row.get("mode"),
                                   "readonly": bool(write_row.get("readonly")),
                                   "started_at": write_row.get("started_at"),
                                   "path": canonical},
                        "lock": _lock_path(path),
                        "remediation": "project_close first or reuse the "
                                       "existing session_id (pass session_id on "
                                       "open to re-attach)",
                    })
            acquire_lock(path, None)
            lock_acquired = True
        try:
            session_id = "s-" + uuid.uuid4().hex[:12]
            gx = self._gx()
            project = gx.open(path, readonly=bool(readonly))
            # GX3_ATTACH / a host-forced readonly project can come back
            # read-only from a write open: the row must record the project's
            # real readonly state, while lock_acquired records the lock so
            # close_session releases it regardless of project.readonly.
            actual_readonly = bool(readonly or getattr(project, "readonly", False))
            target_mode = ("simulator" if getattr(project, "_sim_owner", False)
                           else "project")
            row = {
                "session_id": session_id,
                "project_path": os.path.abspath(path),
                "canonical_path": canonical,
                "sha256": state.sha256_file(path) if os.path.isfile(path) else None,
                "mode": "readonly" if actual_readonly else "copy",
                "owner": {"host_pid": self.host_pid, "daemon_pid": os.getpid(),
                          "created_by": "gx3d"},
                "host_pid": self.host_pid,
                "target": target_mode,
                "target_binding": {"mode": target_mode, "path": canonical,
                                   "real_plc": False},
                "started_at": state.now_iso(),
                "state": "open",
                "readonly": actual_readonly,
                "lock_acquired": lock_acquired,
                "project": project,
            }
            with self._state_lock:
                self.sessions[session_id] = row
            self._write_registry()
            return self._public_session(session_id)
        except Exception as exc:
            if lock_acquired:
                release_lock(path)
            if isinstance(exc, (HostError, HostUnreachable)):
                self._retire_host("host failed during open")
            raise

    def _public_session(self, session_id):
        with self._state_lock:
            row = self.sessions.get(session_id)
            if row is None:
                raise Gx3Error("NOT_FOUND", "unknown session: %s" % session_id)
            item = {k: v for k, v in row.items() if k not in ("project",)}
            if isinstance(item.get("inflight"), dict):
                item["inflight"] = {cid: dict(call) for cid, call
                                    in item["inflight"].items()}
            if isinstance(item.get("skipped_calls"), list):
                item["skipped_calls"] = [dict(rec)
                                         for rec in item["skipped_calls"]]
        return item

    def close_session(self, session_id=None, all_sessions=False):
        """Close sessions; a call still queued behind the lock never runs.

        The row is marked ``closed`` (state ``closed``) under ``_state_lock``
        BEFORE the project is closed / the per-project lock is released, while
        the daemon's global lock is held.  A worker that dequeues a queued call
        after that sees ``row["closed"]``, pops its inflight entry, records the
        skip in ``row["skipped_calls"]`` and answers the caller with
        ``SESSION_ERROR`` (exit 1, details ``reason=session_closed``,
        ``executed=False``) without touching the project.  A call that is
        already running keeps its normal wait/timeout semantics: close waits
        for the global lock (i.e. for the running op), and the caller still
        gets its result or ``HOST_TIMEOUT``.
        """
        with self.lock:
            with self._state_lock:
                if all_sessions:
                    ids = list(self.sessions)
                else:
                    if session_id not in self.sessions:
                        raise Gx3Error("NOT_FOUND", "unknown session: %s" % session_id)
                    ids = [session_id]
                rows = []
                for sid in ids:
                    row = self.sessions.pop(sid)
                    row["state"] = "closed"
                    row["closed"] = True
                    row["closed_at"] = state.now_iso()
                    rows.append((sid, row))
            closed = []
            for sid, row in rows:
                project = row.get("project")
                try:
                    # Release exactly the lock this session acquired.  Rows
                    # created before lock_acquired existed keep the old
                    # readonly-based rule as a fallback.
                    if "lock_acquired" in row:
                        may_release = bool(row.get("lock_acquired"))
                    else:
                        may_release = (project is not None
                                       and not getattr(project, "readonly", False))
                    if may_release:
                        release_lock(row["project_path"])
                    if project is not None:
                        project.close()
                except Exception:  # noqa: BLE001 - always drop the session
                    pass
                closed.append(sid)
            self._write_registry()
            return {"closed": closed}

    def handle(self, req):
        op = req.get("op")
        if op == "ping":
            with self._state_lock:
                sessions = len(self.sessions)
                inflight = []
                for row in self.sessions.values():
                    calls = row.get("inflight")
                    if isinstance(calls, dict) and calls:
                        inflight.append({
                            "session_id": row["session_id"],
                            "state": row.get("state"),
                            "inflight": {cid: dict(call)
                                         for cid, call in calls.items()}})
            return {"ok": True, "data": {"pong": True, "pid": os.getpid(),
                                         "sessions": sessions,
                                         "host_pid": self.host_pid,
                                         "idle_timeout": self.idle_timeout,
                                         "inflight": inflight}}
        if op == "list":
            with self._state_lock:
                sessions = self._public_sessions()
                host_pid = self.host_pid
            return {"ok": True, "data": {"sessions": sessions,
                                         "host_pid": host_pid}}
        if op == "open":
            with self.lock:
                data = self.open_session(req.get("path"), bool(req.get("readonly")),
                                         session_id=req.get("session_id"))
            return {"ok": True, "data": data}
        if op == "close":
            with self.lock:
                data = self.close_session(req.get("session_id"), bool(req.get("all")))
            return {"ok": True, "data": data}
        if op == "shutdown":
            return {"ok": True, "data": {"shutdown": True}}
        raise Gx3Error("UNKNOWN_COMMAND", "unknown daemon op: %r" % (op,))

    def _serve_client(self, conn):
        response = None
        try:
            conn.settimeout(3600)
            data = b""
            while not data.endswith(b"\n"):
                chunk = conn.recv(65536)
                if not chunk:
                    break
                data += chunk
                if len(data) > 16 * 1024 * 1024:
                    break
            if not data.strip():
                return None
            req = json.loads(data.decode("utf-8"))
            if req.get("token") != self.token:
                refused = Gx3Error("POLICY_REFUSED", "bad session token")
                response = {"ok": False, "error": dict(refused.to_dict(),
                                                       exit_code=refused.exit_code)}
            else:
                op = req.get("op")
                if op == "call":
                    response = self._handle_call(req)
                elif op in UNLOCKED_OPS:
                    response = self.handle(req)
                else:
                    with self.lock:
                        response = self.handle(req)
        except Gx3Error as exc:
            response = {"ok": False, "error": dict(exc.to_dict(),
                                                   exit_code=exc.exit_code,
                                                   receipt=getattr(exc, "receipt", None),
                                                   run_id=getattr(exc, "run_id", None))}
        except Exception as exc:  # noqa: BLE001
            # Non-Gx3Error failures map to the documented internal daemon error
            # (errors.INTERNAL["SESSION_ERROR"], exit 1).  The response carries
            # its exit_code (t48) so the client returns the documented exit
            # code instead of falling back to EXIT_REFUSED.
            internal = Gx3Error("SESSION_ERROR", str(exc))
            response = {"ok": False, "error": dict(internal.to_dict(),
                                                   exit_code=internal.exit_code)}
        finally:
            if response is not None:
                try:
                    conn.sendall(json.dumps(response, ensure_ascii=False,
                                            default=str).encode("utf-8") + b"\n")
                except Exception:  # noqa: BLE001
                    pass
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
        return response

    # -- call state machine -------------------------------------------------
    # ``row["state"]``: "open" (idle and known), "in_flight" (a call is
    # running/queued and the state was known), "unknown" (a call timed out or
    # ended OUTCOME_UNKNOWN/HOST_TIMEOUT and no successful call has completed
    # since), "closed" (close_session marked the row closed; it is no longer in
    # ``self.sessions`` and queued calls cannot run).  Only a successful call
    # moves a session back to "open" (or to "in_flight" if another call is
    # still active).  A late completion of a timed-out RUNNING call records
    # ``recovered_after_timeout`` {method, at, error, call_id} but leaves the
    # state untouched: the caller got exit 124 and must re-read before
    # mutating.  ``recovered_after_timeout`` is reserved for that late
    # completion (written by the worker's late-completion path, or by the
    # caller's boundary branch only when the entry actually reached phase
    # "running") and is never set or overwritten by a queued/skipped call
    # (t42).  Calls that
    # were NOT executed are appended to ``row["skipped_calls"]`` as
    # {method, at, error: None, call_id, skipped: True, reason, note}
    # (reason "timeout": still queued when its caller timed out; "closed": the
    # session was closed; "gone": no longer tracked when the worker dequeued).
    # ``row["inflight"]`` is a call_id-keyed dict of every active call (phase
    # "queued" while waiting for the global host lock, "running" while
    # executing) so ping/list/registry show all of them, not just the last one
    # written.
    def _inflight_entry(self, row, call_id):
        inflight = row.get("inflight")
        if isinstance(inflight, dict):
            return inflight.get(call_id)
        return None

    def _pop_inflight(self, row, call_id):
        inflight = row.get("inflight")
        if not isinstance(inflight, dict):
            return None
        entry = inflight.pop(call_id, None)
        if not inflight:
            row.pop("inflight", None)
        return entry

    def _record_recovery(self, row, entry, *, error=None):
        """Record the late completion of a timed-out RUNNING call (R1).

        This is the only record in ``recovered_after_timeout``:
        {method, at, error, call_id}.  It is kept for the audit trail and is
        never overwritten by a skipped queued call -- those go to
        ``row["skipped_calls"]`` via ``_record_skip``.
        """
        row["recovered_after_timeout"] = {
            "method": entry.get("method"), "at": state.now_iso(),
            "error": (type(error).__name__ if error is not None else None),
            "call_id": entry.get("call_id")}

    @staticmethod
    def _unknown_outcome_error(exc, method, session_id, call_id):
        """Wrap a host failure that has no structured code as OUTCOME_UNKNOWN.

        A HostError/HostUnreachable (or an unexpected exception raised by a
        project method) means the call may or may not have reached the host,
        so the outcome is unknown.  The envelope carries the same
        outcome_unknown/leave_state block as the daemon's HOST_TIMEOUT answer;
        the code is OUTCOME_UNKNOWN (exit 1).
        """
        return Gx3Error(
            "OUTCOME_UNKNOWN",
            "host call %s failed: %s: %s" % (method, type(exc).__name__, exc),
            stage="host", exit_code=EXIT_FAILURE,
            details={"outcome": "outcome_unknown",
                     "leave_state": {"modified": "unknown", "compiled": "unknown"},
                     "method": method, "session_id": session_id,
                     "call_id": call_id, "session_state": "unknown",
                     "error_type": type(exc).__name__,
                     "remediation": "do not retry blindly; re-read the file, compare "
                                    "its sha256 with the last known value and inspect "
                                    "the run receipt before another mutation"})

    _SKIP_NOTES = {
        "timeout": ("the call was still queued when its caller timed out; "
                    "it was not executed"),
        "closed": ("the session was closed while the call was queued; "
                   "it was not executed"),
        "gone": ("the call was no longer tracked when its worker dequeued it; "
                 "it was not executed"),
    }

    def _record_skip(self, row, entry, reason):
        """Record a call that was NOT executed in ``row["skipped_calls"]`` (R1/R2).

        Never touches ``recovered_after_timeout``: the late completion of a
        timed-out running call must survive a queued call's skip.
        """
        record = {"method": entry.get("method"), "at": state.now_iso(),
                  "error": None, "call_id": entry.get("call_id"),
                  "skipped": True, "reason": reason,
                  "note": self._SKIP_NOTES.get(reason, "the call was not executed")}
        row.setdefault("skipped_calls", []).append(record)
        return record

    @staticmethod
    def _settle_after_completion(row, *, success):
        """Move the state after a call completed; caller holds _state_lock.

        A successful call is the only way out of "unknown" (to "open", or to
        "in_flight" while another non-timed-out call is still active).  An
        ordinary error returns to the pre-call state, but never clears
        "unknown".  Timed-out entries (outcome unknown) do not count as active.
        """
        active = any(not call.get("timed_out")
                     for call in (row.get("inflight") or {}).values())
        if success:
            row["state"] = "in_flight" if active else "open"
        elif row.get("state") != "unknown":
            row["state"] = "in_flight" if active else "open"

    def _run_call(self, row, project, method, kwargs, entry, box, done):
        call_id = entry["call_id"]
        try:
            # FIFO ticket order: the call_id at the head of ``_call_queue`` is
            # the only worker allowed to take the global host lock.  The
            # queue includes the running call until its worker finishes, so a
            # later call can never overtake it by winning an unfair RLock race.
            with self._call_queue_cond:
                while self._call_queue and self._call_queue[0] != call_id:
                    self._call_queue_cond.wait(0.25)
            with self.lock:
                with self._state_lock:
                    current = self._inflight_entry(row, call_id)
                    skip_reason = None
                    if current is None:
                        skip_reason = "gone"
                    elif row.get("closed"):
                        skip_reason = "closed"
                    elif current.get("timed_out"):
                        skip_reason = "timeout"
                    if skip_reason is not None:
                        if current is not None:
                            self._pop_inflight(row, call_id)
                        self._record_skip(row, current if current is not None else entry,
                                          skip_reason)
                        if skip_reason in ("closed", "gone"):
                            box["error"] = Gx3Error(
                                "SESSION_ERROR",
                                "session %s is closed or the call %s is no longer "
                                "tracked; the call was not executed"
                                % (row.get("session_id"), method),
                                stage="session", exit_code=EXIT_FAILURE,
                                details={"session_id": row.get("session_id"),
                                         "method": method, "call_id": call_id,
                                         "reason": "session_closed"
                                         if skip_reason == "closed" else "not_tracked",
                                         "executed": False})
                    else:
                        current["phase"] = "running"
                        current["running_at"] = state.now_iso()
                        self._exec_seq += 1
                        current["exec_order"] = self._exec_seq
                    self._write_registry()
                if skip_reason is not None:
                    return
                try:
                    box["result"] = getattr(project, method)(**kwargs)
                except BaseException as exc:  # noqa: BLE001 - re-raised in caller
                    box["error"] = exc
                with self._state_lock:
                    current = self._pop_inflight(row, call_id)
                    if current is not None and current.get("timed_out"):
                        # late completion: record it, but the state stays "unknown"
                        # (or whatever a later successful call has set).
                        self._record_recovery(row, current, error=box.get("error"))
                    self._write_registry()
        finally:
            with self._call_queue_cond:
                try:
                    self._call_queue.remove(call_id)
                except ValueError:
                    pass
                self._call_queue_cond.notify_all()
            done.set()

    def _handle_call(self, req):
        session_id = req.get("session_id")
        method = req.get("method")
        kwargs = req.get("kwargs") or {}
        if not session_id:
            raise Gx3Error("INVALID_INPUT", "session_id is required for a call")
        row = self.sessions.get(session_id)
        if row is None:
            raise Gx3Error("NOT_FOUND", "unknown session: %s" % session_id)
        project = row["project"]
        if (not isinstance(method, str) or method not in DAEMON_METHODS
                or not callable(getattr(project, method, None))):
            raise Gx3Error("INVALID_INPUT", "method not allowed: %s" % method)
        self._check_target(row, req, method, kwargs)
        try:
            timeout = float(req.get("timeout") or method_timeout(method))
        except (TypeError, ValueError):
            raise Gx3Error("INVALID_INPUT", "timeout must be a number of seconds")
        timeout = max(0.01, min(timeout, 3600.0))

        # The host accepts one client, so the op itself runs under the global
        # lock in its own thread; ping/list stay answerable while it is stuck.
        call_id = "c-" + uuid.uuid4().hex[:10]
        entry = {"call_id": call_id, "method": method, "phase": "queued",
                 "queued_at": state.now_iso(), "started_at": None,
                 "timeout_s": timeout, "timed_out": False}
        box = {}
        done = threading.Event()
        with self._state_lock:
            if row.get("closed"):
                raise Gx3Error(
                    "SESSION_ERROR",
                    "session %s was closed; call %s was not executed"
                    % (session_id, method), stage="session",
                    exit_code=EXIT_FAILURE,
                    details={"session_id": session_id, "method": method,
                             "reason": "session_closed", "executed": False})
            inflight = row.get("inflight")
            if not isinstance(inflight, dict):
                inflight = {}
                row["inflight"] = inflight
            inflight[call_id] = entry
            # Enqueue before the worker can look at the queue; arrival order
            # here is the FIFO service order under ``_run_call``.
            self._call_queue.append(call_id)
            if row.get("state") == "open":
                row["state"] = "in_flight"
            self._call_queue_cond.notify_all()
            self._write_registry()
        worker = threading.Thread(
            target=self._run_call,
            args=(row, project, method, kwargs, entry, box, done),
            name="gx3d-op-" + str(method), daemon=True)
        try:
            worker.start()
        except Exception:
            # a worker that never started must not sit at the queue head
            with self._call_queue_cond:
                try:
                    self._call_queue.remove(call_id)
                except ValueError:
                    pass
                self._call_queue_cond.notify_all()
            with self._state_lock:
                self._pop_inflight(row, call_id)
                self._write_registry()
            done.set()
            raise
        finished = done.wait(timeout)
        timed_out = False
        timed_out_phase = None
        retire_reason = None
        with self._state_lock:
            current = self._inflight_entry(row, call_id)
            closed = bool(row.get("closed"))
            if not finished and current is not None:
                # still queued/running: mark only THIS call timed out
                timed_out_phase = current.get("phase")
                current["timed_out"] = True
                current["timed_out_at"] = state.now_iso()
                if not closed:
                    row["state"] = "unknown"
                timed_out = True
            elif not finished:
                # The wait expired just as the worker released the entry
                # (``current is None``).  Only a call that actually RAN to a
                # (late) completion may write ``recovered_after_timeout``: the
                # worker sets ``entry["phase"] = "running"`` under this lock
                # before executing, so a skipped call (session closed / queued
                # past its timeout / no longer tracked) still has phase
                # "queued" here.  A skipped call was never executed: its record
                # is already in ``skipped_calls`` (written by the worker in the
                # same state-lock critical section as the pop) and it must
                # never set or overwrite ``recovered_after_timeout`` -- that
                # field belongs to the late completion of a timed-out running
                # call (t42 / R1 residual race).
                box_error = box.get("error") if "error" in box else None
                timed_out_phase = entry.get("phase")
                if entry.get("phase") == "running":
                    if not closed:
                        row["state"] = "unknown"
                    row["recovered_after_timeout"] = {
                        "method": method, "at": state.now_iso(),
                        "error": (type(box_error).__name__
                                  if box_error is not None else None),
                        "call_id": call_id, "late": True}
                    timed_out = True
                elif "error" in box and getattr(
                        box_error, "code", "") == "SESSION_ERROR":
                    # skipped because the session closed / the call was no
                    # longer tracked while the wait expired: answer with the
                    # skip error (SESSION_ERROR), not a timeout, and leave the
                    # state (row closed) and recovered_after_timeout untouched
                    pass
                else:
                    # defensive: a skipped call with no skip error still times
                    # out for the caller, but writes no recovered record
                    timed_out = True
            elif closed:
                # the session was closed before the queued call could start;
                # the caller gets SESSION_ERROR (box["error"]) and the closed
                # row's state must not be reopened here
                pass
            elif "error" in box:
                error = box.get("error")
                code = getattr(error, "code", "")
                if isinstance(error, Gx3Error) and code in ("OUTCOME_UNKNOWN",
                                                            "HOST_TIMEOUT"):
                    row["state"] = "unknown"
                    retire_reason = "host call %s failed with %s" % (method, code)
                elif isinstance(error, (HostError, HostUnreachable)):
                    # Host death during a project method: the call has no
                    # structured .code, but its outcome is unknown and the
                    # cached host must be retired.
                    row["state"] = "unknown"
                    box["error"] = self._unknown_outcome_error(
                        error, method, session_id, call_id)
                    retire_reason = "host unreachable during %s" % method
                elif isinstance(error, GxError) and method in READ_ONLY_METHODS:
                    # A structured COM failure during a read cannot have
                    # changed the project (G36: post-RESET read link-down):
                    # settle as an ordinary error, surface the mapped GX code,
                    # keep the host and the session state.
                    self._settle_after_completion(row, success=False)
                    box["error"] = error_for_gx(method, error.rc, error.hr,
                                                error.data)
                elif isinstance(error, (ValueError, TypeError, Gx3Error)):
                    # Ordinary errors (bad input / validation / policy / token):
                    # the host is still alive, settle as before.
                    self._settle_after_completion(row, success=False)
                else:
                    # Unexpected host-method exception from a mutating method
                    # (including a raw GxError): it may have happened after the
                    # mutation reached the host, so surface OUTCOME_UNKNOWN
                    # instead of reopening the row.
                    row["state"] = "unknown"
                    box["error"] = self._unknown_outcome_error(
                        error, method, session_id, call_id)
            else:
                # a successful call is the only way back to "open"
                self._settle_after_completion(row, success=True)
            self._write_registry()
        # A call that timed out while still QUEUED never reached the host: the
        # running call it was waiting behind is unaffected, so the host must
        # NOT be retired (retiring it would kill that healthy in-flight
        # operation).  Only a timed-out RUNNING (or boundary "running") call
        # may have left the host in an unknown state and retires it.
        if (retire_reason is None and timed_out
                and timed_out_phase != "queued"):
            retire_reason = "host call %s timed out" % method
        if retire_reason is not None:
            # Outside _state_lock: closing the old host may block briefly while
            # ping/list stay answerable; retire marks rows unknown/clears pid.
            self._retire_host(retire_reason)
        if timed_out:
            raise Gx3Error(
                "HOST_TIMEOUT",
                "host call %s did not finish within %.1fs; the session state is unknown"
                % (method, timeout), stage="session", exit_code=EXIT_TIMEOUT,
                details={"outcome": "outcome_unknown",
                         "leave_state": {"modified": "unknown", "compiled": "unknown"},
                         "method": method, "session_id": session_id,
                         "call_id": call_id, "timeout_s": timeout,
                         "session_state": row.get("state") or "unknown",
                         "remediation": "do not retry blindly; re-read the file, compare "
                                        "its sha256 with the last known value and inspect "
                                        "the run receipt before another mutation"})
        if "error" in box:
            # read under the state lock / after it: in the boundary race the
            # worker may set the skip error (SESSION_ERROR) later than the
            # caller's wait expiry
            raise box.get("error")
        out = {"ok": True, "data": _jsonable(box.get("result")),
               "call_id": call_id, "exec_order": entry.get("exec_order")}
        # Button clicks return the clicked button hwnd only; the committed
        # receipt path is reported alongside so a routing client (CLI remote)
        # can point at the receipt without inventing one.
        if method in ("plc_run", "plc_stop", "plc_reset", "sim_start", "sim_stop"):
            receipt = getattr(row.get("project"), "_last_receipt", None)
            if receipt:
                out["receipt"] = receipt
        return out

    @staticmethod
    def _check_target(row, req, method, kwargs):
        """Session ids are bound to one target (project path/mode, never real)."""
        binding = row.get("target_binding") or {
            "mode": row.get("target", "project"), "path": row.get("canonical_path"),
            "real_plc": False}
        if kwargs.get("allow_real_plc") or kwargs.get("real_plc"):
            raise Gx3Error("REAL_PLC_DISABLED",
                           "real-PLC transfer is hard-disabled; a session never carries "
                           "a real target", stage="session", exit_code=EXIT_REFUSED,
                           details={"requested": "real_plc",
                                    "session_target": binding})
        if method in TARGET_PATH_METHODS and kwargs.get("path"):
            requested = state.canonical_path(kwargs["path"])
            if requested != binding.get("path"):
                raise Gx3Error("SESSION_TARGET_MISMATCH",
                               "%s targets a different path than this session" % method,
                               stage="session", exit_code=EXIT_REFUSED,
                               details={"session_target": binding,
                                        "requested": {"path": requested}})
        requested = req.get("target")
        if requested is None:
            return
        if isinstance(requested, str):
            req_mode, req_path, req_real = requested, None, requested in REAL_TARGETS
        elif isinstance(requested, dict):
            req_mode = requested.get("mode") or requested.get("kind")
            req_path = requested.get("path")
            req_real = bool(requested.get("real_plc")) or req_mode in REAL_TARGETS
        else:
            raise Gx3Error("INVALID_INPUT", "target must be a string or an object")
        if req_real:
            raise Gx3Error("SESSION_TARGET_MISMATCH",
                           "a session id can never be used for a real PLC target",
                           stage="session", exit_code=EXIT_REFUSED,
                           details={"session_target": binding,
                                    "requested": {"real_plc": True}})
        mismatch = {}
        if req_mode and req_mode != binding.get("mode"):
            mismatch["mode"] = req_mode
        if req_path and state.canonical_path(req_path) != binding.get("path"):
            mismatch["path"] = state.canonical_path(req_path)
        if mismatch:
            raise Gx3Error("SESSION_TARGET_MISMATCH",
                           "requested target %s does not match session target %s"
                           % (sorted(mismatch), binding.get("mode")),
                           stage="session", exit_code=EXIT_REFUSED,
                           details={"session_target": binding, "requested": mismatch})

    def serve(self):
        import secrets
        self.token = secrets.token_urlsafe(24)
        raw_previous = self._raw_previous_registry()
        stale_locks = cleanup_stale_locks()
        previous = (self._sanitize_previous(raw_previous)
                    if raw_previous is not None else None)
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(8)
        self.server.settimeout(1.0)
        self.port = self.server.getsockname()[1]
        recovered = {"stale_daemon": previous, "stale_locks": stale_locks,
                     "orphan_sessions": (previous or {}).get("sessions") or []}
        self.started_at = state.now_iso()
        self.recovered = recovered
        # Re-attach the previous daemon's still-open listening host (if any)
        # BEFORE writing our registry, so the adopted session ids and host pid
        # are what new clients see.  This is an adoption of an open host +
        # its projects, not a replay of the dead daemon's queued calls.
        reattached = self._try_reattach_host(raw_previous)
        if reattached:
            recovered["host_reattach"] = reattached
        self._write_registry()
        try:
            while self._running:
                try:
                    conn, _ = self.server.accept()
                except socket.timeout:
                    if time.time() - self.last_activity > self.idle_timeout and not self.sessions:
                        break
                    continue
                except OSError:
                    break
                self.last_activity = time.time()
                threading.Thread(target=self._serve_conn, args=(conn,),
                                 name="gx3d-conn", daemon=True).start()
        finally:
            self._shutdown()

    @staticmethod
    def _raw_previous_registry():
        """Raw previous daemon.json content if it looks like a crashed daemon."""
        path = daemon_path()
        if not os.path.isfile(path):
            return None
        try:
            with open(path, encoding="utf-8") as handle:
                info = json.load(handle)
        except (OSError, ValueError):
            return {"unreadable": True}
        if _pid_alive(info.get("pid")):
            return None
        return info

    @staticmethod
    def _sanitize_previous(info):
        """The previous registry without daemon/host tokens (for recovery output)."""
        if not isinstance(info, dict):
            return info
        safe = json.loads(json.dumps(info))
        safe.pop("token", None)
        endpoint = safe.get("host_endpoint")
        if isinstance(endpoint, dict):
            endpoint.pop("token", None)
        return safe

    @classmethod
    def _previous_registry(cls):
        """The previous daemon.json content if it looks like a crashed daemon."""
        raw = cls._raw_previous_registry()
        return cls._sanitize_previous(raw) if raw is not None else None

    @staticmethod
    def _close_orphan_endpoint(ep):
        """Best effort cleanup of an orphan listening host we do not adopt."""
        pid = ep.get("pid")
        try:
            from .host import Host
            host = Host(port=int(ep["port"]), token=ep.get("token"),
                        adopted_pid=int(pid) if pid else None, use_env_port=False)
        except Exception as exc:  # noqa: BLE001
            from .host import _child_pids, _pid_running, _terminate_pid
            if pid and _pid_running(pid):
                children = [child for child, _name in _child_pids(pid)]
                cleaned = bool(_terminate_pid(pid))
                for child in children:
                    if _pid_running(child):
                        _terminate_pid(child)
                return {"terminated": cleaned}
            return {"terminated": False, "error": str(exc)[:200]}
        try:
            host.close()
        except Exception:  # noqa: BLE001
            pass
        return {"shutdown_sent": True}

    def _try_reattach_host(self, raw):
        """Re-attach the previous daemon's open host and sessions (if safe).

        The previous daemon's host runs in listening ``--reaccept`` mode and
        keeps the COM project handles open while the daemon is dead.  When the
        host pid is still alive and the recorded sessions carry their
        ``host_project_id``, the new daemon connects to that host, rebuilds
        the ``Project`` handles, re-acquires writer locks (the stale locks were
        removed by ``cleanup_stale_locks``) and adopts the sessions.  A session
        that had an in-flight call is adopted as ``unknown`` (its caller is
        gone and the op may or may not have reached GX); its queued/running
        call entries are kept in ``reattached_inflight`` for inspection.
        """
        if not isinstance(raw, dict):
            return None
        ep = raw.get("host_endpoint")
        if not isinstance(ep, dict):
            return None
        pid = ep.get("pid")
        port = ep.get("port")
        token = ep.get("token")
        if not (pid and port and token):
            return None
        if not _pid_alive(pid):
            return {"reattached": False, "host_pid": pid,
                    "reason": "orphan host pid is not running"}
        rows = raw.get("sessions") or []
        rows = [row for row in rows if isinstance(row, dict)]
        if not rows:
            cleaned = self._close_orphan_endpoint(ep)
            return {"reattached": False, "host_pid": pid,
                    "reason": "no orphan sessions", "cleaned": cleaned}
        for row in rows:
            if not row.get("session_id") or not row.get("host_project_id"):
                cleaned = self._close_orphan_endpoint(ep)
                return {"reattached": False, "host_pid": pid,
                        "reason": "orphan session lacks host_project_id",
                        "cleaned": cleaned}
            path = row.get("project_path")
            canonical = row.get("canonical_path")
            if not path or not canonical or state.canonical_path(path) != canonical:
                cleaned = self._close_orphan_endpoint(ep)
                return {"reattached": False, "host_pid": pid,
                        "reason": "orphan session path mismatch",
                        "cleaned": cleaned}
        from .api import GxWorks3, Project
        try:
            from .host import Host
            host = Host(port=int(port), token=token, adopted_pid=int(pid),
                        use_env_port=False)
            gx = GxWorks3(host=host)
        except Exception as exc:  # noqa: BLE001
            return {"reattached": False, "host_pid": pid,
                    "reason": "connect failed: %s: %s"
                              % (type(exc).__name__, str(exc)[:300])}
        adopted_rows = {}
        acquired = []
        try:
            for row in rows:
                sid = row["session_id"]
                readonly = bool(row.get("readonly"))
                attached = bool(row.get("attached", False))
                target = row.get("target") or "project"
                project = Project(host, row["host_project_id"],
                                  row.get("project_path"), attached=attached,
                                  readonly=readonly, session=gx)
                project._sim_owner = bool(row.get("sim_owner", False)) or \
                    target == "simulator"
                lock_acquired = False
                if (not readonly) or row.get("lock_acquired"):
                    # The dead daemon's stale lock was removed; a writer
                    # session owns its per-project lock again after adoption.
                    acquire_lock(row["project_path"], sid)
                    lock_acquired = True
                    acquired.append((sid, row["project_path"]))
                inflight = row.get("inflight")
                if not isinstance(inflight, dict):
                    inflight = {}
                sha = row.get("sha256")
                if not sha and os.path.isfile(row["project_path"]):
                    sha = state.sha256_file(row["project_path"])
                new_row = {
                    "session_id": sid,
                    "project_path": row["project_path"],
                    "canonical_path": row["canonical_path"],
                    "sha256": sha,
                    "mode": row.get("mode") or ("readonly" if readonly else "copy"),
                    "owner": {"host_pid": int(pid), "daemon_pid": os.getpid(),
                              "created_by": "gx3d-reattach"},
                    "host_pid": int(pid),
                    "target": target,
                    "target_binding": {"mode": target,
                                       "path": row["canonical_path"],
                                       "real_plc": False},
                    "started_at": row.get("started_at") or state.now_iso(),
                    "state": "unknown" if inflight else "open",
                    "readonly": readonly,
                    "attached": attached,
                    "lock_acquired": lock_acquired,
                    "project": project,
                    "reattached_at": state.now_iso(),
                }
                if inflight:
                    new_row["reattached_inflight"] = {
                        cid: dict(call) for cid, call in inflight.items()}
                adopted_rows[sid] = new_row
        except Exception as exc:  # noqa: BLE001
            for _sid, path in acquired:
                release_lock(path)
            for row in adopted_rows.values():
                try:
                    row["project"].close()
                except Exception:  # noqa: BLE001
                    pass
            try:
                host.close()
            except Exception:  # noqa: BLE001
                pass
            return {"reattached": False, "host_pid": pid,
                    "reason": "%s: %s" % (type(exc).__name__, str(exc)[:300])}
        self.host = host
        self.gx = gx
        self.host_pid = int(pid)
        self.host_endpoint = {"pid": int(pid), "port": int(port), "token": token}
        with self._state_lock:
            self.sessions.update(adopted_rows)
        return {"reattached": True, "host_pid": int(pid), "port": int(port),
                "sessions": sorted(adopted_rows),
                "states": {sid: row["state"]
                           for sid, row in adopted_rows.items()}}

    def _serve_conn(self, conn):
        response = self._serve_client(conn)
        if _is_shutdown_ack(response):
            self._running = False

    def _shutdown(self):
        try:
            self.close_session(all_sessions=True)
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.gx is not None:
                self.gx.close()
        except Exception:  # noqa: BLE001
            pass
        # GxWorks3(host=host) sets _owns_host=False, so gx.close() does not
        # close the daemon-created Host: close the stored host explicitly so
        # shutdown reaps the host process and its GX Works3 children.
        try:
            host = self.host
            if host is None and self.gx is not None:
                host = getattr(self.gx, "host", None)
            if host is not None:
                host.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.server is not None:
                self.server.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            info = read_daemon()
            if info and info.get("pid") == os.getpid():
                os.remove(daemon_path())
        except Exception:  # noqa: BLE001
            pass


def _is_shutdown_ack(response):
    """True only for the daemon's own shutdown ack.

    ``call`` responses carry the method result as ``data`` (a list for
    ``pous``/``read_ladder``), so the check must not assume a dict.
    """
    data = response.get("data") if isinstance(response, dict) else None
    return isinstance(data, dict) and bool(data.get("shutdown"))


def _jsonable(value):
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()
                if k != "project"}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------
def request(payload, *, port=None, token=None, timeout=None, info=None, full=False):
    """Send one request to the daemon.

    Returns ``data`` by default.  ``full=True`` returns the whole response
    envelope (including top-level ``receipt`` for simulator button calls).
    """
    info = info or read_daemon()
    if port is None:
        if os.environ.get("GX3_SESSION_PORT"):
            port = int(os.environ["GX3_SESSION_PORT"])
        elif info:
            port = int(info["port"])
        else:
            raise Gx3Error("HOST_UNAVAILABLE", "no session daemon is running",
                           exit_code=255)
    if token is None:
        token = os.environ.get("GX3_SESSION_TOKEN") or (info or {}).get("token")
    body = dict(payload)
    body["token"] = token
    # A ``call`` gets the daemon-side per-op timeout plus a grace period so the
    # daemon's own 124 + leave_state=unknown answer wins over a socket timeout.
    if timeout is None:
        if payload.get("op") == "call":
            try:
                op_timeout = float(payload.get("timeout") or method_timeout(
                    payload.get("method")))
            except (TypeError, ValueError):
                op_timeout = OP_TIMEOUT_DEFAULT
            timeout = op_timeout + 15.0
        else:
            timeout = 30.0
    try:
        sock = socket.create_connection(("127.0.0.1", int(port)), timeout=timeout)
    except OSError as exc:
        raise Gx3Error("HOST_UNAVAILABLE", "cannot reach session daemon: %s" % exc,
                       exit_code=255)
    try:
        sock.settimeout(timeout)
        sock.sendall(json.dumps(body, ensure_ascii=False).encode("utf-8") + b"\n")
        chunks = b""
        while not chunks.endswith(b"\n"):
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks += chunk
    except socket.timeout:
        raise Gx3Error("HOST_TIMEOUT", "session request timed out",
                       exit_code=EXIT_TIMEOUT,
                       details={"outcome": "outcome_unknown",
                                "leave_state": {"modified": "unknown",
                                                "compiled": "unknown"},
                                "session_state": "unknown",
                                "timeout_s": timeout,
                                "remediation": "do not retry blindly; re-read the file "
                                               "sha and the session state first"})
    finally:
        try:
            sock.close()
        except OSError:
            pass
    if not chunks.strip():
        raise Gx3Error("HOST_UNAVAILABLE", "session daemon closed the connection",
                       exit_code=255)
    response = json.loads(chunks.decode("utf-8"))
    if not response.get("ok"):
        err = response.get("error") or {}
        code = err.get("code") or "SESSION_ERROR"
        # Use the daemon's exit_code when the envelope carries one; otherwise
        # map by code through errors.INTERNAL (Gx3Error's own default: the
        # documented exit code for a known code, EXIT_FAILURE for an unknown
        # one) instead of a blanket EXIT_REFUSED.  SESSION_ERROR is documented
        # as exit 1 (t48).
        wire_exit = err.get("exit_code")
        if (not isinstance(wire_exit, int) or isinstance(wire_exit, bool)
                or wire_exit <= 0):
            wire_exit = None
        exc = Gx3Error(code, err.get("message"),
                       stage=err.get("stage") or "session",
                       exit_code=wire_exit,
                       details=err.get("details"))
        exc.receipt = err.get("receipt")
        exc.run_id = err.get("run_id")
        raise exc
    return response if full else response.get("data")


def start_daemon(host_exe=None, idle_timeout=IDLE_DEFAULT, wait=20.0):
    existing = read_daemon()
    if existing:
        return {"started": False, "already_running": True, **{
            k: v for k, v in existing.items() if k != "token"}}
    log_path = os.path.join(state.state_dir(), "sessions", "daemon.log")
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    cmd = [sys.executable, "-m", "gxw3ctl.session", "--serve",
           "--idle-timeout", str(idle_timeout)]
    env = dict(os.environ)
    # The daemon owns its host for its whole lifetime: never reuse the
    # wrapper's per-launch listening host (the wrapper shuts it down when the
    # one-shot command exits, which would leave the daemon pointing at a dead
    # host).  It spawns its own Host lazily on first open.
    env.pop("GXW3HOST_PORT", None)
    env.pop("GXW3HOST_TOKEN", None)
    env["PYTHONPATH"] = os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + \
        (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    with open(log_path, "ab") as log:
        proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            env=env, close_fds=True)
    deadline = time.time() + wait
    while time.time() < deadline:
        info = read_daemon()
        if info:
            # On Windows a venv python.exe may be a launcher shim: the pid in
            # daemon.json can be the child interpreter, not proc.pid.  Accept a
            # live registry entry once the daemon answers ping, not pid equality.
            try:
                pong = request({"op": "ping"}, info=info, timeout=2.0)
            except Gx3Error:
                pong = None
            if pong and pong.get("pong"):
                return {"started": True, "pid": info.get("pid"),
                        "port": info.get("port"), "log": log_path,
                        "launcher_pid": proc.pid,
                        "recovered": info.get("recovered")}
        if proc.poll() is not None and not read_daemon():
            break
        time.sleep(0.2)
    raise Gx3Error("HOST_UNAVAILABLE", "session daemon did not start (see %s)" % log_path,
                   exit_code=255)


def stop_daemon(timeout=15.0):
    info = read_daemon()
    if not info:
        return {"stopped": False, "note": "no daemon running"}
    try:
        request({"op": "shutdown"}, info=info, timeout=timeout)
    except Gx3Error:
        pass
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not read_daemon():
            return {"stopped": True, "pid": info.get("pid")}
        time.sleep(0.2)
    return {"stopped": False, "note": "daemon did not stop", "pid": info.get("pid")}


def cli_action(action, extra, args):
    if action == "list":
        return {"outcome": "committed", "sessions": request({"op": "list"})["sessions"]}
    if action == "status":
        return {"outcome": "committed", "daemon": read_daemon(),
                "ping": request({"op": "ping"})}
    if action == "start":
        return {"outcome": "committed", **start_daemon()}
    if action == "stop":
        return {"outcome": "committed", **stop_daemon()}
    if action == "open":
        if not read_daemon():
            start_daemon()
        payload = {"op": "open", "path": getattr(args, "project", None),
                   "readonly": False}
        if extra:
            # explicit re-attach to the same session (idempotent re-open)
            payload["session_id"] = extra
        return {"outcome": "committed", **request(payload)}
    if action == "close":
        if not read_daemon():
            return {"outcome": "committed", "closed": [],
                    "note": "no daemon running"}
        if extra:
            payload = {"op": "close", "session_id": extra}
        elif getattr(args, "project", None):
            sessions = request({"op": "list"})["sessions"]
            canonical = state.canonical_path(args.project)
            match = next((s for s in sessions if s["canonical_path"] == canonical), None)
            if not match:
                raise Gx3Error("NOT_FOUND", "no session for %s" % args.project)
            payload = {"op": "close", "session_id": match["session_id"]}
        else:
            payload = {"op": "close", "all": True}
        return {"outcome": "committed", **request(payload)}
    raise Gx3Error("INVALID_INPUT", "unknown session action: %r" % (action,))


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(prog="gx3ctl.session")
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--idle-timeout", type=float, default=IDLE_DEFAULT)
    parser.add_argument("--host-exe", default=None)
    args = parser.parse_args(argv)
    if args.serve:
        from . import doctor
        daemon = SessionDaemon(idle_timeout=args.idle_timeout, host_exe=args.host_exe)
        daemon.serve()
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
