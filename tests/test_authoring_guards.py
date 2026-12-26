"""Guard tests for the ladder authoring entry points (review fixes F1/F2/F5).

All offline: the fake host records every op and merges payloads into its
export text, so a refusal can be asserted to make no host call at all or -- for
the validation refusal that needs the export to know the POU kind/labels -- to
stop before ``import_xml`` / ``rebuild`` / ``save``.

F1 -- ``instructions`` must be a list of instruction strings.  Before the
guard, ``Project.add_st_pou_with_caller(..., "LD X0\\nOUT M0\\nEND")`` iterated
the string character by character and committed ``["L", "D", "X", "0", "O",
"U", "T", "M", "0", "E", "N", "D", "END"]``, and a list of ``read_ladder`` row
dicts committed their ``repr`` (``"{'step': 0, 'content': 'LD X0'}"``) -- both
verified with ``%TEMP%\\cr_repro2.py`` before the fix.  The same shape reached
``set_ladder``, ``write_ladder``, ``edit_ladder``, ``add_ladder_pou``,
``build_import`` (ladder POU spec) and ``build_pou_update_import``.  Now every
one of them refuses with ``INVALID_INPUT``.

F2 -- ``write_ladder`` / ``edit_ladder`` run ``validators.validate_instructions``
before any import: unclosed FB/FUN blocks, bad pin rows, pin names that are
instruction mnemonics, the same-import FBCALL/FUNCALL guard and an FBCALL
instance label that is not declared are returned as ``VALIDATION_FAILED`` with
the findings under ``details["findings"]`` and nothing is imported.

F5 -- ``build_pou_update_import`` forwarded no ``local_labels`` to
``validate_instructions``, so ``fb_call_label_undeclared`` could never fire in
the authoring path (``%TEMP%\\cr_repro4.py``: an FBCALL of an undeclared
instance was accepted).  It now forwards the complete declared set (POU
interface labels + project global labels + the labels the update adds) when a
label list is supplied, including an empty one; ``local_labels=None`` (the
default) keeps the old unchecked behaviour for callers without label data.
"""
from __future__ import annotations

import os
import shutil
import unittest

try:
    from .fakes.host import FakeHost, merge_export
    from .helpers import fixture_text, make_gx, temp_project, temp_state
except ImportError:  # discovery with -s tests
    from fakes.host import FakeHost, merge_export
    from helpers import fixture_text, make_gx, temp_project, temp_state

from gxw3ctl import authoring, gate, validators
from gxw3ctl.errors import Gx3Error

FB_LABELS = [{"name": "iVal", "data_type": "BOOL", "class": "VAR_INPUT"},
             {"name": "oVal", "data_type": "BOOL", "class": "VAR_OUTPUT"}]
FB_DECL = {"name": "FB_E2", "pou_type": "function_block", "language": "st",
           "local_labels": [dict(label) for label in FB_LABELS],
           "st_text": "oVal := iVal;"}
FB_INSTANCE = [{"name": "FB_E2_1", "data_type": "FB_E2", "class": "VAR"}]
# E2 golden FB caller block (tests/fixtures/u19_caller_fb_rows.txt shape).
FB_ROWS = [";*;FB BLK START", "LD SM400", "OUT FB_E2_1.EN", "LD X0",
           "OUT FB_E2_1.iVal", "FBCALL FB_E2 (FB_E2_1)", "EN IN:BOOL",
           "iVal IN:BOOL", "ENO OUT:BOOL", "oVal OUT:BOOL", ";*;FB BLK END",
           "LD FB_E2_1.oVal", "OUT M0", "END"]
# FB block with a pin row that is not "<name> IN:<TYPE>".
BAD_PIN_ROWS = [";*;FB BLK START", "LD SM400", "OUT FB_E2_1.EN", "LD X0",
                "OUT FB_E2_1.iVal", "FBCALL FB_E2 (FB_E2_1)", "EN IN BOOL",
                "iVal IN:BOOL", "ENO OUT:BOOL", "oVal OUT:BOOL",
                ";*;FB BLK END", "LD FB_E2_1.oVal", "OUT M0", "END"]
