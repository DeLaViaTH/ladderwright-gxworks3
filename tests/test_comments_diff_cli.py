"""CLI tests for `gxw3ctl comments diff --before FILE --after FILE`.

The diff branch of cmd_comments reads ``a.before`` / ``a.after``; the parser
used to define neither option, so the documented diff route only existed at
API level.  These tests pin the parser surface (options only; the command list
stays at 54), the diff result over two export XML files, the encoding
conventions of read_xml_text (UTF-16 XHTML export and UTF-8-sig), and the
INVALID_INPUT envelope for a missing side.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

try:
    from .helpers import fixture_text, temp_state
    from .fakes.host import merge_export
except ImportError:  # discovery with -s tests
    from helpers import fixture_text, temp_state
    from fakes.host import merge_export

from gxw3ctl.__main__ import build_parser, command_names, main
from gxw3ctl.errors import EXIT_OK, EXIT_REFUSED
from gxw3ctl.model import comments as comment_model

ENVELOPE_KEYS = {"ok", "command", "data", "checks", "warnings", "steps",
                 "receipt", "error"}


class CommentsDiffCliTest(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.dir = tempfile.mkdtemp(prefix="gxw3_comments_diff_")
        self.addCleanup(self._cleanup)
        self.text = fixture_text()

    def _cleanup(self):
        shutil.rmtree(self.state_dir, ignore_errors=True)
        shutil.rmtree(self.dir, ignore_errors=True)

    def _export_text(self, comments):
        payload = comment_model.comments_import_payload(self.text, comments)
        return merge_export(self.text, payload.decode("utf-16"))

    def _write(self, name, text, encoding):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as handle:
            handle.write(text.encode(encoding))
        return path

    def _run(self, argv):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = main(argv)
        output = buffer.getvalue()
        if "--json" not in argv:
            self.assertEqual(len(output.strip().splitlines()), 1, output)
        env = json.loads(output)
        self.assertEqual(set(env), ENVELOPE_KEYS)
        return code, env

    def test_parser_accepts_before_and_after_without_changing_commands(self):
        parser = build_parser()
        parsed = parser.parse_args(["comments", "diff", "--before", "a.xml",
                                    "--after", "b.xml"])
        self.assertEqual(parsed.action, "diff")
        self.assertEqual(parsed.before, "a.xml")
        self.assertEqual(parsed.after, "b.xml")
        for dest in ("project", "extra", "changes", "out"):
            self.assertIsNone(getattr(parsed, dest), dest)
        for dest in ("set", "remove"):
            self.assertEqual(getattr(parsed, dest), [], dest)
        self.assertFalse(parsed.no_rebuild)
        self.assertFalse(parsed.no_save)
        # both sides are optional on the parser so a missing side reaches
        # cmd_comments and is reported as INVALID_INPUT with an envelope
        bare = parser.parse_args(["comments", "diff"])
        self.assertIsNone(bare.before)
        self.assertIsNone(bare.after)
        # export/apply keep their existing options and command list unchanged
        export = parser.parse_args(["comments", "export", "p.gx3", "--out", "c.json"])
        self.assertEqual(export.action, "export")
        self.assertEqual(export.project, "p.gx3")
        self.assertEqual(export.out, "c.json")
        apply = parser.parse_args(["comments", "apply", "p.gx3", "--set", "D100=X",
                                   "--remove", "SM0", "--no-rebuild", "--no-save"])
        self.assertEqual(apply.set, ["D100=X"])
        self.assertEqual(apply.remove, ["SM0"])
        self.assertTrue(apply.no_rebuild)
        self.assertTrue(apply.no_save)
        names = command_names()
        self.assertEqual(len(names), 54)
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("comments", names)
        # help documents both options
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            with self.assertRaises(SystemExit) as ctx:
                parser.parse_args(["comments", "--help"])
        self.assertEqual(ctx.exception.code, 0)
        help_text = buffer.getvalue()
        self.assertIn("--before", help_text)
        self.assertIn("--after", help_text)

    def test_diff_reports_added_removed_changed_and_equal(self):
        before_text = self._export_text({
            "D100": {"7": "KEEP"}, "D200": {"7": "OLD"},
            "D300": {"7": "SAME"}, "SM0": {"7": "GONE"}})
        after_text = self._export_text({
            "D100": {"7": "KEEP"}, "D200": {"7": "NEW"},
            "D300": {"7": "SAME"}, "D400": {"7": "ADDED"}})
        # before is written as UTF-16 (the GX Works3 export convention), after
        # as UTF-8 with BOM: read_xml_text must decode both.
        before = self._write("before.xml", before_text, "utf-16")
        after = self._write("after.xml", after_text, "utf-8-sig")
        code, env = self._run(["comments", "diff", "--before", before,
                               "--after", after, "--json"])
        self.assertEqual(code, EXIT_OK)
        self.assertTrue(env["ok"], env)
        self.assertEqual(env["command"], "comments")
        self.assertIsNone(env["error"])
        data = env["data"]
        self.assertEqual(data["action"], "diff")
        self.assertEqual(data["added"], ["D400"])
        self.assertEqual(data["removed"], ["SM0"])
        self.assertEqual(data["changed"], ["D200"])
        self.assertFalse(data["equal"])
        self.assertEqual(set(data), {"action", "added", "removed", "changed",
                                     "equal"})

    def test_identical_exports_are_equal(self):
        text = self._export_text({"D100": {"7": "KEEP"}, "D200": {"7": "SAME"}})
        before = self._write("b.xml", text, "utf-16")
        after = self._write("a.xml", text, "utf-16")
        code, env = self._run(["comments", "diff", "--before", before,
                               "--after", after])
        self.assertEqual(code, EXIT_OK)
        data = env["data"]
        self.assertEqual(data["added"], [])
        self.assertEqual(data["removed"], [])
        self.assertEqual(data["changed"], [])
        self.assertTrue(data["equal"])

    def test_missing_before_or_after_is_invalid_input_exit_2(self):
        text = self._export_text({"D100": {"7": "KEEP"}})
        one = self._write("one.xml", text, "utf-16")
        cases = [
            (["comments", "diff", "--after", one], "--before"),
            (["comments", "diff", "--before", one], "--after"),
            (["comments", "diff"], "--before"),
        ]
        for argv, expected in cases:
            with self.subTest(argv=argv):
                code, env = self._run(argv)
                self.assertEqual(code, EXIT_REFUSED)
                self.assertFalse(env["ok"])
                self.assertEqual(env["command"], "comments")
                err = env["error"]
                self.assertEqual(err["code"], "INVALID_INPUT")
                self.assertEqual(err["stage"], "input")
                self.assertIn(expected, err["message"])
                self.assertIn("--before FILE and --after FILE", err["message"])
        # both missing names both sides
        code, env = self._run(["comments", "diff"])
        self.assertEqual(code, EXIT_REFUSED)
        message = env["error"]["message"]
        self.assertIn("--before", message)
        self.assertIn("--after", message)

    def test_missing_file_path_follows_the_usual_invalid_input_error(self):
        before = self._write("b2.xml", self._export_text({"D100": {"7": "x"}}),
                             "utf-16")
        absent = os.path.join(self.dir, "does_not_exist.xml")
        code, env = self._run(["comments", "diff", "--before", before,
                               "--after", absent])
        self.assertEqual(code, EXIT_REFUSED)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "INVALID_INPUT")


if __name__ == "__main__":
    unittest.main()
