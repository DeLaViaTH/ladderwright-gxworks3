"""Client for the x86 GX Works3 Open Interface host (Gxw3Host.exe).

Ways to reach a host:
  * the host already listens on a loopback port (``GXW3HOST_PORT`` or ``port=``);
    a listening host started by ``gx3ctl.ps1`` additionally requires a
    per-launch handshake token, read from ``GXW3HOST_TOKEN`` and sent as the
    first line ``{"op":"hello","token":...}``.  This is an accident guard
    against stray local clients, not a security boundary (same-user code can
    read the environment and launch its own host);
  * this process starts a host itself (needs a medium-integrity process and an
    ASCII exe path, because the hidden GX Works3 starts with that token/path);
    the host connects back to a private listener owned by this client, so no
    handshake token is involved;
  * ``serve=True`` starts the host in the listening mode with ``--reaccept``:
    the host stays reachable on a loopback port recorded in a port file and
    accepts a new authenticated client after its current client disconnects.
    The session daemon uses this mode so a restarted daemon can re-attach the
    still-open host after an abrupt daemon death.

Every request has a per-operation deadline.  The transport reads with
``select`` in short slices and polls the host process between slices, so a
host process that dies while one of its GX children still holds the inherited
socket is detected immediately (``HostError``) instead of waiting for the full
per-op timeout.  A dead host or an I/O error raises :class:`HostError` (or
:class:`Gx3Error` for a real timeout) — callers must not auto-retry a mutating
call after that (outcome unknown).  ``close()`` shuts the host down gracefully
and only falls back to killing the process *this object spawned* or adopted
(never by image name).
"""
from __future__ import annotations

import json
import os
import select
import secrets
import shutil
import socket
import subprocess
import tempfile
import time

from .errors import EXIT_HOST_UNREACHABLE, EXIT_TIMEOUT, Gx3Error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_HOST_EXE = os.path.join(ROOT, "bin", "Gxw3Host.exe")
INSTALL_DIR = os.path.join(os.environ.get("LOCALAPPDATA", ROOT), "gx3host")
LOG_ROTATE_BYTES = 5 * 1024 * 1024
POLL_SLICE = 0.05

DEFAULT_TIMEOUTS = {
    "open": 90.0, "create": 90.0, "close": 60.0, "save": 180.0, "save_as": 180.0,
    "import_xml": 300.0, "export_xml": 180.0, "build": 300.0, "rebuild": 300.0,
    "download": 300.0, "upload": 300.0, "import_plc_format": 300.0,
    "export_plc_format": 300.0, "sim_start": 90.0, "ping": 10.0, "shutdown": 30.0,
}
DEFAULT_TIMEOUT = 120.0


class HostError(RuntimeError):
    """The host process could not be reached or returned a protocol error."""


class HostUnreachable(HostError):
    """The host process could not be started / connected to (exit 255)."""


class GxError(RuntimeError):
    """A GX Works3 Open Interface call reported a negative HRESULT or bad return code."""

    def __init__(self, op, rc=0, hr=0, data=None):
        self.op, self.rc, self.hr, self.data = op, rc, hr, data
        super().__init__(
            "%s failed: rc=0x%08x hr=0x%08x" % (op, rc & 0xFFFFFFFF, hr & 0xFFFFFFFF))


def op_timeout(op, default=None):
    env = os.environ.get("GX3_TIMEOUT")
    if env:
        try:
            return float(env)
        except ValueError:
            pass
    if default is not None:
        return float(default)
    return float(DEFAULT_TIMEOUTS.get(op, DEFAULT_TIMEOUT))


def _sha256(path):
    import hashlib
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ascii_host(exe):
    """Hidden GX Works3 crashes when the host exe path is non-ASCII."""
    try:
        exe.encode("ascii")
        return exe
    except UnicodeEncodeError:
        pass
    target = os.path.join(INSTALL_DIR, "Gxw3Host.exe")
    try:
        os.makedirs(INSTALL_DIR, exist_ok=True)
        if (not os.path.isfile(target) or os.path.getmtime(exe) > os.path.getmtime(target)):
            shutil.copy2(exe, target)
        return target
    except OSError:
        return exe


