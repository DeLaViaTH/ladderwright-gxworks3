"""CLI plumbing for the C5 ``--allow-gui-fallback`` opt-in (U-04 acc.4 / G10).

The policy op ``gui_fallback`` already requires an explicit opt-in
(``GUI_FALLBACK_REQUIRED``), but the CLI had no flag and most ``GxWorks3()``
constructions in ``gxw3ctl/__main__.py`` dropped the value.  These tests pin:

* the parser accepts ``--allow-gui-fallback`` before or after the subcommand,
  defaults to ``None`` (not opted in), and every subcommand's ``--help`` shows
  it;
* every CLI construction of GxWorks3 goes through ``_gx(a)`` so both
  ``run_dir`` and ``allow_gui_fallback`` reach the session (an AST guard keeps
  a future call site from dropping the flag);
* a simulated new-GUI op through the CLI path is refused with
  ``GUI_FALLBACK_REQUIRED`` (exit 2, audit refused) without the flag, and
  allowed with it.

Honest scope: this build has no real Win32/UIA ``gui_fallback`` path yet
(simui RUN/STOP/RESET is the established allowed C5 path and needs no flag).
The flag is plumbing plus the existing policy guard; the simulation below
stands in for the absent UIA call at the point where policy would be
consulted.  No live GX Works3, no GUI click, no network.
"""
from __future__ import annotations

import ast
import contextlib
import inspect
import io
import json
import os
import shutil
import unittest

try:
    from .helpers import FakeSimBackend, fixture_text, sim_window, \
        temp_project, temp_state
    from .fakes.host import FakeHost
except ImportError:  # discovery with -s tests
    from helpers import FakeSimBackend, fixture_text, sim_window, \
        temp_project, temp_state
    from fakes.host import FakeHost

import gxw3ctl.__main__ as cli
from gxw3ctl import policy, simui, state
from gxw3ctl.__main__ import build_parser, command_names, main
from gxw3ctl.errors import EXIT_OK, EXIT_REFUSED

ENV_KEYS = ("GX3_ATTACH",)


