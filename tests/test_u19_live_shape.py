"""Offline shape/golden tests for the U-19 FB/FUN call blocks (T7).

Provenance (all assertions come from committed live payloads or refs; no GX
Works3 / Gxw3Host is touched):

* E2 -- working FBCALL, BOOL pins, ``EN``/``ENO`` rows:
  ``tests/work/live_e2/20261226T153824/two_stage_noprm_call.xml``.
* E2b -- working FUNCALL, INT pins via ``MOV``, no ``EN``/``ENO``:
  ``tests/work/live_e2b/20261226T155835/two_stage_call.xml``.
* probe2 ``20261226T162352`` -- the 0x1AA0 A/B pairs:
  ``fb_orig_inside_control`` (FAIL, output ``sum``) vs ``fb_rename_sum_inside``
  (PASS, output ``vSum``); ``fsel_rename_sel_wired`` (PASS, BOOL input ``vSel``)
  vs probe1 ``fsel_curr`` (FAIL, BOOL input ``sel``).
* ``refs/gxworks-agent/src/gxworks3/project_xml.py`` -- ``_ld_fb_call`` /
  ``_ld_fun_call`` / ``_ld_pin_moves`` / ``_ld_transfer``: BOOL pins are
  ``LD src`` + ``OUT alias``, word pins are ``LD TRUE`` + ``MOV src alias``;
  ``EN``/``ENO`` rows exist only for EN/ENO FBs; pin rows follow declaration
  order and the FUN return row is the last pin row.
"""
from __future__ import annotations

import os
import re
import unittest
import xml.etree.ElementTree as ET

try:
    from .fakes.host import merge_export
    from .helpers import fixture_text
except ImportError:  # discovery with -s tests
    from fakes.host import merge_export
    from helpers import fixture_text

from gxw3ctl import authoring, validators

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REFS_TABLE = os.path.join(ROOT, "refs", "eco", "gx-trace", "gx3cli",
                          "gx3_instruction_table.py")
PROBE2_DIR = os.path.join(ROOT, "tests", "work", "live_u19",
                          "probe2_20261226T162352")

# --- golden instruction rows (copied verbatim from the live payloads) -------

# E2 working FB caller: BOOL input iVal wired LD X0 / OUT FB_E2_1.iVal.
E2_FB_ROWS = [
    ";*;FB BLK START",
    "LD SM400",
    "OUT FB_E2_1.EN",
    "LD X0",
    "OUT FB_E2_1.iVal",
    "FBCALL FB_E2 (FB_E2_1)",
    "EN IN:BOOL",
    "iVal IN:BOOL",
    "ENO OUT:BOOL",
    "oVal OUT:BOOL",
    ";*;FB BLK END",
    "LD FB_E2_1.oVal",
    "OUT M0",
    "END",
]

# E2b working FUN caller: INT inputs wired LD TRUE / MOV K3 inA.
E2B_FUN_ROWS = [
    ";*;FUN BLK START",
    "LD TRUE",
    "MOV K3 inA",
    "LD TRUE",
    "MOV K4 inB",
    "FUNCALL F_Add",
    "inA IN:INT",
    "inB IN:INT",
    "F_Add OUT:INT",
    "LD TRUE",
    "MOV F_Add D0",
    ";*;FUN BLK END",
    "LD SM400",
    "OUT M0",
    "END",
]

# probe2 fb_rename_sum_inside (PASS: import 0, rebuild 0, cold reopen equal).
PROBE2_FB_PASS_ROWS = [
    ";*;FB BLK START",
    "LD SM400",
    "OUT FB_Add2_1.EN",
    "LD TRUE",
    "MOV K3 FB_Add2_1.inA",
    "LD TRUE",
    "MOV K4 FB_Add2_1.inB",
    "FBCALL FB_Add2 (FB_Add2_1)",
    "EN IN:BOOL",
    "inA IN:INT",
    "inB IN:INT",
    "ENO OUT:BOOL",
    "vSum OUT:INT",
    "LD TRUE",
    "MOV FB_Add2_1.vSum D0",
    ";*;FB BLK END",
    "LD SM400",
    "OUT M0",
    "END",
]