# FB block with a pin whose name is a ladder instruction mnemonic (0x1AA0).
MNEMONIC_PIN_ROWS = [";*;FB BLK START", "LD SM400", "OUT FB_E2_1.EN", "LD X0",
                     "OUT FB_E2_1.iVal", "FBCALL FB_E2 (FB_E2_1)", "EN IN:BOOL",
                     "iVal IN:BOOL", "ENO OUT:BOOL", "sum OUT:INT",
                     ";*;FB BLK END", "LD FB_E2_1.oVal", "OUT M0", "END"]
# FUN block that is never closed.
UNCLOSED_ROWS = [";*;FUN BLK START", "LD TRUE", "MOV K3 inA", "FUNCALL F_Add",
                 "inA IN:INT", "inB IN:INT", "F_Add OUT:INT", "LD TRUE",
                 "MOV F_Add D0", "LD SM400", "OUT M0", "END"]
PLAIN_ROWS = ["LD X0", "OUT M0", "END"]
# E4a comment rows at rung boundaries (valid, must stay accepted).
COMMENT_ROWS = [";* comment before first rung", "LD X0", "OUT M0",
                ";* comment before second rung", "LD X1", "OUT M1", "END"]


def _codes(exc):
    return [finding["code"] for finding in (getattr(exc, "details", None) or {})
            .get("findings", [])]


class _Base(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))
        self.text = fixture_text()

    def decode(self, payload):
        raw = payload if isinstance(payload, bytes) else payload.encode("utf-16")
        return raw.decode("utf-16")

    def rich_export(self):
        """Fixture export + FB_E2 declaration + ProgPou local label FB_E2_1.

        This is the shape the staged helper reaches after stage 1: the caller
        POU already declares the FB instance the FBCALL block calls.
        """
        decl = self.decode(authoring.build_import(self.text, {"pous": [FB_DECL]}))
        base = merge_export(self.text, decl)
        updated = self.decode(authoring.build_pou_update_import(
            base, "ProgPou", PLAIN_ROWS, [dict(label) for label in FB_INSTANCE]))
        return merge_export(base, updated)


class InstructionRowsShapeTest(_Base):
    def test_list_and_tuple_of_strings_are_normalised(self):
        self.assertEqual(authoring.instruction_rows([" LD X0 ", "", "  ", "OUT M0"]),
                         ["LD X0", "OUT M0"])
        self.assertEqual(authoring.instruction_rows(("LD X0", "OUT M0")),
                         ["LD X0", "OUT M0"])
        self.assertEqual(authoring.instruction_rows([]), [])

    def test_bare_string_is_refused(self):
        raw = "LD X0\nOUT M0\nEND"
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            authoring.instruction_rows(raw)
        exc = ctx.exception
        self.assertIsInstance(exc, ValueError)
        self.assertIsInstance(exc, Gx3Error)
        self.assertEqual(exc.code, "INVALID_INPUT")
        self.assertIn("list of instruction strings", str(exc))
        # what the old code did: list(a str) -> one row per character
        self.assertEqual([c for c in raw if c.strip()],
                         ["L", "D", "X", "0", "O", "U", "T", "M", "0", "E", "N", "D"])

    def test_read_ladder_row_dicts_are_refused_with_a_hint(self):
        rows = [{"step": 0, "content": "LD X0"}, {"step": 1, "content": "OUT M0"}]
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            authoring.instruction_rows(rows)
        self.assertEqual(ctx.exception.code, "INVALID_INPUT")
        message = str(ctx.exception)
        self.assertIn("[0]", message)
        self.assertIn("dict", message)
        self.assertIn("row['content']", message)
        # the old code committed str(dict): the repr shown in cr_repro2 output
        self.assertEqual(str(rows[0]), "{'step': 0, 'content': 'LD X0'}")
        # a mixed list is refused at the offending index
        with self.assertRaises(authoring.InstructionRefused) as ctx2:
            authoring.instruction_rows(["LD X0", {"content": "OUT M0"}])
        self.assertIn("[1]", str(ctx2.exception))

    def test_non_list_containers_are_refused(self):
        for bad in (None, 42, {"content": "LD X0"}, b"LD X0", iter(["LD X0"])):
            with self.subTest(bad=type(bad).__name__):
                with self.assertRaises(authoring.InstructionRefused) as ctx:
                    authoring.instruction_rows(bad)
                self.assertEqual(ctx.exception.code, "INVALID_INPUT")


