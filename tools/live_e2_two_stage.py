"""E2 live (U-13, M1): two-stage FB/FUN import (FBCALL from a ladder program).

Cases (fresh FX5U ladder projects, copies under tests/work/live_e2/<stamp>):
  same_import       : ST FB declaration + ladder caller with FBCALL in ONE import
  two_stage_noprm   : declaration first, then caller (no PRM import)
  two_stage_prm     : PRM first, declaration, then caller

For the staged cases: pin walker on the export, cold reopen (in the save
pipeline), then Simulator3: StartSimulator without download, RUN, X0 -> M0
through the FB call.  Run via gx3ctl.ps1 with GX3CTL_ENTRY.
"""
from __future__ import annotations

import json
import os
import sys
import time
import xml.etree.ElementTree as ET
from contextlib import contextmanager

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gxw3ctl import authoring, gate, state  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402
from gxw3ctl.host import Host  # noqa: E402

RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_e2", RUN)
RESULTS = os.path.join(WORK, "results.json")
PLCFORMAT = os.path.join(ROOT, "tests", "work", "e0", "plcformat")
NS_TC6 = "http://www.plcopen.org/xml/tc6_0201"
NS_MM = "http://www.mitsubishielectric.com/xml/"
NS_XHTML = "http://www.w3.org/1999/xhtml"
P = "{%s}" % NS_TC6

FB_DECL = {"name": "FB_E2", "pou_type": "function_block", "language": "st",
           "local_labels": [{"name": "iVal", "data_type": "BOOL", "class": "VAR_INPUT"},
                            {"name": "oVal", "data_type": "BOOL", "class": "VAR_OUTPUT"}],
           "st_text": "oVal := iVal;"}
INSTANCE_LABELS = [{"name": "FB_E2_1", "data_type": "FB_E2", "class": "VAR"}]
INSTRUCTIONS = [";*;FB BLK START", "LD SM400", "OUT FB_E2_1.EN", "LD X0",
                "OUT FB_E2_1.iVal", "FBCALL FB_E2 (FB_E2_1)", "EN IN:BOOL",
                "iVal IN:BOOL", "ENO OUT:BOOL", "oVal OUT:BOOL", ";*;FB BLK END",
                "LD FB_E2_1.oVal", "OUT M0", "END"]


@contextmanager
def own_gx(tag="e2"):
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


def exc_info(exc):
    return {"code": getattr(exc, "code", None),
            "exit_code": getattr(exc, "exit_code", None),
            "message": str(exc)[:500],
            "details": getattr(exc, "details", None),
            "gx_code": getattr(exc, "gx_code", None),
            "receipt": getattr(exc, "receipt", None)}


def _reg():
    ET.register_namespace("", NS_TC6)
    ET.register_namespace("html", NS_XHTML)


def _insert_pous(export_text, decl_payload):
    """Synthetic export that already has the FB declaration (known type for labels)."""
    _reg()
    decl_root = ET.fromstring(decl_payload.decode("utf-16").lstrip("\ufeff"))
    proj = ET.fromstring(export_text.lstrip("\ufeff"))
    pous = proj.find("./p:pous", {"p": NS_TC6}) if False else None
    pous = proj.find("./%stypes/%spous" % (P, P))
    for index, pou in enumerate(decl_root.findall("./%stypes/%spous/%spou" % (P, P, P))):
        pous.insert(index, pou)
    return ET.tostring(proj, encoding="unicode")


