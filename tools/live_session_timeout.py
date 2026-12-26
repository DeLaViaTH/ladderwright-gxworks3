"""Live session timeout smoke (U-16/U-17, M2): real daemon + real hidden host.

The daemon is told a tiny per-op timeout (0.02 s) for a real ``save`` on a
copy.  The daemon must answer ``HOST_TIMEOUT`` (exit 124, outcome_unknown,
leave_state unknown) while the host op keeps running; ``ping``/``list`` must
stay answerable while that op is in flight; when the op finally finishes the
row must carry ``recovered_after_timeout``, the save receipt must exist, and
normal calls must work again.  Also:
  * pings during a normal (non-timed-out) save show the in-flight row;
  * six concurrent clients all get an answer;
  * cleanup: close all, stop daemon, no daemon registry/lock/process left.

Run via ``gx3ctl.ps1`` with ``GX3CTL_ENTRY`` set to this file.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gxw3ctl import session, state  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402

RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_timeout", RUN)
RESULTS = os.path.join(WORK, "results.json")
SOURCE = os.path.join(ROOT, "tests", "work", "live_e2", "20261226T153824",
                      "two_stage_prm.gx3")
RECEIPT_DIR = os.path.join(ROOT, "docs", "experiments", "receipts")


def _alive(pid):
    if not pid:
        return False
    try:
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    except Exception:  # noqa: BLE001
        return False


def _row(session_id):
    lst = session.request({"op": "list"})
    return next((r for r in (lst.get("sessions") or [])
                 if r.get("session_id") == session_id), {})


def _exc_info(exc):
    return {"code": getattr(exc, "code", None),
            "exit_code": getattr(exc, "exit_code", None),
            "message": str(exc)[:300],
            "details": getattr(exc, "details", None)}


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(),
               "engine": "GX Works3 1.130.0.1 / FX5U",
               "script": "live_session_timeout.py", "steps": {}}
    state.write_json(RESULTS, results)
    if not os.path.isfile(SOURCE):
        results["blocked"] = "source missing: %s" % SOURCE
        state.write_json(RESULTS, results)
        print(json.dumps({"results": RESULTS, "blocked": True}))
        return
    # The daemon must own its host; never reuse the wrapper host's port.
    os.environ.pop("GXW3HOST_PORT", None)
    os.environ.pop("GXW3HOST_TOKEN", None)
    copy = os.path.join(WORK, "project.gx3")
    shutil.copy2(SOURCE, copy)
    results["source_sha_before"] = state.sha256_file(SOURCE)
    results["copy_sha_before"] = state.sha256_file(copy)
    results["daemon_before"] = session.read_daemon()
    if results["daemon_before"]:
        results["pre_stop"] = session.stop_daemon()
    steps = results["steps"]
    host_pid = None
    sid = None
    try:
        steps["start"] = {k: v for k, v in session.start_daemon(idle_timeout=240).items()
                          if k in ("started", "already_running", "pid", "port", "log")}
        ping0 = session.request({"op": "ping"})
        steps["ping"] = {"pong": ping0.get("pong"), "sessions": ping0.get("sessions"),
                         "host_pid": ping0.get("host_pid")}
        opened = session.request({"op": "open", "path": copy, "readonly": False})
        sid = opened["session_id"]
        host_pid = opened["owner"]["host_pid"]
        steps["open"] = {k: opened.get(k) for k in (
            "session_id", "project_path", "sha256", "mode", "owner", "host_pid",
            "target", "state", "readonly")}

        # --- A: tiny per-op timeout on a real save --------------------------
        run_dir = os.path.join(WORK, "timeout_save")
        t0 = time.time()
        try:
            data = session.request({"op": "call", "session_id": sid,
                                    "method": "save",
                                    "kwargs": {"run_dir": run_dir},
                                    "timeout": 0.02})
            steps["timeout"] = {"unexpected": "save returned before timeout",
                                "data_type": type(data).__name__}
        except Gx3Error as exc:
            steps["timeout"] = dict(_exc_info(exc),
                                    elapsed_s=round(time.time() - t0, 3))
        # ping/list right away: the op is still running on the host thread
        p0 = time.time()
        try:
            ping = session.request({"op": "ping"})
            steps["ping_while_inflight"] = {
                "pong": ping.get("pong"),
                "ms": round((time.time() - p0) * 1000, 1),
                "inflight": ping.get("inflight"),
                "answered_during_inflight": bool(ping.get("inflight")),
                "host_pid": ping.get("host_pid")}
        except Gx3Error as exc:
            steps["ping_while_inflight"] = _exc_info(exc)
        t1 = time.time()
        try:
            lst = session.request({"op": "list"})
            row = next((r for r in (lst.get("sessions") or [])
                        if r.get("session_id") == sid), {})
            steps["list_while_inflight"] = {
                "ms": round((time.time() - t1) * 1000, 1),
                "state": row.get("state"),
                "has_inflight": bool(row.get("inflight")),
                "inflight": row.get("inflight")}
        except Gx3Error as exc:
            steps["list_while_inflight"] = _exc_info(exc)

        # wait for the late completion of the timed-out save
        deadline = time.time() + 240
        row = {}
        while time.time() < deadline:
            try:
                row = _row(sid)
            except Gx3Error as exc:
                steps["late_poll_error"] = _exc_info(exc)
                break
            if not row.get("inflight"):
                break
            time.sleep(0.5)
        waited = round(time.time() - t0, 2)
        receipt_path = os.path.join(run_dir, "receipt.json")
        late = {"waited_s": waited, "state": row.get("state"),
                "recovered_after_timeout": row.get("recovered_after_timeout"),
                "inflight": row.get("inflight"),
                "receipt_exists": os.path.isfile(receipt_path)}
        if late["receipt_exists"]:
            with open(receipt_path, encoding="utf-8") as handle:
                rec = json.load(handle)
            late["receipt"] = {"run_id": rec.get("run_id"), "op": rec.get("op"),
                               "outcome": rec.get("outcome"),
                               "cold_reopen": rec.get("cold_reopen")}
            target = os.path.join(RECEIPT_DIR, "SESSION-timeout-save-%s.json" % RUN)
            shutil.copy2(receipt_path, target)
            late["copied_receipt"] = os.path.relpath(target, ROOT).replace("\\", "/")
        steps["late_completion"] = late
        results["copy_sha_after_timeout_save"] = state.sha256_file(copy)
        try:
            info = session.request({"op": "call", "session_id": sid, "method": "info"})
            steps["call_after_recovery"] = {"ok": True,
                                            "keys": sorted(info) if isinstance(info, dict) else None}
        except Gx3Error as exc:
            steps["call_after_recovery"] = {"ok": False, **_exc_info(exc)}

        # --- B: pings during a normal save (in-flight row visible) ----------
        run_dir2 = os.path.join(WORK, "normal_save")
        holder = {}

        def _bg_save():
            try:
                holder["data"] = session.request(
                    {"op": "call", "session_id": sid, "method": "save",
                     "kwargs": {"run_dir": run_dir2}})
            except Exception as exc:  # noqa: BLE001
                holder["error"] = _exc_info(exc)

        th = threading.Thread(target=_bg_save, name="bg-save")
        th.start()
        pings = []
        while th.is_alive():
            started = time.time()
            try:
                p = session.request({"op": "ping"}, timeout=5.0)
                pings.append({"ms": round((time.time() - started) * 1000, 1),
                              "pong": p.get("pong"),
                              "inflight": [x.get("method") for x in
                                           (p.get("inflight") or [])],
                              "state": [x.get("state") for x in
                                        (p.get("inflight") or [])]})
            except Exception as exc:  # noqa: BLE001
                pings.append({"error": _exc_info(exc)})
            time.sleep(0.02)
        th.join(60)
        steps["inflight_ping"] = {
            "count": len(pings), "pings": pings[:12],
            "all_pong": all(p.get("pong") for p in pings),
            "max_ms": max((p.get("ms", 0) for p in pings), default=None),
            "saw_inflight": any(p.get("inflight") for p in pings),
            "save": ({"ok": True, "outcome": "returned"}
                     if "data" in holder else {"ok": False,
                                               "error": holder.get("error")})}
        receipt2 = os.path.join(run_dir2, "receipt.json")
        if os.path.isfile(receipt2):
            with open(receipt2, encoding="utf-8") as handle:
                rec2 = json.load(handle)
            steps["normal_save"] = {"receipt_exists": True,
                                    "op": rec2.get("op"),
                                    "outcome": rec2.get("outcome"),
                                    "run_id": rec2.get("run_id")}
        else:
            steps["normal_save"] = {"receipt_exists": False}

        # --- C: concurrent clients ------------------------------------------
        conc = []
        lock = threading.Lock()

        def _info(index):
            started = time.time()
            try:
                data = session.request({"op": "call", "session_id": sid,
                                        "method": "info"})
                row_c = {"i": index, "ok": True,
                         "ms": round((time.time() - started) * 1000, 1),
                         "has_data": bool(data)}
            except Exception as exc:  # noqa: BLE001
                row_c = {"i": index, "ok": False, "error": _exc_info(exc)}
            with lock:
                conc.append(row_c)

        threads = [threading.Thread(target=_info, args=(i,)) for i in range(6)]
        for th2 in threads:
            th2.start()
        for th2 in threads:
            th2.join(60)
        steps["concurrent_info"] = {
            "results": sorted(conc, key=lambda r: r["i"]),
            "all_ok": len(conc) == 6 and all(r.get("ok") for r in conc)}
    except Exception as exc:  # noqa: BLE001
        steps["error"] = _exc_info(exc) if isinstance(exc, Gx3Error) else {
            "type": type(exc).__name__, "message": str(exc)[:400]}
    finally:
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
        results["host_pid"] = host_pid
        results["host_pid_alive_after"] = _alive(host_pid)
        results["copy_sha_after"] = state.sha256_file(copy)
        results["source_sha_after"] = state.sha256_file(SOURCE)
        state.write_json(RESULTS, results)
        state.write_json(os.path.join(ROOT, "tests", "work", "live_timeout",
                                      "results.json"), results)
    print(json.dumps({"results": RESULTS, "keys": sorted(results["steps"])},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