# probe2 fb_orig_inside_control (FAIL: UNKNOWN_GX_CODE 0x1AA0 / rc 6816 /
# errors=1) -- the same rows with only the output label back at ``sum``.
PROBE2_FB_FAIL_ROWS = [row.replace("vSum", "sum") for row in PROBE2_FB_PASS_ROWS]

# probe2 fsel_rename_sel_wired (PASS) -- FUN with a BOOL input wired
# LD X0 / OUT vSel and INT inputs via MOV.
PROBE2_FUN_PASS_ROWS = [
    ";*;FUN BLK START",
    "LD X0",
    "OUT vSel",
    "LD TRUE",
    "MOV K11 vOn",
    "LD TRUE",
    "MOV K22 vOff",
    "FUNCALL F_Sel",
    "vSel IN:BOOL",
    "vOn IN:INT",
    "vOff IN:INT",
    "F_Sel OUT:INT",
    "LD TRUE",
    "MOV F_Sel D0",
    ";*;FUN BLK END",
    "LD SM400",
    "OUT M0",
    "END",
]

# probe1 fsel_curr (FAIL: 0x1AA0) -- the same rows with only the BOOL input
# label back at ``sel``.
PROBE1_FUN_FAIL_ROWS = [row.replace("vSel", "sel") for row in PROBE2_FUN_PASS_ROWS]

WORKING_LABELS = ("vSum", "vSel", "inA", "inB", "iVal", "oVal", "vOn", "vOff",
                  "F_Add", "F_Sel", "FB_E2", "FB_Add2", "FB_E2_1", "FB_Add2_1")
CONFIRMED_MNEMONIC_LABELS = ("sum", "sel")


def _decode(payload):
    if payload[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return payload.decode("utf-16")
    return payload.decode("utf-8-sig")


def _root(text):
    return ET.fromstring(text.lstrip("\ufeff"))


def _instructions(text):
    root = _root(text)
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] == "bodyMLD":
            return [item.get("content") for item in node
                    if item.tag.rsplit("}", 1)[-1] == "instruction"]
    return None


def _pou_names(text):
    return [node.get("name") for node in _root(text).iter()
            if node.tag.rsplit("}", 1)[-1] == "pou"]


def _block(rows):
    starts = (";*;FB BLK START", ";*;FUN BLK START")
    ends = (";*;FB BLK END", ";*;FUN BLK END")
    start = next(i for i, row in enumerate(rows) if row in starts)
    end = next(i for i, row in enumerate(rows) if row in ends and i > start)
    return rows[start:end + 1]


def _refs_mnemonics():
    """Plain-identifier mnemonic keys from the gx-trace instruction table."""
    if not os.path.isfile(REFS_TABLE):
        return None
    with open(REFS_TABLE, encoding="utf-8") as handle:
        text = handle.read()
    names = set()
    for match in re.finditer(r"^    '([A-Z0-9_.]+)': \{", text, re.M):
        base = match.group(1).upper().split(".", 1)[-1]
        names.add(base)
        for suffix in ("P", "F"):
            if base.endswith(suffix) and len(base) > len(suffix) + 1:
                names.add(base[:-len(suffix)])
    return names


def _canon(node):
    """Canonical element tuple with the GX timestamps dropped."""
    attrs = dict(node.attrib)
    attrs.pop("creationDateTime", None)
    attrs.pop("modificationDateTime", None)
    return (node.tag, tuple(sorted(attrs.items())),
            (node.text or "").strip() or None,
            tuple(_canon(child) for child in node))


def _pou_canon(text, name):
    for node in _root(text).iter():
        if node.tag.rsplit("}", 1)[-1] == "pou" and node.get("name") == name:
            return _canon(node)
    return None


