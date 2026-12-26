"""T19: offline acceptance-gap tests (fake host only; no live GX Works3).

Closes the cheap offline gaps listed by the round-5 acceptance audit
(``docs/experiments/ACCEPTANCE-AUDIT-ROUND5.md`` §4) and the F7 severity-gating
weakness from the t12 code review.  Every test states in its docstring what it
pins, and each one fails if the guarded behaviour regresses.

Coverage map (audit gap -> test):

* G6  no_change path: local diff equal -> no_op, no import/rebuild/save host call.
* G7  idempotent re-apply: identical payload is refused (NO_OP_IMPORT, exit 3,
      no second save) - the design refuses replay instead of silently no-oping.
* G4  host death during import/save -> outcome_unknown, session lock released
      after close, no stale lock/orphan marker left.
* G5  host-level no auto-retry: HOST_TIMEOUT / host death attempts the mutating
      op exactly once and never re-runs it.
* G8  RECEIPT_WRITE_FAILED: receipt write failure after a completed mutation
      carries ``mutation_completed`` + exit 1; CLI envelope keeps the details.
* G9  locked project: file lock -> PROJECT_LOCKED_BY_USER before any host call;
      live session lock holder -> PROJECT_LOCKED before any host call.
* G10 ``--allow-gui-fallback``: a new GUI path is refused without the opt-in
      (GUI_FALLBACK_REQUIRED, exit 2) and the refused path never clicks the GUI
      (counter 0); allowed only with explicit opt-in; simui RUN/STOP/RESET stays
      the allowed path.
* G11 SLMP / set_run_status / real-PLC ops refuse REAL_PLC_DISABLED before any
      host call, GUI click or socket.
* G12 write_devices on a foreign simulator / real target / disallowed device is
      refused before the write (and before the host for the device allowlist).
* G16 exit-code matrix: the EXIT_* constants are the documented set; every
      internal/GX error maps inside it; 255 is reserved for HOST_UNAVAILABLE and
      is never used as a fallback; the CLI returns 0/1/2/3/255 accordingly.
* G17 ``command_names()`` equals the documented docs/COMMANDS.md list exactly.
* G19 ``read-ladder --flat`` output shape (legacy rows on the envelope + one
      instruction per stderr line) and the structured default.
* G20 comments abort: when an import drops an existing device comment the
      readback aborts (exit 3) before save; ``verify_comments`` flags the lost
      entry and the count mismatch.
* G14 ``selftest`` runs offline without a host (envelope shape) and fails with
      exit 1 + SELFTEST_FAILED when the registry check reports a problem.
* F7  rule state/evidence honesty: error-severity rules never claim an
      unverified state; the composite mnemonic rules name SUM/SEL live-verified
      + refs-derived seed; the 0x1AA0 catalog entry is documented; the guard is
      all-lower/all-upper only except SUM/SEL case-insensitive; camelCase bIn
      stays accepted; messages name the offending mnemonic.

No live GX Works3, no real PLC, no network.  Run:
    python -m unittest discover -s tests -t .
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET

try:
    from .helpers import (FIXTURE, ROOT, FakeSimBackend, fixture_text, make_gx,
                          sim_window, st_pou_payload, temp_project, temp_state,
                          write_payload)
    from .fakes.host import FakeHost, merge_export
except ImportError:  # discovery with -s tests
    from helpers import (FIXTURE, ROOT, FakeSimBackend, fixture_text, make_gx,
                         sim_window, st_pou_payload, temp_project, temp_state,
                         write_payload)
    from fakes.host import FakeHost, merge_export

import gxw3ctl.__main__ as cli
from gxw3ctl import (authoring, errors, mnemonics, policy, receipts, registry,
                     session, simui, state, validators)
from gxw3ctl.__main__ import command_names, main
from gxw3ctl.api import GxWorks3
from gxw3ctl.errors import (EXIT_FAILURE, EXIT_HOST_UNREACHABLE, EXIT_OK,
                            EXIT_REFUSED, EXIT_TIMEOUT, EXIT_VERIFY, Gx3Error)
from gxw3ctl.host import HostError
from gxw3ctl.model import comments as comment_model

ENV_KEYS = ("GX3_ATTACH", "GX3_SESSION_PORT", "GX3_SESSION_TOKEN")

# An ST program POU in the exact GX export shape (<ST><html ...>), injected into
# the ladder fixture so write_st() can take the local no_change path offline.
ST_POU = ('<pou name="ProgSt" pouType="program"><interface /><body><ST>'
          '<html xml:space="preserve">X := 1;</html></ST></body></pou>')


def text_with_st_pou():
    text = fixture_text()
    marker = "</pous>"
    end = text.find(marker)
    return text[:end] + ST_POU + text[end:]


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _fun_block(pins=("mean OUT:INT", "F_Add OUT:INT")):
    return ([";*;FUN BLK START", "LD TRUE", "FUNCALL F_Add"] + list(pins)
            + [";*;FUN BLK END", "LD SM400", "OUT M0", "END"])


def _export_with_comments(text, comments):
    payload = comment_model.comments_import_payload(text, comments)
    return merge_export(text, payload.decode("utf-16"))


def _drop_comment_device(text, device):
    """Remove one existing device comment entry from an export (fault injection)."""
    root = ET.fromstring(text.lstrip("\ufeff"))
    for data in root.iter():
        if _local(data.tag) != "data" or not (data.get("name") or "").endswith(
                "projectDeviceCommentLists"):
            continue
        for lst in data.iter():
            if _local(lst.tag) != "deviceCommentList":
                continue
            for dev in list(lst):
                if _local(dev.tag) == "device" and \
                        (dev.get("name") or "").upper() == device.upper():
                    lst.remove(dev)
    return ET.tostring(root, encoding="unicode")


def _load_check_docs():
    path = os.path.join(ROOT, "tools", "check_docs.py")
    spec = importlib.util.spec_from_file_location("gxw3_check_docs_t19", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Base(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(self._cleanup)
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.text = fixture_text()
        for name in ENV_KEYS:
            os.environ.pop(name, None)

    def _cleanup(self):
        shutil.rmtree(self.state_dir, ignore_errors=True)
        for name in ENV_KEYS:
            os.environ.pop(name, None)

    def open(self, fake, **kw):
        gx = make_gx(fake, **kw)
        project = gx.open(self.path)
        return gx, project

    def payload(self, name="FB_New", code="x := 1;", filename="payload.xml"):
        return write_payload(self.dir, st_pou_payload(name=name, code=code),
                             filename)


# ---------------------------------------------------------------------------
# 1. no_change path (G6)
# ---------------------------------------------------------------------------
class NoChangePathTest(Base):
    def test_no_change_local_diff_equal_is_no_op_without_import_or_save(self):
        """Local payload diff equal -> outcome no_op; no import/rebuild/save host
        mutation, no apply token, and the file stays byte-identical."""
        fake = FakeHost(text_with_st_pou(), self.path)
        gx, project = self.open(fake)
        fake.calls.clear()
        before_sha = state.sha256_file(self.path)
        result = project.write_st("ProgSt", "X := 1;")
        self.assertEqual(result["outcome"], "no_op")
        ops = fake.ops()
        self.assertNotIn("import_xml", ops)
        self.assertNotIn("rebuild", ops)
        self.assertNotIn("save", ops)
        self.assertEqual(fake.save_count, 0)
        self.assertEqual(state.sha256_file(self.path), before_sha)
        self.assertIsNone(result.get("token"), "no_op must not issue an apply token")
        receipt = state.read_json(result["receipt"])
        self.assertEqual(receipt["outcome"], "no_op")
        self.assertEqual(os.path.basename(result["receipt"]), "preview_receipt.json")
        self.assertTrue(receipt["payload"]["no_change"])
        self.assertTrue(any(c["name"] == "no_change" and c["ok"]
                            for c in receipt["checks"]))
        self.assertTrue(any(c["name"] == "file_unchanged" and c["ok"]
                            for c in receipt["checks"]))
        self.assertTrue(result["preview"]["no_change"])
        preview_path = os.path.join(os.path.dirname(result["receipt"]),
                                    "preview.json")
        self.assertTrue(state.read_json(preview_path)["no_change"])
        self.assertEqual(receipts.validate_receipt(receipt), [])


# ---------------------------------------------------------------------------
# 2. idempotent re-apply (G7) - honest record of the actual design
# ---------------------------------------------------------------------------
class IdempotentReapplyTest(Base):
    def test_reapplying_same_payload_is_refused_without_second_save(self):
        """Applying an identical payload to an already-applied copy imports and
        rebuilds (no-op content), is refused as NO_OP_IMPORT exit 3, and never
        saves a second time; the file stays byte-identical."""
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        payload = self.payload(name="FB_Twice")
        first = project.apply_xml(payload)
        self.assertEqual(first["outcome"], "committed")
        self.assertEqual(fake.save_count, 1)
        sha_after_first = state.sha256_file(self.path)
        fake.calls.clear()
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(payload)
        exc = ctx.exception
        self.assertEqual(exc.code, "NO_OP_IMPORT")
        self.assertEqual(exc.exit_code, EXIT_VERIFY)
        self.assertEqual(fake.save_count, 1, "re-apply must not save again")
        self.assertEqual(state.sha256_file(self.path), sha_after_first)
        ops = fake.ops()
        self.assertEqual(ops.count("import_xml"), 1)
        self.assertNotIn("save", ops)
        receipt = state.read_json(exc.receipt)
        self.assertEqual(receipt["outcome"], "rejected")
        self.assertIn("NO_OP_IMPORT", receipt.get("recover_note") or "")


# ---------------------------------------------------------------------------
# 3 + 4. host death / timeout and no auto-retry (G4, G5)
# ---------------------------------------------------------------------------
class HostDeathAndNoRetryTest(Base):
    def test_import_host_death_is_outcome_unknown_without_retry(self):
        """A host that dies during import yields OUTCOME_UNKNOWN exit 1, the
        import is attempted exactly once (no silent re-run) and no save runs."""
        class ImportDies(FakeHost):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.import_attempts = 0

            def check(self, op, allow=(), timeout=None, **fields):
                if op == "import_xml":
                    self.import_attempts += 1
                    self.calls.append({"op": op})
                    raise HostError("host exited during import")
                return super().check(op, allow=allow, timeout=timeout, **fields)

        fake = ImportDies(self.text, self.path)
        gx, project = self.open(fake)
        payload = self.payload(name="FB_Death")
        before_sha = state.sha256_file(self.path)
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(payload)
        exc = ctx.exception
        self.assertEqual(exc.code, "OUTCOME_UNKNOWN")
        self.assertEqual(exc.exit_code, EXIT_FAILURE)
        self.assertFalse(exc.retriable)
        self.assertEqual(fake.import_attempts, 1, "no auto-retry after host death")
        self.assertEqual(fake.save_count, 0)
        self.assertNotIn("save", fake.ops())
        self.assertEqual(state.sha256_file(self.path), before_sha)
        receipt = state.read_json(exc.receipt)
        self.assertEqual(receipt["outcome"], "outcome_unknown")

    def test_save_timeout_is_exit_124_without_retry(self):
        """A HOST_TIMEOUT on save is passed through as exit 124, retriable=False,
        with one save attempt and no re-import/re-save."""
        class SaveTimesOut(FakeHost):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.save_attempts = 0

            def check(self, op, allow=(), timeout=None, **fields):
                if op == "save":
                    self.save_attempts += 1
                    self.calls.append({"op": op})
                    raise Gx3Error("HOST_TIMEOUT", "simulated save timeout",
                                   exit_code=EXIT_TIMEOUT)
                return super().check(op, allow=allow, timeout=timeout, **fields)

        fake = SaveTimesOut(self.text, self.path)
        gx, project = self.open(fake)
        payload = self.payload(name="FB_Timeout")
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(payload)
        exc = ctx.exception
        self.assertEqual(exc.code, "HOST_TIMEOUT")
        self.assertEqual(exc.exit_code, EXIT_TIMEOUT)
        self.assertFalse(exc.retriable)
        self.assertEqual(fake.save_attempts, 1, "no auto-retry after timeout")
        self.assertEqual(fake.ops().count("import_xml"), 1)
        receipt = state.read_json(exc.receipt)
        self.assertEqual(receipt["outcome"], "outcome_unknown")

    def test_host_death_in_session_releases_lock_and_leaves_no_orphan(self):
        """Host death during save inside an open session: outcome_unknown, one
        save attempt; the project lock is owned while the session is open and is
        removed on close with no stale lock / registry orphan left behind."""
        fake = FakeHost(self.text, self.path, save_fails=True)
        daemon = session.SessionDaemon()
        daemon.gx = make_gx(fake)
        pub = daemon.open_session(self.path)
        sid = pub["session_id"]
        lock = session._lock_path(self.path)
        self.assertTrue(os.path.isfile(lock))
        payload = self.payload(name="FB_Lock")
        before_sha = state.sha256_file(self.path)
        with self.assertRaises(Gx3Error) as ctx:
            daemon._handle_call({"session_id": sid, "method": "apply_xml",
                                 "kwargs": {"path": payload}})
        exc = ctx.exception
        self.assertEqual(exc.code, "OUTCOME_UNKNOWN")
        self.assertEqual(exc.exit_code, EXIT_FAILURE)
        self.assertEqual(fake.save_count, 1, "one save attempt only")
        self.assertEqual(state.sha256_file(self.path), before_sha)
        self.assertEqual(daemon.sessions[sid]["state"], "unknown")
        self.assertTrue(os.path.isfile(lock),
                        "the session still owns the lock while it is open")
        closed = daemon.close_session(sid)
        self.assertEqual(closed["closed"], [sid])
        self.assertEqual(daemon.sessions, {})
        self.assertFalse(os.path.exists(lock), "lock must be released on close")
        self.assertEqual(session.cleanup_stale_locks(), [])
        self.assertEqual(os.listdir(session.locks_dir()), [])
        self.assertFalse(state.is_file_locked(self.path))
        self.assertIn("close", fake.ops())
        self.assertIsNone(fake.pid, "fake host owns no process")
        self.assertFalse([n for n in os.listdir(self.state_dir)
                          if n.endswith(".lock")])


# ---------------------------------------------------------------------------
# 5. RECEIPT_WRITE_FAILED (G8)
# ---------------------------------------------------------------------------
class ReceiptWriteFailureTest(Base):
    def test_receipt_write_failure_after_commit_reports_mutation_completed(self):
        """A receipt write failure after the save completed raises
        RECEIPT_WRITE_FAILED (exit 1) with details.mutation_completed True,
        the committed outcome and the receipt object still attached."""
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        before_sha = state.sha256_file(self.path)
        original = state.write_json

        def failing_write(path, value, **kwargs):
            if os.path.basename(path) == "receipt.json":
                raise OSError("simulated disk full")
            return original(path, value, **kwargs)

        state.write_json = failing_write
        try:
            with self.assertRaises(Gx3Error) as ctx:
                project.add_st_pou(
                    "FB_ReceiptFail", "LampOut := LampIn;",
                    local_labels=[
                        {"name": "LampIn", "data_type": "BOOL",
                         "class": "VAR_INPUT"},
                        {"name": "LampOut", "data_type": "BOOL",
                         "class": "VAR_OUTPUT"}])
        finally:
            state.write_json = original
        exc = ctx.exception
        self.assertEqual(exc.code, "RECEIPT_WRITE_FAILED")
        self.assertEqual(exc.exit_code, EXIT_FAILURE)
        self.assertTrue(exc.details["mutation_completed"])
        self.assertEqual(exc.details["outcome"], "committed")
        self.assertTrue(exc.details["run_id"])
        self.assertEqual(fake.save_count, 1, "the mutation had already completed")
        self.assertNotEqual(state.sha256_file(self.path), before_sha)
        self.assertIsInstance(exc.receipt, dict)
        self.assertEqual(exc.receipt["outcome"], "committed")
        self.assertEqual(receipts.validate_receipt(exc.receipt), [])

    def test_write_receipt_wraps_unwritable_run_dir(self):
        """receipts.write_receipt turns an OS write error into
        RECEIPT_WRITE_FAILED carrying mutation_completed for a committed outcome."""
        blocker = os.path.join(self.dir, "not-a-directory")
        with open(blocker, "w", encoding="utf-8") as handle:
            handle.write("x")
        receipt = receipts.new_receipt(
            run_id="r1", op="apply_xml", level="C1",
            target={"project_path": "x", "canonical_path": "x", "mode": "copy",
                    "kind": "project"},
            before={}, after={}, payload={},
            checks=[receipts.make_check("x", 0, 0)],
            validations=receipts.summarize_validations(None), diff_summary={},
            steps=[{"name": "preflight"}], outcome="committed",
            leave_state={"modified": False, "compiled": True})
        with self.assertRaises(Gx3Error) as ctx:
            receipts.write_receipt(blocker, receipt)
        exc = ctx.exception
        self.assertEqual(exc.code, "RECEIPT_WRITE_FAILED")
        self.assertEqual(exc.exit_code, EXIT_FAILURE)
        self.assertTrue(exc.details["mutation_completed"])
        self.assertEqual(exc.details["outcome"], "committed")

    def test_cli_envelope_keeps_mutation_completed_and_exit_1(self):
        """main() renders a RECEIPT_WRITE_FAILED error as a single JSON envelope
        whose data carries mutation_completed, and returns exit code 1."""
        import gxw3ctl.fingerprint as fp_mod
        original = fp_mod.fingerprint

        def boom(_path):
            raise Gx3Error("RECEIPT_WRITE_FAILED",
                           details={"mutation_completed": True,
                                    "outcome": "committed", "run_id": "r1"})

        fp_mod.fingerprint = boom
        try:
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = main(["fingerprint", self.path])
        finally:
            fp_mod.fingerprint = original
        self.assertEqual(code, EXIT_FAILURE)
        lines = buffer.getvalue().strip().splitlines()
        self.assertEqual(len(lines), 1)
        env = json.loads(lines[0])
        self.assertFalse(env["ok"])
        self.assertEqual(env["command"], "fingerprint")
        self.assertEqual(env["error"]["code"], "RECEIPT_WRITE_FAILED")
        self.assertTrue(env["data"]["mutation_completed"])
        self.assertEqual(env["data"]["outcome"], "committed")


# ---------------------------------------------------------------------------
# 6. locked project path (G9)
# ---------------------------------------------------------------------------
class LockedProjectTest(Base):
    def test_locked_file_open_refused_before_any_host_call(self):
        """A project file held with deny-write semantics refuses open with
        PROJECT_LOCKED_BY_USER (exit 2) before the host is asked to open it."""
        fake = FakeHost(self.text, self.path)
        gx = make_gx(fake)
        original = state.is_file_locked
        state.is_file_locked = lambda _path: True
        try:
            with self.assertRaises(Gx3Error) as ctx:
                gx.open(self.path)
        finally:
            state.is_file_locked = original
        exc = ctx.exception
        self.assertEqual(exc.code, "PROJECT_LOCKED_BY_USER")
        self.assertEqual(exc.exit_code, EXIT_REFUSED)
        self.assertEqual(fake.calls, [])

    def test_live_session_lock_holder_refuses_open_before_host_call(self):
        """A lock file held by another live process refuses the session open with
        PROJECT_LOCKED (exit 2) before any host call and without overwriting the
        holder's lock."""
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (child.kill(), child.wait()))
        lock = session._lock_path(self.path)
        state.write_json(lock, {"pid": child.pid, "session_id": "s-other",
                                "path": state.canonical_path(self.path),
                                "ts": state.now_iso()})

        def _remove_lock():
            if os.path.exists(lock):
                os.remove(lock)

        self.addCleanup(_remove_lock)
        fake = FakeHost(self.text, self.path)
        daemon = session.SessionDaemon()
        daemon.gx = make_gx(fake)
        with self.assertRaises(Gx3Error) as ctx:
            daemon.open_session(self.path)
        exc = ctx.exception
        self.assertEqual(exc.code, "PROJECT_LOCKED")
        self.assertEqual(exc.exit_code, EXIT_REFUSED)
        self.assertEqual(daemon.sessions, {})
        self.assertEqual(fake.calls, [])
        self.assertEqual(state.read_json(lock)["pid"], child.pid)


