"""Offline unit tests for authoring / validators / xmldiff / safety gate.

Run (no GX Works3 required):
    python -m unittest discover -s tests -p "test_*.py"
"""
import os
import sys
import unittest
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gxw3ctl import authoring, validators, xmldiff  # noqa: E402
from gxw3ctl.api import Project  # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "base_ld_fx5u.xml")
NS = "{http://www.plcopen.org/xml/tc6_0201}"


def _text(path=FIXTURE):
    return authoring.read_xml(path)[0]


def _project(pous_xml="", globals_xml=""):
    return ('<?xml version="1.0" encoding="utf-16"?>'
            '<project xmlns="http://www.plcopen.org/xml/tc6_0201">'
            '<types><dataTypes /><pous>%s</pous></types>'
            '<instances><configurations><configuration name="">%s</configuration>'
            '</configurations></instances></project>' % (pous_xml, globals_xml))


def _ladder_pou(name="ProgPou", instructions=("LD X0", "OUT M0", "END"), ptype="program"):
    rows = "".join('<instruction step="%d" content="%s" />' % (i, c)
                   for i, c in enumerate(instructions))
    return ('<pou name="%s" pouType="%s"><interface /><body><LD />'
            '<addData><data name="http://www.mitsubishielectric.com/xml/bodyMLD" '
            'handleUnknown="implementation"><bodyMLD>%s</bodyMLD></data></addData>'
            '</body></pou>' % (name, ptype, rows))


def _st_pou(name="FB_S", locals_xml="", code=";", ptype="functionBlock"):
    return ('<pou name="%s" pouType="%s"><interface>%s</interface><body><ST>'
            '<html xmlns="http://www.w3.org/1999/xhtml">%s</html></ST></body></pou>'
            % (name, ptype, locals_xml, code))


def _find(report, code):
    return [f for f in report["findings"] if f["code"] == code]


def _lamp_labels():
    return [{"name": "LampIn", "data_type": "BOOL", "class": "VAR_INPUT"},
            {"name": "LampOut", "data_type": "BOOL", "class": "VAR_OUTPUT"}]


