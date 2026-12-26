"""D1/R4/R5 regression tests: a token call never overwrites the preview records.

Offline only (fake host); no GX Works3 / Gxw3Host is started.

Run-dir record layout under test:

* ``preview.json`` / ``preview_receipt.json`` -- written by the preview/dry-run
  call only; an apply that presents a token never rewrites them;
* ``receipt.json`` -- the terminal apply receipt (immutable, never written by a
  pre-mutation refusal);
* ``refusal_receipt.json`` (then ``refusal_receipt_2.json``, ...) -- a refusal
  that happens before any mutation (token refusal / validation failure), token
  stays unburned, project file untouched;
* ``no_op_receipt.json`` (then ``no_op_receipt_2.json``, ...) -- a no-change
  outcome on an apply call (the preview records stay intact);
* ``verify_receipt.json`` (then ``verify_receipt_2.json``, ...) -- a token-bearing
  ``dry_run=True`` call (R4: verify-only; the binding is checked, the token is
  not consumed, nothing mutates, no token is created or re-issued);
* ``payload.xml`` / ``export_before.xml`` -- the preview's artifacts; a refused
  token apply must leave them byte-identical (R5).
"""
from __future__ import annotations

import os
import re
import shutil
import unittest
from unittest import mock

try:
    from .helpers import (fixture_text, make_gx, st_pou_payload, temp_project,
                          temp_state, write_payload)
    from .fakes.host import FakeHost
except ImportError:  # discovery with -s tests
    from helpers import (fixture_text, make_gx, st_pou_payload, temp_project,
                         temp_state, write_payload)
    from fakes.host import FakeHost

from gxw3ctl import commit, receipts, state
from gxw3ctl.errors import EXIT_REFUSED, Gx3Error

# Valid XML text whose offline validation reports at least one error
# (device comment on Z0 -- see test_m0_gate/test_device_comment_z_rejected).
INVALID_XML = (
    '<project xmlns="http://www.plcopen.org/xml/tc6_0201">'
    '<types><dataTypes /><pous /></types><instances><configurations>'
    '<configuration name="" /></configurations></instances><addData>'
    '<data name="http://www.mitsubishielectric.com/xml/projectDeviceCommentLists">'
    '<projectDeviceCommentLists><deviceCommentList name="COMMENT" isCommon="true">'
    '<device name="Z0"><comment number="7"><html xmlns="http://www.w3.org/1999/xhtml">x</html>'
    '</comment></device></deviceCommentList></projectDeviceCommentLists>'
    '</data></addData></project>')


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

    def open(self, fake):
        gx = make_gx(fake)
        return gx, gx.open(self.path)

    def read_bytes(self, *parts):
        with open(os.path.join(*parts), "rb") as handle:
            return handle.read()

    def token_record(self, run):
        return state.read_json(os.path.join(run, "token.json"))

    PREVIEW_FILES = ("preview.json", "preview_receipt.json", "payload.xml",
                     "export_before.xml")

    def snapshot_preview(self, run, names=None):
        snapshot = {}
        for name in (self.PREVIEW_FILES if names is None else names):
            if os.path.isfile(os.path.join(run, name)):
                snapshot[name] = self.read_bytes(run, name)
        return snapshot

    def assert_preview_files_unchanged(self, run, snapshot):
        self.assertEqual(self.snapshot_preview(run, sorted(snapshot)), snapshot,
                         "preview records/artifacts must be byte-identical")

    def assert_preview_untouched(self, run, preview_json_bytes, preview_receipt_bytes):
        self.assertEqual(self.read_bytes(run, "preview.json"), preview_json_bytes,
                         "preview.json must not be rewritten")
        self.assertEqual(self.read_bytes(run, "preview_receipt.json"),
                         preview_receipt_bytes,
                         "preview_receipt.json must not be rewritten")

    def assert_refusal_record(self, exc, run, code=None, terminal_absent=True):
        path = exc.receipt
        self.assertTrue(path, "a pre-mutation refusal must carry its receipt path")
        full = os.path.abspath(path)
        self.assertEqual(os.path.dirname(full), os.path.abspath(run))
        self.assertNotIn(os.path.basename(full),
                         ("preview.json", "preview_receipt.json", "receipt.json"))
        self.assertTrue(os.path.isfile(full), full)
        record = state.read_json(full)
        self.assertEqual(record["outcome"], "rejected")
        self.assertEqual(receipts.validate_receipt(record), [])
        if code:
            self.assertIn(code, str(record.get("recover_note")))
        # the terminal apply receipt is not occupied by a pre-mutation refusal
        # (it may already exist from an earlier committed apply)
        if terminal_absent:
            self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        return full, record


