"""Live post-fix simulator segment (P0c): status mapping with an owned GX
Simulator3, one owned STOP click and its receipt; run via gx3ctl.ps1 with
GX3CTL_ENTRY set.  Works on a copy under tests/work/live_postfix_sim/<stamp>.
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

from gxw3ctl import state  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402
from gxw3ctl.host import Host  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_postfix_sim", RUN)
RESULTS = os.path.join(WORK, "results.json")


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


def sha(path):
    return state.sha256_file(path) if os.path.isfile(path) else None


def status_summary(project):
    status = project.status()
    raw = {}
    for op in ("plc_mode", "plc_run_status"):
        try:
            resp = project.host.call(op, id=project.id)
            raw[op] = {"rc": resp.get("rc"), "data": resp.get("data")}
        except Exception as exc:  # noqa: BLE001
            raw[op] = {"error": str(exc)[:300]}
    run_raw = raw.get("plc_run_status") or {}
    mode_raw = raw.get("plc_mode") or {}
    return {
        "status": status,
        "raw": raw,
        "run_status_matches_host_status":
            status.get("run_status") == ((run_raw.get("data") or {}).get("status")
                                         if run_raw.get("rc") == 0 else None),
        "mode_matches_host_mode":
            status.get("mode") == ((mode_raw.get("data") or {}).get("mode")
                                   if mode_raw.get("rc") == 0 else None),
    }


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(),
               "engine": "GX Works3 1.130.0.1 / FX5U / GX Simulator3",
               "sample": SAMPLE}
    results["sample_sha_before"] = sha(SAMPLE)
    copy = os.path.join(WORK, "sim_status.gx3")
    shutil.copy2(SAMPLE, copy)
    results["copy_sha_before"] = sha(copy)

    with own_gx() as gx:
        project = gx.open(copy)
        try:
            results["status_before_sim"] = status_summary(project)
            try:
                r = project.sim_start(wait=60.0, run_dir=os.path.join(WORK, "sim_start"))
                results["sim_start"] = {"ok": bool(r),
                                        "is_simulating": project.is_simulating(),
                                        "receipt": getattr(project, "_last_receipt", None)}
            except Gx3Error as exc:
                results["sim_start"] = {"code": exc.code, "exit_code": exc.exit_code,
                                        "message": str(exc)[:400],
                                        "receipt": getattr(exc, "receipt", None)}
            try:
                results["status_with_sim"] = status_summary(project)
                results["buttons"] = project.sim_buttons()
            except Exception as exc:  # noqa: BLE001
                results["status_with_sim"] = {"error": str(exc)[:300]}
            if results.get("sim_start", {}).get("ok"):
                try:
                    hwnd = project.plc_stop(run_dir=os.path.join(WORK, "plc_stop"))
                    receipt_path = getattr(project, "_last_receipt", None)
                    receipt = state.read_json(receipt_path) if receipt_path else {}
                    results["plc_stop"] = {
                        "hwnd": hwnd, "receipt": receipt_path,
                        "outcome": receipt.get("outcome"),
                        "op": receipt.get("op"),
                        "gui_actions": receipt.get("gui_actions"),
                        "checks": [(c.get("name"), c.get("ok"))
                                   for c in (receipt.get("checks") or [])],
                    }
                    results["status_after_stop"] = status_summary(project)
                except Gx3Error as exc:
                    results["plc_stop"] = {"code": exc.code, "exit_code": exc.exit_code,
                                           "message": str(exc)[:400],
                                           "receipt": getattr(exc, "receipt", None)}
        finally:
            try:
                project.sim_stop(run_dir=os.path.join(WORK, "sim_stop"))
                results["sim_stop"] = {"ok": True,
                                       "receipt": getattr(project, "_last_receipt", None)}
            except Exception as exc:  # noqa: BLE001
                results["sim_stop"] = {"error": str(exc)[:400]}
            try:
                project.close()
            except Exception:  # noqa: BLE001
                pass

    results["copy_sha_after"] = sha(copy)
    results["sample_sha_after"] = sha(SAMPLE)
    results["sample_untouched"] = sha(SAMPLE) == results["sample_sha_before"]
    state.write_json(RESULTS, results)
    print(json.dumps({"results": RESULTS, "keys": sorted(results)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