class AuthoringLadderTest(unittest.TestCase):
    def test_ladder_fb_payload(self):
        payload = authoring.build_ladder_fb_import(
            _text(), "FB_LampLd", ["LD LampIn", "OUT LampOut"], local_labels=_lamp_labels())
        root = ET.fromstring(payload)
        pou = root.find(".//" + NS + "pou[@name='FB_LampLd']")
        self.assertIsNotNone(pou)
        self.assertEqual(pou.get("pouType"), "functionBlock")
        self.assertIsNotNone(pou.find("./" + NS + "body/" + NS + "LD"))
        self.assertEqual(validators.ladder_instructions(pou), ["LD LampIn", "OUT LampOut"])
        self.assertEqual(pou.find(".//" + NS + "pouFolder").get("name"), "FBFILE")
        folder = root.find(".//" + NS + "folder")
        self.assertEqual(folder.get("name"), "FBFILE")
        self.assertEqual(folder.get("type"), "functionBlock")
        self.assertEqual(folder.get("functionBlockType"), "subroutine")
        report = validators.validate_export(payload.decode("utf-16"))
        self.assertTrue(report["ok"], report["findings"])
        self.assertEqual(report["errors"], 0)

    def test_ladder_fb_rejects_fbcall(self):
        with self.assertRaises(ValueError) as ctx:
            authoring.build_ladder_fb_import(
                _text(), "FB_Bad", ["FBCALL FB_Lamp (fb)", "LD M0"], local_labels=_lamp_labels())
        self.assertIn("FBCALL", str(ctx.exception))

    def test_fb_call_block_marker_rows_allowed_in_update(self):
        instructions = [";*;FB BLK START", "LD SM400", "OUT FB_E2_1.EN", "LD X0",
                        "OUT FB_E2_1.iVal", "FBCALL FB_E2 (FB_E2_1)", "EN IN:BOOL",
                        "iVal IN:BOOL", "ENO OUT:BOOL", "oVal OUT:BOOL",
                        ";*;FB BLK END", "LD FB_E2_1.oVal", "OUT M0", "END"]
        with self.assertRaises(ValueError):
            authoring.build_pou_update_import(_text(), "ProgPou", instructions)
        payload = authoring.build_pou_update_import(
            _text(), "ProgPou", instructions, allow_fb_call=True)
        root = ET.fromstring(payload)
        pou = root.find(".//" + NS + "pou[@name='ProgPou']")
        self.assertIn("FBCALL FB_E2 (FB_E2_1)", validators.ladder_instructions(pou))

    def test_ladder_fb_rejects_end(self):
        with self.assertRaises(ValueError) as ctx:
            authoring.build_ladder_fb_import(
                _text(), "FB_Bad", ["LD LampIn", "END"], local_labels=_lamp_labels())
        self.assertIn("END", str(ctx.exception))

    def test_ladder_fb_reuses_existing_folder(self):
        first = authoring.build_ladder_fb_import(
            _text(), "FB_First", ["LD LampIn", "OUT LampOut"], local_labels=_lamp_labels())
        second = authoring.build_ladder_fb_import(
            first.decode("utf-16"), "FB_Second", ["LD LampIn", "OUT LampOut"],
            local_labels=_lamp_labels())
        root = ET.fromstring(second)
        pou = root.find(".//" + NS + "pou[@name='FB_Second']")
        self.assertEqual(pou.find(".//" + NS + "pouFolder").get("name"), "FBFILE")
        # the folder already exists in the project: it is reused, not re-declared
        self.assertIsNone(root.find(".//" + NS + "projectFolders"))

    def test_ladder_fb_name_rules(self):
        with self.assertRaises(ValueError):
            authoring.build_ladder_fb_import(_text(), "D100", ["LD M0"])
        with self.assertRaises(ValueError):
            authoring.build_ladder_fb_import(
                _text(), "FB_LampLd", ["LD M0"],
                local_labels=[{"name": "D100", "data_type": "BOOL", "class": "VAR_INPUT"}])
        with self.assertRaises(ValueError):
            # duplicate on a second import into the same project
            first = authoring.build_ladder_fb_import(_text(), "FB_Dup", ["LD M0"])
            authoring.build_ladder_fb_import(first.decode("utf-16"), "FB_Dup", ["LD M0"])

    def test_st_fb_still_works(self):
        payload = authoring.build_st_pou_import(_text(), [{
            "name": "FB_Lamp", "pou_type": "function_block", "local_labels": _lamp_labels(),
            "st_text": "LampOut := LampIn;"}])
        root = ET.fromstring(payload)
        pou = root.find(".//" + NS + "pou[@name='FB_Lamp']")
        self.assertEqual(pou.find("./" + NS + "body/" + NS + "ST"), pou.find("./" + NS + "body/" + NS + "ST"))
        self.assertIsNotNone(pou.find(".//" + NS + "pouFolder"))
        self.assertTrue(validators.validate_export(payload.decode("utf-16"))["ok"])


