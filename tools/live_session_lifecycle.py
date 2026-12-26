"""Live U-16 session closure (M2): whitelist, host death, lock leak, restart.

Phases on copies under ``tests/work/live_session_lifecycle/<stamp>/``; the
sample archive is never modified and no real PLC is involved.

A. **Daemon method whitelist.**  A raw daemon ``call`` with ``method="close"``
   must be refused ``INVALID_INPUT`` (never reach ``Project.close``): the
   session row stays ``open``, the per-project lock file stays, the host stays,
   a legitimate ``info`` still works.
B. **Host death during a call.**  Kill the daemon-owned host process (never by
   image name), then call ``info``: the daemon must answer ``OUTCOME_UNKNOWN``
   (exit 1), mark the row ``unknown``, clear the dead ``host_pid`` from
   ``ping``/registry, keep the project lock with the still-open row, and the
   next ``open`` must create a fresh host that answers ``info``.
C. **GX3_ATTACH lock leak.**  With a visible GX GUI project A (``ui=0``, opened
   by our own host) and the daemon started with ``GX3_ATTACH=1``, a non-readonly
   daemon ``open`` attaches read-only.  The row must record ``readonly=true``
   AND ``lock_acquired=true``; close must release the lock (the old bug leaked
   it because close keyed on ``project.readonly``).

Run via ``gx3ctl.ps1`` with ``GX3CTL_ENTRY=tools\\live_session_lifecycle.py``.
Results: ``tests/work/live_session_lifecycle/<stamp>/results.json`` (and the
rolling ``results.json`` under that work parent); exit 0 only when every
gating check passes.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import sys
import time
from ctypes import wintypes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import host as host_mod, session, state  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402
from gxw3ctl.host import Host  # noqa: E402

SCRIPT_NAME = "live_session_lifecycle.py"
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_session_lifecycle", RUN)
RESULTS = os.path.join(WORK, "results.json")
SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
ENGINE = "GX Works3 1.130.0.1 / FX5U (hidden host ui=2; visible host ui=0 for attach)"


def sha(path):
    return state.sha256_file(path) if os.path.isfile(path) else None


def pid_alive(pid):
    """True only for a running process (GetExitCodeProcess == STILL_ACTIVE)."""
    if not pid:
        return False
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return False
    try:
        code = wintypes.DWORD(0)
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == 259
    finally:
        kernel32.CloseHandle(handle)


def wait_gone(pids, timeout=10.0):
    pids = [p for p in pids if p]
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not any(pid_alive(p) for p in pids):
            return True
        time.sleep(0.2)
    return not any(pid_alive(p) for p in pids)


def row_of(sid):
    for row in session.request({"op": "list"}).get("sessions", []):
        if row.get("session_id") == sid:
            return row
    return {}


def call(sid, method, timeout=120.0, **kwargs):
    payload = {"op": "call", "session_id": sid, "method": method,
               "kwargs": kwargs, "timeout": timeout}
    return session.request(payload, full=True)


def err_info(exc):
    return {"code": getattr(exc, "code", None),
            "exit_code": getattr(exc, "exit_code", None),
            "stage": getattr(exc, "stage", None),
            "message": str(exc)[:400],
            "details": getattr(exc, "details", None)}


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(), "script": SCRIPT_NAME, "engine": ENGINE,
               "source": SAMPLE, "source_sha_before": sha(SAMPLE),
               "steps": {}, "checks": {}}
    state.write_json(RESULTS, results)
    if not os.path.isfile(SAMPLE):
        results["blocked"] = "sample missing: %s" % SAMPLE
        state.write_json(RESULTS, results)
        print(json.dumps({"results": RESULTS, "blocked": True}))
        return 2
    steps = results["steps"]
    checks = results["checks"]
    copy_a = os.path.join(WORK, "copy_a.gx3")
    copy_attach = os.path.join(WORK, "copy_attach.gx3")
    shutil.copy2(SAMPLE, copy_a)
    shutil.copy2(SAMPLE, copy_attach)
    results["copy_a"] = copy_a
    results["copy_attach"] = copy_attach
    visible_host = visible_gx = visible_project = None
    visible_pids = []
    try:
        if session.read_daemon():
            steps["pre_stop"] = session.stop_daemon()

        # ---------- A: whitelist + B: host death + fresh host ----------
        started = session.start_daemon(idle_timeout=300)
        steps["start"] = {k: started.get(k) for k in
                          ("started", "pid", "port", "recovered")}
        opened = session.request({"op": "open", "path": copy_a, "readonly": False})
        sid = opened["session_id"]
        host_pid = opened.get("host_pid")
        lock_a = session._lock_path(copy_a)
        deadline = time.time() + 10
        gx_pids = []
        while time.time() < deadline:
            gx_pids = [int(p) for p, _n in host_mod._child_pids(host_pid)]
            if gx_pids:
                break
            time.sleep(0.1)
        steps["open"] = {"session_id": sid, "host_pid": host_pid,
                         "gx_children": gx_pids, "mode": opened.get("mode"),
                         "lock_exists": os.path.isfile(lock_a),
                         "copy_sha": sha(copy_a)}
        # A. raw whitelist refusal
        try:
            call(sid, "close")
            refused = {"unexpected": "accepted"}
        except Gx3Error as exc:
            refused = err_info(exc)
        row_after_refusal = row_of(sid)
        info_ok = False
        try:
            info_resp = call(sid, "info")
            info_ok = bool(info_resp.get("ok"))
        except Gx3Error as exc:
            info_resp = {"error": err_info(exc)}
        steps["whitelist"] = {
            "refusal": refused, "row": {k: row_after_refusal.get(k) for k in
                                        ("session_id", "state", "host_pid",
                                         "readonly", "lock_acquired")},
            "lock_still_held": os.path.isfile(lock_a),
            "info_after_refusal_ok": info_ok,
            "copy_sha": sha(copy_a),
        }
        checks.update({
            "whitelist_refused_invalid_input": refused.get("code") == "INVALID_INPUT",
            "whitelist_refused_exit2": refused.get("exit_code") == 2,
            "whitelist_session_still_open": row_after_refusal.get("state") == "open",
            "whitelist_lock_still_held": os.path.isfile(lock_a),
            "whitelist_info_still_works": info_ok,
            "whitelist_file_unchanged": sha(copy_a) == results["source_sha_before"],
        })

        # B. host-tree death during a read call.  Kill the host and its GX
        # child: the hidden GX child inherits the host connection, so killing
        # only the host leaves the daemon socket open until a timeout.
        killed_host = host_mod._terminate_pid(host_pid)
        killed_children = [pid for pid in gx_pids
                           if host_mod._terminate_pid(pid)]
        host_gone = wait_gone([host_pid] + gx_pids, timeout=5.0)
        death_error = None
        try:
            death_resp = call(sid, "info", timeout=20.0)
            death_error = {"unexpected_ok": True, "result": str(death_resp)[:300]}
        except Gx3Error as exc:
            death_error = err_info(exc)
        row_after_death = row_of(sid)
        ping_after = session.request({"op": "ping"})
        children_gone = wait_gone(gx_pids, timeout=10.0)
        steps["host_death"] = {
            "killed_host": bool(killed_host), "killed_children": killed_children,
            "host_gone": host_gone, "call": death_error,
            "row": {k: row_after_death.get(k) for k in
                    ("session_id", "state", "host_pid", "readonly",
                     "lock_acquired", "_host_pid")},
            "ping": {k: ping_after.get(k) for k in
                     ("pong", "host_pid", "sessions")},
            "gx_children_gone": children_gone,
            "lock_still_held": os.path.isfile(lock_a),
            "copy_sha": sha(copy_a),
        }
        checks.update({
            "host_death_killed": bool(killed_host),
            "host_death_call_outcome_unknown": death_error.get("code") == "OUTCOME_UNKNOWN",
            "host_death_call_exit1": death_error.get("exit_code") == 1,
            "host_death_row_unknown": row_after_death.get("state") == "unknown",
            "host_death_row_pid_cleared": row_after_death.get("host_pid") is None,
            "host_death_ping_pid_cleared": ping_after.get("host_pid") is None,
            "host_death_lock_kept": os.path.isfile(lock_a),
            "host_death_gx_children_gone": children_gone,
            "host_death_file_unchanged": sha(copy_a) == results["source_sha_before"],
        })

        # close releases the lock; a fresh open creates a new host
        closed = session.request({"op": "close", "session_id": sid})
        lock_after_close = os.path.isfile(lock_a)
        fresh = session.request({"op": "open", "path": copy_a, "readonly": False})
        sid2 = fresh["session_id"]
        fresh_host = fresh.get("host_pid")
        fresh_info = call(sid2, "info")
        session.request({"op": "close", "session_id": sid2})
        steps["fresh"] = {
            "closed": closed.get("closed"), "lock_after_close": lock_after_close,
            "fresh_session": sid2, "fresh_host_pid": fresh_host,
            "fresh_host_distinct": fresh_host != host_pid,
            "info_ok": bool(fresh_info.get("ok")),
        }
        checks.update({
            "close_released_lock": not lock_after_close,
            "fresh_host_created": bool(fresh_host) and fresh_host != host_pid,
            "fresh_info_ok": bool(fresh_info.get("ok")),
        })
        steps["stop_after_b"] = session.stop_daemon()
        fresh_host_gone_after_stop = wait_gone([fresh_host], timeout=10.0)
        time.sleep(0.5)
        results["daemon_after_b"] = session.read_daemon()
        checks["fresh_host_stopped_with_daemon"] = fresh_host_gone_after_stop

        # ---------- C: GX3_ATTACH (non-readonly open returns readonly) ----
        visible_host = Host(use_env_port=False,
                            log=os.path.join(WORK, "visible_host.log"))
        visible_gx = GxWorks3(host=visible_host)
        visible_project = visible_gx.open(copy_attach, readonly=True,
                                          timeout=120, ui=0)
        visible_pids = [pid for pid, _n in host_mod._child_pids(visible_host.pid)]
        visible_host.snapshot_children()
        visible_pids = [int(p) for p, _n in visible_host.gx_children]
        steps["visible"] = {
            "host_pid": visible_host.pid, "gx_children": visible_pids,
            "attached": bool(visible_project.attached),
            "readonly": bool(visible_project.readonly),
        }
        # Give the visible GUI project a moment to finish opening before attach.
        deadline = time.time() + 8.0
        while time.time() < deadline and not visible_pids:
            visible_pids = [int(p) for p, _n in host_mod._child_pids(visible_host.pid)]
            time.sleep(0.2)
        time.sleep(1.0)

        old_attach = os.environ.get("GX3_ATTACH")
        os.environ["GX3_ATTACH"] = "1"
        try:
            started_c = session.start_daemon(idle_timeout=300)
        finally:
            if old_attach is None:
                os.environ.pop("GX3_ATTACH", None)
            else:
                os.environ["GX3_ATTACH"] = old_attach
        steps["start_attach"] = {k: started_c.get(k) for k in
                                 ("started", "pid", "port", "recovered")}
        attach_row = session.request({"op": "open", "path": copy_attach,
                                      "readonly": False})
        attach_sid = attach_row["session_id"]
        lock_c = session._lock_path(copy_attach)
        attach_info_ok = False
        try:
            attach_info = call(attach_sid, "info")
            attach_info_ok = bool(attach_info.get("ok"))
        except Gx3Error as exc:
            attach_info = {"error": err_info(exc)}
        row_attach = row_of(attach_sid)
        lock_during_attach = os.path.isfile(lock_c)
        closed_c = session.request({"op": "close", "session_id": attach_sid})
        lock_after_c = os.path.isfile(lock_c)
        steps["attach"] = {
            "session_id": attach_sid, "row": {k: row_attach.get(k) for k in
                                              ("session_id", "state", "mode",
                                               "readonly", "lock_acquired",
                                               "host_pid", "target")},
            "lock_exists_during_open": lock_during_attach,
            "info_ok": attach_info_ok,
            "closed": closed_c.get("closed"),
            "lock_after_close": lock_after_c,
        }
        checks.update({
            "attach_open_returned_readonly": attach_row.get("readonly") is True,
            "attach_open_recorded_lock": attach_row.get("lock_acquired") is True,
            "attach_idle_lock_file_exists": lock_during_attach,
            "attach_row_mode_readonly": attach_row.get("mode") == "readonly",
            "attach_info_ok": attach_info_ok,
            "attach_close_released_lock": not lock_after_c,
        })
        steps["stop_after_c"] = session.stop_daemon()
        if visible_project is not None:
            try:
                visible_project.close()
            except Exception as exc:  # noqa: BLE001
                steps["visible_close_error"] = str(exc)[:200]
        if visible_gx is not None:
            try:
                visible_gx.close()
            except Exception:  # noqa: BLE001
                pass
        if visible_host is not None:
            try:
                visible_host.close()
            except Exception as exc:  # noqa: BLE001
                steps["visible_host_close_error"] = str(exc)[:200]
        visible_host_gone = wait_gone([visible_host.pid if visible_host else None]
                                      + visible_pids, timeout=10.0)
        checks["visible_cleanup"] = bool(visible_host_gone)
    except Exception as exc:  # noqa: BLE001
        steps["error"] = {"type": type(exc).__name__, "message": str(exc)[:500],
                          "code": getattr(exc, "code", None)}
    finally:
        try:
            if session.read_daemon():
                steps["stop_final"] = session.stop_daemon()
        except Exception as exc:  # noqa: BLE001
            steps["stop_final_error"] = str(exc)[:200]
        try:
            for proj in (visible_project,):
                if proj is not None:
                    try:
                        proj.close()
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001
            pass
        try:
            if visible_gx is not None:
                visible_gx.close()
            if visible_host is not None:
                visible_host.close()
        except Exception:  # noqa: BLE001
            pass
        results["daemon_after"] = session.read_daemon()
        try:
            results["locks_after"] = os.listdir(session.locks_dir())
        except Exception:  # noqa: BLE001
            results["locks_after"] = []
        results["source_sha_after"] = sha(SAMPLE)
        checks["source_unchanged"] = results["source_sha_after"] == results["source_sha_before"]
        checks["daemon_stopped"] = results["daemon_after"] is None
        checks["no_locks_left"] = not results["locks_after"]
        failed = sorted(k for k, v in checks.items() if v is not True)
        results["verdict"] = {"ok": not failed, "failed": failed,
                              "passed": sorted(k for k, v in checks.items()
                                               if v is True)}
        results["finished"] = state.now_iso()
        state.write_json(RESULTS, results)
        state.write_json(os.path.join(ROOT, "tests", "work",
                                      "live_session_lifecycle", "results.json"),
                         results)
    print(json.dumps({"results": RESULTS,
                      "ok": results.get("verdict", {}).get("ok"),
                      "failed": results.get("verdict", {}).get("failed"),
                      "keys": sorted(steps)}, ensure_ascii=False))
    return 0 if results.get("verdict", {}).get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