class PreviewTokenOrderTest(Base):
    def test_preview_apply_replay_keeps_preview_record_and_refusal_on_own_path(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_tx")
        payload = write_payload(self.dir, st_pou_payload())
        prev = project.apply_xml(payload, rebuild=True, save=True, dry_run=True,
                                 run_dir=run)
        self.assertEqual(prev["outcome"], "preview")
        self.assertTrue(prev["token"])
        preview_json_bytes = self.read_bytes(run, "preview.json")
        preview_receipt_bytes = self.read_bytes(run, "preview_receipt.json")
        preview_record = state.read_json(os.path.join(run, "preview.json"))
        preview_receipt_record = state.read_json(os.path.join(run, "preview_receipt.json"))
        self.assertEqual(preview_receipt_record["outcome"], "preview")
        self.assertTrue(preview_record["dry_run"])
        token = self.token_record(run)
        self.assertIsNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])

        applied = project.apply_xml(payload, rebuild=True, save=True, run_dir=run,
                                    token=prev["token"])
        self.assertEqual(applied["outcome"], "committed")
        # (a)+(b) the preview record and the preview receipt survive the apply
        self.assert_preview_untouched(run, preview_json_bytes, preview_receipt_bytes)
        self.assertEqual(state.read_json(os.path.join(run, "preview.json")),
                         preview_record)
        # the apply receipt is its own file and burns the token only on commit
        self.assertEqual(applied["receipt"], os.path.join(run, "receipt.json"))
        receipt = state.read_json(applied["receipt"])
        self.assertEqual(receipt["outcome"], "committed")
        self.assertEqual(receipts.validate_receipt(receipt), [])
        self.assertTrue(receipt["token"]["consumed"])
        burned = self.token_record(run)
        self.assertIsNotNone(burned["consumed_at"])
        self.assertIsNotNone(burned["applied_at"])

        imports = len(fake.ops("import_xml"))
        saves = len(fake.ops("save"))
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(payload, rebuild=True, save=True, run_dir=run,
                              token=prev["token"])
        self.assertEqual(ctx.exception.code, "TOKEN_REPLAYED")
        self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
        # (c) the refusal lands in a different path with outcome rejected
        refusal_path, refusal = self.assert_refusal_record(ctx.exception, run,
                                                           "TOKEN_REPLAYED",
                                                           terminal_absent=False)
        self.assertEqual(os.path.basename(refusal_path), "refusal_receipt.json")
        # the replay never rewrites the preview, the terminal receipt or the token
        self.assert_preview_untouched(run, preview_json_bytes, preview_receipt_bytes)
        self.assertEqual(state.read_json(os.path.join(run, "receipt.json")), receipt)
        self.assertEqual(self.token_record(run), burned)
        self.assertEqual(len(fake.ops("import_xml")), imports)
        self.assertEqual(len(fake.ops("save")), saves)

    def test_token_refusal_keeps_token_unburned_and_preview_untouched(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_drift")
        payload = write_payload(self.dir, st_pou_payload())
        original = self.read_bytes(self.path)
        prev = project.apply_xml(payload, rebuild=True, save=True, dry_run=True,
                                 run_dir=run)
        preview_json_bytes = self.read_bytes(run, "preview.json")
        preview_receipt_bytes = self.read_bytes(run, "preview_receipt.json")
        # drift the project file after the preview
        with open(self.path, "ab") as handle:
            handle.write(b"\0")
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(payload, rebuild=True, save=True, run_dir=run,
                              token=prev["token"])
        self.assertEqual(ctx.exception.code, "TOKEN_STATE_MISMATCH")
        self.assert_refusal_record(ctx.exception, run, "TOKEN_STATE_MISMATCH")
        self.assert_preview_untouched(run, preview_json_bytes, preview_receipt_bytes)
        # (d) the refused token is not burned and nothing mutated
        token = self.token_record(run)
        self.assertIsNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])
        self.assertEqual(fake.ops("import_xml"), [])
        self.assertEqual(fake.ops("save"), [])
        # restoring the exact bytes lets the same token apply and burn
        state.write_bytes(self.path, original)
        result = project.apply_xml(payload, rebuild=True, save=True, run_dir=run,
                                   token=prev["token"])
        self.assertEqual(result["outcome"], "committed")
        burned = self.token_record(run)
        self.assertIsNotNone(burned["consumed_at"])
        self.assertIsNotNone(burned["applied_at"])
        self.assert_preview_untouched(run, preview_json_bytes, preview_receipt_bytes)
        self.assertEqual(state.read_json(os.path.join(run, "receipt.json"))["outcome"],
                         "committed")
        # the earlier refusal record survives the later apply
        self.assertTrue(os.path.isfile(ctx.exception.receipt))

    def test_refusals_never_collide_with_each_other(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_refusals")
        payload = write_payload(self.dir, st_pou_payload())
        prev = project.apply_xml(payload, rebuild=False, save=False, dry_run=True,
                                 run_dir=run)
        preview_json_bytes = self.read_bytes(run, "preview.json")
        preview_receipt_bytes = self.read_bytes(run, "preview_receipt.json")
        paths = []
        for _ in range(2):
            with self.assertRaises(Gx3Error) as ctx:
                project.apply_xml(payload, rebuild=False, save=False, run_dir=run,
                                  token="not-the-issued-token")
            self.assertEqual(ctx.exception.code, "TOKEN_INVALID")
            paths.append(ctx.exception.receipt)
        self.assertEqual(len(set(paths)), 2, paths)
        self.assertEqual(sorted(os.path.basename(p) for p in paths),
                         ["refusal_receipt.json", "refusal_receipt_2.json"])
        for path in paths:
            record = state.read_json(path)
            self.assertEqual(record["outcome"], "rejected")
            self.assertEqual(receipts.validate_receipt(record), [])
        self.assert_preview_untouched(run, preview_json_bytes, preview_receipt_bytes)
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        token = self.token_record(run)
        self.assertIsNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])
        # the preview token still applies after the refusals
        result = project.apply_xml(payload, rebuild=False, save=False, run_dir=run,
                                   token=prev["token"])
        self.assertEqual(result["outcome"], "committed")
        self.assertIsNotNone(self.token_record(run)["consumed_at"])

    def test_validation_failure_on_apply_keeps_preview_records(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_validate")
        payload = write_payload(self.dir, st_pou_payload())
        prev = project.apply_xml(payload, rebuild=False, save=False, dry_run=True,
                                 run_dir=run)
        self.assertTrue(prev["token"])
        preview_json_bytes = self.read_bytes(run, "preview.json")
        preview_receipt_bytes = self.read_bytes(run, "preview_receipt.json")
        with self.assertRaises(Gx3Error) as ctx:
            commit.run_xml_change(project, "apply_xml",
                                  payload_bytes=INVALID_XML.encode("utf-16"),
                                  rebuild=False, save=False, run_dir=run,
                                  token=prev["token"])
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
        self.assert_refusal_record(ctx.exception, run, "VALIDATION_FAILED")
        self.assert_preview_untouched(run, preview_json_bytes, preview_receipt_bytes)
        token = self.token_record(run)
        self.assertIsNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])
        self.assertEqual(fake.ops("import_xml"), [])
        self.assertEqual(fake.ops("save"), [])

    def test_no_change_apply_with_token_keeps_preview_records(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_nochange")
        payload_bytes = st_pou_payload()
        prev = project.apply_xml(write_payload(self.dir, payload_bytes),
                                 rebuild=False, save=False, dry_run=True, run_dir=run)
        self.assertEqual(prev["outcome"], "preview")
        preview_json_bytes = self.read_bytes(run, "preview.json")
        preview_receipt_bytes = self.read_bytes(run, "preview_receipt.json")
        result = commit.run_xml_change(
            project, "apply_xml", payload_bytes=payload_bytes,
            expected_after_text=self.text, rebuild=False, save=False,
            run_dir=run, token=prev["token"])
        self.assertEqual(result["outcome"], "no_op")
        self.assertEqual(os.path.basename(result["receipt"]), "no_op_receipt.json")
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        self.assert_preview_untouched(run, preview_json_bytes, preview_receipt_bytes)
        no_op = state.read_json(result["receipt"])
        self.assertEqual(no_op["outcome"], "no_op")
        self.assertEqual(receipts.validate_receipt(no_op), [])
        token = self.token_record(run)
        self.assertIsNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])
        self.assertEqual(fake.ops("import_xml"), [])
        self.assertEqual(fake.ops("save"), [])

    def test_preview_backup_failure_on_apply_keeps_preview_records(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_preflight")
        payload = write_payload(self.dir, st_pou_payload())
        prev = project.apply_xml(payload, rebuild=False, save=False, dry_run=True,
                                 run_dir=run)
        preview_json_bytes = self.read_bytes(run, "preview.json")
        preview_receipt_bytes = self.read_bytes(run, "preview_receipt.json")
        with mock.patch.object(state, "backup_project",
                               side_effect=Gx3Error("BACKUP_FAILED", "disk full",
                                                    stage="preflight",
                                                    exit_code=EXIT_REFUSED)):
            with self.assertRaises(Gx3Error) as ctx:
                project.apply_xml(payload, rebuild=False, save=False, run_dir=run,
                                  token=prev["token"])
        self.assertEqual(ctx.exception.code, "BACKUP_FAILED")
        refusal_path = os.path.join(run, "refusal_receipt.json")
        self.assertTrue(os.path.isfile(refusal_path))
        record = state.read_json(refusal_path)
        self.assertEqual(record["outcome"], "rejected")
        self.assertEqual(receipts.validate_receipt(record), [])
        self.assert_preview_untouched(run, preview_json_bytes, preview_receipt_bytes)
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        token = self.token_record(run)
        self.assertIsNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])