class GuiFallbackCliTest(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.path, self.dir = temp_project()
        self.text = fixture_text()
        for name in ENV_KEYS:
            os.environ.pop(name, None)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        shutil.rmtree(self.state_dir, ignore_errors=True)
        shutil.rmtree(self.dir, ignore_errors=True)
        for name in ENV_KEYS:
            os.environ.pop(name, None)

    def test_parser_default_is_none_and_the_flag_is_opt_in(self):
        """Without the flag the namespace value is None (never opted in);
        with the flag it is True, before or after the subcommand (same
        per-subcommand SUPPRESS + global default pattern as --json)."""
        parser = build_parser()
        default = parser.parse_args(["info", "p.gx3"])
        self.assertIsNone(getattr(default, "allow_gui_fallback", None))
        parsed = parser.parse_args(["info", "p.gx3", "--allow-gui-fallback"])
        self.assertIs(parsed.allow_gui_fallback, True)
        before = parser.parse_args(["--allow-gui-fallback", "info", "p.gx3"])
        self.assertIs(before.allow_gui_fallback, True)
        for argv in (["version"], ["create", "p.gx3"],
                     ["read-ladder", "p.gx3", "ProgPou"],
                     ["write-ladder", "p.gx3", "ProgPou", "lines.txt"]):
            default = parser.parse_args(argv)
            self.assertIsNone(getattr(default, "allow_gui_fallback", None), argv)
            parsed = parser.parse_args(argv + ["--allow-gui-fallback"])
            self.assertIs(parsed.allow_gui_fallback, True, argv)

    def test_every_subcommand_help_documents_the_flag(self):
        """`gxw3ctl <cmd> --help` shows --allow-gui-fallback for every command:
        it is added by _add_common (and on the global parser)."""
        parser = build_parser()
        for name in command_names():
            with self.subTest(command=name):
                buffer = io.StringIO()
                with contextlib.redirect_stdout(buffer):
                    with self.assertRaises(SystemExit) as ctx:
                        parser.parse_args([name, "--help"])
                self.assertEqual(ctx.exception.code, 0, name)
                self.assertIn("--allow-gui-fallback", buffer.getvalue(), name)

    def test_only_the_shared_helper_constructs_gxworks3(self):
        """Every GxWorks3 construction in the CLI goes through _gx(a), which
        forwards both run_dir and allow_gui_fallback; no bare GxWorks3() site
        remains to silently drop the flag."""
        tree = ast.parse(inspect.getsource(cli))
        helper = next(node for node in tree.body
                      if isinstance(node, ast.FunctionDef) and node.name == "_gx")
        sites = [node for node in ast.walk(tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                 and node.func.id == "GxWorks3"]
        self.assertEqual(len(sites), 1,
                         "only _gx may construct GxWorks3 directly")
        self.assertLessEqual(helper.lineno, sites[0].lineno)
        self.assertLessEqual(sites[0].lineno, helper.end_lineno)
        calls = [node for node in ast.walk(tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                 and node.func.id == "_gx"]
        self.assertGreaterEqual(len(calls), 40,
                                "every command must build its session via _gx")
        for call in calls:
            self.assertEqual(len(call.args), 1, ast.unparse(call))
            self.assertIsInstance(call.args[0], ast.Name)
            self.assertEqual(call.args[0].id, "a", ast.unparse(call))

    def test_flag_and_run_dir_reach_gxworks3(self):
        """The parsed flag and --run-dir reach GxWorks3 unchanged: without the
        flag allow_gui_fallback is None and run_dir is the parsed directory;
        with it allow_gui_fallback is True (spy over a read-only command)."""
        original = cli.GxWorks3
        seen = []

        def factory(**kwargs):
            seen.append(dict(kwargs))
            return original(host=FakeHost(self.text, self.path), **kwargs)

        cli.GxWorks3 = factory
        try:
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = main(["comments", "export", self.path,
                             "--run-dir", self.state_dir, "--json"])
            self.assertEqual(code, EXIT_OK)
            self.assertEqual(seen[-1], {"run_dir": self.state_dir,
                                        "allow_gui_fallback": None})
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = main(["comments", "export", self.path,
                             "--run-dir", self.state_dir,
                             "--allow-gui-fallback", "--json"])
            self.assertEqual(code, EXIT_OK)
            self.assertEqual(seen[-1], {"run_dir": self.state_dir,
                                        "allow_gui_fallback": True})
        finally:
            cli.GxWorks3 = original

    def test_simulated_new_gui_op_refused_without_flag_and_allowed_with_it(self):
        """Through the CLI path, a new GUI op (policy op gui_fallback) is
        refused GUI_FALLBACK_REQUIRED with exit 2 and an audit 'refused' row
        without the flag; with --allow-gui-fallback the same probe is allowed
        and audited 'allowed'.  The probe stands in for the absent UIA path at
        the point where policy.assert_allowed('gui_fallback') is called."""
        backend = FakeSimBackend(sim_window())
        previous = simui.set_backend(backend)
        self.addCleanup(lambda: simui.set_backend(previous))

        class _GuiGateGx:
            """GxWorks3 stand-in: consults C5 policy as a new GUI path would."""

            def __init__(self, **kwargs):
                self.kwargs = dict(kwargs)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def info(self):
                policy.assert_allowed("gui_fallback", {
                    "owner": True, "sim_state": "owned",
                    "allow_gui_fallback": self.kwargs.get("allow_gui_fallback")})
                return {"openif_version": 1, "bits": 32}

        original = cli.GxWorks3
        cli.GxWorks3 = _GuiGateGx
        try:
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = main(["version", "--json"])
            self.assertEqual(code, EXIT_REFUSED)
            env = json.loads(buffer.getvalue())
            self.assertFalse(env["ok"])
            self.assertEqual(env["error"]["code"], "GUI_FALLBACK_REQUIRED")
            audit = state.read_audit(50)
            self.assertTrue(any(row["op"] == "gui_fallback"
                                and row["decision"] == "refused"
                                and row["reason"] == "GUI_FALLBACK_REQUIRED"
                                for row in audit))
            self.assertEqual(backend.clicks, [])

            for argv in (["version", "--json", "--allow-gui-fallback"],
                         ["--allow-gui-fallback", "version", "--json"]):
                buffer = io.StringIO()
                with contextlib.redirect_stdout(buffer):
                    code = main(argv)
                self.assertEqual(code, EXIT_OK, argv)
                env = json.loads(buffer.getvalue())
                self.assertTrue(env["ok"], argv)
                self.assertEqual(env["data"]["openif_version"], 1)
                audit = state.read_audit(50)
                self.assertTrue(any(row["op"] == "gui_fallback"
                                    and row["decision"] == "allowed"
                                    for row in audit))
                self.assertEqual(backend.clicks, [])
        finally:
            cli.GxWorks3 = original
