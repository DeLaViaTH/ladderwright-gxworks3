"""Regression tests for the independent code-review fixes A1-A5.

Offline only: every host is a FakeHost from tests/fakes/host.py; no GX Works3
or Gxw3Host is started.

* A1 ``Project.status()`` maps the real host data keys
  (``PlcMode -> {"mode"}``, ``PlcRunStatus -> {"status"}``).
* A2 a run dir whose terminal ``receipt.json`` already exists is refused in
  preflight (``RECEIPT_IMMUTABLE``) before any backup/export/preview/import/
  save; the preview -> retry-until-APPLIED flow still never writes
  ``receipt.json`` until a committed apply.
* A3 ``Project.import_xml`` defaults to rebuild+save and goes through the
  strict save/cold-reopen gate; a token only reaches APPLIED on success.
* A4 ``run_action`` saves and cold-reopen-verifies before a committed receipt
  or token APPLIED; post-save failures are outcome_unknown/saved_unverified.
* A5 post-save host reads are classified and recorded (outcome_unknown side
  or terminal receipt), never a bare HostError and never committed.
"""
from __future__ import annotations

import os
import shutil
import unittest

try:
    from .helpers import (cold_reopen_fake, fixture_text, make_gx,
                          st_pou_payload, temp_project, temp_state, write_payload)
    from .fakes.host import FakeHost
except ImportError:  # discovery with -s tests
    from helpers import (cold_reopen_fake, fixture_text, make_gx,
                         st_pou_payload, temp_project, temp_state, write_payload)
    from fakes.host import FakeHost

from gxw3ctl import receipts, state
from gxw3ctl.errors import (EXIT_FAILURE, EXIT_REFUSED, EXIT_TIMEOUT, EXIT_VERIFY,
                            Gx3Error)
from gxw3ctl.host import HostError


