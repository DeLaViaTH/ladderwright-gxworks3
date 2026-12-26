"""U-08 closure tests for validators v2.

Covers, for every rule in ``validators.RULES``, at least one positive and one
negative case; the severity-gating contract (unverified 1.130 behaviour stays
``warning``; rules proven by E1/E2/E2b/E4a are ``error`` as recorded in RULES);
the native-code -> fix catalog (>=5 entries); the error-driven loop; and the
FB-call policy scope (ladder XML/instruction lists only, never the ST path).

Run (no GX Works3 required):
    python -W ignore -m unittest discover -s tests -t .
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import authoring, validators  # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "base_ld_fx5u.xml")
MIT_NS = "http://www.mitsubishielectric.com/xml/"
XHTML_NS = "http://www.w3.org/1999/xhtml"


# ---------------------------------------------------------------------------
# small XML builders (mirroring the shapes the validators parse)
# ---------------------------------------------------------------------------
def _project(pous_xml="", globals_xml="", resource_xml="", extra=""):
    return ('<?xml version="1.0" encoding="utf-16"?>'
            '<project xmlns="http://www.plcopen.org/xml/tc6_0201">'
            '<types><dataTypes /><pous>%s</pous></types>'
            '<instances><configurations><configuration name="">%s%s</configuration>'
            '</configurations></instances>%s</project>'
            % (pous_xml, globals_xml, resource_xml, extra))


def _rows(instructions):
    return "".join('<instruction step="%d" content="%s" />' % (i, c)
                   for i, c in enumerate(instructions))


def _ld_pou(name="ProgMain", instructions=("LD X0", "OUT M0", "END"), ptype="program"):
    return ('<pou name="%s" pouType="%s"><interface /><body><LD />'
            '<addData><data name="http://www.mitsubishielectric.com/xml/bodyMLD" '
            'handleUnknown="implementation"><bodyMLD>%s</bodyMLD></data></addData>'
            '</body></pou>' % (name, ptype, _rows(instructions)))


def _st_pou(name="FB_S", locals_xml="", code=";", ptype="functionBlock"):
    return ('<pou name="%s" pouType="%s"><interface>%s</interface><body><ST>'
            '<html xmlns="http://www.w3.org/1999/xhtml">%s</html></ST></body></pou>'
            % (name, ptype, locals_xml, code))


def _bool_var(name):
    return '<variable name="%s"><type><BOOL /></type></variable>' % name


def _device_comments(*devices):
    rows = "".join(
        '<device name="%s"><comment number="7"><html xmlns="%s">%s</html></comment></device>'
        % (dev, XHTML_NS, text) for dev, text in devices)
    return ('<addData><data name="%sprojectDeviceCommentLists">'
            '<projectDeviceCommentLists><deviceCommentList name="COMMENT" isCommon="true">%s'
            '</deviceCommentList></projectDeviceCommentLists></data></addData>' % (MIT_NS, rows))


def _find(report, code):
    return [f for f in report["findings"] if f["code"] == code]


def _codes(findings):
    return [f["code"] for f in findings]


def _validate(pous_xml="", globals_xml="", resource_xml="", extra=""):
    return validators.validate_export(
        _project(pous_xml, globals_xml, resource_xml, extra))


class RuleRegistryTest(unittest.TestCase):
    """Registry metadata, severity gating, native-code catalog, error loop."""

    # Rules whose 1.130 behaviour is still unverified (heuristics / unknown
    # limits) must remain warnings; promotion to error happens only after the
    # matching experiment (E2/E4) passes.
    UNVERIFIED_RULES = ("comment_too_long", "operand_range", "st_block_balance",
                        "reference_impact")

    # Rules proven on 1.130 / FX5U by the named experiment are errors, as in
    # RULES.  E1 feeds the 0x1903 catalog entry (good payload on a no-PRM fresh
    # project; bad payload -> 0x1903, E4a); E4a proves comment-row placement
    # (0x1903/6403/136) and Z0 device comments (0x8200); E2 (FBCALL) and E2b
    # (FUNCALL) prove the same-import ladder-list failure.
    PROVEN_ERROR_RULES = {
        "comment_row_placement": "E4a",
        "device_not_commentable": "E4a",
        "fb_call_in_ladder_list": "E2/E2b",
    }

    def test_rule_registry_metadata_complete(self):
        self.assertGreaterEqual(len(validators.RULES), 20)
        for code, rule in validators.RULES.items():
            self.assertIn(rule.get("severity"), ("error", "warning", "info"), code)
            for field in ("stage", "title", "fix", "source", "state"):
                self.assertTrue(rule.get(field), "%s missing %r" % (code, field))
            self.assertIn(rule["stage"], ("validate", "post_import"), code)
            self.assertTrue(rule["fix"].strip(), code)
            self.assertTrue(rule["source"].strip(), code)
        self.assertEqual(validators.rule_info("no_such_rule"), {})
        self.assertEqual(validators.rule_info("duplicate_coil")["severity"], "warning")
        self.assertEqual(validators.rule_info("duplicate_coil")["state"], "verified")

    def test_severity_gating_unverified_warns_proven_errors(self):
        # Global invariant: an unverified rule never blocks a build.
        for code, rule in validators.RULES.items():
            if rule.get("state") == "unverified":
                self.assertEqual(rule["severity"], "warning",
                                 "%s is unverified and must stay warning" % code)

        # 1.130 behaviour not yet verified -> warning, and the emitted findings
        # are warnings too (no false build blockers).
        for code in self.UNVERIFIED_RULES:
            rule = validators.rule_info(code)
            self.assertEqual(rule["severity"], "warning", code)
            self.assertEqual(rule["state"], "unverified", code)

        operand = _validate(_ld_pou("ProgMain", ("LD X0", "OUT M0",
                                                 "MOV D40000 D0", "END")))
        row = _find(operand, "operand_range")[0]
        self.assertEqual(row["severity"], "warning")
        self.assertTrue(operand["ok"])

        balance = _validate(_st_pou(
            "FB_Bal", '<inputVars>%s</inputVars><outputVars>%s</outputVars>'
            % (_bool_var("bIn"), _bool_var("bOut")),
            "IF bIn THEN bOut := TRUE;"))
        row = _find(balance, "st_block_balance")[0]
        self.assertEqual(row["severity"], "warning")
        self.assertTrue(balance["ok"])

        long_comment = validators.validate_instructions(
            ["; " + "x" * 200, "LD X0", "OUT M0", "END"], kind="program")
        row = next(f for f in long_comment if f["code"] == "comment_too_long")
        self.assertEqual(row["severity"], "warning")

        before = _project(_fb_pou("FB_Imp", ("inA",)) + _caller_pou())
        after = _project(_fb_pou("FB_Imp", ("inA", "inB")) + _caller_pou())
        impact = validators.reference_impact(before, after)
        self.assertEqual(impact[0]["severity"], "warning")

        # Proven rules are errors, matching RULES.  The experiment->rule
        # mapping is asserted by the emitted-severity checks below and by the
        # metadata tests (E2/E2b evidence, 0x1903 catalog hint with E1/E4a/E2).
        self.assertEqual(sorted(self.PROVEN_ERROR_RULES),
                         ["comment_row_placement", "device_not_commentable",
                          "fb_call_in_ladder_list"])
        for code in self.PROVEN_ERROR_RULES:
            self.assertEqual(validators.rule_info(code)["severity"], "error", code)

        placement = validators.validate_instructions(
            ["LD X0", ";* inside", "OUT M0", "END"], kind="program")
        row = next(f for f in placement if f["code"] == "comment_row_placement")
        self.assertEqual(row["severity"], "error")
        self.assertEqual(row["evidence_state"], "verified")

        zreport = _validate(extra=_device_comments(("Z0", "x")))
        row = _find(zreport, "device_not_commentable")[0]
        self.assertEqual(row["severity"], "error")
        self.assertFalse(zreport["ok"])

        # E2/E2b: same-import ladder FB/FUN call lists are errors; the export
        # finding for a ladder body stays informational (not a blocker).
        for lines in (["LD X0", "FBCALL FB_Lamp (fb)"],
                      ["LD TRUE", "FUNCALL F_Add", "F_Add OUT:INT", "END"]):
            findings = validators.validate_instructions(lines, kind="program")
            row = next(f for f in findings if f["code"] == "fb_call_in_ladder_list")
            self.assertEqual(row["severity"], "error")
            self.assertIn("E2", row["source"])
            self.assertIn("E2b", row["source"])
        export = _validate(_ld_pou("ProgMain", ("LD X0", "FBCALL FB_Lamp (fb)", "END")))
        row = _find(export, "fb_call_in_ladder")[0]
        self.assertEqual(row["severity"], "info")
        self.assertIn("E2b", row["source"])
        self.assertTrue(export["ok"])

        # E1 + E4a + E2 evidence is recorded on the 0x1903 catalog hint.
        hint = validators.error_suggestions([0x1903])[0]["fix"]
        for marker in ("E1", "E4a", "E2", "6403", "136"):
            self.assertIn(marker, hint)

    def test_native_code_to_fix_mapping(self):
        codes = [0x6403, 0x6405, 0x8200, 0x1903, 0xA00E, 0x1102103F,
                 0x11021044, 0x22012001, 0x2201201C, 0x1AA4, 0x1AA6, 0x5202]
        self.assertGreaterEqual(len(codes), 5)
        hints = validators.error_suggestions(codes)
        self.assertEqual(len(hints), len(codes))
        fallback = "inspect the GX Works3 error output; see the error catalog"
        for code, hint in zip(codes, hints):
            self.assertEqual(set(hint), {"gx_code", "fix"})
            self.assertEqual(hint["gx_code"], "0x%08X" % code)
            self.assertTrue(hint["fix"])
            self.assertNotEqual(hint["fix"], fallback, "unmapped native code %s" % hex(code))
        # int, decimal string, and hex string forms map to the same fix
        by_int = validators.error_suggestions([0x1903])[0]
        by_hex = validators.error_suggestions(["0x1903"])[0]
        by_dec = validators.error_suggestions([str(0x1903)])[0]
        self.assertEqual(by_int, by_hex)
        self.assertEqual(by_int, by_dec)
        self.assertEqual(by_int["gx_code"], "0x00001903")
        # an unknown code falls back instead of guessing
        unknown = validators.error_suggestions([0xDEADBEEF])[0]
        self.assertEqual(unknown["gx_code"], "0xDEADBEEF")
        self.assertEqual(unknown["fix"], fallback)
        # non-numeric input is preserved verbatim
        raw = validators.error_suggestions(["not-a-code"])[0]
        self.assertEqual(raw["gx_code"], "not-a-code")
        self.assertEqual(raw["fix"], fallback)
        self.assertEqual(validators.error_suggestions([]), [])

    def test_error_driven_loop_on_round_and_outcome_unknown(self):
        # outcome_unknown stops immediately: never auto-retry after it.
        calls = []

        def build_unknown():
            calls.append(1)
            return {"errors": 1, "codes": [0x1903], "outcome": "outcome_unknown"}

        result = validators.build_and_read_errors(build_unknown, max_rounds=5)
        self.assertFalse(result["ok"])
        self.assertEqual(result["rounds"], 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["suggestions"][0]["gx_code"], "0x00001903")
        self.assertIn("E2", result["suggestions"][0]["fix"])

        # fake error -> hints -> caller edits the payload via on_round -> clean.
        state = {"fixed": False}
        seen = []

        def on_round(round_no, round_result, suggestions):
            seen.append((round_no, [s["gx_code"] for s in suggestions]))
            state["fixed"] = True

        def build_then_fix():
            if not state["fixed"]:
                return {"errors": 1, "codes": [0x8200]}
            return {"errors": 0}

        fixed = validators.build_and_read_errors(build_then_fix, max_rounds=2,
                                                 on_round=on_round)
        self.assertTrue(fixed["ok"])
        self.assertEqual(fixed["rounds"], 2)
        self.assertEqual(seen, [(1, ["0x00008200"])])
        self.assertEqual(fixed["suggestions"][0]["fix"],
                         "device comment rejected: remove Z/index devices")
        # attempt/rounds are recorded for the caller's receipt
        self.assertEqual(fixed["result"], {"errors": 0})

        # hard cap at 3 even when the caller asks for more (existing m0 test
        # checks the cap; this asserts the suggestion list is carried out).
        rounds = []

        def build_always_bad():
            rounds.append(1)
            return {"errors": 1, "codes": [0x6403]}

        capped = validators.build_and_read_errors(build_always_bad, max_rounds=9)
        self.assertFalse(capped["ok"])
        self.assertEqual(capped["rounds"], 3)
        self.assertEqual(len(rounds), 3)
        self.assertTrue(all(s["fix"] for s in capped["suggestions"]))


class LabelRuleTest(unittest.TestCase):
    def test_invalid_name_positive_negative(self):
        self.assertEqual(validators.label_name_problems("LampIn"), [])
        self.assertEqual(validators.label_name_problems("_ok_name2"), [])
        for bad in ("1bad", "bad name", "bad-name", ""):
            self.assertEqual(validators.label_name_problems(bad)[0][0],
                             "invalid_name", bad)
        report = _validate(_ld_pou("1bad", ("LD X0", "OUT M0", "END")))
        rows = _find(report, "invalid_name")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["severity"], "error")
        self.assertFalse(report["ok"])
        positive = _validate(_ld_pou("ProgMain", ("LD X0", "OUT M0", "END")))
        self.assertEqual(_find(positive, "invalid_name"), [])

    def test_reserved_word_positive_negative(self):
        self.assertEqual(validators.label_name_problems("LampIn"), [])
        for bad in ("Step", "Retain", "TIME", "OUT", "STOP", "D", "SM400"):
            self.assertEqual(validators.label_name_problems(bad)[0][0],
                             "reserved_word", bad)
        report = _validate(_ld_pou("Step", ("LD X0", "OUT M0", "END")))
        rows = _find(report, "reserved_word")
        self.assertEqual(len(rows), 1)
        self.assertIn("reserved word", rows[0]["message"])
        self.assertFalse(report["ok"])
        self.assertEqual(_find(report, "device_like_name"), [])
        positive = _validate(_ld_pou("ProgMain", ("LD X0", "OUT M0", "END")))
        self.assertEqual(_find(positive, "reserved_word"), [])

    def test_device_like_name_positive_negative(self):
        self.assertEqual(validators.label_name_problems("fbP11"), [])
        self.assertEqual(validators.label_name_problems("rLevel"), [])
        for bad in ("D100", "T1", "M0", "bA", "xA", "d10", "X1"):
            self.assertEqual(validators.label_name_problems(bad)[0][0],
                             "device_like_name", bad)
        report = _validate(_st_pou("D100", "", ";"))
        rows = _find(report, "device_like_name")
        self.assertEqual(len(rows), 1)
        self.assertIn("D100", rows[0]["message"])
        self.assertFalse(report["ok"])
        locals_bad = _st_pou("FB_Name", '<inputVars>%s</inputVars>' % _bool_var("D100"))
        report = _validate(locals_bad)
        self.assertEqual(len(_find(report, "device_like_name")), 1)
        positive = _validate(_st_pou("FB_Name", '<inputVars>%s</inputVars>' % _bool_var("bIn")))
        self.assertEqual(_find(positive, "device_like_name"), [])

    def test_duplicate_label_positive_negative(self):
        dup_globals = ('<globalVars name="Global">%s%s</globalVars>'
                       % (_bool_var("gDup"), _bool_var("gDup")))
        report = _validate(globals_xml=dup_globals)
        rows = _find(report, "duplicate_label")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["severity"], "error")
        self.assertFalse(report["ok"])
        ok_globals = '<globalVars name="Global">%s</globalVars>' % _bool_var("gDup")
        self.assertEqual(_find(_validate(globals_xml=ok_globals), "duplicate_label"), [])

        dup_locals = ('<localVars>%s%s</localVars>'
                      % (_bool_var("lDup"), _bool_var("lDup")))
        report = _validate(_st_pou("FB_Dup", dup_locals))
        rows = _find(report, "duplicate_label")
        self.assertEqual(len(rows), 1)
        self.assertIn("lDup", rows[0]["message"])
        self.assertFalse(report["ok"])
        ok_locals = '<localVars>%s</localVars>' % _bool_var("lDup")
        report = _validate(_st_pou("FB_Dup", ok_locals))
        self.assertEqual(_find(report, "duplicate_label"), [])

    def test_label_shadows_global_positive_negative(self):
        globals_xml = '<globalVars name="Global">%s</globalVars>' % _bool_var("LampIn")
        locals_xml = '<inputVars>%s</inputVars>' % _bool_var("LampIn")
        report = _validate(_st_pou("FB_Shadow", locals_xml, "LampIn := LampIn;"),
                           globals_xml)
        rows = _find(report, "label_shadows_global")
        self.assertEqual(len(rows), 1)
        self.assertIn("LampIn", rows[0]["message"])
        self.assertFalse(report["ok"])
        ok_globals = '<globalVars name="Global">%s</globalVars>' % _bool_var("gFlag")
        ok_locals = '<inputVars>%s</inputVars>' % _bool_var("lFlag")
        report = _validate(_st_pou("FB_Plain", ok_locals, "lFlag := lFlag;"),
                           ok_globals)
        self.assertEqual(_find(report, "label_shadows_global"), [])


def _retain_globals(address, name="gRetain", retain="true"):
    return ('<globalVars name="Global" retain="%s"><variable name="%s" address="%s">'
            '<type><BOOL /></type></variable></globalVars>' % (retain, name, address))


class RetainAndFbArrayTest(unittest.TestCase):
    def test_retain_not_latched_positive_negative(self):
        report = _validate(globals_xml=_retain_globals("M10"))
        rows = _find(report, "retain_not_latched")
        self.assertEqual(len(rows), 1)
        self.assertIn("M10", rows[0]["message"])
        self.assertEqual(rows[0]["severity"], "error")
        self.assertFalse(report["ok"])
        for address in ("L10", "R10", "ZR10", "LZ10"):
            report = _validate(globals_xml=_retain_globals(address))
            self.assertEqual(_find(report, "retain_not_latched"), [], address)
            self.assertTrue(report["ok"], address)
        # retain="false" is not checked at all
        report = _validate(globals_xml=_retain_globals("M10", retain="false"))
        self.assertEqual(_find(report, "retain_not_latched"), [])

    def test_retain_device_check_positive_negative(self):
        report = _validate(globals_xml=_retain_globals("D100"))
        rows = _find(report, "retain_device_check")
        self.assertEqual(len(rows), 1)
        self.assertIn("D100", rows[0]["message"])
        self.assertEqual(rows[0]["severity"], "warning")
        self.assertTrue(report["ok"])
        self.assertEqual(_find(report, "retain_not_latched"), [])
        report = _validate(globals_xml=_retain_globals("L10"))
        self.assertEqual(_find(report, "retain_device_check"), [])

    def test_fb_array_timer_positive_negative(self):
        def array_of(target, name="aPlain"):
            return ('<localVars><variable name="%s"><type><array>'
                    '<dimension lower="0" upper="1" />'
                    '<baseType><derived name="%s" /></baseType></array></type></variable>'
                    '</localVars>' % (name, target))

        report = _validate(_st_pou("FB_Use", array_of("TON", "aT")))
        rows = _find(report, "fb_array_timer")
        self.assertEqual(len(rows), 1)
        self.assertIn("TON", rows[0]["message"])
        self.assertEqual(rows[0]["severity"], "error")
        self.assertFalse(report["ok"])

        # an FB without timer/edge members is fine as an array, and a scalar
        # TON instance is fine too (only arrays are refused).
        scalars = ('<localVars><variable name="tScalar"><type>'
                   '<derived name="TON" /></type></variable></localVars>')
        pous = (_st_pou("FB_Plain", "", ";")
                + _st_pou("FB_Use", array_of("FB_Plain") + scalars, ";"))
        report = _validate(pous)
        self.assertEqual(_find(report, "fb_array_timer"), [])
        self.assertTrue(report["ok"], report["findings"])


class CoilAndStTest(unittest.TestCase):
    def test_duplicate_coil_positive_negative(self):
        report = _validate(_ld_pou("ProgMain",
                                   ("LD X0", "OUT M0", "LD X1", "OUT M0", "END")))
        rows = _find(report, "duplicate_coil")
        self.assertEqual(len(rows), 1)
        self.assertIn("M0", rows[0]["message"])
        self.assertEqual(rows[0]["severity"], "warning")
        self.assertTrue(report["ok"])  # check warning, not a build error
        positive = _validate(_ld_pou("ProgMain", ("LD X0", "OUT M0", "END")))
        self.assertEqual(_find(positive, "duplicate_coil"), [])
        self.assertTrue(positive["ok"])

    def test_duplicate_bool_assignment_positive_negative(self):
        locals_xml = ('<inputVars>%s</inputVars><outputVars>%s</outputVars>'
                      % (_bool_var("bIn"), _bool_var("bOut")))
        report = _validate(_st_pou(
            "FB_DupAssign", locals_xml,
            "bOut := TRUE;\nbOut := FALSE;"))
        rows = _find(report, "duplicate_bool_assignment")
        self.assertEqual(len(rows), 1)
        self.assertIn("assigned 2 times", rows[0]["message"])
        self.assertIn("bout", rows[0]["message"])
        self.assertEqual(rows[0]["severity"], "warning")
        self.assertTrue(report["ok"])
        positive = _validate(_st_pou(
            "FB_OneAssign", locals_xml, "bOut := bIn;"))
        self.assertEqual(_find(positive, "duplicate_bool_assignment"), [])
        self.assertTrue(positive["ok"])


class LadderBodyAndCommentsTest(unittest.TestCase):
    def test_empty_body_mld_positive_negative(self):
        report = _validate(_ld_pou("ProgMain", ()))
        rows = _find(report, "empty_body_mld")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["severity"], "warning")
        self.assertTrue(report["ok"])
        positive = _validate(_ld_pou("ProgMain", ("LD X0", "OUT M0", "END")))
        self.assertEqual(_find(positive, "empty_body_mld"), [])

    def test_comment_row_placement_positive_negative(self):
        good = [";* rung 1", "LD X0", "OUT M0", ";* rung 2",
                "LD X1", "OUT M1", "END"]
        ok = validators.validate_instructions(good, kind="program")
        self.assertEqual(ok, [])
        bad = ["LD X0", ";* inside rung", "OUT M0", "END"]
        rows = validators.validate_instructions(bad, kind="program")
        placement = [f for f in rows if f["code"] == "comment_row_placement"]
        self.assertEqual(len(placement), 1)
        self.assertEqual(placement[0]["severity"], "error")
        self.assertTrue(placement[0]["fix"])
        self.assertTrue(placement[0]["source"])
        self.assertEqual(validators.rule_info("comment_row_placement")["severity"], "error")
        late = ["LD X0", "OUT M0", ";* late", "OUT M1", "END"]
        codes = [f["code"] for f in validators.validate_instructions(late, kind="program")]
        self.assertIn("comment_row_placement", codes)

    def test_comment_too_long_positive_negative(self):
        long_comment = ["; " + "x" * 200, "LD X0", "OUT M0", "END"]
        rows = validators.validate_instructions(long_comment, kind="program")
        too_long = [f for f in rows if f["code"] == "comment_too_long"]
        self.assertEqual(len(too_long), 1)
        self.assertEqual(too_long[0]["severity"], "warning")
        self.assertEqual(_codes(rows), ["comment_too_long"])
        positive = validators.validate_instructions(
            ["; short note", "LD X0", "OUT M0", "END"], kind="program")
        self.assertEqual(positive, [])

    def test_empty_comment_positive_negative(self):
        rows = validators.validate_instructions(
            [";   ", "LD X0", "OUT M0", "END"], kind="program")
        empty = [f for f in rows if f["code"] == "empty_comment"]
        self.assertEqual(len(empty), 1)
        self.assertEqual(empty[0]["severity"], "warning")
        positive = validators.validate_instructions(
            [";* filled", "LD X0", "OUT M0", "END"], kind="program")
        self.assertEqual(positive, [])

    def test_operand_range_positive_negative(self):
        report = _validate(_ld_pou("ProgMain",
                                   ("LD X0", "OUT M0", "MOV D40000 D0", "END")))
        rows = _find(report, "operand_range")
        self.assertEqual(len(rows), 1)
        self.assertIn("D40000", rows[0]["message"])
        self.assertEqual(rows[0]["severity"], "warning")
        self.assertTrue(report["ok"])
        positive = _validate(_ld_pou("ProgMain",
                                     ("LD X0", "OUT M0", "MOV D100 D0", "END")))
        self.assertEqual(_find(positive, "operand_range"), [])

    def test_st_block_balance_positive_negative(self):
        locals_xml = ('<inputVars>%s</inputVars><outputVars>%s</outputVars>'
                      % (_bool_var("bIn"), _bool_var("bOut")))
        report = _validate(_st_pou("FB_Bal", locals_xml,
                                   "IF bIn THEN bOut := TRUE;"))
        rows = _find(report, "st_block_balance")
        self.assertEqual(len(rows), 1)
        self.assertIn("IF", rows[0]["message"])
        self.assertEqual(rows[0]["severity"], "warning")
        self.assertTrue(report["ok"])
        positive = _validate(_st_pou(
            "FB_Bal", locals_xml, "IF bIn THEN bOut := TRUE; END_IF;"))
        self.assertEqual(_find(positive, "st_block_balance"), [])


class DeviceCommentAndTaskTest(unittest.TestCase):
    def test_device_not_commentable_positive_negative(self):
        report = _validate(extra=_device_comments(("Z0", "x")))
        rows = _find(report, "device_not_commentable")
        self.assertEqual(len(rows), 1)
        self.assertIn("Z0", rows[0]["message"])
        self.assertEqual(rows[0]["severity"], "error")
        self.assertFalse(report["ok"])
        self.assertEqual(_find(report, "empty_comment"), [])
        for device in ("X0", "Y1", "M10", "D100"):
            positive = _validate(extra=_device_comments((device, "x")))
            self.assertEqual(_find(positive, "device_not_commentable"), [], device)
            self.assertTrue(positive["ok"], device)

    def test_duplicate_device_comment_positive_negative(self):
        report = _validate(extra=_device_comments(("X0", "a"), ("X0", "b")))
        rows = _find(report, "duplicate_device_comment")
        self.assertEqual(len(rows), 1)
        self.assertIn("X0", rows[0]["message"])
        self.assertEqual(rows[0]["severity"], "warning")
        self.assertTrue(report["ok"])
        self.assertEqual(_find(report, "empty_comment"), [])
        positive = _validate(extra=_device_comments(("X0", "a"), ("Y1", "b")))
        self.assertEqual(_find(positive, "duplicate_device_comment"), [])

    def test_orphan_program_positive_negative(self):
        program = _ld_pou("ProgMain", ("LD X0", "OUT M0", "END"))
        report = _validate(program)
        rows = _find(report, "orphan_program")
        self.assertEqual(len(rows), 1)
        self.assertIn("ProgMain", rows[0]["message"])
        self.assertEqual(rows[0]["severity"], "warning")
        self.assertTrue(report["ok"])
        resource = '<resource name="MAIN"><pouInstance name="ProgMain" typeName="" /></resource>'
        positive = _validate(program, resource_xml=resource)
        self.assertEqual(_find(positive, "orphan_program"), [])
        self.assertTrue(positive["ok"])


def _fb_pou(name="FB_Imp", variables=("inA",)):
    rows = "".join(_bool_var(v) for v in variables)
    return ('<pou name="%s" pouType="functionBlock"><interface><inputVars>%s</inputVars>'
            '</interface><body><ST><html xmlns="%s">;</html></ST></body></pou>'
            % (name, rows, XHTML_NS))


def _function_pou(name="F_Add", variables=("inA",)):
    rows = "".join(_bool_var(v) for v in variables)
    return ('<pou name="%s" pouType="function"><interface><inputVars>%s</inputVars>'
            '<returnType><BOOL /></returnType>'
            '</interface><body><ST><html xmlns="%s">;</html></ST></body></pou>'
            % (name, rows, XHTML_NS))


def _caller_pou(name="ProgCaller", code="bFlag := FB_Imp(inA := TRUE);"):
    return ('<pou name="%s" pouType="program"><interface />'
            '<body><ST><html xmlns="%s">%s</html></ST></body></pou>'
            % (name, XHTML_NS, code))


class PostImportTest(unittest.TestCase):
    def test_missing_body_positive_negative(self):
        empty = _project(_ld_pou("ProgEmpty", ()) + _st_pou("FB_Empty", "", ""))
        self.assertEqual(validators.missing_or_empty_bodies(empty),
                         ["ProgEmpty", "FB_Empty"])
        present = _project(_ld_pou("ProgMain", ("LD X0", "OUT M0", "END"))
                           + _st_pou("FB_Ok", "", ";"))
        self.assertEqual(validators.missing_or_empty_bodies(present), [])
        # the post-import registry entry stays an error with its own stage
        rule = validators.rule_info("missing_body")
        self.assertEqual(rule["severity"], "error")
        self.assertEqual(rule["stage"], "post_import")
        self.assertTrue(rule["fix"])

    def test_reference_impact_positive_negative(self):
        before = _project(_fb_pou("FB_Imp", ("inA",)) + _caller_pou())
        after = _project(_fb_pou("FB_Imp", ("inA", "inB")) + _caller_pou())
        findings = validators.reference_impact(before, after)
        self.assertEqual(len(findings), 1)
        row = findings[0]
        self.assertEqual(row["code"], "reference_impact")
        self.assertEqual(row["severity"], "warning")
        self.assertEqual(row["object"], "FB_Imp")
        self.assertIn("ProgCaller", row["message"])
        self.assertTrue(row["fix"])
        self.assertEqual(row["source"], "derived")
        self.assertTrue(validators._pou_interface_map(after)["FB_Imp"]["interface"])
        # unchanged interface -> no finding
        self.assertEqual(validators.reference_impact(before, before), [])
        # only functionBlocks are tracked; a function's interface change is
        # not a reference-impact finding.
        fn_before = _project(_function_pou("F_Add", ("inA",))
                             + _caller_pou(code="bFlag := F_Add(inA := TRUE);"))
        fn_after = _project(_function_pou("F_Add", ("inA", "inB"))
                            + _caller_pou(code="bFlag := F_Add(inA := TRUE);"))
        self.assertEqual(validators.reference_impact(fn_before, fn_after), [])


class FbCallPolicyTest(unittest.TestCase):
    def test_fb_call_in_ladder_info_positive_negative(self):
        report = _validate(_ld_pou(
            "ProgMain", ("LD X0", "FBCALL FB_Lamp (fb)", "END")))
        rows = _find(report, "fb_call_in_ladder")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["severity"], "info")
        self.assertEqual(rows[0]["evidence_state"], "verified (E2/E2b)")
        self.assertTrue(report["ok"])  # an export may legitimately contain these
        self.assertEqual(validators.rule_info("fb_call_in_ladder")["severity"], "warning")
        fun_report = _validate(_ld_pou(
            "ProgMain", ("LD TRUE", "FUNCALL F_Add", "F_Add OUT:INT", "END")))
        self.assertEqual(len(_find(fun_report, "fb_call_in_ladder")), 1)
        positive = _validate(_ld_pou("ProgMain", ("LD X0", "OUT M0", "END")))
        self.assertEqual(_find(positive, "fb_call_in_ladder"), [])

    def test_fb_call_in_ladder_list_positive_negative(self):
        self.assertEqual(validators.validate_instructions(
            ["LD X0", "OUT M0"], kind="function_block"), [])
        for lines in (["LD X0", "FBCALL FB_Lamp (fb)"],
                      ["LD X0", "FUNCALL F_Add (f)"]):
            rows = validators.validate_instructions(lines)
            matched = [f for f in rows if f["code"] == "fb_call_in_ladder_list"]
            self.assertEqual(len(matched), 1, lines)
            self.assertEqual(matched[0]["severity"], "error")
            self.assertIn("allow_fb_call", matched[0]["fix"])
            self.assertIn("E2", matched[0]["source"])
            self.assertEqual(matched[0]["evidence_state"], "verified (E2/E2b)")
        self.assertEqual(validators.rule_info("fb_call_in_ladder_list")["severity"], "error")

    def test_fb_call_policy_scope_ladder_only(self):
        # The guard lives in the ladder path only: an ST function block that
        # calls another FB is built and validated without any fb_call finding.
        text = authoring.read_xml(FIXTURE)[0]
        payload = authoring.build_st_pou_import(text, [{
            "name": "FB_StCaller", "pou_type": "function_block",
            "local_labels": [
                {"name": "LampIn", "data_type": "BOOL", "class": "VAR_INPUT"},
                {"name": "LampOut", "data_type": "BOOL", "class": "VAR_OUTPUT"},
                {"name": "bResult", "data_type": "BOOL", "class": "VAR"}],
            "st_text": "bResult := FB_Lamp(LampIn := LampIn);\nLampOut := bResult;"}])
        self.assertTrue(payload)
        report = validators.validate_export(payload.decode("utf-16"))
        self.assertTrue(report["ok"], report["findings"])
        self.assertEqual([f for f in report["findings"] if "fb_call" in f["code"]], [])

        # The ladder policy is still enforced where it applies.
        ladder = validators.validate_instructions(
            ["LD X0", "FBCALL FB_Lamp (fb)"], kind="function_block")
        self.assertIn("fb_call_in_ladder_list", [f["code"] for f in ladder])
        with self.assertRaises(ValueError):
            authoring.build_pou_update_import(
                text, "ProgPou", ["LD X0", "FBCALL FB_Lamp (fb)", "END"])
        # ... and the explicit staged opt-in accepts it.
        staged = authoring.build_pou_update_import(
            text, "ProgPou", ["LD X0", "FBCALL FB_Lamp (fb)", "END"],
            allow_fb_call=True)
        self.assertTrue(staged)

    def test_fb_call_metadata_carries_e2_and_e2b_funcall_evidence(self):
        for code in ("fb_call_in_ladder", "fb_call_in_ladder_list"):
            rule = validators.rule_info(code)
            fix, source, state = rule["fix"], rule["source"], rule["state"]
            # FBCALL (E2) evidence
            self.assertIn("E2", source, code)
            self.assertIn("FBCALL", source, code)
            self.assertIn("0x1903", source, code)
            self.assertIn("6403", source, code)
            self.assertIn("importErrors=136", source, code)
            self.assertIn("X0->M0", source, code)
            # FUNCALL (E2b) evidence
            self.assertIn("E2b", source, code)
            self.assertIn("FUNCALL", source, code)
            self.assertIn("FUN declaration+caller", source, code)
            self.assertIn("D0=7", source, code)
            self.assertIn("F_Add", source, code)
            self.assertIn("E2b", state, code)
            self.assertIn("FUNCALL", fix, code)
            self.assertIn("allow_fb_call=True", fix, code)


if __name__ == "__main__":
    unittest.main()
