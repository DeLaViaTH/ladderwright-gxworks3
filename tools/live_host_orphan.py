"""Live U-16 residuals: host-only kill detection + orphan host re-attach.

Phase A (host-only kill): kill ONLY the daemon-owned ``Gxw3Host.exe`` while
its hidden GX child still holds the inherited socket.  The daemon's next call
must detect the dead host process immediately and answer ``OUTCOME_UNKNOWN``
(exit 1) well before the per-call timeout (20 s), retire the host, reap the
GX child by recorded PID, and keep the file unchanged.  Close releases the
lock and daemon stop leaves nothing behind.

Phase B (orphan host re-attach): start a daemon, open a copy, kill ONLY the
daemon process (not the host).  The reconnectable ``--reaccept`` host stays
alive and listening; the next daemon must adopt it: same host PID, the old
session id is usable again (``call info`` works on the still-open project),
the writer lock is re-acquired, and close/stop release everything.  The
sanitized ``recovered.stale_daemon`` must not expose the host token.

Run via ``gx3ctl.ps1`` with ``GX3CTL_ENTRY=tools\\live_host_orphan.py``.
Results: ``tests/work/live_host_orphan/<stamp>/results.json``.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import host as host_mod, session, state  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402

SCRIPT_NAME = "live_host_orphan.py"
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_host_orphan", RUN)
RESULTS = os.path.join(WORK, "results.json")
SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
ENGINE = "GX Works3 1.130.0.1 / FX5U (hidden host, connection mode --reaccept)"


def sha(path):
    return state.sha256_file(path) if os.path.isfile(path) else None


def alive(pid):
    return bool(pid) and host_mod._pid_running(pid)


def wait_gone(pids, timeout=10.0):
    pids = [p for p in pids if p]
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not any(alive(p) for p in pids):
            return True
        time.sleep(0.1)
    return not any(alive(p) for p in pids)


def call(sid, method, timeout=60.0, **kwargs):
    return session.request({"op": "call", "session_id": sid, "method": method,
                            "kwargs": kwargs, "timeout": timeout}, full=True)


def err_info(exc):
    return {"code": getattr(exc, "code", None),
            "exit_code": getattr(exc, "exit_code", None),
            "stage": getattr(exc, "stage", None),
            "message": str(exc)[:400],
            "details": getattr(exc, "details", None)}


def row_of(sid):
    for row in session.request({"op": "list"}).get("sessions", []):
        if row.get("session_id") == sid:
            return row
    return {}


def raw_registry():
    try:
        with open(session.daemon_path(), encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def phase_a_host_only_kill(results):
    steps = results["steps"]
    checks = results["checks"]
    copy = os.path.join(WORK, "host_only_kill.gx3")
    shutil.copy2(SAMPLE, copy)
    source_sha = sha(SAMPLE)
    before = sha(copy)
    results["source_sha_before"] = source_sha
    if session.read_daemon():
        steps["a_pre_stop"] = session.stop_daemon()
    started = session.start_daemon(idle_timeout=300)
    steps["a_start"] = {k: started.get(k) for k in ("started", "pid", "port")}
    daemon_pid = started.get("pid")
    opened = session.request({"op": "open", "path": copy, "readonly": False})
    sid = opened["session_id"]
    host_pid = opened.get("host_pid")
    lock = session._lock_path(copy)
    reg = raw_registry() or {}
    endpoint = reg.get("host_endpoint") or {}
    steps["a_open"] = {"session_id": sid, "host_pid": host_pid,
                       "daemon_pid": daemon_pid,
                       "host_endpoint_present": bool(endpoint),
                       "endpoint_port": endpoint.get("port"),
                       "daemon_json_has_token": "token" in reg,
                       "host_token_present": bool(endpoint.get("token")),
                       "lock_exists": os.path.isfile(lock),
                       "copy_sha": before}
    # wait for the hidden GX child and remember its PID
    children = []
    deadline = time.time() + 10.0
    while time.time() < deadline:
        children = [int(p) for p, _n in host_mod._child_pids(host_pid)]
        if children:
            break
        time.sleep(0.1)
    steps["a_children"] = children
    # A1: kill ONLY the host process (the GX child still holds the socket)
    killed_host = host_mod._terminate_pid(host_pid)
    host_gone = wait_gone([host_pid], timeout=5.0)
    child_alive_after_host_kill = alive(children[0]) if children else None
    t0 = time.time()
    try:
        call(sid, "info", timeout=20.0)
        error = {"unexpected": "accepted"}
    except Gx3Error as exc:
        error = err_info(exc)
    elapsed = round(time.time() - t0, 3)
    row = row_of(sid)
    ping = session.request({"op": "ping"})
    children_gone = wait_gone(children, timeout=10.0)
    steps["a_host_kill"] = {
        "killed_host": bool(killed_host), "host_gone": host_gone,
        "child_alive_after_host_kill": child_alive_after_host_kill,
        "call_error": error, "call_elapsed_s": elapsed,
        "row": {k: row.get(k) for k in ("session_id", "state", "host_pid",
                                        "readonly", "lock_acquired")},
        "ping": {k: ping.get(k) for k in ("pong", "host_pid", "sessions")},
        "children_gone": children_gone,
        "lock_still_held": os.path.isfile(lock),
        "copy_sha": sha(copy)}
    checks.update({
        "a_host_only_kill_returned_ok": bool(killed_host) and host_gone,
        "a_child_alive_after_host_kill": child_alive_after_host_kill is True,
        "a_call_outcome_unknown": error.get("code") == "OUTCOME_UNKNOWN",
        "a_call_exit1": error.get("exit_code") == 1,
        "a_call_fast": elapsed < 5.0,
        "a_row_unknown": row.get("state") == "unknown",
        "a_row_host_pid_cleared": row.get("host_pid") is None,
        "a_ping_host_pid_cleared": ping.get("host_pid") is None,
        "a_children_reaped": children_gone,
        "a_lock_kept_while_open": os.path.isfile(lock),
        "a_file_unchanged": sha(copy) == before,
        "a_source_unchanged": sha(SAMPLE) == source_sha,
    })
    closed = session.request({"op": "close", "session_id": sid})
    lock_after_close = os.path.isfile(lock)
    stopped = session.stop_daemon()
    daemon_gone = wait_gone([daemon_pid], timeout=10.0)
    steps["a_close"] = {"closed": closed.get("closed"),
                        "lock_after_close": lock_after_close,
                        "stopped": stopped.get("stopped"),
                        "daemon_gone": daemon_gone,
                        "daemon_after": session.read_daemon()}
    checks.update({
        "a_close_released_lock": not lock_after_close,
        "a_closed_session": closed.get("closed") == [sid],
        "a_daemon_stopped": daemon_gone and session.read_daemon() is None,
    })


def phase_b_orphan_reattach(results):
    steps = results["steps"]
    checks = results["checks"]
    copy = os.path.join(WORK, "orphan_reattach.gx3")
    shutil.copy2(SAMPLE, copy)
    source_sha = sha(SAMPLE)
    before = sha(copy)
    if session.read_daemon():
        steps["b_pre_stop"] = session.stop_daemon()
    started = session.start_daemon(idle_timeout=300)
    daemon_pid = started.get("pid")
    opened = session.request({"op": "open", "path": copy, "readonly": False})
    sid = opened["session_id"]
    host_pid = opened.get("host_pid")
    lock = session._lock_path(copy)
    reg = raw_registry() or {}
    endpoint = dict(reg.get("host_endpoint") or {})
    children = []
    deadline = time.time() + 10.0
    while time.time() < deadline:
        children = [int(p) for p, _n in host_mod._child_pids(host_pid)]
        if children:
            break
        time.sleep(0.1)
    steps["b_start_open"] = {
        "daemon_pid": daemon_pid, "session_id": sid, "host_pid": host_pid,
        "host_children": children, "host_endpoint_present": bool(endpoint),
        "host_port": endpoint.get("port"),
        "host_token_present": bool(endpoint.get("token")),
        "lock_exists": os.path.isfile(lock),
        "copy_sha": before}
    # B1: kill ONLY the daemon process; the listening host stays alive.
    killed_daemon = host_mod._terminate_pid(daemon_pid)
    daemon_gone = wait_gone([daemon_pid], timeout=10.0)
    time.sleep(1.0)  # let the host notice the client EOF and return to accept()
    host_still_alive = alive(host_pid)
    steps["b_daemon_killed"] = {
        "killed_daemon": bool(killed_daemon), "daemon_gone": daemon_gone,
        "host_still_alive": host_still_alive,
        "lock_still_exists": os.path.isfile(lock),
        "daemon_json_still_exists": os.path.exists(session.daemon_path()),
        "copy_sha": sha(copy), "read_daemon": session.read_daemon()}
    # B2: a new daemon must adopt the orphan host + session.
    started2 = session.start_daemon(idle_timeout=300)
    recovered = started2.get("recovered") or {}
    reattach = recovered.get("host_reattach") or {}
    reg2 = raw_registry() or {}
    rows2 = reg2.get("sessions") or []
    row_reg = next((r for r in rows2 if r.get("session_id") == sid), {})
    steps["b_restart"] = {
        "started": {k: started2.get(k) for k in ("started", "pid", "port")},
        "recovered_keys": sorted(recovered),
        "host_reattach": reattach,
        "stale_daemon_has_token": "token" in (recovered.get("stale_daemon") or {}),
        "stale_endpoint_token_present": "token" in
        ((recovered.get("stale_daemon") or {}).get("host_endpoint") or {}),
        "registry_host_pid": reg2.get("host_pid"),
        "registry_host_endpoint_present": bool(reg2.get("host_endpoint")),
        "registry_session": {k: row_reg.get(k) for k in
                             ("session_id", "state", "host_pid", "mode",
                              "host_project_id", "lock_acquired")},
        "lock_exists": os.path.isfile(lock),
        "copy_sha": sha(copy)}
    info_ok = False
    info_error = None
    try:
        info_resp = call(sid, "info", timeout=60.0)
        info_ok = bool(info_resp.get("ok")) and bool(info_resp.get("data"))
    except Gx3Error as exc:
        info_error = err_info(exc)
    row_after_call = row_of(sid)
    steps["b_call"] = {"info_ok": info_ok, "info_error": info_error,
                       "row": {k: row_after_call.get(k) for k in
                               ("session_id", "state", "host_pid")},
                       "copy_sha": sha(copy)}
    checks.update({
        "b_daemon_killed": bool(killed_daemon) and daemon_gone,
        "b_host_survived_daemon_kill": host_still_alive,
        "b_lock_survived": steps["b_daemon_killed"]["lock_still_exists"],
        "b_restart_reattached": reattach.get("reattached") is True,
        "b_reattach_same_host_pid": reattach.get("host_pid") == host_pid,
        "b_reattach_session_listed": sid in (reattach.get("sessions") or []),
        "b_reattach_state_open": (reattach.get("states") or {}).get(sid) == "open",
        "b_registry_host_pid_same": reg2.get("host_pid") == host_pid,
        "b_registry_session_present": bool(row_reg),
        "b_registry_host_project_id": bool(row_reg.get("host_project_id")),
        "b_lock_reacquired": os.path.isfile(lock),
        "b_stale_daemon_token_stripped": not (
            ("token" in (recovered.get("stale_daemon") or {}))
            or ("token" in ((recovered.get("stale_daemon") or {}).get("host_endpoint") or {}))),
        "b_call_info_after_reattach": info_ok,
        "b_row_open_after_call": row_after_call.get("state") == "open",
        "b_file_unchanged": sha(copy) == before,
        "b_source_unchanged": sha(SAMPLE) == source_sha,
    })
    # B3: close releases the lock; stop reaps the adopted host.
    closed = session.request({"op": "close", "session_id": sid})
    lock_after_close = os.path.isfile(lock)
    stopped = session.stop_daemon()
    host_gone = wait_gone([host_pid], timeout=15.0)
    children_gone = wait_gone(children, timeout=10.0)
    steps["b_close_stop"] = {
        "closed": closed.get("closed"), "lock_after_close": lock_after_close,
        "stopped": stopped.get("stopped"), "host_gone": host_gone,
        "children_gone": children_gone, "daemon_after": session.read_daemon(),
        "copy_sha": sha(copy)}
    checks.update({
        "b_close_released_lock": not lock_after_close,
        "b_closed_session": closed.get("closed") == [sid],
        "b_host_exited_after_stop": host_gone,
        "b_children_exited": children_gone,
        "b_daemon_gone": session.read_daemon() is None,
        "b_copy_unchanged_end": sha(copy) == before,
        "b_source_unchanged_end": sha(SAMPLE) == source_sha,
    })


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(), "script": SCRIPT_NAME, "engine": ENGINE,
               "source": SAMPLE, "steps": {}, "checks": {}}
    state.write_json(RESULTS, results)
    if not os.path.isfile(SAMPLE):
        results["blocked"] = "sample missing: %s" % SAMPLE
        state.write_json(RESULTS, results)
        print(json.dumps({"results": RESULTS, "blocked": True}))
        return 2
    try:
        phase_a_host_only_kill(results)
    except Exception as exc:  # noqa: BLE001
        results["steps"]["a_error"] = {"type": type(exc).__name__,
                                       "message": str(exc)[:600],
                                       "trace": traceback.format_exc()[-1500:]}
        try:
            if session.read_daemon():
                session.stop_daemon()
        except Exception:  # noqa: BLE001
            pass
    state.write_json(RESULTS, results)
    try:
        phase_b_orphan_reattach(results)
    except Exception as exc:  # noqa: BLE001
        results["steps"]["b_error"] = {"type": type(exc).__name__,
                                       "message": str(exc)[:600],
                                       "trace": traceback.format_exc()[-1500:]}
        try:
            if session.read_daemon():
                session.stop_daemon()
        except Exception:  # noqa: BLE001
            pass
    finally:
        try:
            if session.read_daemon():
                session.stop_daemon()
        except Exception:  # noqa: BLE001
            pass
    results["locks_after"] = (os.listdir(session.locks_dir())
                              if os.path.isdir(session.locks_dir()) else [])
    results["daemon_after"] = session.read_daemon()
    checks = results["checks"]
    checks["clean_daemon"] = results["daemon_after"] is None
    checks["clean_locks"] = not [n for n in results["locks_after"]
                                 if n.endswith(".lock")]
    failed = sorted(k for k, v in checks.items() if v is not True)
    results["verdict"] = {"ok": not failed, "failed": failed,
                          "passed": sorted(k for k, v in checks.items()
                                           if v is True)}
    results["finished"] = state.now_iso()
    state.write_json(RESULTS, results)
    state.write_json(os.path.join(ROOT, "tests", "work", "live_host_orphan",
                                  "results.json"), results)
    print(json.dumps({"results": RESULTS,
                      "ok": results["verdict"]["ok"],
                      "failed": failed,
                      "passed": len(results["verdict"]["passed"]),
                      "keys": sorted(results["steps"])}, ensure_ascii=False))
    return 0 if results["verdict"]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