class Base(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(self._cleanup)
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.text = fixture_text()

    def _cleanup(self):
        shutil.rmtree(self.state_dir, ignore_errors=True)
        os.environ.pop("GX3_ATTACH", None)

    def open(self, fake, **kw):
        gx = make_gx(fake, **kw)
        return gx, gx.open(self.path)

    def read_receipt(self, path):
        self.assertTrue(path and os.path.isfile(path), path)
        return state.read_json(path)


# ---------------------------------------------------------------------------
# A1: Project.status() host data key mapping
# ---------------------------------------------------------------------------
class StatusMappingTest(Base):
    def test_run_status_reads_the_host_status_key(self):
        fake = FakeHost(self.text, self.path)
        fake.run_status = 1
        _gx, project = self.open(fake)
        data = project.status()
        self.assertEqual(data["run_status"], 1)
        self.assertEqual(data["run_status_rc"], 0)
        self.assertEqual(data["mode"], 0)
        self.assertEqual(data["mode_rc"], 0)

    def test_fake_matches_real_host_plc_run_status_shape(self):
        fake = FakeHost(self.text, self.path)
        _gx, project = self.open(fake)
        self.assertEqual(project.plc_run_status(), {"status": 0})
        self.assertEqual(project.plc_mode(), {"mode": 0})

    def test_nonzero_rc_reports_none_and_keeps_rc(self):
        class _RcFake(FakeHost):
            def call(self, op, timeout=None, **fields):
                if op == "plc_run_status":
                    return {"ok": True, "rc": 1, "hr": 0, "data": {"status": 1}}
                return super().call(op, timeout=timeout, **fields)

        fake = _RcFake(self.text, self.path)
        _gx, project = self.open(fake)
        data = project.status()
        self.assertIsNone(data["run_status"])
        self.assertEqual(data["run_status_rc"], 1)


# ---------------------------------------------------------------------------
# A2: reused run dir refused in preflight (before any host mutation)
# ---------------------------------------------------------------------------
class RunDirImmutabilityTest(Base):
    def test_second_save_same_run_dir_refused_before_host(self):
        fake = FakeHost(self.text, self.path)
        _gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_save_once")
        first = project.save(run_dir=run)
        self.assertEqual(first["outcome"], "committed")
        self.assertTrue(os.path.isfile(os.path.join(run, "receipt.json")))
        with open(os.path.join(run, "receipt.json"), "rb") as handle:
            receipt_bytes = handle.read()
        calls_before = list(fake.calls)
        saves_before = fake.save_count
        with self.assertRaises(Gx3Error) as ctx:
            project.save(run_dir=run)
        exc = ctx.exception
        self.assertEqual(exc.code, "RECEIPT_IMMUTABLE")
        self.assertEqual(exc.stage, "receipt")
        self.assertEqual(exc.exit_code, EXIT_FAILURE)
        # no host call at all: no backup/export/flags/save was attempted
        self.assertEqual(fake.calls, calls_before)
        self.assertEqual(fake.save_count, saves_before)
        with open(os.path.join(run, "receipt.json"), "rb") as handle:
            self.assertEqual(handle.read(), receipt_bytes)

    def test_second_apply_same_run_dir_refused_before_import_or_save(self):
        fake = FakeHost(self.text, self.path)
        _gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_apply_once")
        payload = write_payload(self.dir, st_pou_payload())
        first = project.apply_xml(payload, rebuild=True, save=True, run_dir=run)
        self.assertEqual(first["outcome"], "committed")
        imports_before = len(fake.ops("import_xml"))
        rebuilds_before = len(fake.ops("rebuild"))
        saves_before = fake.save_count
        calls_before = list(fake.calls)
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(payload, rebuild=True, save=True, run_dir=run)
        exc = ctx.exception
        self.assertEqual(exc.code, "RECEIPT_IMMUTABLE")
        self.assertEqual(exc.exit_code, EXIT_FAILURE)
        self.assertEqual(exc.stage, "receipt")
        self.assertEqual(fake.calls, calls_before)
        self.assertEqual(len(fake.ops("import_xml")), imports_before)
        self.assertEqual(len(fake.ops("rebuild")), rebuilds_before)
        self.assertEqual(fake.save_count, saves_before)

    def test_preview_and_retry_until_applied_keep_terminal_receipt_free(self):
        fake = FakeHost(self.text, self.path, import_errors=1)
        _gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_retry")
        payload = write_payload(self.dir, st_pou_payload())
        prev = project.apply_xml(payload, rebuild=True, save=True, dry_run=True,
                                 run_dir=run)
        self.assertEqual(prev["outcome"], "preview")
        self.assertTrue(prev["token"])
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(payload, run_dir=run, token=prev["token"])
        self.assertEqual(ctx.exception.code, "GX_IMPORT_ERRORS")
        self.assertEqual(os.path.basename(ctx.exception.receipt),
                         "rejected_receipt.json")
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        token = state.read_json(os.path.join(run, "token.json"))
        self.assertIsNotNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])
        # the consumed-but-not-APPLIED token is retryable; success writes the
        # terminal receipt and only then marks the token APPLIED
        fake.import_errors = 0
        applied = project.apply_xml(payload, run_dir=run, token=prev["token"])
        self.assertEqual(applied["outcome"], "committed")
        self.assertEqual(applied["receipt"], os.path.join(run, "receipt.json"))
        token = state.read_json(os.path.join(run, "token.json"))
        self.assertIsNotNone(token["applied_at"])

    def test_second_action_same_run_dir_refused_before_host(self):
        fake = FakeHost(self.text, self.path)
        _gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_action_once")
        first = project.build(run_dir=run)
        self.assertEqual(first["outcome"], "committed")
        calls_before = list(fake.calls)
        saves_before = fake.save_count
        with self.assertRaises(Gx3Error) as ctx:
            project.build(run_dir=run)
        self.assertEqual(ctx.exception.code, "RECEIPT_IMMUTABLE")
        self.assertEqual(ctx.exception.exit_code, EXIT_FAILURE)
        self.assertEqual(fake.calls, calls_before)
        self.assertEqual(fake.save_count, saves_before)

    def test_replay_after_applied_keeps_token_replayed_and_receipt(self):
        fake = FakeHost(self.text, self.path)
        _gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_replay")
        payload = write_payload(self.dir, st_pou_payload())
        prev = project.apply_xml(payload, dry_run=True, run_dir=run)
        applied = project.apply_xml(payload, run_dir=run, token=prev["token"])
        self.assertEqual(applied["outcome"], "committed")
        receipt_before = self.read_receipt(os.path.join(run, "receipt.json"))
        imports, saves = len(fake.ops("import_xml")), fake.save_count
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(payload, run_dir=run, token=prev["token"])
        self.assertEqual(ctx.exception.code, "TOKEN_REPLAYED")
        self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
        self.assertEqual(os.path.basename(ctx.exception.receipt),
                         "refusal_receipt.json")
        self.assertEqual(self.read_receipt(os.path.join(run, "receipt.json")),
                         receipt_before)
        self.assertEqual(len(fake.ops("import_xml")), imports)
        self.assertEqual(fake.save_count, saves)