# ---------------------------------------------------------------------------
# 7. --allow-gui-fallback opt-in (G10)
# ---------------------------------------------------------------------------
class GuiFallbackOptInTest(Base):
    def setUp(self):
        super().setUp()
        self.previous_backend = simui.set_backend(None)
        self.addCleanup(lambda: simui.set_backend(self.previous_backend))

    def test_new_gui_op_refused_without_flag_before_any_click(self):
        """A new GUI path is refused with GUI_FALLBACK_REQUIRED (exit 2) without
        the opt-in; the refused path performs no GUI click and is audited."""
        backend = FakeSimBackend(sim_window())
        simui.set_backend(backend)
        with self.assertRaises(Gx3Error) as ctx:
            policy.assert_allowed("gui_fallback",
                                  {"owner": True, "sim_state": "owned"})
        exc = ctx.exception
        self.assertEqual(exc.code, "GUI_FALLBACK_REQUIRED")
        self.assertEqual(exc.exit_code, EXIT_REFUSED)
        self.assertEqual(backend.clicks, [])
        audit = state.read_audit(50)
        self.assertTrue(any(a["op"] == "gui_fallback"
                            and a["decision"] == "refused"
                            and a["reason"] == "GUI_FALLBACK_REQUIRED"
                            for a in audit))

    def test_new_gui_op_allowed_once_opted_in(self):
        """The same new GUI path is allowed with an explicit opt-in (keyword or
        context), recorded as allowed, and still performs no click by itself."""
        backend = FakeSimBackend(sim_window())
        simui.set_backend(backend)
        row = policy.assert_allowed("gui_fallback",
                                    {"owner": True, "sim_state": "owned"},
                                    allow_gui_fallback=True)
        self.assertEqual(row.level, "C5")
        self.assertTrue(row.gui)
        policy.assert_allowed("gui_fallback",
                              {"owner": True, "sim_state": "owned",
                               "allow_gui_fallback": True})
        audit = state.read_audit(50)
        self.assertTrue(any(a["op"] == "gui_fallback"
                            and a["decision"] == "allowed" for a in audit))
        self.assertEqual(backend.clicks, [])

    def test_gxworks3_allow_gui_fallback_flag_reaches_the_policy_context(self):
        """GxWorks3(allow_gui_fallback=False) keeps the ctx flag False and the
        new GUI op refused; allow_gui_fallback=True puts True in the ctx and the
        op passes - the flag is the opt-in, not an implicit default."""
        fake = FakeHost(self.text, self.path)
        gx_off = GxWorks3(host=fake, allow_gui_fallback=False)
        project_off = gx_off.open(self.path)
        project_off._sim_owner = True
        ctx_off = project_off._security_context(need_sim=True)
        self.assertIs(ctx_off["allow_gui_fallback"], False)
        with self.assertRaises(Gx3Error) as ctx:
            policy.assert_allowed("gui_fallback", ctx_off)
        self.assertEqual(ctx.exception.code, "GUI_FALLBACK_REQUIRED")
        gx_on = GxWorks3(host=fake, allow_gui_fallback=True)
        project_on = gx_on.open(self.path)
        project_on._sim_owner = True
        ctx_on = project_on._security_context(need_sim=True)
        self.assertIs(ctx_on["allow_gui_fallback"], True)
        policy.assert_allowed("gui_fallback", ctx_on)

    def test_established_simui_path_needs_no_flag_but_a_new_path_does(self):
        """simui RUN/STOP/RESET is the established allowed C5 path (no flag);
        the same op marked as a new GUI path requires the opt-in."""
        row = policy.assert_allowed("plc_run",
                                    {"owner": True, "sim_state": "owned"})
        self.assertEqual(row.level, "C5")
        self.assertTrue(row.gui)
        for op in ("plc_run", "plc_stop", "plc_reset", "simui_click"):
            with self.assertRaises(Gx3Error) as ctx:
                policy.assert_allowed(op, {"owner": True, "sim_state": "owned",
                                           "gui_fallback": True})
            self.assertEqual(ctx.exception.code, "GUI_FALLBACK_REQUIRED", op)
        self.assertEqual(policy.classify("gui_fallback").level, "C5")

    def test_refused_plc_button_never_clicks_the_gui(self):
        """A PLC RUN/STOP/RESET refusal (foreign / not running simulator) raises
        before any simulator window click; the GUI counter stays 0."""
        backend = FakeSimBackend(sim_window())
        simui.set_backend(backend)
        for kwargs, expected in (({"start_simulating": True}, "SIMULATOR_FOREIGN"),
                                 ({}, "SIMULATOR_NOT_RUNNING")):
            fake = FakeHost(self.text, self.path, **kwargs)
            gx, project = self.open(fake)
            with self.assertRaises(Gx3Error) as ctx:
                project.plc_run()
            self.assertEqual(ctx.exception.code, expected, kwargs)
            self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
            self.assertEqual(backend.clicks, [], kwargs)