def _child_pids(parent_pid):
    """Return PIDs whose parent is ``parent_pid`` (Windows Toolhelp snapshot)."""
    if not parent_pid or os.name != "nt":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD),
                        ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD),
                        ("th32DefaultHeapID", ctypes.c_void_p),
                        ("th32ModuleID", wintypes.DWORD),
                        ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD),
                        ("pcPriClassBase", ctypes.c_long),
                        ("dwFlags", wintypes.DWORD),
                        ("szExeFile", wintypes.WCHAR * 260)]

        kernel32 = ctypes.windll.kernel32
        snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)
        if snapshot in (0, -1, ctypes.c_void_p(-1).value):
            return []
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        children = []
        try:
            ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while ok:
                if int(entry.th32ParentProcessID) == int(parent_pid):
                    children.append((int(entry.th32ProcessID), entry.szExeFile))
                ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snapshot)
        return children
    except Exception:  # noqa: BLE001
        return []


def _terminate_pid(pid, timeout=5.0):
    """Terminate one specific PID (never by image name); returns True on success."""
    if not pid or os.name != "nt":
        return False
    try:
        import ctypes
        PROCESS_TERMINATE = 0x0001
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION,
                                      False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong(0)
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)) and \
                    exit_code.value != 259:  # STILL_ACTIVE
                return True
            ok = bool(kernel32.TerminateProcess(handle, 1))
            kernel32.WaitForSingleObject(handle, int(timeout * 1000))
            return ok
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        return False


def _proc_stat_is_zombie(stat):
    """True when the ``/proc/<pid>/stat`` state field says Z/X (not running)."""
    if not stat:
        return False
    close = stat.rfind(")")
    if close == -1 or close + 2 >= len(stat):
        return False
    return stat[close + 2] in ("Z", "X", "x")


def _posix_pid_running(pid):
    """True only for a live, non-zombie process on POSIX."""
    try:
        os.kill(int(pid), 0)
    except PermissionError:
        return True  # exists but is owned by another user
    except OSError:
        return False
    # ``kill(pid, 0)`` still succeeds for a zombie that has not been reaped
    # (the common case in tests and for exited daemon/host children).  Read
    # the process state from /proc where available; Z/X means not running.
    try:
        with open("/proc/%d/stat" % int(pid), "r", encoding="ascii",
                  errors="replace") as handle:
            stat = handle.read(4096)
    except OSError:
        return True  # no procfs: best effort
    return not _proc_stat_is_zombie(stat)


def _pid_running(pid):
    """True only for a live process (GetExitCodeProcess == STILL_ACTIVE)."""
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
                return code.value == 259
            finally:
                kernel32.CloseHandle(handle)
        return _posix_pid_running(pid)
    except OSError:
        return False
    except Exception:  # noqa: BLE001
        return False


def _open_log(path):
    try:
        if os.path.isfile(path) and os.path.getsize(path) > LOG_ROTATE_BYTES:
            rotated = path + ".1"
            try:
                os.remove(rotated)
            except OSError:
                pass
            os.replace(path, rotated)
    except OSError:
        pass
    return open(path, "ab")


