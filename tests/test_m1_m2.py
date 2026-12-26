"""Offline M1/M2 tests: transaction/publish/restore/evidence, models, reader,
session locks and the MCP surface.  No GX Works3 is required.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import types
import unittest
import zipfile
from unittest import mock

try:
    from .helpers import (FIXTURE, ROOT, fixture_bytes, fixture_text, make_gx,
                          st_pou_payload, temp_project, temp_state, write_payload)
    from .fakes.host import FakeHost, merge_export
except ImportError:  # discovery with -s tests
    from helpers import (FIXTURE, ROOT, fixture_bytes, fixture_text, make_gx,
                         st_pou_payload, temp_project, temp_state, write_payload)
    from fakes.host import FakeHost, merge_export

from gxw3ctl import (authoring, commit, gate, mcp_server, receipts, registry,
                     session, state, transaction, xmldiff)
from gxw3ctl.errors import (EXIT_FAILURE, EXIT_REFUSED, EXIT_TIMEOUT, EXIT_VERIFY,
                            Gx3Error)
from gxw3ctl.gx3file import Gx3Reader
from gxw3ctl.model import comments as comment_model
from gxw3ctl.model import ladder as ladder_model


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

    def open(self, fake, path=None):
        gx = make_gx(fake)
        return gx, gx.open(path or self.path)


class TransactionTest(Base):
    def test_preview_issues_token_and_apply_consumes(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_tx")
        tx = transaction.Transaction(project, run_dir=run)
        payload = write_payload(self.dir, st_pou_payload())
        prev = tx.preview("apply_xml", path=payload, rebuild=True, save=True)
        self.assertEqual(prev["outcome"], "preview")
        self.assertTrue(prev["token"], "preview must issue an apply token")
        # the preview record is not the terminal receipt
        self.assertTrue(os.path.isfile(os.path.join(run, "preview_receipt.json")))
        self.assertFalse(os.path.isfile(os.path.join(run, "receipt.json")))
        self.assertNotIn("import_xml", fake.ops())
        result = tx.apply()
        self.assertEqual(result["outcome"], "committed")
        receipt = state.read_json(result["receipt"])
        self.assertEqual(receipt["outcome"], "committed")
        self.assertTrue(receipt["token"]["consumed"])
        self.assertTrue(os.path.isfile(os.path.join(run, "receipt.json")))
        # replay of the same token is refused before any mutation
        with self.assertRaises(Gx3Error) as ctx:
            tx.apply(token=prev["token"])
        self.assertEqual(ctx.exception.code, "TOKEN_REPLAYED")
        self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)

    def test_token_state_mismatch_refuses(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_tx2")
        tx = transaction.Transaction(project, run_dir=run)
        payload = write_payload(self.dir, st_pou_payload())
        prev = tx.preview("apply_xml", path=payload, rebuild=False, save=False)
        before_saves = len(fake.ops("save"))
        # the file content drifts after the preview
        with open(self.path, "ab") as handle:
            handle.write(b"\0")
        with self.assertRaises(Gx3Error) as ctx:
            tx.apply(token=prev["token"])
        self.assertEqual(ctx.exception.code, "TOKEN_STATE_MISMATCH")
        self.assertEqual(len(fake.ops("save")), before_saves)
        # the token was not consumed by the failed state check
        with self.assertRaises(Gx3Error) as ctx2:
            tx.apply(token=prev["token"])
        self.assertEqual(ctx2.exception.code, "TOKEN_STATE_MISMATCH")

    def test_token_wrong_kind_refuses(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_tx3")
        payload = write_payload(self.dir, st_pou_payload())
        prev = project.apply_xml(payload, dry_run=True, run_dir=run)
        self.assertTrue(prev["token"])
        with self.assertRaises(Gx3Error) as ctx:
            commit.run_xml_change(project, "import_xml", payload_bytes=st_pou_payload(),
                                  run_dir=run, token=prev["token"], rebuild=False, save=False)
        self.assertEqual(ctx.exception.code, "TOKEN_KIND_MISMATCH")
        self.assertNotIn("save", fake.ops())


class PublishRestoreTest(Base):
    def _committed_run(self, fake_export=None):
        copy = os.path.join(self.dir, "copy.gx3")
        shutil.copy2(self.path, copy)
        fake = FakeHost(fake_export or self.text, copy)
        gx = make_gx(fake)
        project = gx.open(copy)
        payload = write_payload(self.dir, st_pou_payload())
        result = project.apply_xml(payload, rebuild=True, save=True,
                                   run_dir=os.path.join(self.dir, "run_apply"))
        return copy, result

    def test_publish_requires_consent(self):
        copy, result = self._committed_run()
        with self.assertRaises(Gx3Error) as ctx:
            transaction.publish(os.path.dirname(result["receipt"]), self.path)
        self.assertEqual(ctx.exception.code, "POLICY_REFUSED")

    def test_publish_refuses_uncommitted_run(self):
        run = os.path.join(self.dir, "run_prev")
        os.makedirs(run, exist_ok=True)
        rec = receipts.new_receipt(
            run_id="20260101T000000Z-abc123", op="apply_xml", level="C1",
            target={"project_path": os.path.join(self.dir, "copy.gx3"),
                    "canonical_path": state.canonical_path(os.path.join(self.dir, "copy.gx3")),
                    "mode": "copy", "kind": "project", "target_kind": "project_file"},
            before={"file_sha256": "a" * 64}, after={},
            payload={"kind": "xml", "sha256": "b" * 64, "bytes": 1},
            checks=[receipts.make_check("preflight_ok", True, True)],
            validations=receipts.summarize_validations(None), diff_summary={},
            steps=[{"name": "preflight", "level": "C1", "decision": "allowed",
                    "rc": 0, "ok": True}],
            outcome="rejected", leave_state={"modified": False, "compiled": True})
        receipts.write_receipt(run, rec)
        with self.assertRaises(Gx3Error) as ctx:
            transaction.publish(run, self.path, consent=True)
        self.assertEqual(ctx.exception.code, "PUBLISH_REFUSED")
        self.assertIn("not committed", str(ctx.exception))

    def test_publish_replaces_original_with_backup_and_hash(self):
        original_sha = state.sha256_file(self.path)
        copy, result = self._committed_run()
        receipt = state.read_json(result["receipt"])
        real_cold = commit.cold_reopen
        commit.cold_reopen = lambda pth, warm=None, **kw: {
            "ok": True, "canonical_sha256": receipt.get("canonical_sha256"), "diff": "equal"}
        self.addCleanup(lambda: setattr(commit, "cold_reopen", real_cold))
        pub = transaction.publish(os.path.dirname(result["receipt"]), self.path,
                                  consent=True, run_dir=os.path.join(self.dir, "run_pub"))
        self.assertEqual(pub["outcome"], "committed")
        self.assertEqual(state.sha256_file(self.path), state.sha256_file(copy))
        self.assertEqual(state.sha256_file(pub["backup"]["path"]), original_sha)
        self.assertEqual(pub["published_sha256"], state.sha256_file(self.path))
        rec = state.read_json(pub["receipt"])
        self.assertEqual(rec["outcome"], "committed")
        self.assertTrue(all(c["ok"] for c in rec["checks"]))

    def test_publish_reverify_failure_keeps_original(self):
        original_sha = state.sha256_file(self.path)
        copy, result = self._committed_run()
        real_cold = commit.cold_reopen
        commit.cold_reopen = lambda pth, warm=None, **kw: {
            "ok": False, "canonical_sha256": "0" * 64, "errors": ["drift"]}
        self.addCleanup(lambda: setattr(commit, "cold_reopen", real_cold))
        with self.assertRaises(Gx3Error) as ctx:
            transaction.publish(os.path.dirname(result["receipt"]), self.path,
                                consent=True, run_dir=os.path.join(self.dir, "run_pub2"))
        self.assertEqual(ctx.exception.code, "PUBLISH_REFUSED")
        self.assertEqual(ctx.exception.exit_code, EXIT_VERIFY)
        self.assertEqual(state.sha256_file(self.path), original_sha)

    def test_restore_requires_consent_and_restores_bytes(self):
        original_sha = state.sha256_file(self.path)
        backup = state.backup_project(self.path)
        with open(self.path, "ab") as handle:
            handle.write(b"changed")
        with self.assertRaises(Gx3Error) as ctx:
            transaction.restore(self.path, backup["path"])
        self.assertEqual(ctx.exception.code, "POLICY_REFUSED")
        res = transaction.restore(self.path, backup["path"], consent=True,
                                  run_dir=os.path.join(self.dir, "run_restore"))
        self.assertEqual(res["outcome"], "rolled_back")
        self.assertEqual(state.sha256_file(self.path), original_sha)
        rec = state.read_json(res["receipt"])
        self.assertEqual(rec["op"], "restore")
        self.assertEqual(rec["outcome"], "rolled_back")


class EvidenceTest(Base):
    def setUp(self):
        super().setUp()
        self.reg_dir = tempfile.mkdtemp(prefix="gxw3_reg_")
        self.addCleanup(lambda: shutil.rmtree(self.reg_dir, ignore_errors=True))
        self.caps_path = os.path.join(self.reg_dir, "capabilities.json")
        self.evidence_dir = os.path.join(self.reg_dir, "evidence")
        os.makedirs(self.evidence_dir)
        data = {"schema": "gxw3.capabilities/2", "engine": "1.130.0.1", "cpu": "FX5U",
                "capabilities": [
                    {"id": "read.x", "family": "read", "kind": "operation",
                     "checks": [{"name": "a", "want": 0}], "level": "L2",
                     "status": "unverified",
                     "conditions": {"target": "project_file", "engine": "1.130.0.1",
                                    "cpu": "FX5U"}},
                    {"id": "authoring.x", "family": "authoring", "kind": "operation",
                     "checks": [{"name": "b", "want": True}], "level": "L2",
                     "status": "unverified",
                     "conditions": {"target": "project_file", "engine": "1.130.0.1",
                                    "cpu": "FX5U"}},
                ]}
        with open(self.caps_path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        os.environ["GX3_REGISTRY"] = self.caps_path
        self.addCleanup(lambda: os.environ.pop("GX3_REGISTRY", None))
        self._old = (registry.EVIDENCE_DIR, registry.CAPABILITIES_PATH)
        registry.EVIDENCE_DIR = self.evidence_dir
        registry.CAPABILITIES_PATH = self.caps_path
        self.addCleanup(lambda: (setattr(registry, "EVIDENCE_DIR", self._old[0]),
                                 setattr(registry, "CAPABILITIES_PATH", self._old[1])))

    def _receipt(self):
        path = os.path.join(self.dir, "live-receipt.json")
        rec = receipts.new_receipt(
            run_id="20260101T000000Z-abcdef", op="save", level="C2",
            target={"project_path": self.path, "canonical_path": state.canonical_path(self.path),
                    "mode": "copy", "kind": "project", "target_kind": "project_file"},
            before={"file_sha256": "a" * 64}, after={"file_sha256": "b" * 64},
            payload={"kind": "xml", "sha256": "c" * 64, "bytes": 10},
            checks=[receipts.make_check("saved_file_exists", True, True)],
            validations=receipts.summarize_validations(None), diff_summary={},
            steps=[{"name": "preflight", "level": "C2", "decision": "allowed",
                    "rc": 0, "ok": True}],
            outcome="committed", leave_state={"modified": False, "compiled": True},
            cold_reopen={"ok": True, "export_sha256": "d" * 64, "diff": "equal"},
            duration_s=0.1)
        state.write_json(path, rec)
        return path

    def _args(self, **kw):
        base = dict(action="run", ids=None, receipt=None, engine="1.130.0.1", cpu="FX5U",
                    target_kind="project_file", level="L2", reviewer="tester",
                    artifact=None, target=None)
        base.update(kw)
        return types.SimpleNamespace(**base)

    def test_evidence_verify_and_promote_read_capability(self):
        receipt = self._receipt()
        out = transaction.evidence(self._args(ids=["read.x"], receipt=receipt))
        self.assertEqual(out["outcome"], "committed")
        ev_path = os.path.join(self.evidence_dir, "read.x.json")
        self.assertTrue(os.path.isfile(ev_path))
        self.assertEqual(state.read_json(self.caps_path)["capabilities"][0]["status"],
                         "unverified", "evidence run must never auto-promote")
        verify = transaction.evidence(self._args(action="verify", target="read.x"))
        self.assertTrue(verify["ok"], verify["problems"])
        promo = transaction.evidence(self._args(action="promote", target="read.x"))
        self.assertEqual(promo["status"], "verified")
        caps = state.read_json(self.caps_path)["capabilities"]
        by_id = {c["id"]: c for c in caps}
        self.assertEqual(by_id["read.x"]["status"], "verified")
        self.assertEqual(by_id["read.x"]["level"], "L2")
        self.assertEqual(registry.check_registry(), [])
        self.assertEqual(registry.summary()["by_status"]["verified"], 1)

    def test_write_capability_needs_l4_and_bad_evidence_fails(self):
        receipt = self._receipt()
        transaction.evidence(self._args(ids=["authoring.x"], receipt=receipt))
        with self.assertRaises(Gx3Error) as ctx:
            transaction.evidence(self._args(action="promote", target="authoring.x"))
        self.assertEqual(ctx.exception.code, "PUBLISH_REFUSED")
        # tamper with the receipt: verification must fail on the sha256
        with open(receipt, "a", encoding="utf-8") as handle:
            handle.write(" ")
        verify = transaction.evidence(self._args(action="verify", target="authoring.x"))
        self.assertFalse(verify["ok"])
        self.assertTrue(any("sha256" in p for p in verify["problems"]), verify["problems"])

    def test_write_capability_promotes_with_l4(self):
        receipt = self._receipt()
        # recompute/rewrite evidence with L4 for the write capability
        transaction.evidence(self._args(ids=["authoring.x"], receipt=receipt, level="L4"))
        promo = transaction.evidence(self._args(action="promote", target="authoring.x"))
        self.assertEqual(promo["status"], "verified")
        by_id = {c["id"]: c for c in state.read_json(self.caps_path)["capabilities"]}
        self.assertEqual(by_id["authoring.x"]["level"], "L4")
        self.assertEqual(registry.check_registry(), [])


class CommentsAndLadderModelTest(Base):
    def comments_text(self):
        payload = comment_model.comments_import_payload(self.text, {
            "D100": {"7": "Existing D100"}, "SM0": {"7": "Sign"}})
        return merge_export(self.text, payload.decode("utf-16"))

    def test_merge_preserves_existing_adds_changes_removes(self):
        text = self.comments_text()
        before = comment_model.flat_comments(text)
        self.assertTrue(before)
        existing = sorted(before)[0]
        merged = comment_model.merge_comments(
            text, {"D200": "NEW COMMENT", existing: "CHANGED"}, remove=["SM0"])
        self.assertIn("D200", merged["added"])
        self.assertIn(existing, merged["changed"])
        self.assertIn("SM0", merged["removed"])
        self.assertEqual(merged["count_after"],
                         merged["count_before"] + 1 - 1)
        # every existing entry other than the explicit remove is preserved
        for device, value in before.items():
            if device == existing:
                self.assertEqual(merged["comments"][device], {"7": "CHANGED"})
            elif device != "SM0":
                self.assertIn(device, merged["comments"])
        payload = comment_model.comments_import_payload(text, merged["comments"])
        after_text = merge_export(text, payload.decode("utf-16"))
        checks = comment_model.verify_comments(text, after_text, merged)
        self.assertTrue(all(c["ok"] for c in checks), checks)
        self.assertEqual(comment_model.flat_comments(after_text).get("D200"), "NEW COMMENT")
        self.assertNotIn("SM0", comment_model.flat_comments(after_text))

    def test_z0_rejected_before_payload(self):
        with self.assertRaises(Gx3Error) as ctx:
            comment_model.merge_comments(self.text, {"Z0": "must fail"})
        self.assertEqual(ctx.exception.code, "DEVICE_NOT_COMMENTABLE")
        self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
        self.assertIsNotNone(comment_model.device_problem("Z0"))
        self.assertIsNotNone(comment_model.device_problem("D100Z0"))

    def test_comment_change_detected_by_diff(self):
        text = self.comments_text()
        merged = comment_model.merge_comments(text, {"D100": "DIFF SENTINEL"})
        payload = comment_model.comments_import_payload(text, merged["comments"])
        after_text = merge_export(text, payload.decode("utf-16"))
        diff = xmldiff.diff_exports(text, after_text, area="comments")
        self.assertFalse(diff["equal"])
        self.assertTrue(any(str(k).startswith("commentlist:")
                            for k in diff["changed"]), diff["changed"])
        self.assertGreaterEqual(len(diff["changed"]), 1)
        self.assertNotEqual(xmldiff.canonical_hash(text),
                            xmldiff.canonical_hash(after_text))
        self.assertTrue(xmldiff.diff_exports(text, text)["equal"])

    def test_ladder_parse_render_roundtrip_and_comment_placement(self):
        instructions = [";* top comment", "LD X0", "OUT M0", ";* second",
                        "LD X1", "OUT M1", "END"]
        doc = ladder_model.parse(instructions)
        self.assertEqual(len(doc.rungs), 2)
        self.assertEqual(len(doc.comments), 2)
        self.assertEqual(ladder_model.render(doc), instructions)
        bad = ladder_model.parse(["LD X0", ";* inside rung", "OUT M0", "END"])
        problems = bad.validate()
        self.assertTrue(any(p.get("code") == "comment_inside_rung" for p in problems), problems)
        self.assertEqual(ladder_model.comment_row("hello"), ";* hello")
        flat = ladder_model.parse(instructions).to_dict()
        self.assertEqual(flat["rungs"], 2)


def _make_gx3(path, *, config=True, progress=True, db_member=None, db_tables=None):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        if config:
            archive.writestr("!!Config.xml",
                             '<?xml version="1.0" encoding="utf-8"?><Project>'
                             '<Config Unit="FX5U" UnitId="528" Title="reader-test" /></Project>')
        if progress:
            archive.writestr("ConvertData/Progress.txt",
                             "Convert End  Error: 0, Warning: 0, End Time: 2026/01/01")
        if db_member:
            tmp = path + ".db"
            con = sqlite3.connect(tmp)
            for statement in db_tables or []:
                con.execute(statement)
            con.commit()
            con.close()
            archive.write(tmp, db_member)
            os.remove(tmp)


class OfflineReaderTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="gxw3_reader_")
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))

    def test_synthetic_archive_sections_and_schema_guard(self):
        path = os.path.join(self.dir, "synthetic.gx3")
        _make_gx3(path)
        with Gx3Reader(path) as reader:
            cfg = reader.config()
            self.assertEqual(cfg["unit"], "FX5U")
            self.assertEqual(cfg["title"], "reader-test")
            prog = reader.progress()
            self.assertEqual(prog["errors"], 0)
            # missing DBs degrade to empty sections, never a guess
            self.assertEqual(reader.device_comments()["devices"], 0)
            self.assertEqual(reader.labels()["rows"], [])
            self.assertEqual(reader.programs()["blocks"], [])
            self.assertFalse(reader.device_comments().get("device_rows"))
        # wrong DB layout -> GX3_SCHEMA_UNSUPPORTED
        bad = os.path.join(self.dir, "bad.gx3")
        _make_gx3(bad, db_member="x_DC.db",
                  db_tables=["CREATE TABLE ONLYTHIS (a INTEGER)"])
        with Gx3Reader(bad) as reader:
            with self.assertRaises(Gx3Error) as ctx:
                reader.device_comments()
            self.assertEqual(ctx.exception.code, "GX3_SCHEMA_UNSUPPORTED")

    def test_not_a_zip_is_refused(self):
        path = os.path.join(self.dir, "notzip.gx3")
        with open(path, "wb") as handle:
            handle.write(b"not a zip")
        with self.assertRaises(Gx3Error) as ctx:
            Gx3Reader(path)
        self.assertEqual(ctx.exception.code, "GX3_SCHEMA_UNSUPPORTED")

    def test_real_sample_reader_is_deterministic_and_read_only(self):
        sample = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
        if not os.path.isfile(sample):
            self.skipTest("sample archive missing")
        before = state.sha256_file(sample)
        with Gx3Reader(sample) as reader:
            summary = reader.summary()
            first = reader.device_comments()["device_rows"]
            second = reader.device_comments()["device_rows"]
        self.assertEqual(first, second)
        self.assertEqual(summary["sha256"], before)
        self.assertEqual(summary["config"]["unit"], "FX5U")
        self.assertGreater(first, 1000)
        self.assertEqual(state.sha256_file(sample), before, "reader must not modify the archive")

    def test_labeldata_mapped_columns_and_label_type(self):
        path = os.path.join(self.dir, "labels.gx3")
        _make_gx3(path, db_member="LabelData.db", db_tables=[
            "CREATE TABLE LabelTbl (LabelID TEXT, LabelTypeID INTEGER)",
            "CREATE TABLE RowTbl (LabelID TEXT, RowID INTEGER, RowNo NUMERIC, VarType NUMERIC)",
            "CREATE TABLE ColumnDataTbl (LabelID TEXT, RowID INTEGER, ColumnID INTEGER, "
            "ColumnStrValue TEXT, ColumnIntValue NUMERIC)",
            "INSERT INTO LabelTbl VALUES ('L1', 5126)",
            "INSERT INTO RowTbl VALUES ('L1', 1, 1, 1)",
            "INSERT INTO ColumnDataTbl VALUES ('L1', 1, 1, 'VAR_INPUT', 0)",
            "INSERT INTO ColumnDataTbl VALUES ('L1', 1, 2, 'LampIn', 0)",
            "INSERT INTO ColumnDataTbl VALUES ('L1', 1, 3, '', 1)",
        ])
        with Gx3Reader(path) as reader:
            data = reader.labels()
        self.assertEqual(len(data["rows"]), 1)
        row = data["rows"][0]
        self.assertEqual(row["label_type_id"], 5126)
        self.assertEqual(row["mapped"],
                         {"class": "VAR_INPUT", "name": "LampIn",
                          "data_type_id": 1})
        self.assertEqual(row["values"]["2"], "LampIn")


class SessionLockTest(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))
        self.dir = tempfile.mkdtemp(prefix="gxw3_sess_")
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))

    def test_lock_excludes_other_live_holder_and_releases(self):
        project = os.path.join(self.dir, "p.gx3")
        with open(project, "wb") as handle:
            handle.write(b"x")
        lock = session.acquire_lock(project, "s1")
        # simulate another live process holding the lock
        state.write_json(lock, {"pid": os.getppid(), "session_id": "other"})
        with self.assertRaises(Gx3Error) as ctx:
            session.acquire_lock(project, "s2")
        self.assertEqual(ctx.exception.code, "PROJECT_LOCKED")
        session.release_lock(project)
        self.assertFalse(os.path.exists(lock))
        session.acquire_lock(project, "s3")
        self.assertTrue(os.path.isfile(lock))
        session.release_lock(project)

    def test_stale_locks_are_cleaned(self):
        project = os.path.join(self.dir, "p2.gx3")
        with open(project, "wb") as handle:
            handle.write(b"x")
        lock = session.acquire_lock(project, "s1")
        state.write_json(lock, {"pid": 999999, "session_id": "dead"})
        removed = session.cleanup_stale_locks()
        self.assertIn(lock, removed)
        self.assertFalse(os.path.exists(lock))

    def test_shutdown_ack_ignores_list_results(self):
        # A call result can be a list (pous/read_ladder); the serve loop must
        # not treat it as a shutdown ack or the daemon crashes.
        self.assertTrue(session._is_shutdown_ack(
            {"ok": True, "data": {"shutdown": True}}))
        self.assertFalse(session._is_shutdown_ack(
            {"ok": True, "data": ["ProgPou"]}))
        self.assertFalse(session._is_shutdown_ack(
            {"ok": True, "data": {"rows": []}}))
        self.assertFalse(session._is_shutdown_ack(None))

    def test_start_daemon_accepts_child_pid_and_ping(self):
        # A Windows venv python.exe can be a launcher shim: the daemon pid in
        # daemon.json differs from Popen's pid; readiness is the ping answer.
        class _Proc:
            pid = 1000
            def poll(self):
                return None

        info = {"pid": 2000, "port": 5555, "token": "t",
                "started_at": state.now_iso()}
        seen = []

        def fake_request(payload, *, port=None, token=None, timeout=30.0, info=None):
            seen.append(payload)
            return {"pong": True, "pid": 2000}

        with mock.patch.object(session, "read_daemon", side_effect=[None, info]), \
                mock.patch.object(session.subprocess, "Popen", return_value=_Proc()), \
                mock.patch.object(session, "request", side_effect=fake_request):
            started = session.start_daemon(wait=1.0)
        self.assertTrue(started["started"])
        self.assertEqual(started["pid"], 2000)
        self.assertEqual(started["launcher_pid"], 1000)
        self.assertEqual(seen, [{"op": "ping"}])

    def test_daemon_handle_refuses_unknown_and_private_methods(self):
        fake = FakeHost(fixture_text())
        gx = make_gx(fake)
        project = gx.open(os.path.join(self.dir, "dummy.gx3"))

        class _Daemon(session.SessionDaemon):
            def _gx(self):
                return gx

        daemon = _Daemon()
        daemon.sessions["s1"] = {"session_id": "s1", "project": project,
                                 "canonical_path": state.canonical_path(project.path),
                                 "project_path": project.path, "mode": "copy",
                                 "state": "open", "readonly": False,
                                 "owner": {}, "host_pid": None, "sha256": None,
                                 "target": "project", "started_at": state.now_iso()}
        ping = daemon.handle({"op": "ping"})
        self.assertTrue(ping["data"]["pong"])
        self.assertEqual(daemon.handle({"op": "list"})["data"]["sessions"][0]["session_id"],
                         "s1")
        with self.assertRaises(Gx3Error) as ctx:
            daemon.handle({"op": "nope"})
        self.assertEqual(ctx.exception.code, "UNKNOWN_COMMAND")
        with self.assertRaises(Gx3Error) as ctx:
            daemon._handle_call({"session_id": "s1", "method": "_call"})
        self.assertEqual(ctx.exception.code, "INVALID_INPUT")
        with self.assertRaises(Gx3Error) as ctx:
            daemon._handle_call({"session_id": "s1", "method": "no_such_method"})
        self.assertEqual(ctx.exception.code, "INVALID_INPUT")
        with self.assertRaises(Gx3Error) as ctx:
            daemon._handle_call({"method": "info"})
        self.assertEqual(ctx.exception.code, "INVALID_INPUT")
        # a legitimate read call goes through the single host and returns data
        data = daemon._handle_call({"session_id": "s1", "method": "info"})
        self.assertTrue(data["ok"])
        self.assertEqual(data["data"]["plc_type"]["name"], "FX5U")


class FakeSessionClient:
    def __init__(self):
        self.requests = []

    def __call__(self, payload):
        self.requests.append(payload)
        if payload.get("op") == "list":
            return {"sessions": [], "host_pid": None}
        if payload.get("op") == "ping":
            return {"pong": True}
        if payload.get("op") == "open":
            return {"session_id": "s1", "project_path": payload.get("path")}
        if payload.get("op") == "call":
            return {"outcome": "committed", "method": payload.get("method"),
                    "receipt": "r.json"}
        if payload.get("op") == "close":
            return {"closed": [payload.get("session_id")]}
        raise AssertionError(payload)


class McpSurfaceTest(unittest.TestCase):
    def test_initialize_and_tools_list_contract(self):
        init = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                  "params": {}})
        self.assertEqual(init["result"]["protocolVersion"], mcp_server.PROTOCOL_VERSION)
        self.assertIn("tools", init["result"]["capabilities"])
        self.assertIsNone(mcp_server.handle({"jsonrpc": "2.0",
                                             "method": "notifications/initialized"}))
        listed = mcp_server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = listed["result"]["tools"]
        names = {t["name"] for t in tools}
        for required in ("project_open", "project_close", "sessions_list", "ping",
                         "project_info", "apply_xml", "write_ladder", "comments_apply",
                         "save", "download"):
            self.assertIn(required, names)
        # capability kind != operation entries stay hidden
        self.assertNotIn("caps", names)
        self.assertNotIn("fingerprint", names)
        caps = {c["id"]: c for c in registry.list_capabilities()}
        for tool in tools:
            self.assertNotIn("confirm", tool["inputSchema"].get("properties", {}))
            self.assertNotEqual(tool["name"], "download_real_plc")
        # every project tool requires session_id
        project_tools = [t for t in tools if t["name"] not in
                         ("project_open", "project_close", "sessions_list", "ping")]
        for tool in project_tools:
            self.assertIn("session_id", tool["inputSchema"].get("required", []),
                          tool["name"])
        # real-transfer tools are never exposed
        real = {c["id"] for c in caps.values()
                if c.get("family") == "transfer" and (c.get("conditions") or {}).get("real")}
        self.assertIn("transfer.real_plc", real)
        self.assertNotIn("transfer_real_plc", names)

    def test_call_tool_refusals_are_iserror_and_params_do_not_override(self):
        client = FakeSessionClient()
        unknown = mcp_server.call_tool("no_such_tool", {}, client=client)
        self.assertTrue(unknown["isError"])
        no_session = mcp_server.call_tool("project_info", {}, client=client)
        self.assertTrue(no_session["isError"])
        self.assertIn("session_id", no_session["content"][0]["text"])
        # extra keys in arguments must never reach the daemon kwargs
        ok = mcp_server.call_tool("project_info",
                                  {"session_id": "s1", "extra": "x",
                                   "method": "delete_object", "kwargs": {"a": 1}},
                                  client=client)
        self.assertFalse(ok["isError"])
        call = [r for r in client.requests if r.get("op") == "call"][-1]
        self.assertEqual(call["method"], "info")
        self.assertEqual(call["kwargs"], {})
        opened = mcp_server.call_tool("project_open", {"path": "p.gx3"}, client=client)
        self.assertFalse(opened["isError"])
        # a daemon refusal becomes isError, not an exception
        def boom(payload):
            raise Gx3Error("TOKEN_REPLAYED", "replayed")

        refused = mcp_server.call_tool("save", {"session_id": "s1"}, client=boom)
        self.assertTrue(refused["isError"])
        self.assertIn("TOKEN_REPLAYED", refused["content"][0]["text"])
        # json-rpc framing for an unknown method
        bad = mcp_server.handle({"jsonrpc": "2.0", "id": 9, "method": "nope"})
        self.assertEqual(bad["error"]["code"], -32601)
        self.assertEqual(mcp_server.handle({"jsonrpc": "2.0", "id": 10,
                                            "method": "ping"})["result"], {})


class OfflineSweepTest(unittest.TestCase):
    def test_sweep_shuffle_seed_same_order_and_leak_free(self):
        import importlib.util
        path = os.path.join(ROOT, "tools", "evidence_sweep.py")
        spec = importlib.util.spec_from_file_location("evidence_sweep", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(state_dir, ignore_errors=True))
        first = mod.sweep(12345)
        second = mod.sweep(12345)
        self.assertTrue(first["ok"], first["results"])
        self.assertTrue(first["same_order_identical"])
        self.assertTrue(first["leak_free"])
        self.assertEqual(first["order"], second["order"], "seed must be deterministic")
        self.assertEqual(first["seed"], 12345)
        rec = state.read_json(first["receipt"])
        self.assertEqual(rec["seed"], 12345)
        self.assertEqual(rec["outcome"], "committed")
        self.assertTrue(all(c["ok"] for c in rec["checks"]))


class SaveTokenTest(Base):
    def test_save_preview_token_binds_and_applies(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_save_tok")
        prev = project.save(run_dir=run, dry_run=True)
        self.assertEqual(prev["outcome"], "preview")
        self.assertTrue(prev["token"])
        self.assertNotIn("save", fake.ops())
        result = project.save(run_dir=run, token=prev["token"])
        self.assertEqual(result["outcome"], "committed")
        receipt = state.read_json(result["receipt"])
        self.assertTrue(receipt["token"]["consumed"])
        saves = len(fake.ops("save"))
        with self.assertRaises(Gx3Error) as ctx:
            project.save(run_dir=run, token=prev["token"])
        self.assertEqual(ctx.exception.code, "TOKEN_REPLAYED")
        self.assertEqual(len(fake.ops("save")), saves)
        # a bare save without a token still commits (M0 signature preserved)
        self.assertEqual(project.save()["outcome"], "committed")

    def test_save_token_wrong_kind_and_drift_refuse_before_save(self):
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_save_tok2")
        prev = project.save(run_dir=run, dry_run=True)
        saves = len(fake.ops("save"))
        with self.assertRaises(Gx3Error) as ctx:
            commit.run_xml_change(project, "import_xml", payload_bytes=st_pou_payload(),
                                  run_dir=run, token=prev["token"], rebuild=False,
                                  save=False)
        self.assertEqual(ctx.exception.code, "TOKEN_KIND_MISMATCH")
        self.assertEqual(len(fake.ops("save")), saves)
        # drift: token still unburned and the save never reaches the host
        with open(self.path, "ab") as handle:
            handle.write(b"\0")
        with self.assertRaises(Gx3Error) as ctx2:
            project.save(run_dir=run, token=prev["token"])
        self.assertEqual(ctx2.exception.code, "TOKEN_STATE_MISMATCH")
        self.assertEqual(len(fake.ops("save")), saves)


class McpTwoStepTest(unittest.TestCase):
    class Client:
        def __init__(self, apply_outcome="committed"):
            self.requests = []
            self.apply_outcome = apply_outcome

        def __call__(self, payload):
            self.requests.append(payload)
            if payload.get("op") == "call":
                kwargs = payload.get("kwargs") or {}
                if kwargs.get("dry_run"):
                    return {"outcome": "preview", "run_id": "run-1",
                            "run_dir": "D:/state/runs/run-1", "token": "tok-1",
                            "receipt": "p.json", "checks": [], "steps": []}
                return {"outcome": self.apply_outcome, "receipt": "r.json",
                        "checks": [], "steps": []}
            raise AssertionError(payload)

    def test_mutating_tool_without_token_is_forced_preview(self):
        client = self.Client()
        first = mcp_server.call_tool(
            "write_st", {"session_id": "s1", "pou": "P", "code": "X"}, client=client)
        self.assertFalse(first["isError"])
        call = client.requests[-1]
        self.assertEqual(call["method"], "write_st")
        self.assertTrue(call["kwargs"]["dry_run"])
        self.assertNotIn("token", call["kwargs"])
        data = first["structuredContent"]["data"]
        self.assertTrue(data["preview_required"])
        self.assertEqual(data["token"], "tok-1")
        self.assertEqual(data["next"]["run_dir"], "D:/state/runs/run-1")
        self.assertEqual(data["next"]["run_id"], "run-1")
        # caller cannot force dry_run off without a token
        second = mcp_server.call_tool(
            "write_st", {"session_id": "s1", "pou": "P", "code": "X",
                         "dry_run": False, "save": True}, client=client)
        self.assertFalse(second["isError"])
        self.assertTrue(client.requests[-1]["kwargs"]["dry_run"])
        # second call with token + run_dir applies
        applied = mcp_server.call_tool(
            "write_st", {"session_id": "s1", "pou": "P", "code": "X",
                         "token": "tok-1", "run_dir": "run-1"}, client=client)
        self.assertFalse(applied["isError"])
        kw = client.requests[-1]["kwargs"]
        self.assertEqual(kw["token"], "tok-1")
        # a bare run_id is resolved to the run directory path
        self.assertTrue(kw["run_dir"].replace("\\", "/").endswith("/run-1"), kw["run_dir"])
        self.assertNotIn("dry_run", kw)
        self.assertEqual(applied["structuredContent"]["data"]["outcome"], "committed")

    @unittest.skipUnless(os.name == "nt",
                         "drive-letter run_dir paths are absolute only on Windows")
    def test_windows_absolute_run_dir_is_passed_through_unchanged(self):
        client = self.Client()
        mcp_server.call_tool(
            "write_st", {"session_id": "s1", "pou": "P", "code": "X",
                         "token": "tok-1", "run_dir": "D:/state/runs/run-9"},
            client=client)
        self.assertEqual(client.requests[-1]["kwargs"]["run_dir"],
                         "D:/state/runs/run-9")

    def test_token_without_run_dir_and_uncommitted_apply_are_refused(self):
        client = self.Client(apply_outcome="preview")
        before = len(client.requests)
        refused = mcp_server.call_tool(
            "write_st", {"session_id": "s1", "pou": "P", "code": "X",
                         "token": "tok-1"}, client=client)
        self.assertTrue(refused["isError"])
        self.assertIn("run_dir", refused["content"][0]["text"])
        self.assertEqual(len(client.requests), before, "refusal must not reach daemon")
        refused2 = mcp_server.call_tool(
            "save", {"session_id": "s1", "run_dir": "run-1"}, client=client)
        self.assertTrue(refused2["isError"])
        self.assertEqual(len(client.requests), before)
        # apply call that does not report a committed outcome is an error
        bad = mcp_server.call_tool(
            "save", {"session_id": "s1", "token": "tok-1", "run_dir": "run-1"},
            client=client)
        self.assertTrue(bad["isError"])
        self.assertIn("NOT_COMMITTED", bad["content"][0]["text"])

    def test_token_params_only_on_two_step_tools(self):
        tools = {t["name"]: t for t in mcp_server.tools_list()}
        for name in mcp_server.TOKEN_TOOLS:
            props = tools[name]["inputSchema"]["properties"]
            self.assertIn("token", props, name)
            self.assertIn("run_dir", props, name)
            self.assertIn("two-step", tools[name]["description"], name)
            self.assertNotIn("token", tools[name]["inputSchema"]["required"])
        for name in ("read_ladder", "project_info", "read_devices", "sim_start"):
            props = tools[name]["inputSchema"]["properties"]
            self.assertNotIn("token", props, name)
            self.assertNotIn("run_dir", props, name)
        # read tools stay unconditional (no token, no dry_run forced)
        client = self.Client()
        read = mcp_server.call_tool(
            "read_ladder", {"session_id": "s1", "pou": "P"}, client=client)
        self.assertFalse(read["isError"])
        self.assertNotIn("dry_run", client.requests[-1]["kwargs"])


class FastSessionDaemonTest(Base):
    def _daemon_with_slow_project(self):
        import threading

        started = threading.Event()
        release = threading.Event()

        class _Slow:
            path = self.path
            readonly = False

            def __init__(self):
                self.calls = []
                self.markers = []
                self.closed = False

            def info(self):
                return {"plc_type": {"name": "FX5U"}}

            def save(self, **kwargs):
                started.set()
                release.wait(10)
                return {"done": True}

            def write_st(self, **kwargs):
                self.calls.append(kwargs.get("name"))
                marker = kwargs.get("marker")
                if marker:
                    # a duck-typed "write": if the op ever executes after close
                    # this marker (stand-in for a receipt/artifact) exists
                    with open(marker, "w", encoding="utf-8") as handle:
                        handle.write("executed")
                    self.markers.append(marker)
                return {"name": kwargs.get("name")}

            def close(self):
                self.closed = True

        daemon = session.SessionDaemon()

        class _NoHost:
            pid = 987

        daemon.host_pid = 987
        daemon.sessions["s1"] = {
            "session_id": "s1", "project": _Slow(), "project_path": self.path,
            "canonical_path": state.canonical_path(self.path), "mode": "copy",
            "state": "open", "readonly": False, "owner": {}, "host_pid": 987,
            "sha256": None, "target": "project", "started_at": state.now_iso(),
            "target_binding": {"mode": "project",
                               "path": state.canonical_path(self.path),
                               "real_plc": False}}
        return daemon, started, release

    def _daemon_for_open(self):
        daemon = session.SessionDaemon()
        daemon.host_pid = 987
        opened = []

        class _Project:
            def __init__(self, path, readonly):
                self.path = path
                self.readonly = readonly

            def info(self):
                return {"plc_type": {"name": "FX5U"}}

            def close(self):
                pass

        class _Gx:
            def open(self, path, readonly=False):
                project = _Project(path, readonly)
                opened.append(project)
                return project

            def close(self):
                pass

        fake_gx = _Gx()
        daemon._gx = lambda: fake_gx
        return daemon, opened

    def test_per_op_timeouts(self):
        self.assertEqual(session.method_timeout("build"), session.OP_TIMEOUT_LONG)
        self.assertEqual(session.method_timeout("apply_xml"), 300.0)
        self.assertEqual(session.method_timeout("info"), 120.0)
        self.assertEqual(session.method_timeout("read_ladder"), 120.0)
        self.assertEqual(session.EXIT_TIMEOUT, 124)

    def test_hung_op_times_out_124_with_leave_state_unknown(self):
        import time
        daemon, started, release = self._daemon_with_slow_project()
        row = daemon.sessions["s1"]
        with self.assertRaises(Gx3Error) as ctx:
            daemon._handle_call({"session_id": "s1", "method": "save",
                                 "timeout": 0.05})
        err = ctx.exception
        self.assertEqual(err.code, "HOST_TIMEOUT")
        self.assertEqual(err.exit_code, session.EXIT_TIMEOUT)
        self.assertEqual(err.details["outcome"], "outcome_unknown")
        self.assertEqual(err.details["leave_state"],
                         {"modified": "unknown", "compiled": "unknown"})
        self.assertEqual(err.details["session_state"], "unknown")
        self.assertTrue(started.wait(2))
        self.assertEqual(row["state"], "unknown")
        # ping/list stay answerable while the host op is stuck (no lock needed)
        ping = daemon.handle({"op": "ping"})["data"]
        self.assertTrue(ping["pong"])
        self.assertEqual(ping["inflight"][0]["session_id"], "s1")
        self.assertEqual(ping["inflight"][0]["state"], "unknown")
        calls = ping["inflight"][0]["inflight"]
        self.assertEqual(len(calls), 1)
        entry = next(iter(calls.values()))
        self.assertEqual(entry["method"], "save")
        self.assertEqual(entry["phase"], "running")
        self.assertTrue(entry["timed_out"])
        self.assertTrue(entry["timed_out_at"])
        self.assertEqual(entry["call_id"], err.details["call_id"])
        listed = daemon.handle({"op": "list"})["data"]["sessions"][0]
        self.assertEqual(listed["state"], "unknown")
        self.assertIn(entry["call_id"], listed["inflight"])
        # when the stuck op finally returns the late completion is recorded but
        # the state STAYS unknown; only a later successful call reopens it
        release.set()
        deadline = time.time() + 5
        while time.time() < deadline and row.get("inflight"):
            time.sleep(0.01)
        self.assertEqual(row["state"], "unknown")
        self.assertEqual(row["recovered_after_timeout"]["method"], "save")
        self.assertIsNone(row["recovered_after_timeout"]["error"])
        self.assertNotIn("inflight", row)
        ping2 = daemon.handle({"op": "ping"})["data"]
        self.assertEqual(ping2["inflight"], [])
        self.assertEqual(row["state"], "unknown")
        # normal calls work again and are the documented reset to "open"
        self.assertEqual(daemon._handle_call({"session_id": "s1",
                                              "method": "info"})["ok"], True)
        self.assertEqual(row["state"], "open")
        self.assertEqual(row["recovered_after_timeout"]["method"], "save",
                         "the recovery marker is kept for the audit trail")

    def test_per_call_inflight_shows_queued_and_running(self):
        import time
        daemon, started, release = self._daemon_with_slow_project()
        row = daemon.sessions["s1"]
        results = {}

        def call(key, timeout):
            try:
                results[key] = daemon._handle_call(
                    {"session_id": "s1", "method": "save", "timeout": timeout})
            except Exception as exc:  # noqa: BLE001
                results[key] = exc

        one = threading.Thread(target=call, args=("one", 30.0))
        one.start()
        self.assertTrue(started.wait(2))
        two = threading.Thread(target=call, args=("two", 30.0))
        two.start()
        deadline = time.time() + 3
        while time.time() < deadline and len(row.get("inflight") or {}) < 2:
            time.sleep(0.01)
        inflight = row.get("inflight") or {}
        self.assertEqual(len(inflight), 2, "both calls must be visible")
        phases = sorted(call_entry["phase"] for call_entry in inflight.values())
        self.assertEqual(phases, ["queued", "running"])
        ping = daemon.handle({"op": "ping"})["data"]
        self.assertEqual(len(ping["inflight"]), 1)
        self.assertEqual(len(ping["inflight"][0]["inflight"]), 2)
        self.assertEqual(ping["inflight"][0]["state"], "in_flight")
        listed = daemon.handle({"op": "list"})["data"]["sessions"][0]
        self.assertEqual(len(listed["inflight"]), 2)
        self.assertEqual(listed["state"], "in_flight")
        # the registry copy (daemon.json) shows both calls too
        daemon.port = 1
        daemon.token = "tok"
        daemon.started_at = state.now_iso()
        daemon.recovered = {}
        daemon._write_registry()
        with open(session.daemon_path(), encoding="utf-8") as handle:
            info = json.load(handle)
        self.assertEqual(len(info["sessions"][0]["inflight"]), 2)
        release.set()
        one.join(5)
        two.join(5)
        self.assertFalse(one.is_alive())
        self.assertFalse(two.is_alive())
        self.assertTrue(results["one"]["ok"], results["one"])
        self.assertTrue(results["two"]["ok"], results["two"])
        self.assertEqual(row["state"], "open")
        self.assertNotIn("inflight", row)

    def test_timeout_marks_only_its_own_call_and_skips_queued_op(self):
        import time
        daemon, started, release = self._daemon_with_slow_project()
        row = daemon.sessions["s1"]
        project = row["project"]
        results = {}

        def call(key, payload):
            try:
                results[key] = daemon._handle_call(payload)
            except Exception as exc:  # noqa: BLE001
                results[key] = exc

        one = threading.Thread(target=call, args=(
            "running", {"session_id": "s1", "method": "save", "timeout": 30.0}))
        one.start()
        self.assertTrue(started.wait(2))
        two = threading.Thread(target=call, args=(
            "queued", {"session_id": "s1", "method": "write_st",
                       "kwargs": {"name": "late"}, "timeout": 0.05}))
        two.start()
        two.join(5)
        self.assertFalse(two.is_alive())
        err = results["queued"]
        self.assertIsInstance(err, Gx3Error)
        self.assertEqual(err.code, "HOST_TIMEOUT")
        self.assertEqual(err.exit_code, session.EXIT_TIMEOUT)
        self.assertEqual(row["state"], "unknown")
        # the running call's entry is untouched; only the queued call is marked
        inflight = row["inflight"]
        self.assertEqual(len(inflight), 2)
        timed_out = [c for c in inflight.values() if c["timed_out"]]
        self.assertEqual([c["method"] for c in timed_out], ["write_st"])
        self.assertEqual(timed_out[0]["call_id"], err.details["call_id"])
        running = [c for c in inflight.values() if not c["timed_out"]]
        self.assertEqual([c["method"] for c in running], ["save"])
        self.assertEqual(running[0]["phase"], "running")
        ping = daemon.handle({"op": "ping"})["data"]
        calls = ping["inflight"][0]["inflight"]
        self.assertEqual(len(calls), 2)
        self.assertEqual(sorted(c["timed_out"] for c in calls.values()),
                         [False, True])
        # release the running op: it completes normally; the queued 'work' call
        # must NOT execute after its caller got HOST_TIMEOUT
        release.set()
        one.join(5)
        self.assertFalse(one.is_alive())
        self.assertIsInstance(results["running"], dict)
        self.assertTrue(results["running"]["ok"])
        self.assertEqual(project.calls, [],
                         "a call queued past its timeout must not run")
        self.assertNotIn("inflight", row)
        self.assertEqual(row["state"], "open",
                         "the successful running call completes after the "
                         "timeout and reopens the session")
        # R1 (t38): the skip is recorded in skipped_calls, NOT in
        # recovered_after_timeout (reserved for a late completion)
        self.assertNotIn("recovered_after_timeout", row)
        skips = row["skipped_calls"]
        self.assertEqual(len(skips), 1)
        self.assertEqual(skips[0]["method"], "write_st")
        self.assertEqual(skips[0]["call_id"], err.details["call_id"])
        self.assertTrue(skips[0]["skipped"])
        self.assertEqual(skips[0]["reason"], "timeout")
        self.assertIn("timed out", skips[0]["note"])
        listed = daemon.handle({"op": "list"})["data"]["sessions"][0]
        self.assertEqual(listed["skipped_calls"][0]["call_id"],
                         err.details["call_id"])
        self.assertEqual(row["state"], "open")
        # a later successful call keeps the session open
        self.assertTrue(daemon._handle_call(
            {"session_id": "s1", "method": "info"})["ok"])
        self.assertEqual(row["state"], "open")

    def test_skipped_queued_call_does_not_overwrite_late_completion(self):
        """R1 repro A (t38): the timed-out RUNNING call's late completion is
        recorded in recovered_after_timeout; the queued call that timed out
        behind it is skipped afterwards and must NOT overwrite that record --
        its skip is appended to skipped_calls.  The running call's
        recovered_after_timeout (save/error None/call_id) survives."""
        import time
        daemon, started, release = self._daemon_with_slow_project()
        row = daemon.sessions["s1"]
        project = row["project"]
        results = {}

        def call(key, payload):
            try:
                results[key] = daemon._handle_call(payload)
            except Exception as exc:  # noqa: BLE001
                results[key] = exc

        first = threading.Thread(target=call, args=(
            "running", {"session_id": "s1", "method": "save", "timeout": 0.3}))
        first.start()
        self.assertTrue(started.wait(2))
        second = threading.Thread(target=call, args=(
            "queued", {"session_id": "s1", "method": "write_st",
                       "kwargs": {"name": "queued"}, "timeout": 0.15}))
        second.start()
        second.join(5)
        first.join(5)
        self.assertFalse(second.is_alive())
        self.assertFalse(first.is_alive())
        for key in ("running", "queued"):
            err = results[key]
            self.assertIsInstance(err, Gx3Error, key)
            self.assertEqual(err.code, "HOST_TIMEOUT", key)
            self.assertEqual(err.exit_code, EXIT_TIMEOUT, key)
        slow_call_id = results["running"].details["call_id"]
        queued_call_id = results["queued"].details["call_id"]
        self.assertEqual(row["state"], "unknown")
        # the slow op is still running; release it.  Its worker records the late
        # completion first, then the queued worker dequeues and skips.
        release.set()
        deadline = time.time() + 5
        while time.time() < deadline and (row.get("inflight")
                                          or not row.get("skipped_calls")):
            time.sleep(0.01)
        self.assertNotIn("inflight", row)
        self.assertEqual(project.calls, [],
                         "the skipped queued call must never touch the project")
        recovery = row["recovered_after_timeout"]
        self.assertEqual(recovery["method"], "save",
                         "the late completion of the timed-out running call "
                         "must survive the queued call's skip")
        self.assertIsNone(recovery["error"])
        self.assertEqual(recovery["call_id"], slow_call_id)
        self.assertNotIn("skipped", recovery)
        self.assertNotEqual(recovery.get("call_id"), queued_call_id)
        skips = row["skipped_calls"]
        self.assertEqual(len(skips), 1)
        self.assertEqual(skips[0]["method"], "write_st")
        self.assertEqual(skips[0]["call_id"], queued_call_id)
        self.assertTrue(skips[0]["skipped"])
        self.assertEqual(skips[0]["reason"], "timeout")
        self.assertIn("timed out", skips[0]["note"])
        self.assertEqual(row["state"], "unknown",
                         "the late completion leaves the state unknown")
        listed = daemon.handle({"op": "list"})["data"]["sessions"][0]
        self.assertEqual(listed["recovered_after_timeout"]["method"], "save")
        self.assertEqual(listed["skipped_calls"][0]["call_id"], queued_call_id)
        # the public copy is detached from the row
        listed["skipped_calls"][0]["method"] = "mutated"
        self.assertEqual(row["skipped_calls"][0]["method"], "write_st")

    def test_close_refuses_queued_call_before_project_touch(self):
        """R2 (t38): a call queued when close_session runs must not execute after
        the session/project was closed.  The worker dequeues after close, sees
        row['closed'] and refuses with SESSION_ERROR (executed=False) without
        calling the duck-typed op: no project call, no marker/receipt write;
        close still completes and the session is gone."""
        import time
        daemon, _started, _release = self._daemon_with_slow_project()
        row = daemon.sessions["s1"]
        project = row["project"]
        marker = os.path.join(self.dir, "marker.txt")
        results = {}

        def call():
            try:
                results["queued"] = daemon._handle_call(
                    {"session_id": "s1", "method": "write_st",
                     "kwargs": {"name": "after-close", "marker": marker},
                     "timeout": 30.0})
            except Exception as exc:  # noqa: BLE001
                results["queued"] = exc

        # Hold the daemon's global lock (the close path acquires it before
        # closing the project): the queued call's worker blocks on the lock
        # while the close marks the row closed and closes the project.
        daemon.lock.acquire()
        try:
            worker = threading.Thread(target=call)
            worker.start()
            deadline = time.time() + 3
            while time.time() < deadline and not row.get("inflight"):
                time.sleep(0.01)
            self.assertEqual(len(row.get("inflight") or {}), 1)
            entry = next(iter(row["inflight"].values()))
            self.assertEqual(entry["method"], "write_st")
            self.assertEqual(entry["phase"], "queued")
            closed = daemon.close_session("s1")
            self.assertEqual(closed["closed"], ["s1"])
            self.assertNotIn("s1", daemon.sessions)
            self.assertTrue(project.closed, "close_session closes the project")
            self.assertTrue(row.get("closed"))
            self.assertEqual(row["state"], "closed")
        finally:
            daemon.lock.release()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        err = results["queued"]
        self.assertIsInstance(err, Gx3Error)
        self.assertEqual(err.code, "SESSION_ERROR")
        self.assertEqual(err.exit_code, EXIT_FAILURE)
        self.assertEqual(err.stage, "session")
        self.assertEqual(err.details["reason"], "session_closed")
        self.assertIs(err.details["executed"], False)
        self.assertEqual(err.details["session_id"], "s1")
        self.assertEqual(err.details["method"], "write_st")
        self.assertEqual(project.calls, [],
                         "the queued op must never run after close")
        self.assertEqual(project.markers, [])
        self.assertFalse(os.path.exists(marker),
                         "no receipt/write may happen after close")
        self.assertNotIn("inflight", row)
        self.assertNotIn("recovered_after_timeout", row)
        skips = row["skipped_calls"]
        self.assertEqual(len(skips), 1)
        self.assertEqual(skips[0]["method"], "write_st")
        self.assertTrue(skips[0]["skipped"])
        self.assertEqual(skips[0]["reason"], "closed")
        self.assertIn("closed", skips[0]["note"])
        self.assertEqual(row["state"], "closed",
                         "the refused call must not reopen the closed row")
        # any later call on the removed session is an unknown session
        with self.assertRaises(Gx3Error) as ctx:
            daemon._handle_call({"session_id": "s1", "method": "info"})
        self.assertEqual(ctx.exception.code, "NOT_FOUND")

    def test_close_waits_for_running_call_result_unchanged(self):
        """R2 (t38): a call already RUNNING when close is requested keeps its
        normal semantics -- close waits for the global lock and the caller
        still gets its result; nothing is skipped or marked closed early."""
        import time
        daemon, started, release = self._daemon_with_slow_project()
        row = daemon.sessions["s1"]
        project = row["project"]
        results = {}

        def running():
            try:
                results["running"] = daemon._handle_call(
                    {"session_id": "s1", "method": "save", "timeout": 30.0})
            except Exception as exc:  # noqa: BLE001
                results["running"] = exc

        def closing():
            try:
                results["close"] = daemon.handle(
                    {"op": "close", "session_id": "s1"})
            except Exception as exc:  # noqa: BLE001
                results["close"] = exc

        one = threading.Thread(target=running)
        one.start()
        self.assertTrue(started.wait(2))
        closer = threading.Thread(target=closing)
        closer.start()
        time.sleep(0.2)
        self.assertTrue(closer.is_alive(), "close must wait for the running op")
        self.assertFalse(project.closed)
        self.assertNotIn("closed", row)
        self.assertEqual(row["state"], "in_flight")
        release.set()
        one.join(5)
        closer.join(5)
        self.assertFalse(one.is_alive())
        self.assertFalse(closer.is_alive())
        self.assertIsInstance(results["running"], dict)
        self.assertTrue(results["running"]["ok"], results["running"])
        self.assertEqual(results["running"]["data"], {"done": True})
        self.assertTrue(results["close"]["ok"], results["close"])
        self.assertEqual(results["close"]["data"]["closed"], ["s1"])
        self.assertTrue(project.closed)
        self.assertEqual(row["state"], "closed")
        self.assertNotIn("skipped_calls", row)
        self.assertNotIn("recovered_after_timeout", row)
        self.assertNotIn("inflight", row)

    def test_close_during_running_call_timeout_keeps_timeout_semantics(self):
        """R2 (t38): a running call that times out while close is waiting keeps
        HOST_TIMEOUT semantics; its late completion records
        recovered_after_timeout, then close marks the row closed -- the closed
        row never becomes 'open'."""
        import time
        daemon, started, release = self._daemon_with_slow_project()
        row = daemon.sessions["s1"]
        project = row["project"]
        results = {}

        def running():
            try:
                results["running"] = daemon._handle_call(
                    {"session_id": "s1", "method": "save", "timeout": 0.25})
            except Exception as exc:  # noqa: BLE001
                results["running"] = exc

        def closing():
            try:
                results["close"] = daemon.handle(
                    {"op": "close", "session_id": "s1"})
            except Exception as exc:  # noqa: BLE001
                results["close"] = exc

        one = threading.Thread(target=running)
        one.start()
        self.assertTrue(started.wait(2))
        closer = threading.Thread(target=closing)
        closer.start()
        one.join(5)
        self.assertFalse(one.is_alive())
        self.assertIsInstance(results["running"], Gx3Error)
        self.assertEqual(results["running"].code, "HOST_TIMEOUT")
        self.assertEqual(results["running"].exit_code, EXIT_TIMEOUT)
        call_id = results["running"].details["call_id"]
        self.assertEqual(row["state"], "unknown")
        self.assertTrue(closer.is_alive(), "close still waits for the late op")
        self.assertFalse(project.closed)
        release.set()
        closer.join(5)
        self.assertFalse(closer.is_alive())
        self.assertTrue(results["close"]["ok"], results["close"])
        self.assertEqual(results["close"]["data"]["closed"], ["s1"])
        self.assertTrue(project.closed)
        self.assertEqual(row["state"], "closed")
        self.assertNotIn("inflight", row)
        rec = row["recovered_after_timeout"]
        self.assertEqual(rec["method"], "save")
        self.assertEqual(rec["call_id"], call_id)
        self.assertIsNone(rec["error"])
        self.assertNotIn("skipped", rec)
        self.assertNotIn("skipped_calls", row)

    def test_skipped_closed_call_boundary_timeout_never_overwrites_recovery(self):
        """t42 (R1 residual race): a queued call that is SKIPPED by close, whose
        caller's timeout expires during the worker's skip bookkeeping, reaches
        the ``elif not finished`` branch in ``_handle_call`` with
        ``current is None``.  A skipped call never ran, so it must NOT write or
        overwrite ``recovered_after_timeout`` (the prior timed-out running
        call's late completion survives), its skip stays in ``skipped_calls``
        and the caller gets the skip error (SESSION_ERROR), not a timeout.

        Deterministic version of the t41 widened probe: the skip bookkeeping
        (``_record_skip``) is held on a gate while caller B's 0.2 s wait
        expires, and the worker's ``done.set()`` is held until the caller has
        processed the boundary, so the ``current is None`` boundary branch is
        reached every time.
        """
        import time
        daemon, started, release = self._daemon_with_slow_project()
        row = daemon.sessions["s1"]
        project = row["project"]
        results = {}

        def call(key, payload):
            try:
                results[key] = daemon._handle_call(payload)
            except Exception as exc:  # noqa: BLE001
                results[key] = exc

        # 1. natural prior late completion: a running call times out, then
        # completes late -> recovered_after_timeout = {method: "slow", ...}
        first = threading.Thread(target=call, args=(
            "save", {"session_id": "s1", "method": "save", "timeout": 0.2}))
        first.start()
        self.assertTrue(started.wait(2))
        first.join(5)
        self.assertFalse(first.is_alive())
        err = results["save"]
        self.assertIsInstance(err, Gx3Error)
        self.assertEqual(err.code, "HOST_TIMEOUT")
        slow_call_id = err.details["call_id"]
        release.set()
        deadline = time.time() + 5
        while time.time() < deadline and (row.get("inflight")
                                          or not row.get("recovered_after_timeout")):
            time.sleep(0.01)
        self.assertNotIn("inflight", row)
        self.assertEqual(row["state"], "unknown")
        self.assertEqual(row["recovered_after_timeout"]["method"], "save")
        self.assertEqual(row["recovered_after_timeout"]["call_id"], slow_call_id)

        # 2. gates: hold the worker inside the skip bookkeeping (under
        # _state_lock) and hold its done.set() until the boundary is processed
        skip_entered = threading.Event()
        skip_gate = threading.Event()
        done_called = threading.Event()
        allow_done = threading.Event()
        orig_skip = daemon._record_skip

        def gated_skip(row_, entry_, reason):
            rec = orig_skip(row_, entry_, reason)
            skip_entered.set()
            skip_gate.wait(5)
            return rec

        orig_run = daemon._run_call

        class _GatedDone:
            def __init__(self, real):
                self.real = real

            def set(self):
                done_called.set()
                allow_done.wait(5)
                self.real.set()

            def wait(self, timeout=None):
                return self.real.wait(timeout)

        def gated_run(row_, project_, method_, kwargs_, entry_, box_, done_):
            return orig_run(row_, project_, method_, kwargs_, entry_, box_,
                            _GatedDone(done_))

        daemon._record_skip = gated_skip
        daemon._run_call = gated_run

        # 3. hold the global lock (the close path acquires it), queue a call,
        # then close the session so the queued call is skipped
        daemon.lock.acquire()
        try:
            queued = threading.Thread(target=call, args=(
                "queued", {"session_id": "s1", "method": "write_st",
                           "kwargs": {"name": "after-close"}, "timeout": 0.2}))
            queued.start()
            deadline = time.time() + 3
            while time.time() < deadline and not row.get("inflight"):
                time.sleep(0.01)
            self.assertEqual(len(row.get("inflight") or {}), 1)
            closed = daemon.close_session("s1")
            self.assertEqual(closed["closed"], ["s1"])
            self.assertTrue(project.closed)
            self.assertTrue(row.get("closed"))
        finally:
            daemon.lock.release()
        # worker: refuses (closed) and blocks inside _record_skip
        self.assertTrue(skip_entered.wait(5))
        time.sleep(0.3)  # caller B's 0.2 s wait expires while the skip is written
        skip_gate.set()   # worker finishes the bookkeeping, releases _state_lock
        # worker now blocks in the gated done.set() before the real event is set,
        # so caller B's boundary branch runs with current=None and finished=False
        queued.join(5)
        self.assertFalse(queued.is_alive())
        self.assertTrue(done_called.wait(5), "worker should reach done.set()")
        allow_done.set()
        deadline = time.time() + 5
        while time.time() < deadline and row.get("inflight"):
            time.sleep(0.01)
        err_b = results["queued"]
        self.assertIsInstance(err_b, Gx3Error)
        self.assertEqual(err_b.code, "SESSION_ERROR",
                         "the skipped call answers with the skip error, not a timeout")
        self.assertEqual(err_b.exit_code, EXIT_FAILURE)
        self.assertEqual(err_b.details["reason"], "session_closed")
        self.assertIs(err_b.details["executed"], False)
        # the prior late completion of the timed-out running call survives
        recovery = row["recovered_after_timeout"]
        self.assertEqual(recovery["method"], "save")
        self.assertEqual(recovery["call_id"], slow_call_id)
        self.assertIsNone(recovery["error"])
        self.assertNotIn("late", recovery)
        # the skipped call is recorded exactly once, in skipped_calls only
        skips = row["skipped_calls"]
        self.assertEqual(len(skips), 1)
        self.assertEqual(skips[0]["method"], "write_st")
        self.assertTrue(skips[0]["skipped"])
        self.assertEqual(skips[0]["reason"], "closed")
        self.assertEqual(project.calls,
                         [], "the skipped op must never touch the project")
        self.assertEqual(row["state"], "closed",
                         "the refused call must not reopen/change the closed row")

    def test_second_writer_open_refused_project_locked_and_reattach(self):
        daemon, opened = self._daemon_for_open()
        first = daemon.handle({"op": "open", "path": self.path})["data"]
        self.assertFalse(first["readonly"])
        self.assertEqual(first["mode"], "copy")
        self.assertEqual(len(opened), 1)
        self.assertEqual(first["state"], "open")
        self.assertTrue(os.path.isfile(session._lock_path(self.path)))
        with self.assertRaises(Gx3Error) as ctx:
            daemon.handle({"op": "open", "path": self.path, "readonly": False})
        err = ctx.exception
        self.assertEqual(err.code, "PROJECT_LOCKED")
        self.assertEqual(err.exit_code, EXIT_REFUSED)
        self.assertEqual(err.stage, "session")
        details = err.details or {}
        self.assertEqual(details["holder"]["session_id"], first["session_id"])
        self.assertEqual(details["holder"]["pid"], os.getpid())
        self.assertEqual(details["holder"]["path"],
                         state.canonical_path(self.path))
        self.assertIn("session_id", details["remediation"])
        self.assertIn("close", details["remediation"])
        # refused before any host open: still exactly one project opened
        self.assertEqual(len(opened), 1)
        listed = daemon.handle({"op": "list"})["data"]["sessions"]
        self.assertEqual([s["session_id"] for s in listed], [first["session_id"]])
        self.assertEqual(listed[0]["state"], "open")
        # explicit re-attach with the same session_id is the idempotent path
        again = daemon.handle({"op": "open", "path": self.path,
                               "readonly": False,
                               "session_id": first["session_id"]})["data"]
        self.assertEqual(again["session_id"], first["session_id"])
        self.assertEqual(len(opened), 1)
        # a read-only open attaches to the existing (write) session
        ro = daemon.handle({"op": "open", "path": self.path,
                            "readonly": True})["data"]
        self.assertEqual(ro["session_id"], first["session_id"])
        self.assertEqual(len(opened), 1)
        # closing releases the lock and lets a new writer open
        closed = daemon.handle({"op": "close",
                                "session_id": first["session_id"]})["data"]
        self.assertEqual(closed["closed"], [first["session_id"]])
        self.assertFalse(os.path.isfile(session._lock_path(self.path)))
        second = daemon.handle({"op": "open", "path": self.path})["data"]
        self.assertNotEqual(second["session_id"], first["session_id"])
        self.assertEqual(len(opened), 2)
        self.assertTrue(os.path.isfile(session._lock_path(self.path)))

    def test_reattach_rejects_other_project_and_unknown_session(self):
        daemon, opened = self._daemon_for_open()
        first = daemon.handle({"op": "open", "path": self.path})["data"]
        other = os.path.join(self.dir, "other.gx3")
        with self.assertRaises(Gx3Error) as ctx:
            daemon.handle({"op": "open", "path": other,
                           "session_id": first["session_id"]})
        self.assertEqual(ctx.exception.code, "SESSION_TARGET_MISMATCH")
        self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
        with self.assertRaises(Gx3Error) as ctx2:
            daemon.handle({"op": "open", "path": self.path,
                           "session_id": "s-does-not-exist"})
        self.assertEqual(ctx2.exception.code, "NOT_FOUND")
        self.assertEqual(len(opened), 1)
        daemon.handle({"op": "close", "all": True})

    def test_readonly_open_does_not_block_writer_and_reads_attach(self):
        daemon, opened = self._daemon_for_open()
        ro = daemon.handle({"op": "open", "path": self.path,
                            "readonly": True})["data"]
        self.assertTrue(ro["readonly"])
        self.assertEqual(ro["mode"], "readonly")
        self.assertFalse(os.path.isfile(session._lock_path(self.path)),
                         "a read-only session takes no per-project lock")
        # the same path may still be opened for writing by this daemon
        writer = daemon.handle({"op": "open", "path": self.path,
                                "readonly": False})["data"]
        self.assertNotEqual(writer["session_id"], ro["session_id"])
        self.assertFalse(writer["readonly"])
        self.assertTrue(os.path.isfile(session._lock_path(self.path)))
        self.assertEqual(len(opened), 2)
        # a second read-only open attaches to the live write session
        ro2 = daemon.handle({"op": "open", "path": self.path,
                             "readonly": True})["data"]
        self.assertEqual(ro2["session_id"], writer["session_id"])
        # and a second writer is still refused
        with self.assertRaises(Gx3Error) as ctx:
            daemon.handle({"op": "open", "path": self.path, "readonly": False})
        self.assertEqual(ctx.exception.code, "PROJECT_LOCKED")
        self.assertEqual(len(opened), 2)
        closed = daemon.handle({"op": "close", "all": True})["data"]
        self.assertEqual(sorted(closed["closed"]),
                         sorted([ro["session_id"], writer["session_id"]]))
        self.assertFalse(os.path.isfile(session._lock_path(self.path)))

    def test_cross_target_refused(self):
        daemon, _started, release = self._daemon_with_slow_project()
        release.set()
        with self.assertRaises(Gx3Error) as ctx:
            daemon._handle_call({"session_id": "s1", "method": "info", "target": "real"})
        self.assertEqual(ctx.exception.code, "SESSION_TARGET_MISMATCH")
        self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
        with self.assertRaises(Gx3Error) as ctx2:
            daemon._handle_call({"session_id": "s1", "method": "info",
                                 "target": {"mode": "simulator"}})
        self.assertEqual(ctx2.exception.code, "SESSION_TARGET_MISMATCH")
        with self.assertRaises(Gx3Error) as ctx3:
            daemon._handle_call({"session_id": "s1", "method": "info",
                                 "target": {"path": os.path.join(self.dir, "other.gx3")}})
        self.assertEqual(ctx3.exception.code, "SESSION_TARGET_MISMATCH")
        with self.assertRaises(Gx3Error) as ctx4:
            daemon._handle_call({"session_id": "s1", "method": "info",
                                 "kwargs": {"allow_real_plc": True}})
        self.assertEqual(ctx4.exception.code, "REAL_PLC_DISABLED")
        ok = daemon._handle_call({"session_id": "s1", "method": "info",
                                  "target": {"mode": "project",
                                             "path": self.path}})
        self.assertTrue(ok["ok"])

    def test_previous_registry_reports_dead_daemon_as_orphan(self):
        info = {"pid": 999999, "port": 1, "token": "secret",
                "sessions": [{"session_id": "s-old"}]}
        state.write_json(session.daemon_path(), info)
        prev = session.SessionDaemon._previous_registry()
        self.assertEqual(prev["pid"], 999999)
        self.assertNotIn("token", prev)
        self.assertEqual(prev["sessions"], [{"session_id": "s-old"}])
        state.write_json(session.daemon_path(),
                         {"pid": os.getpid(), "token": "t"})
        self.assertIsNone(session.SessionDaemon._previous_registry())

    def test_registry_records_orphan_sessions(self):
        daemon, _started, release = self._daemon_with_slow_project()
        release.set()
        daemon.port = 1
        daemon.token = "tok"
        daemon.started_at = state.now_iso()
        daemon.recovered = {}
        daemon._write_registry()
        with open(session.daemon_path(), encoding="utf-8") as handle:
            info = json.load(handle)
        self.assertEqual([s["session_id"] for s in info["sessions"]], ["s1"])
        row = info["sessions"][0]
        self.assertEqual(row["project_path"], self.path)
        self.assertEqual(row["state"], "open")
        self.assertNotIn("project", row)
        self.assertNotIn("target_binding", row)
        # the next start (dead pid) sees the sessions as orphans
        info["pid"] = 999999
        state.write_json(session.daemon_path(), info)
        prev = session.SessionDaemon._previous_registry()
        self.assertEqual([s["session_id"] for s in prev["sessions"]], ["s1"])


class ErrorCatalogTest(unittest.TestCase):
    def test_catalog_returns_symbolic_code_not_number(self):
        from gxw3ctl.errors import error_for_gx
        err = error_for_gx("import", 0x1903, 1, {"errors": 136})
        self.assertEqual(err.code, "GX_IMPORT_FAILED")
        self.assertEqual(err.exit_code, EXIT_VERIFY)
        self.assertIn("valid", err.message.lower() + " " + (err.remediation or "").lower())
        err2 = error_for_gx("import", 0x6403, 0, {})
        self.assertEqual(err2.code, "GX_IMPORT_CANCELED")
        err3 = error_for_gx("build", 0x1AA4, 0, {})
        self.assertEqual(err3.code, "GX_BUILD_FAILED")
        self.assertEqual(err3.exit_code, EXIT_VERIFY)


if __name__ == "__main__":
    unittest.main()
