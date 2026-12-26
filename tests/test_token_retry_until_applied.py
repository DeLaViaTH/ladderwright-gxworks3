"""G32: consumed != applied -- a preview token stays retryable until APPLIED.

Offline only (fake host); no GX Works3 / Gxw3Host is started.

U-02 M1 acceptance: validate all bindings before consume (a failed validation
never burns the token); ``consumed`` != ``applied``; an explicit retry with the
same token is allowed until the apply reached APPLIED.  ``TOKEN_REPLAYED`` is
returned only when ``applied_at`` is set; a consumed-but-not-applied token is
re-validated against every binding (token hash, TTL/expiry, tool kind, target,
state hash, payload hash) -- ``state_hash`` is the safety net.

Run-dir records for a token-bearing apply (G32):

* ``receipt.json`` -- the terminal APPLIED receipt (``committed``); written only
  once the token reached APPLIED;
* ``refusal_receipt(_N).json`` -- pre-mutation refusal; the token stays unburned;
* ``rejected_receipt(_N).json`` / ``outcome_unknown_receipt(_N).json`` /
  ``saved_unverified_receipt(_N).json`` / ``no_op_receipt(_N).json`` -- a
  post-consume attempt that did NOT reach APPLIED; the token stays
  consumed-not-applied and retryable while the bindings still validate.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import time
import unittest

try:
    from .helpers import (fixture_text, make_gx, st_pou_payload, temp_project,
                          temp_state, write_payload)
    from .fakes.host import FakeHost
except ImportError:  # discovery with -s tests
    from helpers import (fixture_text, make_gx, st_pou_payload, temp_project,
                         temp_state, write_payload)
    from fakes.host import FakeHost

from gxw3ctl import commit, mcp_server, receipts, session, state
from gxw3ctl.errors import EXIT_FAILURE, EXIT_REFUSED, Gx3Error


# ---------------------------------------------------------------------------
# 1. state.validate_token / consume_token / mark_token_applied semantics
# ---------------------------------------------------------------------------
class TokenStateSemanticsTest(unittest.TestCase):
    BINDING = {"run_id": "r1", "state_hash": "s1", "payload_hash": "p1",
               "tool_kind": "apply_xml", "target": "t1"}

    def setUp(self):
        self.run = tempfile.mkdtemp(prefix="gxw3_token_")
        self.addCleanup(lambda: shutil.rmtree(self.run, ignore_errors=True))
        self.token = state.issue_token(self.run, dict(self.BINDING), ttl=60)
        self.record_path = os.path.join(self.run, "token.json")

    def validate(self, **overrides):
        bindings = {"state_hash": "s1", "payload_hash": "p1",
                    "tool_kind": "apply_xml", "target": "t1"}
        bindings.update(overrides)
        return state.validate_token(self.run, self.token, **bindings)

    def test_replay_is_refused_only_after_applied(self):
        rec, code = self.validate()
        self.assertIsNone(code)
        self.assertIsNotNone(rec)
        # consumed != applied: consuming alone must NOT be a replay
        state.consume_token(self.run)
        rec, code = self.validate()
        self.assertIsNone(code, "consumed but not APPLIED must stay retryable")
        self.assertIsNotNone(rec)
        # every binding is re-validated on the retry
        self.assertEqual(self.validate(state_hash="drifted")[1], "TOKEN_STATE_MISMATCH")
        self.assertEqual(self.validate(payload_hash="p2")[1], "TOKEN_INVALID")
        self.assertEqual(self.validate(tool_kind="save")[1], "TOKEN_KIND_MISMATCH")
        self.assertEqual(self.validate(target="t2")[1], "TOKEN_TARGET_MISMATCH")
        self.assertEqual(state.validate_token(self.run, "wrong-token")[1],
                         "TOKEN_INVALID")
        # only the apply that reached APPLIED makes the token a replay
        state.mark_token_applied(self.run)
        self.assertEqual(self.validate()[1], "TOKEN_REPLAYED")

    def test_consume_is_idempotent_and_never_refreshes_ttl_or_bindings(self):
        before = state.read_json(self.record_path)
        state.consume_token(self.run)
        first = state.read_json(self.record_path)
        self.assertIsNotNone(first["consumed_at"])
        self.assertEqual(first["expires_at"], before["expires_at"])
        self.assertEqual(first["issued_at"], before["issued_at"])
        for key in ("token_sha256", "state_hash", "payload_hash", "tool_kind",
                    "target", "nonce"):
            self.assertEqual(first[key], before[key], key)
        time.sleep(0.02)
        second = state.read_json(self.record_path)
        state.consume_token(self.run)
        again = state.read_json(self.record_path)
        self.assertEqual(again["consumed_at"], first["consumed_at"],
                         "consume_token must keep the FIRST consumed_at")
        self.assertEqual(second["consumed_at"], first["consumed_at"])
        self.assertEqual(again["expires_at"], first["expires_at"])
        # applied marking is also idempotent (keeps the first applied_at)
        state.mark_token_applied(self.run)
        applied = state.read_json(self.record_path)
        self.assertIsNotNone(applied["applied_at"])
        time.sleep(0.02)
        state.mark_token_applied(self.run)
        self.assertEqual(state.read_json(self.record_path)["applied_at"],
                         applied["applied_at"])

    def test_consumed_token_still_obeys_ttl_and_failed_validation_burns_nothing(self):
        # failed validation never consumes
        self.assertEqual(self.validate(state_hash="bad")[1], "TOKEN_STATE_MISMATCH")
        record = state.read_json(self.record_path)
        self.assertIsNone(record.get("consumed_at"))
        self.assertIsNone(record.get("applied_at"))
        self.assertIsNone(self.validate()[1])
        # a consumed-but-not-applied token is still TTL-bound (no refresh)
        state.consume_token(self.run)
        record = state.read_json(self.record_path)
        self.assertEqual(state.validate_token(self.run, self.token,
                                              now=record["expires_at"] + 1)[1],
                         "TOKEN_EXPIRED")


# ---------------------------------------------------------------------------
# 2. shared fixture for pipeline retry tests
# ---------------------------------------------------------------------------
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

    def token_record(self, run):
        return state.read_json(os.path.join(run, "token.json"))

    def assert_consumed_not_applied(self, run):
        record = self.token_record(run)
        self.assertIsNotNone(record["consumed_at"])
        self.assertIsNone(record["applied_at"])
        return record

    def assert_refusal(self, exc, run, code, basename="refusal_receipt.json"):
        self.assertEqual(exc.code, code)
        self.assertTrue(exc.receipt, "a refusal must carry its receipt path")
        self.assertEqual(os.path.basename(exc.receipt), basename)
        record = state.read_json(exc.receipt)
        self.assertEqual(record["outcome"], "rejected")
        self.assertEqual(receipts.validate_receipt(record), [])
        self.assertIn(code, str(record.get("recover_note")))
        return record


# ---------------------------------------------------------------------------
# 3. apply_xml: post-consume rejection is retryable with the same token
# ---------------------------------------------------------------------------
class ApplyXmlRetryTest(Base):
    def test_import_errors_consume_but_retry_until_applied(self):
        fake = FakeHost(self.text, self.path, import_errors=1)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_retry_import")
        payload = write_payload(self.dir, st_pou_payload())
        other = write_payload(self.dir, st_pou_payload(name="FB_Other"),
                              name="other_payload.xml")
        prev = project.apply_xml(payload, rebuild=True, save=True, dry_run=True,
                                 run_dir=run)
        self.assertEqual(prev["outcome"], "preview")
        token = prev["token"]
        self.assertTrue(token)
        before_sha = state.sha256_file(self.path)

        # (1) the apply fails AFTER the consume: GX errors != 0 -> rejected
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(payload, rebuild=True, save=True, run_dir=run,
                              token=token)
        self.assertEqual(ctx.exception.code, "GX_IMPORT_ERRORS")
        self.assertNotEqual(ctx.exception.exit_code, 0)
        failed = self.assert_consumed_not_applied(run)
        # the attempt record is a non-terminal side receipt; receipt.json is
        # free for the eventual APPLIED apply
        self.assertEqual(os.path.basename(ctx.exception.receipt),
                         "rejected_receipt.json")
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        self.assertEqual(state.sha256_file(self.path), before_sha)
        self.assertEqual(fake.save_count, 0, "rejected before any save")

        # bindings are still enforced after the consume: a different payload is
        # refused (TOKEN_INVALID, not a retry success) and does not burn/apply
        with self.assertRaises(Gx3Error) as wrong:
            project.apply_xml(other, rebuild=True, save=True, run_dir=run,
                              token=token)
        self.assert_refusal(wrong.exception, run, "TOKEN_INVALID")
        self.assertEqual(self.token_record(run), failed)
        self.assertEqual(fake.save_count, 0)

        # (2) explicit retry with the SAME token, same bound payload, no new
        # preview and nothing "fixed" in the payload: the transient host error
        # cleared, so the retry is allowed and reaches APPLIED
        fake.import_errors = 0
        result = project.apply_xml(payload, rebuild=True, save=True, run_dir=run,
                                   token=token)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(result["receipt"], os.path.join(run, "receipt.json"))
        receipt = state.read_json(result["receipt"])
        self.assertEqual(receipts.validate_receipt(receipt), [])
        self.assertEqual(receipt["outcome"], "committed")
        self.assertTrue(receipt["token"]["consumed"])
        applied = self.token_record(run)
        self.assertEqual(applied["consumed_at"], failed["consumed_at"],
                         "retry must keep the first consumed_at (no TTL refresh)")
        self.assertIsNotNone(applied["applied_at"])
        self.assertEqual(fake.save_count, 1)
        # the earlier rejected attempt record survives the later apply
        self.assertTrue(os.path.isfile(ctx.exception.receipt))

        # (3) after APPLIED the same token is a replay: refused, no mutation
        imports, saves = len(fake.ops("import_xml")), len(fake.ops("save"))
        with self.assertRaises(Gx3Error) as replay:
            project.apply_xml(payload, rebuild=True, save=True, run_dir=run,
                              token=token)
        self.assertEqual(replay.exception.code, "TOKEN_REPLAYED")
        self.assertEqual(replay.exception.exit_code, EXIT_REFUSED)
        # the TOKEN_INVALID refusal already occupies refusal_receipt.json
        self.assert_refusal(replay.exception, run, "TOKEN_REPLAYED",
                            basename="refusal_receipt_2.json")
        self.assertEqual(self.token_record(run), applied)
        self.assertEqual(len(fake.ops("import_xml")), imports)
        self.assertEqual(len(fake.ops("save")), saves)
        self.assertEqual(state.read_json(os.path.join(run, "receipt.json")), receipt)

    def test_rebuild_errors_consume_but_state_drift_refuses_the_retry(self):
        fake = FakeHost(self.text, self.path, rebuild_errors=1)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_retry_rebuild")
        payload = write_payload(self.dir, st_pou_payload())
        prev = project.apply_xml(payload, rebuild=True, save=True, dry_run=True,
                                 run_dir=run)
        token = prev["token"]
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(payload, rebuild=True, save=True, run_dir=run,
                              token=token)
        self.assertEqual(ctx.exception.code, "GX_BUILD_ERRORS")
        failed = self.assert_consumed_not_applied(run)
        self.assertEqual(os.path.basename(ctx.exception.receipt),
                         "rejected_receipt.json")
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        self.assertEqual(fake.save_count, 0, "rebuild errors block the save")
        # the failed import/rebuild left the host project flagged modified: the
        # state hash drifted, so the retry is refused by the safety net (NOT
        # TOKEN_REPLAYED -- the consumed token itself is not the reason)
        self.assertTrue(fake.modified)
        with self.assertRaises(Gx3Error) as retry:
            project.apply_xml(payload, rebuild=True, save=True, run_dir=run,
                              token=token)
        self.assert_refusal(retry.exception, run, "TOKEN_STATE_MISMATCH")
        final = self.token_record(run)
        self.assertEqual(final["consumed_at"], failed["consumed_at"])
        self.assertIsNone(final["applied_at"])
        self.assertEqual(fake.save_count, 0)
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))


# ---------------------------------------------------------------------------
# 4. save: host death -> outcome_unknown, explicit retry only when unchanged
# ---------------------------------------------------------------------------
class SaveOutcomeUnknownRetryTest(Base):
    def test_save_host_death_retry_allowed_when_state_unchanged(self):
        fake = FakeHost(self.text, self.path, save_fails=True)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_save_death")
        before_sha = state.sha256_file(self.path)
        prev = project.save(run_dir=run, dry_run=True)
        token = prev["token"]
        with self.assertRaises(Gx3Error) as ctx:
            project.save(run_dir=run, token=token)
        exc = ctx.exception
        self.assertEqual(exc.code, "OUTCOME_UNKNOWN")
        self.assertEqual(exc.exit_code, EXIT_FAILURE)
        failed = self.assert_consumed_not_applied(run)
        self.assertEqual(os.path.basename(exc.receipt),
                         "outcome_unknown_receipt.json")
        record = state.read_json(exc.receipt)
        self.assertEqual(record["outcome"], "outcome_unknown")
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        self.assertEqual(state.sha256_file(self.path), before_sha)
        self.assertEqual(fake.save_count, 1, "one attempt only: no auto-retry")
        # explicit retry with the same token; the state hash still matches
        fake.save_fails = False
        result = project.save(run_dir=run, token=token)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(result["receipt"], os.path.join(run, "receipt.json"))
        applied = self.token_record(run)
        self.assertEqual(applied["consumed_at"], failed["consumed_at"])
        self.assertIsNotNone(applied["applied_at"])
        self.assertEqual(fake.save_count, 2, "one failed attempt + one explicit retry")
        self.assertTrue(os.path.isfile(exc.receipt))
        # further retry after APPLIED -> TOKEN_REPLAYED, no host save
        with self.assertRaises(Gx3Error) as replay:
            project.save(run_dir=run, token=token)
        self.assertEqual(replay.exception.code, "TOKEN_REPLAYED")
        self.assertEqual(fake.save_count, 2)

    def test_save_outcome_unknown_retry_refused_when_state_changed(self):
        fake = FakeHost(self.text, self.path, save_fails=True)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_save_death_drift")
        prev = project.save(run_dir=run, dry_run=True)
        token = prev["token"]
        with self.assertRaises(Gx3Error) as ctx:
            project.save(run_dir=run, token=token)
        self.assertEqual(ctx.exception.code, "OUTCOME_UNKNOWN")
        failed = self.assert_consumed_not_applied(run)
        # the file changed after the unknown outcome (e.g. the save did land):
        # the state-hash safety net refuses the retry -- not TOKEN_REPLAYED
        with open(self.path, "ab") as handle:
            handle.write(b"\0")
        fake.save_fails = False
        saves = fake.save_count
        with self.assertRaises(Gx3Error) as retry:
            project.save(run_dir=run, token=token)
        self.assert_refusal(retry.exception, run, "TOKEN_STATE_MISMATCH")
        self.assertEqual(fake.save_count, saves, "refused before the host save")
        final = self.token_record(run)
        self.assertIsNone(final["applied_at"])
        self.assertEqual(final["consumed_at"], failed["consumed_at"])
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))


# ---------------------------------------------------------------------------
# 5. run_action: best-effort retry after rejected/outcome_unknown
# ---------------------------------------------------------------------------
class ActionRetryTest(Base):
    def test_build_error_retry_until_applied(self):
        fake = FakeHost(self.text, self.path, build_errors=1)
        gx, project = self.open(fake)
        run = os.path.join(self.dir, "run_build_retry")

        def build(p, _pipe):
            return p._build_raw()

        prev = project.build(dry_run=True, run_dir=run)
        self.assertEqual(prev["outcome"], "preview")
        token = prev["token"]
        with self.assertRaises(Gx3Error) as ctx:
            commit.run_action(project, "build", build, run_dir=run, token=token)
        self.assertEqual(ctx.exception.code, "GX_BUILD_ERRORS")
        failed = self.assert_consumed_not_applied(run)
        self.assertEqual(os.path.basename(ctx.exception.receipt),
                         "rejected_receipt.json")
        self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
        # retry with the same token once the host build is clean
        fake.build_errors = 0
        result = commit.run_action(project, "build", build, run_dir=run, token=token)
        self.assertEqual(result["outcome"], "committed")
        self.assertEqual(result["receipt"], os.path.join(run, "receipt.json"))
        applied = self.token_record(run)
        self.assertEqual(applied["consumed_at"], failed["consumed_at"])
        self.assertIsNotNone(applied["applied_at"])
        with self.assertRaises(Gx3Error) as replay:
            commit.run_action(project, "build", build, run_dir=run, token=token)
        self.assertEqual(replay.exception.code, "TOKEN_REPLAYED")
        self.assert_refusal(replay.exception, run, "TOKEN_REPLAYED")


# ---------------------------------------------------------------------------
# 6. MCP two-step through the real handler + in-process daemon
# ---------------------------------------------------------------------------
def _payload(result):
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return structured
    return json.loads(result["content"][0]["text"])


class _DaemonHarness:
    """Start a real SessionDaemon on loopback and register one test session."""

    def __init__(self, project, path, session_id="s-token-retry"):
        self.project = project
        self.path = os.path.abspath(path)
        self.session_id = session_id
        self.daemon = session.SessionDaemon(idle_timeout=120.0)
        self.row = None
        self._thread = None

    def __enter__(self):
        self._thread = threading.Thread(target=self.daemon.serve,
                                        name="gx3d-retry", daemon=True)
        self._thread.start()
        deadline = time.time() + 10.0
        while time.time() < deadline:
            info = session.read_daemon()
            if info and self.daemon.port and self.daemon.token \
                    and info.get("port") == self.daemon.port:
                break
            time.sleep(0.02)
        else:
            raise RuntimeError("in-process test daemon did not register")
        self.row = {
            "session_id": self.session_id,
            "project": self.project,
            "project_path": self.path,
            "canonical_path": state.canonical_path(self.path),
            "sha256": None,
            "mode": "copy",
            "readonly": False,
            "owner": {},
            "host_pid": None,
            "target": "project",
            "started_at": state.now_iso(),
            "state": "open",
            "target_binding": {"mode": "project",
                               "path": state.canonical_path(self.path),
                               "real_plc": False},
        }
        self.daemon.sessions[self.session_id] = self.row
        return self

    def __exit__(self, *exc):
        self.daemon._running = False
        deadline = time.time() + 10.0
        while time.time() < deadline and self.row.get("inflight"):
            time.sleep(0.01)
        try:
            self.daemon.server.close()
        except Exception:  # noqa: BLE001 - best effort close
            pass
        if self._thread is not None:
            self._thread.join(10.0)
        return False


class McpTokenRetryTest(Base):
    def test_mcp_save_token_retry_after_outcome_unknown(self):
        fake = FakeHost(self.text, self.path, save_fails=True)
        gx = make_gx(fake)
        project = gx.open(self.path)
        with _DaemonHarness(project, self.path) as h:
            preview = mcp_server.call_tool("save", {"session_id": h.session_id})
            self.assertFalse(preview["isError"], _payload(preview))
            data = _payload(preview)["data"]
            self.assertEqual(data["outcome"], "preview")
            self.assertIs(data["preview_required"], True)
            token, run_id, run = data["token"], data["run_id"], data["run_dir"]
            self.assertTrue(token and run_id and os.path.isdir(run))
            # the apply fails on host death -> OUTCOME_UNKNOWN through MCP
            failed = mcp_server.call_tool("save", {
                "session_id": h.session_id, "token": token, "run_dir": run_id})
            self.assertTrue(failed["isError"])
            payload = _payload(failed)
            self.assertEqual(payload["error"]["code"], "OUTCOME_UNKNOWN")
            record = self.token_record(run)
            self.assertIsNotNone(record["consumed_at"])
            self.assertIsNone(record["applied_at"])
            self.assertTrue(os.path.isfile(
                os.path.join(run, "outcome_unknown_receipt.json")))
            self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))
            self.assertEqual(fake.save_count, 1)
            # explicit retry over MCP with the same token succeeds
            fake.save_fails = False
            applied = mcp_server.call_tool("save", {
                "session_id": h.session_id, "token": token, "run_dir": run_id})
            self.assertFalse(applied["isError"], _payload(applied))
            applied_data = _payload(applied)["data"]
            self.assertEqual(applied_data["outcome"], "committed")
            self.assertEqual(applied_data["receipt"],
                             os.path.join(run, "receipt.json"))
            final = self.token_record(run)
            self.assertEqual(final["consumed_at"], record["consumed_at"])
            self.assertIsNotNone(final["applied_at"])
            # and a third call with the same token is TOKEN_REPLAYED over MCP
            replay = mcp_server.call_tool("save", {
                "session_id": h.session_id, "token": token, "run_dir": run_id})
            self.assertTrue(replay["isError"])
            self.assertEqual(_payload(replay)["error"]["code"], "TOKEN_REPLAYED")
            self.assertEqual(fake.save_count, 2)


if __name__ == "__main__":
    unittest.main()
