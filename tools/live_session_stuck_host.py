"""Live stuck-host timeout (U-16, M2): a real daemon + a host that NEVER answers.

The real ``Gxw3Host.exe`` (and its hidden GX Works3 child) is started by the
real session daemon on a work copy.  We then **suspend the host process**
(``NtSuspendProcess``) so the host truly never returns, issue a normal read
call with a short per-call timeout, and check that the daemon:

* answers its caller with ``HOST_TIMEOUT`` (exit code 124, ``outcome_unknown``,
  leave_state unknown, session state unknown, a ``call_id``);
* keeps ``ping`` / ``list`` answerable while the call is in flight and while
  the stuck host is being retired (they are unlocked ops);
* retires the stuck host process (and its recorded GX child) instead of
  deadlocking on the buffered stream, clears ``host_pid``, marks the session
  ``unknown`` and records the late completion (``recovered_after_timeout``);
* refuses to retry automatically (one call attempt only, copy sha unchanged);
* releases the project lock on ``close`` and can open the copy again with a
  **fresh host** that answers ``info``;
* leaves no daemon / lock / host / GX process behind.

Copies live under ``tests/work/live_stuck_host/<stamp>/``; source and copy
sha are compared before/after.  Run via ``gx3ctl.ps1`` with ``GX3CTL_ENTRY``.

Exit 0 only when every gating check passes; raw JSON is ``results.json``.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import sys
import threading
import time
from ctypes import wintypes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import host as host_mod, session, state  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402

SCRIPT_NAME = "live_session_stuck_host.py"
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_stuck_host", RUN)
RESULTS = os.path.join(WORK, "results.json")
SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
CALL_TIMEOUT = 0.5
GX_NAMES = ("gxw3.exe", "gxw3sim.exe", "gx sim", "gxsim", "gxw3host.exe")

_k32 = None


def _kernel32():
    """Lazy kernel32 binding (importable on any platform; used on Windows)."""
    global _k32
    if _k32 is None:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.GetExitCodeProcess.argtypes = [wintypes.HANDLE,
                                         ctypes.POINTER(wintypes.DWORD)]
        k.GetExitCodeProcess.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL
        _k32 = k
    return _k32


def pid_running(pid):
    """True only for a running process (OpenProcess alone is a false positive
    for a terminated process whose handle is still held elsewhere)."""
    if not pid:
        return False
    k = _kernel32()
    handle = k.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return False
    try:
        code = wintypes.DWORD(0)
        if not k.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == 259  # STILL_ACTIVE
    finally:
        k.CloseHandle(handle)


def suspend_process(pid):
    """Suspend every thread of ``pid`` (NtSuspendProcess); return NTSTATUS."""
    ntdll = ctypes.WinDLL("ntdll")
    ntdll.NtSuspendProcess.argtypes = [wintypes.HANDLE]
    ntdll.NtSuspendProcess.restype = ctypes.c_long
    k = _kernel32()
    handle = k.OpenProcess(0x0800 | 0x1000, False, int(pid))  # SUSPEND_RESUME|QUERY
    if not handle:
        raise OSError("OpenProcess(%s) failed: %s" % (pid, ctypes.get_last_error()))
    try:
        return int(ntdll.NtSuspendProcess(wintypes.HANDLE(handle)))
    finally:
        k.CloseHandle(handle)


def _toolhelp():
    """[(pid, ppid, name)] via Toolhelp snapshot (read-only, all processes)."""
    class PROC(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROC)]
    k.Process32FirstW.restype = wintypes.BOOL
    k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROC)]
    k.Process32NextW.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    snap = k.CreateToolhelp32Snapshot(0x2, 0)
    rows = []
    if snap in (None, 0, wintypes.HANDLE(-1).value):
        return rows
    try:
        entry = PROC()
        entry.dwSize = ctypes.sizeof(PROC)
        ok = k.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            rows.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID),
                         entry.szExeFile))
            ok = k.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k.CloseHandle(snap)
    return rows


def gx_named_processes():
    """GX/Gxw3Host-like processes visible right now."""
    rows = []
    for pid, _ppid, name in _toolhelp():
        low = name.lower()
        if any(key in low for key in GX_NAMES):
            rows.append({"pid": pid, "name": name})
    return rows


def wait_gone(pids, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        alive = [int(p) for p in pids if pid_running(p)]
        if not alive:
            return {"gone": True, "alive": [], "waited_s": round(time.time() - (deadline - timeout), 2)}
        time.sleep(0.2)
    alive = [int(p) for p in pids if pid_running(p)]
    return {"gone": not alive, "alive": alive,
            "waited_s": round(time.time() - (deadline - timeout), 2)}


def _exc_info(exc):
    return {"code": getattr(exc, "code", None),
            "exit_code": getattr(exc, "exit_code", None),
            "stage": getattr(exc, "stage", None),
            "message": str(exc)[:500],
            "details": getattr(exc, "details", None)}


def _row(sid):
    listed = session.request({"op": "list"})
    return next((r for r in (listed.get("sessions") or [])
                 if r.get("session_id") == sid), {})


def verdict(checks):
    failed = sorted(k for k, v in checks.items() if v is not True)
    return {"ok": not failed, "passed": sorted(k for k, v in checks.items()
                                               if v is True),
            "failed": failed}


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(), "script": SCRIPT_NAME,
               "engine": "GX Works3 1.130.0.1 / FX5U (hidden host, ui=2)",
               "call": {"method": "info", "timeout_s": CALL_TIMEOUT},
               "steps": {}}
    state.write_json(RESULTS, results)
    if not os.path.isfile(SAMPLE):
        results["blocked"] = "sample missing: %s" % SAMPLE
        state.write_json(RESULTS, results)
        print(json.dumps({"results": RESULTS, "blocked": True}))
        return 2
    steps = results["steps"]

    # The daemon must own its host (never reuse the wrapper host's port).
    os.environ.pop("GXW3HOST_PORT", None)
    os.environ.pop("GXW3HOST_TOKEN", None)
    copy = os.path.join(WORK, "project.gx3")
    shutil.copy2(SAMPLE, copy)
    results["source"] = SAMPLE
    results["copy_path"] = copy
    results["source_sha_before"] = state.sha256_file(SAMPLE)
    results["copy_sha_before"] = state.sha256_file(copy)
    steps["gx_before"] = gx_named_processes()
    results["before_pids"] = sorted(p["pid"] for p in steps["gx_before"])
    results["daemon_before"] = session.read_daemon()
    if results["daemon_before"]:
        steps["pre_stop"] = session.stop_daemon()

    daemon_pid = None
    sid = None
    host_pid = None
    gx_pids = []
    old_host_pid = None
    try:
        started = session.start_daemon(idle_timeout=240)
        steps["start"] = {k: v for k, v in started.items()
                          if k in ("started", "already_running", "pid", "port")}
        ping0 = session.request({"op": "ping"})
        daemon_pid = ping0.get("pid")
        steps["ping"] = {"pong": ping0.get("pong"), "pid": daemon_pid,
                         "host_pid": ping0.get("host_pid")}
        opened = session.request({"op": "open", "path": copy, "readonly": False})
        sid = opened["session_id"]
        host_pid = opened.get("host_pid")
        old_host_pid = host_pid
        steps["open"] = {k: opened.get(k) for k in
                         ("session_id", "project_path", "mode", "sha256",
                          "target", "state", "host_pid", "owner")}
        # wait until the GX child shows up and record its PID(s)
        deadline = time.time() + 10
        while time.time() < deadline:
            gx_pids = [int(p) for p, _name in host_mod._child_pids(host_pid)]
            if gx_pids:
                break
            time.sleep(0.1)
        gx_names = {str(p): name for p, name in host_mod._child_pids(host_pid)}
        steps["pids"] = {"host_pid": host_pid, "gx_children": gx_pids,
                         "gx_names": gx_names}
        base = session.request({"op": "call", "session_id": sid,
                                "method": "info", "kwargs": {}}, timeout=60.0)
        steps["baseline_info"] = {"ok": True,
                                  "plc_type": (base or {}).get("plc_type")}

        status = suspend_process(host_pid)
        steps["suspend"] = {"pid": host_pid, "ntstatus": status,
                            "host_running_after_suspend": pid_running(host_pid)}
        holder = {}

        def do_call():
            t0 = time.time()
            try:
                holder["data"] = session.request(
                    {"op": "call", "session_id": sid, "method": "info",
                     "kwargs": {}, "timeout": CALL_TIMEOUT}, timeout=60.0)
            except Gx3Error as exc:
                holder["error"] = exc
            except Exception as exc:  # noqa: BLE001
                holder["exception"] = {"type": type(exc).__name__,
                                       "message": str(exc)[:400]}
            holder["elapsed_s"] = round(time.time() - t0, 3)

        t0 = time.time()
        thread = threading.Thread(target=do_call, name="stuck-call", daemon=True)
        thread.start()
        pings = []
        lists = []
        while thread.is_alive() and time.time() - t0 < 45:
            p0 = time.time()
            try:
                p = session.request({"op": "ping"}, timeout=5.0)
                entry = {"ms": round((time.time() - p0) * 1000, 1),
                         "pong": p.get("pong"), "pid": p.get("pid"),
                         "host_pid": p.get("host_pid")}
                inflight = p.get("inflight") or []
                entry["inflight"] = [
                    {"session_id": s.get("session_id"), "state": s.get("state"),
                     "calls": [{"method": c.get("method"),
                                "phase": c.get("phase"),
                                "timed_out": c.get("timed_out")}
                               for c in (s.get("inflight") or {}).values()]}
                    for s in inflight]
                pings.append(entry)
            except Exception as exc:  # noqa: BLE001
                pings.append({"error": _exc_info(exc) if isinstance(exc, Gx3Error)
                              else {"type": type(exc).__name__, "message": str(exc)[:300]}})
            if len(pings) % 4 == 0:
                try:
                    l0 = time.time()
                    listed = session.request({"op": "list"}, timeout=5.0)
                    row = next((r for r in (listed.get("sessions") or [])
                                if r.get("session_id") == sid), {})
                    lists.append({"ms": round((time.time() - l0) * 1000, 1),
                                  "state": row.get("state"),
                                  "host_pid": row.get("host_pid"),
                                  "inflight": sorted(
                                      (c.get("call_id"), c.get("phase"),
                                       c.get("timed_out"))
                                      for c in (row.get("inflight") or {}).values())})
                except Exception as exc:  # noqa: BLE001
                    lists.append({"error": str(exc)[:300]})
            time.sleep(0.05)
        thread.join(60)
        steps["stuck_call"] = {"finished": not thread.is_alive(),
                               "elapsed_s": holder.get("elapsed_s"),
                               "error": _exc_info(holder["error"]) if "error" in holder else None,
                               "exception": holder.get("exception"),
                               "data": holder.get("data") if "data" in holder else None}
        steps["ping_while_stuck"] = {
            "count": len(pings), "all_pong": bool(pings) and all(p.get("pong") for p in pings),
            "max_ms": max((p.get("ms") or 0 for p in pings), default=None),
            "saw_inflight": any(p.get("inflight") for p in pings),
            "saw_timed_out": any(c.get("timed_out")
                                 for p in pings for s in (p.get("inflight") or [])
                                 for c in s.get("calls", [])),
            "samples": pings[:6] + pings[-3:]}
        steps["list_while_stuck"] = {
            "count": len(lists),
            "all_answered": bool(lists) and all("error" not in x for x in lists),
            "max_ms": max((x.get("ms") or 0 for x in lists), default=None),
            "states": sorted({x.get("state") for x in lists if x.get("state")}),
            "samples": lists[:4] + lists[-2:]}
        err = holder.get("error")
        steps["timeout_envelope"] = _exc_info(err) if err else None

        # wait for the worker's late completion to clear inflight / be recorded
        deadline = time.time() + 30
        row = _row(sid)
        while time.time() < deadline and row.get("inflight"):
            time.sleep(0.1)
            row = _row(sid)
        steps["session_after_timeout"] = {
            k: row.get(k) for k in ("session_id", "state", "host_pid", "inflight",
                                    "recovered_after_timeout", "skipped_calls",
                                    "lock_acquired")}
        ping_after = session.request({"op": "ping"})
        steps["ping_after"] = {"pong": ping_after.get("pong"),
                               "host_pid": ping_after.get("host_pid"),
                               "sessions": ping_after.get("sessions")}
        results["host_gone"] = wait_gone([old_host_pid], timeout=15)
        results["gx_gone"] = wait_gone(gx_pids, timeout=15)
        steps["host_after"] = {"pid": old_host_pid, "running": pid_running(old_host_pid)}
        # recovery: close the unknown session (releases lock), then open fresh
        closed = session.request({"op": "close", "session_id": sid})
        steps["close"] = closed
        sid = None
        sha_mid = state.sha256_file(copy)
        results["copy_sha_after_timeout"] = sha_mid
        reopened = session.request({"op": "open", "path": copy, "readonly": False})
        sid = reopened["session_id"]
        new_host_pid = reopened.get("host_pid")
        fresh = session.request({"op": "call", "session_id": sid,
                                 "method": "info", "kwargs": {}}, timeout=60.0)
        steps["reopen"] = {"session_id": sid, "host_pid": new_host_pid,
                           "fresh_host": bool(new_host_pid)
                           and new_host_pid != old_host_pid,
                           "info_ok": bool((fresh or {}).get("plc_type"))}
        results["new_host_pid"] = new_host_pid
    except Exception as exc:  # noqa: BLE001
        steps["error"] = _exc_info(exc) if isinstance(exc, Gx3Error) else {
            "type": type(exc).__name__, "message": str(exc)[:500]}
    finally:
        # kill any still-alive host/GX PID we recorded (strictly by PID)
        killed = []
        for pid in [p for p in [old_host_pid] + list(gx_pids) if p]:
            try:
                if pid_running(pid) and host_mod._terminate_pid(pid):
                    killed.append(int(pid))
            except Exception:  # noqa: BLE001
                pass
        if killed:
            steps["finally_killed_pids"] = killed
        try:
            steps["close_all"] = session.request({"op": "close", "all": True})
        except Exception as exc:  # noqa: BLE001
            steps["close_all_error"] = str(exc)[:200]
        try:
            steps["stop"] = session.stop_daemon()
        except Exception as exc:  # noqa: BLE001
            steps["stop_error"] = str(exc)[:200]
        results["daemon_after"] = session.read_daemon()
        try:
            results["locks_after"] = os.listdir(session.locks_dir())
        except Exception:  # noqa: BLE001
            results["locks_after"] = []
        results["host_pid_running_after"] = bool(old_host_pid and pid_running(old_host_pid))
        results["gx_pids_running_after"] = [
            p for p in gx_pids if pid_running(p)]
        results["gx_after"] = gx_named_processes()
        before_pids = set(results.get("before_pids") or [])
        results["gx_leftover_pids"] = sorted(
            p["pid"] for p in results["gx_after"] if p["pid"] not in before_pids)
        results["copy_sha_after"] = state.sha256_file(copy)
        results["source_sha_after"] = state.sha256_file(SAMPLE)
        checks = {
            "daemon_started": bool(steps.get("start", {}).get("started")),
            "open_ok": bool(steps.get("open", {}).get("session_id")),
            "baseline_info_ok": bool(steps.get("baseline_info", {}).get("ok")),
            "suspend_ok": steps.get("suspend", {}).get("ntstatus") == 0,
            "call_finished": bool(steps.get("stuck_call", {}).get("finished")),
            "host_timeout_124": bool(steps.get("timeout_envelope"))
            and steps["timeout_envelope"].get("code") == "HOST_TIMEOUT"
            and steps["timeout_envelope"].get("exit_code") == 124,
            "timeout_outcome_unknown": bool(steps.get("timeout_envelope"))
            and (steps["timeout_envelope"].get("details") or {}).get("outcome")
            == "outcome_unknown"
            and (steps["timeout_envelope"].get("details") or {}).get("leave_state")
            == {"modified": "unknown", "compiled": "unknown"},
            "call_id_recorded": bool(steps.get("timeout_envelope"))
            and bool((steps["timeout_envelope"].get("details") or {}).get("call_id")),
            "ping_while_stuck_answered": bool(steps.get("ping_while_stuck", {}).get("all_pong")),
            "ping_saw_timed_out": bool(steps.get("ping_while_stuck", {}).get("saw_timed_out")),
            "list_while_stuck_answered": bool(steps.get("list_while_stuck", {}).get("all_answered")),
            "session_state_unknown": steps.get("session_after_timeout", {}).get("state") == "unknown",
            "row_host_pid_cleared": steps.get("session_after_timeout", {}).get("host_pid") is None,
            "late_completion_recorded": bool(
                steps.get("session_after_timeout", {}).get("recovered_after_timeout")),
            "daemon_ping_no_host": steps.get("ping_after", {}).get("pong") is True
            and steps.get("ping_after", {}).get("host_pid") is None,
            "old_host_gone": bool(results.get("host_gone", {}).get("gone"))
            and not results.get("host_pid_running_after"),
            "gx_children_gone": bool(results.get("gx_gone", {}).get("gone"))
            and not results.get("gx_pids_running_after"),
            "close_released_lock": "closed" in (steps.get("close") or {}),
            "fresh_host_reopen": bool(steps.get("reopen", {}).get("fresh_host"))
            and bool(steps.get("reopen", {}).get("info_ok"))
            and bool(steps.get("reopen", {}).get("host_pid")),
            "copy_unchanged": results.get("copy_sha_after") == results.get("copy_sha_before"),
            "source_unchanged": results.get("source_sha_after") == results.get("source_sha_before"),
            "daemon_stopped": results.get("daemon_after") is None,
            "no_locks_left": not results.get("locks_after"),
            "no_new_gx_process_left": not results.get("gx_leftover_pids"),
        }
        results["checks"] = checks
        results["verdict"] = verdict(checks)
        state.write_json(RESULTS, results)
        state.write_json(os.path.join(ROOT, "tests", "work", "live_stuck_host",
                                      "results.json"), results)
    print(json.dumps({"results": RESULTS, "ok": results.get("verdict", {}).get("ok"),
                      "failed": results.get("verdict", {}).get("failed"),
                      "keys": sorted(results["steps"])}, ensure_ascii=False))
    return 0 if results.get("verdict", {}).get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
