"""T1 support (live U-19) offline tests:

* GX code 0x1AA0 (6816) catalog mapping in ``errors.GX_CATALOG`` (rebuild /
  program-conversion failure; live trigger: label/pin named like a ladder
  instruction mnemonic, SUM and SEL confirmed) and its ``validators``
  code->fix hint;
* instruction-mnemonic label rejection (SUM/SEL live; seeded mnemonics for
  all-lower/all-upper spellings only, so camelCase labels such as ``bIn``
  stay accepted);
* native FB/FUN call-block pre-checks in ``validators.validate_instructions``
  (balanced ``;*;FB/FUN BLK START/END`` markers, FBCALL/FUNCALL header,
  one call per block, pin-row shape, pin type tokens, pin names that are
  instruction mnemonics, undeclared FBCALL instance when ``local_labels`` is
  supplied -- the authoring/API paths ``write_ladder`` and ``edit_ladder`` /
  ``build_pou_update_import`` now pass that declared set).

Run (no GX Works3 required):
    python -W ignore -m unittest discover -s tests -t .
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import authoring, commit, errors, validators  # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "base_ld_fx5u.xml")
XHTML_NS = "http://www.w3.org/1999/xhtml"

# Golden caller rows copied from the E2 (FBCALL) and E2b (FUNCALL) live runs.
FB_ROWS = [";*;FB BLK START", "LD SM400", "OUT FB_E2_1.EN", "LD X0",
           "OUT FB_E2_1.iVal", "FBCALL FB_E2 (FB_E2_1)", "EN IN:BOOL",
           "iVal IN:BOOL", "ENO OUT:BOOL", "oVal OUT:BOOL", ";*;FB BLK END",
           "LD FB_E2_1.oVal", "OUT M0", "END"]
FUN_ROWS = [";*;FUN BLK START", "LD TRUE", "MOV K3 inA", "LD TRUE",
            "MOV K4 inB", "FUNCALL F_Add", "inA IN:INT", "inB IN:INT",
            "F_Add OUT:INT", "LD TRUE", "MOV F_Add D0", ";*;FUN BLK END",
            "LD SM400", "OUT M0", "END"]

NEW_RULES = ("fb_block_marker_mismatch", "fb_call_header", "fb_call_pin_row",
             "fb_call_pin_type", "fb_call_pin_mnemonic", "fb_call_label_undeclared")


def _project(pous_xml="", globals_xml=""):
    return ('<?xml version="1.0" encoding="utf-16"?>'
            '<project xmlns="http://www.plcopen.org/xml/tc6_0201">'
            '<types><dataTypes /><pous>%s</pous></types>'
            '<instances><configurations><configuration name="">%s</configuration>'
            '</configurations></instances></project>' % (pous_xml, globals_xml))


def _st_pou(name="FB_Mnem", locals_xml="", code=";"):
    return ('<pou name="%s" pouType="functionBlock"><interface>%s</interface><body><ST>'
            '<html xmlns="%s">%s</html></ST></body></pou>'
            % (name, locals_xml, XHTML_NS, code))


def _bool_var(name):
    return '<variable name="%s"><type><BOOL /></type></variable>' % name


def _codes(findings):
    return [f["code"] for f in findings]


def _find(findings, code):
    return [f for f in findings if f["code"] == code]


def _fun_block(header="FUNCALL F_Add", pins=("inA IN:INT", "F_Add OUT:INT")):
    return ([";*;FUN BLK START", "LD TRUE", header] + list(pins)
            + [";*;FUN BLK END", "LD SM400", "OUT M0", "END"])


def _fb_block(header="FBCALL FB_E2 (FB_E2_1)", pins=("EN IN:BOOL", "ENO OUT:BOOL")):
    return ([";*;FB BLK START", "LD SM400", header] + list(pins)
            + [";*;FB BLK END", "LD FB_E2_1.oVal", "OUT M0", "END"])


class Catalog1AA0Test(unittest.TestCase):
    def test_catalog_entry_lookup(self):
        entry = errors.lookup_gx("rebuild", 0x1AA0)
        self.assertIsNotNone(entry)
        code, name, meaning, fix = entry
        self.assertEqual(code, 0x1AA0)
        self.assertEqual(name, "GX_REBUILD_FAILED")
        self.assertEqual(errors.lookup_gx("rebuild", 6816), entry)
        self.assertIn("0x1AA0", meaning)
        self.assertIn("errors>0", meaning)
        self.assertIn("conversion failed", meaning)
        self.assertIn("errors/warnings", meaning)
        self.assertIn("SUM", meaning)
        self.assertIn("SEL", meaning)
        self.assertIn("rename", fix)
        self.assertIn("errors/warnings", fix)
        self.assertIn("label check", fix)
        # scoped to the rebuild op; other ops still fail closed
        self.assertIsNone(errors.lookup_gx("import", 0x1AA0))
        self.assertIsNone(errors.lookup_gx("build", 0x1AA0))

    def test_error_for_gx_rebuild_1aa0_is_known(self):
        data = {"errors": 1, "warnings": 0, "check_warnings": 0}
        err = errors.error_for_gx("rebuild", 0x1AA0, hr=1, data=data)
        self.assertEqual(err.code, "GX_REBUILD_FAILED")
        self.assertEqual(err.exit_code, errors.EXIT_VERIFY)
        self.assertEqual(err.gx_code, 0x1AA0)
        self.assertEqual(err.details, {"rc": 0x1AA0, "hr": 1, "data": data})
        self.assertEqual(err.op, "rebuild")
        text = str(err)
        self.assertIn("GX_REBUILD_FAILED", text)
        self.assertIn("0x00001AA0", text)
        self.assertIn("conversion failed", text)
        self.assertIn("rename", text)
        self.assertNotIn("UNKNOWN_GX_CODE", text)
        self.assertNotIn("error_message/doctor", text)
        payload = err.to_dict()
        self.assertEqual(payload["code"], "GX_REBUILD_FAILED")
        self.assertEqual(payload["gx_code"], "0x00001AA0")
        self.assertTrue(payload["remediation"])

    def test_error_for_gx_1aa0_is_scoped_to_rebuild(self):
        other = errors.error_for_gx("import", 0x1AA0, hr=1, data={"errors": 1})
        self.assertEqual(other.code, "UNKNOWN_GX_CODE")
        self.assertIn("UNKNOWN_GX_CODE", str(other))
        # genuinely unknown codes still carry the error_message/doctor hint
        unknown = errors.error_for_gx("rebuild", 0xDEADBEEF, hr=1, data={})
        self.assertEqual(unknown.code, "UNKNOWN_GX_CODE")
        self.assertIn("error_message/doctor", unknown.remediation)

    def test_apply_xml_rebuild_path_maps_1aa0(self):
        # apply_xml maps a rebuild GxError through commit._gx_error(exc,
        # "rebuild") -> error_for_gx("rebuild", 0x1AA0, hr, data).
        class _GxErrorStub:
            rc = 0x1AA0
            hr = 1
            data = {"errors": 1, "warnings": 0, "check_warnings": 0}

        mapped = commit._gx_error(_GxErrorStub(), "rebuild")
        self.assertEqual(mapped.code, "GX_REBUILD_FAILED")
        self.assertEqual(mapped.gx_code, 0x1AA0)
        self.assertEqual(mapped.details["rc"], 0x1AA0)
        self.assertEqual(mapped.details["hr"], 1)
        self.assertEqual(mapped.details["data"], _GxErrorStub.data)
        note = str(mapped)
        self.assertIn("GX_REBUILD_FAILED", note)
        self.assertIn("0x00001AA0", note)
        self.assertIn("rename", note)
        self.assertNotIn("UNKNOWN_GX_CODE", note)

    def test_validators_fix_table_has_1aa0(self):
        fallback = "inspect the GX Works3 error output; see the error catalog"
        self.assertIn(0x1AA0, validators._EVIDENCE_TO_FIX)
        for value in (0x1AA0, 6816, "0x1AA0", "0x00001AA0"):
            hint = validators.error_suggestions([value])[0]
            self.assertEqual(hint["gx_code"], "0x00001AA0")
            self.assertNotEqual(hint["fix"], fallback)
            self.assertIn("0x1AA0", hint["fix"])
            self.assertIn("program conversion failed", hint["fix"])
            self.assertIn("errors/warnings", hint["fix"])
            self.assertIn("rename", hint["fix"])
            self.assertIn("mnemonic", hint["fix"])
            self.assertIn("SUM/SEL", hint["fix"])


class MnemonicLabelTest(unittest.TestCase):
    def test_sum_and_sel_labels_rejected_live(self):
        for name in ("sum", "SUM", "Sum", "sel", "SEL", "Sel"):
            problems = validators.label_name_problems(name)
            self.assertEqual(len(problems), 1, name)
            code, message = problems[0]
            self.assertEqual(code, "reserved_word", name)
            self.assertIn("instruction mnemonic", message, name)
            self.assertIn("rename", message, name)
        for name in ("vSum", "vSel", "LampIn", "fbP11", "rLevel"):
            self.assertEqual(validators.label_name_problems(name), [], name)

    def test_seeded_mnemonics_conservative_spelling(self):
        # every seeded mnemonic is a ladder instruction name
        for mnemonic in ("sum", "sel", "add", "sub", "mul", "div", "inc", "dec",
                         "mov", "bin", "bcd", "max", "min", "neg"):
            self.assertIn(mnemonic, validators.INSTRUCTION_MNEMONICS)
        # all-lower / all-upper spellings are rejected
        for name in ("add", "ADD", "sub", "SUB", "mul", "MUL", "div", "DIV",
                     "inc", "INC", "dec", "DEC", "bin", "BIN", "max", "MAX",
                     "neg", "NEG"):
            self.assertTrue(validators.label_name_problems(name), name)
        # camelCase spellings of unverified seeds stay accepted: bIn (BIN) is
        # a common boolean-input label and is used by the existing test suite.
        for name in ("bIn", "Bin", "Add", "Inc", "Max", "Min", "bAdd", "Sub", "Div"):
            self.assertEqual(validators.label_name_problems(name), [], name)

    def test_existing_labels_still_accepted(self):
        for name in ("LampIn", "LampOut", "FB_E2_1", "FB_Add2_1", "iVal", "oVal",
                     "inA", "inB", "vOn", "vOff", "bResult", "ProgMain", "ProgPou"):
            self.assertEqual(validators.label_name_problems(name), [], name)
        # non-instruction reserved words keep their old message/code
        step = validators.label_name_problems("Step")
        self.assertEqual(step[0][0], "reserved_word")
        self.assertIn("reserved word", step[0][1])
        device = validators.label_name_problems("D")
        self.assertEqual(device[0][0], "reserved_word")
        self.assertIn("device mnemonic", device[0][1])

    def test_authoring_rejects_mnemonic_labels_before_gx(self):
        text = authoring.read_xml(FIXTURE)[0]
        for bad in ("sum", "sel", "add", "ADD"):
            with self.assertRaises(ValueError) as ctx:
                authoring.build_import(text, {"pous": [{
                    "name": "FB_Mnem", "pou_type": "function_block",
                    "local_labels": [{"name": bad, "data_type": "INT",
                                      "class": "VAR_OUTPUT"}],
                    "st_text": ";"}]})
            self.assertIn("instruction mnemonic", str(ctx.exception), bad)
            self.assertIn("label rejected", str(ctx.exception), bad)
        # POU name and global label paths use the same label check
        with self.assertRaises(ValueError) as ctx:
            authoring.build_import(text, {"pous": [{
                "name": "sum", "pou_type": "function_block", "st_text": ";"}]})
        self.assertIn("instruction mnemonic", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            authoring.build_import(text, {"global_labels": [{
                "list": "Global", "class": "VAR_GLOBAL", "name": "sel", "type": "BOOL"}]})
        self.assertIn("instruction mnemonic", str(ctx.exception))
        with self.assertRaises(ValueError):
            authoring.build_import(text, {"pous": [{
                "name": "F_Bad", "pou_type": "function", "language": "st",
                "return_type": "INT",
                "local_labels": [{"name": "sum", "data_type": "INT",
                                  "class": "VAR_INPUT"}],
                "st_text": "F_Bad := sum;"}]})

    def test_authoring_accepts_renamed_labels(self):
        text = authoring.read_xml(FIXTURE)[0]
        payload = authoring.build_import(text, {"pous": [{
            "name": "FB_Mnem", "pou_type": "function_block",
            "local_labels": [
                {"name": "vSum", "data_type": "INT", "class": "VAR_OUTPUT"},
                {"name": "bIn", "data_type": "BOOL", "class": "VAR_INPUT"}],
            "st_text": "vSum := 1;"}]})
        report = validators.validate_export(payload.decode("utf-16"))
        self.assertTrue(report["ok"], report["findings"])
        self.assertEqual([f for f in report["findings"]
                          if f["code"] == "reserved_word"], [])

    def test_export_validator_flags_mnemonic_label(self):
        xml = _project(_st_pou(
            "FB_Mnem", '<inputVars>%s</inputVars>' % _bool_var("sel"), "sel := sel;"))
        report = validators.validate_export(xml)
        rows = [f for f in report["findings"] if f["code"] == "reserved_word"]
        self.assertEqual(len(rows), 1)
        self.assertIn("instruction mnemonic", rows[0]["message"])
        self.assertIn("sel", rows[0]["message"])
        self.assertEqual(rows[0]["severity"], "error")
        self.assertFalse(report["ok"])
        ok = validators.validate_export(_project(_st_pou(
            "FB_Mnem", '<inputVars>%s</inputVars>' % _bool_var("bIn"), "bIn := bIn;")))
        self.assertTrue(ok["ok"], ok["findings"])
        self.assertEqual([f for f in ok["findings"]
                          if f["code"] == "reserved_word"], [])
        globals_xml = '<globalVars name="Global">%s</globalVars>' % _bool_var("add")
        greport = validators.validate_export(_project(globals_xml=globals_xml))
        self.assertEqual(len([f for f in greport["findings"]
                              if f["code"] == "reserved_word"]), 1)
        self.assertFalse(greport["ok"])

    def test_reserved_word_rule_metadata_documents_sum_sel(self):
        rule = validators.rule_info("reserved_word")
        self.assertEqual(rule["severity"], "error")
        self.assertIn("instruction mnemonic", rule["title"])
        self.assertIn("SUM/SEL", rule["state"])
        self.assertIn("0x1AA0", rule["source"])
        self.assertIn("camelCase", rule["source"])


class FbFunBlockPrecheckTest(unittest.TestCase):
    def test_wellformed_fb_and_fun_blocks_pass(self):
        for rows in (FB_ROWS, FUN_ROWS):
            findings = validators.validate_instructions(rows, kind="program")
            self.assertEqual(_codes(findings), ["fb_call_in_ladder_list"], rows)
            self.assertEqual(findings[0]["severity"], "error")
        # declared FB instance -> still only the E2/E2b staged-import rule
        findings = validators.validate_instructions(
            FB_ROWS, kind="program", local_labels=["FB_E2_1"])
        self.assertEqual(_codes(findings), ["fb_call_in_ladder_list"])
        # every pin type in the conservative list passes without a finding
        pins = ("bFlag IN:BOOL", "iVal IN:INT", "diVal IN:DINT", "uVal IN:UINT",
                "rVal IN:REAL", "lrVal IN:LREAL", "wVal IN:WORD", "dwVal IN:DWORD",
                "lwVal IN:LWORD", "F_Many OUT:DINT")
        findings = validators.validate_instructions(
            _fun_block(header="FUNCALL F_Many", pins=pins), kind="program")
        self.assertEqual(_codes(findings), ["fb_call_in_ladder_list"])

    def test_bare_call_without_markers_keeps_only_e2_rule(self):
        # backward compatibility: a bare FBCALL (no ;*; block markers) is left
        # to fb_call_in_ladder_list; no new pre-check finding fires.
        for rows in (["LD X0", "FBCALL FB_Lamp (fb)"],
                     ["LD X0", "FUNCALL F_Add"]):
            findings = validators.validate_instructions(rows)
            self.assertEqual(_codes(findings), ["fb_call_in_ladder_list"], rows)

    def test_marker_mismatch_negative(self):
        # START never closed -> reported at end of list
        unclosed = [";*;FB BLK START", "FBCALL FB_E2 (FB_E2_1)", "EN IN:BOOL", "END"]
        rows = _find(validators.validate_instructions(unclosed, kind="program"),
                     "fb_block_marker_mismatch")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["severity"], "error")
        self.assertIn("never closed", rows[0]["message"])
        # END without START
        stray = [";*;FB BLK END", "LD X0", "OUT M0", "END"]
        rows = _find(validators.validate_instructions(stray, kind="program"),
                     "fb_block_marker_mismatch")
        self.assertEqual(len(rows), 1)
        self.assertIn("no matching FB BLK START", rows[0]["message"])
        # FUN block closed with an FB END marker
        cross = [";*;FUN BLK START", "FUNCALL F_Add", "inA IN:INT",
                 "F_Add OUT:INT", ";*;FB BLK END", "END"]
        rows = _find(validators.validate_instructions(cross, kind="program"),
                     "fb_block_marker_mismatch")
        self.assertEqual(len(rows), 1)
        self.assertIn("closes the FUN BLK block", rows[0]["message"])
        # nested START: the outer block stays open; later markers are unmatched
        nested = [";*;FB BLK START", ";*;FUN BLK START", "FBCALL FB_E2 (FB_E2_1)",
                  "EN IN:BOOL", ";*;FUN BLK END", ";*;FB BLK END", "END"]
        findings = validators.validate_instructions(nested, kind="program")
        rows = _find(findings, "fb_block_marker_mismatch")
        self.assertGreaterEqual(len(rows), 2)
        self.assertTrue(any("still open" in r["message"] for r in rows))
        self.assertIn("fb_call_in_ladder_list", _codes(findings))

    def test_call_header_negative(self):
        cases = [
            (_fb_block(header="FBCALL FB_E2"), "FBCALL header must be"),
            (_fb_block(header="FBCALL FB_E2 ()"), "FBCALL header must be"),
            (_fb_block(header="FBCALL FB_E2 (FB_E2_1) extra"), "FBCALL header must be"),
            (_fun_block(header="FUNCALL F_Add (f)"), "FUNCALL header must be"),
            (_fb_block(header="FUNCALL F_Add"), "inside a FB BLK block; expected FBCALL"),
        ]
        for rows, needle in cases:
            findings = validators.validate_instructions(rows, kind="program")
            headers = _find(findings, "fb_call_header")
            self.assertEqual(len(headers), 1, rows)
            self.assertEqual(headers[0]["severity"], "error")
            self.assertIn(needle, headers[0]["message"], rows)
            self.assertIn("fb_call_in_ladder_list", _codes(findings))
        # a marked block with no call at all
        empty = [";*;FUN BLK START", "LD TRUE", "MOV K3 inA", ";*;FUN BLK END", "END"]
        rows = _find(validators.validate_instructions(empty, kind="program"),
                     "fb_call_header")
        self.assertEqual(len(rows), 1)
        self.assertIn("has no FUNCALL call", rows[0]["message"])
        # two calls in one block
        twice = [";*;FB BLK START", "FBCALL FB_E2 (FB_E2_1)", "EN IN:BOOL",
                 "FBCALL FB_E2 (FB_E2_1)", "EN IN:BOOL", ";*;FB BLK END", "END"]
        rows = _find(validators.validate_instructions(twice, kind="program"),
                     "fb_call_header")
        self.assertEqual(len(rows), 1)
        self.assertIn("more than one call", rows[0]["message"])

    def test_pin_row_negative(self):
        cases = [
            ("inA IN INT", "must be '<name> IN:<TYPE>'"),
            ("inA INOUT:INT", "must be '<name> IN:<TYPE>'"),
            ("inA IN:", "must be '<name> IN:<TYPE>'"),
            ("1bad IN:INT", "is not an identifier"),
            ("inA IN:INT extra", "must be '<name> IN:<TYPE>'"),
        ]
        for pin, needle in cases:
            findings = validators.validate_instructions(
                _fun_block(pins=(pin, "F_Add OUT:INT")), kind="program")
            rows = _find(findings, "fb_call_pin_row")
            self.assertEqual(len(rows), 1, pin)
            self.assertEqual(rows[0]["severity"], "error")
            self.assertIn(needle, rows[0]["message"], pin)
            self.assertEqual(_find(findings, "fb_call_pin_type"), [], pin)
        # positive sibling: the well-formed row of the same shape is clean
        findings = validators.validate_instructions(
            _fun_block(pins=("inA IN:INT", "F_Add OUT:INT")), kind="program")
        self.assertEqual(_codes(findings), ["fb_call_in_ladder_list"])

    def test_pin_type_negative_and_warning_severity(self):
        findings = validators.validate_instructions(
            _fun_block(pins=("inA IN:TEXT", "F_Add OUT:INT")), kind="program")
        rows = _find(findings, "fb_call_pin_type")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["severity"], "warning")
        self.assertEqual(rows[0]["object"], "inA")
        self.assertIn("TEXT", rows[0]["message"])
        self.assertEqual(rows[0]["evidence_state"], "unverified")
        self.assertTrue(rows[0]["fix"])
        self.assertEqual(_find(findings, "fb_call_pin_row"), [])
        # the rule stays warning because the type list is unverified
        self.assertEqual(validators.rule_info("fb_call_pin_type")["severity"], "warning")

    def test_pin_name_mnemonic_negative_and_positive(self):
        # live U-19 trigger: pin named sum / sel -> rebuild 0x1AA0
        findings = validators.validate_instructions(
            _fb_block(pins=("EN IN:BOOL", "sum OUT:INT", "ENO OUT:BOOL")),
            kind="program")
        rows = _find(findings, "fb_call_pin_mnemonic")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["severity"], "error")
        self.assertEqual(rows[0]["object"], "sum")
        self.assertIn("0x1AA0", rows[0]["message"])
        self.assertIn("rename", rows[0]["message"])
        findings = validators.validate_instructions(
            _fun_block(pins=("sel IN:BOOL", "F_Add OUT:INT")), kind="program")
        rows = _find(findings, "fb_call_pin_mnemonic")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["object"], "sel")
        # seeded mnemonic: all-lower spelling flagged, camelCase accepted
        lower = validators.validate_instructions(
            _fun_block(pins=("add OUT:INT",)), kind="program")
        self.assertEqual(len(_find(lower, "fb_call_pin_mnemonic")), 1)
        mixed = validators.validate_instructions(
            _fun_block(pins=("Add OUT:INT",)), kind="program")
        self.assertEqual(_find(mixed, "fb_call_pin_mnemonic"), [])
        # EN/ENO/ordinary pin names are not instruction mnemonics
        clean = validators.validate_instructions(
            _fb_block(pins=("EN IN:BOOL", "ENO OUT:BOOL", "oVal OUT:BOOL")),
            kind="program")
        self.assertEqual(_find(clean, "fb_call_pin_mnemonic"), [])

    def test_fb_call_label_declared_check(self):
        # declared (string or dict form) -> clean
        for labels in (["FB_E2_1"],
                       [{"name": "FB_E2_1", "data_type": "FB_E2", "class": "VAR"}]):
            findings = validators.validate_instructions(
                FB_ROWS, kind="program", local_labels=labels)
            self.assertEqual(_codes(findings), ["fb_call_in_ladder_list"], labels)
        # undeclared: warning naming the instance label
        for labels in ([], ["OTHER"]):
            findings = validators.validate_instructions(
                FB_ROWS, kind="program", local_labels=labels)
            rows = _find(findings, "fb_call_label_undeclared")
            self.assertEqual(len(rows), 1, labels)
            self.assertEqual(rows[0]["severity"], "warning")
            self.assertEqual(rows[0]["object"], "FB_E2_1")
            self.assertIn("not in the supplied local labels", rows[0]["message"])
        # no declarations supplied -> check skipped (documented limitation)
        findings = validators.validate_instructions(FB_ROWS, kind="program")
        self.assertEqual(_find(findings, "fb_call_label_undeclared"), [])
        # FUNCALL has no instance label; the function POU name is not checked
        findings = validators.validate_instructions(
            FUN_ROWS, kind="program", local_labels=[])
        self.assertEqual(_find(findings, "fb_call_label_undeclared"), [])
        # third positional argument is local_labels
        findings = validators.validate_instructions(FB_ROWS, "program", ["FB_E2_1"])
        self.assertEqual(_codes(findings), ["fb_call_in_ladder_list"])

    def test_new_rule_metadata_and_severity_gating(self):
        for code in NEW_RULES:
            rule = validators.rule_info(code)
            self.assertTrue(rule, code)
            self.assertIn(rule["severity"], ("error", "warning"), code)
            self.assertEqual(rule["stage"], "validate", code)
            for field in ("title", "fix", "source", "state"):
                self.assertTrue(rule.get(field), "%s missing %s" % (code, field))
            if rule["state"] == "unverified":
                self.assertEqual(rule["severity"], "warning", code)
        # finding rows carry the registry metadata
        findings = validators.validate_instructions(
            _fun_block(pins=("inA IN:NOPE",)), kind="program")
        row = _find(findings, "fb_call_pin_type")[0]
        self.assertEqual(row["severity"], "warning")
        self.assertEqual(row["fix"], validators.rule_info("fb_call_pin_type")["fix"])
        self.assertEqual(row["source"], validators.rule_info("fb_call_pin_type")["source"])
        self.assertTrue(row["help"])
        self.assertEqual(row["evidence_state"], "unverified")
        # live-evidence metadata for the SUM/SEL pin rule; the undeclared-instance
        # rule names the authoring/API paths that now forward the declared set
        pin = validators.validate_instructions(
            _fun_block(pins=("sel IN:BOOL",)), kind="program")
        row = _find(pin, "fb_call_pin_mnemonic")[0]
        self.assertEqual(row["severity"], "error")
        self.assertIn("SUM/SEL", validators.rule_info("fb_call_pin_mnemonic")["source"])
        self.assertIn("all-lower", validators.rule_info("fb_call_pin_mnemonic")["source"])
        undeclared = validators.rule_info("fb_call_label_undeclared")
        self.assertIn("write_ladder", undeclared["source"])
        self.assertIn("edit_ladder", undeclared["source"])
        self.assertIn("build_pou_update_import", undeclared["source"])
        self.assertIn("local_labels", undeclared["fix"])
        self.assertNotIn("does not forward", undeclared["source"])
        for code in ("fb_block_marker_mismatch", "fb_call_header", "fb_call_pin_row"):
            self.assertIn("pre-check", validators.rule_info(code)["source"])
        # actionability: a pin-row finding points at the required shape
        bad_pin = validators.validate_instructions(
            _fun_block(pins=("inA IN INT",)), kind="program")
        row = _find(bad_pin, "fb_call_pin_row")[0]
        self.assertIn("IN:<TYPE>", row["fix"])

    def test_build_pou_update_import_wellformed_blocks_still_staged(self):
        text = authoring.read_xml(FIXTURE)[0]
        payload = authoring.build_pou_update_import(
            text, "ProgPou", FB_ROWS, allow_fb_call=True)
        self.assertTrue(payload)
        payload = authoring.build_pou_update_import(
            text, "ProgPou", FUN_ROWS, allow_fb_call=True)
        self.assertTrue(payload)
        # a malformed block is rejected before the host even with allow_fb_call
        with self.assertRaises(ValueError) as ctx:
            authoring.build_pou_update_import(
                text, "ProgPou", _fun_block(header="FUNCALL F_Add (x)"),
                allow_fb_call=True)
        self.assertIn("FUNCALL header must be", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