class PreviewTokenSaveOrderTest(Base):
    def test_save_token_two_step_keeps_preview_records(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_save")
        prev = project.save(run_dir=run, dry_run=True)
        self.assertEqual(prev["outcome"], "preview")
        self.assertTrue(prev["token"])
        preview_json_bytes = self.read_bytes(run, "preview.json")
        preview_receipt_bytes = self.read_bytes(run, "preview_receipt.json")
        result = project.save(run_dir=run, token=prev["token"])
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(result["receipt"], os.path.join(run, "receipt.json"))
        self.assert_preview_untouched(run, preview_json_bytes, preview_receipt_bytes)
        burned = self.token_record(run)
        self.assertIsNotNone(burned["consumed_at"])
        self.assertIsNotNone(burned["applied_at"])
        self.assertEqual(state.read_json(result["receipt"])["outcome"], "committed")
        saves = len(fake.ops("save"))
        with self.assertRaises(Gx3Error) as ctx:
            project.save(run_dir=run, token=prev["token"])
        self.assertEqual(ctx.exception.code, "TOKEN_REPLAYED")
        self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
        refusal_path, refusal = self.assert_refusal_record(ctx.exception, run,
                                                           "TOKEN_REPLAYED",
                                                           terminal_absent=False)
        self.assertEqual(os.path.basename(refusal_path), "refusal_receipt.json")
        # replay never reaches the host save and leaves preview/token alone
        self.assertEqual(len(fake.ops("save")), saves)
        self.assert_preview_untouched(run, preview_json_bytes, preview_receipt_bytes)
        self.assertEqual(self.token_record(run), burned)
        self.assertEqual(state.read_json(result["receipt"]), state.read_json(
            os.path.join(run, "receipt.json")))

    def test_save_token_refusal_keeps_token_unburned(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_save_refusal")
        original = self.read_bytes(self.path)
        prev = project.save(run_dir=run, dry_run=True)
        preview_json_bytes = self.read_bytes(run, "preview.json")
        preview_receipt_bytes = self.read_bytes(run, "preview_receipt.json")
        with open(self.path, "ab") as handle:
            handle.write(b"\0")
        with self.assertRaises(Gx3Error) as ctx:
            project.save(run_dir=run, token=prev["token"])
        self.assertEqual(ctx.exception.code, "TOKEN_STATE_MISMATCH")
        self.assert_refusal_record(ctx.exception, run, "TOKEN_STATE_MISMATCH")
        self.assert_preview_untouched(run, preview_json_bytes, preview_receipt_bytes)
        self.assertEqual(fake.ops("save"), [])
        token = self.token_record(run)
        self.assertIsNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])
        # the refused save token is not burned: after undoing the drift it applies
        state.write_bytes(self.path, original)
        result = project.save(run_dir=run, token=prev["token"])
        self.assertEqual(result["outcome"], "committed")
        burned = self.token_record(run)
        self.assertIsNotNone(burned["consumed_at"])
        self.assertIsNotNone(burned["applied_at"])
        self.assert_preview_untouched(run, preview_json_bytes, preview_receipt_bytes)

    def test_cross_kind_refusal_keeps_the_save_preview(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_save_kind")
        prev = project.save(run_dir=run, dry_run=True)
        preview_json_bytes = self.read_bytes(run, "preview.json")
        preview_receipt_bytes = self.read_bytes(run, "preview_receipt.json")
        with self.assertRaises(Gx3Error) as ctx:
            commit.run_xml_change(project, "import_xml",
                                  payload_bytes=st_pou_payload(), run_dir=run,
                                  token=prev["token"], rebuild=False, save=False)
        self.assertEqual(ctx.exception.code, "TOKEN_KIND_MISMATCH")
        self.assert_refusal_record(ctx.exception, run, "TOKEN_KIND_MISMATCH")
        self.assert_preview_untouched(run, preview_json_bytes, preview_receipt_bytes)
        self.assertEqual(fake.ops("import_xml"), [])
        self.assertEqual(fake.ops("save"), [])
        token = self.token_record(run)
        self.assertIsNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])
        # the save token still applies after the cross-kind refusal
        result = project.save(run_dir=run, token=prev["token"])
        self.assertEqual(result["outcome"], "committed")
        self.assertIsNotNone(self.token_record(run)["consumed_at"])
        self.assert_preview_untouched(run, preview_json_bytes, preview_receipt_bytes)


