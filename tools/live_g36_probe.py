"""Live G36 probe: what happens to host reads after a committed RESET click?

Runs through ``gx3ctl.ps1`` (wrapper host, direct Project -- no session daemon
so the session's OUTCOME_UNKNOWN/unknown classification does not interfere).
It starts an owned simulator, RUNs, RESETs, then probes the SAME host with
raw responses at several delays and after reconnect attempts
(online_open / online_close+online_open / logon), and finally a fresh host +
reopen read.

Writes everything to tests/work/live_g36_probe/<stamp>/results.json and prints
only the results path and a tiny summary.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gxw3ctl import state  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_g36_probe", RUN)
RESULTS = os.path.join(WORK, "results.json")
DEVICES = ["SD203", "SM403", "SD0"]


def sha(path):
    return state.sha256_file(path) if os.path.isfile(path) else None


def raw(project, op, **fields):
    """Raw host.call response, trimmed to the interesting fields."""
    fields["id"] = project.id
    try:
        resp = project.host.call(op, **fields)
    except Exception as exc:  # noqa: BLE001
        return {"exception": "%s: %s" % (type(exc).__name__, str(exc)[:200])}
    out = {"ok": resp.get("ok"), "rc": resp.get("rc"), "hr": resp.get("hr")}
    if isinstance(resp.get("data"), dict):
        out["data"] = resp["data"]
    if resp.get("error"):
        out["error"] = str(resp.get("error"))[:200]
    return out


def probe(project, tag, results):
    entry = {
        "at": state.now_iso(),
        "t_rel": round(time.time() - T0, 3),
        "read_devices": raw(project, "read_devices", devices=DEVICES),
        "is_online": raw(project, "is_online"),
        "sim_state": raw(project, "sim_state"),
        "plc_mode": raw(project, "plc_mode"),
    }
    results["probes"][tag] = entry
    state.write_json(RESULTS, results)
    return entry


T0 = time.time()


def main():
    global T0
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(),
               "engine": "GX Works3 1.130.0.1 / FX5U / GX Simulator3",
               "script": "tools/live_g36_probe.py",
               "sample": SAMPLE, "steps": {}, "probes": {}}
    results["sample_sha_before"] = sha(SAMPLE)
    if not os.path.isfile(SAMPLE):
        results["blocked"] = "sample missing"
        state.write_json(RESULTS, results)
        print(json.dumps({"results": RESULTS, "blocked": True}))
        return
    copy = os.path.join(WORK, "project.gx3")
    shutil.copy2(SAMPLE, copy)
    results["copy_sha_before"] = sha(copy)
    gx = None
    project = None
    fresh = None
    steps = results["steps"]
    try:
        gx = GxWorks3()
        project = gx.open(copy)
        results["host_pid"] = gx.host.pid
        results["project_id"] = project.id
        steps["sim_start"] = project.sim_start(run_dir=os.path.join(WORK, "sim_start"))
        steps["sim_owner"] = project._sim_owner
        steps["windows"] = project._sim_windows
        probe(project, "after_sim_start", results)
        T0 = time.time()
        run_hwnd = project.plc_run(run_dir=os.path.join(WORK, "run"))
        steps["plc_run_hwnd"] = run_hwnd
        steps["plc_state_after_run"] = project.plc_state()
        probe(project, "after_run", results)
        stop_hwnd = project.plc_stop(run_dir=os.path.join(WORK, "stop"))
        steps["plc_stop_hwnd"] = stop_hwnd
        steps["plc_state_after_stop"] = project.plc_state()
        probe(project, "after_stop", results)

        T0 = time.time()
        reset_hwnd = project.plc_reset(run_dir=os.path.join(WORK, "reset"))
        steps["plc_reset_hwnd"] = reset_hwnd
        probe(project, "reset_immediate", results)
        for delay in (0.5, 1.0, 2.0, 4.0):
            time.sleep(delay)
            probe(project, "reset_after_%ss" % delay, results)

        # Reconnect attempts on the same host.
        T0 = time.time()
        steps["online_open"] = raw(project, "online_open", operation=1)
        probe(project, "after_online_open", results)
        steps["online_close"] = raw(project, "online_close", operation=1)
        steps["online_open_after_close"] = raw(project, "online_open", operation=0)
        probe(project, "after_close_open_op0", results)
        steps["online_open_op1"] = raw(project, "online_open", operation=1)
        probe(project, "after_open_op1", results)
        steps["logon"] = raw(project, "logon")
        probe(project, "after_logon", results)
        T0 = time.time()
        time.sleep(2.0)
        probe(project, "reconnect_after_2s", results)
    except Gx3Error as exc:
        steps["gx3error"] = {"code": getattr(exc, "code", None),
                             "message": str(exc)[:400]}
    except Exception as exc:  # noqa: BLE001
        steps["error"] = {"type": type(exc).__name__, "message": str(exc)[:400]}
        steps["error_class"] = str(exc)
    finally:
        # Stop the owned simulator through the original project (GUI click).
        if project is not None:
            try:
                steps["sim_stop"] = project.sim_stop(
                    run_dir=os.path.join(WORK, "sim_stop"))
            except Exception as exc:  # noqa: BLE001
                steps["sim_stop_error"] = {"type": type(exc).__name__,
                                           "message": str(exc)[:300]}
            try:
                steps["project_close"] = bool(project.close())
            except Exception as exc:  # noqa: BLE001
                steps["project_close_error"] = str(exc)[:200]
        if gx is not None:
            try:
                gx.close()
            except Exception as exc:  # noqa: BLE001
                steps["gx_close_error"] = str(exc)[:200]
        # A fresh host + reopen: does the file (cold) read fine afterwards?
        try:
            fresh = GxWorks3()
            fp = fresh.open(copy)
            results["fresh_host"] = {
                "pid": fresh.host.pid, "project_id": fp.id,
                "read_devices": raw(fp, "read_devices", devices=DEVICES),
                "is_online": raw(fp, "is_online"),
            }
            try:
                fp.close()
            except Exception:  # noqa: BLE001
                pass
            fresh.close()
            fresh = None
        except Exception as exc:  # noqa: BLE001
            results["fresh_host"] = {"error": "%s: %s" % (
                type(exc).__name__, str(exc)[:300])}
        if fresh is not None:
            try:
                fresh.close()
            except Exception:  # noqa: BLE001
                pass
        results["copy_sha_after"] = sha(copy)
        results["sample_sha_after"] = sha(SAMPLE)
        results["copy_untouched"] = results["copy_sha_before"] == results["copy_sha_after"]
        results["sample_untouched"] = results["sample_sha_before"] == results["sample_sha_after"]
        state.write_json(RESULTS, results)
        state.write_json(os.path.join(ROOT, "tests", "work", "live_g36_probe",
                                      "results.json"), results)
    print(json.dumps({"results": RESULTS, "steps": steps,
                      "probes": {k: {"read": v["read_devices"],
                                     "online": v["is_online"]}
                                 for k, v in results["probes"].items()}},
                     ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