class Probe2NamePairTest(unittest.TestCase):
    """0x1AA0 is isolated to instruction-mnemonic label names (sum / sel)."""

    def test_fb_pair_differs_only_by_output_label(self):
        self.assertEqual(PROBE2_FB_FAIL_ROWS, [row.replace("vSum", "sum") for row in PROBE2_FB_PASS_ROWS])
        self.assertIn("sum OUT:INT", PROBE2_FB_FAIL_ROWS)
        self.assertIn("MOV FB_Add2_1.sum D0", PROBE2_FB_FAIL_ROWS)
        self.assertIn("vSum OUT:INT", PROBE2_FB_PASS_ROWS)
        self.assertIn("MOV FB_Add2_1.vSum D0", PROBE2_FB_PASS_ROWS)

    def test_fun_pair_differs_only_by_bool_input_label(self):
        self.assertEqual(PROBE1_FUN_FAIL_ROWS, [row.replace("vSel", "sel") for row in PROBE2_FUN_PASS_ROWS])
        self.assertIn("OUT sel", PROBE1_FUN_FAIL_ROWS)
        self.assertIn("sel IN:BOOL", PROBE1_FUN_FAIL_ROWS)
        self.assertIn("OUT vSel", PROBE2_FUN_PASS_ROWS)
        self.assertIn("vSel IN:BOOL", PROBE2_FUN_PASS_ROWS)

    def test_confirmed_labels_are_instruction_mnemonics(self):
        refs = _refs_mnemonics()
        if refs is None:
            self.skipTest("refs gx-trace instruction table is not present")
        for name in CONFIRMED_MNEMONIC_LABELS:
            self.assertIn(name.upper(), refs,
                          "%r must be a MELSEC instruction mnemonic" % name)

    def test_working_labels_are_not_instruction_mnemonics(self):
        refs = _refs_mnemonics()
        if refs is None:
            self.skipTest("refs gx-trace instruction table is not present")
        for name in WORKING_LABELS:
            self.assertNotIn(name.upper(), refs,
                             "%r is a working E2/E2b/probe2 label and must not be a mnemonic" % name)

    def test_working_labels_pass_the_name_check(self):
        for name in WORKING_LABELS:
            self.assertEqual(validators.label_name_problems(name), [], name)

    def test_basic_ladder_mnemonics_stay_reserved(self):
        for name in ("ld", "ldi", "out", "mov", "set", "rst", "end", "ton"):
            codes = [code for code, _ in validators.label_name_problems(name)]
            self.assertIn("reserved_word", codes, name)

    def test_mnemonic_guard_acceptance(self):
        """Acceptance switch for proposal P1 (analysis/authoring_t1_rootcause.md).

        P1 adds the full instruction-mnemonic set to the label-name guard and
        exposes it as ``validators.INSTRUCTION_MNEMONICS``.  Until then this
        test is skipped so the offline baseline stays green; once the guard
        lands it must reject the two live-confirmed names (case-insensitive)
        and still accept the working names.
        """
        guard = getattr(validators, "INSTRUCTION_MNEMONICS", None)
        if not guard:
            self.skipTest("proposal P1 not implemented yet: validators.INSTRUCTION_MNEMONICS missing")
        for name in ("sum", "sel", "SUM", "Sum", "Sel"):
            codes = [code for code, _ in validators.label_name_problems(name)]
            self.assertIn("reserved_word", codes, name)
        for name in ("vSum", "vSel", "inA", "inB", "iVal", "oVal"):
            self.assertEqual(validators.label_name_problems(name), [], name)