class PreviewTokenActionOrderTest(Base):
    def test_action_token_two_step_keeps_preview_records(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_build")
        prev = project.build(dry_run=True, run_dir=run)
        self.assertEqual(prev["outcome"], "preview")
        self.assertTrue(prev["token"])
        preview_json_bytes = self.read_bytes(run, "preview.json")
        preview_receipt_bytes = self.read_bytes(run, "preview_receipt.json")
        applied = commit.run_action(project, "build",
                                    lambda p, _pipe: p._build_raw(),
                                    run_dir=run, token=prev["token"])
        self.assertEqual(applied["outcome"], "committed")
        self.assertEqual(applied["receipt"], os.path.join(run, "receipt.json"))
        self.assert_preview_untouched(run, preview_json_bytes, preview_receipt_bytes)
        burned = self.token_record(run)
        self.assertIsNotNone(burned["consumed_at"])
        self.assertIsNotNone(burned["applied_at"])
        with self.assertRaises(Gx3Error) as ctx:
            commit.run_action(project, "build", lambda p, _pipe: p._build_raw(),
                              run_dir=run, token=prev["token"])
        self.assertEqual(ctx.exception.code, "TOKEN_REPLAYED")
        self.assert_refusal_record(ctx.exception, run, "TOKEN_REPLAYED",
                                   terminal_absent=False)
        self.assert_preview_untouched(run, preview_json_bytes, preview_receipt_bytes)
        self.assertEqual(self.token_record(run), burned)


class TokenDryRunVerifyOnlyTest(Base):
    """R4: a token-bearing ``dry_run=True`` call is verify-only.

    Chosen semantics: the token binding (state hash, payload hash/tool kind,
    target) is validated WITHOUT consuming the token; nothing mutates, the
    preview records and artifacts stay byte-identical, no token is created or
    re-issued (result ``token`` is None), and the record lands on the
    non-colliding ``verify_receipt(_N).json`` path.  A binding mismatch is a
    pre-mutation refusal (``refusal_receipt(_N).json``, token unburned).
    """

    def test_token_dry_run_is_verify_only_for_apply_xml(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_verify_apply")
        payload = write_payload(self.dir, st_pou_payload())
        prev = project.apply_xml(payload, rebuild=True, save=True, dry_run=True,
                                 run_dir=run)
        self.assertEqual(prev["outcome"], "preview")
        self.assertTrue(prev["token"])
        snapshot = self.snapshot_preview(run)
        self.assertEqual(set(snapshot), set(Base.PREVIEW_FILES))

        verify = project.apply_xml(payload, rebuild=True, save=True, dry_run=True,
                                   run_dir=run, token=prev["token"])
        self.assertEqual(verify["outcome"], "preview")
        self.assertIs(verify["verify_only"], True)
        self.assertIsNone(verify["token"],
                          "a verify-only call must not re-issue the token")
        self.assertEqual(os.path.basename(verify["receipt"]), "verify_receipt.json")
        record = state.read_json(verify["receipt"])
        self.assertEqual(record["outcome"], "preview")
        self.assertEqual(receipts.validate_receipt(record), [])
        # preview records AND the preview's payload/export artifacts are intact
        self.assert_preview_files_unchanged(run, snapshot)
        preview_record = state.read_json(os.path.join(run, "preview.json"))
        self.assertIs(preview_record["dry_run"], True)
        self.assertEqual(preview_record["payload_sha256"],
                         state.sha256_bytes(snapshot["payload.xml"]))
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        # the token is not burned by a verify-only call
        token = self.token_record(run)
        self.assertIsNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])
        self.assertEqual(fake.ops("import_xml"), [])
        self.assertEqual(fake.ops("save"), [])
        # a second verify gets its own side path and still leaves preview intact
        again = project.apply_xml(payload, rebuild=True, save=True, dry_run=True,
                                  run_dir=run, token=prev["token"])
        self.assertEqual(os.path.basename(again["receipt"]), "verify_receipt_2.json")
        self.assert_preview_files_unchanged(run, snapshot)
        # the same token still applies for real afterwards (single-use, unburned)
        applied = project.apply_xml(payload, rebuild=True, save=True, run_dir=run,
                                    token=prev["token"])
        self.assertEqual(applied["outcome"], "committed")
        self.assertEqual(applied["receipt"], os.path.join(run, "receipt.json"))
        self.assert_preview_files_unchanged(run, snapshot)
        burned = self.token_record(run)
        self.assertIsNotNone(burned["consumed_at"])
        self.assertIsNotNone(burned["applied_at"])

    def test_token_dry_run_with_a_different_payload_is_refused(self):
        # R4 repro B: the old code rewrote preview.json with the OTHER payload's
        # hash while the token stayed bound to the previewed payload.
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_verify_other")
        payload = write_payload(self.dir, st_pou_payload())
        other = write_payload(self.dir, st_pou_payload(name="FB_Other"),
                              name="other_payload.xml")
        prev = project.apply_xml(payload, rebuild=True, save=True, dry_run=True,
                                 run_dir=run)
        snapshot = self.snapshot_preview(run)
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(other, rebuild=True, save=True, dry_run=True,
                              run_dir=run, token=prev["token"])
        self.assertEqual(ctx.exception.code, "TOKEN_INVALID")
        self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
        refusal_path, record = self.assert_refusal_record(ctx.exception, run,
                                                          "TOKEN_INVALID")
        self.assertEqual(os.path.basename(refusal_path), "refusal_receipt.json")
        self.assert_preview_files_unchanged(run, snapshot)
        self.assertFalse(os.path.exists(os.path.join(run, "verify_receipt.json")))
        token = self.token_record(run)
        self.assertIsNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])
        self.assertEqual(fake.ops("import_xml"), [])
        self.assertEqual(fake.ops("save"), [])
        # the preview's own payload still verifies and then applies
        verify = project.apply_xml(payload, rebuild=True, save=True, dry_run=True,
                                   run_dir=run, token=prev["token"])
        self.assertEqual(os.path.basename(verify["receipt"]), "verify_receipt.json")
        self.assert_preview_files_unchanged(run, snapshot)
        applied = project.apply_xml(payload, rebuild=True, save=True, run_dir=run,
                                    token=prev["token"])
        self.assertEqual(applied["outcome"], "committed")

    def test_save_token_dry_run_is_verify_only(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_verify_save")
        prev = project.save(run_dir=run, dry_run=True)
        self.assertEqual(prev["outcome"], "preview")
        snapshot = self.snapshot_preview(run)
        self.assertEqual(set(snapshot),
                         {"preview.json", "preview_receipt.json",
                          "export_before.xml"})
        verify = project.save(run_dir=run, dry_run=True, token=prev["token"])
        self.assertEqual(verify["outcome"], "preview")
        self.assertIs(verify["verify_only"], True)
        self.assertIsNone(verify["token"])
        self.assertEqual(os.path.basename(verify["receipt"]), "verify_receipt.json")
        self.assertEqual(state.read_json(verify["receipt"])["outcome"], "preview")
        self.assert_preview_files_unchanged(run, snapshot)
        self.assertEqual(fake.ops("save"), [])
        token = self.token_record(run)
        self.assertIsNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])
        # an invalid token is refused before anything moves, token stays unburned
        with self.assertRaises(Gx3Error) as ctx:
            project.save(run_dir=run, dry_run=True, token="not-the-issued-token")
        self.assertEqual(ctx.exception.code, "TOKEN_INVALID")
        self.assert_refusal_record(ctx.exception, run, "TOKEN_INVALID")
        self.assert_preview_files_unchanged(run, snapshot)
        # the original token still applies for real
        applied = project.save(run_dir=run, token=prev["token"])
        self.assertEqual(applied["outcome"], "committed")
        self.assertEqual(applied["receipt"], os.path.join(run, "receipt.json"))
        self.assert_preview_files_unchanged(run, snapshot)
        self.assertIsNotNone(self.token_record(run)["consumed_at"])

    def test_action_token_dry_run_is_verify_only(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_verify_build")

        def build(p, _pipe):
            return p._build_raw()

        prev = project.build(dry_run=True, run_dir=run)
        self.assertEqual(prev["outcome"], "preview")
        snapshot = self.snapshot_preview(run)
        verify = commit.run_action(project, "build", build, dry_run=True,
                                   run_dir=run, token=prev["token"])
        self.assertEqual(verify["outcome"], "preview")
        self.assertIs(verify["verify_only"], True)
        self.assertIsNone(verify["token"])
        self.assertEqual(os.path.basename(verify["receipt"]), "verify_receipt.json")
        self.assert_preview_files_unchanged(run, snapshot)
        self.assertEqual(fake.ops("build"), [])
        token = self.token_record(run)
        self.assertIsNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])
        with self.assertRaises(Gx3Error) as ctx:
            commit.run_action(project, "build", build, dry_run=True, run_dir=run,
                              token="not-the-issued-token")
        self.assertEqual(ctx.exception.code, "TOKEN_INVALID")
        self.assert_refusal_record(ctx.exception, run, "TOKEN_INVALID")
        self.assert_preview_files_unchanged(run, snapshot)
        applied = commit.run_action(project, "build", build, run_dir=run,
                                    token=prev["token"])
        self.assertEqual(applied["outcome"], "committed")
        self.assertEqual(applied["receipt"], os.path.join(run, "receipt.json"))
        self.assert_preview_files_unchanged(run, snapshot)