class AuthoringEntryPointsShapeTest(_Base):
    def test_set_ladder_refuses_bare_string_and_row_dicts(self):
        for bad in ("LD X0\nOUT M0\nEND",
                    [{"step": 0, "content": "LD X0"},
                     {"step": 1, "content": "OUT M0"}]):
            with self.subTest(bad=type(bad).__name__):
                with self.assertRaises(authoring.InstructionRefused) as ctx:
                    authoring.set_ladder(self.text, "ProgPou", bad)
                self.assertEqual(ctx.exception.code, "INVALID_INPUT")
        # a list of strings still replaces the body
        after = authoring.set_ladder(self.text, "ProgPou", ["LD X0", "OUT M0"])
        self.assertEqual(gate.pous(after)["ProgPou"]["ladder"],
                         ["LD X0", "OUT M0", "END"])

    def test_build_pou_update_import_refuses_bare_string_and_row_dicts(self):
        for bad in ("LD X0\nOUT M0\nEND",
                    [{"step": 0, "content": "LD X0"},
                     {"step": 1, "content": "OUT M0"}]):
            with self.subTest(bad=type(bad).__name__):
                with self.assertRaises(authoring.InstructionRefused) as ctx:
                    authoring.build_pou_update_import(self.text, "ProgPou", bad)
                self.assertEqual(ctx.exception.code, "INVALID_INPUT")
                self.assertIn("instruction string", str(ctx.exception))
        payload_text = self.decode(authoring.build_pou_update_import(
            self.text, "ProgPou", ["LD X0", "OUT M0", "END"]))
        self.assertEqual(gate.pous(payload_text)["ProgPou"]["ladder"], PLAIN_ROWS)

    def test_build_ladder_fb_import_refuses_bare_string_and_row_dicts(self):
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            authoring.build_ladder_fb_import(self.text, "FB_Str", "LD X0")
        self.assertEqual(ctx.exception.code, "INVALID_INPUT")
        with self.assertRaises(authoring.InstructionRefused) as ctx2:
            authoring.build_ladder_fb_import(
                self.text, "FB_Dict", [{"content": "LD X0"}])
        self.assertEqual(ctx2.exception.code, "INVALID_INPUT")
        payload = authoring.build_ladder_fb_import(
            self.text, "FB_Ok", ["LD LampIn", "OUT LampOut"],
            local_labels=[{"name": "LampIn", "data_type": "BOOL", "class": "VAR_INPUT"},
                          {"name": "LampOut", "data_type": "BOOL", "class": "VAR_OUTPUT"}])
        self.assertIn("FB_Ok", [p["name"] for p in authoring.list_pous(
            self.decode(payload))])

    def test_build_import_ladder_spec_refuses_bare_string_and_row_dicts(self):
        spec = {"name": "FB_Ld", "pou_type": "function_block",
                "language": "ladder", "local_labels": [dict(label) for label in FB_LABELS]}
        for bad in ("LD X0", [{"content": "LD X0"}]):
            with self.subTest(bad=type(bad).__name__):
                with self.assertRaises(authoring.InstructionRefused) as ctx:
                    authoring.build_import(self.text, {"pous": [dict(spec, instructions=bad)]})
                self.assertEqual(ctx.exception.code, "INVALID_INPUT")
        # program spec too (the ST/FB callers share the same _new_pou path)
        with self.assertRaises(authoring.InstructionRefused) as ctx2:
            authoring.build_import(self.text, {"pous": [{
                "name": "FB_Ld", "pou_type": "function_block",
                "language": "ladder", "instructions": {}}]})
        self.assertEqual(ctx2.exception.code, "INVALID_INPUT")
        ok = authoring.build_import(self.text, {"pous": [dict(
            spec, instructions=["LD LampIn", "OUT LampOut"])]})
        self.assertEqual(gate.pous(self.decode(ok))["FB_Ld"]["ladder"],
                         ["LD LampIn", "OUT LampOut"])

    def test_build_st_and_build_pou_wrappers_stay_unchanged(self):
        # ST callers never carried instructions; the wrappers still build
        payload = authoring.build_st_pou_import(self.text, [dict(
            FB_DECL, name="FB_St", st_text="oVal := iVal;")])
        self.assertEqual([p["name"] for p in authoring.list_pous(
            self.decode(payload))], ["FB_St"])
        # a ladder spec through build_pou_import is guarded the same way
        with self.assertRaises(authoring.InstructionRefused):
            authoring.build_pou_import(self.text, [{
                "name": "FB_Wrap", "pou_type": "function_block",
                "language": "ladder", "instructions": "LD X0"}])


