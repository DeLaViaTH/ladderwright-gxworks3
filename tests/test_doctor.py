"""Offline tests for ``gxw3ctl doctor`` (audit defect D2 / gap G13).

The defect: ``doctor --offline`` still constructed a hidden GX host because the
OpenIF probe ran before ``spawn_host`` was consulted.  These tests pin the
no-host contract and the bad-env exit-code contract WITHOUT any GX Works3 /
simulator / network dependency:

* offline mode (``spawn_host=False``, the CLI's ``--offline``) returns the
  structured report ``{ok, version, checks, summary}`` and never constructs
  ``Host`` or ``GxWorks3`` (mock spies assert call count 0); host-dependent
  probes are reported as ``skipped (offline mode)``;
* ``check_openif=True`` (the default) no longer defeats ``spawn_host=False``
  (the exact D2 regression);
* the CLI prints one JSON envelope, exit 0 when every check passes, and exit 1
  (``EXIT_FAILURE``) with ``error.code=DOCTOR_FAILED`` when an error-level check
  fails (missing host exe, non-ASCII host path, missing project, unwritable
  state dir, registry problem, host sha pin mismatch);
* the online path still probes the host exactly once (fake ``Host`` /
  ``GxWorks3``, no real process) and reports a host failure as an error;
* the CLI help text and docs/COMMANDS.md doctor entry still agree.

All machine-dependent probes (host exe, COM dll, whoami, tasklist, simulator
windows, host pin, GX version) are faked per test; no live GX is started.
Run:  python -m unittest tests.test_doctor -v
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

try:
    from .helpers import ROOT
except ImportError:  # discovery with -s tests
    from helpers import ROOT

import gxw3ctl.api as api_mod
import gxw3ctl.host as host_mod
from gxw3ctl import doctor, state
from gxw3ctl.__main__ import build_parser, main
from gxw3ctl.errors import EXIT_FAILURE, EXIT_OK

OFFLINE_CHECK_NAMES = [
    "python_version", "host_exe", "host_path_ascii", "host_sha_pin", "integrity",
    "gxw3call_dll", "gx_works3_version", "gx_running", "simulator_window",
    "state_dir_writable", "temp_writable", "host_spawn", "openif_version",
    "host_bits", "registry_check",
]
SKIPPED_NAMES = ("host_spawn", "openif_version", "host_bits")
ONLINE_CHECK_NAMES = [n for n in OFFLINE_CHECK_NAMES if n != "registry_check"]


class DoctorTestBase(unittest.TestCase):
    """Fake every machine-dependent probe; spy on Host/GxWorks3 construction."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gxw3_doctor_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.state = os.path.join(self.tmp, "state")
        old_state = os.environ.get("GX3_STATE_DIR")

        def _restore_state():
            if old_state is None:
                os.environ.pop("GX3_STATE_DIR", None)
            else:
                os.environ["GX3_STATE_DIR"] = old_state

        os.environ["GX3_STATE_DIR"] = self.state
        self.addCleanup(_restore_state)

        self.exe = os.path.join(self.tmp, "bin", "Gxw3Host.exe")
        os.makedirs(os.path.dirname(self.exe), exist_ok=True)
        with open(self.exe, "wb") as handle:
            handle.write(b"MZ-fake-host")
        self.dll = os.path.join(self.tmp, "GXW3Call.dll")
        with open(self.dll, "wb") as handle:
            handle.write(b"fake-dll")
        self.sha = state.sha256_file(self.exe)

        for patcher in (
            mock.patch.object(doctor, "_host_exe", return_value=self.exe),
            mock.patch.object(doctor, "_integrity",
                              return_value=("high", "Mandatory Label\\High Mandatory Level")),
            mock.patch.object(doctor, "_running_images", return_value=set()),
            mock.patch.object(doctor, "_com_dll", return_value=self.dll),
            mock.patch.object(doctor, "_file_version", return_value="1.130.0.1"),
            mock.patch.object(doctor.simui, "simulator_windows", return_value=[]),
            mock.patch.object(doctor.registry, "load_host_pin",
                              return_value={"sha256": self.sha}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        # Spies: any construction/spawn attempt is recorded and counted.
        host_patcher = mock.patch.object(host_mod, "Host")
        gx_patcher = mock.patch.object(api_mod, "GxWorks3")
        self.host_cls = host_patcher.start()
        self.gx_cls = gx_patcher.start()
        self.addCleanup(host_patcher.stop)
        self.addCleanup(gx_patcher.stop)

    def _run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def _by_name(self, checks):
        return {c["name"]: c for c in checks}

    def _assert_host_spies_zero(self):
        self.assertEqual(self.host_cls.call_count, 0,
                         "offline doctor must not construct Host")
        self.assertEqual(self.gx_cls.call_count, 0,
                         "offline doctor must not construct GxWorks3")


@unittest.skipUnless(os.name == "nt", "doctor local checks target Windows")
class DoctorOfflineTest(DoctorTestBase):
    """`doctor --offline` is a true local-only path (D2)."""

    def test_offline_never_constructs_host_spy_call_count_zero(self):
        """Offline report is structured, has the 15 local checks, reports the
        three host probes as `skipped (offline mode)` and calls the Host /
        GxWorks3 spies 0 times."""
        report = doctor.doctor(None, spawn_host=False)
        self._assert_host_spies_zero()
        self.assertEqual(set(report), {"ok", "version", "checks", "summary"})
        self.assertTrue(report["ok"])
        self.assertIsInstance(report["version"], str)
        self.assertEqual([c["name"] for c in report["checks"]], OFFLINE_CHECK_NAMES)
        for check in report["checks"]:
            self.assertEqual(set(check), {"name", "ok", "severity", "message", "fix"})
            self.assertIsInstance(check["ok"], bool)
            self.assertIn(check["severity"], ("info", "warning", "error"))
            self.assertIsInstance(check["message"], str)
            self.assertIsInstance(check["fix"], str)
        by_name = self._by_name(report["checks"])
        for name in SKIPPED_NAMES:
            self.assertEqual(by_name[name]["message"], "skipped (offline mode)")
            self.assertTrue(by_name[name]["ok"])
            self.assertEqual(by_name[name]["severity"], "info")
        self.assertTrue(by_name["registry_check"]["ok"])
        self.assertEqual(by_name["registry_check"]["message"],
                         "registry and evidence: ok")
        self.assertEqual(report["summary"], {"total": 15, "failed": 0, "warnings": 0})

    def test_offline_ignores_check_openif_default_d2_regression(self):
        """The exact D2 regression: check_openif keeps its default (True) while
        spawn_host=False.  No host is constructed and the skip rows appear; the
        pre-fix code spawned a hidden host here."""
        report = doctor.doctor(None, spawn_host=False, check_openif=True)
        self._assert_host_spies_zero()
        msgs = {c["name"]: c["message"] for c in report["checks"]}
        for name in SKIPPED_NAMES:
            self.assertEqual(msgs[name], "skipped (offline mode)")
        self.assertNotIn("host started", " ".join(msgs.values()))
        self.assertTrue(report["ok"])

    def test_offline_cli_output_never_mentions_started_host(self):
        """`doctor --offline` prints one JSON envelope, exits 0, and neither
        stdout nor stderr mentions a started host; spy count stays 0."""
        code, out, err = self._run_cli(["doctor", "--offline"])
        self._assert_host_spies_zero()
        self.assertEqual(code, EXIT_OK)
        lines = out.strip().splitlines()
        self.assertEqual(len(lines), 1, out)
        env = json.loads(lines[0])
        self.assertEqual(set(env), {"ok", "command", "data", "checks", "warnings",
                                    "steps", "receipt", "error"})
        self.assertTrue(env["ok"])
        self.assertEqual(env["command"], "doctor")
        self.assertIsNone(env["error"])
        data = env["data"]
        self.assertEqual(data["summary"], {"total": 15, "failed": 0, "warnings": 0})
        by_name = self._by_name(data["checks"])
        for name in SKIPPED_NAMES:
            self.assertEqual(by_name[name]["message"], "skipped (offline mode)")
        combined = out + err
        self.assertNotIn("host started", combined)
        self.assertNotIn("host spawns a hidden GX Works3 process", combined)
        self.assertEqual(err.count("skipped (offline mode)"), 3)
        self.assertEqual(out.count("skipped (offline mode)"), 3)
        # The envelope's flat checks mirror data.checks.
        self.assertEqual([c["name"] for c in env["checks"]],
                         [c["name"] for c in data["checks"]])
        self.assertTrue(all(c["gating"] and c["want"] for c in env["checks"]))

    def test_offline_cli_json_flag_is_one_object(self):
        """`--json` pretty-prints the same single envelope object, exit 0."""
        code, out, err = self._run_cli(["doctor", "--offline", "--json"])
        self._assert_host_spies_zero()
        self.assertEqual(code, EXIT_OK)
        env = json.loads(out)
        self.assertTrue(env["ok"])
        self.assertEqual(env["command"], "doctor")
        self.assertEqual(err, "")

    def test_offline_missing_host_exe_exits_one_doctor_failed(self):
        """A missing host binary is an error-level check -> exit 1 with
        DOCTOR_FAILED and the fix in data.checks; still no host construction."""
        missing = os.path.join(self.tmp, "missing", "Gxw3Host.exe")
        with mock.patch.object(doctor, "_host_exe", return_value=missing):
            code, out, _err = self._run_cli(["doctor", "--offline", "--json"])
        self._assert_host_spies_zero()
        self.assertEqual(code, EXIT_FAILURE)
        env = json.loads(out)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "DOCTOR_FAILED")
        self.assertEqual(env["error"]["stage"], "doctor")
        self.assertEqual(env["error"]["remediation"], "see data.checks[].fix")
        by_name = self._by_name(env["data"]["checks"])
        self.assertFalse(by_name["host_exe"]["ok"])
        self.assertEqual(by_name["host_exe"]["severity"], "error")
        self.assertIn("install.ps1", by_name["host_exe"]["fix"])
        self.assertNotIn("host_path_ascii", by_name)
        self.assertGreaterEqual(env["data"]["summary"]["failed"], 1)

    def test_offline_non_ascii_host_path_exits_one(self):
        """A host exe under a non-ASCII path fails host_path_ascii -> exit 1."""
        bad_dir = os.path.join(self.tmp, "n\u00e4me_\u6d4b\u8bd5")
        os.makedirs(bad_dir, exist_ok=True)
        bad_exe = os.path.join(bad_dir, "Gxw3Host.exe")
        with open(bad_exe, "wb") as handle:
            handle.write(b"MZ-fake-host")
        with mock.patch.object(doctor, "_host_exe", return_value=bad_exe):
            code, out, _err = self._run_cli(["doctor", "--offline", "--json"])
        self.assertEqual(code, EXIT_FAILURE)
        env = json.loads(out)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "DOCTOR_FAILED")
        by_name = self._by_name(env["data"]["checks"])
        self.assertTrue(by_name["host_exe"]["ok"])
        self.assertFalse(by_name["host_path_ascii"]["ok"])
        self.assertEqual(by_name["host_path_ascii"]["severity"], "error")
        self.assertIn("NOT ASCII", by_name["host_path_ascii"]["message"])
        self.assertEqual(env["data"]["summary"]["failed"], 1)

    def test_offline_missing_project_exits_one(self):
        """A missing project path fails project_exists -> exit 1."""
        missing = os.path.join(self.tmp, "no_such_project.gx3")
        code, out, _err = self._run_cli(["doctor", "--offline", "--json", missing])
        self._assert_host_spies_zero()
        self.assertEqual(code, EXIT_FAILURE)
        env = json.loads(out)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "DOCTOR_FAILED")
        by_name = self._by_name(env["data"]["checks"])
        self.assertFalse(by_name["project_exists"]["ok"])
        self.assertIn(missing, by_name["project_exists"]["message"])

    def test_offline_unwritable_state_dir_exits_one(self):
        """A state dir that cannot be created (parent is a file) fails
        state_dir_writable -> exit 1; the temp dir check stays green."""
        blocked = os.path.join(self.tmp, "blocked")
        with open(blocked, "wb") as handle:
            handle.write(b"not a directory")
        os.environ["GX3_STATE_DIR"] = os.path.join(blocked, "state")
        code, out, _err = self._run_cli(["doctor", "--offline", "--json"])
        self.assertEqual(code, EXIT_FAILURE)
        env = json.loads(out)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "DOCTOR_FAILED")
        by_name = self._by_name(env["data"]["checks"])
        self.assertFalse(by_name["state_dir_writable"]["ok"])
        self.assertTrue(by_name["temp_writable"]["ok"])

    def test_offline_registry_problem_exits_one(self):
        """A registry/evidence problem is reported offline (registry_check)
        and fails the doctor run with exit 1."""
        with mock.patch.object(doctor.registry, "check_registry",
                               return_value=["registry problem: x"]):
            report = doctor.doctor(None, spawn_host=False)
            code, out, _err = self._run_cli(["doctor", "--offline", "--json"])
        self._assert_host_spies_zero()
        self.assertFalse(report["ok"])
        by_name = self._by_name(report["checks"])
        self.assertFalse(by_name["registry_check"]["ok"])
        self.assertEqual(by_name["registry_check"]["severity"], "error")
        self.assertIn("registry problem: x", by_name["registry_check"]["message"])
        self.assertEqual(code, EXIT_FAILURE)
        env = json.loads(out)
        self.assertEqual(env["error"]["code"], "DOCTOR_FAILED")

    def test_offline_host_sha_pin_mismatch_exits_one(self):
        """A host sha256 that differs from the pin is an error check -> exit 1."""
        with mock.patch.object(doctor.registry, "load_host_pin",
                               return_value={"sha256": "0" * 64}):
            report = doctor.doctor(None, spawn_host=False)
        by_name = self._by_name(report["checks"])
        self.assertFalse(by_name["host_sha_pin"]["ok"])
        self.assertEqual(by_name["host_sha_pin"]["severity"], "error")
        self.assertIn("re-pin with doctor --pin-host", by_name["host_sha_pin"]["fix"])
        self.assertFalse(report["ok"])

    def test_offline_no_pin_is_info_and_still_ok(self):
        """Without a pin the check passes with a warning-severity note (ok=True,
        not counted as failed); offline run stays ok."""
        with mock.patch.object(doctor.registry, "load_host_pin", return_value=None):
            report = doctor.doctor(None, spawn_host=False)
        by_name = self._by_name(report["checks"])
        self.assertTrue(by_name["host_sha_pin"]["ok"])
        self.assertTrue(by_name["host_sha_pin"]["severity"] == "warning")
        self.assertIn("no pin yet", by_name["host_sha_pin"]["message"])
        self.assertTrue(report["ok"])
        self.assertEqual(report["summary"]["failed"], 0)
        self.assertEqual(report["summary"]["warnings"], 0)

    def test_doctor_help_and_exit_code_match_docs(self):
        """CLI help `--offline` = 'skip host spawn' and docs/COMMANDS.md says
        `--offline` is the no-host path (skips/never constructs the host) and
        `--pin-host` writes the host pin; the exit-code contract (doctor
        failure = exit 1) is in docs/MIGRATION.md.  The doc wording is allowed
        to vary as long as it still describes the no-host contract (the CLI
        help string itself is pinned exactly above)."""
        parser = build_parser()
        doctor_parser = None
        for action in parser._actions:
            if hasattr(action, "choices") and isinstance(action.choices, dict) \
                    and "doctor" in action.choices:
                doctor_parser = action.choices["doctor"]
        self.assertIsNotNone(doctor_parser)
        options = {opt: action for action in doctor_parser._actions
                   for opt in action.option_strings}
        self.assertEqual(options["--offline"].help, "skip host spawn")
        self.assertIn("--pin-host", options)
        parsed = parser.parse_args(["doctor", "--offline"])
        self.assertTrue(parsed.offline)
        self.assertFalse(parser.parse_args(["doctor"]).offline)

        with open(os.path.join(ROOT, "docs", "COMMANDS.md"), encoding="utf-8") as handle:
            commands = handle.read()
        doctor_lines = [line for line in commands.splitlines()
                        if line.startswith("- `doctor`")]
        self.assertEqual(len(doctor_lines), 1)
        doc_line = doctor_lines[0]
        self.assertIn("`--offline`", doc_line)
        self.assertTrue(
            any(phrase in doc_line for phrase in (
                "skips host spawn", "no-host", "never constructs the host",
                "does not spawn", "no host is started")),
            "docs/COMMANDS.md doctor entry must describe the no-host path: %r"
            % doc_line)
        self.assertIn("`--pin-host` writes the host pin", doc_line)

        with open(os.path.join(ROOT, "docs", "MIGRATION.md"), encoding="utf-8") as handle:
            migration = handle.read()
        exit_one = [line for line in migration.splitlines()
                    if line.startswith("| 1 |")]
        self.assertEqual(len(exit_one), 1)
        self.assertIn("doctor", exit_one[0])


