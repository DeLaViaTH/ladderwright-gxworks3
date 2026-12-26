"""E2b live (U-19, M3): two-stage FUN (function) path on 1.130 / FX5U.

A fresh FX5U ladder project gets an ST Function (F_Add: INT function of two
INT VAR_INPUTs, return_type INT) and a ladder caller that calls it with a
native FUNCALL block:

  same_import : F_Add declaration + ladder caller with FUNCALL in ONE import
  two_stage   : F_Add declaration imported first, then the caller (no PRM)

For the staged case: pin walker on the exported body (FUN BLK START/END,
FUNCALL, pin lines, result move), cold reopen (part of the save pipeline) and
Simulator3: StartSimulator without download, RUN, then D0 should read 7
(K3 + K4).  Run via gx3ctl.ps1 with GX3CTL_ENTRY.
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
WORK = os.path.join(ROOT, "tests", "work", "live_e2b", RUN)
RESULTS = os.path.join(WORK, "results.json")
NS_TC6 = "http://www.plcopen.org/xml/tc6_0201"
NS_MM = "http://www.mitsubishielectric.com/xml/"
NS_XHTML = "http://www.w3.org/1999/xhtml"
P = "{%s}" % NS_TC6

FUN_DECL = {"name": "F_Add", "pou_type": "function", "language": "st",
            "return_type": "INT",
            "local_labels": [{"name": "inA", "data_type": "INT", "class": "VAR_INPUT"},
                             {"name": "inB", "data_type": "INT", "class": "VAR_INPUT"}],
            "st_text": "F_Add := inA + inB;"}
INSTRUCTIONS = [";*;FUN BLK START", "LD TRUE", "MOV K3 inA", "LD TRUE", "MOV K4 inB",
                "FUNCALL F_Add", "inA IN:INT", "inB IN:INT", "F_Add OUT:INT",
                "LD TRUE", "MOV F_Add D0", ";*;FUN BLK END", "LD SM400", "OUT M0",
                "END"]


@contextmanager
def own_gx(tag="e2b"):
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
    _reg()
    decl_root = ET.fromstring(decl_payload.decode("utf-16").lstrip("\ufeff"))
    proj = ET.fromstring(export_text.lstrip("\ufeff"))
    pous = proj.find("./%stypes/%spous" % (P, P))
    for index, pou in enumerate(decl_root.findall("./%stypes/%spous/%spou" % (P, P, P))):
        pous.insert(index, pou)
    return ET.tostring(proj, encoding="unicode")


def _merge(decl_payload, call_payload):
    """Same-import payload: caller + FUN declaration POUs + FUNFILE folder."""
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
    if ("FUNFILE", "function") not in existing:
        ET.SubElement(folders, "{%s}folder" % NS_MM,
                      {"name": "FUNFILE", "type": "function"})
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
    fun = info.get("F_Add") or {}
    ladder = prog.get("ladder") or []
    return {"pous": sorted(info),
            "F_Add": {k: fun.get(k) for k in ("pou_type", "language", "st", "ladder", "interface")},
            "ProgPou_ladder": ladder,
            "has_fun_call": "FUNCALL F_Add" in ladder,
            "has_block_markers": (";*;FUN BLK START" in ladder and ";*;FUN BLK END" in ladder),
            "post_block_rung": ladder[ladder.index(";*;FUN BLK END") + 1:] if ";*;FUN BLK END" in ladder else []}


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
    try:
        sim["D0_after_run"] = {"D0": project.read_devices(["D0"])[0],
                               "M0": project.read_devices(["M0"])[0]}
    except Gx3Error as exc:
        sim["D0_after_run"] = exc_info(exc)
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


def run_case(gx, tag, same_import, results):
    r = {}
    results["cases"][tag] = r
    path = os.path.join(WORK, tag + ".gx3")
    project = gx.create(path, cpu="FX5U", language="ladder")
    try:
        r["flags_after_create"] = project.flags()
        export0 = project.export_xml_text()
        decl_payload = authoring.build_import(export0, {"pous": [FUN_DECL]})
        if same_import:
            synth = _insert_pous(export0, decl_payload)
            call_payload = authoring.build_pou_update_import(
                synth, "ProgPou", INSTRUCTIONS, (), allow_fb_call=True)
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
                export1, "ProgPou", INSTRUCTIONS, (), allow_fb_call=True)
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
               "script": "live_e2b_fun_path.py", "cases": {}}
    state.write_json(RESULTS, results)
    with own_gx() as gx:
        for tag, same in (("same_import", True), ("two_stage", False)):
            try:
                run_case(gx, tag, same, results)
            except Exception as exc:  # noqa: BLE001
                results["cases"][tag] = {"fatal": str(exc)[:500]}
            state.write_json(RESULTS, results)
    state.write_json(os.path.join(ROOT, "tests", "work", "live_e2b", "results.json"),
                     results)
    print(json.dumps({"results": RESULTS, "cases": sorted(results["cases"])},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