class HostEntryPointShapeTest(_Base):
    """F1 at the Project entry points: refusal before any host call."""

    def setUp(self):
        super().setUp()
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.fake = FakeHost(self.text, self.path)
        self.gx = make_gx(self.fake)
        self.project = self.gx.open(self.path)

    def _assert_refused_without_host_calls(self, call, where):
        before = list(self.fake.ops())
        with self.assertRaises(Gx3Error) as ctx:
            call()
        exc = ctx.exception
        self.assertEqual(exc.code, "INVALID_INPUT", where)
        self.assertIsInstance(exc, ValueError, where)
        self.assertIn("instruction string", str(exc), where)
        self.assertEqual(self.fake.ops(), before, "%s touched the host" % where)
        return exc

    def test_add_st_pou_with_caller_refuses_before_stage1(self):
        # pre-fix (cr_repro2.py): stage 1 committed, and the caller body was
        # the character-iterated string; a dict list committed their reprs
        bad_inputs = (
            "LD X0\nOUT M0\nEND",
            [{"step": 0, "content": "LD X0"}, {"step": 1, "content": "OUT M0"}],
        )
        for bad in bad_inputs:
            with self.subTest(bad=type(bad).__name__):
                run = os.path.join(self.dir, "run_%s" % type(bad).__name__)
                self._assert_refused_without_host_calls(
                    lambda: self.project.add_st_pou_with_caller(
                        "FB_Str", "oVal := iVal;", bad,
                        local_labels=[dict(label) for label in FB_LABELS], run_dir=run),
                    "add_st_pou_with_caller")
                self.assertEqual(self.fake.ops("import_xml"), [])
                self.assertEqual(self.fake.ops("save"), [])
                self.assertFalse(os.path.isdir(os.path.join(run, "declaration")))
                self.assertFalse(os.path.isdir(os.path.join(run, "caller")))
                info = gate.pous(self.fake.export_text)
                self.assertNotIn("FB_Str", info)
                # the fixture program body is untouched (just END)
                self.assertEqual(info["ProgPou"]["ladder"], ["END"])

    def test_write_ladder_refuses_bare_string_and_row_dicts_before_any_host_op(self):
        for bad in ("LD X0\nOUT M0\nEND", [{"step": 0, "content": "LD X0"}]):
            with self.subTest(bad=type(bad).__name__):
                self._assert_refused_without_host_calls(
                    lambda: self.project.write_ladder(
                        "ProgPou", bad, run_dir=os.path.join(self.dir, "wl")),
                    "write_ladder")

    def test_edit_ladder_refuses_bare_string_and_row_dicts_before_any_host_op(self):
        for bad in ("LD X0\nOUT M0\nEND", [{"step": 0, "content": "LD X0"}]):
            with self.subTest(bad=type(bad).__name__):
                self._assert_refused_without_host_calls(
                    lambda: self.project.edit_ladder(
                        "ProgPou", bad, run_dir=os.path.join(self.dir, "el")),
                    "edit_ladder")

    def test_add_ladder_pou_refuses_bare_string_and_row_dicts(self):
        for bad in ("LD X0", [{"step": 0, "content": "LD X0"}]):
            with self.subTest(bad=type(bad).__name__):
                self._assert_refused_without_host_calls(
                    lambda: self.project.add_ladder_pou(
                        "FB_Bad", bad, local_labels=[dict(label) for label in FB_LABELS],
                        run_dir=os.path.join(self.dir, "al")),
                    "add_ladder_pou")

    def test_apply_model_ladder_spec_refuses_bare_string_and_row_dicts(self):
        for bad in ("LD X0", [{"content": "LD X0"}]):
            with self.subTest(bad=type(bad).__name__):
                model = {"pous": [{"name": "FB_Model", "pou_type": "function_block",
                                   "language": "ladder",
                                   "local_labels": [dict(label) for label in FB_LABELS],
                                   "instructions": bad}]}
                before_imports = len(self.fake.ops("import_xml"))
                before_saves = len(self.fake.ops("save"))
                with self.assertRaises(Gx3Error) as ctx:
                    self.project.apply_model(model,
                                             run_dir=os.path.join(self.dir, "am"))
                self.assertEqual(ctx.exception.code, "INVALID_INPUT")
                self.assertEqual(len(self.fake.ops("import_xml")), before_imports)
                self.assertEqual(len(self.fake.ops("save")), before_saves)
                self.assertNotIn("FB_Model", gate.pous(self.fake.export_text))

    def test_valid_ladder_body_still_commits(self):
        result = self.project.write_ladder("ProgPou", PLAIN_ROWS)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(gate.pous(self.fake.export_text)["ProgPou"]["ladder"], PLAIN_ROWS)
        self.assertEqual(len(self.fake.ops("import_xml")), 1)