# ---------------------------------------------------------------------------
# 8. SLMP / set_run_status / real-PLC ops (G11)
# ---------------------------------------------------------------------------
class RealPlcAndSlmpRefusalTest(Base):
    def test_every_c4_policy_op_refuses_real_plc_disabled(self):
        """Every C4 op in the policy table (incl. SLMP and set_run_status) raises
        REAL_PLC_DISABLED exit 2 even with an owned simulator context."""
        for op in sorted(policy.C4_OPS):
            self.assertEqual(policy.classify(op).level, "C4", op)
            with self.assertRaises(Gx3Error) as ctx:
                policy.assert_allowed(op, {"target": "real", "owner": True,
                                           "sim_state": "owned",
                                           "consent": True})
            self.assertEqual(ctx.exception.code, "REAL_PLC_DISABLED", op)
            self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED, op)
        for required in ("slmp_remote", "slmp_read", "slmp_write",
                         "set_run_status", "set_status_mode", "upload_project",
                         "online_open", "online_close", "logon",
                         "real_download", "real_upload"):
            self.assertIn(required, policy.C4_OPS)

    def test_project_c4_ops_refused_before_any_host_call(self):
        """upload_project / set_run_status / set_status_mode / online_open /
        online_close / logon refuse before a single host call (call log empty)."""
        fake = FakeHost(self.text, self.path)
        gx, project = self.open(fake)
        fake.calls.clear()
        for name, call in (
                ("upload_project", lambda: project.upload_project()),
                ("set_run_status", lambda: project.set_run_status()),
                ("set_status_mode", lambda: project.set_status_mode(1)),
                ("online_open", lambda: project.online_open()),
                ("online_close", lambda: project.online_close()),
                ("logon", lambda: project.logon())):
            with self.assertRaises(Gx3Error) as ctx:
                call()
            self.assertEqual(ctx.exception.code, "REAL_PLC_DISABLED", name)
            self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED, name)
            self.assertEqual(fake.calls, [], name)
        audit = state.read_audit(50)
        self.assertTrue(any(a["op"] == "set_run_status"
                            and a["decision"] == "disabled"
                            and a["reason"] == "REAL_PLC_DISABLED"
                            for a in audit))

    def test_slmp_remote_refused_before_gui_click_or_socket(self):
        """`remote --slmp` is refused REAL_PLC_DISABLED at policy stage (exit 2)
        before any simulator click; hardware/SLMP endpoint is never contacted."""
        backend = FakeSimBackend(sim_window())
        simui.set_backend(backend)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = main(["remote", "run", "--slmp", "127.0.0.1:5511"])
        self.assertEqual(code, EXIT_REFUSED)
        lines = buffer.getvalue().strip().splitlines()
        self.assertEqual(len(lines), 1)
        env = json.loads(lines[0])
        self.assertFalse(env["ok"])
        self.assertEqual(env["command"], "remote")
        self.assertEqual(env["error"]["code"], "REAL_PLC_DISABLED")
        self.assertEqual(env["error"]["stage"], "policy")
        self.assertEqual(backend.clicks, [])