class CallBlockShapeTest(unittest.TestCase):
    """Native call-block row conventions from the working payloads + refs."""

    def test_fb_bool_pin_block_convention(self):
        block = _block(E2_FB_ROWS)
        self.assertEqual(block[0], ";*;FB BLK START")
        self.assertEqual(block[-1], ";*;FB BLK END")
        self.assertEqual(block[1:3], ["LD SM400", "OUT FB_E2_1.EN"])
        # BOOL pin: LD src / OUT instance.pin (refs _ld_transfer)
        self.assertEqual(block[3:5], ["LD X0", "OUT FB_E2_1.iVal"])
        call = block.index("FBCALL FB_E2 (FB_E2_1)")
        self.assertEqual(block[call + 1:call + 5],
                         ["EN IN:BOOL", "iVal IN:BOOL", "ENO OUT:BOOL", "oVal OUT:BOOL"])
        # the output read follows the end marker, outside the block
        end = E2_FB_ROWS.index(";*;FB BLK END")
        self.assertEqual(E2_FB_ROWS[end + 1:end + 3], ["LD FB_E2_1.oVal", "OUT M0"])

    def test_fb_int_pin_block_convention(self):
        block = _block(PROBE2_FB_PASS_ROWS)
        self.assertEqual(block[1:3], ["LD SM400", "OUT FB_Add2_1.EN"])
        # INT pin: LD TRUE / MOV src instance.pin
        self.assertEqual(block[3:7], ["LD TRUE", "MOV K3 FB_Add2_1.inA",
                                      "LD TRUE", "MOV K4 FB_Add2_1.inB"])
        call = block.index("FBCALL FB_Add2 (FB_Add2_1)")
        # EN first, inputs in declaration order (inA, inB), ENO, then outputs
        self.assertEqual(block[call + 1:call + 6],
                         ["EN IN:BOOL", "inA IN:INT", "inB IN:INT",
                          "ENO OUT:BOOL", "vSum OUT:INT"])
        self.assertEqual(block[-3:], ["LD TRUE", "MOV FB_Add2_1.vSum D0", ";*;FB BLK END"])

    def test_fun_block_convention_has_no_en_eno_rows(self):
        block = _block(E2B_FUN_ROWS)
        self.assertEqual(block[0], ";*;FUN BLK START")
        self.assertEqual(block[-1], ";*;FUN BLK END")
        self.assertFalse([row for row in block if row in ("EN IN:BOOL", "ENO OUT:BOOL")])
        self.assertEqual(block[1:5], ["LD TRUE", "MOV K3 inA",
                                      "LD TRUE", "MOV K4 inB"])
        call = block.index("FUNCALL F_Add")
        # input rows in declaration order, then the function-name return row
        self.assertEqual(block[call + 1:call + 4],
                         ["inA IN:INT", "inB IN:INT", "F_Add OUT:INT"])
        self.assertEqual(block[-3:], ["LD TRUE", "MOV F_Add D0", ";*;FUN BLK END"])

    def test_fun_bool_pin_block_convention(self):
        block = _block(PROBE2_FUN_PASS_ROWS)
        self.assertEqual(block[1:3], ["LD X0", "OUT vSel"])
        call = block.index("FUNCALL F_Sel")
        self.assertEqual(block[call + 1:call + 5],
                         ["vSel IN:BOOL", "vOn IN:INT", "vOff IN:INT", "F_Sel OUT:INT"])
        self.assertEqual(block[-3:], ["LD TRUE", "MOV F_Sel D0", ";*;FUN BLK END"])

    def test_working_blocks_need_allow_fb_call(self):
        for rows in (E2_FB_ROWS, E2B_FUN_ROWS, PROBE2_FB_PASS_ROWS, PROBE2_FUN_PASS_ROWS):
            problems = validators.validate_instructions(rows, kind="program")
            codes = [item["code"] for item in problems]
            self.assertIn("fb_call_in_ladder_list", codes)
            # the only complaint is the same-import call guard; the staged
            # path (allow_fb_call=True) filters exactly that code
            self.assertEqual([item["code"] for item in problems
                              if item["code"] != "fb_call_in_ladder_list"], [])

    def test_build_pou_update_payload_preserves_working_blocks(self):
        text = fixture_text()
        fb_e2 = {"name": "FB_E2", "pou_type": "function_block", "language": "st",
                 "local_labels": [
                     {"name": "iVal", "data_type": "BOOL", "class": "VAR_INPUT"},
                     {"name": "oVal", "data_type": "BOOL", "class": "VAR_OUTPUT"}],
                 "st_text": "oVal := iVal;"}
        fb_add2 = {"name": "FB_Add2", "pou_type": "function_block", "language": "st",
                   "local_labels": [
                       {"name": "inA", "data_type": "INT", "class": "VAR_INPUT"},
                       {"name": "inB", "data_type": "INT", "class": "VAR_INPUT"},
                       {"name": "vSum", "data_type": "INT", "class": "VAR_OUTPUT"}],
                   "st_text": "vSum := inA + inB;"}
        e2_text = merge_export(text, _decode(authoring.build_import(text, {"pous": [fb_e2]})))
        add2_text = merge_export(text, _decode(authoring.build_import(text, {"pous": [fb_add2]})))
        cases = (
            (e2_text, E2_FB_ROWS, [{"name": "FB_E2_1", "data_type": "FB_E2", "class": "VAR"}]),
            (text, E2B_FUN_ROWS, []),
            (add2_text, PROBE2_FB_PASS_ROWS,
             [{"name": "FB_Add2_1", "data_type": "FB_Add2", "class": "VAR"}]),
            (text, PROBE2_FUN_PASS_ROWS, []),
        )
        for export_text, rows, labels in cases:
            with self.subTest(call=[row for row in rows if "CALL " in row][0]):
                payload = authoring.build_pou_update_import(
                    export_text, "ProgPou", rows, labels, allow_fb_call=True)
                payload_text = _decode(payload)
                self.assertEqual(_instructions(payload_text), rows)
                # caller-only payload: no declaration POU rides along
                self.assertEqual(_pou_names(payload_text), ["ProgPou"])
                with self.assertRaises(ValueError):
                    authoring.build_pou_update_import(export_text, "ProgPou", rows, labels)

    def test_generated_declarations_equal_live_committed_pous(self):
        """The declaration payload shape was never the failure factor.

        The generated POU for the renamed declarations is canonically equal to
        the POU GX committed in probe2 (timestamps stripped).
        """
        cases = (
            ("FB_Add2", "fb_rename_sum_inside_decl.xml",
             {"name": "FB_Add2", "pou_type": "function_block", "language": "st",
              "local_labels": [
                  {"name": "inA", "data_type": "INT", "class": "VAR_INPUT"},
                  {"name": "inB", "data_type": "INT", "class": "VAR_INPUT"},
                  {"name": "vSum", "data_type": "INT", "class": "VAR_OUTPUT"}],
              "st_text": "vSum := inA + inB;"}),
            ("F_Sel", "fsel_rename_sel_wired_decl.xml",
             {"name": "F_Sel", "pou_type": "function", "language": "st",
              "return_type": "INT",
              "local_labels": [
                  {"name": "vSel", "data_type": "BOOL", "class": "VAR_INPUT"},
                  {"name": "vOn", "data_type": "INT", "class": "VAR_INPUT"},
                  {"name": "vOff", "data_type": "INT", "class": "VAR_INPUT"}],
              "st_text": "IF vSel THEN F_Sel := vOn; ELSE F_Sel := vOff; END_IF;"}),
        )
        missing = [live_file for _name, live_file, _spec in cases
                   if not os.path.isfile(os.path.join(PROBE2_DIR, live_file))]
        if missing:
            # a clean checkout without the probe2 live artifacts must not turn
            # this into a zero-assertion pass: report it as skipped instead
            self.skipTest("probe2 live export snapshot(s) not present: %s"
                          % ", ".join(missing))
        compared = []
        for name, live_file, spec in cases:
            live_path = os.path.join(PROBE2_DIR, live_file)
            with open(live_path, "rb") as handle:
                live_text = handle.read().decode("utf-16")
            built = _decode(authoring.build_import(fixture_text(), {"pous": [spec]}))
            self.assertEqual(_pou_canon(built, name), _pou_canon(live_text, name), name)
            compared.append(name)
        self.assertEqual(compared, ["FB_Add2", "F_Sel"])


if __name__ == "__main__":
    unittest.main()