class WriteLadderValidationTest(_Base):
    """F2: write_ladder runs validators.validate_instructions before importing."""

    def setUp(self):
        super().setUp()
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.fake = FakeHost(self.text, self.path)
        self.gx = make_gx(self.fake)
        self.project = self.gx.open(self.path)

    def _refused(self, rows, *, allow_fb_call=False):
        before = self.fake.export_text
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            self.project.write_ladder("ProgPou", rows, allow_fb_call=allow_fb_call)
        exc = ctx.exception
        self.assertEqual(exc.code, "VALIDATION_FAILED")
        self.assertEqual(exc.stage, "validate")
        self.assertIsInstance(exc, ValueError)
        self.assertIsInstance(exc, Gx3Error)
        details = exc.details
        self.assertEqual(details["where"], "write_ladder")
        self.assertEqual(details["pou"], "ProgPou")
        self.assertTrue(details["findings"])
        # no commit: no import, rebuild or save; project text untouched
        self.assertEqual(self.fake.ops("import_xml"), [])
        self.assertEqual(self.fake.ops("rebuild"), [])
        self.assertEqual(self.fake.ops("save"), [])
        self.assertEqual(self.fake.export_text, before)
        return exc

    def test_unclosed_block_is_refused(self):
        exc = self._refused(UNCLOSED_ROWS, allow_fb_call=True)
        self.assertEqual(_codes(exc), ["fb_block_marker_mismatch"])
        self.assertIn("never closed", str(exc))

    def _rich_project(self):
        rich_path, rich_dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(rich_dir, ignore_errors=True))
        fake = FakeHost(self.rich_export(), rich_path)
        gx = make_gx(fake)
        return fake, gx.open(rich_path)

    def test_bad_pin_row_is_refused(self):
        # on the rich export the instance label is declared, so the pin-row
        # finding is the only one -- the block pre-check, not the label check
        fake, project = self._rich_project()
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            project.write_ladder("ProgPou", BAD_PIN_ROWS, allow_fb_call=True)
        self.assertEqual(_codes(ctx.exception), ["fb_call_pin_row"])
        self.assertIn("IN:<TYPE>", str(ctx.exception))
        self.assertEqual(fake.ops("import_xml"), [])

    def test_pin_that_is_a_mnemonic_is_refused(self):
        fake, project = self._rich_project()
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            project.write_ladder("ProgPou", MNEMONIC_PIN_ROWS, allow_fb_call=True)
        self.assertEqual(_codes(ctx.exception), ["fb_call_pin_mnemonic"])
        self.assertIn("0x1AA0", str(ctx.exception))
        self.assertEqual(fake.ops("import_xml"), [])

    def test_fbcall_block_is_refused_without_the_staged_opt_in(self):
        exc = self._refused(FB_ROWS)
        self.assertIn("fb_call_in_ladder_list", _codes(exc))
        self.assertIn("FBCALL", str(exc))

    def test_fbcall_of_an_undeclared_instance_is_refused(self):
        # allow_fb_call drops only the same-import guard: the instance label
        # FB_E2_1 is not declared in ProgPou (no interface labels, no globals)
        exc = self._refused(FB_ROWS, allow_fb_call=True)
        self.assertEqual(_codes(exc), ["fb_call_label_undeclared"])
        self.assertIn("FB_E2_1", str(exc))

    def test_comment_rows_at_rung_boundaries_are_still_accepted(self):
        result = self.project.write_ladder("ProgPou", COMMENT_ROWS)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(gate.pous(self.fake.export_text)["ProgPou"]["ladder"],
                         COMMENT_ROWS)

    def test_declared_fbcall_block_commits_with_the_opt_in(self):
        rich_path, rich_dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(rich_dir, ignore_errors=True))
        fake = FakeHost(self.rich_export(), rich_path)
        gx = make_gx(fake)
        project = gx.open(rich_path)
        self.assertEqual(gate.pous(fake.export_text)["ProgPou"]["interface"],
                         {"localVars": ["FB_E2_1"]})
        # still refused without the opt-in ...
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            project.write_ladder("ProgPou", FB_ROWS)
        self.assertEqual(_codes(ctx.exception), ["fb_call_in_ladder_list"])
        # ... and committed with it, because FB_E2_1 is a declared label
        result = project.write_ladder("ProgPou", FB_ROWS, allow_fb_call=True)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(gate.pous(fake.export_text)["ProgPou"]["ladder"], FB_ROWS)
        self.assertEqual(len(fake.ops("import_xml")), 1)