class Host:
    def __init__(self, exe=None, log=None, startup_timeout=30.0, port=None,
                 use_env_port=True, token=None, serve=False, portfile=None,
                 adopted_pid=None):
        self._listener = None
        self._proc = None
        self._log = None
        self._closed = False
        # A timeout / I/O error permanently breaks the transport: ``_dead`` is
        # separate from ``_closed`` so close() can still reap the process and
        # its GX children.
        self._dead = False
        self._dead_reason = None
        self._external = False
        self._adopted = False
        self._external_pid = None
        self.gx_children = []
        self.exe = None
        self.host_sha256 = None
        self.connected_via_port = None
        self.timeout = DEFAULT_TIMEOUT
        self.port = None
        self.token = None
        self.portfile = None
        self._buffer = b""
        self._sock = None
        self._stream = None
        if port is None and use_env_port and not serve:
            env_port = os.environ.get("GXW3HOST_PORT")
            if env_port:
                port = int(env_port)
        if port is not None and not serve:
            # External port: a wrapper-owned host, or an adopted orphan host
            # (``adopted_pid`` restores close()/abort() ownership of that host).
            self._external = True
            if adopted_pid is not None:
                self._adopted = True
                self._external_pid = int(adopted_pid)
            self.port = int(port)
            self.connected_via_port = int(port)
            try:
                self._sock = socket.create_connection(("127.0.0.1", int(port)),
                                                      timeout=startup_timeout)
            except OSError as exc:
                raise HostUnreachable("cannot connect to host port %s: %s" % (port, exc))
            self._sock.settimeout(None)
            token = token if token is not None else os.environ.get("GXW3HOST_TOKEN")
            if token:
                self._authenticate(token, startup_timeout)
            return

        exe = exe or os.environ.get("GXW3HOST_EXE") or DEFAULT_HOST_EXE
        if not os.path.isfile(exe):
            raise HostUnreachable("host executable not found: " + exe)
        exe = _ascii_host(exe)
        self.exe = exe
        try:
            self.host_sha256 = _sha256(exe)
        except OSError:
            self.host_sha256 = None
        self.log_path = log or os.environ.get("GX3_HOST_LOG") or os.path.join(ROOT, "host.log")
        self._log = _open_log(self.log_path)
        if serve:
            # Listening host that accepts a new authenticated client after its
            # current client disconnects, so an orphan host can be re-attached.
            self.token = token or secrets.token_urlsafe(24)
            if portfile:
                self.portfile = portfile
            else:
                fd, self.portfile = tempfile.mkstemp(prefix="gx3host_", suffix=".port")
                os.close(fd)
                try:
                    os.remove(self.portfile)
                except OSError:
                    pass
            self._proc = subprocess.Popen(
                [exe, "--listen", self.portfile, "--token", self.token,
                 "--reaccept"],
                stdin=subprocess.DEVNULL,
                stdout=self._log,
                stderr=self._log,
            )
            listen_port = self._wait_portfile(startup_timeout)
            try:
                self._sock = socket.create_connection(("127.0.0.1", listen_port),
                                                      timeout=startup_timeout)
            except OSError as exc:
                self._stop_process()
                raise HostUnreachable(
                    "cannot connect to listening host port %s: %s"
                    % (listen_port, exc))
            self.port = listen_port
            self.connected_via_port = listen_port
            self._sock.settimeout(None)
            try:
                self._authenticate(self.token, startup_timeout)
            except Exception:
                self._close_transport()
                self._stop_process()
                raise
            self._remove_portfile()
            return

        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(1)
        listen_port = self._listener.getsockname()[1]
        # The hidden GX process inherits these handles; a file is safe, a pipe is not.
        self._proc = subprocess.Popen(
            [exe, "--connect", str(listen_port)],
            stdin=subprocess.DEVNULL,
            stdout=self._log,
            stderr=self._log,
        )
        self.gx_children = []
        self._listener.settimeout(startup_timeout)
        try:
            self._sock, _ = self._listener.accept()
        except socket.timeout:
            self._stop_process()
            self._log.close()
            raise HostUnreachable("host did not connect within %.0fs" % startup_timeout)
        except OSError as exc:
            self._stop_process()
            self._log.close()
            raise HostUnreachable("host listener failed: %s" % exc)
        finally:
            self._listener.close()
            self._listener = None
        self._sock.settimeout(None)

    # -- transport -----------------------------------------------------------
    def _wait_portfile(self, timeout):
        deadline = time.monotonic() + float(timeout)
        while time.monotonic() < deadline:
            if self._proc is not None and self._proc.poll() is not None:
                raise HostUnreachable("listening host exited before announcing its port")
            try:
                with open(self.portfile, encoding="utf-8") as handle:
                    text = handle.read().strip()
                if text:
                    return int(text)
            except (OSError, ValueError):
                pass
            time.sleep(0.05)
        self._stop_process()
        raise HostUnreachable("listening host did not announce its port within %.0fs"
                              % timeout)

    def _remove_portfile(self):
        portfile = getattr(self, "portfile", None)
        if portfile:
            try:
                os.remove(portfile)
            except OSError:
                pass
            self.portfile = None

    def _process_exit_reason(self, op):
        """A reason string when the host process is gone, else None."""
        if self._proc is not None:
            if self._proc.poll() is not None:
                return ("host process exited during %s (pid %s)"
                        % (op, self._proc.pid))
        elif self._external_pid:
            if not _pid_running(self._external_pid):
                return ("host process exited during %s (pid %s)"
                        % (op, self._external_pid))
        return None

    def _send_request(self, req, wait):
        data = json.dumps(req, ensure_ascii=False).encode("utf-8") + b"\n"
        self._sock.settimeout(wait)
        self._sock.sendall(data)
        self._sock.settimeout(None)

    def _read_line(self, wait, op):
        """Read one newline-terminated UTF-8 line before the deadline.

        Reads via ``select`` + ``recv`` in short slices and checks host process
        liveness between slices (a host-only kill can leave the inherited
        socket open in a GX child; the process check still notices at once).
        """
        deadline = time.monotonic() + float(wait)
        sock = self._sock
        while True:
            index = self._buffer.find(b"\n")
            if index >= 0:
                line = self._buffer[:index + 1]
                self._buffer = self._buffer[index + 1:]
                return line
            reason = self._process_exit_reason(op)
            if reason:
                raise HostError(reason)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise socket.timeout("timed out waiting for %s" % op)
            try:
                ready, _w, _x = select.select([sock], [], [],
                                              min(POLL_SLICE, remaining))
            except (OSError, ValueError) as exc:
                raise HostError("host socket error during %s: %s" % (op, exc))
            if not ready:
                continue
            try:
                chunk = sock.recv(65536)
            except OSError as exc:
                raise HostError("host I/O error during %s: %s" % (op, exc))
            if not chunk:
                raise HostError("host exited during %s" % op)
            self._buffer += chunk

    def _authenticate(self, token, timeout):
        """Send the hello handshake a listening host requires."""
        try:
            self._send_request({"op": "hello", "token": token}, float(timeout))
            line = self._read_line(float(timeout), "hello")
            resp = json.loads(line.decode("utf-8")) if line else None
        except (OSError, ValueError, HostError) as exc:
            self._close_transport()
            raise HostUnreachable("host hello handshake failed: %s" % exc)
        if not isinstance(resp, dict) or not resp.get("ok"):
            self._close_transport()
            detail = resp.get("error") if isinstance(resp, dict) else "no response"
            raise HostUnreachable("host rejected the launch token: %s" % detail)

    @property
    def pid(self):
        return self._proc.pid if self._proc is not None else self._external_pid

    @property
    def endpoint(self):
        """Connection descriptor for adopting this host after a daemon crash."""
        if not (self.port and self.token):
            return None
        pid = self.pid
        if not pid:
            return None
        return {"pid": int(pid), "port": int(self.port), "token": self.token}

    @property
    def closed(self):
        """True once close() ran or the transport was permanently retired."""
        return bool(self._closed or self._dead)

    @property
    def is_dead(self):
        """True when a timeout/I/O error permanently broke this transport."""
        return bool(self._dead)

    @property
    def dead_reason(self):
        return self._dead_reason

    def _mark_dead(self, reason):
        """Retire the transport: close stream/socket and never write again."""
        if not self._dead:
            self._dead = True
            self._dead_reason = str(reason) if reason else "host transport failed"
        self._close_transport()

    def mark_dead(self, reason=None):
        """Public form used by the session daemon to invalidate a cached host."""
        self._mark_dead(reason or "host marked dead")

    def abort(self, reason=None):
        """Cross-thread retirement: kill our host process first, then close.

        A session worker may be blocked while the host never answers; closing
        the stream from the request thread could block on the reader's buffer
        lock.  Terminating the host process we spawned closes the peer socket
        ends and wakes the blocked reader (with the slice reader it also ends
        the wait at once).  Only this object's own process and recorded GX
        children are terminated (never by image name).
        """
        if not self._dead:
            self._dead = True
            self._dead_reason = str(reason) if reason else "host aborted"
        self._closed = True
        if self._proc is not None:
            try:
                if self._proc.poll() is None:
                    self._proc.kill()
                self._proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                self._stop_process()
        elif self._adopted and self._external_pid:
            self._terminate_adopted()
        self.cleanup_children()
        self._close_transport()
        self._remove_portfile()
        if self._log is not None:
            try:
                self._log.close()
            except OSError:
                pass
            self._log = None

    def _terminate_adopted(self):
        """Terminate the adopted host process (and its GX children) by PID."""
        pid = self._external_pid
        if not pid:
            return
        children = [(p, name) for p, name in _child_pids(pid)]
        if _pid_running(pid):
            _terminate_pid(pid)
        for child_pid, name in children:
            if _pid_running(child_pid):
                _terminate_pid(child_pid)

    def _close_transport(self):
        for name in ("_stream", "_sock"):
            obj = getattr(self, name, None)
            if obj is None:
                continue
            try:
                obj.close()
            except Exception:  # noqa: BLE001 - best effort close of a broken stream
                pass

    def _stop_process(self):
        if self._proc is None:
            return
        try:
            if self._proc.poll() is None:
                self._proc.kill()
        except OSError:
            pass

    def call(self, op, timeout=None, **fields):
        """Send one request and return the raw response dict (ok == true).

        A timeout or broken stream retires the host permanently: the request
        may have been executed by the host, but this client will never reuse
        a broken transport (a later call raises immediately without writing).
        A dead host process is detected during the wait (host-only kill).
        """
        if self._closed:
            raise HostError("host is closed")
        if self._dead:
            raise HostError("host is dead: %s" % (self._dead_reason or "transport failed"))
        req = {"op": op}
        req.update(fields)
        wait = op_timeout(op, timeout)
        try:
            self._send_request(req, wait)
            line = self._read_line(wait, op)
        except socket.timeout:
            self._mark_dead("timeout during %s after %.0fs" % (op, wait))
            raise Gx3Error("HOST_TIMEOUT", "%s timed out after %.0fs" % (op, wait),
                           stage="host", exit_code=EXIT_TIMEOUT,
                           details={"op": op, "timeout_s": wait,
                                    "outcome_unknown_possible": True})
        except HostError as exc:
            self._mark_dead(str(exc))
            raise
        except OSError as exc:
            self._mark_dead("I/O error during %s: %s" % (op, exc))
            raise HostError("host I/O error during %s: %s" % (op, exc))
        if not line:
            self._mark_dead("host exited during %s" % op)
            raise HostError("host exited during %s" % op)
        try:
            resp = json.loads(line.decode("utf-8"))
            if not isinstance(resp, dict):
                raise ValueError("response is not a JSON object")
        except ValueError as exc:
            self._mark_dead("host sent invalid JSON during %s: %s" % (op, exc))
            raise HostError("host sent invalid JSON during %s: %s" % (op, exc))
        if not resp.get("ok"):
            raise HostError("%s: %s" % (op, resp.get("error")))
        return resp

    def check(self, op, allow=(), timeout=None, **fields):
        """Call and raise GxError when hr < 0 or rc is non-zero (unless allowed)."""
        resp = self.call(op, timeout=timeout, **fields)
        hr = int(resp.get("hr", 0))
        rc = int(resp.get("rc", 0))
        if hr < 0:
            raise GxError(op, rc, hr, resp.get("data"))
        if rc != 0 and rc not in allow:
            raise GxError(op, rc, hr, resp.get("data"))
        data = resp.get("data")
        if op in ("open", "create", "attach"):
            self.snapshot_children()
        return {} if data is None else data

    def ping(self, timeout=10.0):
        return self.call("ping", timeout=timeout).get("data") or {}

    def _shutdown_request(self, timeout):
        """Ask the host to exit gracefully (only meaningful for hosts we own)."""
        try:
            self._send_request({"op": "shutdown"}, timeout)
            self._read_line(timeout, "shutdown")
            return True
        except (OSError, HostError, ValueError):
            return False

    def _wait_pid_exit(self, pid, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not _pid_running(pid):
                return True
            time.sleep(0.1)
        return not _pid_running(pid)

    def close(self):
        if self._closed:
            return
        self._closed = True
        owns_connection = (not self._external) or self._adopted
        if owns_connection and not self._dead:
            try:
                self._shutdown_request(op_timeout("shutdown"))
            except Exception:  # noqa: BLE001
                pass
        self._close_transport()
        if self._proc is not None and not getattr(self, "_external", False):
            try:
                # A dead transport is not waited on for the full graceful period.
                self._proc.wait(timeout=5 if self._dead else 30)
            except subprocess.TimeoutExpired:
                # kill only the host process this object spawned (never by image name)
                self._stop_process()
        elif self._adopted and self._external_pid:
            if not self._wait_pid_exit(self._external_pid, 5.0 if self._dead else 15.0):
                # shutdown did not end the adopted host: terminate it by PID
                # (and its GX children) so a re-attached host cannot be leaked.
                self._terminate_adopted()
        self.cleanup_children()
        self._remove_portfile()
        if self._log is not None:
            try:
                self._log.close()
            except OSError:
                pass
            self._log = None

    def snapshot_children(self):
        """Remember GX child PIDs of the host process we spawned."""
        if self._proc is not None:
            found = _child_pids(self._proc.pid)
            known = {pid for pid, _name in self.gx_children}
            for pid, name in found:
                if pid not in known:
                    self.gx_children.append((pid, name))
        return list(self.gx_children)

    def cleanup_children(self):
        """Terminate GX children of this host by PID if they outlived it.

        A hidden GX Works3 child can survive a hard host kill and keep the
        .gx3 file locked.  Only processes whose parent is this host's PID are
        candidates and they are terminated strictly by PID (never by image
        name).  Graceful ``shutdown`` normally exits them first.
        """
        if self._proc is None:
            return []
        if self._proc.poll() is None:
            self.snapshot_children()
        killed = []
        for pid, name in list(self.gx_children):
            if _pid_running(pid):
                if _terminate_pid(pid):
                    killed.append({"pid": pid, "name": name})
                else:
                    time.sleep(0.2)
        return killed


def _pid_alive(pid):
    return _pid_running(pid)


__all__ = ["Host", "HostError", "HostUnreachable", "GxError", "op_timeout",
           "DEFAULT_HOST_EXE", "ROOT", "INSTALL_DIR", "DEFAULT_TIMEOUTS",
           "DEFAULT_TIMEOUT", "EXIT_HOST_UNREACHABLE"]