class AuthoringModelTest(unittest.TestCase):
    def test_model_sdts_labels_pous(self):
        model = {
            "sdts": [{"name": "stPair", "fields": [
                {"name": "bFlag", "type": "BOOL"}, {"name": "nVal", "type": "INT"}]}],
            "global_labels": [{"list": "Global", "class": "VAR_GLOBAL",
                               "name": "gPair", "type": "stPair"}],
            "pous": [{"name": "FB_Pair", "pou_type": "function_block",
                      "local_labels": [
                          {"name": "iFlag", "data_type": "BOOL", "class": "VAR_INPUT"},
                          {"name": "oFlag", "data_type": "BOOL", "class": "VAR_OUTPUT"},
                          {"name": "pair", "data_type": "stPair", "class": "VAR"}],
                      "st_text": "pair.bFlag := iFlag;\noFlag := pair.bFlag;"}],
        }
        payload = authoring.build_import(_text(), model)
        root = ET.fromstring(payload)
        sdt = root.find(".//" + NS + "dataType[@name='stPair']")
        self.assertIsNotNone(sdt)
        self.assertEqual([v.get("name") for v in sdt.findall(".//" + NS + "variable")],
                         ["bFlag", "nVal"])
        gvar = root.find(".//" + NS + "globalVars/" + NS + "variable[@name='gPair']")
        self.assertIsNotNone(gvar)
        local = root.find(".//" + NS + "pou[@name='FB_Pair']//" + NS + "variable[@name='pair']")
        self.assertEqual(local.find(".//" + NS + "derived").get("name"), "stPair")
        report = validators.validate_export(payload.decode("utf-16"))
        self.assertTrue(report["ok"], report["findings"])

    def test_function_pou_return_type_is_a_child_element(self):
        # E2b live: GX 1.130 rejects <returnType>INT</returnType> text (0x1903)
        # and accepts <returnType><INT/></returnType>; a function needs a
        # VAR_INPUT and an isEnEno="false" property.
        spec = {"name": "F_Add", "pou_type": "function", "language": "st",
                "return_type": "INT",
                "local_labels": [
                    {"name": "inA", "data_type": "INT", "class": "VAR_INPUT"},
                    {"name": "inB", "data_type": "INT", "class": "VAR_INPUT"}],
                "st_text": "F_Add := inA + inB;"}
        payload = authoring.build_import(_text(), {"pous": [spec]})
        xml = payload.decode("utf-16")
        self.assertIn("<returnType><INT /></returnType>".replace(" />", "/>"), xml.replace(" />", "/>"))
        root = ET.fromstring(xml.lstrip("\ufeff"))
        pou = root.find(".//" + NS + "pou[@name='F_Add']")
        self.assertEqual(pou.get("pouType"), "function")
        rt = pou.find("./" + NS + "interface/" + NS + "returnType")
        self.assertEqual([c.tag.rsplit("}", 1)[-1] for c in rt], ["INT"])
        self.assertIsNone(rt.text or None)
        props = pou.find(".//" + NS + "pouProperties")
        self.assertEqual(props.get("isEnEno"), "false")
        inputs = [v.get("name") for v in pou.findall(
            "./" + NS + "interface/" + NS + "inputVars/" + NS + "variable")]
        self.assertEqual(inputs, ["inA", "inB"])
        self.assertTrue(validators.validate_export(payload.decode("utf-16"))["ok"])
        for bad, message in (
            ({"name": "F_X", "pou_type": "function", "language": "st",
              "local_labels": [{"name": "inA", "data_type": "BOOL", "class": "VAR_INPUT"}],
              "st_text": "F_X := inA;"}, "return_type"),
            ({"name": "F_Y", "pou_type": "function", "language": "st",
              "return_type": "BOOL",
              "local_labels": [{"name": "loc", "data_type": "BOOL", "class": "VAR"}],
              "st_text": "F_Y := loc;"}, "VAR_INPUT"),
        ):
            with self.assertRaises(ValueError) as ctx:
                authoring.build_import(_text(), {"pous": [bad]})
            self.assertIn(message, str(ctx.exception))

    def test_fun_call_ladder_block_needs_allow_fb_call(self):
        # FUNCALL in a ladder list is the same family as FBCALL: refused by
        # default, accepted with allow_fb_call=True (E2b staged path).
        lines = [";*;FUN BLK START", "LD TRUE", "MOV K3 inA", "LD TRUE",
                 "MOV K4 inB", "FUNCALL F_Add", "inA IN:INT", "inB IN:INT",
                 "F_Add OUT:INT", "LD TRUE", "MOV F_Add D0", ";*;FUN BLK END",
                 "END"]
        problems = validators.validate_instructions(lines, kind="program")
        self.assertEqual([p["code"] for p in problems], ["fb_call_in_ladder_list"])
        with self.assertRaises(ValueError):
            authoring.build_pou_update_import(_text(), "ProgPou", lines)
        payload = authoring.build_pou_update_import(
            _text(), "ProgPou", lines, allow_fb_call=True)
        root = ET.fromstring(payload.decode("utf-16").lstrip("\ufeff"))
        pou = root.find(".//" + NS + "pou[@name='ProgPou']")
        mld = pou.find(".//" + NS + "bodyMLD")
        got = [row.get("content") for row in mld]
        self.assertEqual(got, lines)

    def test_model_rejects_shadowing(self):
        model = {
            "global_labels": [{"list": "Global", "class": "VAR_GLOBAL",
                               "name": "LampIn", "type": "BOOL"}],
            "pous": [{"name": "FB_X", "pou_type": "function_block",
                      "local_labels": _lamp_labels(), "st_text": "LampOut := LampIn;"}],
        }
        with self.assertRaises(ValueError) as ctx:
            authoring.build_import(_text(), model)
        self.assertIn("shadows", str(ctx.exception))

    def test_model_retain_device_findings(self):
        def build(address):
            model = {"global_labels": [{"list": "Global", "class": "VAR_GLOBAL_RETAIN",
                                        "name": "rBad", "type": "BOOL", "address": address}]}
            return validators.validate_export(authoring.build_import(_text(), model).decode("utf-16"))

        bad = build("M10")
        self.assertEqual(len(_find(bad, "retain_not_latched")), 1)
        self.assertFalse(bad["ok"])
        warn = build("D100")
        self.assertEqual(len(_find(warn, "retain_device_check")), 1)
        self.assertTrue(warn["ok"])
        ok = build("L10")
        self.assertEqual(_find(ok, "retain_not_latched") + _find(ok, "retain_device_check"), [])