class EditLadderValidationTest(_Base):
    """F2/F5: edit_ladder refuses on validation findings before importing."""

    def setUp(self):
        super().setUp()
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.fake = FakeHost(self.text, self.path)
        self.gx = make_gx(self.fake)
        self.project = self.gx.open(self.path)

    def test_unclosed_block_is_refused_before_import(self):
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            self.project.edit_ladder("ProgPou", UNCLOSED_ROWS, allow_fb_call=True)
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        self.assertEqual(_codes(ctx.exception), ["fb_block_marker_mismatch"])
        self.assertEqual(self.fake.ops("import_xml"), [])
        self.assertEqual(self.fake.ops("save"), [])
        self.assertEqual(gate.pous(self.fake.export_text)["ProgPou"]["ladder"], ["END"])

    def test_fbcall_of_undeclared_instance_is_refused(self):
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            self.project.edit_ladder("ProgPou", FB_ROWS, allow_fb_call=True)
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        self.assertEqual(_codes(ctx.exception), ["fb_call_label_undeclared"])
        self.assertEqual(self.fake.ops("import_xml"), [])
        self.assertEqual(self.fake.ops("save"), [])

    def test_declared_fbcall_instance_commits(self):
        rich_path, rich_dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(rich_dir, ignore_errors=True))
        fake = FakeHost(self.rich_export(), rich_path)
        gx = make_gx(fake)
        project = gx.open(rich_path)
        result = project.edit_ladder("ProgPou", FB_ROWS, allow_fb_call=True)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(gate.pous(fake.export_text)["ProgPou"]["ladder"], FB_ROWS)

    def test_added_local_label_declares_the_instance(self):
        # the label added by this edit is part of the declared set
        rich_path, rich_dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(rich_dir, ignore_errors=True))
        decl = self.decode(authoring.build_import(self.text, {"pous": [FB_DECL]}))
        fake = FakeHost(merge_export(self.text, decl), rich_path)
        gx = make_gx(fake)
        project = gx.open(rich_path)
        result = project.edit_ladder(
            "ProgPou", FB_ROWS, local_labels=[dict(label) for label in FB_INSTANCE],
            allow_fb_call=True)
        self.assertEqual(result["outcome"], "committed")
        info = gate.pous(fake.export_text)["ProgPou"]
        self.assertEqual(info["interface"].get("localVars"), ["FB_E2_1"])
        self.assertEqual(info["ladder"], FB_ROWS)