# ---------------------------------------------------------------------------
# A3: import_xml goes through the strict save + cold-reopen gate
# ---------------------------------------------------------------------------
class ImportXmlGateTest(Base):
    def test_import_xml_token_apply_saves_cold_reopens_and_persists(self):
        fake = FakeHost(self.text, self.path)
        _gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_import_gate")
        payload = write_payload(self.dir, st_pou_payload())
        before_sha = state.sha256_file(self.path)
        prev = project.import_xml(payload, dry_run=True, run_dir=run)
        self.assertEqual(prev["outcome"], "preview")
        self.assertTrue(prev["token"])
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        self.assertEqual(fake.ops("import_xml"), [])
        self.assertEqual(fake.save_count, 0)

        result = project.import_xml(payload, run_dir=run, token=prev["token"])
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(fake.save_count, 1)
        self.assertEqual(len(fake.ops("import_xml")), 1)
        self.assertEqual(len(fake.ops("rebuild")), 1)
        receipt = self.read_receipt(result["receipt"])
        self.assertEqual(receipt["outcome"], "committed")
        self.assertTrue(receipt["cold_reopen"]["ok"])
        self.assertTrue(receipt["offline_verify"]["ok"])
        self.assertEqual(receipt["after"]["file_sha256"],
                         state.sha256_file(self.path))
        self.assertNotEqual(state.sha256_file(self.path), before_sha)
        token = state.read_json(os.path.join(run, "token.json"))
        self.assertIsNotNone(token["consumed_at"])
        self.assertIsNotNone(token["applied_at"])
        persisted = cold_reopen_fake()(self.path, None)
        self.assertTrue(persisted["ok"], persisted.get("errors"))
        self.assertIn('name="FB_New"', persisted["export_text"])

    def test_import_xml_failed_cold_reopen_does_not_apply_token(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake, cold_ok=False)
        run = os.path.join(self.dir, "run_import_cold_fail")
        payload = write_payload(self.dir, st_pou_payload())
        prev = project.import_xml(payload, dry_run=True, run_dir=run)
        with self.assertRaises(Gx3Error) as ctx:
            project.import_xml(payload, run_dir=run, token=prev["token"])
        self.assertEqual(ctx.exception.code, "COLD_REOPEN_FAILED")
        self.assertEqual(ctx.exception.exit_code, EXIT_VERIFY)
        self.assertEqual(os.path.basename(ctx.exception.receipt),
                         "saved_unverified_receipt.json")
        receipt = self.read_receipt(ctx.exception.receipt)
        self.assertEqual(receipt["outcome"], "saved_unverified")
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        token = state.read_json(os.path.join(run, "token.json"))
        self.assertIsNotNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])
        self.assertEqual(fake.save_count, 1)

    def test_import_xml_save_host_error_does_not_apply_token(self):
        fake = FakeHost(self.text, self.path, save_fails=True)
        _gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_import_save_fail")
        payload = write_payload(self.dir, st_pou_payload())
        prev = project.import_xml(payload, dry_run=True, run_dir=run)
        with self.assertRaises(Gx3Error) as ctx:
            project.import_xml(payload, run_dir=run, token=prev["token"])
        self.assertEqual(ctx.exception.code, "OUTCOME_UNKNOWN")
        self.assertEqual(os.path.basename(ctx.exception.receipt),
                         "outcome_unknown_receipt.json")
        receipt = self.read_receipt(ctx.exception.receipt)
        self.assertEqual(receipt["outcome"], "outcome_unknown")
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        token = state.read_json(os.path.join(run, "token.json"))
        self.assertIsNotNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])
        self.assertEqual(fake.save_count, 1)