def _merge(decl_payload, call_payload):
    """Same-import payload: caller payload + FB declaration POUs + FBFILE folder."""
    _reg()
    decl_root = ET.fromstring(decl_payload.decode("utf-16").lstrip("\ufeff"))
    call_root = ET.fromstring(call_payload.decode("utf-16").lstrip("\ufeff"))
    cpous = call_root.find("./%stypes/%spous" % (P, P))
    for index, pou in enumerate(decl_root.findall("./%stypes/%spous/%spou" % (P, P, P))):
        cpous.insert(index, pou)
    folders = None
    for data in call_root.findall("./%saddData/%sdata" % (P, P)):
        if (data.get("name") or "").endswith("projectFolders"):
            folders = data
    if folders is None:
        add = call_root.find("./%saddData" % P)
        if add is None:
            add = ET.SubElement(call_root, P + "addData")
        data = ET.SubElement(add, "{%s}data" % NS_MM,
                             {"name": NS_MM + "projectFolders",
                              "handleUnknown": "implementation"})
        folders = data
    existing = {(f.get("name"), f.get("type")) for f in folders}
    if ("FBFILE", "functionBlock") not in existing:
        ET.SubElement(folders, "{%s}folder" % NS_MM,
                      {"name": "FBFILE", "type": "functionBlock",
                       "functionBlockType": "subroutine"})
    return ET.tostring(call_root, encoding="utf-16", xml_declaration=True)


def summarize(res):
    if res is None:
        return None
    rec = state.read_json(res["receipt"]) if res.get("receipt") and os.path.isfile(res["receipt"]) else {}
    return {"outcome": res.get("outcome"), "receipt": res.get("receipt"),
            "import": res.get("import"), "rebuild": res.get("rebuild"),
            "checks": [(c.get("name"), c.get("ok")) for c in (res.get("checks") or [])],
            "cold_reopen": {k: v for k, v in (res.get("cold_reopen") or {}).items()
                            if k != "export_text"},
            "offline_verify": res.get("offline_verify"),
            "receipt_outcome": rec.get("outcome")}


def pin_walker(export_text):
    info = gate.pous(export_text)
    prog = info.get("ProgPou") or {}
    fb = info.get("FB_E2") or {}
    ladder = prog.get("ladder") or []
    return {"pous": sorted(info),
            "FB_E2": {k: fb.get(k) for k in ("pou_type", "language", "st", "ladder")},
            "ProgPou_ladder": ladder,
            "ProgPou_labels": prog.get("interface"),
            "has_fbcall": "FBCALL FB_E2 (FB_E2_1)" in ladder,
            "has_block_markers": (";*;FB BLK START" in ladder and ";*;FB BLK END" in ladder),
            "post_block_rung": ladder[ladder.index(";*;FB BLK END") + 1:] if ";*;FB BLK END" in ladder else []}


def sim_probe(project, tag, r):
    sim = {}
    r["sim"] = sim
    try:
        sim["sim_start"] = {"ok": bool(project.sim_start(wait=60.0, run_dir=rd(tag + "_sim_start"))),
                            "receipt": getattr(project, "_last_receipt", None)}
    except Gx3Error as exc:
        sim["sim_start"] = exc_info(exc)
        return
    try:
        hwnd = project.plc_run(run_dir=rd(tag + "_plc_run"))
        sim["plc_run"] = {"hwnd": hwnd, "receipt": getattr(project, "_last_receipt", None)}
    except Gx3Error as exc:
        sim["plc_run"] = exc_info(exc)
    time.sleep(1.0)
    for value in (1, 0):
        try:
            wr = project.write_devices(bits={"X0": value}, run_dir=rd(
                "%s_x%d" % (tag, value)))
            time.sleep(0.8)
            sim["x0_%d" % value] = {"outcome": wr.get("outcome"),
                                    "readback": wr.get("readback"),
                                    "X0": project.read_devices(["X0"])[0],
                                    "M0": project.read_devices(["M0"])[0],
                                    "receipt": wr.get("receipt")}
        except Gx3Error as exc:
            sim["x0_%d" % value] = exc_info(exc)
    try:
        project.plc_stop(run_dir=rd(tag + "_plc_stop"))
        sim["plc_stop"] = {"ok": True}
    except Gx3Error as exc:
        sim["plc_stop"] = exc_info(exc)
    try:
        project.sim_stop(run_dir=rd(tag + "_sim_stop"))
        sim["sim_stop"] = {"ok": True}
    except Gx3Error as exc:
        sim["sim_stop"] = exc_info(exc)


