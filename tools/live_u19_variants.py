"""E2c live (U-19): INT-wired FB pins, multi-instance FB, FUN called from ST.

Cases (fresh FX5U ladder projects under tests/work/live_u19/<stamp>/):

  fb_int_pins         : ST FB ``FB_Add2`` (inA/inB INT VAR_INPUT, vSum INT
                        VAR_OUTPUT, ``vSum := inA + inB;``) declared first, then
                        a ladder ``ProgPou`` caller wires the INT pins with
                        ``LD TRUE / MOV K3 FB_Add2_1.inA`` through the native
                        ``;*;FB BLK START ... FBCALL FB_Add2 (FB_Add2_1) ... END``
                        block and moves ``FB_Add2_1.vSum`` to D0.
  fb_multi_instance   : two instances ``FB_Add2_1`` / ``FB_Add2_2`` in ONE ladder
                        program with different constants: K10+K20 -> D0,
                        K30+K40 -> D1.

  Note on names (found live, E2c probe): ``sum`` and ``sel`` as label names
  make the GX rebuild fail with 1 error / ``UNKNOWN_GX_CODE 0x1AA0``
  (rc=6816) because they collide with the SUM / SEL instructions; the same
  payload with ``vSum`` / ``vSel`` rebuilds with 0 errors.  This tool uses
  the non-colliding names; the failing-name controls live in
  ``tests/work/live_u19/probe2_20261226T162352/``.
  fun_st_caller       : ``F_Add`` (INT function of two INT inputs, the E2b shape)
                        declared first, then a NEW ST program ``ProgST`` calls it
                        in ST (``D0 := F_Add(inA := 3, inB := 4);``) -- the
                        program POU is registered in the MAIN scan resource by
                        ``authoring.build_import`` itself (``register_scan=True``
                        default, U-19 t15); this tool only ASSERTS the payload
                        carries exactly one MAIN resource with the expected
                        pouInstances and does no resource insertion of its own;
                        a few reasonable ST call forms are tried, each on a fresh
                        project, and the exact import/rebuild error is kept for
                        the ones GX rejects.
  fun_st_caller_plain : the same ST caller built with ``register_scan=False``
                        (payload carries no MAIN resource) -- records whether GX
                        adds the scan registration itself.
  fun_bool_pin        : ``F_Sel`` (INT function with a BOOL input vSel + INT vOn/vOff,
                        ``IF vSel THEN F_Sel := vOn; ELSE F_Sel := vOff; END_IF;``)
                        called from ladder: X0=1 -> D0=11, X0=0 -> D0=22.
  fun_st_same_import  : F_Add declaration + ST caller in ONE payload -- does the
                        same-import 0x1903 also hit an ST caller?

For each case: import/rebuild/outcome/receipt (summarize), cold reopen
(part of the save pipeline), export readback (pin walker), and Simulator3
(``sim_start`` -> ``plc_run`` -> read D0/D1/M0 -> ``plc_stop``/``sim_stop``).

Run via gx3ctl.ps1 with GX3CTL_ENTRY.  No core edits: the MAIN scan
registration is built by ``authoring.build_import``; this tool only asserts
the payload shape before applying it live.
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
WORK = os.path.join(ROOT, "tests", "work", "live_u19", RUN)
RESULTS = os.path.join(WORK, "results.json")
NS_TC6 = "http://www.plcopen.org/xml/tc6_0201"
NS_XHTML = "http://www.w3.org/1999/xhtml"

FB_ADD2_DECL = {
    "name": "FB_Add2", "pou_type": "function_block", "language": "st",
    "local_labels": [
        {"name": "inA", "data_type": "INT", "class": "VAR_INPUT"},
        {"name": "inB", "data_type": "INT", "class": "VAR_INPUT"},
        {"name": "vSum", "data_type": "INT", "class": "VAR_OUTPUT"},
    ],
    "st_text": "vSum := inA + inB;",
}
FUN_ADD_DECL = {
    "name": "F_Add", "pou_type": "function", "language": "st", "return_type": "INT",
    "local_labels": [
        {"name": "inA", "data_type": "INT", "class": "VAR_INPUT"},
        {"name": "inB", "data_type": "INT", "class": "VAR_INPUT"},
    ],
    "st_text": "F_Add := inA + inB;",
}
FUN_SEL_DECL = {
    "name": "F_Sel", "pou_type": "function", "language": "st", "return_type": "INT",
    "local_labels": [
        {"name": "vSel", "data_type": "BOOL", "class": "VAR_INPUT"},
        {"name": "vOn", "data_type": "INT", "class": "VAR_INPUT"},
        {"name": "vOff", "data_type": "INT", "class": "VAR_INPUT"},
    ],
    "st_text": "IF vSel THEN F_Sel := vOn; ELSE F_Sel := vOff; END_IF;",
}
PROG_ST = "ProgST"
ST_FORMS = [
    "D0 := F_Add(inA := 3, inB := 4);",
    "D0 := F_Add(3, 4);",
    "D0 := F_Add(inA:=3, inB:=4);",
]
TAIL = ["LD SM400", "OUT M0", "END"]


def fb_block(inst, a, b, dest):
    """Native FB block for FB_Add2: EN rung, INT pins via MOV, FBCALL, output move."""
    return [
        ";*;FB BLK START",
        "LD SM400", "OUT %s.EN" % inst,
        "LD TRUE", "MOV K%d %s.inA" % (a, inst),
        "LD TRUE", "MOV K%d %s.inB" % (b, inst),
        "FBCALL FB_Add2 (%s)" % inst,
        "EN IN:BOOL", "inA IN:INT", "inB IN:INT", "ENO OUT:BOOL", "vSum OUT:INT",
        "LD TRUE", "MOV %s.vSum %s" % (inst, dest),
        ";*;FB BLK END",
    ]


FB_INT_INSTRUCTIONS = fb_block("FB_Add2_1", 3, 4, "D0") + TAIL
FB_MULTI_INSTRUCTIONS = (fb_block("FB_Add2_1", 10, 20, "D0")
                         + fb_block("FB_Add2_2", 30, 40, "D1") + TAIL)
FUN_SEL_INSTRUCTIONS = [
    ";*;FUN BLK START",
    "LD X0", "OUT vSel",
    "LD TRUE", "MOV K11 vOn",
    "LD TRUE", "MOV K22 vOff",
    "FUNCALL F_Sel",
    "vSel IN:BOOL", "vOn IN:INT", "vOff IN:INT",
    "F_Sel OUT:INT",
    "LD TRUE", "MOV F_Sel D0",
    ";*;FUN BLK END",
] + TAIL


@contextmanager
def own_gx(tag="e2c"):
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


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def exc_info(exc):
    return {"code": getattr(exc, "code", None),
            "exit_code": getattr(exc, "exit_code", None),
            "message": str(exc)[:600],
            "details": getattr(exc, "details", None),
            "gx_code": getattr(exc, "gx_code", None),
            "receipt": getattr(exc, "receipt", None)}


def _reg():
    ET.register_namespace("", NS_TC6)
    ET.register_namespace("html", NS_XHTML)


def scan_pous(export_text):
    """Names of the POU instances registered in the MAIN scan resource."""
    root = ET.fromstring(export_text.lstrip("\ufeff"))
    names = []
    for node in root.iter():
        if _local(node.tag) != "resource" or node.get("name") != "MAIN":
            continue
        for child in node:
            if _local(child.tag) == "pouInstance":
                names.append(child.get("name"))
    return names


def _main_resources(text_or_root):
    """All ``<resource name="MAIN">`` nodes of an XML text or parsed root."""
    root = (text_or_root if not isinstance(text_or_root, (str, bytes))
            else ET.fromstring(_xml_text(text_or_root)))
    return [node for node in root.iter()
            if _local(node.tag) == "resource" and node.get("name") == "MAIN"]


def _xml_text(text):
    if isinstance(text, bytes):
        text = text.decode("utf-16") if text[:2] in (b"\xff\xfe", b"\xfe\xff") \
            else text.decode("utf-8")
    return text.lstrip("\ufeff")


def _scan_orders(resource):
    """{pouInstance name: (position_order, execute_order)} of a MAIN resource."""
    rows = {}
    for child in resource:
        if _local(child.tag) != "pouInstance":
            continue
        position = execute = None
        for sub in child.iter():
            if _local(sub.tag) == "pouInstancePosition":
                position = sub.get("order")
            elif _local(sub.tag) == "pouInstanceExecuteOrder":
                execute = sub.get("order")
        rows[child.get("name")] = (position, execute)
    return rows


def assert_scan_registration(payload, export_text, prog_names):
    """Assert the core-built payload carries exactly one registered MAIN scan.

    ``authoring.build_import`` (``register_scan=True`` default, U-19 t15)
    already inserts the new program POUs; this tool must NOT insert anything
    itself (a second ``<resource name="MAIN">`` would duplicate the scan task).
    Verifies: exactly one MAIN scan resource; its pouInstance list is the
    original export's scan list followed by ``prog_names``; the existing
    instances keep their orders and each new program has the next
    position/execute order.  Returns the observed shape; raises ValueError
    with the observed shape on any mismatch.
    """
    _reg()
    root = ET.fromstring(payload.decode("utf-16").lstrip("\ufeff"))
    resources = _main_resources(root)
    if len(resources) != 1:
        raise ValueError(
            "core-built payload must carry exactly one <resource name=\"MAIN\">; "
            "found %d" % len(resources))
    resource = resources[0]
    if not any(_local(d.tag) == "resourceExecutionType" and d.get("type") == "scan"
               for d in resource.iter()):
        raise ValueError("payload MAIN resource is not a scan resource "
                         "(resourceExecutionType type=scan missing)")
    names = [c.get("name") for c in resource if _local(c.tag) == "pouInstance"]
    expected = list(scan_pous(export_text)) + list(prog_names)
    if names != expected:
        raise ValueError("MAIN scan pouInstances %r != expected %r"
                         % (names, expected))
    source_resources = _main_resources(export_text)
    if len(source_resources) != 1:
        raise ValueError("export must carry exactly one MAIN scan resource; "
                         "found %d" % len(source_resources))
    source_rows = _scan_orders(source_resources[0])
    rows = _scan_orders(resource)
    for name, orders in source_rows.items():
        if rows.get(name) != orders:
            raise ValueError("existing scan pouInstance %r orders changed: %r != %r"
                             % (name, rows.get(name), orders))
    positions = [int(pos) for pos, _ in source_rows.values() if pos is not None]
    orders = [int(ord_) for _, ord_ in source_rows.values() if ord_ is not None]
    if not positions or not orders:
        raise ValueError("export MAIN scan pouInstance entries carry no usable "
                         "pouInstancePosition/pouInstanceExecuteOrder orders")
    for index, name in enumerate(prog_names):
        want = (str(max(positions) + 1 + index), str(max(orders) + 1 + index))
        got = rows.get(name)
        if got != want:
            raise ValueError("new scan pouInstance %r orders %r != expected %r"
                             % (name, got, want))
    return {"resources": 1, "names": names,
            "orders": {name: list(order) for name, order in rows.items()}}


def assert_no_scan_registration(payload):
    """Assert the opt-out payload carries no MAIN resource / pouInstance."""
    root = ET.fromstring(payload.decode("utf-16").lstrip("\ufeff"))
    resources = _main_resources(root)
    if resources:
        raise ValueError("register_scan=False payload unexpectedly carries a "
                         "MAIN resource")
    if any(_local(node.tag) == "pouInstance" for node in root.iter()):
        raise ValueError("register_scan=False payload unexpectedly carries a "
                         "pouInstance")
    return {"resources": 0, "names": []}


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


def pin_walker(export_text, expected=None):
    info = gate.pous(export_text)
    prog = info.get("ProgPou") or {}
    ladder = prog.get("ladder") or []
    detail = {}
    for name, item in info.items():
        detail[name] = {
            "pou_type": item.get("pou_type"),
            "language": item.get("language"),
            "st": item.get("st"),
            "interface": item.get("interface"),
            "ladder_len": len(item.get("ladder") or []),
        }
    ends = [i for i, x in enumerate(ladder) if x in (";*;FB BLK END", ";*;FUN BLK END")]
    want = [str(x) for x in expected] if expected is not None else None
    return {
        "pous": sorted(info),
        "pous_detail": detail,
        "scan_pous": scan_pous(export_text),
        "ProgPou_ladder": ladder,
        "ProgPou_labels": prog.get("interface"),
        "ladder_matches_expected": (ladder == want) if want is not None else None,
        "has_block_start": any(x in (";*;FB BLK START", ";*;FUN BLK START") for x in ladder),
        "has_block_end": bool(ends),
        "fbcall_lines": [x for x in ladder if x.upper().startswith("FBCALL ")],
        "funcall_lines": [x for x in ladder if x.upper().startswith("FUNCALL ")],
        "pin_header_lines": [x for x in ladder
                             if (x.endswith(" IN:BOOL") or x.endswith(" IN:INT")
                                 or x.endswith(" OUT:BOOL") or x.endswith(" OUT:INT"))],
        "post_block_rung": ladder[ends[-1] + 1:] if ends else [],
    }


def sim_probe(project, tag, r, devices=("D0", "D1", "M0"), bit_probes=()):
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
        values = project.read_devices(list(devices))
        sim["read_after_run"] = {dev: value for dev, value in zip(devices, values)}
    except Gx3Error as exc:
        sim["read_after_run"] = exc_info(exc)
    for bit, value in bit_probes:
        key = "%s_%d" % (bit.lower(), value)
        try:
            wr = project.write_devices(bits={bit: value},
                                       run_dir=rd("%s_%s" % (tag, key)))
            time.sleep(0.8)
            names = [bit] + list(devices)
            values = project.read_devices(names)
            sim[key] = {"outcome": wr.get("outcome"), "readback": wr.get("readback"),
                        "devices": {dev: val for dev, val in zip(names, values)},
                        "receipt": wr.get("receipt")}
        except Gx3Error as exc:
            sim[key] = exc_info(exc)
    try:
        project.plc_stop(run_dir=rd(tag + "_plc_stop"))
        sim["plc_stop"] = {"ok": True, "receipt": getattr(project, "_last_receipt", None)}
    except Gx3Error as exc:
        sim["plc_stop"] = exc_info(exc)
    try:
        project.sim_stop(run_dir=rd(tag + "_sim_stop"))
        sim["sim_stop"] = {"ok": True, "receipt": getattr(project, "_last_receipt", None)}
    except Gx3Error as exc:
        sim["sim_stop"] = exc_info(exc)


def apply_payload(project, payload, path, r, key, run_name):
    with open(path, "wb") as handle:
        handle.write(payload)
    try:
        res = project.apply_xml(path, rebuild=True, save=True, run_dir=rd(run_name))
        r[key] = summarize(res)
        return True
    except Gx3Error as exc:
        r[key + "_error"] = exc_info(exc)
        return False


def _finish(project, path, tag, r, expected_ladder, devices=("D0", "D1", "M0"),
            bit_probes=()):
    r["flags_after"] = project.flags()
    try:
        r["pin_walker"] = pin_walker(project.export_xml_text(), expected_ladder)
    except Exception as exc:  # noqa: BLE001
        r["pin_walker_error"] = str(exc)[:400]
    r["sha_after"] = state.sha256_file(path)
    if r["flags_after"].get("compiled") and not r["flags_after"].get("modified"):
        sim_probe(project, tag, r, devices=devices, bit_probes=bit_probes)


def run_caller_case(gx, tag, decl_spec, instructions, labels, results,
                    devices=("D0", "D1", "M0"), bit_probes=()):
    """Two-stage: declaration POU first, then a ladder ProgPou caller."""
    r = {}
    results["cases"][tag] = r
    r["declaration"] = decl_spec["name"]
    r["instructions"] = list(instructions)
    r["local_labels"] = list(labels)
    path = os.path.join(WORK, tag + ".gx3")
    project = gx.create(path, cpu="FX5U", language="ladder")
    try:
        r["flags_after_create"] = project.flags()
        export0 = project.export_xml_text()
        decl_payload = authoring.build_import(export0, {"pous": [decl_spec]})
        ok = apply_payload(project, decl_payload, rd(tag + "_decl.xml"), r,
                           "decl_apply", tag + "_decl")
        if ok:
            export1 = project.export_xml_text()
            r["pous_after_decl"] = sorted(gate.pous(export1))
            call_payload = authoring.build_pou_update_import(
                export1, "ProgPou", instructions, labels, allow_fb_call=True)
            apply_payload(project, call_payload, rd(tag + "_call.xml"), r,
                          "call_apply", tag + "_call")
        _finish(project, path, tag, r, instructions, devices, bit_probes)
    except Gx3Error as exc:
        r["unexpected_error"] = exc_info(exc)
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    return r


def run_st_case(gx, tag, st_body, results, register_task=True,
                devices=("D0", "D1", "M0")):
    """Two-stage: F_Add declaration first, then a NEW ST program ProgST.

    ``register_task`` no longer inserts anything: it selects the core
    ``authoring.build_import(..., register_scan=register_task)`` mode and the
    payload is ASSERTED before it is applied (registered: exactly one MAIN
    resource with [existing..., ProgST] and the next orders; opt-out: no MAIN
    resource).  A failed assertion records ``scan_assert_error`` and does not
    apply the payload live.
    """
    r = {}
    results["cases"][tag] = r
    r["st_body"] = st_body
    r["register_task"] = register_task
    path = os.path.join(WORK, tag + ".gx3")
    project = gx.create(path, cpu="FX5U", language="ladder")
    try:
        r["flags_after_create"] = project.flags()
        export0 = project.export_xml_text()
        decl_payload = authoring.build_import(export0, {"pous": [FUN_ADD_DECL]})
        ok = apply_payload(project, decl_payload, rd(tag + "_decl.xml"), r,
                           "decl_apply", tag + "_decl")
        if ok:
            export1 = project.export_xml_text()
            r["pous_after_decl"] = sorted(gate.pous(export1))
            spec = {"name": PROG_ST, "pou_type": "program", "language": "st",
                    "st_text": st_body}
            payload = authoring.build_import(
                export1, {"pous": [spec]}, register_scan=register_task)
            scan = scan_pous(payload.decode("utf-16"))
            r["scan_pous_in_payload"] = scan
            try:
                if register_task:
                    r["scan_pous_in_payload_registered"] = scan
                    r["scan_assert"] = assert_scan_registration(
                        payload, export1, [PROG_ST])
                else:
                    r["scan_pous_in_payload_raw"] = scan
                    r["scan_assert"] = assert_no_scan_registration(payload)
            except ValueError as exc:
                r["scan_assert_error"] = str(exc)
                return r
            apply_payload(project, payload, rd(tag + "_st.xml"), r,
                          "st_apply", tag + "_st")
        _finish(project, path, tag, r, None, devices)
    except Gx3Error as exc:
        r["unexpected_error"] = exc_info(exc)
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    return r


def run_st_same_import_case(gx, tag, st_body, results, devices=("D0", "D1", "M0")):
    """F_Add declaration + new ST Program ProgST in ONE import payload.

    The MAIN scan registration comes from the core ``build_import`` and is
    asserted (exactly one MAIN resource, [existing..., ProgST]); nothing is
    inserted by this tool.
    """
    r = {}
    results["cases"][tag] = r
    r["st_body"] = st_body
    path = os.path.join(WORK, tag + ".gx3")
    project = gx.create(path, cpu="FX5U", language="ladder")
    try:
        r["flags_after_create"] = project.flags()
        export0 = project.export_xml_text()
        spec = {"name": PROG_ST, "pou_type": "program", "language": "st",
                "st_text": st_body}
        payload = authoring.build_import(export0, {"pous": [FUN_ADD_DECL, spec]})
        r["payload_pous"] = sorted(gate.pous(payload.decode("utf-16")))
        r["scan_pous_in_payload"] = scan_pous(payload.decode("utf-16"))
        try:
            r["scan_assert"] = assert_scan_registration(
                payload, export0, [PROG_ST])
        except ValueError as exc:
            r["scan_assert_error"] = str(exc)
            return r
        apply_payload(project, payload, rd(tag + "_same_import.xml"), r,
                      "apply", tag + "_apply_same")
        _finish(project, path, tag, r, None, devices)
    except Gx3Error as exc:
        r["unexpected_error"] = exc_info(exc)
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    return r


def safe(gx, tag, fn, results):
    try:
        out = fn()
        state.write_json(RESULTS, results)
        return out if isinstance(out, dict) else results["cases"].get(tag, {})
    except Exception as exc:  # noqa: BLE001
        results["cases"][tag] = {"fatal": str(exc)[:600]}
        state.write_json(RESULTS, results)
        return results["cases"][tag]


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(),
               "engine": "GX Works3 1.130.0.1 / FX5U / GX Simulator3",
               "script": "live_u19_variants.py", "run": RUN, "work": WORK,
               "cases": {}}
    state.write_json(RESULTS, results)
    fb_labels = [{"name": "FB_Add2_1", "data_type": "FB_Add2", "class": "VAR"}]
    multi_labels = [
        {"name": "FB_Add2_1", "data_type": "FB_Add2", "class": "VAR"},
        {"name": "FB_Add2_2", "data_type": "FB_Add2", "class": "VAR"},
    ]
    with own_gx() as gx:
        safe(gx, "fb_int_pins", lambda: run_caller_case(
            gx, "fb_int_pins", FB_ADD2_DECL, FB_INT_INSTRUCTIONS, fb_labels, results),
            results)
        safe(gx, "fb_multi_instance", lambda: run_caller_case(
            gx, "fb_multi_instance", FB_ADD2_DECL, FB_MULTI_INSTRUCTIONS, multi_labels,
            results), results)
        chosen = None
        forms_tried = []
        for index, body in enumerate(ST_FORMS):
            tag = "fun_st_caller" if index == 0 else "fun_st_caller_form%d" % (index + 1)
            forms_tried.append({"tag": tag, "body": body})
            r = safe(gx, tag, lambda tag=tag, body=body: run_st_case(
                gx, tag, body, results, register_task=True), results)
            if (r.get("st_apply") or {}).get("outcome") == "committed":
                chosen = body
                break
        results["st_forms_tried"] = forms_tried
        results["st_form_accepted"] = chosen
        state.write_json(RESULTS, results)
        if chosen is not None:
            safe(gx, "fun_st_caller_plain", lambda: run_st_case(
                gx, "fun_st_caller_plain", chosen, results, register_task=False), results)
        safe(gx, "fun_bool_pin", lambda: run_caller_case(
            gx, "fun_bool_pin", FUN_SEL_DECL, FUN_SEL_INSTRUCTIONS, (), results,
            bit_probes=(("X0", 1), ("X0", 0))), results)
        if chosen is not None:
            safe(gx, "fun_st_same_import", lambda: run_st_same_import_case(
                gx, "fun_st_same_import", chosen, results), results)
    results["finished"] = state.now_iso()
    state.write_json(RESULTS, results)
    state.write_json(os.path.join(ROOT, "tests", "work", "live_u19", "results.json"),
                     results)
    print(json.dumps({"results": RESULTS, "run": RUN,
                      "cases": sorted(results["cases"]),
                      "st_form_accepted": results.get("st_form_accepted")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