# ---------------------------------------------------------------------------
# 9. write_devices target refusal (G12)
# ---------------------------------------------------------------------------
class WriteDevicesTargetRefusalTest(Base):
    def test_write_devices_refused_on_foreign_simulator(self):
        """write_devices on a simulator not owned by this invocation raises
        SIMULATOR_FOREIGN (exit 2) and never sends the write."""
        fake = FakeHost(self.text, self.path, start_simulating=True)
        gx, project = self.open(fake)
        fake.calls.clear()
        with self.assertRaises(Gx3Error) as ctx:
            project.write_devices(bits={"M0": 1})
        exc = ctx.exception
        self.assertEqual(exc.code, "SIMULATOR_FOREIGN")
        self.assertEqual(exc.exit_code, EXIT_REFUSED)
        self.assertNotIn("write_devices", fake.ops())
        self.assertNotIn("read_devices_run", fake.ops())
        self.assertEqual(fake.written_values, {})

    def test_write_devices_refused_when_only_a_real_target_is_possible(self):
        """write_devices with no running simulator is refused REAL_PLC_DISABLED
        (exit 2); the write is never sent."""
        fake = FakeHost(self.text, self.path, simulate=False)
        gx, project = self.open(fake)
        fake.calls.clear()
        with self.assertRaises(Gx3Error) as ctx:
            project.write_devices(words={"D100": 7})
        exc = ctx.exception
        self.assertEqual(exc.code, "REAL_PLC_DISABLED")
        self.assertEqual(exc.exit_code, EXIT_REFUSED)
        self.assertNotIn("write_devices", fake.ops())
        self.assertEqual(fake.written_values, {})

    def test_write_devices_device_allowlist_refused_before_host(self):
        """A disallowed device (Z0/foreign family) refuses DEVICE_NOT_ALLOWED
        exit 2 before any host call, even on an owned simulator."""
        fake = FakeHost(self.text, self.path, simulate=True)
        gx, project = self.open(fake)
        project._sim_owner = True
        fake.calls.clear()
        with self.assertRaises(Gx3Error) as ctx:
            project.write_devices(words={"Z0": 1})
        exc = ctx.exception
        self.assertEqual(exc.code, "DEVICE_NOT_ALLOWED")
        self.assertEqual(exc.exit_code, EXIT_REFUSED)
        self.assertEqual(fake.calls, [])
        self.assertEqual(fake.written_values, {})


