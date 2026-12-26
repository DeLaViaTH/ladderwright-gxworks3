"""Live E0 experiment (run via gx3ctl.ps1 with GX3CTL_ENTRY set).

Uses copies under tests/work/live_e0 only.  Records raw JSON results and prints
a short summary; docs/experiments/E0.md is written from the JSON by hand.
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

from gxw3ctl import authoring, commit, fingerprint, state, xmldiff  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.host import Host  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
WORK = os.path.join(ROOT, "tests", "work", "live_e0")
RESULTS = os.path.join(WORK, "results.json")


def fresh_copy(name):
    os.makedirs(WORK, exist_ok=True)
    target = os.path.join(WORK, name)
    shutil.copy2(SAMPLE, target)
    return target


def sha(path):
    return state.sha256_file(path) if os.path.isfile(path) else None


def export_text(project):
    return project.export_xml_text()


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


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(), "engine": "GX Works3 1.130.0.1 / FX5U", "flows": {}}
    flow = results["flows"]

    # --- E0a/E0c: open side effects --------------------------------------
    copy = fresh_copy("base.gx3")
    s0 = sha(copy)
    entry = {"sha_before": s0}
    with own_gx() as gx:
        t0 = time.time()
        project = gx.open(copy, readonly=True)
        entry["open_readonly_s"] = round(time.time() - t0, 2)
        entry["plc_type"] = project.plc_type()
        entry["flags_after_open_ro"] = project.flags()
        entry["pous"] = project.pous()
        text = export_text(project)
        entry["export_chars"] = len(text)
        project.close()
    entry["sha_after_open_ro_export_close"] = sha(copy)
    entry["open_side_effect"] = entry["sha_after_open_ro_export_close"] != s0
    with own_gx() as gx:
        project = gx.open(copy)
        entry["flags_after_open_rw"] = project.flags()
        text2 = export_text(project)
        project.close()
    entry["sha_after_open_rw"] = sha(copy)
    entry["rw_diff_equal"] = xmldiff.diff_exports(text, text2)["equal"]
    flow["E0a_open_baseline"] = entry

    # --- E0a: strict save roundtrip (current pipeline) --------------------
    save_copy = fresh_copy("save_roundtrip.gx3")
    save_entry = {"sha_before_save": sha(save_copy)}
    with own_gx(run_dir=os.path.join(WORK, "run_save"), tag="save") as gx:
        project = gx.open(save_copy)
        save_entry["flags_before_save"] = project.flags()
        result = project.save()
        save_entry["outcome"] = result["outcome"]
        save_entry["receipt"] = result["receipt"]
        save_entry["checks"] = result["checks"]
        save_entry["cold_reopen"] = {k: v for k, v in (result.get("cold_reopen") or {}).items()
                                     if k != "export_text"}
        save_entry["offline_verify"] = result.get("offline_verify")
        project.close()
    save_entry["sha_after_save"] = sha(save_copy)
    flow["E0a_save_roundtrip"] = save_entry

    # --- E0b: cold reopen (fresh host) ------------------------------------
    with own_gx() as gx:
        project = gx.open(save_copy, readonly=True)
        warm = export_text(project)
        project.close()
    cold = commit.cold_reopen(save_copy, warm)
    cold_public = {k: v for k, v in cold.items() if k != "export_text"}
    cold_public["export_chars"] = len(cold.get("export_text") or "")
    flow["E0b_cold_reopen"] = cold_public

    # --- E0b-kill: save with own host, kill host, reopen ------------------
    kill_copy = fresh_copy("kill_after_save.gx3")
    kill_entry = {}
    host = Host(use_env_port=False, log=os.path.join(WORK, "kill_host.log"))
    try:
        gx = GxWorks3(host=host)
        project = gx.open(kill_copy)
        kill_entry["host_pid"] = host.pid
        host.snapshot_children()
        kill_entry["gx_children"] = [list(c) for c in host.gx_children]
        before = export_text(project)
        project._save_raw()
        after_save_sha = sha(kill_copy)
        # kill the host process we spawned (never by image name)
        host._proc.kill()
        host._proc.wait(timeout=30)
        kill_entry["killed"] = True
        kill_entry["children_killed"] = host.cleanup_children()
        from gxw3ctl.host import _child_pids
        kill_entry["children_after"] = [list(c) for c in _child_pids(host.pid)]
    except Exception as exc:  # noqa: BLE001
        kill_entry["error"] = "%s: %s" % (type(exc).__name__, exc)
    try:
        with own_gx(tag="reopen") as gx2:
            project2 = gx2.open(kill_copy, readonly=True)
            reopened = export_text(project2)
            project2.close()
        kill_entry["reopen_ok"] = True
        kill_entry["diff_equal"] = xmldiff.diff_exports(before, reopened)["equal"]
        kill_entry["sha_after_save"] = after_save_sha
        kill_entry["sha_after_kill"] = sha(kill_copy)
    except Exception as exc:  # noqa: BLE001
        kill_entry["reopen_error"] = "%s: %s" % (type(exc).__name__, exc)
    flow["E0b_kill_after_save"] = kill_entry

    # --- E0d: two hidden hosts, separate processes ------------------------
    coexist = {}
    hosts = []
    try:
        for index in (0, 1):
            h = Host(use_env_port=False, log=os.path.join(WORK, "coexist_%d.log" % index))
            hosts.append(h)
            g = GxWorks3(host=h)
            p = g.open(copy, readonly=True)
            coexist["host%d_pid" % index] = h.pid
            coexist["host%d_open" % index] = bool(p.pous())
            p.close()
        coexist["different_pids"] = coexist.get("host0_pid") != coexist.get("host1_pid")
        coexist["visible_gui_coexistence"] = "not exercised in this run"
    except Exception as exc:  # noqa: BLE001
        coexist["error"] = "%s: %s" % (type(exc).__name__, exc)
    finally:
        for h in hosts:
            try:
                h.close()
            except Exception:  # noqa: BLE001
                pass
    flow["E0d_hidden_coexistence"] = coexist

    # --- E0e: fingerprint --------------------------------------------------
    fp_before = fingerprint.fingerprint(copy)
    fp_after = fingerprint.fingerprint(save_copy)
    flow["E0e_fingerprint"] = {
        "sample": fingerprint.fingerprint_summary(fp_before),
        "saved_1_130": fingerprint.fingerprint_summary(fp_after),
        "saved_level": fp_after.get("level"),
        "saved_problems": fp_after.get("problems"),
        "sample_level": fp_before.get("level"),
    }

    # --- E0f: path behaviour ----------------------------------------------
    path_entry = {}
    for label, rel in (("spaces", "path with spaces/project copy.gx3"),
                       ("thai", "path ไทย/โปรเจกต์ copy.gx3")):
        target = os.path.join(WORK, rel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copy2(SAMPLE, target)
        try:
            with own_gx() as gx:
                project = gx.open(target, readonly=True)
                path_entry[label] = {"open": True, "pous": project.pous()}
                project.close()
        except Exception as exc:  # noqa: BLE001
            path_entry[label] = {"open": False, "error": "%s: %s"
                                 % (type(exc).__name__, exc)}
        path_entry[label]["canonical_path"] = state.canonical_path(target)
        path_entry[label]["policy_problems"] = state.path_problems(target)
    flow["E0f_paths"] = path_entry

    results["conclusion"] = {
        "E0a": "baseline open/export/close/save recorded above",
        "E0b": "cold reopen result recorded above",
        "E0e": "saved-by-1.130 project has no ConvertData/Progress.txt; fingerprint "
               "falls back to zip_config_stdb",
        "E0d": "hidden-hidden coexistence tested; visible GUI coexistence not exercised",
    }
    state.write_json(RESULTS, results)
    print(json.dumps({"results": RESULTS, "flows": sorted(flow)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
