"""Live M1 acceptance (run via gx3ctl.ps1 with GX3CTL_ENTRY set).

Covers the copy -> preview -> token apply -> publish -> restore flow on
copies under tests/work/live_m1.  The sample archive is never opened writable.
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

from gxw3ctl import authoring, commit, gate, state, transaction, xmldiff  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402
from gxw3ctl.host import Host  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_m1", RUN)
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


def payload_for(project, name="FB_Acc"):
    text = project.export_xml_text()
    payload = authoring.build_import(text, {"pous": [{
        "name": name, "pou_type": "function_block", "language": "st",
        "local_labels": [{"name": "iVal", "data_type": "INT", "class": "VAR_INPUT"},
                         {"name": "oVal", "data_type": "INT", "class": "VAR_OUTPUT"}],
        "st_text": "oVal := iVal + 2;"}]})
    path = os.path.join(WORK, "payload_%s.xml" % name)
    with open(path, "wb") as handle:
        handle.write(payload)
    return path


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(), "engine": "GX Works3 1.130.0.1 / FX5U"}
    sample_sha = sha(SAMPLE)
    results["sample_sha_before"] = sample_sha

    # --- A. transaction: preview (dry-run + token) -> apply (same run dir) ---
    copy_a = os.path.join(WORK, "work_a.gx3")
    shutil.copy2(SAMPLE, copy_a)
    with own_gx(tag="m1a") as gx:
        project = gx.open(copy_a)
        try:
            run = os.path.join(WORK, "run_tx")
            tx = transaction.Transaction(project, run_dir=run)
            payload = payload_for(project, "FB_Acc")
            before_sha = sha(copy_a)
            before_pous = sorted(gate.pous(project.export_xml_text()))
            prev = tx.preview("apply_xml", path=payload, rebuild=True, save=True)
            results["preview"] = {
                "outcome": prev.get("outcome"), "token_present": bool(prev.get("token")),
                "file_unchanged": sha(copy_a) == before_sha,
                "receipt": prev.get("receipt"),
                "preview_record": prev.get("preview"),
            }
            applied = tx.apply()
            after_sha = sha(copy_a)
            after_text = project.export_xml_text()
            results["apply"] = {
                "outcome": applied.get("outcome"),
                "receipt": applied.get("receipt"),
                "cold_reopen_ok": (applied.get("cold_reopen") or {}).get("ok"),
                "import": applied.get("import"),
                "rebuild": applied.get("rebuild"),
                "file_changed": after_sha != before_sha,
                "pous_after": sorted(gate.pous(after_text)),
                "before_pous": before_pous,
                "token": state.read_json(os.path.join(run, "token.json")),
                "checks_ok": all(c.get("ok") for c in (applied.get("checks") or [])),
                "diff_summary": applied.get("diff_summary"),
            }
            # token replay must be refused without touching the file
            try:
                tx.apply(token=prev.get("token"))
                results["replay"] = {"unexpected": "accepted"}
            except Gx3Error as exc:
                results["replay"] = {"code": exc.code, "exit_code": exc.exit_code,
                                     "file_unchanged": sha(copy_a) == after_sha}
        finally:
            try:
                project.close()
            except Exception:  # noqa: BLE001
                pass

    # --- B. publish the committed work copy over a target copy -------------
    target_b = os.path.join(WORK, "target_b.gx3")
    shutil.copy2(SAMPLE, target_b)
    target_sha_before = sha(target_b)
    with own_gx(tag="m1b") as gx:
        project = gx.open(copy_a)  # read-only inspection after apply
        try:
            results["post_apply_export"] = {
                "pous": sorted(gate.pous(project.export_xml_text()))}
        finally:
            try:
                project.close()
            except Exception:  # noqa: BLE001
                pass
    pub = transaction.publish(run, target_b, consent=True,
                              run_dir=os.path.join(WORK, "run_publish"))
    results["publish"] = {
        "outcome": pub.get("outcome"), "receipt": pub.get("receipt"),
        "backup": pub.get("backup"),
        "backup_sha_matches_original": sha(pub["backup"]["path"]) == target_sha_before,
        "published_equals_work_copy": sha(target_b) == sha(copy_a),
        "target_sha_before": target_sha_before,
        "target_sha_after": sha(target_b),
        "checks_ok": all(c.get("ok") for c in pub.get("checks") or []),
    }
    # the published target must cold-reopen and contain the new POU
    with own_gx(tag="m1c") as gx:
        project = gx.open(target_b, readonly=True)
        try:
            results["published_reopen"] = {
                "pous": sorted(gate.pous(project.export_xml_text()))}
        finally:
            try:
                project.close()
            except Exception:  # noqa: BLE001
                pass

    # --- C. restore the pre-publish backup over the target ------------------
    res = transaction.restore(target_b, pub["backup"]["path"], consent=True,
                              run_dir=os.path.join(WORK, "run_restore"))
    results["restore"] = {
        "outcome": res.get("outcome"), "receipt": res.get("receipt"),
        "restored_sha_equals_original": sha(target_b) == target_sha_before,
        "checks_ok": all(c.get("ok") for c in res.get("checks") or []),
    }

    # --- D. publish refusal without consent ---------------------------------
    try:
        transaction.publish(run, target_b)
        results["publish_no_consent"] = {"unexpected": "accepted"}
    except Gx3Error as exc:
        results["publish_no_consent"] = {"code": exc.code, "exit_code": exc.exit_code}

    results["sample_sha_after"] = sha(SAMPLE)
    results["sample_untouched"] = sha(SAMPLE) == sample_sha
    state.write_json(RESULTS, results)
    state.write_json(os.path.join(ROOT, "tests", "work", "live_m1", "results.json"),
                     results)
    print(json.dumps({"results": RESULTS, "keys": sorted(results)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
