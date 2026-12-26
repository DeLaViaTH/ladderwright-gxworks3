"""Live daemon FIFO fairness + writer hammering (U-16, M2).

Runs against a real session daemon + real hidden GX Works3 host on a work copy
(never the source, never a real PLC).  Two phases:

1. **FIFO queue fairness.**  Start one long ``save`` (writer) and, while it is
   running, start K ``info`` calls one at a time, waiting for each new
   ``call_id`` to appear in the per-call inflight map before starting the
   next.  That makes the arrival order deterministic.  The daemon's FIFO
   call queue must execute them in exactly that arrival order: every result's
   top-level ``exec_order`` (assigned under the state lock when the call
   becomes the running call) must be strictly increasing along the arrival
   list.  ``ping``/``list`` must stay answerable while the writer holds the
   host, and all calls must complete (no starvation / no skipped call).
2. **Writer contention.**  Start 3 ``save`` calls one after another (waiting
   for each to appear in inflight before the next), poll ping/list while they
   queue/drain, and require all three to commit serially with distinct
   receipts (cold reopen equal), in arrival/FIFO order.

Cleanup: close every session, stop the daemon, verify no daemon registry /
lock / host / GX child is left and that the source project sha is unchanged.

Run via ``gx3ctl.ps1`` with ``GX3CTL_ENTRY`` set to this file.  Results:
``tests/work/live_daemon_fairness/<stamp>/results.json``; exit 0 only when
every gating check passes.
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

SCRIPT_NAME = "live_daemon_fairness.py"
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_daemon_fairness", RUN)
RESULTS = os.path.join(WORK, "results.json")
SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
FIFO_READERS = int(os.environ.get("GX3_FAIR_READERS", "6"))
WRITER_CALLS = int(os.environ.get("GX3_FAIR_WRITERS", "3"))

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
        return code.value == 259
    finally:
        k.CloseHandle(handle)


def fifo_check(arrival, results):
    """Compare call execution order against the recorded arrival order.

    ``results`` maps call_id -> {"ok", "exec_order", "error"}.  Pure helper
    (offline-tested): missing/error entries and non-increasing exec_order are
    problems.
    """
    problems = []
    exec_orders = []
    for cid in arrival:
        rec = results.get(cid)
        if rec is None:
            problems.append("missing result for %s" % cid)
            exec_orders.append(None)
            continue
        if not rec.get("ok"):
            problems.append("call %s failed: %s" % (cid, rec.get("error")))
        order = rec.get("exec_order")
        if not isinstance(order, int):
            problems.append("call %s has no integer exec_order" % cid)
        exec_orders.append(order)
    numeric = [o for o in exec_orders if isinstance(o, int)]
    if len(numeric) != len(arrival):
        problems.append("not every call reached the daemon with an exec_order")
    elif any(numeric[i] >= numeric[i + 1] for i in range(len(numeric) - 1)):
        problems.append("exec_order is not strictly increasing in arrival order")
    return {"ok": not problems, "problems": problems,
            "arrival": list(arrival), "exec_orders": exec_orders,
            "strictly_increasing": bool(
                len(numeric) == len(arrival) and len(numeric) > 0
                and all(numeric[i] < numeric[i + 1]
                        for i in range(len(numeric) - 1)))}


def run_verdict(checks):
    failed = sorted(k for k, v in checks.items() if v is not True)
    return {"ok": not failed,
            "passed": sorted(k for k, v in checks.items() if v is True),
            "failed": failed}


def _call_info(method, run_dir=None):
    payload = {"op": "call", "method": method, "kwargs": {},
               "timeout": 180.0}
    if run_dir:
        payload["kwargs"]["run_dir"] = run_dir
    return payload


class _Runner:
    def __init__(self, sid, work):
        self.sid = sid
        self.work = work
        self.results = {}
        self.threads = {}
        self._counter = 0

    def launch(self, method, run_dir=None):
        self._counter += 1
        key = "c%d" % self._counter
        payload = _call_info(method, run_dir)
        payload["session_id"] = self.sid
        holder = {"key": key, "method": method}
        self.results[key] = holder

        def run():
            t0 = time.time()
            try:
                holder["resp"] = session.request(payload, full=True, timeout=300.0)
                holder["ok"] = bool(holder["resp"].get("ok"))
            except Gx3Error as exc:
                holder["error"] = {"code": exc.code, "exit_code": exc.exit_code,
                                   "message": str(exc)[:400],
                                   "details": exc.details}
                holder["ok"] = False
            except Exception as exc:  # noqa: BLE001
                holder["error"] = {"type": type(exc).__name__,
                                   "message": str(exc)[:400]}
                holder["ok"] = False
            holder["elapsed_s"] = round(time.time() - t0, 3)

        thread = threading.Thread(target=run, name=key, daemon=True)
        thread.start()
        self.threads[key] = thread
        return key

    def holder(self, key):
        return self.results[key]

    def join(self, key, timeout=300.0):
        self.threads[key].join(timeout)
        return not self.threads[key].is_alive()

    def result_record(self, key):
        holder = self.results[key]
        resp = holder.get("resp") or {}
        data = resp.get("data") if isinstance(resp, dict) else None
        return {"ok": bool(holder.get("ok")),
                "call_id": resp.get("call_id") if isinstance(resp, dict) else None,
                "exec_order": resp.get("exec_order") if isinstance(resp, dict) else None,
                "elapsed_s": holder.get("elapsed_s"),
                "outcome": (data or {}).get("outcome") if isinstance(data, dict) else None,
                "receipt": (data or {}).get("receipt") if isinstance(data, dict) else None,
                "error": holder.get("error")}


def _inflight_map(ping):
    calls = {}
    for entry in ping.get("inflight") or []:
        for cid, call in (entry.get("inflight") or {}).items():
            calls[cid] = call
    return calls


def _ping():
    return session.request({"op": "ping"}, timeout=10.0)


def wait_new_call(seen, timeout=15.0):
    """Poll ping until an inflight call_id not in ``seen`` appears."""
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        ping = _ping()
        calls = _inflight_map(ping)
        last = calls
        new = sorted(set(calls) - set(seen))
        if new:
            return new[0], calls, ping
        time.sleep(0.005)
    return None, last, None


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(), "script": SCRIPT_NAME,
               "engine": "GX Works3 1.130.0.1 / FX5U (hidden host, ui=2)",
               "args": {"fifo_readers": FIFO_READERS, "writer_calls": WRITER_CALLS},
               "steps": {}}
    state.write_json(RESULTS, results)
    if not os.path.isfile(SAMPLE):
        results["blocked"] = "sample missing: %s" % SAMPLE
        state.write_json(RESULTS, results)
        print(json.dumps({"results": RESULTS, "blocked": True}))
        return 2
    steps = results["steps"]
    os.environ.pop("GXW3HOST_PORT", None)
    os.environ.pop("GXW3HOST_TOKEN", None)
    copy = os.path.join(WORK, "project.gx3")
    shutil.copy2(SAMPLE, copy)
    results["source"] = SAMPLE
    results["copy_path"] = copy
    results["source_sha_before"] = state.sha256_file(SAMPLE)
    results["copy_sha_before"] = state.sha256_file(copy)
    results["daemon_before"] = session.read_daemon()
    if results["daemon_before"]:
        steps["pre_stop"] = session.stop_daemon()
    sid = None
    host_pid = None
    gx_pids = []
    try:
        started = session.start_daemon(idle_timeout=300)
        steps["start"] = {k: v for k, v in started.items()
                          if k in ("started", "already_running", "pid", "port")}
        opened = session.request({"op": "open", "path": copy, "readonly": False})
        sid = opened["session_id"]
        host_pid = opened.get("host_pid")
        steps["open"] = {k: opened.get(k) for k in
                         ("session_id", "mode", "state", "host_pid", "target")}
        deadline = time.time() + 10
        while time.time() < deadline:
            gx_pids = [int(p) for p, _n in host_mod._child_pids(host_pid)]
            if gx_pids:
                break
            time.sleep(0.1)
        results["pids"] = {"host_pid": host_pid, "gx_children": gx_pids}

        runner = _Runner(sid, WORK)
        # ---------------- phase 1: FIFO with one long writer ----------------
        save_dir = os.path.join(WORK, "fifo_writer")
        wkey = runner.launch("save", run_dir=save_dir)
        seen = set()
        first_id, calls, _ping0 = wait_new_call(seen, timeout=20.0)
        if not first_id:
            raise RuntimeError("writer save never appeared in inflight")
        seen.add(first_id)
        arrival = [first_id]
        snapshots = []
        queued_max = 0
        reader_keys = []
        for i in range(FIFO_READERS):
            rkey = runner.launch("info")
            reader_keys.append(rkey)
            cid, calls, ping = wait_new_call(seen, timeout=15.0)
            if not cid:
                raise RuntimeError("reader %d never appeared in inflight" % i)
            seen.add(cid)
            arrival.append(cid)
            phases = sorted(c.get("phase") for c in calls.values())
            queued_max = max(queued_max, phases.count("queued"))
            snapshots.append({"reader": i, "phases": phases,
                              "total": len(calls)})
        phases_now = sorted(c.get("phase") for c in _inflight_map(_ping()).values())
        steps["phase_fifo"] = {
            "writer": None,
            "reader_keys": reader_keys,
            "arrival_call_ids": arrival,
            "queued_max": queued_max,
            "phases_when_all_started": phases_now,
            "queued_prefix_snapshots": snapshots[:3],
        }
        for key in [wkey] + reader_keys:
            if not runner.join(key, timeout=300.0):
                raise RuntimeError("phase_fifo call %s did not finish in time" % key)
        records = {k: runner.result_record(k) for k in [wkey] + reader_keys}
        by_id = {rec["call_id"]: rec for rec in records.values()
                 if rec.get("call_id")}
        fifo = fifo_check(arrival, by_id)
        steps["phase_fifo"].update({
            "writer": records[wkey],
            "results": [records[k] for k in reader_keys],
            "fifo": fifo,
            "all_ok": all(rec["ok"] for rec in records.values()),
            "all_completed": len(by_id) == len(arrival),
            "reader_elapsed_s": [records[k]["elapsed_s"] for k in reader_keys],
        })
        row = next((r for r in session.request({"op": "list"})["sessions"]
                    if r.get("session_id") == sid), {})
        steps["phase_fifo"]["row_state_after"] = row.get("state")

        # ---------------- phase 2: writer hammering ------------------------
        wkeys = []
        arrival2 = []
        seen2 = set(seen)
        writer_snapshots = []
        for i in range(WRITER_CALLS):
            wkey = runner.launch("save", run_dir=os.path.join(WORK, "writer_%d" % i))
            wkeys.append(wkey)
            cid, calls, _p = wait_new_call(seen2, timeout=20.0)
            if not cid:
                raise RuntimeError("writer %d never appeared in inflight" % i)
            seen2.add(cid)
            arrival2.append(cid)
            phases = sorted(c.get("phase") for c in calls.values())
            writer_snapshots.append({"writer": i, "total": len(calls),
                                     "phases": phases,
                                     "queued": phases.count("queued")})
        # poll while the queue drains; ping must stay responsive with many
        # writer calls queued/running
        pings = []
        t0 = time.time()
        while time.time() - t0 < 240 and any(
                runner.threads[k].is_alive() for k in wkeys):
            p0 = time.time()
            try:
                ping = _ping()
                calls = _inflight_map(ping)
                phases = sorted(c.get("phase") for c in calls.values())
                pings.append({"ms": round((time.time() - p0) * 1000, 1),
                              "pong": ping.get("pong"),
                              "total": len(calls),
                              "running": phases.count("running"),
                              "queued": phases.count("queued")})
            except Exception as exc:  # noqa: BLE001
                pings.append({"error": str(exc)[:200]})
            time.sleep(0.05)
        for key in wkeys:
            if not runner.join(key, timeout=300.0):
                raise RuntimeError("phase_writers call %s did not finish" % key)
        records2 = {k: runner.result_record(k) for k in wkeys}
        by_id2 = {rec["call_id"]: rec for rec in records2.values()
                  if rec.get("call_id")}
        fifo2 = fifo_check(arrival2, by_id2)
        receipts = []
        for key in wkeys:
            path = records2[key].get("receipt")
            info = None
            if path and os.path.isfile(path):
                try:
                    with open(path, encoding="utf-8") as handle:
                        rec = json.load(handle)
                    info = {"path": path, "run_id": rec.get("run_id"),
                            "op": rec.get("op"), "outcome": rec.get("outcome"),
                            "cold_reopen": rec.get("cold_reopen")}
                except Exception as exc:  # noqa: BLE001
                    info = {"path": path, "error": str(exc)[:200]}
            receipts.append(info)
        steps["phase_writers"] = {
            "writer_keys": wkeys,
            "arrival_call_ids": arrival2,
            "snapshots_when_started": writer_snapshots,
            "results": [records2[k] for k in wkeys],
            "fifo": fifo2,
            "receipts": receipts,
            "all_ok": all(rec["ok"] for rec in records2.values()),
            "all_committed": bool(
                all((records2[k].get("outcome") == "committed") for k in wkeys)),
            "distinct_receipts": len({r.get("run_id") for r in receipts
                                      if r and r.get("run_id")}) == len(wkeys),
            "cold_reopen_ok": bool(
                all(r and (r.get("cold_reopen") or {}).get("ok") is True
                    and (r.get("cold_reopen") or {}).get("diff") == "equal"
                    for r in receipts)),
            "ping_count": len(pings),
            "ping_all_pong": bool(pings) and all(p.get("pong") for p in pings),
            "ping_max_ms": max((p.get("ms") or 0 for p in pings), default=None),
            "saw_queue_ge2": any((p.get("queued") or 0) >= 2 or
                                 (p.get("total") or 0) >= 2 for p in pings),
            "saw_run_plus_queue": any((p.get("running") or 0) >= 1 and
                                      (p.get("queued") or 0) >= 1 for p in pings),
            "samples": pings[:4] + pings[-2:],
        }
        row = next((r for r in session.request({"op": "list"})["sessions"]
                    if r.get("session_id") == sid), {})
        steps["phase_writers"]["row_state_after"] = row.get("state")
    except Exception as exc:  # noqa: BLE001
        steps["error"] = {"type": type(exc).__name__, "message": str(exc)[:500]}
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
        results["host_running_after"] = bool(host_pid and pid_running(host_pid))
        results["gx_running_after"] = [p for p in gx_pids if pid_running(p)]
        results["copy_sha_after"] = state.sha256_file(copy)
        results["source_sha_after"] = state.sha256_file(SAMPLE)
        pf = steps.get("phase_fifo") or {}
        pw = steps.get("phase_writers") or {}
        checks = {
            "daemon_started": bool(steps.get("start", {}).get("started")),
            "open_ok": bool(steps.get("open", {}).get("session_id")),
            "fifo_all_ok": bool(pf.get("all_ok")),
            "fifo_all_completed": bool(pf.get("all_completed")),
            "fifo_order": bool((pf.get("fifo") or {}).get("ok")),
            "fifo_queue_visible": bool(pf.get("queued_max"))
            and pf.get("queued_max", 0) >= 1,
            "fifo_reader_all_ok": bool(pf.get("results"))
            and all(r.get("ok") for r in pf.get("results") or []),
            "fifo_row_open_after": pf.get("row_state_after") == "open",
            "writers_all_ok": bool(pw.get("all_ok")),
            "writers_all_committed": bool(pw.get("all_committed")),
            "writers_order": bool((pw.get("fifo") or {}).get("ok")),
            "writers_distinct_receipts": bool(pw.get("distinct_receipts")),
            "writers_cold_reopen_ok": bool(pw.get("cold_reopen_ok")),
            "writers_queue_visible": bool(pw.get("saw_queue_ge2"))
            or bool(pw.get("saw_run_plus_queue")),
            "writers_ping_answered": bool(pw.get("ping_all_pong")),
            "writers_row_open_after": pw.get("row_state_after") == "open",
            "source_unchanged": results.get("source_sha_after")
            == results.get("source_sha_before"),
            "daemon_stopped": results.get("daemon_after") is None,
            "no_locks_left": not results.get("locks_after"),
            "host_gone": not results.get("host_running_after"),
            "gx_children_gone": not results.get("gx_running_after"),
        }
        results["checks"] = checks
        results["verdict"] = run_verdict(checks)
        state.write_json(RESULTS, results)
        state.write_json(os.path.join(ROOT, "tests", "work",
                                      "live_daemon_fairness", "results.json"),
                         results)
    print(json.dumps({"results": RESULTS, "ok": results.get("verdict", {}).get("ok"),
                      "failed": results.get("verdict", {}).get("failed"),
                      "keys": sorted(results["steps"])}, ensure_ascii=False))
    return 0 if results.get("verdict", {}).get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