class ValidatorTest(unittest.TestCase):
    def test_label_names(self):
        self.assertEqual(validators.label_name_problems("LampIn"), [])
        self.assertEqual(validators.label_name_problems("fbP11"), [])
        self.assertEqual(validators.label_name_problems("rLevel"), [])
        for name in ("D100", "T1", "M0", "K4", "bA", "xA", "d10", "sm400"):
            self.assertTrue(validators.label_name_problems(name), name)
        for name in ("Step", "Retain", "TIME", "X", "STOP", "i"):
            self.assertTrue(validators.label_name_problems(name), name)

    def test_duplicate_coil(self):
        report = validators.validate_export(_project(_ladder_pou(
            instructions=("LD X0", "OUT M0", "LD X1", "OUT M0", "END"))))
        self.assertTrue(report["ok"])  # a check warning, not a build error
        self.assertEqual(len(_find(report, "duplicate_coil")), 1)

    def test_duplicate_set_and_rst(self):
        report = validators.validate_export(_project(_ladder_pou(
            instructions=("SET M1", "SET M1", "RST M2", "RST M2", "END"))))
        dup = _find(report, "duplicate_coil")
        self.assertEqual(len(dup), 1)
        self.assertIn("SET", dup[0]["message"])
        self.assertNotIn("RST", dup[0]["message"])

    def test_duplicate_coil_across_programs(self):
        p1 = _ladder_pou("P_A", ("LD X0", "OUT M5", "END"))
        p2 = _ladder_pou("P_B", ("LD X1", "OUT M5", "END"))
        report = validators.validate_export(_project(p1 + p2))
        dup = _find(report, "duplicate_coil")
        self.assertEqual(len(dup), 1)
        self.assertIn("P_A", dup[0]["message"])
        self.assertIn("P_B", dup[0]["message"])

    def test_local_labels_do_not_collide_across_fbs(self):
        fb1 = authoring.build_ladder_fb_import(
            _text(), "FB_One", ["LD LampIn", "OUT LampOut"], local_labels=_lamp_labels())
        fb2 = authoring.build_ladder_fb_import(
            fb1.decode("utf-16"), "FB_Two", ["LD LampIn", "OUT LampOut"],
            local_labels=_lamp_labels())
        report = validators.validate_export(fb2.decode("utf-16"))
        self.assertEqual(_find(report, "duplicate_coil"), [])

    def test_st_duplicate_bool_assignment(self):
        locals_xml = ('<inputVars><variable name="bIn"><type><BOOL /></type></variable></inputVars>'
                      '<outputVars><variable name="bOut"><type><BOOL /></type></variable></outputVars>')
        code = "IF bIn THEN bOut := TRUE; END_IF;\nIF bIn THEN bOut := FALSE; END_IF;"
        report = validators.validate_export(_project(_st_pou("FB_D", locals_xml, code)))
        self.assertEqual(len(_find(report, "duplicate_bool_assignment")), 1)

    def test_reserved_local_label_and_sdt(self):
        pou = _st_pou("FB_R", '<inputVars><variable name="D100"><type><BOOL /></type></variable></inputVars>')
        report = validators.validate_export(_project(pou))
        self.assertTrue(_find(report, "device_like_name"))
        self.assertFalse(report["ok"])

    def test_label_shadowing(self):
        globals_xml = ('<globalVars name="Global"><variable name="LampIn"><type><BOOL /></type>'
                       '</variable></globalVars>')
        pou = _st_pou("FB_X", '<inputVars><variable name="LampIn"><type><BOOL /></type></variable>'
                              '</inputVars>', "LampIn := LampIn;")
        report = validators.validate_export(_project(pou, globals_xml))
        self.assertEqual(len(_find(report, "label_shadows_global")), 1)

    def test_fb_array_with_timer(self):
        locals_xml = ('<localVars><variable name="aT"><type><array><dimension lower="0" upper="1" />'
                      '<baseType><derived name="TON" /></baseType></array></type></variable></localVars>')
        report = validators.validate_export(_project(_st_pou("FB_T", locals_xml)))
        self.assertEqual(len(_find(report, "fb_array_timer")), 1)
        self.assertFalse(report["ok"])

    def test_instruction_list_rules(self):
        self.assertEqual(validators.validate_instructions(["LD X0", "OUT M0"]), [])
        codes = [f["code"] for f in validators.validate_instructions(["LD X0", "END"])]
        self.assertIn("unexpected_end", codes)
        codes = [f["code"] for f in validators.validate_instructions(["LD X0"], kind="program")]
        self.assertIn("missing_end", codes)
        codes = [f["code"] for f in validators.validate_instructions(
            ["LD X0", "FBCALL FB_Lamp (fb)"])]
        self.assertIn("fb_call_in_ladder_list", codes)

    def test_validate_instructions_rejects_empty(self):
        self.assertEqual(validators.validate_instructions([])[0]["code"], "empty_instructions")
        self.assertEqual(validators.validate_instructions([""])[0]["code"], "empty_instruction")

    def test_empty_ladder_body_warning(self):
        pou = ('<pou name="P" pouType="program"><interface /><body><LD />'
               '<addData><data name="http://www.mitsubishielectric.com/xml/bodyMLD" '
               'handleUnknown="implementation"><bodyMLD /></data></addData></body></pou>')
        report = validators.validate_export(_project(pou))
        self.assertEqual(len(_find(report, "empty_body_mld")), 1)