# ---------------------------------------------------------------------------
# 10. exit-code matrix (G16)
# ---------------------------------------------------------------------------
class ExitCodeMatrixTest(Base):
    def test_exit_constants_are_the_documented_set(self):
        """The EXIT_* constants are exactly the proposal §4.2I set
        0/1/2/3/124/255 with no duplicate or undocumented code."""
        self.assertEqual(errors.EXIT_OK, 0)
        self.assertEqual(errors.EXIT_FAILURE, 1)
        self.assertEqual(errors.EXIT_REFUSED, 2)
        self.assertEqual(errors.EXIT_VERIFY, 3)
        self.assertEqual(errors.EXIT_TIMEOUT, 124)
        self.assertEqual(errors.EXIT_HOST_UNREACHABLE, 255)
        constants = {name: value for name, value in vars(errors).items()
                     if name.startswith("EXIT_")}
        self.assertEqual(constants, {
            "EXIT_OK": 0, "EXIT_FAILURE": 1, "EXIT_REFUSED": 2,
            "EXIT_VERIFY": 3, "EXIT_TIMEOUT": 124,
            "EXIT_HOST_UNREACHABLE": 255})
        self.assertEqual(len(set(constants.values())), len(constants))

    def test_internal_error_matrix_stays_inside_the_documented_codes(self):
        """Every internal error code maps to a documented exit code; 255 is only
        HOST_UNAVAILABLE and 124 only HOST_TIMEOUT (never a generic fallback)."""
        documented = {0, 1, 2, 3, 124, 255}
        for code, info in errors.INTERNAL.items():
            exit_code = info[0]
            self.assertIn(exit_code, documented, code)
            if exit_code == EXIT_HOST_UNREACHABLE:
                self.assertEqual(code, "HOST_UNAVAILABLE")
            if exit_code == EXIT_TIMEOUT:
                self.assertEqual(code, "HOST_TIMEOUT")
            self.assertEqual(Gx3Error(code).exit_code, exit_code, code)
        self.assertEqual(Gx3Error("REAL_PLC_DISABLED").exit_code, EXIT_REFUSED)
        self.assertEqual(Gx3Error("RECEIPT_WRITE_FAILED").exit_code, EXIT_FAILURE)
        self.assertEqual(Gx3Error("OUTCOME_UNKNOWN").exit_code, EXIT_FAILURE)
        self.assertEqual(Gx3Error("COLD_REOPEN_FAILED").exit_code, EXIT_VERIFY)
        self.assertEqual(Gx3Error("HOST_TIMEOUT").exit_code, EXIT_TIMEOUT)
        self.assertEqual(Gx3Error("HOST_UNAVAILABLE").exit_code,
                         EXIT_HOST_UNREACHABLE)

    def test_gx_catalog_and_unknown_errors_never_use_255_or_124(self):
        """Every mapped GX code yields exit 1/2/3 (never 124/255); an unknown GX
        code or unknown internal code falls back to 1, not 255."""
        documented = {0, 1, 2, 3, 124, 255}
        for (prefix, rc) in errors.GX_CATALOG:
            for op in ("import", "rebuild", "download", "read", "build",
                       "export", prefix):
                err = errors.error_for_gx(op, rc, 0, {})
                self.assertIn(err.exit_code, documented,
                              "%s %s" % (prefix, hex(rc)))
                self.assertNotIn(err.exit_code,
                                 (EXIT_TIMEOUT, EXIT_HOST_UNREACHABLE),
                                 "%s %s" % (prefix, hex(rc)))
        unknown = errors.error_for_gx("import", 0xDEADBEEF, 0, {})
        self.assertEqual(unknown.code, "UNKNOWN_GX_CODE")
        self.assertEqual(unknown.exit_code, EXIT_FAILURE)
        self.assertEqual(Gx3Error("NOT_IN_THE_CATALOG").exit_code, EXIT_FAILURE)
        self.assertEqual(errors.exit_code_for(RuntimeError("boom")), EXIT_FAILURE)

    def test_cli_returns_255_only_for_host_unreachable(self):
        """The CLI returns 255 only for HOST_UNAVAILABLE (no session daemon);
        ordinary refusals/invalid input return 2 and verification failures 3."""
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = main(["session", "list"])
        self.assertEqual(code, EXIT_HOST_UNREACHABLE)
        env = json.loads(buffer.getvalue())
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "HOST_UNAVAILABLE")
        self.assertEqual(env["command"], "session")

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = main(["validate", "--xml", os.path.join(self.dir, "missing.xml"),
                         "--json"])
        self.assertEqual(code, EXIT_REFUSED)
        self.assertEqual(json.loads(buffer.getvalue())["error"]["code"],
                         "INVALID_INPUT")

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = main(["validate", "--xml", FIXTURE, "--json"])
        self.assertEqual(code, EXIT_OK)

        import gxw3ctl.fingerprint as fp_mod
        original = fp_mod.fingerprint

        def _raise(code):
            def _boom(_path):
                raise Gx3Error(code)
            return _boom

        try:
            for code_name, expected in (("COLD_REOPEN_FAILED", EXIT_VERIFY),
                                        ("SELFTEST_FAILED", EXIT_FAILURE)):
                fp_mod.fingerprint = _raise(code_name)
                buffer = io.StringIO()
                with contextlib.redirect_stdout(buffer):
                    rc = main(["fingerprint", self.path])
                self.assertEqual(rc, expected, code_name)
                env = json.loads(buffer.getvalue())
                self.assertEqual(env["error"]["code"], code_name)
        finally:
            fp_mod.fingerprint = original


