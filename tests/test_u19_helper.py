"""Offline tests for the U-19 one-call staged FB/FUN helper.

``Project.add_st_pou_with_caller`` runs the two-stage path that E2 (FB) and
E2b (FUN) verified live on GX Works3 1.130 / FX5U: a declaration-only import
first, then the ladder caller with ``allow_fb_call=True`` built from the
post-declaration export.  No GX Works3 is required here; the fake host and
the shared helpers from ``tests/helpers.py`` are used.
"""
from __future__ import annotations

import os
import shutil
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

try:
    from .helpers import (FIXTURE_DIR, fixture_text, make_gx, temp_project,
                          temp_state)
    from .fakes.host import FakeHost, merge_export
except ImportError:  # discovery with -s tests
    from helpers import (FIXTURE_DIR, fixture_text, make_gx, temp_project,
                         temp_state)
    from fakes.host import FakeHost, merge_export

from gxw3ctl import authoring, gate, state, validators
from gxw3ctl.errors import EXIT_VERIFY, Gx3Error

NS = "{http://www.plcopen.org/xml/tc6_0201}"

FB_LABELS = [{"name": "iVal", "data_type": "BOOL", "class": "VAR_INPUT"},
             {"name": "oVal", "data_type": "BOOL", "class": "VAR_OUTPUT"}]
FB_INSTANCE = [{"name": "FB_E2_1", "data_type": "FB_E2", "class": "VAR"}]
FUN_LABELS = [{"name": "inA", "data_type": "INT", "class": "VAR_INPUT"},
              {"name": "inB", "data_type": "INT", "class": "VAR_INPUT"}]


def _fixture(name):
    with open(os.path.join(FIXTURE_DIR, name), encoding="utf-8") as handle:
        return handle.read()


def _rows(name):
    """Golden instruction rows (one per line) copied from the E2/E2b live runs."""
    return [line.strip() for line in _fixture(name).splitlines() if line.strip()]


def _decode_payload(path):
    with open(path, "rb") as handle:
        raw = handle.read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def _pou_xml(payload_text, name):
    root = ET.fromstring(payload_text.lstrip("\ufeff"))
    pou = root.find(".//" + NS + "pou[@name='%s']" % name)
    if pou is None:
        raise AssertionError("POU %r not in payload" % (name,))
    return ET.tostring(pou, encoding="unicode")


def _canon(node):
    """Namespace-URI-aware canonical tuple of an element (prefix independent)."""
    return (node.tag, tuple(sorted(node.attrib.items())),
            node.text if node.text and node.text.strip() else None,
            tuple(_canon(child) for child in node))


