"""Offline tests for ``tools/live_daemon_contention.py`` (U-16, round 4).

No GX Works3, no Gxw3Host, no sockets and no live run: only the script's pure
helpers plus its phase driver against an in-process fake daemon.  The fake
mimics the daemon contract as implemented in ``gxw3ctl/session.py`` after the
U-16 fixes: per-project lock file, second write-mode ``open`` refused with
PROJECT_LOCKED (re-attach by session_id / read-only attach allowed), global
host lock serialising calls, per-call ``inflight`` map (queued/running), and
the state machine (a timed-out call leaves the session ``unknown``; a late
completion is recorded but the state stays ``unknown`` until a following
successful call).  The ``--help`` check runs the real script as a subprocess,
which imports the package but starts no daemon/host.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "tools", "live_daemon_contention.py")


def load_tool():
    spec = importlib.util.spec_from_file_location("live_daemon_contention", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MOD = load_tool()

from gxw3ctl.errors import Gx3Error  # noqa: E402  (ROOT is on sys.path via load_tool)


def writer_row(label, start, end, *, ok=True, outcome="committed", code=None,
               sha="sha-after", run_id=None, with_receipt=True,
               exec_window=None):
    row = {"label": label, "started_at": start, "ended_at": end, "ok": ok}
    if ok:
        row["outcome"] = outcome
        if with_receipt:
            summary = {"run_id": run_id or ("run-" + label),
                       "after": {"file_sha256": sha}}
            if exec_window is not None:
                summary["exec_started_at"], summary["exec_ended_at"] = exec_window
            row["receipt_summary"] = summary
    else:
        row["error"] = {"code": code or "SESSION_ERROR", "message": "fake"}
    return row


def good_steps():
    return {
        "reads": {"ok": True, "single_host": True, "single_daemon": True},
        "writers": {"ok": True,
                    "ping_visibility": {"ok": True}},
        "second_writer_open": {"ok": True},
        "reattach_open": {"ok": True},
        "readonly_attach_open": {"ok": True},
        "timeout_semantics": {"ok": True},
        "lock_while_open": {"ok": True},
        "lock_after_close": {"ok": True},
        "cleanup": {"clean": True, "clean_stop": True},
        "source_untouched": True,
    }


class HelpAndArgsTest(unittest.TestCase):
    def test_help_runs_via_subprocess(self):
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        proc = subprocess.run([sys.executable, SCRIPT, "--help"], cwd=ROOT,
                              capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for option in ("--run-dir", "--project", "--n"):
            self.assertIn(option, proc.stdout)
        self.assertIn("COPY", proc.stdout)

    def test_parser_defaults_and_positive_n(self):
        defaults = MOD.parse_args([])
        self.assertEqual(defaults.n, MOD.DEFAULT_N)
        self.assertEqual(defaults.n, 5)
        self.assertEqual(defaults.project, MOD.DEFAULT_PROJECT)
        self.assertIsNone(defaults.run_dir)
        args = MOD.parse_args(["--project", "p.gx3", "--run-dir", "r", "--n", "7"])
        self.assertEqual((args.project, args.run_dir, args.n), ("p.gx3", "r", 7))
        for bad in (["--n", "0"], ["--n", "-2"], ["--n", "x"]):
            with self.subTest(argv=bad):
                with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                    MOD.parse_args(bad)

    def test_default_run_dir_is_stamped(self):
        path = MOD.default_run_dir(root=ROOT, stamp="20260101T010203")
        self.assertEqual(path, os.path.join(
            ROOT, "tests", "work", "live_daemon_contention", "20260101T010203"))


class PureHelpersTest(unittest.TestCase):
    def test_copy_project_copies_and_keeps_source(self):
        tmp = tempfile.mkdtemp(prefix="gxw3_copy_")
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        source = os.path.join(tmp, "src.gx3")
        with open(source, "wb") as handle:
            handle.write(b"source-bytes")
        before = hashlib.sha256(open(source, "rb").read()).hexdigest()
        run_dir = os.path.join(tmp, "run")
        copy, created = MOD.copy_project(source, run_dir)
        self.assertTrue(created)
        self.assertEqual(copy, os.path.join(run_dir, "project.gx3"))
        self.assertEqual(open(copy, "rb").read(), b"source-bytes")
        self.assertEqual(hashlib.sha256(open(source, "rb").read()).hexdigest(), before)
        # a project that already is <run-dir>/project.gx3 is used in place
        again, created_again = MOD.copy_project(copy, run_dir)
        self.assertEqual(again, copy)
        self.assertFalse(created_again)

    def test_latency_stats(self):
        self.assertEqual(MOD.latency_stats([]),
                         {"count": 0, "min": None, "max": None, "mean": None,
                          "median": None})
        self.assertEqual(MOD.latency_stats([5]),
                         {"count": 1, "min": 5.0, "max": 5.0, "mean": 5.0,
                          "median": 5.0})
        self.assertEqual(MOD.latency_stats([10, 20, 30, 40]),
                         {"count": 4, "min": 10.0, "max": 40.0, "mean": 25.0,
                          "median": 25.0})
        self.assertEqual(MOD.latency_stats([10, 20, 30])["median"], 20.0)

    def test_read_plan_alternates_info_and_list(self):
        plan = MOD.read_plan(5)
        self.assertEqual([p["i"] for p in plan], [0, 1, 2, 3, 4])
        self.assertEqual([p["kind"] for p in plan],
                         ["info", "list", "info", "list", "info"])
        self.assertEqual(MOD.read_plan(0), [])
        self.assertEqual([p["kind"] for p in MOD.read_plan(2)], ["info", "list"])

    def test_read_report_all_ok_single_host(self):
        rows = [
            {"i": 0, "kind": "info", "ok": True, "ms": 10.0},
            {"i": 1, "kind": "list", "ok": True, "ms": 20.0, "host_pid": 4242},
            {"i": 2, "kind": "info", "ok": True, "ms": 30.0},
        ]
        report = MOD.read_report(rows, 3, expected_host_pid=4242,
                                 observed_host_pids=[4242, 4242, None],
                                 daemon_pid=5000, daemon_pids=[5000, 5000])
        self.assertTrue(report["ok"], report)
        self.assertTrue(report["all_ok"])
        self.assertTrue(report["single_host"])
        self.assertTrue(report["single_daemon"])
        self.assertEqual(report["returned"], 3)
        self.assertEqual(report["kinds"], ["info", "list"])
        self.assertEqual(report["latency_ms"]["count"], 3)
        self.assertEqual(report["latency_ms"]["max"], 30.0)
        self.assertEqual([r["i"] for r in report["per_call"]], [0, 1, 2])

    def test_read_report_detects_failures_and_multiple_hosts(self):
        rows = [
            {"i": 0, "kind": "info", "ok": True, "ms": 10.0},
            {"i": 1, "kind": "list", "ok": False, "ms": 50.0,
             "error": {"code": "HOST_TIMEOUT"}},
        ]
        failed = MOD.read_report(rows, 2, expected_host_pid=4242,
                                 observed_host_pids=[4242, 4242],
                                 daemon_pid=5000, daemon_pids=[5000])
        self.assertFalse(failed["all_ok"])
        self.assertFalse(failed["ok"])
        missing = MOD.read_report(rows[:1], 2, expected_host_pid=4242,
                                  observed_host_pids=[4242], daemon_pid=5000,
                                  daemon_pids=[5000])
        self.assertFalse(missing["all_ok"])
        self.assertEqual(missing["returned"], 1)
        multi = MOD.read_report(rows[:1], 1, expected_host_pid=4242,
                                observed_host_pids=[4242, 9999], daemon_pid=5000,
                                daemon_pids=[5000, 5000])
        self.assertFalse(multi["single_host"])
        self.assertFalse(multi["ok"])
        other_daemon = MOD.read_report(rows[:1], 1, expected_host_pid=4242,
                                       observed_host_pids=[4242], daemon_pid=5000,
                                       daemon_pids=[5000, 6000])
        self.assertFalse(other_daemon["single_daemon"])
        self.assertFalse(other_daemon["ok"])

    def test_intervals_disjoint(self):
        self.assertTrue(MOD.intervals_disjoint([]))
        self.assertTrue(MOD.intervals_disjoint([(0.0, 1.0)]))
        self.assertTrue(MOD.intervals_disjoint([(0.0, 1.0), (1.0, 2.0)]))
        self.assertTrue(MOD.intervals_disjoint([(2.0, 3.0), (0.0, 1.0)]))
        self.assertFalse(MOD.intervals_disjoint([(0.0, 2.0), (1.0, 3.0)]))
        self.assertFalse(MOD.intervals_disjoint([(0.0, 4.0), (0.5, 1.0),
                                                 (5.0, 6.0)]))

    def test_classify_writers_both_committed_serialized(self):
        rows = [writer_row("a", 0.0, 1.0, run_id="run-a"),
                writer_row("b", 1.0, 2.0, run_id="run-b")]
        report = MOD.classify_writers(rows, copy_sha_after="sha-after")
        self.assertEqual(report["outcome"], "both_committed_serialized")
        self.assertTrue(report["serialized"])
        self.assertTrue(report["matches_daemon_design"])
        self.assertTrue(report["matches_spec_wording"])
        self.assertEqual(report["committed"], 2)
        self.assertTrue(report["ok"])
        self.assertTrue(report["receipt_chain"]["ok"])
        self.assertEqual(report["receipt_chain"]["receipt_count"], 2)
        self.assertEqual(report["receipt_chain"]["last_run_id"], "run-b")
        self.assertEqual(report["receipt_chain"]["last_after_sha256"], "sha-after")

    def test_classify_writers_overlapping_commits_are_not_ok(self):
        rows = [writer_row("a", 0.0, 2.0), writer_row("b", 1.0, 3.0)]
        report = MOD.classify_writers(rows)
        self.assertEqual(report["outcome"], "both_committed_overlapping")
        self.assertEqual(report["serialization_basis"], "call-windows")
        self.assertFalse(report["serialized"])
        self.assertFalse(report["matches_daemon_design"])
        self.assertFalse(report["ok"])

    def test_classify_writers_uses_receipt_execution_windows(self):
        # Caller-side windows overlap because the second call waits on the
        # daemon's global lock; the receipt execution windows do not.
        rows = [writer_row("a", 0.0, 5.0, exec_window=(0.0, 2.0)),
                writer_row("b", 0.5, 6.0, exec_window=(2.0, 4.0))]
        report = MOD.classify_writers(rows)
        self.assertEqual(report["serialization_basis"], "receipts")
        self.assertTrue(report["serialized"])
        self.assertFalse(report["call_serialized"])
        self.assertEqual(report["outcome"], "both_committed_serialized")
        self.assertTrue(report["ok"])
        self.assertEqual(len(report["execution_windows"]), 2)
        overlapping = [writer_row("a", 0.0, 5.0, exec_window=(0.0, 3.0)),
                       writer_row("b", 0.5, 6.0, exec_window=(2.0, 4.0))]
        bad = MOD.classify_writers(overlapping)
        self.assertEqual(bad["serialization_basis"], "receipts")
        self.assertFalse(bad["serialized"])
        self.assertEqual(bad["outcome"], "both_committed_overlapping")
        self.assertFalse(bad["ok"])
        mixed = [writer_row("a", 0.0, 5.0, exec_window=(0.0, 2.0)),
                 writer_row("b", 0.5, 6.0)]
        self.assertEqual(MOD.classify_writers(mixed)["serialization_basis"],
                         "call-windows")

    def test_classify_writers_one_commit_one_project_locked_is_not_expected(self):
        # Two saves on ONE session must serialise and both commit; writer-2
        # refusal is tested at the second write open, not here.
        rows = [writer_row("a", 0.0, 1.0),
                writer_row("b", 1.0, 2.0, ok=False, code="PROJECT_LOCKED")]
        report = MOD.classify_writers(rows)
        self.assertEqual(report["outcome"], "one_committed_one_project_locked")
        self.assertFalse(report["matches_spec_wording"])
        self.assertFalse(report["matches_daemon_design"])
        self.assertEqual(report["committed"], 1)
        self.assertEqual(report["project_locked"], 1)
        self.assertFalse(report["ok"])
        with_chain = MOD.classify_writers(rows, copy_sha_after="sha-after")
        self.assertFalse(with_chain["ok"])

    def test_classify_writers_other_outcomes_are_not_ok(self):
        mixed = MOD.classify_writers([
            writer_row("a", 0.0, 1.0),
            writer_row("b", 1.0, 2.0, ok=False, code="HOST_TIMEOUT")])
        self.assertEqual(mixed["outcome"], "mixed")
        self.assertFalse(mixed["ok"])
        self.assertEqual(mixed["other_errors"][0]["label"], "b")
        self.assertEqual(mixed["other_errors"][0]["code"], "HOST_TIMEOUT")
        none = MOD.classify_writers([
            writer_row("a", 0.0, 1.0, ok=False, code="PROJECT_LOCKED"),
            writer_row("b", 1.0, 2.0, ok=False, code="SESSION_ERROR")])
        self.assertEqual(none["outcome"], "none_committed")
        self.assertFalse(none["ok"])
        wrong_sha = MOD.classify_writers(
            [writer_row("a", 0.0, 1.0), writer_row("b", 1.0, 2.0)],
            copy_sha_after="different")
        self.assertEqual(wrong_sha["outcome"], "both_committed_serialized")
        self.assertFalse(wrong_sha["receipt_chain"]["ok"])
        self.assertFalse(wrong_sha["ok"])

    def test_receipt_chain_requires_a_committed_receipt(self):
        chain = MOD.receipt_chain([writer_row("a", 0.0, 1.0, ok=False,
                                              code="HOST_TIMEOUT")], "sha-after")
        self.assertFalse(chain["ok"])
        self.assertEqual(chain["receipt_count"], 0)
        no_summary = writer_row("a", 0.0, 1.0, with_receipt=False)
        self.assertFalse(MOD.receipt_chain([no_summary], "sha-after")["ok"])

    def test_inflight_visibility_requires_per_call_entries(self):
        writers = [{"label": "a", "started_at": 100.0, "ended_at": 110.0},
                   {"label": "b", "started_at": 100.0, "ended_at": 120.0}]

        def ping(at, calls, ms=2.0):
            return {"at": at, "t": at - 100.0, "ms": ms, "pong": True,
                    "inflight": ([{"session_id": "s1", "state": "in_flight",
                                   "inflight": {c["call_id"]: c for c in calls}}]
                                 if calls else [])}

        running = {"call_id": "c1", "method": "save", "phase": "running",
                   "timed_out": False}
        queued = {"call_id": "c2", "method": "save", "phase": "queued",
                  "timed_out": False}
        pings = [
            ping(101.0, [running, queued]),
            ping(105.0, [running, queued], ms=3.0),
            ping(115.0, [queued]),
            ping(125.0, []),
        ]
        report = MOD.inflight_visibility(pings, writers)
        self.assertEqual(report["samples"], 4)
        self.assertEqual(report["writer_active_samples"], 3)
        self.assertEqual(report["inflight_missing_while_writer_active"], 0)
        self.assertEqual(report["max_calls"], 2)
        self.assertGreaterEqual(report["queued_samples"], 1)
        self.assertTrue(report["multi_call_visible"])
        self.assertTrue(report["queued_visible"])
        self.assertEqual(report["max_ms"], 3.0)
        self.assertTrue(report["all_pong"])
        self.assertTrue(report["ok"])
        # empty inflight while a writer is active is a failure now
        missing = MOD.inflight_visibility(
            [ping(101.0, []), ping(105.0, [running])], writers)
        self.assertEqual(missing["inflight_missing_while_writer_active"], 1)
        self.assertFalse(missing["multi_call_visible"])
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["missing_examples"][0]["active"], ["a", "b"])
        # only one call ever seen with two concurrent writers: not enough
        single = MOD.inflight_visibility(
            [ping(101.0, [running]), ping(105.0, [running])], writers)
        self.assertEqual(single["max_calls"], 1)
        self.assertFalse(single["multi_call_visible"])
        self.assertFalse(single["queued_visible"])
        self.assertFalse(single["ok"])
        bad = MOD.inflight_visibility(
            pings + [{"at": 106.0, "error": {"code": "HOST_UNAVAILABLE"}}], writers)
        self.assertEqual(bad["errors"], 1)
        self.assertFalse(bad["all_pong"])
        self.assertFalse(bad["ok"])
        # one writer needs only one visible call; no queued phase required
        solo = MOD.inflight_visibility([ping(101.0, [running])], [writers[0]])
        self.assertEqual(solo["max_calls"], 1)
        self.assertTrue(solo["multi_call_visible"])
        self.assertTrue(solo["queued_visible"])
        self.assertTrue(solo["ok"])

    def test_timeout_report_accepts_the_contract(self):
        observation = {
            "timeout_error": {"code": "HOST_TIMEOUT", "exit_code": 124,
                              "details": {
                                  "outcome": "outcome_unknown",
                                  "leave_state": {"modified": "unknown",
                                                  "compiled": "unknown"},
                                  "session_state": "unknown"}},
            "samples": [
                {"state": "unknown", "inflight": True,
                 "calls": [{"call_id": "c1", "method": "save",
                            "phase": "running", "timed_out": True}]},
                {"state": "unknown", "inflight": True,
                 "calls": [{"call_id": "c1", "method": "save",
                            "phase": "running", "timed_out": True}]},
                {"state": "unknown", "inflight": False, "calls": [],
                 "recovered_after_timeout": {
                     "method": "save", "error": None, "call_id": "c1"}},
            ],
            "post_call": {"ok": True},
            "final_row": {"state": "open", "inflight": False},
        }
        report = MOD.timeout_report(observation)
        self.assertTrue(report["ok"], report)
        self.assertTrue(report["timeout_ok"])
        self.assertTrue(report["inflight_timed_out_seen"])
        self.assertTrue(report["unknown_while_inflight"])
        self.assertTrue(report["recovery_ok"])
        self.assertTrue(report["unknown_at_recovery"])
        self.assertTrue(report["final_open"])

    def test_timeout_report_late_completion_survives_skipped_calls(self):
        """R1 (t38): recovered_after_timeout holds the late completion of the
        timed-out running save; a skipped queued call is recorded separately in
        skipped_calls and must never replace it.  The verdict still passes and
        reports the skipped record informationally."""
        observation = {
            "timeout_error": {"code": "HOST_TIMEOUT", "exit_code": 124,
                              "details": {
                                  "outcome": "outcome_unknown",
                                  "leave_state": {"modified": "unknown",
                                                  "compiled": "unknown"},
                                  "session_state": "unknown"}},
            "samples": [
                {"state": "unknown", "inflight": True,
                 "calls": [{"call_id": "c1", "method": "save",
                            "phase": "running", "timed_out": True},
                           {"call_id": "c2", "method": "work",
                            "phase": "queued", "timed_out": True}]},
                {"state": "unknown", "inflight": False, "calls": [],
                 "recovered_after_timeout": {
                     "method": "save", "error": None, "call_id": "c1"},
                 "skipped_calls": [{"method": "work", "call_id": "c2",
                                    "skipped": True, "reason": "timeout",
                                    "note": "queued past timeout"}]},
            ],
            "post_call": {"ok": True},
            "final_row": {"state": "open", "inflight": False},
        }
        report = MOD.timeout_report(observation)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["recovery"]["method"], "save")
        self.assertEqual(report["recovery"]["call_id"], "c1")
        self.assertFalse(report["recovery"].get("skipped"))
        self.assertEqual([r["call_id"] for r in report["skipped_calls"]],
                         ["c2"])
        self.assertTrue(report["skipped_calls"][0]["skipped"])

    def test_timeout_report_rejects_old_recovery_behaviour(self):
        base = {
            "timeout_error": {"code": "HOST_TIMEOUT", "exit_code": 124,
                              "details": {
                                  "outcome": "outcome_unknown",
                                  "leave_state": {"modified": "unknown",
                                                  "compiled": "unknown"},
                                  "session_state": "unknown"}},
            "samples": [
                {"state": "unknown", "inflight": True,
                 "calls": [{"call_id": "c1", "method": "save",
                            "phase": "running", "timed_out": True}]},
                {"state": "unknown", "inflight": False, "calls": [],
                 "recovered_after_timeout": {
                     "method": "save", "error": None, "call_id": "c1"}},
            ],
            "post_call": {"ok": True},
            "final_row": {"state": "open", "inflight": False},
        }
        self.assertTrue(MOD.timeout_report(base)["ok"])
        # pre-fix behaviour: state flips to open at the late completion
        flipped = json.loads(json.dumps(base))
        flipped["samples"][1]["state"] = "open"
        report = MOD.timeout_report(flipped)
        self.assertFalse(report["unknown_at_recovery"])
        self.assertFalse(report["ok"])
        # a queued call skipped after timeout is not a "late completion"
        skipped = json.loads(json.dumps(base))
        skipped["samples"][0]["calls"][0]["phase"] = "queued"
        skipped["samples"][1]["recovered_after_timeout"] = {
            "method": "save", "error": None, "call_id": "c1", "skipped": True}
        self.assertFalse(MOD.timeout_report(skipped)["ok"])
        # no successful follow-up call: state stays unknown -> fails
        stuck = json.loads(json.dumps(base))
        stuck["post_call"] = {"ok": False,
                              "error": {"code": "HOST_TIMEOUT"}}
        stuck["final_row"] = {"state": "unknown", "inflight": False}
        report = MOD.timeout_report(stuck)
        self.assertFalse(report["post_call_ok"])
        self.assertFalse(report["final_open"])
        self.assertFalse(report["ok"])
        # a timed-out call that is not visible as timed_out fails
        no_flag = json.loads(json.dumps(base))
        no_flag["samples"][0]["calls"][0]["timed_out"] = False
        self.assertFalse(MOD.timeout_report(no_flag)["ok"])
        # wrong timeout envelope (no exit 124 / outcome not unknown)
        wrong = json.loads(json.dumps(base))
        wrong["timeout_error"]["details"]["session_state"] = "open"
        self.assertFalse(MOD.timeout_report(wrong)["timeout_ok"])
        self.assertFalse(MOD.timeout_report(wrong)["ok"])
        self.assertFalse(MOD.timeout_report({})["ok"])

    def test_lock_probe_report_while_open_is_refused(self):
        probe = {"acquired": False, "code": "PROJECT_LOCKED", "exit_code": 2,
                 "holder": {"pid": 5000, "session_id": None, "path": "p.gx3"}}
        report = MOD.lock_probe_report(probe, expect_acquired=False,
                                       daemon_pid=5000, lock_path="p.lock",
                                       locks_before=["p.lock"])
        self.assertTrue(report["ok"])
        self.assertTrue(report["holder_is_daemon"])
        self.assertEqual(report["holder_pid"], 5000)
        self.assertFalse(MOD.lock_probe_report(
            probe, expect_acquired=False, daemon_pid=9999,
            locks_before=["p.lock"])["ok"])
        self.assertFalse(MOD.lock_probe_report(
            {"acquired": True}, expect_acquired=False,
            daemon_pid=5000, locks_before=["p.lock"])["ok"])
        self.assertFalse(MOD.lock_probe_report(
            {"acquired": False, "code": "OTHER", "holder": {"pid": 5000}},
            expect_acquired=False, daemon_pid=5000, locks_before=["p.lock"])["ok"])
        self.assertFalse(MOD.lock_probe_report(
            {"acquired": None, "error": {"returncode": 1}},
            expect_acquired=False, daemon_pid=5000, locks_before=["p.lock"])["ok"])
        self.assertFalse(MOD.lock_probe_report(
            probe, expect_acquired=False, daemon_pid=5000, locks_before=[])["ok"])

    def test_lock_probe_report_after_close_is_acquirable(self):
        probe = {"acquired": True, "lock": "p.lock"}
        report = MOD.lock_probe_report(probe, expect_acquired=True,
                                       lock_path="p.lock", locks_before=[])
        self.assertTrue(report["ok"])
        self.assertTrue(report["acquired"])
        self.assertFalse(MOD.lock_probe_report(
            probe, expect_acquired=True, locks_before=["p.lock"])["ok"])
        self.assertFalse(MOD.lock_probe_report(
            {"acquired": False, "code": "PROJECT_LOCKED"},
            expect_acquired=True, locks_before=[])["ok"])
        self.assertFalse(MOD.lock_probe_report(
            {"acquired": None, "error": {"returncode": 1}},
            expect_acquired=True, locks_before=[])["ok"])

    def test_cleanup_report(self):
        base = dict(daemon_after=None, raw_daemon_after=None, locks_after=[],
                    daemon_pid_alive=False, host_pid_alive=False,
                    children_alive=[])
        clean = MOD.cleanup_report(**base)
        self.assertTrue(clean["clean"])
        self.assertTrue(clean["clean_stop"])
        self.assertTrue(clean["registry_clean"])
        self.assertTrue(clean["locks_clean"])
        self.assertTrue(clean["processes_clean"])
        for key, value in (("daemon_after", {"pid": 1}),
                           ("raw_daemon_after", {"pid": 1}),
                           ("locks_after", ["x.lock"]),
                           ("daemon_pid_alive", True),
                           ("host_pid_alive", True),
                           ("children_alive", [{"pid": 2, "name": "GXW3.exe"}])):
            with self.subTest(field=key):
                broken = dict(base)
                broken[key] = value
                report = MOD.cleanup_report(**broken)
                self.assertFalse(report["clean"])
                self.assertFalse(report["clean_stop"])
        orphan = {"kind": "host", "pid": 4242}
        forced = MOD.cleanup_report(**base, orphans_after_stop=[orphan],
                                    forced_cleanup=[orphan])
        self.assertTrue(forced["clean"], "environment is clean after the forced kill")
        self.assertFalse(forced["clean_stop"], "a forced kill is not a clean stop")
        self.assertEqual(forced["orphans_after_stop"], [orphan])
        self.assertEqual(forced["forced_cleanup"], [orphan])

    def test_build_verdict_requires_every_check(self):
        self.assertTrue(MOD.build_verdict(good_steps())["ok"])
        mutations = {
            "reads_ok": lambda s: s["reads"].update(ok=False),
            "single_host": lambda s: s["reads"].update(single_host=False),
            "single_daemon": lambda s: s["reads"].update(single_daemon=False),
            "writers_ok": lambda s: s["writers"].update(ok=False),
            "inflight_visible": lambda s: s["writers"]["ping_visibility"].update(ok=False),
            "second_writer_locked": lambda s: s["second_writer_open"].update(ok=False),
            "reattach_ok": lambda s: s["reattach_open"].update(ok=False),
            "readonly_attach_ok": lambda s: s["readonly_attach_open"].update(ok=False),
            "timeout_semantics": lambda s: s["timeout_semantics"].update(ok=False),
            "lock_held_while_open": lambda s: s["lock_while_open"].update(ok=False),
            "lock_released_after_close": lambda s: s["lock_after_close"].update(ok=False),
            "clean_stop": lambda s: s["cleanup"].update(clean_stop=False),
            "source_untouched": lambda s: s.update(source_untouched=False),
        }
        for name, mutate in mutations.items():
            with self.subTest(check=name):
                steps = good_steps()
                mutate(steps)
                verdict = MOD.build_verdict(steps)
                self.assertFalse(verdict[name], name)
                self.assertFalse(verdict["ok"], name)
        empty = MOD.build_verdict({})
        self.assertFalse(empty["ok"])

    def test_collect_warnings(self):
        self.assertEqual(MOD.collect_warnings({}), [])
        # a clean post-fix run produces no warnings at all
        clean = {
            "writers": {"outcome": "both_committed_serialized",
                        "ping_visibility": {
                            "inflight_missing_while_writer_active": 0}},
            "second_writer_open": {"outcome": "project_locked"},
            "timeout_semantics": {"ok": True},
        }
        self.assertEqual(MOD.collect_warnings(clean), [])
        # anomalies stay visible as non-gating warnings
        steps = {
            "writers": {"outcome": "both_committed_serialized",
                        "ping_visibility": {
                            "inflight_missing_while_writer_active": 4}},
            "second_writer_open": {"outcome": "reused_session",
                                   "session_id": "s-1"},
            "timeout_semantics": {"ok": False},
        }
        warnings = MOD.collect_warnings(steps)
        self.assertEqual(len(warnings), 3)
        joined = " | ".join(warnings)
        self.assertIn("no inflight call in 4 samples", joined)
        self.assertIn("ended as 'reused_session', not PROJECT_LOCKED", joined)
        self.assertIn("timed-out call semantics", joined)
        wrong_writers = MOD.collect_warnings({
            "writers": {"outcome": "one_committed_one_project_locked",
                        "ping_visibility": {}},
            "second_writer_open": {"outcome": "project_locked"},
        })
        self.assertEqual(len(wrong_writers), 1)
        self.assertIn("one_committed_one_project_locked", wrong_writers[0])

    def test_exc_info_surfaces_project_locked(self):
        from gxw3ctl.errors import Gx3Error
        exc = Gx3Error("PROJECT_LOCKED", "project already opened",
                       details={"holder": {"pid": 1}})
        info = MOD.exc_info(exc)
        self.assertEqual(info["code"], "PROJECT_LOCKED")
        self.assertEqual(info["exit_code"], 2)
        self.assertEqual(info["details"]["holder"]["pid"], 1)
        plain = MOD.exc_info(RuntimeError("boom"))
        self.assertIsNone(plain["code"])
        self.assertIsNone(plain["exit_code"])
        self.assertIn("boom", plain["message"])

    def test_receipt_summary(self):
        self.assertIsNone(MOD.receipt_summary(None))
        self.assertIsNone(MOD.receipt_summary(os.path.join(ROOT, "no-such-file")))
        tmp = tempfile.mkdtemp(prefix="gxw3_rec_")
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        path = os.path.join(tmp, "receipt.json")
        rec = {"op": "save", "outcome": "committed", "run_id": "run-1",
               "duration_s": 1.5,
               "before": {"file_sha256": "before"},
               "after": {"file_sha256": "after"},
               "cold_reopen": {"ok": True, "diff": "equal", "errors": [],
                               "export_text": "x" * 100000},
               "checks": [{"name": "cold_reopen", "ok": True}]}
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(rec, handle)
        summary = MOD.receipt_summary(path)
        self.assertEqual(summary["run_id"], "run-1")
        self.assertEqual(summary["after"]["file_sha256"], "after")
        self.assertTrue(summary["checks_ok"])
        self.assertEqual(summary["cold_reopen"],
                         {"ok": True, "diff": "equal", "errors": []})
        self.assertNotIn("export_text", summary["cold_reopen"])
        self.assertEqual(summary["duration_s"], 1.5)
        self.assertAlmostEqual(summary["exec_ended_at"] - summary["exec_started_at"],
                               1.5, places=3)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("not json")
        self.assertIsNone(MOD.receipt_summary(path))


class FakeSession:
    """In-process fake daemon + host for the driver flow (no GX, no sockets).

    Mimics ``gxw3ctl/session.py`` after the U-16 fixes: the per-project lock is
    held for the session lifetime; a second write-mode ``open`` for a path
    with a live write session raises PROJECT_LOCKED (re-attach by session_id
    and read-only attach are allowed); calls serialise on one global op lock;
    ``inflight`` is a call_id-keyed dict showing queued and running calls; a
    timeout marks only its own call and a call still queued when its caller
    timed out is skipped (not executed); the session state stays ``unknown``
    after a late completion until a successful call moves it to ``open``.
    """

    def __init__(self, *, daemon_pid=5000, host_pid=4242, save_delay=0.2,
                 stop_leaves_host=False, fail_read=False):
        self.daemon_pid = daemon_pid
        self.host_pid = host_pid
        self.child_pid = host_pid + 1
        self.save_delay = save_delay
        self.stop_leaves_host = stop_leaves_host
        self.fail_read = fail_read
        self.alive_pids = set()
        self.registry = None
        self.started = False
        self.sessions = {}
        self.lock_held = False
        self.op_lock = threading.RLock()
        self.guard = threading.RLock()
        self.copy_path = None
        self._call_seq = 0

    # -- daemon lifecycle ---------------------------------------------------
    def start(self, idle_timeout=240.0):
        self.started = True
        self.alive_pids.update({self.daemon_pid, self.host_pid, self.child_pid})
        self.registry = {"pid": self.daemon_pid, "port": 1, "token": "fake",
                         "host_pid": None, "sessions": []}
        return {"started": True, "pid": self.daemon_pid, "port": 1,
                "log": "fake.log"}

    def stop(self):
        with self.guard:
            self.sessions.clear()
            self.lock_held = False
            self.registry = None
            self.started = False
        self.alive_pids.discard(self.daemon_pid)
        if not self.stop_leaves_host:
            self.alive_pids.discard(self.host_pid)
            self.alive_pids.discard(self.child_pid)
        return {"stopped": True, "pid": self.daemon_pid}

    def read_daemon(self):
        return self.registry if self.started else None

    def raw_daemon(self):
        return self.registry if self.started else None

    def locks(self):
        return ["fake.lock"] if self.lock_held else []

    def lock_path(self, path):
        return os.path.join("fake_locks", "fake.lock")

    def alive(self, pid):
        return bool(pid) and pid in self.alive_pids

    def child_pids(self, pid):
        if pid == self.host_pid and self.host_pid in self.alive_pids:
            return [(self.child_pid, "GXW3.exe")]
        return []

    def terminate(self, pid):
        self.alive_pids.discard(pid)
        return True

    def lock_probe(self, path):
        if self.lock_held:
            return {"acquired": False, "code": "PROJECT_LOCKED", "exit_code": 2,
                    "holder": {"pid": self.daemon_pid, "session_id": None,
                               "path": path, "ts": "fake"}}
        return {"acquired": True, "lock": self.lock_path(path)}

    # -- request handling ---------------------------------------------------
    def request(self, payload, timeout=None):
        op = payload.get("op")
        if op == "ping":
            with self.guard:
                inflight = [{"session_id": sid, "state": row["state"],
                             "inflight": {cid: dict(call)
                                          for cid, call in row["inflight"].items()}}
                            for sid, row in self.sessions.items()
                            if row.get("inflight")]
                return {"pong": True, "pid": self.daemon_pid,
                        "sessions": len(self.sessions),
                        "host_pid": self.host_pid if self.sessions else None,
                        "idle_timeout": 240.0, "inflight": inflight}
        if op == "list":
            with self.guard:
                rows = []
                for row in self.sessions.values():
                    item = dict(row["public"])
                    item["state"] = row["state"]
                    if row.get("inflight"):
                        item["inflight"] = {cid: dict(call)
                                            for cid, call in row["inflight"].items()}
                    if row.get("recovered_after_timeout"):
                        item["recovered_after_timeout"] = dict(
                            row["recovered_after_timeout"])
                    if row.get("skipped_calls"):
                        item["skipped_calls"] = [dict(rec) for rec
                                                 in row["skipped_calls"]]
                    rows.append(item)
                return {"sessions": rows,
                        "host_pid": self.host_pid if self.sessions else None}
        if op == "open":
            return self._open(payload)
        if op == "close":
            with self.guard:
                ids = (list(self.sessions) if payload.get("all")
                       else [payload.get("session_id")])
                for sid in ids:
                    self.sessions.pop(sid, None)
                self.lock_held = any(not r["public"].get("readonly")
                                     for r in self.sessions.values())
                return {"closed": ids}
        if op == "call":
            return self._call(payload)
        raise AssertionError("unexpected op %r" % (op,))

    def _open(self, payload):
        with self.guard:
            path = os.path.abspath(payload.get("path") or "")
            readonly = bool(payload.get("readonly"))
            sid_req = payload.get("session_id")
            if sid_req:
                row = self.sessions.get(sid_req)
                if row is None:
                    raise Gx3Error("NOT_FOUND", "unknown session: %s" % sid_req)
                if path and path != row["path"]:
                    raise Gx3Error("SESSION_TARGET_MISMATCH",
                                   "session is bound to another project",
                                   stage="session", exit_code=2)
                return dict(row["public"])
            write_row = None
            any_row = None
            for row in self.sessions.values():
                if row["path"] != path:
                    continue
                if any_row is None:
                    any_row = row
                if not row["public"].get("readonly"):
                    write_row = row
            if readonly and any_row is not None:
                return dict((write_row or any_row)["public"])
            if not readonly and write_row is not None:
                raise Gx3Error(
                    "PROJECT_LOCKED",
                    "project already has a live write session %s in this daemon; "
                    "close it or re-attach with its session_id"
                    % write_row["public"]["session_id"],
                    stage="session", exit_code=2,
                    details={
                        "holder": {
                            "session_id": write_row["public"]["session_id"],
                            "pid": self.daemon_pid, "path": path},
                        "lock": self.lock_path(path),
                        "remediation": "project_close first or reuse the existing "
                                       "session_id (pass session_id on open to "
                                       "re-attach)"})
            sid = "s-fake-%d" % (len(self.sessions) + 1)
            public = {"session_id": sid, "project_path": path,
                      "canonical_path": path, "sha256": "fake",
                      "mode": "readonly" if readonly else "copy",
                      "owner": {"host_pid": self.host_pid,
                                "daemon_pid": self.daemon_pid,
                                "created_by": "gx3d"},
                      "host_pid": self.host_pid, "target": "project",
                      "target_binding": {"mode": "project", "path": path,
                                         "real_plc": False},
                      "started_at": "fake", "state": "open",
                      "readonly": readonly}
            self.sessions[sid] = {"path": path, "public": public,
                                  "state": "open", "inflight": {},
                                  "recovered_after_timeout": None}
            self.lock_held = any(not r["public"].get("readonly")
                                 for r in self.sessions.values())
            return dict(public)

    def _perform(self, row, method, payload):
        if method == "info":
            time.sleep(0.01)
            if self.fail_read:
                raise RuntimeError("fake read failure")
            return {"plc_type": "FX5U",
                    "flags": {"compiled": True, "modified": False},
                    "pous": ["ProgPou"], "global_labels": ["Global"],
                    "sdts": []}
        if method == "save":
            op_started = time.time()
            time.sleep(self.save_delay)
            run_dir = (payload.get("kwargs") or {}).get("run_dir")
            os.makedirs(run_dir, exist_ok=True)
            receipt = os.path.join(run_dir, "receipt.json")
            with open(self.copy_path, "rb") as handle:
                after_sha = hashlib.sha256(handle.read()).hexdigest()
            run_id = "run-%s" % os.path.basename(run_dir)
            rec = {"op": "save", "outcome": "committed", "run_id": run_id,
                   "duration_s": round(time.time() - op_started, 3),
                   "before": {"file_sha256": "before"},
                   "after": {"file_sha256": after_sha},
                   "cold_reopen": {"ok": True, "diff": "equal", "errors": []},
                   "checks": [{"name": "cold_reopen", "ok": True}]}
            with open(receipt, "w", encoding="utf-8") as handle:
                json.dump(rec, handle)
            return {"outcome": "committed", "receipt": receipt,
                    "run_id": run_id,
                    "cold_reopen": {"ok": True, "diff": "equal"},
                    "diff_summary": {"equal": True},
                    "checks": [{"name": "cold_reopen", "ok": True}]}
        raise AssertionError("unexpected method %r" % (method,))

    def _call(self, payload):
        sid = payload.get("session_id")
        method = payload.get("method")
        with self.guard:
            row = self.sessions.get(sid)
        if row is None:
            raise Gx3Error("NOT_FOUND", "unknown session: %s" % sid)
        if method not in ("info", "save"):
            raise AssertionError("unexpected method %r" % (method,))
        try:
            timeout = float(payload.get("timeout") or 120.0)
        except (TypeError, ValueError):
            raise Gx3Error("INVALID_INPUT", "timeout must be a number of seconds")
        with self.guard:
            self._call_seq += 1
            call_id = "c-fake-%d" % self._call_seq
            entry = {"call_id": call_id, "method": method, "phase": "queued",
                     "queued_at": "fake", "started_at": None,
                     "timeout_s": timeout, "timed_out": False}
            row["inflight"][call_id] = entry
            if row["state"] == "open":
                row["state"] = "in_flight"
        box = {}
        done = threading.Event()

        def run():
            with self.op_lock:
                with self.guard:
                    current = row["inflight"].get(call_id)
                    skip = current is None or bool(current.get("timed_out"))
                    if current is not None and skip:
                        row["inflight"].pop(call_id, None)
                        # R1 (t38): skips go to skipped_calls, never into
                        # recovered_after_timeout (reserved for late completion)
                        row.setdefault("skipped_calls", []).append({
                            "method": method, "at": "fake", "error": None,
                            "call_id": call_id, "skipped": True,
                            "reason": "timeout", "note": "fake"})
                    elif current is not None:
                        current["phase"] = "running"
                        current["started_at"] = time.time()
                if skip:
                    done.set()
                    return
                try:
                    box["result"] = self._perform(row, method, payload)
                except BaseException as exc:  # noqa: BLE001
                    box["error"] = exc
                with self.guard:
                    current = row["inflight"].pop(call_id, None)
                    if current is not None and current.get("timed_out"):
                        row["recovered_after_timeout"] = {
                            "method": method, "at": "fake",
                            "error": (type(box.get("error")).__name__
                                      if "error" in box else None),
                            "call_id": call_id}
                done.set()

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        finished = done.wait(timeout)
        with self.guard:
            current = row["inflight"].get(call_id)
            if not finished and current is not None:
                current["timed_out"] = True
                current["timed_out_at"] = "fake"
                row["state"] = "unknown"
                raise Gx3Error(
                    "HOST_TIMEOUT",
                    "host call %s did not finish within %.2fs" % (method, timeout),
                    stage="session", exit_code=124,
                    details={"outcome": "outcome_unknown",
                             "leave_state": {"modified": "unknown",
                                             "compiled": "unknown"},
                             "method": method, "session_id": sid,
                             "call_id": call_id, "timeout_s": timeout,
                             "session_state": "unknown",
                             "remediation": "fake"})
            if not finished:
                late_error = box.get("error") if "error" in box else None
                row["state"] = "unknown"
                row["recovered_after_timeout"] = {
                    "method": method, "at": "fake",
                    "error": (type(late_error).__name__
                              if late_error is not None else None),
                    "call_id": call_id, "late": True}
                raise Gx3Error(
                    "HOST_TIMEOUT", "host call finished at the timeout boundary",
                    stage="session", exit_code=124,
                    details={"outcome": "outcome_unknown",
                             "leave_state": {"modified": "unknown",
                                             "compiled": "unknown"},
                             "method": method, "session_id": sid,
                             "call_id": call_id, "timeout_s": timeout,
                             "session_state": "unknown",
                             "remediation": "fake"})
            if "error" in box:
                error = box["error"]
                code = getattr(error, "code", "")
                if code in ("OUTCOME_UNKNOWN", "HOST_TIMEOUT"):
                    row["state"] = "unknown"
                elif row["state"] != "unknown":
                    row["state"] = ("in_flight" if row["inflight"] else "open")
                raise error
            active = any(not c.get("timed_out")
                         for c in row["inflight"].values())
            row["state"] = "in_flight" if active else "open"
            return box["result"]


class DriverFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gxw3_contention_")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.source = os.path.join(self.tmp, "source.gx3")
        with open(self.source, "wb") as handle:
            handle.write(b"source-project-bytes")
        self.run_dir = os.path.join(self.tmp, "run")
        self.copy, self.created = MOD.copy_project(self.source, self.run_dir)
        self.assertTrue(self.created)

    def _client(self, **kwargs):
        client = FakeSession(**kwargs)
        client.copy_path = self.copy
        return client

    def test_execute_clean_run_passes_verdict_and_records_evidence(self):
        client = self._client()
        results = MOD.execute(client, copy=self.copy, source=self.source,
                              run_dir=self.run_dir, n=3, copy_created=True,
                              cleanup_wait=0.2)
        steps = results["steps"]
        self.assertTrue(results["ok"], results.get("verdict"))
        self.assertEqual(results["host_pid"], 4242)
        self.assertEqual(results["daemon_pid"], 5000)
        self.assertTrue(steps["reads"]["ok"])
        self.assertTrue(steps["reads"]["single_host"])
        self.assertTrue(steps["reads"]["single_daemon"])
        self.assertEqual(steps["reads"]["kinds"], ["info", "list"])
        self.assertEqual(steps["reads"]["returned"], 3)
        self.assertEqual(steps["reads"]["latency_ms"]["count"], 3)
        self.assertEqual(steps["open"]["locks"], ["fake.lock"])
        self.assertEqual(steps["host_processes"]["gx_like_children"][0]["name"],
                         "GXW3.exe")
        self.assertEqual(steps["writers"]["outcome"], "both_committed_serialized")
        self.assertEqual(steps["writers"]["serialization_basis"], "receipts")
        self.assertTrue(steps["writers"]["serialized"])
        self.assertFalse(steps["writers"]["call_serialized"])
        self.assertEqual(len(steps["writers"]["execution_windows"]), 2)
        self.assertEqual(steps["writers"]["committed"], 2)
        self.assertTrue(steps["writers"]["receipt_chain"]["ok"])
        self.assertEqual(steps["writers"]["receipt_chain"]["receipt_count"], 2)
        visibility = steps["writers"]["ping_visibility"]
        self.assertGreater(visibility["samples"], 0)
        self.assertTrue(visibility["all_pong"])
        self.assertEqual(visibility["inflight_missing_while_writer_active"], 0)
        self.assertGreaterEqual(visibility["max_calls"], 2)
        self.assertGreaterEqual(visibility["queued_samples"], 1)
        self.assertTrue(visibility["multi_call_visible"])
        self.assertTrue(visibility["queued_visible"])
        self.assertTrue(visibility["ok"])
        # timed-out call semantics (F3/F4)
        timeout = steps["timeout_semantics"]
        self.assertTrue(timeout["ok"], timeout)
        self.assertTrue(timeout["timeout_ok"])
        self.assertEqual(timeout["timeout_error"]["code"], "HOST_TIMEOUT")
        self.assertEqual(timeout["timeout_error"]["exit_code"], 124)
        self.assertTrue(timeout["inflight_timed_out_seen"])
        self.assertTrue(timeout["unknown_while_inflight"])
        self.assertTrue(timeout["recovery_ok"])
        self.assertEqual(timeout["recovery"]["method"], "save")
        self.assertIsNone(timeout["recovery"]["error"])
        self.assertTrue(timeout["unknown_at_recovery"])
        self.assertTrue(timeout["post_call_ok"])
        self.assertTrue(timeout["final_open"])
        self.assertEqual(timeout["final_row"]["state"], "open")
        self.assertEqual(timeout["late_receipt"]["outcome"], "committed")
        self.assertEqual(timeout["late_receipt"]["run_id"],
                         "run-write_timeout")
        # second writer open is refused with PROJECT_LOCKED
        second = steps["second_writer_open"]
        self.assertEqual(second["outcome"], "project_locked")
        self.assertFalse(second["returned"])
        self.assertEqual(second["error"]["code"], "PROJECT_LOCKED")
        self.assertEqual(second["error"]["exit_code"], 2)
        self.assertEqual(second["stage"], "session")
        self.assertEqual(second["exit_code"], 2)
        self.assertTrue(second["holder_same_session"])
        self.assertTrue(second["holder_is_daemon"])
        self.assertEqual(second["holder"]["session_id"],
                         steps["open"]["session_id"])
        self.assertEqual(second["holder"]["pid"], 5000)
        self.assertIn("session_id", second["remediation"])
        self.assertTrue(second["ok"])
        self.assertEqual(second["sessions"], [steps["open"]["session_id"]])
        self.assertEqual(second["lock_count"], 1)
        # explicit re-attach by session_id returns the same session
        reattach = steps["reattach_open"]
        self.assertTrue(reattach["returned"])
        self.assertTrue(reattach["same_session"])
        self.assertEqual(reattach["session_id"], steps["open"]["session_id"])
        self.assertTrue(reattach["ok"])
        # read-only open attaches to the live session
        readonly = steps["readonly_attach_open"]
        self.assertTrue(readonly["returned"])
        self.assertTrue(readonly["same_session"])
        self.assertTrue(readonly["ok"])
        self.assertTrue(steps["lock_while_open"]["ok"])
        self.assertEqual(steps["lock_while_open"]["code"], "PROJECT_LOCKED")
        self.assertTrue(steps["lock_while_open"]["holder_is_daemon"])
        self.assertTrue(steps["lock_after_close"]["ok"])
        self.assertEqual(steps["lock_after_close"]["locks_before"], [])
        self.assertTrue(steps["cleanup"]["clean"])
        self.assertTrue(steps["cleanup"]["clean_stop"])
        self.assertEqual(steps["cleanup"]["children_alive"], [])
        self.assertTrue(steps["source_untouched"])
        self.assertEqual(results["source_sha_after"], results["source_sha_before"])
        self.assertFalse(results["copy"]["source_is_copy"])
        self.assertIsNone(results["daemon_after"])
        self.assertEqual(results["locks_after"], [])
        self.assertEqual(results["warnings"], [],
                         "a clean post-fix run must produce no warnings")

    def test_execute_read_failure_fails_verdict(self):
        client = self._client(fail_read=True, save_delay=0.2)
        results = MOD.execute(client, copy=self.copy, source=self.source,
                              run_dir=self.run_dir, n=2, copy_created=True,
                              cleanup_wait=0.2)
        steps = results["steps"]
        self.assertFalse(results["ok"])
        self.assertFalse(steps["reads"]["all_ok"])
        self.assertFalse(steps["reads"]["ok"])
        self.assertFalse(results["verdict"]["reads_ok"])
        self.assertTrue(steps["writers"]["ok"])
        self.assertTrue(steps["cleanup"]["clean_stop"])

    def test_execute_orphan_host_is_forced_clean_but_not_clean_stop(self):
        client = self._client(stop_leaves_host=True, save_delay=0.2)
        results = MOD.execute(client, copy=self.copy, source=self.source,
                              run_dir=self.run_dir, n=1, copy_created=True,
                              cleanup_wait=0.1)
        steps = results["steps"]
        cleanup = steps["cleanup"]
        self.assertFalse(results["ok"])
        self.assertFalse(results["verdict"]["clean_stop"])
        self.assertTrue(cleanup["clean"], cleanup)
        self.assertFalse(cleanup["clean_stop"])
        orphan_pids = {item["pid"] for item in cleanup["orphans_after_stop"]}
        self.assertEqual(orphan_pids, {4242, 4243})
        forced_pids = {item["pid"] for item in cleanup["forced_cleanup"]}
        self.assertEqual(forced_pids, {4242, 4243})
        self.assertFalse(cleanup["host_pid_alive"])
        self.assertEqual(cleanup["children_alive"], [])

    def test_main_writes_results_json_and_uses_only_the_copy(self):
        client = self._client(save_delay=0.2)
        client.copy_path = os.path.join(self.run_dir, "project.gx3")
        before = hashlib.sha256(open(self.source, "rb").read()).hexdigest()
        with mock.patch.object(MOD, "DaemonClient", return_value=client) as ctor:
            code = MOD.main(["--project", self.source, "--run-dir", self.run_dir,
                             "--n", "3"])
        self.assertEqual(code, 0)
        self.assertEqual(ctor.call_count, 1)
        results_path = os.path.join(self.run_dir, "results.json")
        self.assertTrue(os.path.isfile(results_path))
        with open(results_path, encoding="utf-8") as handle:
            results = json.load(handle)
        self.assertTrue(results["ok"], results.get("verdict"))
        self.assertEqual(results["script"], "live_daemon_contention.py")
        self.assertEqual(results["args"]["n"], 3)
        self.assertEqual(results["steps"]["reads"]["n"], 3)
        self.assertEqual(results["steps"]["reads"]["kinds"], ["info", "list"])
        self.assertTrue(results["copy"]["created"])
        self.assertEqual(results["copy"]["copy"], client.copy_path)
        self.assertTrue(os.path.isfile(client.copy_path))
        self.assertTrue(results["steps"]["source_untouched"])
        self.assertFalse(results["steps"]["cleanup"]["clean_stop"] is False)
        self.assertEqual(
            hashlib.sha256(open(self.source, "rb").read()).hexdigest(), before)

    def test_main_uses_an_operator_prepared_copy_in_place(self):
        prepared = os.path.join(self.run_dir, "project.gx3")
        client = self._client(save_delay=0.2)
        client.copy_path = prepared
        with mock.patch.object(MOD, "DaemonClient", return_value=client):
            code = MOD.main(["--project", prepared, "--run-dir", self.run_dir,
                             "--n", "2"])
        self.assertEqual(code, 0)
        with open(os.path.join(self.run_dir, "results.json"),
                  encoding="utf-8") as handle:
            results = json.load(handle)
        self.assertTrue(results["ok"], results.get("verdict"))
        self.assertFalse(results["copy"]["created"])
        self.assertTrue(results["copy"]["source_is_copy"])
        self.assertEqual(results["copy"]["copy"], prepared)
        self.assertTrue(results["steps"]["source_untouched"])

    def test_main_blocks_on_missing_source_without_starting_a_daemon(self):
        missing = os.path.join(self.tmp, "missing.gx3")
        run_dir = os.path.join(self.tmp, "blocked_run")
        with mock.patch.object(MOD, "DaemonClient") as ctor:
            code = MOD.main(["--project", missing, "--run-dir", run_dir])
        self.assertEqual(code, 2)
        ctor.assert_not_called()
        with open(os.path.join(run_dir, "results.json"),
                  encoding="utf-8") as handle:
            results = json.load(handle)
        self.assertIn("source project missing", results["blocked"])
        self.assertFalse(os.path.exists(os.path.join(run_dir, "project.gx3")))


if __name__ == "__main__":
    unittest.main()
