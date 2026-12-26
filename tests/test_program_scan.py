"""Offline tests for MAIN scan registration of new program POUs (U-19 E2c).

Live provenance (no GX Works3 / Gxw3Host is touched here):

* ``tests/work/live_u19/20261226T162800/fun_st_caller_plain_st/export_after.xml``
  -- ST program ``ProgST`` imported *without* a scan registration: the export
  keeps ``scan=[ProgPou]``; the program commits, cold-reopens equal and
  compiles but never executes (sim ``D0`` stayed 0).
* ``tests/work/live_u19/20261226T162800/fun_st_caller_st/export_after.xml``
  -- the same program imported with the tool-side ``_register_program_in_scan``
  workaround: the export shows ``scan=[ProgPou, ProgST]`` (``ProgST`` at
  ``pouInstancePosition order="1"`` / ``pouInstanceExecuteOrder order="2"``)
  and the simulator read ``D0 = 7``.
* ``fun_st_caller_plain_st.xml`` / ``fun_st_caller_st.xml`` -- the two payloads
  (without / with the workaround) that produced those exports.

``authoring.build_import`` now registers new program POUs in the MAIN scan
resource by default; these tests pin that shape against the live export.
"""
from __future__ import annotations

import os
import shutil
import unittest
import xml.etree.ElementTree as ET

try:
    from .helpers import ROOT, fixture_text, make_gx, temp_project, temp_state
    from .fakes.host import FakeHost
except ImportError:  # discovery with -s tests
    from helpers import ROOT, fixture_text, make_gx, temp_project, temp_state
    from fakes.host import FakeHost

from gxw3ctl import authoring, validators

NS = "{http://www.plcopen.org/xml/tc6_0201}"
MIT = "http://www.mitsubishielectric.com/xml/"
XHTML = "http://www.w3.org/1999/xhtml"
LIVE_DIR = os.path.join(ROOT, "tests", "work", "live_u19", "20261226T162800")
LIVE_REGISTERED_AFTER = os.path.join(LIVE_DIR, "fun_st_caller_st", "export_after.xml")
LIVE_UNREGISTERED_AFTER = os.path.join(LIVE_DIR, "fun_st_caller_plain_st", "export_after.xml")

PROG_SPEC = {"name": "ProgST", "pou_type": "program", "language": "st",
             "st_text": "D0 := 7;"}
FB_SPEC = {"name": "FB_E2", "pou_type": "function_block", "language": "st",
           "local_labels": [
               {"name": "iVal", "data_type": "BOOL", "class": "VAR_INPUT"},
               {"name": "oVal", "data_type": "BOOL", "class": "VAR_OUTPUT"}],
           "st_text": "oVal := iVal;"}
FUN_SPEC = {"name": "F_Add", "pou_type": "function", "language": "st",
            "return_type": "INT",
            "local_labels": [
                {"name": "inA", "data_type": "INT", "class": "VAR_INPUT"},
                {"name": "inB", "data_type": "INT", "class": "VAR_INPUT"}],
            "st_text": "F_Add := inA + inB;"}


