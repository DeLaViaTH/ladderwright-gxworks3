"""Live probe: verify / comments / rename / delete argument shapes.

The 56-capability sweep hit 0x1001 (verify, comments), 0x1901 (export after
rename) and 0x1902 (delete FB) on 1.130/FX5U.  This probe tries argument
variants on fresh copies so the capability scenarios can use a working shape.
The sample archive is never modified.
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
WORK = os.path.join(ROOT, "tests", "work", "probe_sweep_failures", RUN)
RESULTS = os.path.join(WORK, "results.json")
SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
LABELS = [{"name": "LampIn", "data_type": "BOOL", "class": "VAR_INPUT"},
          {"name": "LampOut", "data_type": "BOOL", "class": "VAR_OUTPUT"}]


def fresh(name):
    path = os.path.join(WORK, name)
    shutil.copy2(SAMPLE, path)
    return path


def rc_of(exc):
    if isinstance(exc, GxError):
        return "rc=0x%08x" % (exc.rc & 0xFFFFFFFF)
    return "%s:%s" % (type(exc).__name__, getattr(exc, "code", "")) + " " + str(exc)[:120]


def result_of(fn):
    try:
        return {"ok": True, "value": fn()}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": rc_of(exc) if isinstance(exc, GxError) else
                "%s: %s" % (type(exc).__name__, str(exc)[:220])}


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(), "script": "probe_sweep_failures.py",
               "engine": "GX Works3 1.130.0.1 / FX5U", "probes": {}}
    state.write_json(RESULTS, results)
    host = Host(use_env_port=False, log=os.path.join(WORK, "host.log"))
    gx = GxWorks3(host=host)
    try:
        # ---------- A: verify variants ------------------------------------
        verify = {}
        copy_a = fresh("verify_a.gx3")
        other = fresh("verify_b.gx3")
        report_file = os.path.join(WORK, "verify_report.txt")
        report_dir = os.path.join(WORK, "verify_report_dir")
        os.makedirs(report_dir, exist_ok=True)
        proj = gx.open(copy_a, readonly=True)
        try:
            for label, kwargs in (
                    ("other_empty_report", {"other_path": other}),
                    ("other_report_file", {"other_path": other,
                                           "report_dir": report_file}),
                    ("other_report_dir", {"other_path": other,
                                          "report_dir": report_dir}),
                    ("self_empty_report", {"other_path": copy_a}),
                    ("other_report_with_headers", {
                        "other_path": other, "report_dir": report_file,
                        "source_header": "A", "destination_header": "B"})):
                verify[label] = result_of(lambda kw=kwargs: proj._call("verify", **kw))
        finally:
            proj.close()
        results["probes"]["verify"] = verify
        # ---------- B: comments variants ----------------------------------
        comments = {}
        copy_b = fresh("comments.gx3")
        proj = gx.open(copy_b, readonly=True)
        try:
            combos = [
                ("D100", "", 0x800, -1),
                ("D100", "ProgPou", 0x800, -1),
                ("D100", "ProgPou", 0, -1),
                ("D100", "ProgPou", 1, -1),
                ("D100", "", 0, -1),
                ("D100", "", 1, -1),
                ("D100", "GlobalLabel", 0x800, -1),
                ("D100", "DeviceComment", 0x800, -1),
                ("D100", "ProgPou", 0x800, 0),
                ("SD0", "ProgPou", 0x800, -1),
                ("D100", "ProgPou", 4, -1),
                ("Lamp", "", 0x800, -1),
                ("Lamp", "ProgPou", 0x800, -1),
            ]
            for label, ctx, otype, props in combos:
                key = "%s|%s|%s|%s" % (label, ctx, otype, props)
                comments[key] = result_of(lambda c=ctx, o=otype, p=props, d=label:
                                          proj._call("comments", devices=[d],
                                                     context=c, object_type=o,
                                                     properties=p))
        finally:
            proj.close()
        results["probes"]["comments"] = comments
        # ---------- C: rename object types --------------------------------
        rename = {}
        for otype in range(0, 8):
            copy_c = fresh("rename_%d.gx3" % otype)
            proj = gx.open(copy_c)
            try:
                r = {"rename": result_of(lambda o=otype, p=proj: p._call(
                    "rename_object", name="ProgPou",
                    new_name="ProgPouCap%d" % o, object_type=o))}
                if r["rename"]["ok"]:
                    r["flags"] = result_of(lambda p=proj: p.flags())
                    r["export"] = result_of(lambda p=proj: len(p.export_xml_text()))
                    r["pous"] = result_of(lambda p=proj: sorted(gate.pous(p.export_xml_text())))
                    r["save"] = result_of(lambda p=proj: p._save_raw())
                    r["export_after_save"] = result_of(
                        lambda p=proj: len(p.export_xml_text()))
                rename[str(otype)] = r
                if r["rename"]["ok"] and r.get("export", {}).get("ok"):
                    break
            finally:
                try:
                    proj.close()
                except Exception:  # noqa: BLE001
                    pass
        results["probes"]["rename"] = rename
        # ---------- D: delete object types --------------------------------
        delete = {}
        copy_d = fresh("delete.gx3")
        proj = gx.open(copy_d)
        try:
            added = proj.add_st_pou("FB_DelProbe", "LampOut := LampIn;",
                                    local_labels=[dict(l) for l in LABELS],
                                    run_dir=os.path.join(WORK, "run_add"))
            delete["add_outcome"] = added.get("outcome")
            delete["pous_before"] = sorted(gate.pous(proj.export_xml_text()))
            for otype in range(0, 12):
                r = result_of(lambda o=otype, p=proj: p._call(
                    "delete_object", name="FB_DelProbe", object_type=o))
                delete["type_%d" % otype] = r
                if r["ok"]:
                    delete["success_type"] = otype
                    break
            delete["pous_after"] = sorted(gate.pous(proj.export_xml_text()))
            for code in (0x1901, 0x1902, 0x1001):
                try:
                    delete["msg_%04x" % code] = proj.error_message(code)
                except Exception as exc:  # noqa: BLE001
                    delete["msg_%04x_error" % code] = "%s: %s" % (
                        type(exc).__name__, str(exc)[:160])
        finally:
            try:
                proj.close()
            except Exception:  # noqa: BLE001
                pass
        results["probes"]["delete"] = delete
    except Exception as exc:  # noqa: BLE001
        results["fatal"] = "%s: %s" % (type(exc).__name__, str(exc)[:500])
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
                      "verify": results["probes"].get("verify"),
                      "comments": results["probes"].get("comments"),
                      "rename": results["probes"].get("rename"),
                      "delete": results["probes"].get("delete"),
                      "fatal": results.get("fatal")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