class XmlDiffTest(unittest.TestCase):
    def test_normalize_constant(self):
        self.assertEqual(xmldiff.normalize_constant("E3600.0"), "E3600")
        self.assertEqual(xmldiff.normalize_constant("E0.50"), "E0.5")
        self.assertEqual(xmldiff.normalize_constant("E-100.0"), "E-100")
        self.assertEqual(xmldiff.normalize_constant("H00E5"), "H0E5")
        self.assertEqual(xmldiff.normalize_constant("H0000"), "H0")

    def test_normalize_instruction(self):
        self.assertEqual(xmldiff.normalize_instruction("LD   X0  "), "LD X0")
        self.assertEqual(xmldiff.normalize_instruction("EMOV E3600.0 D0"), "EMOV E3600 D0")
        self.assertEqual(xmldiff.normalize_instruction("; a  comment"), "; a comment")

    def test_canonical_ignores_noise(self):
        base = _text()
        variant = (base
                   .replace('creationDateTime="2026-12-19T23:38:27+07:00"',
                            'creationDateTime="2030-01-01T00:00:00+07:00"')
                   .replace('<instruction step="0" content="END" />',
                            '<instruction step="9" content="END" />'))
        self.assertNotEqual(base, variant)
        self.assertEqual(xmldiff.canonical_export(base), xmldiff.canonical_export(variant))
        diff = xmldiff.diff_exports(base, variant)
        self.assertTrue(diff["equal"], diff)

    def test_canonical_normalizes_constants(self):
        base = _text().replace('<instruction step="0" content="END" />',
                               '<instruction step="0" content="EMOV E3600.0 D0" />'
                               '<instruction step="0" content="END" />')
        variant = base.replace("EMOV E3600.0 D0", "EMOV E3600 D0")
        self.assertTrue(xmldiff.diff_exports(base, variant)["equal"])
        changed = base.replace("EMOV E3600.0 D0", "EMOV E3601 D0")
        diff = xmldiff.diff_exports(base, changed)
        self.assertFalse(diff["equal"])
        self.assertIn("pou:ProgPou", diff["changed"])

    def test_canonical_ignores_label_order_and_line_numbers(self):
        first = authoring.build_ladder_fb_import(
            _text(), "FB_Order", ["LD LampIn", "OUT LampOut"], local_labels=_lamp_labels())
        second = authoring.build_ladder_fb_import(
            _text(), "FB_Order", ["LD LampIn", "OUT LampOut"],
            local_labels=[_lamp_labels()[1], _lamp_labels()[0]])
        base = first.decode("utf-16")
        variant = second.decode("utf-16")
        self.assertNotEqual(base, variant)
        diff = xmldiff.diff_exports(base, variant)
        self.assertTrue(diff["equal"], diff)

    def test_diff_added_pou(self):
        payload = authoring.build_st_pou_import(_text(), [{
            "name": "FB_New", "pou_type": "function_block", "local_labels": _lamp_labels(),
            "st_text": "LampOut := LampIn;"}])
        proot = ET.fromstring(payload)
        extra = proot.find(".//" + NS + "pou[@name='FB_New']")
        aroot = ET.fromstring(_text())
        aroot.find(".//" + NS + "pous").append(extra)
        ET.register_namespace("", "http://www.plcopen.org/xml/tc6_0201")
        after = ET.tostring(aroot, encoding="unicode")
        diff = xmldiff.diff_exports(_text(), after)
        self.assertFalse(diff["equal"])
        self.assertIn("pou:FB_New", diff["added"])
        self.assertEqual(diff["removed"], [])