class U19HelperBase(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(self._cleanup)
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.text = fixture_text()
        self.fb_rows = _rows("u19_caller_fb_rows.txt")
        self.fun_rows = _rows("u19_caller_fun_rows.txt")

    def _cleanup(self):
        shutil.rmtree(self.state_dir, ignore_errors=True)
        os.environ.pop("GX3_ATTACH", None)

    def open(self, fake=None, *, path=None):
        fake = fake or FakeHost(self.text, path or self.path)
        gx = make_gx(fake)
        return fake, gx, gx.open(path or self.path)

    def _run_fb(self, project, *, run_dir=None, **kwargs):
        return project.add_st_pou_with_caller(
            "FB_E2", "oVal := iVal;", self.fb_rows,
            local_labels=[dict(label) for label in FB_LABELS],
            caller_labels=[dict(label) for label in FB_INSTANCE],
            run_dir=run_dir, **kwargs)

    def _run_fun(self, project, *, run_dir=None, **kwargs):
        fields = {"pou_type": "function", "return_type": "INT"}
        fields.update(kwargs)
        return project.add_st_pou_with_caller(
            "F_Add", "F_Add := inA + inB;", self.fun_rows,
            local_labels=[dict(label) for label in FUN_LABELS],
            run_dir=run_dir, **fields)


class StageOrderTest(U19HelperBase):
    def test_declaration_then_caller_with_allow_fb_call(self):
        fake, gx, project = self.open()
        run = os.path.join(self.dir, "run_helper")
        order = []
        decl_kw = {}
        edit_kw = {}
        real_decl = project.add_st_pou
        real_edit = project.edit_ladder

        def spy_decl(*args, **kwargs):
            order.append("declaration")
            decl_kw.update(kwargs)
            decl_kw["_args"] = args
            return real_decl(*args, **kwargs)

        def spy_edit(*args, **kwargs):
            order.append("caller")
            edit_kw.update(kwargs)
            edit_kw["_args"] = args
            return real_edit(*args, **kwargs)

        with mock.patch.object(project, "add_st_pou", side_effect=spy_decl), \
                mock.patch.object(project, "edit_ladder", side_effect=spy_edit):
            result = self._run_fb(project, run_dir=run)

        # (1) declaration first, caller second
        self.assertEqual(order, ["declaration", "caller"])
        self.assertEqual(decl_kw["_args"][0], "FB_E2")
        self.assertEqual(decl_kw["pou_type"], "function_block")
        self.assertIsNone(decl_kw["return_type"])
        self.assertEqual(decl_kw["local_labels"], FB_LABELS)
        self.assertEqual(decl_kw["run_dir"], os.path.join(run, "declaration"))
        self.assertIsNone(decl_kw["token"])
        # (2) the caller stage is edit_ladder(..., allow_fb_call=True) with the
        # FP instance labels, in its own run directory
        self.assertEqual(edit_kw["_args"][0], "ProgPou")
        self.assertEqual(edit_kw["_args"][1], self.fb_rows)
        self.assertTrue(edit_kw["allow_fb_call"])
        self.assertEqual(edit_kw["local_labels"], FB_INSTANCE)
        self.assertEqual(edit_kw["run_dir"], os.path.join(run, "caller"))
        self.assertIsNone(edit_kw.get("token"))

        # the host sees: stage-1 import -> stage-1 rebuild/verify/save -> stage-2
        ops = fake.ops()
        imports = [i for i, op in enumerate(ops) if op == "import_xml"]
        saves = [i for i, op in enumerate(ops) if op == "save"]
        self.assertEqual(len(imports), 2)
        self.assertEqual(len(saves), 2)
        self.assertLess(imports[0], saves[0])
        self.assertLess(saves[0], imports[1])
        self.assertLess(imports[1], saves[1])

        self.assertEqual(result["outcome"], "committed")
        self.assertIs(result["stage1"], result["declaration"])
        self.assertIs(result["stage2"], result["caller"])
        self.assertEqual(result["stage1"]["outcome"], "committed")
        self.assertEqual(result["stage2"]["outcome"], "committed")
        self.assertEqual(result["receipts"]["declaration"], result["stage1"]["receipt"])
        self.assertEqual(result["receipts"]["caller"], result["stage2"]["receipt"])
        self.assertEqual(result["run_dirs"],
                         {"declaration": os.path.join(run, "declaration"),
                          "caller": os.path.join(run, "caller")})

        decl_receipt = state.read_json(result["receipts"]["declaration"])
        caller_receipt = state.read_json(result["receipts"]["caller"])
        self.assertEqual((decl_receipt["op"], decl_receipt["outcome"]),
                         ("add_st_pou", "committed"))
        self.assertEqual((caller_receipt["op"], caller_receipt["outcome"]),
                         ("edit_ladder", "committed"))
        self.assertTrue(all(check["ok"] for check in caller_receipt["checks"]))

        # (3) the two payloads are staged: the declaration payload has only the
        # FB and no call rows; the caller payload has only the caller POU.
        decl_text = _decode_payload(os.path.join(run, "declaration", "payload.xml"))
        caller_text = _decode_payload(os.path.join(run, "caller", "payload.xml"))
        self.assertEqual([p["name"] for p in authoring.list_pous(decl_text)], ["FB_E2"])
        self.assertEqual([p["name"] for p in authoring.list_pous(caller_text)], ["ProgPou"])
        self.assertNotIn("FBCALL", decl_text)
        self.assertNotIn("ProgPou", decl_text)
        self.assertNotIn("FB_E2_1", decl_text)
        self.assertIn("FBCALL FB_E2 (FB_E2_1)", caller_text)
        self.assertNotIn('pouType="functionBlock"', caller_text)

        info = gate.pous(fake.export_text)
        self.assertEqual(sorted(info), ["FB_E2", "ProgPou"])
        self.assertEqual(info["ProgPou"]["ladder"], self.fb_rows)
        self.assertEqual(info["FB_E2"]["st"], "oVal := iVal;")

    def test_token_is_forwarded_to_the_declaration_stage_only(self):
        fake, gx, project = self.open()
        run = os.path.join(self.dir, "run_token")
        seen = []
        real_decl = project.add_st_pou

        def spy_decl(*args, **kwargs):
            seen.append(kwargs.get("token"))
            return real_decl(*args, **kwargs)

        with mock.patch.object(project, "add_st_pou", side_effect=spy_decl), \
                mock.patch.object(project, "edit_ladder") as edit:
            with self.assertRaises(Gx3Error) as ctx:
                self._run_fb(project, run_dir=run, token="tok-u19")
        edit.assert_not_called()
        self.assertEqual(seen, ["tok-u19"])
        # no preview token exists for the declaration run dir -> refused before
        # any import/save; stage 2 never runs
        self.assertEqual(ctx.exception.code, "TOKEN_INVALID")
        self.assertEqual(fake.ops("import_xml"), [])
        self.assertEqual(fake.ops("save"), [])

    def test_token_from_declaration_preview_applies_stage1_then_stage2(self):
        fake, gx, project = self.open()
        run = os.path.join(self.dir, "run_token_ok")
        decl_dir = os.path.join(run, "declaration")
        preview = project.add_st_pou(
            "FB_E2", "oVal := iVal;", pou_type="function_block",
            local_labels=[dict(label) for label in FB_LABELS],
            dry_run=True, run_dir=decl_dir)
        self.assertEqual(preview["outcome"], "preview")
        self.assertTrue(preview["token"])
        with mock.patch.object(project, "edit_ladder",
                               wraps=project.edit_ladder) as edit:
            result = self._run_fb(project, run_dir=run, token=preview["token"])
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(edit.call_count, 1)
        self.assertIsNone(edit.call_args.kwargs.get("token"))
        decl_receipt = state.read_json(result["receipts"]["declaration"])
        self.assertTrue(decl_receipt["token"]["consumed"])
        caller_receipt = state.read_json(result["receipts"]["caller"])
        self.assertNotIn("token", caller_receipt)


class Stage1FailureTest(U19HelperBase):
    def test_stage1_import_failure_skips_stage2_and_saves_nothing(self):
        fake = FakeHost(self.text, self.path, import_errors=1)
        fake, gx, project = self.open(fake)
        before = state.sha256_file(self.path)
        run = os.path.join(self.dir, "run_fail")
        with mock.patch.object(project, "edit_ladder") as edit:
            with self.assertRaises(Gx3Error) as ctx:
                self._run_fb(project, run_dir=run)
        edit.assert_not_called()
        self.assertEqual(ctx.exception.code, "GX_IMPORT_ERRORS")
        self.assertEqual(ctx.exception.stage, "import")
        self.assertEqual(len(fake.ops("import_xml")), 1)
        self.assertEqual(fake.ops("save"), [])
        self.assertEqual(fake.save_count, 0)
        self.assertEqual(state.sha256_file(self.path), before)
        # only the declaration run dir exists; nothing was written for the caller
        self.assertTrue(os.path.isfile(os.path.join(run, "declaration", "receipt.json")))
        self.assertFalse(os.path.exists(os.path.join(run, "caller", "payload.xml")))
        self.assertFalse(os.path.exists(os.path.join(run, "caller", "receipt.json")))
        receipt = state.read_json(os.path.join(run, "declaration", "receipt.json"))
        self.assertEqual(receipt["outcome"], "rejected")
        self.assertEqual(receipt["op"], "add_st_pou")

    def test_stage1_refused_payload_never_imports_or_saves(self):
        # the declaration name already exists -> add_st_pou refuses before any
        # host mutation; stage 2 must not run
        fake, gx, project = self.open()
        before = state.sha256_file(self.path)
        with mock.patch.object(project, "edit_ladder") as edit:
            with self.assertRaises(ValueError) as ctx:
                project.add_st_pou_with_caller(
                    "ProgPou", "x := 1;", self.fb_rows,
                    caller_pou="ProgCaller",
                    caller_labels=[dict(label) for label in FB_INSTANCE],
                    run_dir=os.path.join(self.dir, "run_dup"))
        edit.assert_not_called()
        self.assertIn("already exists", str(ctx.exception))
        self.assertEqual(fake.ops("import_xml"), [])
        self.assertEqual(fake.ops("save"), [])
        self.assertEqual(state.sha256_file(self.path), before)

    def test_stage1_non_committed_outcome_skips_stage2(self):
        fake, gx, project = self.open()
        stub = mock.Mock(return_value={"outcome": "no_op", "receipt": "none",
                                       "run_dir": "none"})
        with mock.patch.object(project, "add_st_pou", stub), \
                mock.patch.object(project, "edit_ladder") as edit:
            with self.assertRaises(Gx3Error) as ctx:
                self._run_fb(project, run_dir=os.path.join(self.dir, "run_noop"))
        edit.assert_not_called()
        self.assertEqual(ctx.exception.code, "STAGE_NOT_COMMITTED")
        self.assertEqual(ctx.exception.stage, "declaration")
        self.assertEqual(ctx.exception.exit_code, EXIT_VERIFY)
        self.assertEqual(ctx.exception.details["outcome"], "no_op")
        self.assertEqual(fake.ops("import_xml"), [])
        self.assertEqual(fake.ops("save"), [])

    def test_stage2_failure_keeps_stage1_receipt_and_publishes_nothing(self):
        # a save failure in the caller stage happens after the declaration
        # committed; the error carries the stage-1 result and no original is
        # overwritten (publish is a separate explicit step this helper never calls)
        copy = os.path.join(self.dir, "copy.gx3")
        shutil.copy2(self.path, copy)
        fake = FakeHost(self.text, copy)
        fake, gx, project = self.open(fake, path=copy)
        before = state.sha256_file(self.path)
        run = os.path.join(self.dir, "run_stage2_fail")
        # let stage 1 commit, then make the host die on the second save
        calls = {"saves": 0}
        real_check = fake.check

        def check(op, allow=(), timeout=None, **fields):
            if op == "save":
                calls["saves"] += 1
                if calls["saves"] == 2:
                    from gxw3ctl.host import HostError
                    raise HostError("host exited during save")
            return real_check(op, allow=allow, timeout=timeout, **fields)

        fake.check = check
        with self.assertRaises(Gx3Error) as ctx:
            self._run_fb(project, run_dir=run)
        self.assertEqual(ctx.exception.code, "OUTCOME_UNKNOWN")
        stage1 = getattr(ctx.exception, "stage1", None)
        self.assertIsNotNone(stage1)
        self.assertEqual(stage1["outcome"], "committed")
        self.assertTrue(os.path.isfile(stage1["receipt"]))
        self.assertEqual(state.read_json(stage1["receipt"])["outcome"], "committed")
        self.assertEqual(ctx.exception.declaration["receipt"], stage1["receipt"])
        self.assertEqual(ctx.exception.details.get("stage1_outcome"), "committed")
        self.assertEqual(ctx.exception.details.get("stage1_receipt"), stage1["receipt"])
        # the declaration run dir has its committed receipt; the caller dir has
        # an outcome_unknown receipt (stage 2 stopped at save)
        caller_receipt = state.read_json(os.path.join(run, "caller", "receipt.json"))
        self.assertEqual(caller_receipt["outcome"], "outcome_unknown")
        # nothing was published: the other project file is byte-identical
        self.assertEqual(state.sha256_file(self.path), before)


class FunReturnTypeTest(U19HelperBase):
    def test_fun_declaration_then_fun_call_caller(self):
        fake, gx, project = self.open()
        run = os.path.join(self.dir, "run_fun")
        order = []
        decl_kw = {}
        edit_kw = {}
        real_decl = project.add_st_pou
        real_edit = project.edit_ladder

        def spy_decl(*args, **kwargs):
            order.append("declaration")
            decl_kw.update(kwargs)
            decl_kw["_args"] = args
            return real_decl(*args, **kwargs)

        def spy_edit(*args, **kwargs):
            order.append("caller")
            edit_kw.update(kwargs)
            edit_kw["_args"] = args
            return real_edit(*args, **kwargs)

        with mock.patch.object(project, "add_st_pou", side_effect=spy_decl), \
                mock.patch.object(project, "edit_ladder", side_effect=spy_edit):
            result = self._run_fun(project, run_dir=run)

        self.assertEqual(order, ["declaration", "caller"])
        # (4) FUN support: pou_type/return_type pass through to add_st_pou
        self.assertEqual(decl_kw["pou_type"], "function")
        self.assertEqual(decl_kw["return_type"], "INT")
        self.assertEqual(decl_kw["local_labels"], FUN_LABELS)
        self.assertTrue(edit_kw["allow_fb_call"])
        self.assertEqual(edit_kw["_args"][1], self.fun_rows)
        self.assertEqual(edit_kw["local_labels"], [])
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(result["stage1"]["outcome"], "committed")
        self.assertEqual(result["stage2"]["outcome"], "committed")

        decl_text = _decode_payload(os.path.join(run, "declaration", "payload.xml"))
        caller_text = _decode_payload(os.path.join(run, "caller", "payload.xml"))
        # E2b: the function declaration uses the <returnType><INT/></returnType>
        # child-element form (the text form failed live with 0x1903), with
        # isEnEno="false" and the FUNFILE/function folder
        flat = decl_text.replace(" />", "/>")
        self.assertIn("<returnType><INT/></returnType>", flat)
        root = ET.fromstring(decl_text.lstrip("\ufeff"))
        pou = root.find(".//" + NS + "pou[@name='F_Add']")
        self.assertEqual(pou.get("pouType"), "function")
        rt = pou.find("./" + NS + "interface/" + NS + "returnType")
        self.assertEqual([child.tag.rsplit("}", 1)[-1] for child in rt], ["INT"])
        self.assertIsNone(rt.text or None)
        self.assertEqual(pou.find(".//" + NS + "pouProperties").get("isEnEno"), "false")
        self.assertEqual(pou.find(".//" + NS + "pouFolder").get("name"), "FUNFILE")
        folder = root.find(".//" + NS + "projectFolders/" + NS + "folder")
        self.assertEqual((folder.get("name"), folder.get("type")), ("FUNFILE", "function"))
        self.assertEqual([p["name"] for p in authoring.list_pous(decl_text)], ["F_Add"])
        self.assertNotIn("FUNCALL", decl_text)

        # caller payload: only ProgPou, FUNCALL rows, no declaration
        self.assertEqual([p["name"] for p in authoring.list_pous(caller_text)], ["ProgPou"])
        self.assertNotIn("returnType", caller_text)
        self.assertNotIn('pouType="function"', caller_text)
        self.assertIn("FUNCALL F_Add", caller_text)
        self.assertEqual(gate.pous(caller_text)["ProgPou"]["ladder"], self.fun_rows)

        info = gate.pous(fake.export_text)
        self.assertEqual(sorted(info), ["F_Add", "ProgPou"])
        self.assertEqual(info["ProgPou"]["ladder"], self.fun_rows)
        self.assertEqual(info["F_Add"]["st"], "F_Add := inA + inB;")
        self.assertEqual(info["F_Add"]["interface"].get("inputVars"), ["inA", "inB"])

    def test_function_without_return_type_fails_before_caller_stage(self):
        fake, gx, project = self.open()
        with mock.patch.object(project, "edit_ladder") as edit:
            with self.assertRaises(ValueError) as ctx:
                self._run_fun(project, run_dir=os.path.join(self.dir, "run_no_rt"),
                              return_type=None)
        edit.assert_not_called()
        self.assertIn("return_type", str(ctx.exception))
        self.assertEqual(fake.ops("import_xml"), [])
        self.assertEqual(fake.ops("save"), [])

    def test_bad_arguments_are_refused_before_any_host_call(self):
        fake, gx, project = self.open()
        before = fake.ops()
        with self.assertRaises(ValueError):
            project.add_st_pou_with_caller(
                "FB_X", "oVal := iVal;", self.fb_rows, pou_type="program",
                run_dir=os.path.join(self.dir, "run_bad_type"))
        with self.assertRaises(ValueError):
            project.add_st_pou_with_caller(
                "ProgPou", "x := 1;", self.fb_rows, caller_pou="ProgPou",
                run_dir=os.path.join(self.dir, "run_bad_caller"))
        with self.assertRaises(ValueError):
            project.add_st_pou_with_caller(
                "FB_X", "oVal := iVal;", [], local_labels=[dict(x) for x in FB_LABELS],
                run_dir=os.path.join(self.dir, "run_no_rows"))
        self.assertEqual(fake.ops(), before)

    def test_caller_instructions_must_be_a_list_of_strings(self):
        # F1 negative test: a bare string used to be iterated character by
        # character and a list of read_ladder row dicts was committed as their
        # repr (stage 1 then committed, stage 2 build failed).  Both are now
        # refused as INVALID_INPUT before the declaration stage runs.
        fake, gx, project = self.open()
        before = fake.ops()
        bad_inputs = (
            "LD X0\nOUT M0\nEND",
            [{"step": 0, "content": "LD X0"}, {"step": 1, "content": "OUT M0"}],
        )
        for bad in bad_inputs:
            with self.subTest(bad=type(bad).__name__):
                with self.assertRaises(Gx3Error) as ctx:
                    project.add_st_pou_with_caller(
                        "FB_Str", "oVal := iVal;", bad,
                        local_labels=[dict(label) for label in FB_LABELS],
                        run_dir=os.path.join(self.dir, "run_str_%s"
                                             % type(bad).__name__))
                self.assertEqual(ctx.exception.code, "INVALID_INPUT")
                self.assertIsInstance(ctx.exception, ValueError)
                self.assertFalse(hasattr(ctx.exception, "stage1"))
        # no host call at all: no declaration import, no save, no export
        self.assertEqual(fake.ops(), before)
        self.assertEqual(fake.ops("import_xml"), [])
        self.assertEqual(fake.ops("save"), [])
        # the corruption the guard prevents: list("LD X0\nOUT M0\nEND") would
        # have been committed row by row as single characters
        self.assertEqual(
            [c for c in "LD X0\nOUT M0\nEND" if c.strip()],
            ["L", "D", "X", "0", "O", "U", "T", "M", "0", "E", "N", "D"])
        # a list of strings is still accepted (existing staged path)
        result = self._run_fb(project, run_dir=os.path.join(self.dir, "run_ok"))
        self.assertEqual(result["outcome"], "committed")


class CallerLabelsTest(U19HelperBase):
    def test_caller_labels_in_stage2_payload_readback_and_export(self):
        fake, gx, project = self.open()
        run = os.path.join(self.dir, "run_labels")
        result = self._run_fb(project, run_dir=run)
        self.assertEqual(result["stage2"]["outcome"], "committed")
        caller_text = _decode_payload(os.path.join(run, "caller", "payload.xml"))
        root = ET.fromstring(caller_text.lstrip("\ufeff"))
        pou = root.find(".//" + NS + "pou[@name='ProgPou']")
        var = pou.find("./" + NS + "interface/" + NS + "localVars/"
                       + NS + "variable[@name='FB_E2_1']")
        self.assertIsNotNone(var)
        self.assertEqual(var.find(".//" + NS + "derived").get("name"), "FB_E2")
        line = var.find(".//" + NS + "variableLineNumber")
        self.assertEqual(line.get("number"), "1")
        checks = {check["name"]: check for check in result["stage2"]["checks"]}
        self.assertTrue(checks["labels_ProgPou_present"]["ok"])
        self.assertEqual(checks["labels_ProgPou_present"]["got"], [])
        info = gate.pous(fake.export_text)
        self.assertEqual(info["ProgPou"]["interface"].get("localVars"), ["FB_E2_1"])
        # the declaration POU's interface is untouched by the caller import
        self.assertEqual(info["FB_E2"]["interface"],
                         {"inputVars": ["iVal"], "outputVars": ["oVal"]})


class RunDirTest(U19HelperBase):
    def test_run_dir_uses_distinct_stage_subdirs(self):
        fake, gx, project = self.open()
        run = os.path.join(self.dir, "run_split")
        result = self._run_fb(project, run_dir=run)
        decl_dir = result["run_dirs"]["declaration"]
        caller_dir = result["run_dirs"]["caller"]
        self.assertEqual(decl_dir, os.path.join(run, "declaration"))
        self.assertEqual(caller_dir, os.path.join(run, "caller"))
        self.assertNotEqual(decl_dir, caller_dir)
        for directory in (decl_dir, caller_dir):
            self.assertTrue(os.path.isdir(directory))
            self.assertTrue(os.path.isfile(os.path.join(directory, "receipt.json")))
            self.assertTrue(os.path.isfile(os.path.join(directory, "payload.xml")))
            self.assertTrue(os.path.isfile(os.path.join(directory, "export_after.xml")))
        # neither stage wrote its receipt at the shared base dir
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        self.assertFalse(os.path.exists(os.path.join(run, "payload.xml")))

    def test_default_run_dir_does_not_collide(self):
        fake, gx, project = self.open()
        result = self._run_fb(project)
        decl_dir = result["run_dirs"]["declaration"]
        caller_dir = result["run_dirs"]["caller"]
        self.assertNotEqual(decl_dir, caller_dir)
        for directory in (decl_dir, caller_dir):
            self.assertTrue(os.path.isfile(os.path.join(directory, "receipt.json")))
        self.assertEqual(state.read_json(result["receipts"]["declaration"])["outcome"],
                         "committed")
        self.assertEqual(state.read_json(result["receipts"]["caller"])["outcome"],
                         "committed")

    def test_project_default_run_dir_gets_stage_subdirs(self):
        copy = os.path.join(self.dir, "proj_copy.gx3")
        shutil.copy2(self.path, copy)
        fake = FakeHost(self.text, copy)
        fake, gx, project = self.open(fake, path=copy)
        base = os.path.join(self.dir, "project_run")
        project.run_dir = base
        result = self._run_fb(project)
        self.assertEqual(result["run_dirs"]["declaration"], os.path.join(base, "declaration"))
        self.assertEqual(result["run_dirs"]["caller"], os.path.join(base, "caller"))
        self.assertTrue(os.path.isfile(os.path.join(base, "declaration", "receipt.json")))
        self.assertTrue(os.path.isfile(os.path.join(base, "caller", "receipt.json")))


class GoldenPayloadShapeTest(U19HelperBase):
    def test_golden_fun_declaration_pou_shape(self):
        fake, gx, project = self.open()
        run = os.path.join(self.dir, "run_golden_fun")
        result = self._run_fun(project, run_dir=run)
        self.assertEqual(result["outcome"], "committed")
        decl_text = _decode_payload(os.path.join(run, "declaration", "payload.xml"))
        # golden: the whole declaration POU is locked to the verified E2b shape
        # (compared as a namespace-URI-aware tree: the serialized prefix for
        # xhtml depends on other tests' ET.register_namespace calls)
        self.assertEqual(_canon(ET.fromstring(_pou_xml(decl_text, "F_Add"))),
                         _canon(ET.fromstring(_fixture("u19_fun_decl_pou.xml"))))
        # explicit checks so a future snapshot edit cannot silently lose them
        flat = decl_text.replace(" />", "/>")
        self.assertIn("<returnType><INT/></returnType>", flat)
        root = ET.fromstring(decl_text.lstrip("\ufeff"))
        pou = root.find(".//" + NS + "pou[@name='F_Add']")
        rt = pou.find("./" + NS + "interface/" + NS + "returnType")
        self.assertIsNone(rt.text or None)
        self.assertEqual([child.tag.rsplit("}", 1)[-1] for child in rt], ["INT"])
        self.assertEqual(pou.find(".//" + NS + "pouProperties").get("isEnEno"), "false")
        # the declaration stage never carries the caller / call rows
        self.assertEqual([p["name"] for p in authoring.list_pous(decl_text)], ["F_Add"])
        for needle in ("FUNCALL", "F_Add OUT:INT", "ProgPou"):
            self.assertNotIn(needle, decl_text)

    def test_golden_caller_payloads_hold_only_the_caller(self):
        # FB (E2): declaration stage only FB_E2; caller stage only ProgPou with
        # the exact verified 14-row FBCALL block
        fake, gx, project = self.open()
        run = os.path.join(self.dir, "run_golden_fb")
        fb_result = self._run_fb(project, run_dir=run)
        self.assertEqual(fb_result["outcome"], "committed")
        decl_text = _decode_payload(os.path.join(run, "declaration", "payload.xml"))
        caller_text = _decode_payload(os.path.join(run, "caller", "payload.xml"))
        self.assertEqual([p["name"] for p in authoring.list_pous(decl_text)], ["FB_E2"])
        self.assertEqual([p["name"] for p in authoring.list_pous(caller_text)], ["ProgPou"])
        self.assertNotIn("FBCALL", decl_text)
        self.assertNotIn("FB_E2_1", decl_text)
        self.assertIn("FBCALL FB_E2 (FB_E2_1)", caller_text)
        self.assertNotIn('pouType="functionBlock"', caller_text)
        self.assertEqual(gate.pous(caller_text)["ProgPou"]["ladder"], self.fb_rows)

        # FUN (E2b): same staging, FUNCALL rows with no declaration in the
        # caller payload
        copy = os.path.join(self.dir, "fun_copy.gx3")
        shutil.copy2(self.path, copy)
        fake2 = FakeHost(self.text, copy)
        fake2, gx2, project2 = self.open(fake2, path=copy)
        run2 = os.path.join(self.dir, "run_golden_fun")
        fun_result = self._run_fun(project2, run_dir=run2)
        self.assertEqual(fun_result["outcome"], "committed")
        fun_decl = _decode_payload(os.path.join(run2, "declaration", "payload.xml"))
        fun_caller = _decode_payload(os.path.join(run2, "caller", "payload.xml"))
        self.assertEqual([p["name"] for p in authoring.list_pous(fun_decl)], ["F_Add"])
        self.assertEqual([p["name"] for p in authoring.list_pous(fun_caller)], ["ProgPou"])
        self.assertNotIn("FUNCALL", fun_decl)
        self.assertNotIn("returnType", fun_caller)
        self.assertIn("FUNCALL F_Add", fun_caller)
        self.assertEqual(gate.pous(fun_caller)["ProgPou"]["ladder"], self.fun_rows)


class SameImportGuardTest(U19HelperBase):
    def test_same_import_fbcall_list_is_refused(self):
        # validator guard: a same-import ladder list with FBCALL is an error
        problems = validators.validate_instructions(self.fb_rows, kind="program")
        self.assertEqual([p["code"] for p in problems], ["fb_call_in_ladder_list"])
        # authoring guard: the caller builder refuses by default and only the
        # explicit staged opt-in (allow_fb_call=True) accepts the block rows
        with self.assertRaises(ValueError) as ctx:
            authoring.build_pou_update_import(self.text, "ProgPou", self.fb_rows)
        self.assertIn("FBCALL", str(ctx.exception))
        staged = authoring.build_pou_update_import(
            self.text, "ProgPou", self.fb_rows, allow_fb_call=True)
        self.assertEqual([p["name"] for p in authoring.list_pous(
            staged.decode("utf-16"))], ["ProgPou"])
        # a new ladder FB declaration carrying FBCALL rows is refused too
        with self.assertRaises(ValueError):
            authoring.build_ladder_fb_import(
                self.text, "FB_Same", self.fb_rows,
                local_labels=[dict(label) for label in FB_LABELS])
        with self.assertRaises(ValueError):
            authoring.build_import(self.text, {"pous": [{
                "name": "FB_Same", "pou_type": "function_block", "language": "ladder",
                "local_labels": [dict(label) for label in FB_LABELS],
                "instructions": self.fb_rows}]})
        # the same import document (declaration + caller merged) is what the
        # helper avoids: its own stage-1 payload never contains FBCALL rows,
        # and merging the declaration into the caller payload is not a builder
        # the helper can reach.
        decl = authoring.build_import(self.text, {"pous": [{
            "name": "FB_E2", "pou_type": "function_block", "language": "st",
            "local_labels": [dict(label) for label in FB_LABELS],
            "st_text": "oVal := iVal;"}]})
        decl_text = decl.decode("utf-16")
        self.assertNotIn("FBCALL", decl_text)
        # a caller payload built with the staged opt-in stays caller-only: the
        # declaration is never merged back into it
        staged_text = staged.decode("utf-16")
        self.assertEqual([p["name"] for p in authoring.list_pous(staged_text)],
                         ["ProgPou"])
        self.assertNotIn('pouType="functionBlock"', staged_text)
        merged = merge_export(self.text, decl_text)
        self.assertEqual(sorted(p["name"] for p in authoring.list_pous(merged)),
                         ["FB_E2", "ProgPou"])

    def test_same_import_funcall_list_is_refused(self):
        problems = validators.validate_instructions(self.fun_rows, kind="program")
        self.assertEqual([p["code"] for p in problems], ["fb_call_in_ladder_list"])
        with self.assertRaises(ValueError) as ctx:
            authoring.build_pou_update_import(self.text, "ProgPou", self.fun_rows)
        self.assertIn("FUNCALL", str(ctx.exception))
        with self.assertRaises(ValueError):
            authoring.build_ladder_fb_import(
                self.text, "FB_FunCall", self.fun_rows,
                local_labels=[dict(label) for label in FB_LABELS])
        # a FUN declaration with no return_type is refused (E2b first live fail)
        with self.assertRaises(ValueError):
            authoring.build_import(self.text, {"pous": [{
                "name": "F_Bad", "pou_type": "function", "language": "st",
                "local_labels": [dict(label) for label in FUN_LABELS],
                "st_text": "F_Bad := inA + inB;"}]})
        # the E2b text-form return type is not what build_import emits
        decl = authoring.build_import(self.text, {"pous": [{
            "name": "F_Add", "pou_type": "function", "language": "st",
            "return_type": "INT",
            "local_labels": [dict(label) for label in FUN_LABELS],
            "st_text": "F_Add := inA + inB;"}]})
        self.assertNotIn("<returnType>INT</returnType>", decl.decode("utf-16"))


if __name__ == "__main__":
    unittest.main()