# ---------------------------------------------------------------------------
# 11. command parity (G17)
# ---------------------------------------------------------------------------
class CommandParityTest(unittest.TestCase):
    def test_command_names_match_commands_doc_exactly(self):
        """__main__.command_names() is exactly the set of commands documented in
        docs/COMMANDS.md (no duplicates, no missing, no extra); the check_docs
        parser treats dropping or inventing a command as drift."""
        module = _load_check_docs()
        doc = open(os.path.join(ROOT, "docs", "COMMANDS.md"),
                   encoding="utf-8").read()
        documented = module.COMMAND_RE.findall(doc)
        names = command_names()
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(len(documented), len(set(documented)))
        self.assertEqual(sorted(set(documented)), sorted(set(names)))
        self.assertEqual(len(documented), len(names))
        self.assertIsNone(module.commands_problem(doc, names))
        first = sorted(set(documented))[0]
        mutated = doc.replace("- `%s`" % first, "- `%s-renamed`" % first, 1)
        self.assertIsNotNone(module.commands_problem(mutated, names))
        invented = doc + "\n- `not-a-real-command` - invented\n"
        self.assertIsNotNone(module.commands_problem(invented, names))


# ---------------------------------------------------------------------------
# 12. read-ladder --flat output shape (G19)
# ---------------------------------------------------------------------------
LADDER_LINES = ["LD X0", "OUT M0", "END"]


class ReadLadderFlatTest(Base):
    def _ladder_text(self):
        return authoring.set_ladder(self.text, "ProgPou", LADDER_LINES)

    def _run_cli(self, argv, text):
        original = cli.GxWorks3
        cli.GxWorks3 = lambda *args, **kwargs: make_gx(FakeHost(text, self.path))
        stdout, stderr = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout), \
                    contextlib.redirect_stderr(stderr):
                code = main(argv)
        finally:
            cli.GxWorks3 = original
        return code, stdout.getvalue(), stderr.getvalue()

    def test_read_ladder_flat_cli_output_shape(self):
        """`read-ladder --flat` prints exactly one JSON envelope whose data is
        {pou, rows (list of {step, content}), flat: true} and writes one
        instruction content per stderr line in the legacy flat format."""
        text = self._ladder_text()
        code, out, err = self._run_cli(
            ["read-ladder", self.path, "ProgPou", "--flat"], text)
        self.assertEqual(code, EXIT_OK)
        lines = out.strip().splitlines()
        self.assertEqual(len(lines), 1, "stdout must be a single JSON envelope")
        env = json.loads(lines[0])
        self.assertEqual(env["command"], "read-ladder")
        self.assertTrue(env["ok"])
        self.assertIsNone(env["error"])
        data = env["data"]
        self.assertIs(data["flat"], True)
        self.assertEqual(data["pou"], "ProgPou")
        self.assertEqual([row["content"] for row in data["rows"]], LADDER_LINES)
        self.assertTrue(all("step" in row for row in data["rows"]))
        self.assertEqual(err.splitlines(), LADDER_LINES)

    def test_read_ladder_default_is_the_structured_document(self):
        """Without --flat the envelope carries the structured ladder document
        (flat: false, kind, rungs, statements) and stderr shows indented rows."""
        text = self._ladder_text()
        code, out, err = self._run_cli(
            ["read-ladder", self.path, "ProgPou"], text)
        self.assertEqual(code, EXIT_OK)
        env = json.loads(out.strip())
        data = env["data"]
        self.assertIs(data["flat"], False)
        self.assertEqual(data["pou"], "ProgPou")
        self.assertEqual(data["kind"], "program")
        self.assertEqual(data["rungs"], 1)
        self.assertEqual(data["comments"], 0)
        self.assertEqual(data["statements"],
                         [{"type": "rung", "instructions": LADDER_LINES}])
        self.assertEqual(err.splitlines(),
                         ["    " + line for line in LADDER_LINES])
        parsed = cli.build_parser().parse_args(
            ["read-ladder", self.path, "ProgPou", "--flat"])
        self.assertTrue(parsed.flat)


