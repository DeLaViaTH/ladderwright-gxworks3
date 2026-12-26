"""Live probe: which ``object_type`` does DeleteProjectViewObject accept?

Adds one ST FB to a fresh copy, asks GX for the message behind 0x1902, then
tries ``delete_object`` with object_type 0..10 until one succeeds (rc == 0).
Only work copies are touched.  Run via gx3ctl.ps1 with GX3CTL_ENTRY.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import gate, state  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402
from gxw3ctl.host import GxError, Host  # noqa: E402

RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "probe_delete_object", RUN)
RESULTS = os.path.join(WORK, "results.json")
SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
LABELS = [{"name": "LampIn", "data_type": "BOOL", "class": "VAR_INPUT"},
          {"name": "LampOut", "data_type": "BOOL", "class": "VAR_OUTPUT"}]


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(), "script": "probe_delete_object.py",
               "engine": "GX Works3 1.130.0.1 / FX5U", "attempts": {}}
    state.write_json(RESULTS, results)
    copy = os.path.join(WORK, "delete_probe.gx3")
    shutil.copy2(SAMPLE, copy)
    host = Host(use_env_port=False, log=os.path.join(WORK, "host.log"))
    gx = GxWorks3(host=host)
    try:
        project = gx.open(copy)
        try:
            # message behind the observed 0x1902
            for code in (0x1902, 0x1903):
                try:
                    results["message_%04x" % code] = project.error_message(code)
                except Exception as exc:  # noqa: BLE001
                    results["message_%04x_error" % code] = "%s: %s" % (
                        type(exc).__name__, str(exc)[:200])
            added = project.add_st_pou("FB_DelProbe", "LampOut := LampIn;",
                                       local_labels=[dict(l) for l in LABELS],
                                       run_dir=os.path.join(WORK, "run_add"))
            results["add_outcome"] = added.get("outcome")
            results["pous_before"] = sorted(gate.pous(
                project.export_xml_text()))
            for obj_type in range(0, 11):
                try:
                    data = project._call("delete_object", name="FB_DelProbe",
                                         object_type=int(obj_type))
                    results["attempts"][str(obj_type)] = {"ok": True, "data": data}
                    results["success_type"] = obj_type
                    break
                except GxError as exc:
                    results["attempts"][str(obj_type)] = {
                        "rc": "0x%08x" % (exc.rc & 0xFFFFFFFF),
                        "hr": "0x%08x" % (exc.hr & 0xFFFFFFFF),
                        "message": str(exc)[:200]}
                except Gx3Error as exc:
                    results["attempts"][str(obj_type)] = {
                        "code": exc.code, "message": str(exc)[:200]}
            results["pous_after"] = sorted(gate.pous(
                project.export_xml_text()))
        finally:
            try:
                project.close()
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        results["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:600])
    finally:
        try:
            gx.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            host.close()
        except Exception:  # noqa: BLE001
            pass
    results["finished"] = state.now_iso()
    state.write_json(RESULTS, results)
    print(json.dumps({"results": RESULTS,
                      "success_type": results.get("success_type"),
                      "attempts": results.get("attempts"),
                      "message_1902": results.get("message_1902"),
                      "error": results.get("error")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