class RefusedTokenApplyArtifactsTest(Base):
    """R5: a refused token apply never overwrites the preview's artifacts.

    ``payload.xml`` (and ``export_before.xml``) used to be written before the
    token binding was validated, so a TOKEN_INVALID / TOKEN_STATE_MISMATCH /
    TOKEN_REPLAYED refusal left the preview's artifacts inconsistent with the
    preview records that reference them.
    """

    def _preview_and_drift(self, run):
        payload = write_payload(self.dir, st_pou_payload())
        prev = self.project.apply_xml(payload, rebuild=True, save=True,
                                      dry_run=True, run_dir=run)
        self.assertEqual(prev["outcome"], "preview")
        snapshot = self.snapshot_preview(run)
        self.assertEqual(set(snapshot), set(Base.PREVIEW_FILES))
        preview_receipt = state.read_json(os.path.join(run, "preview_receipt.json"))
        self.assertEqual(preview_receipt["payload"]["sha256"],
                         state.sha256_bytes(snapshot["payload.xml"]))
        # drift the project file (state hash changes) AND the host's export text
        # (so a pre-validation export write would change export_before.xml)
        with open(self.path, "ab") as handle:
            handle.write(b"\0")
        self.fake.export_text = self.fake.export_text + "\n"
        return payload, prev, snapshot

    def test_state_mismatch_refusal_keeps_preview_payload_and_export(self):
        self.fake = FakeHost(self.text, self.path)
        gx, self.project = self.open(self.fake)
        run = os.path.join(self.dir, "run_r5_state")
        payload, prev, snapshot = self._preview_and_drift(run)
        other = write_payload(self.dir, st_pou_payload(name="FB_Other"),
                              name="other_payload.xml")
        with self.assertRaises(Gx3Error) as ctx:
            self.project.apply_xml(other, rebuild=True, save=True, run_dir=run,
                                   token=prev["token"])
        self.assertEqual(ctx.exception.code, "TOKEN_STATE_MISMATCH")
        refusal_path, record = self.assert_refusal_record(ctx.exception, run,
                                                          "TOKEN_STATE_MISMATCH")
        self.assertEqual(os.path.basename(refusal_path), "refusal_receipt.json")
        self.assert_preview_files_unchanged(run, snapshot)
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        token = self.token_record(run)
        self.assertIsNone(token["consumed_at"])
        self.assertIsNone(token["applied_at"])
        self.assertEqual(self.fake.ops("import_xml"), [])
        self.assertEqual(self.fake.ops("save"), [])

    def test_different_payload_refusal_keeps_preview_payload_xml(self):
        # R5 repro C: same state, valid-looking payload that the token does not
        # bind -> TOKEN_INVALID, preview payload.xml stays the preview's bytes.
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_r5_payload")
        payload = write_payload(self.dir, st_pou_payload())
        prev = project.apply_xml(payload, rebuild=True, save=True, dry_run=True,
                                 run_dir=run)
        snapshot = self.snapshot_preview(run)
        other_bytes = st_pou_payload(name="FB_Other")
        other = write_payload(self.dir, other_bytes, name="other_payload.xml")
        self.assertNotEqual(self.read_bytes(other), snapshot["payload.xml"])
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(other, rebuild=True, save=True, run_dir=run,
                              token=prev["token"])
        self.assertEqual(ctx.exception.code, "TOKEN_INVALID")
        self.assert_refusal_record(ctx.exception, run, "TOKEN_INVALID")
        self.assert_preview_files_unchanged(run, snapshot)
        self.assertEqual(self.read_bytes(run, "payload.xml"), snapshot["payload.xml"])
        self.assertEqual(fake.ops("import_xml"), [])
        self.assertEqual(fake.ops("save"), [])
        self.assertIsNone(self.token_record(run)["consumed_at"])

    def test_replayed_token_apply_keeps_preview_artifacts(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_r5_replay")
        payload = write_payload(self.dir, st_pou_payload())
        prev = project.apply_xml(payload, rebuild=True, save=True, dry_run=True,
                                 run_dir=run)
        snapshot = self.snapshot_preview(run)
        applied = project.apply_xml(payload, rebuild=True, save=True, run_dir=run,
                                    token=prev["token"])
        self.assertEqual(applied["outcome"], "committed")
        # the apply's payload/export bytes are identical to the preview's (the
        # token binds payload hash and state hash), so the artifacts stay intact
        self.assert_preview_files_unchanged(run, snapshot)
        receipt = state.read_json(applied["receipt"])
        # a replay with a DIFFERENT payload must not overwrite payload.xml
        other = write_payload(self.dir, st_pou_payload(name="FB_Other"),
                              name="other_payload.xml")
        imports = len(fake.ops("import_xml"))
        saves = len(fake.ops("save"))
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(other, rebuild=True, save=True, run_dir=run,
                              token=prev["token"])
        self.assertEqual(ctx.exception.code, "TOKEN_REPLAYED")
        self.assert_refusal_record(ctx.exception, run, "TOKEN_REPLAYED",
                                   terminal_absent=False)
        self.assert_preview_files_unchanged(run, snapshot)
        self.assertEqual(state.read_json(os.path.join(run, "receipt.json")), receipt)
        self.assertEqual(len(fake.ops("import_xml")), imports)
        self.assertEqual(len(fake.ops("save")), saves)

    def test_save_refusal_keeps_preview_export_artifact(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_r5_save")
        prev = project.save(run_dir=run, dry_run=True)
        snapshot = self.snapshot_preview(run)
        self.assertIn("export_before.xml", snapshot)
        with open(self.path, "ab") as handle:
            handle.write(b"\0")
        fake.export_text = fake.export_text + "\n"
        with self.assertRaises(Gx3Error) as ctx:
            project.save(run_dir=run, token=prev["token"])
        self.assertEqual(ctx.exception.code, "TOKEN_STATE_MISMATCH")
        self.assert_refusal_record(ctx.exception, run, "TOKEN_STATE_MISMATCH")
        self.assert_preview_files_unchanged(run, snapshot)
        self.assertEqual(fake.ops("save"), [])
        self.assertIsNone(self.token_record(run)["consumed_at"])


class _ChangingTimestampHost(FakeHost):
    """Every GX export carries a new creationDateTime, like the real host."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.export_count = 0

    def check(self, op, allow=(), timeout=None, **fields):
        if op == "export_xml":
            self.export_count += 1
            stamp = "2026-12-26T22:00:%02d+07:00" % (self.export_count % 60)
            self.export_text = re.sub(
                r'creationDateTime="[^"]*"',
                'creationDateTime="%s"' % stamp, self.export_text)
        return super().check(op, allow=allow, timeout=timeout, **fields)


class GeneratedPayloadTokenTest(Base):
    """Authoring payloads are rebuilt from a fresh export on the apply call.

    The real GX export's ``creationDateTime`` changes between calls; a token
    issued by the preview must bind the semantic XML content, not that
    timestamp, or every generated add-st/add-ladder preview token is invalid.
    """

    def test_add_st_pou_token_survives_a_new_export_timestamp(self):
        fake = _ChangingTimestampHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_generated_payload")
        labels = [{"name": "LampIn", "data_type": "BOOL", "class": "VAR_INPUT"},
                  {"name": "LampOut", "data_type": "BOOL", "class": "VAR_OUTPUT"}]
        prev = project.add_st_pou(
            "FB_Time", "LampOut := LampIn;", local_labels=labels,
            dry_run=True, run_dir=run)
        self.assertEqual(prev["outcome"], "preview")
        self.assertTrue(prev["token"])
        snapshot = self.snapshot_preview(run)
        applied = project.add_st_pou(
            "FB_Time", "LampOut := LampIn;", local_labels=labels,
            run_dir=run, token=prev["token"])
        self.assertEqual(applied["outcome"], "committed")
        self.assert_preview_files_unchanged(run, snapshot)
        self.assertGreaterEqual(fake.export_count, 3,
                                "the payload was rebuilt from a newer export")
        self.assertIsNotNone(self.token_record(run)["applied_at"])
        self.assertTrue(os.path.isfile(os.path.join(run, "receipt.json")))
        # the preview's raw payload sha stays the raw-file hash
        preview = state.read_json(os.path.join(run, "preview.json"))
        self.assertEqual(preview["payload_sha256"],
                         state.sha256_bytes(self.read_bytes(run, "payload.xml")))

    def test_write_ladder_token_survives_a_new_export_timestamp(self):
        fake = _ChangingTimestampHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_generated_ladder")
        lines = ["LD X0", "OUT M0"]
        prev = project.write_ladder("ProgPou", lines, dry_run=True, run_dir=run)
        self.assertEqual(prev["outcome"], "preview")
        self.assertTrue(prev["token"])
        snapshot = self.snapshot_preview(run)
        applied = project.write_ladder("ProgPou", lines, run_dir=run,
                                       token=prev["token"])
        self.assertEqual(applied["outcome"], "committed")
        self.assert_preview_files_unchanged(run, snapshot)
        self.assertGreaterEqual(fake.export_count, 3)

    def test_authoring_builders_ignore_export_timestamp(self):
        from gxw3ctl import authoring
        from gxw3ctl.model import comments as comment_model
        text = self.text
        other = re.sub(r'creationDateTime="[^"]*"',
                       'creationDateTime="2030-01-01T00:00:00+07:00"',
                       text, count=1)
        self.assertNotEqual(text, other)
        self.assertEqual(
            authoring.set_ladder(text, "ProgPou", ["LD X0", "OUT M0"]),
            authoring.set_ladder(other, "ProgPou", ["LD X0", "OUT M0"]))
        self.assertEqual(
            authoring.build_pou_update_import(
                text, "ProgPou", ["LD X0", "OUT M0"]),
            authoring.build_pou_update_import(
                other, "ProgPou", ["LD X0", "OUT M0"]))
        st_text = (
            '<project xmlns="http://www.plcopen.org/xml/tc6_0201">'
            '<fileHeader companyName="M" productName="GX Works3" '
            'creationDateTime="2026-12-19T23:38:27+07:00" />'
            '<contentHeader name="probe" '
            'modificationDateTime="2026-12-19T23:38:23+07:00" />'
            '<types><pous><pou name="FB_New" pouType="functionBlock"><body><ST>'
            '<html xml:space="preserve" xmlns="http://www.w3.org/1999/xhtml">'
            'X := 1;</html></ST></body></pou></pous></types></project>')
        st_other = re.sub(r'creationDateTime="[^"]*"',
                          'creationDateTime="2030-01-01T00:00:00+07:00"',
                          st_text, count=1)
        self.assertEqual(authoring.set_st_code(st_text, "FB_New", "LampOut := LampIn;"),
                         authoring.set_st_code(st_other, "FB_New", "LampOut := LampIn;"))
        self.assertEqual(
            comment_model.comments_import_payload(
                text, {"D100": {"7": "ready"}}),
            comment_model.comments_import_payload(
                other, {"D100": {"7": "ready"}}))


if __name__ == "__main__":
    unittest.main()
