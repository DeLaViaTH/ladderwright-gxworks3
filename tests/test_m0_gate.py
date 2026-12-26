"""Offline M0 tests: strict gate, state/backup, policy, receipts, registry.

Appendix E coverage in tests/test_m0_gate.py, test_policy_simui.py and
test_m1_m2.py (registry/evidence and MCP surface).  No GX Works3 is required.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import zipfile

try:
    from .helpers import (FIXTURE, ROOT, fixture_bytes, fixture_text, make_gx,
                          st_pou_payload, temp_project, temp_state, write_payload)
    from .fakes.host import FakeHost, merge_export
except ImportError:  # discovery with -s tests
    from helpers import (FIXTURE, ROOT, fixture_bytes, fixture_text, make_gx,
                         st_pou_payload, temp_project, temp_state, write_payload)
    from fakes.host import FakeHost, merge_export

from gxw3ctl import authoring, commit, gate, policy, receipts, registry, state, validators
from gxw3ctl.api import GxWorks3, Project
from gxw3ctl.errors import (EXIT_FAILURE, EXIT_HOST_UNREACHABLE, EXIT_REFUSED, EXIT_VERIFY,
                            Gx3Error, error_for_gx, envelope)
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
        project = gx.open(self.path)
        return gx, project


class GateTest(Base):
    def test_gate_import_errors_call_order(self):
        fake = FakeHost(self.text, self.path, import_errors=1)
        gx, project = self.open(fake)
        payload = st_pou_payload()
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(write_payload(self.dir, payload))
        self.assertEqual(ctx.exception.code, "GX_IMPORT_ERRORS")
        self.assertEqual(ctx.exception.exit_code, EXIT_VERIFY)
        ops = fake.ops()
        self.assertIn("import_xml", ops)
        self.assertNotIn("rebuild", ops)
        self.assertNotIn("save", ops)
        # the failure receipt records the rejection and the payload sha
        receipt = state.read_json(ctx.exception.receipt)
        self.assertEqual(receipt["outcome"], "rejected")
        self.assertEqual(receipt["payload"]["sha256"],
                         state.sha256_bytes(payload))

    def test_gate_presence_program_not_created(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        payload = st_pou_payload()
        with self.assertRaises(Gx3Error) as ctx:
            commit.run_xml_change(
                project, "import_xml", payload_bytes=payload,
                spec={"pous": [{"name": "MissingPou", "language": "st",
                                "st_text": "X := 1;"}]},
                rebuild=False, save=False)
        self.assertEqual(ctx.exception.code, "PROGRAM_NOT_CREATED")
        self.assertNotIn("save", fake.ops())

    def test_gate_noop_import_rejected(self):
        fake = FakeHost(self.text, self.path, import_transform=lambda old, new: old)
        gx, project = self.open(fake)
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(write_payload(self.dir, st_pou_payload()))
        self.assertEqual(ctx.exception.code, "NO_OP_IMPORT")
        self.assertNotIn("save", fake.ops())

    def test_gate_comment_count_unchanged_fails(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        payload = st_pou_payload()
        with self.assertRaises(Gx3Error) as ctx:
            commit.run_xml_change(
                project, "import_xml", payload_bytes=payload,
                spec={"pous": [{"name": "FB_New", "language": "st",
                                "st_text": "LampOut := LampIn;"}]},
                extra_checks=lambda after, before: [gate.check_name("comments_count", 10, 9)],
                rebuild=True, save=True)
        self.assertEqual(ctx.exception.code, "COMMENT_COUNT_UNCHANGED")
        self.assertNotIn("save", fake.ops())

    def test_gate_build_errors(self):
        fake = FakeHost(self.text, self.path, build_errors=2)
        gx, project = self.open(fake)
        with self.assertRaises(Gx3Error) as ctx:
            project.build()
        self.assertEqual(ctx.exception.code, "GX_BUILD_ERRORS")
        self.assertNotIn("save", fake.ops())

    def test_rebuild_errors_block_save(self):
        fake = FakeHost(self.text, self.path, rebuild_errors=1)
        gx, project = self.open(fake)
        with self.assertRaises(Gx3Error) as ctx:
            project.add_st_pou("FB_New", "LampOut := LampIn;",
                               local_labels=[{"name": "LampIn", "data_type": "BOOL",
                                              "class": "VAR_INPUT"},
                                             {"name": "LampOut", "data_type": "BOOL",
                                              "class": "VAR_OUTPUT"}])
        self.assertEqual(ctx.exception.code, "GX_BUILD_ERRORS")
        self.assertNotIn("save", fake.ops())

    def test_good_apply_commits_and_cold_reopens(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        result = project.add_st_pou(
            "FB_New", "LampOut := LampIn;",
            local_labels=[{"name": "LampIn", "data_type": "BOOL", "class": "VAR_INPUT"},
                          {"name": "LampOut", "data_type": "BOOL", "class": "VAR_OUTPUT"}])
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(fake.save_count, 1)
        receipt = state.read_json(result["receipt"])
        self.assertEqual(receipt["outcome"], "committed")
        self.assertTrue(receipt["cold_reopen"]["ok"])
        self.assertTrue(any(c["name"] == "cold_reopen" and c["ok"] for c in receipt["checks"]))
        self.assertTrue(os.path.isfile(receipt["backup"]["path"]))
        self.assertTrue(receipt["backup"]["lkg"])
        self.assertEqual(receipt["approval"], "not_applicable")
        self.assertEqual(receipts.validate_receipt(receipt), [])

    def test_cold_reopen_failure_is_saved_unverified(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake, cold_ok=False)
        with self.assertRaises(Gx3Error) as ctx:
            project.add_st_pou(
                "FB_New", "LampOut := LampIn;",
                local_labels=[{"name": "LampIn", "data_type": "BOOL", "class": "VAR_INPUT"},
                              {"name": "LampOut", "data_type": "BOOL", "class": "VAR_OUTPUT"}])
        self.assertEqual(ctx.exception.code, "COLD_REOPEN_FAILED")
        self.assertEqual(ctx.exception.exit_code, EXIT_VERIFY)
        receipt = state.read_json(ctx.exception.receipt)
        self.assertEqual(receipt["outcome"], "saved_unverified")

    def test_preview_no_mutation_file_hash(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        before = state.sha256_file(self.path)
        result = project.add_st_pou("FB_New", "LampOut := LampIn;",
                                    local_labels=[{"name": "LampIn", "data_type": "BOOL",
                                                   "class": "VAR_INPUT"},
                                                  {"name": "LampOut", "data_type": "BOOL",
                                                   "class": "VAR_OUTPUT"}],
                                    dry_run=True)
        self.assertEqual(result["outcome"], "preview")
        self.assertEqual(state.sha256_file(self.path), before)
        self.assertNotIn("import_xml", fake.ops())
        self.assertNotIn("save", fake.ops())
        receipt = state.read_json(result["receipt"])
        self.assertEqual(receipt["outcome"], "preview")
        self.assertTrue(any(c["name"] == "file_unchanged" and c["ok"]
                            for c in receipt["checks"]))


class StateTest(Base):
    def test_state_hash_file_bytes_plus_flags(self):
        sha = state.sha256_file(self.path)
        a = state.state_hash(sha, {"compiled": True, "modified": False})
        b = state.state_hash(sha, {"compiled": True, "modified": True})
        c = state.state_hash(sha, {"compiled": True, "modified": False})
        self.assertEqual(a, c)
        self.assertNotEqual(a, b)
        self.assertNotEqual(a, sha)
        import hashlib
        self.assertEqual(sha, hashlib.sha256(open(self.path, "rb").read()).hexdigest())

    def test_backup_before_write_and_restore_byte_identical(self):
        original = open(self.path, "rb").read()
        meta = state.backup_project(self.path)
        self.assertEqual(meta["sha256"], state.sha256_file(self.path))
        self.assertTrue(os.path.isfile(meta["path"]))
        with open(self.path, "wb") as handle:
            handle.write(b"changed")
        result = state.restore_backup(meta["path"], self.path)
        self.assertEqual(result["sha256"], meta["sha256"])
        self.assertEqual(open(self.path, "rb").read(), original)

    def test_backup_fail_aborts_before_host(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        fake.calls.clear()
        os.makedirs(os.environ["GX3_STATE_DIR"], exist_ok=True)
        with open(os.path.join(os.environ["GX3_STATE_DIR"], "backups"), "w") as handle:
            handle.write("not a directory")
        with self.assertRaises(Gx3Error) as ctx:
            project.add_st_pou("FB_New", "LampOut := LampIn;",
                               local_labels=[{"name": "LampIn", "data_type": "BOOL",
                                              "class": "VAR_INPUT"},
                                             {"name": "LampOut", "data_type": "BOOL",
                                              "class": "VAR_OUTPUT"}])
        self.assertEqual(ctx.exception.code, "BACKUP_FAILED")
        self.assertEqual(fake.calls, [])

    def test_backup_rolling_retention(self):
        for _ in range(12):
            state.backup_project(self.path)
        backups = [b for b in state.list_backups(self.path) if b["kind"] == "rolling"]
        self.assertEqual(len(backups), 10)

    def test_backup_with_old_source_mtime_keeps_newest(self):
        # copy2 keeps the SOURCE mtime on the backup; retention must order by the
        # stamp in the backup name, not by mtime (else the new backup is pruned
        # immediately and backup_project fails with WinError 2).
        import time as _time
        old = 1_600_000_000
        os.utime(self.path, (old, old))
        last = None
        for _ in range(12):
            last = state.backup_project(self.path)
            _time.sleep(0.002)
        self.assertTrue(os.path.isfile(last["path"]), "newest backup must survive prune")
        self.assertEqual(last["sha256"], state.sha256_file(last["path"]))
        backups = [b for b in state.list_backups(self.path) if b["kind"] == "rolling"]
        self.assertEqual(len(backups), 10)
        self.assertIn(last["path"], [b["path"] for b in backups])

    def test_token_binding_negatives(self):
        run = state.run_dir(state.new_run_id())
        os.makedirs(run, exist_ok=True)
        token = state.issue_token(run, {"run_id": "r1", "state_hash": "s1",
                                        "payload_hash": "p1", "tool_kind": "apply_xml",
                                        "target": "t1"}, ttl=60)
        self.assertEqual(state.validate_token(run, "wrong")[1], "TOKEN_INVALID")
        self.assertEqual(state.validate_token(run, token, state_hash="other")[1],
                         "TOKEN_STATE_MISMATCH")
        self.assertEqual(state.validate_token(run, token, tool_kind="write_st")[1],
                         "TOKEN_KIND_MISMATCH")
        self.assertEqual(state.validate_token(run, token, target="t2")[1],
                         "TOKEN_TARGET_MISMATCH")
        rec, code = state.validate_token(run, token, state_hash="s1", payload_hash="p1",
                                         tool_kind="apply_xml", target="t1")
        self.assertIsNone(code)
        self.assertIsNotNone(rec)
        # consumed != applied (G32): consumed alone is not a replay; the token
        # stays retryable until the apply reaches APPLIED
        state.consume_token(run)
        self.assertIsNone(state.validate_token(run, token)[1],
                          "consumed but not applied must stay retryable")
        state.mark_token_applied(run)
        self.assertEqual(state.validate_token(run, token)[1], "TOKEN_REPLAYED")
        # expired token
        run2 = state.run_dir(state.new_run_id())
        os.makedirs(run2, exist_ok=True)
        expired = state.issue_token(run2, {"run_id": "r2"}, ttl=-1)
        self.assertEqual(state.validate_token(run2, expired)[1], "TOKEN_EXPIRED")
        # a failed validation does not consume the token: the stored record is
        # unchanged and the same token still reports TOKEN_EXPIRED (never REPLAYED)
        record = state.read_json(os.path.join(run2, "token.json"))
        self.assertIsNone(record.get("consumed_at"))
        self.assertIsNone(record.get("applied_at"))
        self.assertEqual(state.validate_token(run2, expired)[1], "TOKEN_EXPIRED")

    def test_validation_failure_does_not_burn_token(self):
        run = state.run_dir(state.new_run_id())
        os.makedirs(run, exist_ok=True)
        token = state.issue_token(run, {"run_id": "r1", "state_hash": "s1"}, ttl=60)
        self.assertEqual(state.validate_token(run, token, state_hash="bad")[1],
                         "TOKEN_STATE_MISMATCH")
        rec, code = state.validate_token(run, token, state_hash="s1")
        self.assertIsNone(code, "token must still be valid after a failed validation")

    def test_path_canonicalization_and_refusals(self):
        p = state.canonical_path(os.path.join(self.dir, "..", os.path.basename(self.dir), "project.gx3"))
        self.assertEqual(p, state.canonical_path(self.path))
        self.assertTrue(state.path_problems("\\\\server\\share\\x.gx3"))
        self.assertTrue(state.path_problems("\\\\?\\D:\\x.gx3"))
        self.assertTrue(state.path_problems("D:\\OneDrive\\x.gx3"))
        self.assertEqual(state.path_problems(self.path), [])


class ReceiptAuditTest(Base):
    def _receipt(self, outcome="committed", checks=None):
        return receipts.new_receipt(
            run_id="20261226T000000Z-abc123", op="apply_xml", level="C1",
            target={"project_path": "x", "canonical_path": "x", "mode": "copy",
                    "kind": "project"},
            before={"file_sha256": None}, after={"file_sha256": None},
            payload={"kind": "xml", "sha256": None, "bytes": 0, "no_change": False},
            checks=checks if checks is not None else [receipts.make_check("x", 0, 0)],
            validations=receipts.summarize_validations(None), diff_summary={},
            steps=[{"name": "preflight"}], outcome=outcome,
            leave_state={"modified": False, "compiled": True})

    def test_receipt_schema_negative(self):
        self.assertEqual(receipts.validate_receipt(self._receipt()), [])
        self.assertTrue(receipts.validate_receipt(self._receipt(checks=[])))
        self.assertTrue(receipts.validate_receipt(self._receipt(outcome="done")))
        bad = self._receipt()
        bad["leave_state"] = {"modified": "maybe", "compiled": True}
        self.assertTrue(receipts.validate_receipt(bad))
        bad2 = self._receipt()
        bad2["checks"] = [{"name": "x"}]
        self.assertTrue(receipts.validate_receipt(bad2))

    def test_receipt_immutable_and_write_failure(self):
        run = state.run_dir(state.new_run_id())
        os.makedirs(run, exist_ok=True)
        receipt = self._receipt()
        receipts.write_receipt(run, receipt)
        with self.assertRaises(Gx3Error) as ctx:
            receipts.write_receipt(run, receipt)
        self.assertEqual(ctx.exception.code, "RECEIPT_IMMUTABLE")

    def test_audit_refused_before_host(self):
        fake = FakeHost(self.text, self.path)
        os.environ["GX3_ATTACH"] = "1"
        gx = make_gx(fake)
        project = gx.open(self.path)
        calls_after_open = list(fake.calls)
        with self.assertRaises(Gx3Error) as ctx:
            project.add_st_pou("FB_New", "LampOut := LampIn;")
        self.assertEqual(ctx.exception.code, "ATTACH_NOT_ALLOWED")
        self.assertEqual(fake.calls, calls_after_open)
        audit = state.read_audit(50)
        self.assertTrue(any(a["op"] == "add_st_pou" and a["decision"] == "refused"
                            for a in audit))

    def test_host_death_is_outcome_unknown(self):
        fake = FakeHost(self.text, self.path, save_fails=True)
        gx, project = self.open(fake)
        before = state.sha256_file(self.path)
        with self.assertRaises(Gx3Error) as ctx:
            project.save()
        self.assertEqual(ctx.exception.code, "OUTCOME_UNKNOWN")
        self.assertEqual(ctx.exception.exit_code, EXIT_FAILURE)
        self.assertEqual(fake.save_count, 1)
        self.assertEqual(state.sha256_file(self.path), before)
        receipt = state.read_json(ctx.exception.receipt)
        self.assertEqual(receipt["outcome"], "outcome_unknown")

    def test_attach_readonly_allowed_and_mutate_refused(self):
        fake = FakeHost(self.text, self.path)
        gx = make_gx(fake)
        attached = gx.attach(self.path)
        self.assertTrue(attached.attached and attached.readonly)
        self.assertEqual(attached.pous(), ["ProgPou"])
        before = len(fake.calls)
        with self.assertRaises(Gx3Error) as ctx:
            attached.add_st_pou("FB_New", "X := 1;")
        self.assertEqual(ctx.exception.code, "ATTACH_NOT_ALLOWED")
        self.assertEqual(len(fake.calls), before)

    def test_upload_project_disabled(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        with self.assertRaises(Gx3Error) as ctx:
            project.upload_project()
        self.assertEqual(ctx.exception.code, "REAL_PLC_DISABLED")
        self.assertFalse(any(c["op"] == "upload_project" for c in fake.calls))

    def test_policy_op_coverage(self):
        public = {name for name in dir(Project)
                  if not name.startswith("_") and callable(getattr(Project, name))}
        unclassified = sorted(n for n in public if n not in policy.POLICIES)
        self.assertEqual(unclassified, [])
        from gxw3ctl import transaction
        for name in policy.MUTATING_METHODS:
            policy.classify(name)
            if name == "create":
                self.assertTrue(hasattr(GxWorks3, name), name)
            elif name in ("publish", "restore"):
                self.assertTrue(hasattr(transaction, name), name)
            else:
                self.assertTrue(hasattr(Project, name), name)

    def test_error_registry_mapping(self):
        pairs = [(0x1001, "import"), (0x1004, "import"), (0x1023, "download"),
                 (0x1026, "read"), (0x1800, "download"), (0x1901, "export_xml"),
                 (0x1903, "import"), (0x1AA4, "build"), (0x6403, "import"),
                 (0x6405, "import"), (0x8200, "import"), (0x2C039001, "plc_run_status"),
                 (0xA00E, "import"), (0x1102103F, "build"), (0x22012001, "build")]
        mapped = 0
        for code, op in pairs:
            err = error_for_gx(op, code, 0, {})
            self.assertNotEqual(err.code, "UNKNOWN_GX_CODE", "%s %s" % (hex(code), op))
            mapped += 1
        self.assertGreaterEqual(mapped, 10)
        unknown = error_for_gx("import", 0xDEADBEEF, 0, {})
        self.assertEqual(unknown.code, "UNKNOWN_GX_CODE")
        self.assertTrue(unknown.details)
        self.assertEqual(Gx3Error("REAL_PLC_DISABLED").exit_code, EXIT_REFUSED)
        self.assertEqual(Gx3Error("COLD_REOPEN_FAILED").exit_code, EXIT_VERIFY)
        self.assertEqual(Gx3Error("HOST_TIMEOUT", exit_code=124).exit_code, 124)
        env = envelope(False, "x", error=unknown.to_dict())
        self.assertEqual(set(env), {"ok", "command", "data", "checks", "warnings",
                                    "steps", "receipt", "error"})

    def test_envelope_single_json_and_exit_codes(self):
        import io
        from contextlib import redirect_stdout
        from gxw3ctl.__main__ import main
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = main(["validate", "--xml", FIXTURE])
        self.assertEqual(code, 0)
        output = buffer.getvalue()
        self.assertEqual(len(output.strip().splitlines()), 1)
        env = json.loads(output)
        self.assertTrue(env["ok"])
        self.assertEqual(env["command"], "validate")

    def test_host_close_own_pid_only(self):
        source = open(os.path.join(ROOT, "gxw3ctl", "host.py"), encoding="utf-8").read()
        self.assertNotIn("taskkill", source.lower())
        self.assertNotRegex(source, r"/IM\s+GXW3")
        self.assertIn("self._proc.kill()", source)
        self.assertIn('"shutdown"', source)


class ValidatorV2Test(Base):
    def test_fb_call_policy_scope(self):
        problems = validators.validate_instructions(["LD X0", "FBCALL FB_Lamp (fb)"])
        self.assertTrue(any(p["code"] == "fb_call_in_ladder_list" and
                            p["severity"] == "error" for p in problems))
        # ST FB path is not blocked
        payload = authoring.build_st_pou_import(self.text, [{
            "name": "FB_StCaller", "pou_type": "function_block",
            "st_text": "result := FB_Lamp(LampIn := x);"}])
        self.assertTrue(payload)

    def test_comment_row_placement_and_severity(self):
        bad = [";* comment inside a rung", "LD X0", "OUT M0", ";* late", "OUT M1", "END"]
        codes = [f["code"] for f in validators.validate_instructions(bad, kind="program")]
        self.assertIn("comment_row_placement", codes)
        good = [";* before rung", "LD X0", "OUT M0", ";* next rung", "LD X1", "OUT M1", "END"]
        ok = validators.validate_instructions(good, kind="program")
        self.assertNotIn("comment_row_placement", [f["code"] for f in ok])
        long_comment = [";* " + "x" * 200, "LD X0", "OUT M0", "END"]
        findings = validators.validate_instructions(long_comment, kind="program")
        row = next(f for f in findings if f["code"] == "comment_too_long")
        self.assertEqual(row["severity"], "warning")
        self.assertTrue(row["fix"])

    def test_export_comment_placement_error(self):
        pou = ('<pou name="P" pouType="program"><interface /><body><LD />'
               '<addData><data name="http://www.mitsubishielectric.com/xml/bodyMLD" '
               'handleUnknown="implementation"><bodyMLD>'
               '<instruction step="0" content="LD X0" />'
               '<instruction step="1" content=";* inside" />'
               '<instruction step="2" content="OUT M0" />'
               '<instruction step="3" content="END" />'
               '</bodyMLD></data></addData></body></pou>')
        xml = ('<?xml version="1.0" encoding="utf-16"?>'
               '<project xmlns="http://www.plcopen.org/xml/tc6_0201">'
               '<types><dataTypes /><pous>%s</pous></types>'
               '<instances><configurations><configuration name=""><resource name="MAIN">'
               '<pouInstance name="P" typeName="" /></resource></configuration>'
               '</configurations></instances></project>' % pou)
        report = validators.validate_export(xml)
        row = next(f for f in report["findings"] if f["code"] == "comment_row_placement")
        self.assertEqual(row["severity"], "error")
        self.assertFalse(report["ok"])

    def test_fb_block_markers_are_not_comment_rows(self):
        instructions = [";*;FB BLK START", "LD SM400", "OUT FB_E2_1.EN", "LD X0",
                        "OUT FB_E2_1.iVal", "FBCALL FB_E2 (FB_E2_1)", "EN IN:BOOL",
                        "iVal IN:BOOL", "ENO OUT:BOOL", "oVal OUT:BOOL",
                        ";*;FB BLK END", "LD FB_E2_1.oVal", "OUT M0", "END"]
        codes = [f["code"] for f in validators.validate_instructions(
            instructions, kind="program")]
        self.assertNotIn("comment_row_placement", codes)
        self.assertIn("fb_call_in_ladder_list", codes)
        rows = "".join('<instruction step="%d" content="%s" />' % (i, c)
                       for i, c in enumerate(instructions))
        pou = ('<pou name="P" pouType="program"><interface /><body><LD />'
               '<addData><data name="http://www.mitsubishielectric.com/xml/bodyMLD" '
               'handleUnknown="implementation"><bodyMLD>%s</bodyMLD></data></addData>'
               '</body></pou>' % rows)
        xml = ('<?xml version="1.0" encoding="utf-16"?>'
               '<project xmlns="http://www.plcopen.org/xml/tc6_0201">'
               '<types><dataTypes /><pous>%s</pous></types>'
               '<instances><configurations><configuration name=""><resource name="MAIN">'
               '<pouInstance name="P" typeName="" /></resource></configuration>'
               '</configurations></instances></project>' % pou)
        report = validators.validate_export(xml)
        self.assertFalse([f for f in report["findings"]
                          if f["code"] == "comment_row_placement"])

    def test_device_comment_z_rejected(self):
        xml = ('<project xmlns="http://www.plcopen.org/xml/tc6_0201">'
               '<types><dataTypes /><pous /></types><instances><configurations>'
               '<configuration name="" /></configurations></instances><addData>'
               '<data name="http://www.mitsubishielectric.com/xml/projectDeviceCommentLists">'
               '<projectDeviceCommentLists><deviceCommentList name="COMMENT" isCommon="true">'
               '<device name="Z0"><comment number="7"><html xmlns="http://www.w3.org/1999/xhtml">x</html>'
               '</comment></device></deviceCommentList></projectDeviceCommentLists>'
               '</data></addData></project>')
        report = validators.validate_export(xml)
        self.assertTrue(any(f["code"] == "device_not_commentable" and
                            f["severity"] == "error" for f in report["findings"]))

    def test_task_membership(self):
        pou = ('<pou name="P" pouType="program"><interface /><body><ST><html xmlns="http://www.w3.org/1999/xhtml">x := 1;</html></ST></body></pou>')
        xml = ('<project xmlns="http://www.plcopen.org/xml/tc6_0201"><types><dataTypes />'
               '<pous>%s</pous></types><instances><configurations><configuration name="">'
               '<resource name="MAIN" /></configuration></configurations></instances></project>' % pou)
        report = validators.validate_export(xml)
        self.assertTrue(any(f["code"] == "orphan_program" for f in report["findings"]))

    def test_error_driven_loop(self):
        rounds = []

        def build():
            rounds.append(1)
            return {"errors": 1, "codes": [0x6403]}

        result = validators.build_and_read_errors(build, max_rounds=5)
        self.assertFalse(result["ok"])  # errors do not clear without a fix
        self.assertEqual(result["rounds"], 3)  # hard cap
        self.assertTrue(result["suggestions"][0]["fix"])
        calls = []

        def build2():
            calls.append(1)
            return {"errors": 0}

        ok = validators.build_and_read_errors(build2, max_rounds=2)
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["rounds"], 1)
        hints = validators.error_suggestions([0x6403, 0x8200, 0x1903, 0xA00E, 0x22012001])
        self.assertEqual(len(hints), 5)
        self.assertTrue(all(h["fix"] for h in hints))


class RegistryTest(Base):
    def _caps(self, caps, evidence=None):
        base = os.path.join(self.dir, "registry")
        os.makedirs(os.path.join(base, "evidence"), exist_ok=True)
        path = os.path.join(base, "capabilities.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"capabilities": caps}, handle)
        for name, data in (evidence or {}).items():
            with open(os.path.join(base, "evidence", name), "w", encoding="utf-8") as handle:
                json.dump(data, handle)
        return registry.check_registry(path, os.path.join(base, "evidence"))

    def _cap(self, **kw):
        row = {"id": "x", "family": "read", "kind": "operation",
               "checks": [{"name": "a", "want": 0}], "level": "L2",
               "status": "verified",
               "conditions": {"target": "project_file", "engine": "1.130.0.1",
                              "cpu": "FX5U"}}
        row.update(kw)
        return row

    def test_caps_check_green_on_registry(self):
        self.assertEqual(registry.check_registry(), [])
        summary = registry.summary()
        self.assertGreaterEqual(summary["by_status"]["verified"], 1)
        self.assertGreaterEqual(summary["total"], 40)
        self.assertEqual(sum(summary["by_status"].values()), summary["total"])

    def test_verified_without_evidence_fails(self):
        problems = self._caps([self._cap()])
        self.assertTrue(any("without registry/evidence" in p for p in problems))

    def test_duplicate_id_fails(self):
        problems = self._caps([self._cap(id="x", status="unverified"),
                               self._cap(id="x", status="unverified")])
        self.assertTrue(any("duplicate id" in p for p in problems))

    def test_l1_verified_fails(self):
        row = self._cap(level="L1", status="verified")
        problems = self._caps([row])
        self.assertTrue(any("L1" in p for p in problems))

    def test_bad_evidence_hash_fails(self):
        receipt = os.path.join(self.dir, "receipt.json")
        with open(receipt, "w", encoding="utf-8") as handle:
            handle.write("{}")
        ev = {"cap_id": "x", "run_id": "r1", "engine": "1.130.0.1", "cpu": "FX5U",
              "target": "project_file", "date": "2026-12-26", "receipt_path": receipt,
              "receipt_sha256": "0" * 64, "artifact_sha256": "0" * 64,
              "level": "L2", "reviewer": "t", "outcome": "committed",
              "commit_sha": None}
        problems = self._caps([self._cap()], {"x.json": ev})
        self.assertTrue(any("sha256 mismatch" in p for p in problems))

    def test_selftest_and_check_docs(self):
        from gxw3ctl.__main__ import command_names
        names = command_names()
        self.assertEqual(len(names), len(set(names)))
        self.assertGreaterEqual(len(names), 54)
        self.assertNotIn("upload-project", names)
        for required in ("caps", "doctor", "selftest", "save", "publish", "restore",
                         "fingerprint", "evidence", "session", "mcp", "gx3-read",
                         "comments", "preview"):
            self.assertIn(required, names)


if __name__ == "__main__":
    unittest.main()
