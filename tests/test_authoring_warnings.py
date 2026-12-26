"""R3: warning-severity instruction findings must not block authoring payloads.

``validate_export`` reports ``comment_too_long``, ``empty_comment``,
``fb_call_pin_type`` and ``fb_call_label_undeclared`` as severity ``warning``
(``ok`` is False only when an error is present), but the authoring gate used to
turn ANY finding into ``VALIDATION_FAILED`` -- so a long comment row blocked
``write_ladder`` / ``edit_ladder`` / ``build_import``.

Now only ``severity == "error"`` findings block, plus the authoring-promoted
``fb_call_label_undeclared`` (F5: an undeclared FBCALL instance cannot
resolve, kept blocking exactly as before).  The warning findings are reported
without blocking:

* on a refusal: blockers under ``details["findings"]``, the other warnings
  under ``details["warnings"]``;
* on a commit: ``result["warnings"]`` (message strings, the same list the
  pipeline and the CLI envelope carry) and ``result["instruction_warnings"]``
  (the structured finding dicts).

Error findings (unclosed block, bad pin row, mnemonic pin name, bad comment
placement, same-import FBCALL/FUNCALL guard) keep refusing before any import.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import unittest

try:
    from .fakes.host import FakeHost, merge_export
    from .helpers import (cold_reopen_fake, fixture_text, make_gx, temp_project,
                          temp_state)
except ImportError:  # discovery with -s tests
    from fakes.host import FakeHost, merge_export
    from helpers import (cold_reopen_fake, fixture_text, make_gx, temp_project,
                         temp_state)

import gxw3ctl.__main__ as cli
from gxw3ctl import authoring, gate, validators
from gxw3ctl.errors import EXIT_OK, Gx3Error

# --- instruction bodies -----------------------------------------------------
LONG = ";*" + "L" * 200
# warning: comment_too_long (valid rung boundary, short enough otherwise)
LONG_COMMENT_ROWS = [LONG, "LD X0", "OUT M0", "END"]
# warning: empty_comment (a bare ";" row at a rung boundary)
EMPTY_COMMENT_ROWS = [";", "LD X0", "OUT M0", "END"]
# warning comment_too_long + error comment_row_placement (the comment is not
# at a rung boundary): the error blocks, the warning is reported alongside
LONG_INSIDE_RUNG_ROWS = ["LD X0", ";*" + "y" * 200, "OUT M0", "END"]
PLAIN_ROWS = ["LD X0", "OUT M0", "END"]

FB_LABELS = [{"name": "iVal", "data_type": "BOOL", "class": "VAR_INPUT"},
             {"name": "oVal", "data_type": "BOOL", "class": "VAR_OUTPUT"}]
FB_DECL = {"name": "FB_E2", "pou_type": "function_block", "language": "st",
           "local_labels": [dict(label) for label in FB_LABELS],
           "st_text": "oVal := iVal;"}
FB_INSTANCE = [{"name": "FB_E2_1", "data_type": "FB_E2", "class": "VAR"}]
# FBCALL block whose pin type CELL is outside the conservative type list:
# the only remaining finding with allow_fb_call=True is the derived
# fb_call_pin_type warning (the FBCALL guard error is dropped by the opt-in
# and the instance label is declared in the rich export).
PIN_TYPE_ROWS = [";*;FB BLK START", "LD SM400", "OUT FB_E2_1.EN", "LD X0",
                 "OUT FB_E2_1.iVal", "FBCALL FB_E2 (FB_E2_1)", "EN IN:BOOL",
                 "iVal IN:CELL", "ENO OUT:BOOL", "oVal OUT:BOOL",
                 ";*;FB BLK END", "LD FB_E2_1.oVal", "OUT M0", "END"]
# FB block with a pin whose name is a ladder instruction mnemonic (0x1AA0):
# still an error, must keep blocking.
MNEMONIC_PIN_ROWS = [";*;FB BLK START", "LD SM400", "OUT FB_E2_1.EN", "LD X0",
                     "OUT FB_E2_1.iVal", "FBCALL FB_E2 (FB_E2_1)", "EN IN:BOOL",
                     "iVal IN:BOOL", "ENO OUT:BOOL", "sum OUT:INT",
                     ";*;FB BLK END", "LD FB_E2_1.oVal", "OUT M0", "END"]
# FB block that is never closed: still an error, must keep blocking.
UNCLOSED_ROWS = [";*;FUN BLK START", "LD TRUE", "MOV K3 inA", "FUNCALL F_Add",
                 "inA IN:INT", "inB IN:INT", "F_Add OUT:INT", "LD TRUE",
                 "MOV F_Add D0", "LD SM400", "OUT M0", "END"]
# FBCALL of an instance label that is not declared (promoted blocker).
FB_ROWS = [";*;FB BLK START", "LD SM400", "OUT FB_E2_1.EN", "LD X0",
           "OUT FB_E2_1.iVal", "FBCALL FB_E2 (FB_E2_1)", "EN IN:BOOL",
           "iVal IN:BOOL", "ENO OUT:BOOL", "oVal OUT:BOOL",
           ";*;FB BLK END", "LD FB_E2_1.oVal", "OUT M0", "END"]


def _codes(rows):
    return [row.get("code") for row in rows or []]


def _finding(code, severity="warning"):
    return {"code": code, "severity": severity, "message": "%s message" % code}


class _Base(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))
        self.text = fixture_text()

    def decode(self, payload):
        raw = payload if isinstance(payload, bytes) else payload.encode("utf-16")
        return raw.decode("utf-16")

    def open_project(self, text=None, path=None):
        path, directory = temp_project()
        self.addCleanup(lambda: shutil.rmtree(directory, ignore_errors=True))
        fake = FakeHost(self.text if text is None else text, path)
        return fake, make_gx(fake).open(path)

    def rich_export(self):
        """Fixture + FB_E2 declaration + ProgPou local label FB_E2_1."""
        decl = self.decode(authoring.build_import(self.text, {"pous": [FB_DECL]}))
        base = merge_export(self.text, decl)
        updated = self.decode(authoring.build_pou_update_import(
            base, "ProgPou", PLAIN_ROWS, [dict(label) for label in FB_INSTANCE]))
        return merge_export(base, updated)


class BlockingClassificationTest(unittest.TestCase):
    """Only errors plus the authoring-promoted warnings block."""

    def test_only_errors_and_promoted_warnings_block(self):
        rows = [_finding("comment_too_long"), _finding("empty_comment"),
                _finding("fb_call_pin_type"),
                _finding("fb_call_label_undeclared"),
                _finding("fb_call_pin_mnemonic", "error")]
        self.assertEqual(_codes(authoring.instruction_blockers(rows)),
                         ["fb_call_label_undeclared", "fb_call_pin_mnemonic"])
        self.assertEqual(_codes(authoring.instruction_warnings(rows)),
                         ["comment_too_long", "empty_comment",
                          "fb_call_pin_type"])
        self.assertEqual(authoring.instruction_warning_messages(rows), [
            "comment_too_long: comment_too_long message",
            "empty_comment: empty_comment message",
            "fb_call_pin_type: fb_call_pin_type message"])
        self.assertEqual(authoring.AUTHORING_BLOCKING_WARNING_CODES,
                         frozenset({"fb_call_label_undeclared"}))

    def test_refuse_returns_none_for_warning_only_findings(self):
        self.assertIsNone(authoring.refuse_instruction_findings(
            "where", [_finding("comment_too_long"), _finding("fb_call_pin_type")]))
        self.assertIsNone(authoring.refuse_instruction_findings("where", []))

    def test_refusal_reports_errors_in_findings_and_warnings_separately(self):
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            authoring.refuse_instruction_findings(
                "where", [_finding("comment_too_long"),
                          _finding("comment_row_placement", "error"),
                          _finding("fb_call_pin_type")], pou="ProgPou")
        exc = ctx.exception
        self.assertEqual(exc.code, "VALIDATION_FAILED")
        self.assertEqual(exc.details["where"], "where")
        self.assertEqual(exc.details["pou"], "ProgPou")
        self.assertEqual(_codes(exc.details["findings"]),
                         ["comment_row_placement"])
        self.assertEqual(_codes(exc.details["warnings"]),
                         ["comment_too_long", "fb_call_pin_type"])
        self.assertIn("comment_row_placement message", str(exc))
        # a promoted warning still refuses even without any error finding
        with self.assertRaises(authoring.InstructionRefused) as ctx2:
            authoring.refuse_instruction_findings(
                "where", [_finding("fb_call_label_undeclared"),
                          _finding("empty_comment")], pou="P")
        self.assertEqual(_codes(ctx2.exception.details["findings"]),
                         ["fb_call_label_undeclared"])
        self.assertEqual(_codes(ctx2.exception.details["warnings"]),
                         ["empty_comment"])

    def test_validators_report_the_codes_as_warnings(self):
        """The gate follows the validators severity, it does not invent one."""
        self.assertEqual(
            [(f["code"], f["severity"]) for f in validators.validate_instructions(
                LONG_COMMENT_ROWS, kind="program", local_labels=[])],
            [("comment_too_long", "warning")])
        self.assertEqual(
            [(f["code"], f["severity"]) for f in validators.validate_instructions(
                EMPTY_COMMENT_ROWS, kind="program", local_labels=[])],
            [("empty_comment", "warning")])
        pin = validators.validate_instructions(
            PIN_TYPE_ROWS, kind="program", local_labels=["FB_E2_1"])
        self.assertIn(("fb_call_pin_type", "warning"),
                      [(f["code"], f["severity"]) for f in pin])


class WriteLadderWarningsTest(_Base):
    def test_long_comment_body_is_accepted_and_the_warning_is_reported(self):
        fake, project = self.open_project()
        result = project.write_ladder("ProgPou", LONG_COMMENT_ROWS)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(gate.pous(fake.export_text)["ProgPou"]["ladder"],
                         LONG_COMMENT_ROWS)
        self.assertEqual(len(fake.ops("import_xml")), 1)
        self.assertEqual(_codes(result["instruction_warnings"]),
                         ["comment_too_long"])
        self.assertEqual(result["instruction_warnings"][0]["severity"], "warning")
        self.assertTrue(any("comment_too_long" in warning
                            for warning in result["warnings"]), result["warnings"])
        self.assertTrue(any(str(len(LONG)) in warning
                            for warning in result["warnings"]), result["warnings"])

    def test_empty_comment_row_is_accepted_and_the_warning_is_reported(self):
        fake, project = self.open_project()
        result = project.write_ladder("ProgPou", EMPTY_COMMENT_ROWS)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(gate.pous(fake.export_text)["ProgPou"]["ladder"],
                         EMPTY_COMMENT_ROWS)
        self.assertEqual(_codes(result["instruction_warnings"]),
                         ["empty_comment"])

    def test_derived_pin_type_warning_does_not_block_the_fbcall_caller(self):
        """The reviewer's case: FBCALL pin type outside the conservative list
        only warns (the instance is declared and allow_fb_call drops the
        same-import guard), so the caller must commit with the warning."""
        fake, project = self.open_project(text=self.rich_export())
        result = project.write_ladder("ProgPou", PIN_TYPE_ROWS, allow_fb_call=True)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(gate.pous(fake.export_text)["ProgPou"]["ladder"],
                         PIN_TYPE_ROWS)
        self.assertEqual(_codes(result["instruction_warnings"]),
                         ["fb_call_pin_type"])
        self.assertEqual(result["instruction_warnings"][0]["object"], "iVal")

    def test_plain_body_has_no_instruction_warnings(self):
        fake, project = self.open_project()
        result = project.write_ladder("ProgPou", PLAIN_ROWS)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(result.get("warnings") or [], [])
        self.assertNotIn("instruction_warnings", result)

    def test_error_blocks_and_the_coincident_warning_is_reported(self):
        fake, project = self.open_project()
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            project.write_ladder("ProgPou", LONG_INSIDE_RUNG_ROWS)
        exc = ctx.exception
        self.assertEqual(exc.code, "VALIDATION_FAILED")
        self.assertEqual(_codes(exc.details["findings"]),
                         ["comment_row_placement"])
        self.assertEqual(_codes(exc.details["warnings"]), ["comment_too_long"])
        self.assertIn("rung boundary", str(exc))
        self.assertEqual(fake.ops("import_xml"), [])
        self.assertEqual(fake.ops("rebuild"), [])
        self.assertEqual(fake.ops("save"), [])

    def test_error_findings_still_block(self):
        cases = [
            (MNEMONIC_PIN_ROWS, True, True, ["fb_call_pin_mnemonic"]),
            (UNCLOSED_ROWS, False, True, ["fb_block_marker_mismatch"]),
            (FB_ROWS, False, True, ["fb_call_label_undeclared"]),
        ]
        for rows, rich, allow, expected in cases:
            with self.subTest(expected=expected, allow_fb_call=allow):
                fake, project = self.open_project(
                    text=self.rich_export() if rich else None)
                with self.assertRaises(authoring.InstructionRefused) as ctx:
                    project.write_ladder("ProgPou", rows, allow_fb_call=allow)
                self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
                self.assertEqual(_codes(ctx.exception.details["findings"]), expected)
                self.assertEqual(fake.ops("import_xml"), [])
        # without allow_fb_call the same-import guard is the reported error
        fake, project = self.open_project()
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            project.write_ladder("ProgPou", FB_ROWS)
        self.assertIn("fb_call_in_ladder_list",
                      _codes(ctx.exception.details["findings"]))
        self.assertIn("FBCALL", str(ctx.exception))
        self.assertEqual(fake.ops("import_xml"), [])


class EditLadderWarningsTest(_Base):
    def test_warning_only_body_is_accepted_and_reported(self):
        fake, project = self.open_project()
        result = project.edit_ladder("ProgPou", LONG_COMMENT_ROWS)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(gate.pous(fake.export_text)["ProgPou"]["ladder"],
                         LONG_COMMENT_ROWS)
        self.assertEqual(_codes(result["instruction_warnings"]),
                         ["comment_too_long"])
        self.assertTrue(any("comment_too_long" in warning
                            for warning in result["warnings"]), result["warnings"])

    def test_error_still_refuses_and_carries_the_warning(self):
        fake, project = self.open_project()
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            project.edit_ladder("ProgPou", LONG_INSIDE_RUNG_ROWS)
        self.assertEqual(_codes(ctx.exception.details["findings"]),
                         ["comment_row_placement"])
        self.assertEqual(_codes(ctx.exception.details["warnings"]),
                         ["comment_too_long"])
        self.assertEqual(fake.ops("import_xml"), [])

    def test_undeclared_fbcall_instance_still_blocks(self):
        fake, project = self.open_project()
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            project.edit_ladder("ProgPou", FB_ROWS, allow_fb_call=True)
        self.assertEqual(_codes(ctx.exception.details["findings"]),
                         ["fb_call_label_undeclared"])
        self.assertNotIn("warnings", ctx.exception.details)
        self.assertEqual(fake.ops("import_xml"), [])


class BuildAndModelWarningsTest(_Base):
    def _ladder_fb_spec(self, rows):
        return {"name": "FB_Warn", "pou_type": "function_block",
                "language": "ladder",
                "local_labels": [dict(label) for label in FB_LABELS],
                "instructions": list(rows)}

    def test_build_import_accepts_a_warning_only_ladder_fb(self):
        warnings = []
        payload = authoring.build_import(
            self.text,
            {"pous": [self._ladder_fb_spec([LONG, "LD iVal", "OUT oVal"])]},
            warnings=warnings)
        self.assertIn("FB_Warn", [p["name"] for p in authoring.list_pous(
            self.decode(payload))])
        self.assertEqual(_codes(warnings), ["comment_too_long"])
        # the out-list is optional: the old call shape still builds a payload
        self.assertIn("FB_Warn", [p["name"] for p in authoring.list_pous(
            self.decode(authoring.build_import(
                self.text, {"pous": [self._ladder_fb_spec(
                    [LONG, "LD iVal", "OUT oVal"])]})))])

    def test_build_import_still_refuses_an_error_finding(self):
        with self.assertRaises(authoring.InstructionRefused) as ctx:
            authoring.build_import(self.text, {"pous": [self._ladder_fb_spec(
                [";*;FB BLK START", "LD iVal", "OUT oVal"])]})
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        self.assertIn("fb_block_marker_mismatch",
                      _codes(ctx.exception.details["findings"]))

    def test_build_pou_update_import_accepts_and_reports_warnings(self):
        warnings = []
        payload_text = self.decode(authoring.build_pou_update_import(
            self.text, "ProgPou", LONG_COMMENT_ROWS, [], warnings=warnings))
        self.assertEqual(gate.pous(payload_text)["ProgPou"]["ladder"],
                         LONG_COMMENT_ROWS)
        self.assertEqual(_codes(warnings), ["comment_too_long"])
        # error finding still refuses
        with self.assertRaises(authoring.InstructionRefused):
            authoring.build_pou_update_import(
                self.text, "ProgPou", LONG_INSIDE_RUNG_ROWS, [])

    def test_apply_model_accepts_warning_only_ladder_pou(self):
        fake, project = self.open_project()
        model = {"pous": [self._ladder_fb_spec([LONG, "LD iVal", "OUT oVal"])]}
        result = project.apply_model(model)
        self.assertEqual(result["outcome"], "committed")
        self.assertIn("FB_Warn", gate.pous(fake.export_text))
        self.assertEqual(_codes(result["instruction_warnings"]),
                         ["comment_too_long"])
        self.assertTrue(any("comment_too_long" in warning
                            for warning in result["warnings"]), result["warnings"])

    def test_add_ladder_pou_accepts_warning_only_body(self):
        fake, project = self.open_project()
        result = project.add_ladder_pou(
            "FB_Long", [LONG, "LD iVal", "OUT oVal"],
            local_labels=[dict(label) for label in FB_LABELS])
        self.assertEqual(result["outcome"], "committed")
        self.assertIn("FB_Long", gate.pous(fake.export_text))
        self.assertEqual(_codes(result["instruction_warnings"]),
                         ["comment_too_long"])

    def test_add_ladder_pou_error_still_refuses_before_import(self):
        fake, project = self.open_project()
        with self.assertRaises(Gx3Error) as ctx:
            project.add_ladder_pou(
                "FB_Bad", [";*;FB BLK START", "LD iVal", "OUT oVal"],
                local_labels=[dict(label) for label in FB_LABELS])
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        self.assertEqual(fake.ops("import_xml"), [])


class HelperCallerWarningsTest(_Base):
    """The derived FBCALL pin-type warning no longer blocks stage 2."""

    def test_caller_stage_warning_is_reported_and_commits(self):
        fake, project = self.open_project()
        result = project.add_st_pou_with_caller(
            "FB_E2", "oVal := iVal;", PIN_TYPE_ROWS,
            local_labels=[dict(label) for label in FB_LABELS],
            caller_labels=[dict(label) for label in FB_INSTANCE])
        self.assertEqual(result["outcome"], "committed")
        stage2 = result["stage2"]
        self.assertEqual(stage2["outcome"], "committed")
        self.assertEqual(_codes(stage2["instruction_warnings"]),
                         ["fb_call_pin_type"])
        self.assertEqual(_codes(result["instruction_warnings"]),
                         ["fb_call_pin_type"])
        self.assertTrue(any("fb_call_pin_type" in warning
                            for warning in result["warnings"]), result["warnings"])
        self.assertEqual(gate.pous(fake.export_text)["ProgPou"]["ladder"],
                         PIN_TYPE_ROWS)


class CliAndHelperHygieneTest(_Base):
    def test_cli_write_ladder_surfaces_the_warning_in_the_envelope(self):
        fake, project = self.open_project()
        path = project.path
        instructions = os.path.join(self.state_dir, "lines.txt")
        with open(instructions, "w", encoding="utf-8") as handle:
            handle.write("\n".join(LONG_COMMENT_ROWS))
        original = cli.GxWorks3

        def factory(**kwargs):
            gx = original(host=FakeHost(self.text, path), **kwargs)
            gx.cold_reopen = cold_reopen_fake()
            return gx

        cli.GxWorks3 = factory
        try:
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = cli.main(["write-ladder", path, "ProgPou", instructions,
                                 "--run-dir", os.path.join(self.state_dir, "cli")])
        finally:
            cli.GxWorks3 = original
        self.assertEqual(code, EXIT_OK)
        env = json.loads(buffer.getvalue())
        self.assertTrue(env["ok"], env)
        self.assertTrue(any("comment_too_long" in warning
                            for warning in env["warnings"]), env["warnings"])
        self.assertEqual(
            _codes(env["data"]["instruction_warnings"]), ["comment_too_long"])

    def test_dead_open_project_helper_is_gone(self):
        """R6: the unused `_open_project` returning (gx, gx) was removed."""
        import inspect
        self.assertFalse(hasattr(cli, "_open_project"))
        self.assertTrue(callable(cli._gx))
        self.assertNotIn("def _open_project", inspect.getsource(cli))
        self.assertNotIn("_open_project(", inspect.getsource(cli))


if __name__ == "__main__":
    unittest.main()