# ---------------------------------------------------------------------------
# 13. comments abort when an entry is lost / count mismatch (G20)
# ---------------------------------------------------------------------------
class CommentsAbortTest(Base):
    def test_verify_comments_flags_lost_entry_and_count_mismatch(self):
        """verify_comments reports the lost existing entry (with its device
        name) and the count shortfall whenever the after export has fewer
        entries than the merge expected."""
        text = _export_with_comments(self.text, {"D100": {"7": "KEEP"},
                                                 "D200": {"7": "KEEP2"}})
        merged = comment_model.merge_comments(text, {"D300": "NEW"})
        self.assertEqual(merged["count_before"], 2)
        self.assertEqual(merged["count_after"], 3)
        missing_one = _export_with_comments(text, {"D100": {"7": "KEEP"},
                                                   "D300": {"7": "NEW"}})
        checks = comment_model.verify_comments(text, missing_one, merged)
        by_name = {row["name"]: row for row in checks}
        self.assertEqual(set(by_name), {"comments_readback",
                                        "comments_no_entry_lost",
                                        "comments_count"})
        self.assertFalse(by_name["comments_readback"]["ok"])
        self.assertFalse(by_name["comments_no_entry_lost"]["ok"])
        self.assertEqual(by_name["comments_no_entry_lost"]["got"], ["D200"])
        self.assertFalse(by_name["comments_count"]["ok"])
        self.assertEqual(by_name["comments_count"]["want"], 3)
        self.assertEqual(by_name["comments_count"]["got"], 2)

    def test_apply_comments_aborts_without_save_when_an_entry_is_lost(self):
        """When the import drops an existing device comment (count < expected),
        apply_comments aborts with a verification failure (exit 3) before save:
        the file sha is unchanged, the receipt is rejected, and the failed
        readback checks record the lost entry and the count mismatch."""
        fake0 = FakeHost(self.text, self.path)
        gx0, project0 = self.open(fake0)
        first = project0.apply_comments({"D100": "KEEP"})
        self.assertEqual(first["outcome"], "committed")
        self.assertEqual(first["comments"]["count_after"], 1)
        text = fake0.export_text
        fake = FakeHost(
            text, self.path,
            import_transform=lambda old, new: _drop_comment_device(
                merge_export(old, new), "D100"))
        gx, project = self.open(fake)
        before_sha = state.sha256_file(self.path)
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_comments({"D200": "NEW"})
        exc = ctx.exception
        self.assertEqual(exc.exit_code, EXIT_VERIFY)
        self.assertEqual(exc.code, "COMMENT_COUNT_UNCHANGED")
        self.assertEqual(fake.save_count, 0)
        self.assertNotIn("save", fake.ops())
        self.assertEqual(state.sha256_file(self.path), before_sha)
        self.assertEqual(exc.details["check"]["name"], "comments_readback")
        receipt = state.read_json(exc.receipt)
        self.assertEqual(receipt["outcome"], "rejected")
        failed = {c["name"] for c in receipt["checks"] if not c["ok"]}
        self.assertIn("comments_no_entry_lost", failed)
        self.assertIn("comments_count", failed)
        lost = next(c for c in receipt["checks"]
                    if c["name"] == "comments_no_entry_lost")
        self.assertEqual(lost["got"], ["D100"])


# ---------------------------------------------------------------------------
# 14. selftest offline (G14)
# ---------------------------------------------------------------------------
class SelftestOfflineTest(Base):
    def test_selftest_runs_offline_without_a_host(self):
        """`selftest` is registry-only: no host is constructed, the envelope is
        ok with registry_problems [], unique ids and non-empty operation checks."""
        original = cli.GxWorks3

        def _no_host(*_args, **_kwargs):
            raise AssertionError("selftest must not construct a GxWorks3/host")

        cli.GxWorks3 = _no_host
        try:
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = main(["selftest"])
        finally:
            cli.GxWorks3 = original
        self.assertEqual(code, EXIT_OK)
        lines = buffer.getvalue().strip().splitlines()
        self.assertEqual(len(lines), 1)
        env = json.loads(lines[0])
        self.assertEqual(set(env), {"ok", "command", "data", "checks",
                                    "warnings", "steps", "receipt", "error"})
        self.assertTrue(env["ok"])
        self.assertEqual(env["command"], "selftest")
        self.assertIsNone(env["error"])
        data = env["data"]
        self.assertEqual(data["registry_problems"], [])
        self.assertTrue(data["ids_unique"])
        self.assertTrue(data["operation_checks_non_empty"])
        self.assertGreaterEqual(data["operations"], 40)
        self.assertGreaterEqual(data["all"], data["operations"])
        self.assertEqual(len(registry.list_capabilities()), data["all"])
        self.assertTrue(all(c.get("checks") for c in registry.operations()))

    def test_selftest_failure_envelope_exits_1(self):
        """A failing registry check makes selftest return exit 1 with
        ok=false, error.code SELFTEST_FAILED (stage registry) and the problems
        in data.registry_problems."""
        original = registry.check_registry
        registry.check_registry = lambda *_args, **_kwargs: ["registry problem: x"]
        try:
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = main(["selftest"])
        finally:
            registry.check_registry = original
        self.assertEqual(code, EXIT_FAILURE)
        env = json.loads(buffer.getvalue().strip())
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "SELFTEST_FAILED")
        self.assertEqual(env["error"]["stage"], "registry")
        self.assertEqual(env["data"]["registry_problems"],
                         ["registry problem: x"])


