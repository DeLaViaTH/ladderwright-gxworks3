"""E5 live (U-13, M1): Simulator3 I/O contract.

compile copy -> StartSimulator (no download) -> read SD0/SD203/SM403/SD200/SM201?
-> write X bit name vs K4X0 -> RUN -> read M (program LD X0, OUT M0; LD X1, OUT M1)
-> compare with download-then-sim.  Run via gx3ctl.ps1 with GX3CTL_ENTRY.

Everything happens on a copy under tests/work/live_e5/<stamp>.  No original
project is opened; no PLC; no window layout change (clicks are target-bound).
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from contextlib import contextmanager

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gxw3ctl import simui, state  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402
from gxw3ctl.host import Host  # noqa: E402

RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_e5", RUN)
RESULTS = os.path.join(WORK, "results.json")
SOURCE = os.path.join(ROOT, "tests", "work", "live_e1_e4a", "e4a_comments.gx3")
FALLBACK = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")

STATE_DEVS = ["SD0", "SD200", "SD201", "SD203", "SM400", "SM401", "SM402",
              "SM403", "SM404", "X0", "X1", "M0", "M1", "Y0"]


@contextmanager
def own_gx(tag="e5"):
    host = Host(use_env_port=False, log=os.path.join(WORK, tag + ".log"))
    gx = GxWorks3(host=host)
    try:
        yield gx
    finally:
        try:
            gx.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            host.close()
        except Exception:  # noqa: BLE001
            pass


def rd(name):
    return os.path.join(WORK, name)


def exc_info(exc):
    return {"code": getattr(exc, "code", None),
            "exit_code": getattr(exc, "exit_code", None),
            "message": str(exc)[:500],
            "details": getattr(exc, "details", None),
            "receipt": getattr(exc, "receipt", None)}


def receipt_info(res):
    if isinstance(res, Gx3Error):
        return {"receipt": getattr(res, "receipt", None)}
    return {"receipt": (res or {}).get("receipt"),
            "outcome": (res or {}).get("outcome")}


def windows_now():
    out = []
    try:
        for hwnd in simui.simulator_windows():
            try:
                out.append(simui.describe(hwnd))
            except Exception as exc:  # noqa: BLE001
                out.append({"window": hwnd, "error": str(exc)[:200]})
    except Exception as exc:  # noqa: BLE001
        out.append({"error": str(exc)[:200]})
    return out


def read_state(project):
    return dict(zip(STATE_DEVS, project.read_devices(STATE_DEVS)))


def run_part(project, results, tag, with_download):
    r = {}
    r["sim_start"] = None
    try:
        ok = project.sim_start(wait=60.0, run_dir=rd(tag + "_sim_start"))
        r["sim_start"] = {"ok": bool(ok), "simulating": project.is_simulating(),
                          **receipt_info({"receipt": getattr(project, "_last_receipt", None)})}
    except Gx3Error as exc:
        r["sim_start"] = exc_info(exc)
        results[tag] = r
        return
    results[tag] = r
    r["windows_after_start"] = windows_now()
    try:
        r["second_sim_start"] = {"already": project.sim_start(
            wait=5.0, run_dir=rd(tag + "_sim_start2")),
            "receipt": getattr(project, "_last_receipt", None)}
        r["second_sim_start"]["receipt_data"] = state.read_json(
            r["second_sim_start"]["receipt"]).get("outcome")
    except Gx3Error as exc:
        r["second_sim_start"] = exc_info(exc)
    try:
        r["state_after_start"] = read_state(project)
    except Exception as exc:  # noqa: BLE001
        r["state_after_start"] = exc_info(exc)
    if with_download:
        try:
            res = project.download(stop_sim=True, reset_after=False, run_after=False,
                                   run_dir=rd(tag + "_download"))
            r["download"] = {**receipt_info(res)}
            rec = state.read_json(res["receipt"])
            r["download"]["checks"] = [(c["name"], c["ok"]) for c in rec.get("checks", [])]
            r["download"]["outcome_field"] = rec.get("outcome")
        except Gx3Error as exc:
            r["download"] = exc_info(exc)
    try:
        hwnd = project.plc_run(run_dir=rd(tag + "_plc_run"))
        rec = state.read_json(getattr(project, "_last_receipt", ""))
        r["plc_run"] = {"hwnd": hwnd, "gui_actions": rec.get("gui_actions"),
                        "checks": [(c["name"], c["ok"]) for c in rec.get("checks", [])]}
    except Gx3Error as exc:
        r["plc_run"] = exc_info(exc)
    time.sleep(1.0)
    try:
        r["state_after_run"] = read_state(project)
    except Exception as exc:  # noqa: BLE001
        r["state_after_run"] = exc_info(exc)
    # X bit name write -> observe program effect on M0 (LD X0, OUT M0)
    try:
        wr1 = project.write_devices(bits={"X0": 1}, run_dir=rd(tag + "_x1"))
        r["write_x0_1"] = {"outcome": wr1.get("outcome"), "receipt": wr1.get("receipt"),
                           "readback": wr1.get("readback")}
        time.sleep(0.8)
        r["after_x0_1"] = dict(zip(["X0", "M0"], project.read_devices(["X0", "M0"])))
    except Gx3Error as exc:
        r["write_x0_1"] = exc_info(exc)
    try:
        wr0 = project.write_devices(bits={"X0": 0}, run_dir=rd(tag + "_x0"))
        r["write_x0_0"] = {"outcome": wr0.get("outcome"), "receipt": wr0.get("receipt"),
                           "readback": wr0.get("readback")}
        time.sleep(0.8)
        r["after_x0_0"] = dict(zip(["X0", "M0"], project.read_devices(["X0", "M0"])))
    except Gx3Error as exc:
        r["write_x0_0"] = exc_info(exc)
    # K4X0 as a "bit name" must be refused before the host.
    try:
        bad = project.write_devices(bits={"K4X0": 1}, run_dir=rd(tag + "_k4x0"))
        r["write_k4x0"] = {"outcome": bad.get("outcome")}
    except Gx3Error as exc:
        r["write_k4x0"] = exc_info(exc)
    # STOP -> state; to see SD203/SM403 flip
    try:
        hwnd = project.plc_stop(run_dir=rd(tag + "_plc_stop"))
        rec = state.read_json(getattr(project, "_last_receipt", ""))
        r["plc_stop"] = {"hwnd": hwnd, "gui_actions": rec.get("gui_actions")}
        time.sleep(1.0)
        r["state_after_stop"] = read_state(project)
    except Gx3Error as exc:
        r["plc_stop"] = exc_info(exc)
    try:
        project.sim_stop(run_dir=rd(tag + "_sim_stop"))
        r["sim_stop"] = {"ok": True, "receipt": getattr(project, "_last_receipt", None)}
    except Gx3Error as exc:
        r["sim_stop"] = exc_info(exc)


def main():
    os.makedirs(WORK, exist_ok=True)
    source = SOURCE if os.path.isfile(SOURCE) else FALLBACK
    results = {"ts": state.now_iso(), "engine": "GX Works3 1.130.0.1 / FX5U / GX Simulator3",
               "source": source, "partA": {}, "partB": {}}
    copy = os.path.join(WORK, "e5.gx3")
    shutil.copy2(source, copy)
    results["copy_sha_before"] = state.sha256_file(copy)
    results["windows_before"] = windows_now()
    with own_gx() as gx:
        project = gx.open(copy)
        results["flags"] = project.flags()
        run_part(project, results["partA"], "A_nodownload", with_download=False)
        # second part: start sim, then explicit download, then RUN and the same X->M probe
        run_part(project, results["partB"], "B_download", with_download=True)
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    results["windows_after"] = windows_now()
    results["copy_sha_after"] = state.sha256_file(copy)
    state.write_json(os.path.join(WORK, "results.json"), results)
    state.write_json(os.path.join(ROOT, "tests", "work", "live_e5", "results.json"), results)
    print(json.dumps({"results": RESULTS, "keys": sorted(results)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