@unittest.skipUnless(os.name == "nt", "doctor local checks target Windows")
class DoctorOnlinePathTest(DoctorTestBase):
    """The online path (spawn_host=True) still probes the host exactly once."""

    def test_spawn_host_true_probes_host_once_without_real_process(self):
        """With fake Host/GxWorks3 (no real process) the three host probes are
        reported OK and there are no offline skip rows; online check set stays
        14 (unchanged)."""
        self.host_cls.return_value = mock.Mock()
        self.gx_cls.return_value.info.return_value = {"openif_version": 35, "bits": 32}
        report = doctor.doctor(None, spawn_host=True)
        self.assertEqual(self.host_cls.call_count, 1)
        self.assertEqual(self.gx_cls.call_count, 1)
        self.assertEqual(self.host_cls.call_args.kwargs.get("exe"), self.exe)
        self.assertEqual(self.host_cls.call_args.kwargs.get("startup_timeout"), 20)
        self.assertIs(self.gx_cls.call_args.kwargs.get("host"),
                      self.host_cls.return_value)
        self.assertEqual(self.host_cls.return_value.close.call_count, 1)
        self.assertEqual([c["name"] for c in report["checks"]], ONLINE_CHECK_NAMES)
        self.assertEqual(report["summary"], {"total": 14, "failed": 0, "warnings": 0})
        by_name = self._by_name(report["checks"])
        self.assertEqual(by_name["host_spawn"]["message"],
                         "host started; OpenIF 35, 32-bit")
        self.assertTrue(by_name["openif_version"]["ok"])
        self.assertTrue(by_name["host_bits"]["ok"])
        self.assertNotIn("registry_check", by_name)
        self.assertNotIn("skipped (offline mode)",
                         " ".join(c["message"] for c in report["checks"]))

    def test_spawn_host_true_host_failure_is_error_and_closes_nothing(self):
        """A host construction failure is reported as an error-level host_spawn
        check; GxWorks3 is never constructed."""
        self.host_cls.side_effect = RuntimeError("boom")
        report = doctor.doctor(None, spawn_host=True)
        self.assertFalse(report["ok"])
        by_name = self._by_name(report["checks"])
        self.assertFalse(by_name["host_spawn"]["ok"])
        self.assertEqual(by_name["host_spawn"]["severity"], "error")
        self.assertEqual(by_name["host_spawn"]["message"], "host failed: boom")
        self.assertEqual(self.gx_cls.call_count, 0)
        self.assertEqual(report["summary"]["failed"], 1)

    def test_spawn_host_true_offline_skip_not_present_and_check_openif_false(self):
        """check_openif=False on the online path keeps the old behaviour: no
        host is constructed and no skip rows are fabricated."""
        report = doctor.doctor(None, spawn_host=True, check_openif=False)
        self.assertEqual(self.host_cls.call_count, 0)
        self.assertEqual(self.gx_cls.call_count, 0)
        names = [c["name"] for c in report["checks"]]
        for name in SKIPPED_NAMES:
            self.assertNotIn(name, names)


if __name__ == "__main__":
    unittest.main()