# ---------------------------------------------------------------------------
# F7: rule state/evidence honesty and the 0x1AA0 catalog entry
# ---------------------------------------------------------------------------
class RuleEvidenceHonestyTest(unittest.TestCase):
    """F7 (t12 review): error-severity rules must carry honest state/evidence.

    The old severity-gating test only looked at ``state == "unverified"``, so
    composite states ("verified ...; seed ...") could hide a seed/author-reported
    rule behind an error severity.  These tests pin the state strings, the
    evidence anchors and the emitted findings' evidence_state.
    """

    def test_error_rules_never_claim_an_unverified_state(self):
        """Every rule state starts with an evidence level; error-severity rules
        never contain 'unverified' (a composite seed state must say 'seed')."""
        for code, rule in validators.RULES.items():
            state = rule["state"]
            self.assertTrue(state.startswith(("verified", "seed", "unverified")),
                            "%s state=%r" % (code, state))
            if rule["severity"] == "error":
                self.assertNotIn("unverified", state,
                                 "%s is an error rule with unverified evidence" % code)
                self.assertNotEqual(state.split(" ", 1)[0], "unverified", code)
            if state.startswith("unverified"):
                self.assertEqual(rule["severity"], "warning",
                                 "%s unverified must stay warning" % code)
        for code in ("reserved_word", "fb_call_pin_mnemonic"):
            state = validators.RULES[code]["state"]
            self.assertIn("seed", state, code)
            self.assertIn("SUM/SEL", state, code)
            self.assertEqual(validators.RULES[code]["severity"], "error", code)

    def test_seed_based_error_rules_cite_their_evidence(self):
        """Every error rule whose state includes a seed component names its
        evidence in ``source`` (author-reported, export shape, E2/E2b, U-19
        live, syntax pre-check) instead of claiming 1.130 verification."""
        anchors = ("author-reported", "shape", "live", "E2", "U-19",
                   "syntax pre-check")
        seed_errors = []
        for code, rule in validators.RULES.items():
            if rule["severity"] != "error" or "seed" not in rule["state"]:
                continue
            seed_errors.append(code)
            self.assertTrue(rule["source"].strip(), code)
            self.assertTrue(any(anchor in rule["source"] for anchor in anchors),
                            "%s seed error rule must name its evidence: %r"
                            % (code, rule["source"]))
        self.assertGreaterEqual(len(seed_errors), 5)
        for required in ("reserved_word", "fb_call_pin_mnemonic",
                         "fb_block_marker_mismatch", "fb_call_header",
                         "fb_call_pin_row", "retain_not_latched",
                         "fb_array_timer"):
            self.assertIn(required, seed_errors)

    def test_emitted_mnemonic_findings_carry_the_composite_state(self):
        """Findings from the mnemonic guard are error severity and carry the
        rule's composite state string (never a bare 'verified') - both the
        export label path and the instruction-list pin path."""
        rule_state = validators.RULES["reserved_word"]["state"]
        self.assertIn("other instruction mnemonics", rule_state)
        pou = ('<pou name="mean" pouType="program"><interface /><body><ST>'
               '<html xmlns="http://www.w3.org/1999/xhtml">x := 1;</html>'
               '</ST></body></pou>')
        xml = ('<project xmlns="http://www.plcopen.org/xml/tc6_0201"><types>'
               '<dataTypes /><pous>%s</pous></types><instances><configurations>'
               '<configuration name=""><resource name="MAIN" />'
               '</configuration></configurations></instances></project>' % pou)
        report = validators.validate_export(xml)
        row = next(f for f in report["findings"] if f["code"] == "reserved_word")
        self.assertEqual(row["severity"], "error")
        self.assertEqual(row["evidence_state"], rule_state)
        self.assertIn("'mean'", row["message"])
        self.assertFalse(report["ok"])

        pin_state = validators.RULES["fb_call_pin_mnemonic"]["state"]
        findings = validators.validate_instructions(
            _fun_block(pins=("mean OUT:INT", "F_Add OUT:INT")),
            kind="program")
        pin = next(f for f in findings if f["code"] == "fb_call_pin_mnemonic")
        self.assertEqual(pin["severity"], "error")
        self.assertEqual(pin["object"], "mean")
        self.assertEqual(pin["evidence_state"], pin_state)
        self.assertIn("'mean'", pin["message"])
        self.assertIn("0x1AA0", pin["message"])
        self.assertIn("SUM/SEL", pin["message"])

    def test_1aa0_catalog_entry_state_is_documented(self):
        """The 0x1AA0 rebuild entry is in the GX catalog with its live evidence
        (0x1AA0, errors>0, SUM and SEL), a rename-label/pin remediation, and
        error_for_gx/error_suggestions surface it with exit 3."""
        name, meaning, fix = errors.GX_CATALOG[("rebuild", 0x1AA0)]
        self.assertEqual(name, "GX_REBUILD_FAILED")
        self.assertIn("0x1AA0", meaning)
        self.assertIn("errors>0", meaning)
        self.assertIn("SUM", meaning)
        self.assertIn("SEL", meaning)
        self.assertIn("rename", fix.lower())
        self.assertIn("mnemonic", fix.lower())
        err = errors.error_for_gx("rebuild", 0x1AA0, 0, {})
        self.assertEqual(err.code, "GX_REBUILD_FAILED")
        self.assertEqual(err.gx_code, 0x1AA0)
        self.assertEqual(err.exit_code, EXIT_VERIFY)
        self.assertIn("0x00001AA0", err.message)
        self.assertIn("rename labels/pins", err.remediation)
        self.assertIn("mnemonic", err.remediation)
        hint = validators.error_suggestions([0x1AA0])[0]
        self.assertEqual(hint["gx_code"], "0x00001AA0")
        self.assertIn("mnemonic", hint["fix"])
        self.assertIn("SUM/SEL", hint["fix"])

    def test_mnemonic_seed_is_refs_derived_and_conservatively_applied(self):
        """The full seed is the refs-derived reference set (+ carried extras),
        and the guard is all-lower/all-upper only for seeded names, case-
        insensitive for SUM/SEL, camelCase bIn accepted; messages name the
        mnemonic being rejected."""
        self.assertEqual(mnemonics.MELSEC_LADDER_MNEMONICS,
                         mnemonics.REFERENCE_MNEMONICS | mnemonics.EXTRA_MNEMONICS)
        self.assertGreaterEqual(len(mnemonics.MELSEC_LADDER_MNEMONICS), 900)
        for name in ("sum", "sel", "mean", "abs", "ave", "sqr", "bon", "cmp",
                     "zone", "band", "limt", "btow"):
            self.assertIn(name, mnemonics.REFERENCE_MNEMONICS, name)
        if os.path.isdir(os.path.join(ROOT, "refs")):
            self.assertEqual(set(mnemonics.REFERENCE_MNEMONICS),
                             set(mnemonics.enumerate_ref_mnemonics(ROOT)))
        for name in ("mean", "abs", "zone"):
            for spelling in (name, name.upper()):
                problems = validators.label_name_problems(spelling)
                self.assertEqual(len(problems), 1, spelling)
                code, message = problems[0]
                self.assertEqual(code, "reserved_word", spelling)
                self.assertIn(spelling, message)
                self.assertIn("MELSEC ladder instruction mnemonic", message)
                self.assertIn("rename", message)
        for name in ("Mean", "Abs", "bIn", "vSum", "dSum"):
            self.assertEqual(validators.label_name_problems(name), [], name)
        for name in ("Sum", "sUm", "Sel", "sEl"):
            code, message = validators.label_name_problems(name)[0]
            self.assertEqual(code, "reserved_word", name)
            self.assertIn(name, message)


if __name__ == "__main__":
    unittest.main()