class BuildUpdateDeclaredLabelsTest(_Base):
    """F5: build_pou_update_import checks FBCALL instances against declared labels."""

    def test_undeclared_instance_is_refused(self):
        # %TEMP%\cr_repro4.py: this was accepted (len 5276) before the fix
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            authoring.build_pou_update_import(
                self.text, "ProgPou", FB_ROWS, [], allow_fb_call=True)
        exc = ctx.exception
        self.assertIsInstance(exc, ValueError)
        self.assertIsInstance(exc, Gx3Error)
        self.assertEqual(exc.code, "VALIDATION_FAILED")
        self.assertEqual(_codes(exc), ["fb_call_label_undeclared"])
        self.assertEqual(exc.details["where"], "build_pou_update_import")
        self.assertEqual(exc.details["pou"], "ProgPou")
        # the validator itself only warns -- the authoring path refuses
        direct = validators.validate_instructions(FB_ROWS, kind="program", local_labels=[])
        self.assertEqual([(f["code"], f["severity"]) for f in direct],
                         [("fb_call_label_undeclared", "warning"),
                          ("fb_call_in_ladder_list", "error")])

    def test_instance_declared_by_the_added_local_labels_is_accepted(self):
        # FB_E2 must exist as a type for the derived label, as after stage 1
        decl = self.decode(authoring.build_import(self.text, {"pous": [FB_DECL]}))
        base = merge_export(self.text, decl)
        payload_text = self.decode(authoring.build_pou_update_import(
            base, "ProgPou", FB_ROWS,
            [dict(label) for label in FB_INSTANCE], allow_fb_call=True))
        info = gate.pous(payload_text)["ProgPou"]
        self.assertEqual(info["ladder"], FB_ROWS)
        self.assertEqual(info["interface"].get("localVars"), ["FB_E2_1"])

    def test_instance_declared_in_the_pou_interface_is_accepted(self):
        rich = self.rich_export()
        self.assertEqual(gate.pous(rich)["ProgPou"]["interface"],
                         {"localVars": ["FB_E2_1"]})
        payload_text = self.decode(authoring.build_pou_update_import(
            rich, "ProgPou", FB_ROWS, [], allow_fb_call=True))
        self.assertEqual(gate.pous(payload_text)["ProgPou"]["ladder"], FB_ROWS)

    def test_instance_declared_as_a_global_label_is_accepted(self):
        decl = self.decode(authoring.build_import(self.text, {"pous": [FB_DECL]}))
        base = merge_export(self.text, decl)
        glob = self.decode(authoring.build_import(base, {"global_labels": [{
            "list": "Global", "class": "VAR_GLOBAL", "name": "FB_E2_1",
            "type": "FB_E2"}]}))
        export = merge_export(base, glob)
        self.assertIn("FB_E2_1", gate.global_labels(export)["Global"])
        payload_text = self.decode(authoring.build_pou_update_import(
            export, "ProgPou", FB_ROWS, [], allow_fb_call=True))
        self.assertEqual(gate.pous(payload_text)["ProgPou"]["ladder"], FB_ROWS)

    def test_without_label_information_the_check_is_skipped(self):
        # local_labels=None (default) is the documented limitation: callers
        # without the declaration set keep the old unchecked behaviour, so the
        # existing staged builders that pass no labels stay green.
        payload_text = self.decode(authoring.build_pou_update_import(
            self.text, "ProgPou", FB_ROWS, allow_fb_call=True))
        self.assertEqual(gate.pous(payload_text)["ProgPou"]["ladder"], FB_ROWS)
        # ... while an empty list is "no labels declared" and is checked
        with self.assertRaises(authoring.InstructionRefused):
            authoring.build_pou_update_import(
                self.text, "ProgPou", FB_ROWS, (), allow_fb_call=True)

    def test_same_import_guard_still_reported_as_the_error(self):
        # without allow_fb_call the FBCALL guard is the reported error (first
        # error, not the undeclared-instance warning)
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            authoring.build_pou_update_import(
                self.text, "ProgPou", FB_ROWS, [], allow_fb_call=False)
        exc = ctx.exception
        self.assertIn("fb_call_in_ladder_list", _codes(exc))
        self.assertIn("FBCALL", str(exc))
        self.assertEqual(authoring.first_instruction_problem(
            exc.details["findings"])["code"], "fb_call_in_ladder_list")


if __name__ == "__main__":
    unittest.main()