def run_case(gx, tag, with_prm, same_import, results):
    r = {}
    results["cases"][tag] = r
    path = os.path.join(WORK, tag + ".gx3")
    project = gx.create(path, cpu="FX5U", language="ladder")
    try:
        r["flags_after_create"] = project.flags()
        try:
            if with_prm:
                prm = project.import_plc_format(PLCFORMAT, consent=True)
                r["prm_import"] = {"outcome": prm.get("outcome"),
                                   "receipt": prm.get("receipt")}
                rb = project.rebuild()
                r["rebuild_after_prm"] = rb.get("rebuild")
            export0 = project.export_xml_text()
            decl_payload = authoring.build_import(export0, {"pous": [FB_DECL]})
            if same_import:
                synth = _insert_pous(export0, decl_payload)
                call_payload = authoring.build_pou_update_import(
                    synth, "ProgPou", INSTRUCTIONS, INSTANCE_LABELS, allow_fb_call=True)
                payload = _merge(decl_payload, call_payload)
                payload_path = rd(tag + "_same_import.xml")
                with open(payload_path, "wb") as handle:
                    handle.write(payload)
                try:
                    res = project.apply_xml(payload_path, rebuild=True, save=True,
                                            run_dir=rd(tag + "_apply_same"))
                    r["apply"] = summarize(res)
                except Gx3Error as exc:
                    r["apply_error"] = exc_info(exc)
            else:
                decl_path = rd(tag + "_decl.xml")
                with open(decl_path, "wb") as handle:
                    handle.write(decl_payload)
                try:
                    res1 = project.apply_xml(decl_path, rebuild=True, save=True,
                                             run_dir=rd(tag + "_decl"))
                    r["decl_apply"] = summarize(res1)
                except Gx3Error as exc:
                    r["decl_apply_error"] = exc_info(exc)
                export1 = project.export_xml_text()
                r["pous_after_decl"] = sorted(gate.pous(export1))
                call_payload = authoring.build_pou_update_import(
                    export1, "ProgPou", INSTRUCTIONS, INSTANCE_LABELS,
                    allow_fb_call=True)
                call_path = rd(tag + "_call.xml")
                with open(call_path, "wb") as handle:
                    handle.write(call_payload)
                try:
                    res2 = project.apply_xml(call_path, rebuild=True, save=True,
                                             run_dir=rd(tag + "_call"))
                    r["call_apply"] = summarize(res2)
                except Gx3Error as exc:
                    r["call_apply_error"] = exc_info(exc)
            r["flags_after"] = project.flags()
            try:
                r["pin_walker"] = pin_walker(project.export_xml_text())
            except Exception as exc:  # noqa: BLE001
                r["pin_walker_error"] = str(exc)[:400]
            r["sha_after"] = state.sha256_file(path)
            if r["flags_after"].get("compiled") and not r["flags_after"].get("modified"):
                sim_probe(project, tag, r)
        except Gx3Error as exc:
            r["unexpected_error"] = exc_info(exc)
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(),
               "engine": "GX Works3 1.130.0.1 / FX5U / GX Simulator3",
               "cases": {}}
    state.write_json(RESULTS, results)
    with own_gx() as gx:
        for tag, with_prm, same in (("same_import_noprm", False, True),
                                    ("two_stage_noprm", False, False),
                                    ("two_stage_prm", True, False)):
            try:
                run_case(gx, tag, with_prm, same, results)
            except Exception as exc:  # noqa: BLE001
                results["cases"][tag] = {"fatal": str(exc)[:500]}
            state.write_json(RESULTS, results)
    state.write_json(os.path.join(ROOT, "tests", "work", "live_e2", "results.json"),
                     results)
    print(json.dumps({"results": RESULTS, "cases": sorted(results["cases"])},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