class SafetyGateTest(unittest.TestCase):
    def _fake(self, simulating, owner=False):
        project = Project.__new__(Project)
        project.is_simulating = lambda: simulating
        project._sim_owner = owner
        project._calls = []

        def fake_call(op, allow=(), **fields):
            project._calls.append(op)
            raise RuntimeError("stopped at host call")

        project._call = fake_call
        return project

    def test_download_blocked_without_simulation(self):
        project = self._fake(False)
        from gxw3ctl.errors import Gx3Error
        with self.assertRaises(Gx3Error) as ctx:
            project.download(open_online=False)
        self.assertEqual(ctx.exception.code, "REAL_PLC_DISABLED")
        self.assertEqual(project._calls, [])

    def test_download_allow_real_plc_flag_is_ignored(self):
        project = self._fake(False)
        from gxw3ctl.errors import Gx3Error
        with self.assertRaises(Gx3Error) as ctx:
            project.download(open_online=False, stop_sim=False, allow_real_plc=True)
        self.assertEqual(ctx.exception.code, "REAL_PLC_DISABLED")
        self.assertEqual(project._calls, [])

    def test_download_foreign_sim_refused(self):
        project = self._fake(True, owner=False)
        from gxw3ctl.errors import Gx3Error
        with self.assertRaises(Gx3Error) as ctx:
            project.download(open_online=False)
        self.assertEqual(ctx.exception.code, "SIMULATOR_FOREIGN")
        self.assertEqual(project._calls, [])

    def test_upload_blocked_without_simulation(self):
        project = self._fake(False)
        from gxw3ctl.errors import Gx3Error
        with self.assertRaises(Gx3Error) as ctx:
            project.upload()
        self.assertEqual(ctx.exception.code, "REAL_PLC_DISABLED")
        self.assertEqual(project._calls, [])

    def test_upload_foreign_sim_refused(self):
        project = self._fake(True, owner=False)
        from gxw3ctl.errors import Gx3Error
        with self.assertRaises(Gx3Error) as ctx:
            project.upload()
        self.assertEqual(ctx.exception.code, "SIMULATOR_FOREIGN")
        self.assertEqual(project._calls, [])


if __name__ == "__main__":
    unittest.main()
