"""Live U-15 reader verification (M2): LabelData columns + LDDB blocks.

Two phases on copies under ``tests/work/live_u15/<stamp>/`` (the vendor sample
is never modified; no real PLC):

1. Read-only: open a sample copy with a real hidden GX host, read the live
   ``read_ladder`` rows and the project POUs, then compare the offline
   ``Gx3Reader``:
   * ``programs()["blocks"]`` count == number of live ``read_ladder`` rungs
     (``model.ladder.parse``) and == the ``*_MilDB.db`` MIL row count;
   * every ``LadderBlocks.data`` is a non-empty ``V1:`` DSL string;
   * the reader's config/summary and copy sha are unchanged (read-only).
2. Label mutation + readback: on a second copy, add a fresh ST FB with
   ``VAR_INPUT``/``VAR_OUTPUT``/``VAR`` local labels through the normal
   preview -> token -> apply path, export the live XML, and verify the
   ``LabelData.db`` column roles:
   * column 1 = class string, column 2 = variable name, column 3 = data-type
     id (the known BOOL rows share one id; INT has a different id);
   * the reader's ``mapped`` view reproduces the same rows and the export
     contains the same variable names/types.

Run via ``gx3ctl.ps1`` with ``GX3CTL_ENTRY=tools\\live_u15_reader.py``.
Results: ``tests/work/live_u15/<stamp>/results.json``; exit 0 only when every
gating check passes.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import xml.etree.ElementTree as ET
from contextlib import contextmanager

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import state, xmldiff  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.gx3file import Gx3Reader  # noqa: E402
from gxw3ctl.host import Host  # noqa: E402
from gxw3ctl.model import ladder as ladder_model  # noqa: E402

SCRIPT_NAME = "live_u15_reader.py"
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_u15", RUN)
RESULTS = os.path.join(WORK, "results.json")
SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
POU = "ProgPou"
NS = "{http://www.plcopen.org/xml/tc6_0201}"
LABEL_CLASSES = {"localVars": "VAR", "inputVars": "VAR_INPUT",
                 "outputVars": "VAR_OUTPUT", "inOutVars": "VAR_IN_OUT",
                 "tempVars": "VAR_TEMP", "outputVars": "VAR_OUTPUT"}
LABELS = [
    {"name": "LampIn", "data_type": "BOOL", "class": "VAR_INPUT"},
    {"name": "LampOut", "data_type": "BOOL", "class": "VAR_OUTPUT"},
    {"name": "CounterVal", "data_type": "INT", "class": "VAR"},
]


@contextmanager
def own_gx(tag):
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


def export_variables(text, pou_name):
    """Read local/input/output variable names + types from live PLCopen XML."""
    root = ET.fromstring(text)
    out = {}
    for pou in root.iter(NS + "pou"):
        if pou.get("name") != pou_name:
            continue
        interface = pou.find(NS + "interface")
        if interface is None:
            continue
        for child in list(interface):
            tag = child.tag.rsplit("}", 1)[-1]
            cls = LABEL_CLASSES.get(tag)
            if cls is None:
                continue
            for var in child.findall(NS + "variable"):
                name = var.get("name")
                type_node = var.find(NS + "type")
                type_name = None
                if type_node is not None and len(list(type_node)):
                    type_name = list(type_node)[0].tag.rsplit("}", 1)[-1]
                out[name] = {"class": cls, "data_type": type_name}
    return out


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(), "script": SCRIPT_NAME,
               "engine": "GX Works3 1.130.0.1 / FX5U (hidden host, ui=2)",
               "steps": {}, "checks": {}}
    state.write_json(RESULTS, results)
    if not os.path.isfile(SAMPLE):
        results["blocked"] = "sample missing: %s" % SAMPLE
        state.write_json(RESULTS, results)
        print(json.dumps({"results": RESULTS, "blocked": True}))
        return 2
    sample_sha = sha(SAMPLE)
    copy_read = os.path.join(WORK, "sample.gx3")
    copy_labels = os.path.join(WORK, "labels.gx3")
    shutil.copy2(SAMPLE, copy_read)
    shutil.copy2(SAMPLE, copy_labels)
    results["source"] = SAMPLE
    results["source_sha_before"] = sample_sha
    results["copy_read"] = copy_read
    results["copy_labels"] = copy_labels
    checks = results["checks"]
    steps = results["steps"]
    try:
        # ---------------- phase 1: read-only sample ------------------------
        with own_gx("sample") as gx:
            project = gx.open(copy_read, readonly=True)
            try:
                pous = list(project.pous() or [])
                rows = list(project.read_ladder(POU) or [])
                flags = project.flags()
            finally:
                project.close()
        doc = ladder_model.parse([str(r.get("content", "")) for r in rows])
        rungs = len(doc.rungs)
        with Gx3Reader(copy_read) as reader:
            summary = reader.summary()
            labels = reader.labels()
            programs = reader.programs()
        blocks = programs.get("blocks") or []
        mil = programs.get("mil") or []
        checks.update({
            "sample_pou_present": POU in pous,
            "sample_live_rungs_23": rungs == 23,
            "lddb_blocks_equal_live_rungs": len(blocks) == rungs,
            "lddb_mil_equal_blocks": len(mil) == len(blocks),
            "lddb_v1_dsl_nonempty": bool(blocks) and all(
                str(b.get("data") or "").startswith("V1:") for b in blocks),
            "lddb_columns_present": bool(blocks) and all(
                {"id", "pos", "blocktype", "data", "rowsize", "translated"}
                <= set(b) for b in blocks),
            "reader_label_rows": len(labels.get("rows") or []) == 18,
            "reader_summary_unit": (summary.get("config") or {}).get("unit") == "FX5U",
            "reader_copy_sha_unchanged": summary.get("sha256") == sha(copy_read),
        })
        steps["phase_read"] = {
            "pous": pous, "flags": flags,
            "live_rows": len(rows), "live_rungs": rungs,
            "blocks": len(blocks), "mil": len(mil),
            "block_sample": [{"pos": b.get("pos"), "rowsize": b.get("rowsize"),
                              "blocktype": b.get("blocktype"),
                              "data_prefix": str(b.get("data") or "")[:32]}
                             for b in blocks[:3]],
            "labels": len(labels.get("rows") or []),
            "summary": {"schema": summary.get("schema"),
                        "members": summary.get("members"),
                        "sha256": summary.get("sha256")},
        }

        # ---------------- phase 2: add ST labels, compare ----------------
        run_dir = os.path.join(WORK, "run_add_labels")
        with own_gx("labels") as gx:
            project = gx.open(copy_labels, readonly=False)
            try:
                before = sha(copy_labels)
                prev = project.add_st_pou(
                    "FB_Lab", "LampOut := LampIn;", local_labels=LABELS,
                    dry_run=True, run_dir=run_dir)
                after_preview = sha(copy_labels)
                applied = project.add_st_pou(
                    "FB_Lab", "LampOut := LampIn;", local_labels=LABELS,
                    run_dir=run_dir, token=prev.get("token"))
                after = sha(copy_labels)
                export_text = project.export_xml_text()
            finally:
                project.close()
        variables = export_variables(export_text, "FB_Lab")
        with Gx3Reader(copy_labels) as reader:
            labels2 = reader.labels()
            programs2 = reader.programs()
            summary2 = reader.summary()
        mapped = {}
        for row in labels2.get("rows") or []:
            view = row.get("mapped")
            if isinstance(view, dict) and view.get("name") in {
                    item["name"] for item in LABELS}:
                mapped[view["name"]] = {
                    "class": view.get("class"),
                    "data_type_id": view.get("data_type_id"),
                    "label_type_id": row.get("label_type_id"),
                    "label_id": row.get("label_id"), "row_id": row.get("row_id"),
                }
        bool_ids = {mapped.get(name, {}).get("data_type_id")
                    for name in ("LampIn", "LampOut")}
        int_id = mapped.get("CounterVal", {}).get("data_type_id")
        checks.update({
            "preview_no_change": after_preview == before,
            "apply_committed": applied.get("outcome") == "committed",
            "apply_cold_reopen_ok": bool(
                (applied.get("cold_reopen") or {}).get("ok")),
            "file_changed": bool(after) and after != before,
            "preview_outcome": prev.get("outcome") == "preview",
            "preview_token_present": bool(prev.get("token")),
            "export_has_fb_lab": bool(variables),
            "export_variables_match": (
                variables.get("LampIn", {}).get("class") == "VAR_INPUT"
                and variables.get("LampIn", {}).get("data_type") == "BOOL"
                and variables.get("LampOut", {}).get("class") == "VAR_OUTPUT"
                and variables.get("LampOut", {}).get("data_type") == "BOOL"
                and variables.get("CounterVal", {}).get("class") == "VAR"
                and variables.get("CounterVal", {}).get("data_type") == "INT"),
            "labeldata_class_name_type_mapped": (
                mapped.get("LampIn", {}).get("class") == "VAR_INPUT"
                and mapped.get("LampOut", {}).get("class") == "VAR_OUTPUT"
                and mapped.get("CounterVal", {}).get("class") == "VAR"),
            "labeldata_bool_type_id_shared": len(bool_ids) == 1
            and None not in bool_ids and bool_ids == {1},
            "labeldata_int_type_id_distinct": int_id == 4 and bool_ids == {1},
            "labeldata_label_type_5126": all(
                mapped.get(n, {}).get("label_type_id") == 5126
                for n in ("LampIn", "LampOut", "CounterVal")),
            "labels_copy_readonly_by_reader": summary2.get("sha256") == sha(copy_labels),
            "lddb_still_matches_rungs": len(programs2.get("blocks") or []) == 23,
            "export_self_diff_equal": bool(
                xmldiff.diff_exports(export_text, export_text).get("equal")),
        })
        steps["phase_labels"] = {
            "preview": {"outcome": prev.get("outcome"),
                        "token": bool(prev.get("token")),
                        "receipt": prev.get("receipt"),
                        "file_unchanged": after_preview == before},
            "apply": {"outcome": applied.get("outcome"),
                      "receipt": applied.get("receipt"),
                      "cold_reopen": applied.get("cold_reopen"),
                      "file_changed": after != before,
                      "sha_before": before, "sha_after": after},
            "export_variables": variables,
            "mapped_rows": mapped,
            "bool_type_ids": sorted(x for x in bool_ids if x is not None),
            "int_type_id": int_id,
            "reader_labels_rows": len(labels2.get("rows") or []),
        }
    except Exception as exc:  # noqa: BLE001
        steps["error"] = {"type": type(exc).__name__, "message": str(exc)[:500],
                          "code": getattr(exc, "code", None)}
        checks["flow_completed"] = False
    finally:
        results["sample_sha_after"] = sha(SAMPLE)
        results["source_unchanged"] = results["sample_sha_after"] == sample_sha
        checks["source_unchanged"] = results["source_unchanged"]
        checks["flow_completed"] = bool(steps.get("phase_read")
                                        and steps.get("phase_labels")
                                        and "error" not in steps)
        failed = sorted(k for k, v in checks.items() if v is not True)
        results["verdict"] = {"ok": not failed, "failed": failed,
                              "passed": sorted(k for k, v in checks.items()
                                               if v is True)}
        results["finished"] = state.now_iso()
        state.write_json(RESULTS, results)
        state.write_json(os.path.join(ROOT, "tests", "work", "live_u15",
                                      "results.json"), results)
    print(json.dumps({"results": RESULTS, "ok": results.get("verdict", {}).get("ok"),
                      "failed": results.get("verdict", {}).get("failed"),
                      "keys": sorted(steps)}, ensure_ascii=False))
    return 0 if results.get("verdict", {}).get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
