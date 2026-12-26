"""Live simulator acceptance (M0-live #4): start/stop, device write/readback,
simui RUN/STOP/RESET, download with STOP click.  Run via gx3ctl.ps1.

Everything happens on a copy under tests/work/live_sim/<stamp>.  The GUI window
may be clicked (target-bound) but is never moved/resized/minimized.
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
WORK = os.path.join(ROOT, "tests", "work", "live_sim", RUN)
RESULTS = os.path.join(WORK, "results.json")
SOURCE = os.path.join(ROOT, "tests", "work", "live_e1_e4a", "e4a_comments.gx3")
FALLBACK = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")


@contextmanager
def own_gx(tag="sim"):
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


def windows_now():
    out = []
    try:
        for hwnd in simui.simulator_windows():
            try:
                out.append(simui.describe(hwnd))
            except Exception as exc:  # noqa: BLE001
                out.append({"window": hwnd, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        out.append({"error": str(exc)})
    return out


def receipt_of(result_or_exc):
    if isinstance(result_or_exc, Gx3Error):
        path = getattr(result_or_exc, "receipt", None)
        return {"receipt": path, "gui_actions": None}
    return {"receipt": (result_or_exc or {}).get("receipt"),
            "gui_actions": (result_or_exc or {}).get("gui_actions")}


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(), "engine": "GX Works3 1.130.0.1 / FX5U",
               "source": SOURCE if os.path.isfile(SOURCE) else FALLBACK}
    copy = os.path.join(WORK, "sim.gx3")
    shutil.copy2(results["source"], copy)
    results["copy_sha_before"] = state.sha256_file(copy)
    results["windows_before"] = windows_now()
    with own_gx() as gx:
        project = gx.open(copy)
        results["flags"] = project.flags()
        started = False
        try:
            try:
                r = project.sim_start(wait=60.0, run_dir=rd("sim_start"))
                started = True
                results["sim_start"] = {"ok": bool(r), "simulating": project.is_simulating(),
                                        **receipt_of({"receipt": project._last_receipt})}
            except Gx3Error as exc:
                results["sim_start"] = {"code": exc.code, "message": str(exc)[:400],
                                        "receipt": getattr(exc, "receipt", None)}
            if started:
                results["windows_started"] = windows_now()
                try:
                    results["buttons"] = project.sim_buttons()
                except Exception as exc:  # noqa: BLE001
                    results["buttons_error"] = str(exc)[:300]
                try:
                    results["read_before"] = project.read_devices(
                        ["M10", "D100", "SD0", "SD203", "SM403"])
                except Exception as exc:  # noqa: BLE001
                    results["read_before_error"] = {"code": getattr(exc, "code", None),
                                                    "message": str(exc)[:300]}
                try:
                    wr = project.write_devices(bits={"M10": 1}, words={"D100": 1234},
                                               run_dir=rd("write_devices"))
                    rec = state.read_json(wr["receipt"])
                    results["write_devices"] = {
                        "outcome": wr.get("outcome"), "receipt": wr.get("receipt"),
                        "checks": [(c["name"], c["ok"]) for c in rec.get("checks", [])],
                        "readback": wr.get("readback")}
                    results["read_after"] = project.read_devices(["M10", "D100"])
                except Gx3Error as exc:
                    results["write_devices"] = {"code": exc.code, "exit_code": exc.exit_code,
                                                "message": str(exc)[:400],
                                                "receipt": getattr(exc, "receipt", None)}
                for method in ("plc_stop", "plc_run", "plc_reset"):
                    try:
                        hwnd = getattr(project, method)(run_dir=rd(method))
                        rec = state.read_json(project._last_receipt)
                        results[method] = {"hwnd": hwnd, "receipt": project._last_receipt,
                                           "gui_actions": rec.get("gui_actions"),
                                           "checks": [(c["name"], c["ok"])
                                                      for c in rec.get("checks", [])]}
                    except Gx3Error as exc:
                        results[method] = {"code": exc.code,
                                           "message": str(exc)[:400],
                                           "receipt": getattr(exc, "receipt", None)}
                try:
                    dl = project.download(stop_sim=True, reset_after=False, run_after=False,
                                          run_dir=rd("download"))
                    rec = state.read_json(dl["receipt"])
                    results["download"] = {
                        "outcome": dl.get("outcome"), "receipt": dl.get("receipt"),
                        "gui_actions": rec.get("gui_actions"),
                        "checks": [(c["name"], c["ok"]) for c in rec.get("checks", [])]}
                except Gx3Error as exc:
                    results["download"] = {"code": exc.code, "exit_code": exc.exit_code,
                                           "message": str(exc)[:500],
                                           "receipt": getattr(exc, "receipt", None)}
                results["windows_after_actions"] = windows_now()
        finally:
            try:
                project.sim_stop(run_dir=rd("sim_stop"))
                results["sim_stop"] = {"ok": True,
                                       "receipt": getattr(project, "_last_receipt", None)}
            except Exception as exc:  # noqa: BLE001
                results["sim_stop"] = {"error": str(exc)[:400]}
            try:
                project.close()
            except Exception:  # noqa: BLE001
                pass
    results["windows_after"] = windows_now()
    results["copy_sha_after"] = state.sha256_file(copy)
    state.write_json(os.path.join(WORK, "results.json"), results)
    state.write_json(os.path.join(ROOT, "tests", "work", "live_sim", "results.json"),
                     results)
    print(json.dumps({"results": RESULTS, "keys": sorted(results)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