# ---------------------------------------------------------------------------
# A4: run_action saves + cold-reopens before committed / token APPLIED
# ---------------------------------------------------------------------------
class _MutatingObjectsHost(FakeHost):
    """FakeHost whose rename_object changes the exported content."""

    def check(self, op, allow=(), timeout=None, **fields):
        if op == "rename_object":
            self.calls.append({"op": op, **fields})
            self.export_text = self.export_text.replace(
                'name="%s"' % fields.get("name"),
                'name="%s"' % fields.get("new_name"))
            return {}
        return super().check(op, allow=allow, timeout=timeout, **fields)


class RunActionPersistGateTest(Base):
    def test_build_saves_and_cold_reopens_before_commit(self):
        fake = FakeHost(self.text, self.path)
        _gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_build")
        result = project.build(run_dir=run)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(fake.save_count, 1)
        self.assertEqual(len(fake.ops("build")), 1)
        receipt = self.read_receipt(result["receipt"])
        self.assertEqual(receipt["outcome"], "committed")
        self.assertTrue(receipt["cold_reopen"]["ok"])
        self.assertTrue(receipt["offline_verify"]["ok"])
        self.assertEqual(receipt["after"]["file_sha256"],
                         state.sha256_file(self.path))
        self.assertTrue(any(c["name"] == "cold_reopen" and c["ok"]
                            for c in receipt["checks"]))

    def test_rename_object_saves_and_commits_with_real_after_hash(self):
        fake = _MutatingObjectsHost(self.text, self.path)
        _gx, project = self.open(fake)
        result = project.rename_object("ProgPou", "ProgRenamed", consent=True)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(fake.save_count, 1)
        self.assertFalse(result["diff_summary"]["equal"])
        receipt = self.read_receipt(result["receipt"])
        self.assertEqual(receipt["outcome"], "committed")
        self.assertTrue(receipt["cold_reopen"]["ok"])
        self.assertEqual(receipt["after"]["file_sha256"],
                         state.sha256_file(self.path))

    def test_require_diff_no_change_is_no_op_before_save(self):
        fake = FakeHost(self.text, self.path)
        _gx, project = self.open(fake)
        with self.assertRaises(Gx3Error) as ctx:
            project.rename_object("ProgPou", "ProgPou", consent=True)
        self.assertEqual(ctx.exception.code, "NO_CHANGE")
        self.assertEqual(ctx.exception.exit_code, EXIT_VERIFY)
        self.assertEqual(fake.save_count, 0, "no-op must be rejected before save")
        self.assertEqual(len(fake.ops("rename_object")), 1)
        receipt = self.read_receipt(ctx.exception.receipt)
        self.assertEqual(receipt["outcome"], "no_op")

    def test_post_save_host_failure_is_outcome_unknown_not_committed(self):
        fake = FakeHost(self.text, self.path, save_fails=True)
        _gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_build_save_death")
        with self.assertRaises(Gx3Error) as ctx:
            project.build(run_dir=run)
        exc = ctx.exception
        self.assertNotIsInstance(exc, HostError)
        self.assertEqual(exc.code, "OUTCOME_UNKNOWN")
        self.assertEqual(fake.save_count, 1)
        receipt = self.read_receipt(exc.receipt)
        self.assertEqual(receipt["outcome"], "outcome_unknown")
        self.assertNotEqual(receipt["outcome"], "committed")

    def test_failed_cold_reopen_is_saved_unverified(self):
        fake = FakeHost(self.text, self.path)
        _gx, project = self.open(fake, cold_ok=False)
        run = os.path.join(self.dir, "run_build_cold_fail")
        with self.assertRaises(Gx3Error) as ctx:
            project.build(run_dir=run)
        self.assertEqual(ctx.exception.code, "COLD_REOPEN_FAILED")
        self.assertEqual(ctx.exception.exit_code, EXIT_VERIFY)
        self.assertEqual(fake.save_count, 1)
        receipt = self.read_receipt(ctx.exception.receipt)
        self.assertEqual(receipt["outcome"], "saved_unverified")
        self.assertEqual(os.path.basename(ctx.exception.receipt),
                         "receipt.json")


