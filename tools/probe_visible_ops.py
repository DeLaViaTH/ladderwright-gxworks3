"""Live probe: object rename/delete on a visible (ui=0) project, comments op
arguments with real label names, and monitor_all/monitor_pou on a simulator.

Fresh copies only; no original project touched.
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
WORK = os.path.join(ROOT, "tests", "work", "probe_visible_ops", RUN)
RESULTS = os.path.join(WORK, "results.json")
SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
LABELS = [{"name": "LampIn", "data_type": "BOOL", "class": "VAR_INPUT"},
          {"name": "LampOut", "data_type": "BOOL", "class": "VAR_OUTPUT"}]


def fresh(name):
    path = os.path.join(WORK, name)
    shutil.copy2(SAMPLE, path)
    return path


def result_of(fn):
    try:
        return {"ok": True, "value": fn()}
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, GxError):
            return {"ok": False, "error": "rc=0x%08x" % (exc.rc & 0xFFFFFFFF)}
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, str(exc)[:220])}


def probe_visible():
    out = {}
    copy = fresh("visible_ops.gx3")
    host = Host(use_env_port=False, log=os.path.join(WORK, "visible_ops.log"))
    gx = GxWorks3(host=host)
    try:
        proj = gx.open(copy, ui=0)
        try:
            out["flags_before"] = result_of(proj.flags)
            out["pous_before"] = result_of(lambda: sorted(gate.pous(proj.export_xml_text())))
            out["rename"] = result_of(lambda: proj._call(
                "rename_object", name="ProgPou", new_name="ProgPouVis",
                object_type=1))
            out["flags_after_rename"] = result_of(proj.flags)
            out["export_after_rename"] = result_of(lambda: len(proj.export_xml_text()))
            out["pous_after_rename"] = result_of(
                lambda: sorted(gate.pous(proj.export_xml_text())))
            out["save_after_rename"] = result_of(lambda: proj._save_raw())
            out["export_after_save"] = result_of(lambda: len(proj.export_xml_text()))
            out["pous_after_save"] = result_of(
                lambda: sorted(gate.pous(proj.export_xml_text())))
            # delete the renamed POU (object_type 1)
            out["delete_after_rename"] = result_of(lambda: proj._call(
                "delete_object", name="ProgPouVis", object_type=1))
            out["flags_after_delete"] = result_of(proj.flags)
            out["pous_after_delete"] = result_of(
                lambda: sorted(gate.pous(proj.export_xml_text())))
            out["global_labels"] = result_of(proj.global_labels)
            labels = (out["global_labels"].get("value") or []) if out["global_labels"].get("ok") else []
            out["comments_variants"] = {}
            name = None
            if labels:
                first = labels[0]
                name = first.get("name") if isinstance(first, dict) else str(first)
            for cand in [n for n in (name, "Lamp", "ProgPou") if n]:
                out["comments_variants"]["%s|" % cand] = result_of(lambda c=cand: proj._call(
                    "comments", devices=[c], context="", object_type=0x800, properties=-1))
                out["comments_variants"]["%s|ProgPou" % cand] = result_of(
                    lambda c=cand: proj._call("comments", devices=[c], context="ProgPou",
                                             object_type=0x800, properties=-1))
        finally:
            try:
                proj.close()
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        out["fatal"] = "%s: %s" % (type(exc).__name__, str(exc)[:300])
    finally:
        try:
            gx.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            host.close()
        except Exception:  # noqa: BLE001
            pass
    return out


def probe_monitor():
    out = {}
    copy = fresh("monitor.gx3")
    host = Host(use_env_port=False, log=os.path.join(WORK, "monitor.log"))
    gx = GxWorks3(host=host)
    proj = None
    try:
        proj = gx.open(copy)
        out["sim_start"] = result_of(lambda: proj.sim_start(wait=60.0,
                                                            run_dir=os.path.join(WORK, "sim_start")))
        time.sleep(1.0)
        out["is_online"] = result_of(proj.is_online)
        out["buttons"] = result_of(lambda: {k: v.get("enabled") for k, v in
                                            (proj.sim_buttons() or {}).items()})
        for label, call in (
                ("monitor_all_0", lambda: proj._call("monitor_all", action=0)),
                ("monitor_all_1", lambda: proj._call("monitor_all", action=1)),
                ("monitor_all_2", lambda: proj._call("monitor_all", action=2)),
                ("monitor_pou_0", lambda: proj._call(
                    "monitor_pou", pou="ProgPou", action=0,
                    fb_instance="", location="")),
                ("monitor_pou_1", lambda: proj._call(
                    "monitor_pou", pou="ProgPou", action=1,
                    fb_instance="", location=""))):
            out[label] = result_of(call)
        # try opening the online path then monitoring again
        out["online_open_raw"] = result_of(lambda: proj._call(
            "online_open", operation=1))
        out["monitor_all_after_online"] = result_of(
            lambda: proj._call("monitor_all", action=0))
        out["monitor_pou_after_online"] = result_of(
            lambda: proj._call("monitor_pou", pou="ProgPou", action=0,
                               fb_instance="", location=""))
        # click RUN and try again
        out["plc_run"] = result_of(lambda: proj.plc_run(
            run_dir=os.path.join(WORK, "plc_run")))
        time.sleep(1.0)
        out["monitor_all_after_run"] = result_of(
            lambda: proj._call("monitor_all", action=0))
        out["monitor_pou_after_run"] = result_of(
            lambda: proj._call("monitor_pou", pou="ProgPou", action=0,
                               fb_instance="", location=""))
    except Exception as exc:  # noqa: BLE001
        out["fatal"] = "%s: %s" % (type(exc).__name__, str(exc)[:300])
    finally:
        if proj is not None:
            try:
                proj.sim_stop(run_dir=os.path.join(WORK, "sim_stop"))
            except Exception:  # noqa: BLE001
                pass
            try:
                proj.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            gx.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            host.close()
        except Exception:  # noqa: BLE001
            pass
    return out


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(), "script": "probe_visible_ops.py",
               "engine": "GX Works3 1.130.0.1 / FX5U / GX Simulator3",
               "visible": {}, "monitor": {}}
    state.write_json(RESULTS, results)
    results["visible"] = probe_visible()
    state.write_json(RESULTS, results)
    results["monitor"] = probe_monitor()
    results["finished"] = state.now_iso()
    state.write_json(RESULTS, results)
    print(json.dumps({"results": RESULTS,
                      "visible": {k: v for k, v in results["visible"].items()
                                  if k != "comments_variants"},
                      "comments_variants": results["visible"].get("comments_variants"),
                      "monitor": results["monitor"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
