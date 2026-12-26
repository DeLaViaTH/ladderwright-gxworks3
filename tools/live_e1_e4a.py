"""Live E1 (PRM-first / body-empty) and E4a (comment rules / device comments).

Run via gx3ctl.ps1 with GX3CTL_ENTRY set.  Everything happens on copies under
tests/work/live_e1_e4a; the original sample is never opened writable.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import traceback
from contextlib import contextmanager

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gxw3ctl import (authoring, commit, gate, model, state, xmldiff)  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402
from gxw3ctl.host import Host  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
WORK = os.path.join(ROOT, "tests", "work", "live_e1_e4a")
PLCFORMAT = os.path.join(ROOT, "tests", "work", "e0", "plcformat")
RUN = time.strftime("%Y%m%dT%H%M%S")
RESULTS = os.path.join(WORK, "results_%s.json" % RUN)


def run_dir(name):
    """Every invocation gets a fresh run dir: receipts are immutable."""
    return os.path.join(WORK, "%s_%s" % (name, RUN))


@contextmanager
def own_gx(run_dir=None, tag="own"):
    host = Host(use_env_port=False, log=os.path.join(WORK, tag + ".log"))
    gx = GxWorks3(host=host, run_dir=run_dir)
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


def safe(label, fn, results):
    try:
        results[label] = fn()
    except Gx3Error as exc:
        results[label] = {"error": exc.code, "message": str(exc), "exit_code": exc.exit_code,
                          "details": exc.details, "receipt": str(getattr(exc, "receipt", None))}
    except Exception as exc:  # noqa: BLE001
        results[label] = {"error": type(exc).__name__, "message": str(exc),
                          "trace": traceback.format_exc()[-1500:]}


def sha(path):
    return state.sha256_file(path) if os.path.isfile(path) else None


def model_payload(text, name="FB_Prm"):
    return authoring.build_import(text, {"pous": [{
        "name": name, "pou_type": "function_block", "language": "st",
        "local_labels": [{"name": "iVal", "data_type": "INT", "class": "VAR_INPUT"},
                         {"name": "oVal", "data_type": "INT", "class": "VAR_OUTPUT"}],
        "st_text": "oVal := iVal + 1;"}]})


def e1_case(gx, path, results, with_prm):
    entry = {}
    project = gx.create(path, cpu="FX5U", language="ladder")
    try:
        entry["flags_after_create"] = project.flags()
        export0 = project.export_xml_text()
        info0 = gate.pous(export0)
        entry["pous_after_create"] = sorted(info0)
        prog = info0.get("ProgPou") or {}
        entry["prog_body_ladder_count"] = len(prog.get("ladder") or [])
        entry["prog_st_present"] = bool(prog.get("st"))
        entry["export_has_executable_rows"] = any(
            not str(x).strip().startswith(";") for x in (prog.get("ladder") or []))
        prm_result = None
        if with_prm:
            prm_result = project.import_plc_format(PLCFORMAT, consent=True)
            entry["import_plc_format"] = {
                "outcome": prm_result.get("outcome"),
                "data": prm_result.get("data"),
                "checks": prm_result.get("checks"),
                "receipt": prm_result.get("receipt"),
            }
            rb = project.rebuild()
            entry["rebuild_after_prm"] = rb.get("rebuild")
            entry["flags_after_prm_rebuild"] = project.flags()
        payload = model_payload(export0, name="FB_Prm" if with_prm else "FB_NoPrm")
        payload_path = os.path.join(WORK, "payload_%s.xml" % ("prm" if with_prm else "noprm"))
        with open(payload_path, "wb") as handle:
            handle.write(payload)
        try:
            result = project.apply_xml(payload_path, rebuild=True, save=True,
                                       run_dir=run_dir("run_apply_" + ("prm" if with_prm else "noprm")))
            entry["apply_xml"] = {
                "outcome": result.get("outcome"),
                "import": result.get("import"),
                "rebuild": result.get("rebuild"),
                "diff_summary": result.get("diff_summary"),
                "checks": result.get("checks"),
                "receipt": result.get("receipt"),
                "cold_reopen": {k: v for k, v in (result.get("cold_reopen") or {}).items()
                                if k != "export_text"},
                "offline_verify": result.get("offline_verify"),
            }
            entry["flags_after_apply"] = project.flags()
            after = project.export_xml_text()
            entry["pous_after_apply"] = sorted(gate.pous(after))
        except Gx3Error as exc:
            entry["apply_xml_error"] = {"code": exc.code, "message": str(exc),
                                        "exit_code": exc.exit_code,
                                        "details": exc.details,
                                        "receipt": str(getattr(exc, "receipt", None))}
        entry["file_exists_after"] = os.path.isfile(path)
        entry["sha_after"] = sha(path)
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    return entry


def e1(gx, results):
    noprm = os.path.join(WORK, "e1_noprm.gx3")
    prm = os.path.join(WORK, "e1_prm.gx3")
    for path in (noprm, prm):
        if os.path.exists(path):
            os.remove(path)
    e1_section = {}
    safe("E1_case_A_no_prm", lambda: e1_case(gx, noprm, results, False), e1_section)
    safe("E1_case_B_prm_first", lambda: e1_case(gx, prm, results, True), e1_section)
    e1_section["notes"] = {
        "plc_format_source": PLCFORMAT,
        "prm_files": [f for f in os.listdir(os.path.join(PLCFORMAT, "$MELPRJ$"))
                      if f.endswith(".PRM")] if os.path.isdir(os.path.join(PLCFORMAT, "$MELPRJ$")) else [],
        "flags_mode_factor": "not varied in this run",
        "body_empty_factor": "prog_body_ladder_count / export_has_executable_rows per case",
    }
    results["E1"] = e1_section


def e4a(gx, results):
    import re
    copy = os.path.join(WORK, "e4a_comments.gx3")
    shutil.copy2(SAMPLE, copy)
    section = {"sha_before": sha(copy)}
    project = gx.open(copy)
    try:
        text = project.export_xml_text()
        rows = gate.pous(text).get("ProgPou", {}).get("ladder") or []
        section["existing_ladder_rows"] = len(rows)
        good = [";* E4A: comment before first rung", "LD X0", "OUT M0",
                ";* E4A: comment before second rung", "LD X1", "OUT M1", "END"]
        try:
            result = project.write_ladder("ProgPou", good, rebuild=True, save=True,
                                          run_dir=run_dir("run_e4a"))
            section["write_ladder_good"] = {
                "outcome": result.get("outcome"),
                "import": result.get("import"), "rebuild": result.get("rebuild"),
                "diff_summary": result.get("diff_summary"),
                "checks": result.get("checks"),
                "cold_reopen": {k: v for k, v in (result.get("cold_reopen") or {}).items()
                                if k != "export_text"},
                "receipt": result.get("receipt"),
            }
            after_good = project.export_xml_text()
            section["readback_ladder"] = gate.pous(after_good).get("ProgPou", {}).get("ladder")
            section["structured"] = model.ladder.parse(section["readback_ladder"]).to_dict()
        except Gx3Error as exc:
            section["write_ladder_good_error"] = {"code": exc.code, "message": str(exc),
                                                  "details": exc.details,
                                                  "receipt": str(getattr(exc, "receipt", None))}
        # native bad payload: comment inside a rung, validator bypassed on purpose
        text2 = project.export_xml_text()
        bad_text = authoring.set_ladder(text2, "ProgPou",
                                        ["LD X0", ";* E4A bad comment inside rung", "OUT M0", "END"])
        bad_payload = bad_text.encode("utf-16")
        sha_before_bad = sha(copy)
        try:
            commit.run_xml_change(project, "import_xml", payload_bytes=bad_payload,
                                  validate_payload=False, rebuild=True, save=True,
                                  run_dir=run_dir("run_e4a_bad"))
            section["bad_comment"] = {"unexpected": "import succeeded"}
        except Gx3Error as exc:
            section["bad_comment"] = {
                "code": exc.code, "exit_code": exc.exit_code,
                "details": exc.details, "message": str(exc),
                "receipt": str(getattr(exc, "receipt", None)),
                "sha_before": sha_before_bad, "sha_after": sha(copy),
                "file_unchanged": sha_before_bad == sha(copy),
                "flags_after": project.flags(),
            }
        # recover after the failed import (in-memory project may be modified)
        try:
            rec = project.rebuild()
            section["recover_rebuild"] = {"rebuild": rec.get("rebuild"),
                                          "checks": rec.get("checks"),
                                          "receipt": rec.get("receipt")}
            section["flags_after_recover"] = project.flags()
        except Gx3Error as exc:
            section["recover_error"] = {"code": exc.code, "message": str(exc)}
        # device comments: merge one new comment + explicit remove of SM0
        try:
            res = project.apply_comments({"D100": "E4A TEST COMMENT"}, remove=["SM0"],
                                         rebuild=True, save=True,
                                         run_dir=run_dir("run_e4a_comments"))
            section["comments_apply"] = {
                "outcome": res.get("outcome"), "comments": res.get("comments"),
                "checks": res.get("checks"), "diff_summary": res.get("diff_summary"),
                "receipt": res.get("receipt"),
                "cold_reopen": {k: v for k, v in (res.get("cold_reopen") or {}).items()
                                if k != "export_text"},
            }
            after = project.export_xml_text()
            comments = gate.device_comments(after)
            section["comments_readback"] = {
                "count": gate.device_comment_count(after),
                "D100": comments.get("D100"),
                "SM0_present": "SM0" in comments,
                "D100_present": "D100" in comments,
            }
        except Gx3Error as exc:
            section["comments_apply_error"] = {"code": exc.code, "message": str(exc),
                                               "details": exc.details,
                                               "receipt": str(getattr(exc, "receipt", None))}
        # Z0 must be rejected before any host call
        sha_before_z = sha(copy)
        try:
            project.apply_comments({"Z0": "must be rejected"})
            section["z0"] = {"unexpected": "accepted"}
        except Gx3Error as exc:
            section["z0"] = {"code": exc.code, "message": str(exc),
                             "sha_unchanged": sha(copy) == sha_before_z,
                             "receipt": str(getattr(exc, "receipt", None))}
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    section["sha_after"] = sha(copy)
    results["E4a"] = section


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(), "engine": "GX Works3 1.130.0.1 / FX5U"}
    with own_gx(tag="e1") as gx:
        e1(gx, results)
    with own_gx(tag="e4a") as gx:
        e4a(gx, results)
    state.write_json(RESULTS, results)
    state.write_json(os.path.join(WORK, "results.json"), results)
    print(json.dumps({"results": RESULTS, "sections": sorted(results)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
