"""Live post-fix re-run (P0c): live checks for review fixes that change what a
live host call does, on a copy under tests/work/live_postfix/<stamp>.

    $env:GX3CTL_ENTRY = 'tools\\live_postfix_rerun.py'
    powershell -NoProfile -ExecutionPolicy Bypass -File .\\gx3ctl.ps1

Covers: status mapping, import_xml default rebuild+save+cold reopen,
rebuild action save+cold reopen, reused-run-dir refusal before mutation,
and a fresh cold reopen of the saved copy.  The sample archive is never
opened writable.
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

from gxw3ctl import authoring, gate, state  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402
from gxw3ctl.host import Host  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_postfix", RUN)
RESULTS = os.path.join(WORK, "results.json")


@contextmanager
def own_gx(tag="own"):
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


def checks_of(receipt):
    if not isinstance(receipt, dict):
        return []
    return [(c.get("name"), c.get("ok")) for c in (receipt.get("checks") or [])]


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
    expected = (run_raw.get("data") or {}).get("status") \
        if run_raw.get("rc") == 0 else None
    mode_raw = raw.get("plc_mode") or {}
    expected_mode = (mode_raw.get("data") or {}).get("mode") \
        if mode_raw.get("rc") == 0 else None
    return {
        "status": status,
        "raw": raw,
        "run_status_matches_host_status": status.get("run_status") == expected,
        "mode_matches_host_mode": status.get("mode") == expected_mode,
    }


def summarize_action(res):
    receipt = state.read_json(res["receipt"]) if res.get("receipt") else None
    return {
        "outcome": res.get("outcome"),
        "receipt": res.get("receipt"),
        "receipt_exists": bool(res.get("receipt") and os.path.isfile(res["receipt"])),
        "cold_reopen_ok": (res.get("cold_reopen") or {}).get("ok"),
        "offline_verify_ok": (res.get("offline_verify") or {}).get("ok"),
        "checks": checks_of(receipt),
        "steps": [s.get("name") for s in (res.get("steps") or [])],
        "receipt_outcome": (receipt or {}).get("outcome"),
        "diff_equal": (res.get("diff_summary") or {}).get("equal"),
    }


def summarize_error(exc):
    return {"code": exc.code, "exit_code": exc.exit_code, "message": str(exc)[:400],
            "receipt": getattr(exc, "receipt", None)}


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(),
               "engine": "GX Works3 1.130.0.1 / FX5U (hidden host, no simulator)",
               "sample": SAMPLE}
    results["sample_sha_before"] = sha(SAMPLE)
    copy = os.path.join(WORK, "postfix.gx3")
    shutil.copy2(SAMPLE, copy)
    results["copy_sha_before"] = sha(copy)

    with own_gx(tag="postfix") as gx:
        project = gx.open(copy)
        try:
            results["A_status_before"] = status_summary(project)
            results["flags_before"] = project.flags()

            # B) import_xml with its defaults (rebuild=True, save=True): the
            #    pre-fix path committed without saving or cold-reopening.
            text = project.export_xml_text()
            payload = authoring.build_import(text, {"pous": [{
                "name": "FB_PostFix", "pou_type": "function_block", "language": "st",
                "local_labels": [{"name": "iVal", "data_type": "INT",
                                  "class": "VAR_INPUT"},
                                 {"name": "oVal", "data_type": "INT",
                                  "class": "VAR_OUTPUT"}],
                "st_text": "oVal := iVal + 2;"}]})
            payload_path = os.path.join(WORK, "payload_FB_PostFix.xml")
            with open(payload_path, "wb") as handle:
                handle.write(payload)
            sha_before = sha(copy)
            try:
                res = project.import_xml(payload_path, run_dir=os.path.join(WORK, "run_import"))
                summary = summarize_action(res)
                summary["file_changed"] = sha(copy) != sha_before
                summary["pous_after"] = sorted(gate.pous(project.export_xml_text()))
                results["B_import_xml_defaults"] = summary
                import_run = os.path.join(WORK, "run_import")
            except Gx3Error as exc:
                results["B_import_xml_defaults"] = {
                    "error": summarize_error(exc), "file_changed": sha(copy) != sha_before}
                import_run = os.path.join(WORK, "run_import")

            # C) rebuild action: must save + cold reopen before committed.
            sha_before = sha(copy)
            try:
                res = project.rebuild(run_dir=os.path.join(WORK, "run_rebuild"))
                summary = summarize_action(res)
                summary["file_changed"] = sha(copy) != sha_before
                results["C_rebuild_action"] = summary
            except Gx3Error as exc:
                results["C_rebuild_action"] = {
                    "error": summarize_error(exc), "file_changed": sha(copy) != sha_before}

            # D) reusing the committed run dir must refuse before mutation.
            sha_before = sha(copy)
            try:
                res = project.import_xml(payload_path, run_dir=import_run)
                results["D_reused_run_dir"] = {"unexpected": "accepted",
                                               "outcome": res.get("outcome")}
            except Gx3Error as exc:
                results["D_reused_run_dir"] = {
                    "code": exc.code, "exit_code": exc.exit_code,
                    "file_unchanged": sha(copy) == sha_before,
                    "message": str(exc)[:300],
                    "receipt": getattr(exc, "receipt", None)}
            results["flags_after"] = project.flags()
            results["A_status_after"] = status_summary(project)
        finally:
            try:
                project.close()
            except Exception:  # noqa: BLE001
                pass

    # E) fresh host, read-only: the saved copy must cold-reopen with the POU.
    with own_gx(tag="cold") as gx:
        project = gx.open(copy, readonly=True)
        try:
            results["E_cold_reopen"] = {
                "pous": sorted(gate.pous(project.export_xml_text())),
                "sha": sha(copy),
                "flags": project.flags(),
            }
        finally:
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