# ---------------------------------------------------------------------------
# A5: post-save host reads are classified and recorded
# ---------------------------------------------------------------------------
class _PostSaveFailHost(FakeHost):
    """Raise once on a chosen op after the first save (or a timeout)."""

    def __init__(self, *args, fail_op="export_xml", timeout=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fail_op = fail_op
        self.timeout = timeout
        self.armed = False
        self.failed = False

    def check(self, op, allow=(), timeout=None, **fields):
        if op == "save":
            self.armed = True
        if op == self.fail_op and self.armed and not self.failed:
            self.armed = False
            self.failed = True
            self.calls.append({"op": op})
            if self.timeout:
                raise Gx3Error("HOST_TIMEOUT", "timed out after save",
                               stage="host", exit_code=EXIT_TIMEOUT)
            raise HostError("host exited during %s" % op)
        return super().check(op, allow=allow, timeout=timeout, **fields)


class PostSaveHostReadTest(Base):
    def test_save_export_host_error_after_save_is_classified(self):
        fake = _PostSaveFailHost(self.text, self.path, fail_op="export_xml")
        _gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_save_export_death")
        with self.assertRaises(Gx3Error) as ctx:
            project.save(run_dir=run)
        exc = ctx.exception
        self.assertNotIsInstance(exc, HostError)
        self.assertEqual(exc.code, "OUTCOME_UNKNOWN")
        self.assertEqual(exc.exit_code, EXIT_FAILURE)
        self.assertEqual(fake.save_count, 1)
        self.assertTrue(exc.receipt and os.path.isfile(exc.receipt))
        receipt = self.read_receipt(exc.receipt)
        self.assertEqual(receipt["outcome"], "outcome_unknown")
        self.assertEqual(os.path.dirname(os.path.abspath(exc.receipt)),
                         os.path.abspath(run))

    def test_save_export_timeout_after_save_is_host_timeout_receipt(self):
        fake = _PostSaveFailHost(self.text, self.path, fail_op="export_xml",
                                 timeout=True)
        _gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_save_export_timeout")
        with self.assertRaises(Gx3Error) as ctx:
            project.save(run_dir=run)
        exc = ctx.exception
        self.assertEqual(exc.code, "HOST_TIMEOUT")
        self.assertEqual(exc.exit_code, EXIT_TIMEOUT)
        receipt = self.read_receipt(exc.receipt)
        self.assertEqual(receipt["outcome"], "outcome_unknown")

    def test_persist_verify_flags_host_error_after_save_is_classified(self):
        fake = _PostSaveFailHost(self.text, self.path, fail_op="flags")
        _gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_save_flags_death")
        with self.assertRaises(Gx3Error) as ctx:
            project.save(run_dir=run)
        exc = ctx.exception
        self.assertNotIsInstance(exc, HostError)
        self.assertEqual(exc.code, "OUTCOME_UNKNOWN")
        self.assertEqual(fake.save_count, 1)
        receipt = self.read_receipt(exc.receipt)
        self.assertEqual(receipt["outcome"], "outcome_unknown")

    def test_xml_change_flags_host_error_after_save_has_receipt(self):
        fake = _PostSaveFailHost(self.text, self.path, fail_op="flags")
        _gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_apply_flags_death")
        payload = write_payload(self.dir, st_pou_payload())
        prev = project.apply_xml(payload, dry_run=True, run_dir=run)
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(payload, run_dir=run, token=prev["token"])
        exc = ctx.exception
        self.assertNotIsInstance(exc, HostError)
        self.assertEqual(exc.code, "OUTCOME_UNKNOWN")
        self.assertEqual(fake.save_count, 1)
        self.assertEqual(os.path.basename(exc.receipt),
                         "outcome_unknown_receipt.json")
        receipt = self.read_receipt(exc.receipt)
        self.assertEqual(receipt["outcome"], "outcome_unknown")
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        token = state.read_json(os.path.join(run, "token.json"))
        self.assertIsNotNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])


if __name__ == "__main__":
    unittest.main()