def _decode(payload):
    if payload[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return payload.decode("utf-16")
    return payload.decode("utf-8-sig")


def _root(text):
    return ET.fromstring(text.lstrip("\ufeff"))


def _config(root):
    return root.find("./" + NS + "instances/" + NS + "configurations/" + NS + "configuration")


def _scan_resource(root):
    return root.find(".//" + NS + "resource[@name='MAIN']")


def _scan_names(root):
    resource = _scan_resource(root)
    if resource is None:
        return None
    return [c.get("name") for c in resource if c.tag == NS + "pouInstance"]


def _scan_orders(root):
    resource = _scan_resource(root)
    rows = {}
    for child in resource:
        if child.tag != NS + "pouInstance":
            continue
        position = child.find(".//" + NS + "pouInstancePosition")
        order = child.find(".//" + NS + "pouInstanceExecuteOrder")
        rows[child.get("name")] = (position.get("order"), order.get("order"))
    return rows


def _node_canon(node):
    """Canonical tuple of an element; vendor modification timestamps dropped."""
    return (node.tag,
            tuple(sorted((k, v) for k, v in node.attrib.items()
                         if k != "modificationDateTime")),
            tuple(_node_canon(child) for child in node))


def _scan_canon(text):
    resource = _scan_resource(_root(text))
    return None if resource is None else _node_canon(resource)


def _canonical_export(root):
    ET.register_namespace("", NS[1:-1])
    ET.register_namespace("xhtml", XHTML)
    return ET.tostring(root, encoding="unicode")


class ProgramScanRegistrationTest(unittest.TestCase):
    def setUp(self):
        self.text = fixture_text()

    def test_new_program_payload_registers_the_main_scan(self):
        payload_text = _decode(authoring.build_import(
            self.text, {"pous": [dict(PROG_SPEC)]}))
        root = _root(payload_text)
        self.assertEqual([p["name"] for p in authoring.list_pous(payload_text)],
                         ["ProgST"])
        self.assertEqual(_scan_names(root), ["ProgPou", "ProgST"])
        # the live-verified orders: existing ProgPou 0/1, new program 1/2
        self.assertEqual(_scan_orders(root),
                         {"ProgPou": ("0", "1"), "ProgST": ("1", "2")})
        # the resource is the first configuration child (schema order:
        # resource, then globalVars)
        config = _config(root)
        self.assertEqual(config[0].tag, NS + "resource")
        resource = _scan_resource(root)
        # the cloned resource keeps the scan execution type and properties
        self.assertIsNotNone(resource.find(
            ".//" + NS + "resourceExecutionType[@type='scan']"))
        self.assertIsNotNone(resource.find(".//" + NS + "resourceProperties"))
        # the new pouInstance sits right after the last existing one, i.e.
        # before the resource's own addData block
        tags = [c.tag for c in resource]
        last_instance = max(i for i, tag in enumerate(tags) if tag == NS + "pouInstance")
        self.assertTrue(all(tag == NS + "pouInstance" for tag in tags[:last_instance + 1]))
        self.assertEqual(tags[last_instance + 1], NS + "addData")
        # the payload no longer carries an orphan program
        report = validators.validate_export(payload_text)
        self.assertTrue(report["ok"], report["findings"])
        self.assertEqual([f for f in report["findings"]
                          if f["code"] == "orphan_program"], [])

    def test_old_payload_without_registration_is_opt_out(self):
        payload_text = _decode(authoring.build_import(
            self.text, {"pous": [dict(PROG_SPEC)]}, register_scan=False))
        root = _root(payload_text)
        self.assertEqual([p["name"] for p in authoring.list_pous(payload_text)],
                         ["ProgST"])
        self.assertIsNone(_scan_resource(root))
        self.assertEqual(_config(root).findall(NS + "resource"), [])
        self.assertNotIn("pouInstance", payload_text)
        # the payload of the failed live case (fun_st_caller_plain_st.xml) had
        # the same resource-free shape
        live_payload = os.path.join(LIVE_DIR, "fun_st_caller_plain_st.xml")
        if os.path.isfile(live_payload):
            live_text, _ = authoring.read_xml(live_payload)
            self.assertIsNone(_scan_resource(_root(live_text)))
            self.assertEqual(_config(_root(live_text)).findall(NS + "resource"), [])

    def test_generated_scan_resource_matches_the_live_verified_export(self):
        if not os.path.isfile(LIVE_REGISTERED_AFTER):
            self.skipTest("live export snapshot not present")
        live_text, _ = authoring.read_xml(LIVE_REGISTERED_AFTER)
        payload_text = _decode(authoring.build_import(
            self.text, {"pous": [dict(PROG_SPEC)]}))
        self.assertEqual(_scan_canon(payload_text), _scan_canon(live_text))
        # and the workaround payload that produced that live export
        live_payload = os.path.join(LIVE_DIR, "fun_st_caller_st.xml")
        if os.path.isfile(live_payload):
            workaround_text, _ = authoring.read_xml(live_payload)
            self.assertEqual(_scan_canon(payload_text),
                             _scan_canon(workaround_text))

    def test_live_snapshots_differ_only_by_the_scan_registration(self):
        if not (os.path.isfile(LIVE_REGISTERED_AFTER)
                and os.path.isfile(LIVE_UNREGISTERED_AFTER)):
            self.skipTest("live export snapshots not present")
        registered, _ = authoring.read_xml(LIVE_REGISTERED_AFTER)
        unregistered, _ = authoring.read_xml(LIVE_UNREGISTERED_AFTER)
        self.assertEqual(_scan_names(_root(registered)), ["ProgPou", "ProgST"])
        self.assertEqual(_scan_names(_root(unregistered)), ["ProgPou"])
        for text in (registered, unregistered):
            self.assertIn("ProgST", [p["name"] for p in authoring.list_pous(text)])

    def test_two_new_programs_get_incremental_orders(self):
        second = dict(PROG_SPEC, name="ProgST2", st_text="D1 := 8;")
        payload_text = _decode(authoring.build_import(
            self.text, {"pous": [dict(PROG_SPEC), second]}))
        root = _root(payload_text)
        self.assertEqual(_scan_names(root), ["ProgPou", "ProgST", "ProgST2"])
        self.assertEqual(_scan_orders(root),
                         {"ProgPou": ("0", "1"), "ProgST": ("1", "2"),
                          "ProgST2": ("2", "3")})

    def test_registration_into_an_export_with_existing_registrations(self):
        if not os.path.isfile(LIVE_REGISTERED_AFTER):
            self.skipTest("live export snapshot not present")
        live_text, _ = authoring.read_xml(LIVE_REGISTERED_AFTER)
        payload_text = _decode(authoring.build_import(
            live_text, {"pous": [dict(PROG_SPEC, name="ProgST2")]}))
        root = _root(payload_text)
        # existing registrations are cloned once each, the new one gets the
        # next position / execute order
        self.assertEqual(_scan_names(root), ["ProgPou", "ProgST", "ProgST2"])
        self.assertEqual(_scan_orders(root),
                         {"ProgPou": ("0", "1"), "ProgST": ("1", "2"),
                          "ProgST2": ("2", "3")})

    def test_resource_precedes_globalvars_in_the_configuration(self):
        model = {
            "global_labels": [{"list": "Global", "class": "VAR_GLOBAL",
                               "name": "gStart", "type": "BOOL", "address": "X0"}],
            "pous": [dict(PROG_SPEC)],
        }
        payload_text = _decode(authoring.build_import(self.text, model))
        root = _root(payload_text)
        tags = [c.tag.rsplit("}", 1)[-1] for c in _config(root)]
        self.assertEqual(tags[0], "resource")
        self.assertIn("globalVars", tags)
        self.assertLess(tags.index("resource"), tags.index("globalVars"))
        self.assertEqual(_scan_names(root), ["ProgPou", "ProgST"])
        report = validators.validate_export(payload_text)
        self.assertTrue(report["ok"], report["findings"])


class OtherKindsAndWrappersTest(unittest.TestCase):
    def setUp(self):
        self.text = fixture_text()

    def test_st_function_block_add_has_no_scan_resource(self):
        payload_text = _decode(authoring.build_import(
            self.text, {"pous": [dict(FB_SPEC)]}))
        root = _root(payload_text)
        self.assertEqual([p["name"] for p in authoring.list_pous(payload_text)],
                         ["FB_E2"])
        self.assertIsNone(_scan_resource(root))
        self.assertEqual(_config(root).findall(NS + "resource"), [])
        self.assertNotIn("pouInstance", payload_text)

    def test_function_add_has_no_scan_resource(self):
        payload_text = _decode(authoring.build_import(
            self.text, {"pous": [dict(FUN_SPEC)]}))
        root = _root(payload_text)
        self.assertEqual([p["name"] for p in authoring.list_pous(payload_text)],
                         ["F_Add"])
        self.assertIsNone(_scan_resource(root))
        self.assertNotIn("pouInstance", payload_text)

    def test_ladder_fb_add_has_no_scan_resource(self):
        payload = authoring.build_ladder_fb_import(
            self.text, "FB_LampLd", ["LD LampIn", "OUT LampOut"],
            local_labels=[{"name": "LampIn", "data_type": "BOOL", "class": "VAR_INPUT"},
                          {"name": "LampOut", "data_type": "BOOL", "class": "VAR_OUTPUT"}])
        payload_text = _decode(payload)
        root = _root(payload_text)
        self.assertEqual([p["name"] for p in authoring.list_pous(payload_text)],
                         ["FB_LampLd"])
        self.assertIsNone(_scan_resource(root))
        self.assertNotIn("pouInstance", payload_text)

    def test_mixed_model_registers_only_the_program(self):
        payload_text = _decode(authoring.build_import(self.text, {"pous": [
            dict(FB_SPEC), dict(PROG_SPEC), dict(FUN_SPEC)]}))
        root = _root(payload_text)
        self.assertEqual(sorted(p["name"] for p in authoring.list_pous(payload_text)),
                         ["FB_E2", "F_Add", "ProgST"])
        self.assertEqual(_scan_names(root), ["ProgPou", "ProgST"])

    def test_build_pou_import_and_build_st_pou_import_pass_register_scan(self):
        for builder in (authoring.build_pou_import, authoring.build_st_pou_import):
            with self.subTest(builder=builder.__name__):
                default_text = _decode(builder(self.text, [dict(PROG_SPEC)]))
                self.assertEqual(_scan_names(_root(default_text)),
                                 ["ProgPou", "ProgST"])
                opted_out = _decode(builder(self.text, [dict(PROG_SPEC)],
                                            register_scan=False))
                self.assertIsNone(_scan_resource(_root(opted_out)))
                self.assertNotIn("pouInstance", opted_out)


class AlreadyRegisteredProgramTest(unittest.TestCase):
    def setUp(self):
        self.text = fixture_text()

    def _mutate(self, change):
        root = ET.fromstring(self.text.lstrip("\ufeff"))
        change(root)
        return _canonical_export(root)

    def test_existing_program_pou_is_refused_by_the_pou_name_check(self):
        if not os.path.isfile(LIVE_REGISTERED_AFTER):
            self.skipTest("live export snapshot not present")
        live_text, _ = authoring.read_xml(LIVE_REGISTERED_AFTER)
        self.assertIn("ProgST", [p["name"] for p in authoring.list_pous(live_text)])
        with self.assertRaises(ValueError) as ctx:
            authoring.build_import(live_text, {"pous": [dict(PROG_SPEC)]})
        self.assertIn("already exists", str(ctx.exception))

    def test_program_already_listed_in_the_scan_resource_is_not_duplicated(self):
        # a scan registration that already lists the name (export where the
        # POU section lost the program): the builder must not append a second
        # pouInstance for the same program
        def add_scan(root):
            resource = root.find(".//" + NS + "resource[@name='MAIN']")
            instances = [c for c in resource if c.tag == NS + "pouInstance"]
            instance = ET.Element(NS + "pouInstance",
                                  {"name": "ProgST", "typeName": ""})
            add = ET.SubElement(instance, NS + "addData")
            for tag, order in (("pouInstancePosition", "1"),
                               ("pouInstanceExecuteOrder", "2")):
                data = ET.SubElement(add, NS + "data",
                                     {"name": MIT + tag,
                                      "handleUnknown": "implementation"})
                ET.SubElement(data, NS + tag, {"order": order})
            resource.insert(list(resource).index(instances[-1]) + 1, instance)

        text = self._mutate(add_scan)
        self.assertEqual(text.count('pouInstance name="ProgST"'), 1)
        payload_text = _decode(authoring.build_import(
            text, {"pous": [dict(PROG_SPEC)]}))
        root = _root(payload_text)
        # the program POU is added, but no scan entry is duplicated
        self.assertEqual([p["name"] for p in authoring.list_pous(payload_text)],
                         ["ProgST"])
        self.assertIsNone(_scan_resource(root))
        self.assertNotIn("pouInstance", payload_text)


class ProgramScanErrorPathsTest(unittest.TestCase):
    def setUp(self):
        self.text = fixture_text()

    def _mutate(self, change):
        root = ET.fromstring(self.text.lstrip("\ufeff"))
        change(root)
        return _canonical_export(root)

    def test_export_without_a_main_scan_resource_is_refused(self):
        def drop_resource(root):
            resource = root.find(".//" + NS + "resource[@name='MAIN']")
            _config(root).remove(resource)

        text = self._mutate(drop_resource)
        with self.assertRaises(ValueError) as ctx:
            authoring.build_import(text, {"pous": [dict(PROG_SPEC)]})
        self.assertIn("MAIN scan resource", str(ctx.exception))
        self.assertIn("register_scan=False", str(ctx.exception))
        # explicit opt-out still builds the old payload
        payload_text = _decode(authoring.build_import(
            text, {"pous": [dict(PROG_SPEC)]}, register_scan=False))
        self.assertEqual([p["name"] for p in authoring.list_pous(payload_text)],
                         ["ProgST"])
        # non-program adds do not need the scan resource at all
        fb_text = _decode(authoring.build_import(text, {"pous": [dict(FB_SPEC)]}))
        self.assertEqual([p["name"] for p in authoring.list_pous(fb_text)], ["FB_E2"])
        self.assertNotIn("pouInstance", fb_text)

    def test_main_resource_without_existing_instances_is_refused(self):
        def drop_instances(root):
            resource = root.find(".//" + NS + "resource[@name='MAIN']")
            for child in [c for c in resource if c.tag == NS + "pouInstance"]:
                resource.remove(child)

        text = self._mutate(drop_instances)
        with self.assertRaises(ValueError) as ctx:
            authoring.build_import(text, {"pous": [dict(PROG_SPEC)]})
        self.assertIn("pouInstance", str(ctx.exception))
        self.assertIn("ProgST", str(ctx.exception))

    def test_main_resource_without_scan_execution_type_is_refused(self):
        def drop_scan_type(root):
            resource = root.find(".//" + NS + "resource[@name='MAIN']")
            add = resource.find(NS + "addData")
            for data in [c for c in add
                         if "resourceExecutionType" in (c.get("name") or "")]:
                add.remove(data)

        text = self._mutate(drop_scan_type)
        with self.assertRaises(ValueError) as ctx:
            authoring.build_import(text, {"pous": [dict(PROG_SPEC)]})
        self.assertIn("MAIN scan resource", str(ctx.exception))


class ExistingProgramUpdatePathTest(unittest.TestCase):
    def test_build_pou_update_import_payload_stays_resource_free(self):
        # existing programs keep their task: the scoped update payload carries
        # no resource / pouInstance (live-verified before this change)
        text = fixture_text()
        payload_text = _decode(authoring.build_pou_update_import(
            text, "ProgPou", ["LD X0", "OUT M0", "END"]))
        root = _root(payload_text)
        self.assertEqual([p["name"] for p in authoring.list_pous(payload_text)],
                         ["ProgPou"])
        self.assertIsNone(_scan_resource(root))
        self.assertEqual(_config(root).findall(NS + "resource"), [])
        self.assertNotIn("pouInstance", payload_text)

    def test_update_of_a_registered_program_does_not_touch_the_scan(self):
        if not os.path.isfile(LIVE_REGISTERED_AFTER):
            self.skipTest("live export snapshot not present")
        live_text, _ = authoring.read_xml(LIVE_REGISTERED_AFTER)
        payload_text = _decode(authoring.build_pou_update_import(
            live_text, "ProgPou", ["LD X0", "OUT M0", "END"]))
        self.assertEqual([p["name"] for p in authoring.list_pous(payload_text)],
                         ["ProgPou"])
        self.assertNotIn("pouInstance", payload_text)
        self.assertNotIn("resource", payload_text)


class AddStPouApiPassThroughTest(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(self._cleanup)
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.text = fixture_text()

    def _cleanup(self):
        shutil.rmtree(self.state_dir, ignore_errors=True)
        os.environ.pop("GX3_ATTACH", None)

    def _payload_text(self, result):
        with open(os.path.join(result["run_dir"], "payload.xml"), "rb") as handle:
            return _decode(handle.read())

    def test_add_st_pou_program_registers_the_scan_by_default(self):
        fake = FakeHost(self.text, self.path)
        gx = make_gx(fake)
        project = gx.open(self.path)
        result = project.add_st_pou("ProgST", "D0 := 7;", pou_type="program")
        self.assertEqual(result["outcome"], "committed")
        payload_text = self._payload_text(result)
        root = _root(payload_text)
        self.assertEqual(_scan_names(root), ["ProgPou", "ProgST"])
        self.assertEqual(_scan_orders(root),
                         {"ProgPou": ("0", "1"), "ProgST": ("1", "2")})
        self.assertEqual([p["name"] for p in authoring.list_pous(payload_text)],
                         ["ProgST"])

    def test_add_st_pou_program_register_scan_opt_out(self):
        fake = FakeHost(self.text, self.path)
        gx = make_gx(fake)
        project = gx.open(self.path)
        result = project.add_st_pou("ProgST", "D0 := 7;", pou_type="program",
                                    register_scan=False)
        self.assertEqual(result["outcome"], "committed")
        payload_text = self._payload_text(result)
        self.assertIsNone(_scan_resource(_root(payload_text)))
        self.assertNotIn("pouInstance", payload_text)

    def test_add_st_pou_function_block_never_carries_a_scan_resource(self):
        fake = FakeHost(self.text, self.path)
        gx = make_gx(fake)
        project = gx.open(self.path)
        result = project.add_st_pou(
            "FB_New", "LampOut := LampIn;",
            local_labels=[{"name": "LampIn", "data_type": "BOOL", "class": "VAR_INPUT"},
                          {"name": "LampOut", "data_type": "BOOL", "class": "VAR_OUTPUT"}])
        self.assertEqual(result["outcome"], "committed")
        payload_text = self._payload_text(result)
        self.assertNotIn("pouInstance", payload_text)
        self.assertIsNone(_scan_resource(_root(payload_text)))


if __name__ == "__main__":
    unittest.main()
