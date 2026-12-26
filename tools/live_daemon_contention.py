"""Live daemon contention driver (U-16, M2): queue fairness + writer contention.

Runs against a **copy** of a project on the real hidden GX host owned by the
session daemon (``gx3d``).  The source project named by ``--project`` is only
read (copied into the run directory) and never opened; the copy is what the
session opens.  The driver never touches a real PLC.

Phases
------
1. start the daemon (one host; host pid recorded), open one writable session on
   ``<run-dir>/project.gx3`` and record the per-project lock;
2. ``--n`` concurrent read calls (``info`` / ``list`` alternating): all must
   answer, per-call latency is recorded, and every host pid seen (open row,
   ping, list) must be the same single host / same daemon;
3. two concurrent WRITING calls (``save`` with distinct run dirs) on the same
   project/session: both must commit, serialised by the daemon's global host
   lock (queue fairness), with distinct receipts forming a chain; a ping
   poller records that the per-call ``inflight`` map shows the running AND the
   queued writer while they are active;
3b. timed-out call semantics: a ``save`` issued with a tiny per-op timeout
   answers HOST_TIMEOUT / exit 124 / outcome_unknown with session state
   ``unknown``; the late completion is recorded in ``recovered_after_timeout``
   (that field is reserved for it) but the state STAYS ``unknown`` until a
   following successful ``info`` call moves it to ``open``; a queued call that
   was skipped is recorded in ``skipped_calls`` and never overwrites the late
   completion;
4. a second WRITE open of the same project must be refused with
   ``PROJECT_LOCKED`` (stage ``session``, exit 2, holder = this session/daemon,
   remediation text), an explicit re-attach carrying ``session_id`` returns
   the same session, a read-only open attaches to the live session, and a live
   foreign-process lock contender is refused with ``PROJECT_LOCKED`` while the
   lock is held by the daemon;
5. close all, probe the lock again (must be acquirable), stop the daemon and
   check that no daemon/host/GX-child process, registry entry or lock file is
   left; anything still alive is terminated strictly by the PIDs recorded here
   and reported as ``clean_stop=false``.

Semantics this driver tests (``gxw3ctl/session.py``, after the U-16 fixes)
-------------------------------------------------------------------------
* Within one daemon, a second **write** ``open`` for a canonical path that
  already has a live write session raises ``PROJECT_LOCKED`` (EXIT_REFUSED,
  stage ``session``, details.holder = holder session_id/pid, remediation
  "project_close first or reuse the existing session_id").  Read-only opens
  and explicit re-attaches (``session_id`` on ``open``) do not take a second
  write slot.  A live foreign holder of the per-project lock file is still
  refused by ``acquire_lock`` (that is the lock-probe subprocess).
* Concurrent ``call`` requests on ONE session are serialised by the daemon's
  global host lock and both execute/commit; two concurrent ``save`` calls are
  queue fairness, not writer contention (writer refusal happens at ``open``).
* ``row["inflight"]`` is a call_id-keyed dict of every active call with
  ``phase`` ``queued`` (waiting for the global lock) or ``running``; ping,
  list and the registry copy in daemon.json all show it.  A timeout marks
  only its own call ``timed_out``; a call still queued when its caller times
  out is NOT executed afterwards and is recorded in ``row["skipped_calls"]``
  ({method, at, error: None, call_id, skipped: True, reason: "timeout"}).
  ``recovered_after_timeout`` holds ONLY the late completion of the timed-out
  running call; a skipped queued call never overwrites it (t38 R1).
* ``close_session`` marks the row ``closed`` under the global lock before the
  project is closed/lock released, so a queued call is refused (SESSION_ERROR,
  exit 1, reason ``session_closed``, executed=False) and never executes after
  close (t38 R2); a running call keeps its normal wait/timeout semantics.
* Session state: ``open`` / ``in_flight`` / ``unknown`` (and ``closed`` on the
  removed row).  A timeout (or an OUTCOME_UNKNOWN/HOST_TIMEOUT result) leaves
  ``unknown``; a late completion records ``recovered_after_timeout`` but does
  not clear ``unknown`` -- only a subsequent successful call moves the session
  back to ``open``.
* A save also runs ``cold_reopen`` (a transient extra host per save, existing
  save contract); the single-host checks concern the daemon's session host.

Run via ``gx3ctl.ps1`` with ``GX3CTL_ENTRY`` set to this file (the daemon must
own its host; ``GXW3HOST_PORT`` is dropped), e.g.::

    $env:GX3CTL_ENTRY = (Resolve-Path .\\tools\\live_daemon_contention.py)
    powershell -NoProfile -ExecutionPolicy Bypass -File .\\gx3ctl.ps1 `
        --run-dir tests\\work\\live_daemon_contention\\<stamp>

The default ``--project`` is the compiled copy-project source used by the
round-4 live runs (``tests/work/live_e2/20261226T153824/two_stage_prm.gx3``).
Results go to ``<run-dir>/results.json``; exit 0 only when the gating checks
in ``results["verdict"]`` pass.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import host as host_mod, session, state  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402

SCRIPT_NAME = "live_daemon_contention.py"
WORK_ROOT = os.path.join(ROOT, "tests", "work", "live_daemon_contention")
DEFAULT_PROJECT = os.path.join(ROOT, "tests", "work", "live_e2",
                               "20261226T153824", "two_stage_prm.gx3")
DEFAULT_N = 5
READ_KINDS = ("info", "list")
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2
WRITE_SOCKET_TIMEOUT = 300.0
CLEANUP_WAIT = 15.0
TIMEOUT_PROBE_SLICE = 0.05
TIMEOUT_PROBE_WAIT = 180.0
PING_WINDOW_MARGIN = 0.05
# receipts round duration_s to 1 ms; 5 ms slack keeps back-to-back serialised
# saves from looking overlapping while a real overlap (seconds) still shows.
RECEIPT_WINDOW_EPS = 0.005
MAX_PINGS = 4000

# Semantics verified against gxw3ctl/session.py (post-U-16 fixes).
CODE_NOTES = (
    {"id": "writer-contention",
     "assumption": "a second writer for the same project is refused with "
                   "PROJECT_LOCKED; two concurrent calls on one session "
                   "serialise (queue fairness) and both commit",
     "reality": "open_session refuses a second write-mode open for a canonical "
                "path that already has a live write session in this daemon "
                "with PROJECT_LOCKED (stage session, EXIT_REFUSED, details "
                "holder session_id/pid + remediation). Explicit re-attach by "
                "session_id, read-only opens and the foreign-process lock "
                "holder check behave as documented.",
     "evidence": ["gxw3ctl/session.py open_session (writer-2 PROJECT_LOCKED)",
                  "gxw3ctl/session.py _handle_call global lock serialisation"]},
    {"id": "per-call-inflight",
     "assumption": "ping/list/registry show every queued and running call, and "
                   "a timeout marks only its own call",
     "reality": "row['inflight'] is a call_id-keyed dict with phase "
                "'queued'/'running'; a timed-out queued call is skipped when "
                "it would otherwise start after its caller got HOST_TIMEOUT "
                "and is recorded in skipped_calls; recovered_after_timeout "
                "holds only the late completion of the timed-out running call.",
     "evidence": ["gxw3ctl/session.py _handle_call / _run_call / handle(ping)",
                  "gxw3ctl/session.py _record_recovery / _record_skip"]},
    {"id": "close-queued-calls",
     "assumption": "closing a session stops queued calls from running",
     "reality": "close_session marks the row closed under the global lock "
                "before project.close()/release_lock; a worker that dequeues "
                "afterwards refuses with SESSION_ERROR (reason session_closed, "
                "executed=False) without touching the project, and a running "
                "call keeps its wait/timeout semantics.",
     "evidence": ["gxw3ctl/session.py close_session / _run_call"]},
    {"id": "state-after-timeout",
     "assumption": "a timed-out call leaves the session state unknown until a "
                   "successful call",
     "reality": "state stays 'unknown' after a late completion (the recovery "
                "marker is recorded) and only a subsequent successful call "
                "moves it to 'open'.",
     "evidence": ["gxw3ctl/session.py _settle_after_completion"]},
    {"id": "lock-holder-row",
     "assumption": "the lock file records which session holds the project",
     "reality": "open_session calls acquire_lock(path, None), so the lock-file "
                "holder row has session_id=null; the pid is the daemon pid "
                "(the PROJECT_LOCKED refusal for a second write open names the "
                "holder session_id in its error details instead).",
     "evidence": ["gxw3ctl/session.py acquire_lock",
                  "gxw3ctl/session.py open_session"]},
    {"id": "cold-reopen-host",
     "assumption": "the daemon keeps a single host process for the session",
     "reality": "true for daemon-served reads/writes, but each save also runs "
                "cold_reopen, which spawns a transient verification host "
                "(existing save contract, not a second session host).",
     "evidence": ["gxw3ctl/commit.py:_persist_verify -> session.cold_reopen"]},
)


# ---------------------------------------------------------------------------
# Pure helpers (offline-tested)
# ---------------------------------------------------------------------------
def positive_int(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("must be an integer: %r" % (value,))
    if number < 1:
        raise argparse.ArgumentTypeError("must be >= 1: %r" % (value,))
    return number


def build_parser():
    parser = argparse.ArgumentParser(
        prog=SCRIPT_NAME,
        description="Live daemon contention driver (U-16): concurrent reads, "
                    "two concurrent writers, per-project lock probe and clean "
                    "stop, on a COPY of the project.")
    parser.add_argument(
        "--run-dir", default=None,
        help="work/result directory (default: "
             "tests/work/live_daemon_contention/<timestamp>)")
    parser.add_argument(
        "--project", default=DEFAULT_PROJECT,
        help="source project copied into the run dir (default: %(default)s); "
             "the source is never opened or modified, only the copy is")
    parser.add_argument(
        "--n", type=positive_int, default=DEFAULT_N,
        help="number of concurrent read calls, info/list alternating "
             "(default: %(default)s)")
    return parser


def parse_args(argv=None):
    return build_parser().parse_args(argv)


def default_run_dir(root=None, stamp=None):
    root = root or ROOT
    stamp = stamp or time.strftime("%Y%m%dT%H%M%S")
    return os.path.join(root, "tests", "work", "live_daemon_contention", stamp)


def copy_project(source, run_dir, name="project.gx3"):
    """Copy ``source`` to ``<run_dir>/<name>``; returns ``(copy_path, created)``.

    When ``source`` already is that path (an operator-prepared copy inside the
    run dir) nothing is copied and ``created`` is False.
    """
    source = os.path.abspath(source)
    run_dir = os.path.abspath(run_dir)
    copy = os.path.join(run_dir, name)
    os.makedirs(run_dir, exist_ok=True)
    if os.path.normcase(source) == os.path.normcase(os.path.abspath(copy)):
        return copy, False
    shutil.copy2(source, copy)
    return copy, True


def exc_info(exc):
    return {"code": getattr(exc, "code", None),
            "exit_code": getattr(exc, "exit_code", None),
            "stage": getattr(exc, "stage", None),
            "message": str(exc)[:400],
            "details": getattr(exc, "details", None),
            "receipt": getattr(exc, "receipt", None),
            "run_id": getattr(exc, "run_id", None)}


def latency_stats(values):
    vals = sorted(float(v) for v in values if v is not None)
    if not vals:
        return {"count": 0, "min": None, "max": None, "mean": None, "median": None}
    mid = len(vals) // 2
    median = vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2.0
    return {"count": len(vals), "min": round(vals[0], 1), "max": round(vals[-1], 1),
            "mean": round(sum(vals) / len(vals), 1), "median": round(median, 1)}


def read_plan(n):
    return [{"i": i, "kind": READ_KINDS[i % len(READ_KINDS)]} for i in range(int(n))]


def read_report(rows, n, *, expected_host_pid, observed_host_pids, daemon_pid,
                daemon_pids):
    ordered = sorted(rows, key=lambda r: r.get("i", 0))
    per_call = [{k: r.get(k) for k in ("i", "kind", "ok", "ms", "host_pid", "error")
                 if k in r} for r in ordered]
    returned = len(ordered)
    all_ok = returned == int(n) and all(r.get("ok") for r in ordered)
    host_pids = sorted({p for p in observed_host_pids if p is not None})
    single_host = bool(expected_host_pid) and host_pids == [expected_host_pid]
    seen_daemons = sorted({p for p in daemon_pids if p is not None})
    single_daemon = bool(daemon_pid) and seen_daemons == [daemon_pid]
    return {"n": int(n), "returned": returned, "all_ok": bool(all_ok),
            "kinds": sorted({r.get("kind") for r in ordered if r.get("kind")}),
            "latency_ms": latency_stats([r.get("ms") for r in ordered]),
            "per_call": per_call, "expected_host_pid": expected_host_pid,
            "host_pids": host_pids, "single_host": bool(single_host),
            "daemon_pid": daemon_pid, "daemon_pids": seen_daemons,
            "single_daemon": bool(single_daemon),
            "ok": bool(all_ok and single_host and single_daemon)}


def intervals_disjoint(intervals, eps=1e-6):
    ordered = sorted((float(start), float(end)) for start, end in intervals)
    return all(ordered[i + 1][0] >= ordered[i][1] - eps
               for i in range(len(ordered) - 1))


def receipt_chain(rows, copy_sha_after):
    """The last committed receipt's ``after.file_sha256`` must be the copy sha."""
    committed = [r for r in rows if r.get("ok") and r.get("receipt_summary")]
    if not committed:
        return {"ok": False, "receipt_count": 0, "reason": "no committed receipt",
                "copy_sha_after": copy_sha_after, "last_after_sha256": None,
                "last_run_id": None}
    last = max(committed, key=lambda r: r.get("ended_at") or 0)
    summary = last.get("receipt_summary") or {}
    after = (summary.get("after") or {}).get("file_sha256")
    return {"receipt_count": len(committed), "last_run_id": summary.get("run_id"),
            "last_after_sha256": after, "copy_sha_after": copy_sha_after,
            "ok": bool(after) and after == copy_sha_after}


def writer_execution_windows(rows):
    """Execution windows inside the daemon, derived from the write receipts.

    A caller-side ``started_at``/``ended_at`` pair includes the time the call
    spent waiting on the daemon's global lock, so queued writers' call windows
    overlap by design.  ``Pipeline.started`` is taken *after* the lock is
    acquired; the receipt is built at the end and ``duration_s`` covers that
    inside-the-lock span, so ``[receipt_mtime - duration_s, receipt_mtime]``
    is the window in which the host op actually ran.
    """
    windows = []
    for row in rows:
        summary = row.get("receipt_summary") or {}
        start = summary.get("exec_started_at")
        end = summary.get("exec_ended_at")
        if start is not None and end is not None:
            windows.append((float(start), float(end)))
    return windows


def classify_writers(rows, copy_sha_after=None):
    """Classify two concurrent writer calls on ONE session.

    Expected outcome (U-16 queue fairness): ``both_committed_serialized`` --
    the daemon's global host lock serialises the two calls and both commit,
    with distinct receipts.  ``one_committed_one_project_locked`` is NOT the
    expected path for two calls on the same session; writer-2 refusal is
    tested at the second write ``open`` (``second_writer_open``).  Both
    committing *overlapping* would mean the global lock failed.  Serialisation
    is judged on the receipt execution windows when every writer has a
    committed receipt with ``duration_s``/mtime; caller-side call windows
    (which include lock wait and therefore overlap) are only the fallback.
    """
    ordered = sorted(rows, key=lambda r: r.get("started_at") or 0)
    committed = []
    locked = []
    other_errors = []
    for row in ordered:
        if row.get("ok") and row.get("outcome") == "committed":
            committed.append(row)
        elif not row.get("ok") and (row.get("error") or {}).get("code") == "PROJECT_LOCKED":
            locked.append(row)
        elif not row.get("ok"):
            error = row.get("error") or {}
            other_errors.append({"label": row.get("label"),
                                 "code": error.get("code"),
                                 "message": error.get("message")})
    call_intervals = [(r.get("started_at"), r.get("ended_at")) for r in ordered
                      if r.get("started_at") is not None
                      and r.get("ended_at") is not None]
    call_serialized = (intervals_disjoint(call_intervals)
                       if len(call_intervals) > 1 else bool(call_intervals))
    exec_intervals = writer_execution_windows(ordered)
    if len(ordered) > 1 and len(exec_intervals) == len(ordered):
        serialization_basis = "receipts"
        serialized = intervals_disjoint(exec_intervals, eps=RECEIPT_WINDOW_EPS)
    else:
        serialization_basis = "call-windows" if len(call_intervals) > 1 else "none"
        serialized = bool(call_serialized) if serialization_basis != "none" else False
    if len(ordered) >= 2 and len(committed) == len(ordered) and not locked and not other_errors:
        outcome = "both_committed_serialized" if serialized else "both_committed_overlapping"
    elif len(committed) == 1 and len(locked) == 1 and not other_errors:
        outcome = "one_committed_one_project_locked"
    elif not committed:
        outcome = "none_committed"
    else:
        outcome = "mixed"
    matches_design = outcome == "both_committed_serialized"
    report = {"n": len(ordered), "outcome": outcome, "committed": len(committed),
              "project_locked": len(locked), "other_errors": other_errors,
              "call_serialized": bool(call_serialized),
              "serialization_basis": serialization_basis,
              "serialized": bool(serialized),
              "execution_windows": [{"label": r.get("label"),
                                      "started_at": s, "ended_at": e}
                                     for r, (s, e) in zip(ordered, exec_intervals)]
              if len(exec_intervals) == len(ordered) else [],
              "matches_daemon_design": matches_design,
              "matches_spec_wording": matches_design,
              "rows": ordered, "ok": bool(matches_design)}
    if copy_sha_after is not None:
        chain = receipt_chain(ordered, copy_sha_after)
        report["receipt_chain"] = chain
        report["ok"] = bool(report["ok"] and chain.get("ok"))
    return report


def _ping_calls(ping):
    """All calls reported by a ping sample (per-call inflight dicts)."""
    calls = []
    for entry in ping.get("inflight") or []:
        raw = entry.get("inflight")
        if isinstance(raw, dict):
            for call_id, call in raw.items():
                if isinstance(call, dict):
                    calls.append(dict(call, call_id=call.get("call_id", call_id)))
    return calls


def inflight_visibility(pings, writers):
    """Summarise ping answers polled while writer calls were active.

    Post-fix contract: while a writer call is active, ping must show at least
    one call in the per-call ``inflight`` map; with two concurrent writers on
    one session the second is queued behind the global lock, so the map shows
    TWO calls (one running, one queued) at some point -- ``max_calls`` >= 2 and
    a ``queued`` phase observed.  ``ok`` requires all of that, no missing
    samples and no ping errors.
    """
    rows = [w for w in writers
            if w.get("started_at") is not None and w.get("ended_at") is not None]
    samples = len(pings)
    errors = 0
    all_pong = True
    max_ms = 0.0
    max_calls = 0
    queued_seen = 0
    active_samples = 0
    missing = 0
    missing_examples = []
    for ping in pings:
        if ping.get("error"):
            errors += 1
            all_pong = False
            continue
        if not ping.get("pong"):
            all_pong = False
        calls = _ping_calls(ping)
        count = len(calls)
        max_calls = max(max_calls, count)
        if any(c.get("phase") == "queued" for c in calls):
            queued_seen += 1
        max_ms = max(max_ms, float(ping.get("ms") or 0.0))
        at = ping.get("at")
        done_at = ping.get("done_at") or at
        # A sample counts as "while a writer is active" only when the whole
        # ping round trip sits inside the writer window with a small margin,
        # so a sample racing the writer's start/finish boundary is not
        # mistaken for a missing inflight entry.
        active = [w.get("label") for w in rows
                  if at is not None and done_at is not None
                  and w["started_at"] + PING_WINDOW_MARGIN <= at
                  and done_at <= w["ended_at"] - PING_WINDOW_MARGIN]
        if active:
            active_samples += 1
            if count == 0:
                missing += 1
                if len(missing_examples) < 5:
                    missing_examples.append({"t": ping.get("t"), "active": active})
    multi_ok = len(rows) < 2 or max_calls >= 2
    queued_ok = len(rows) < 2 or queued_seen >= 1
    return {"samples": samples, "errors": errors, "all_pong": bool(all_pong),
            "max_ms": round(max_ms, 1), "max_calls": max_calls,
            "queued_samples": queued_seen,
            "writer_active_samples": active_samples,
            "inflight_missing_while_writer_active": missing,
            "missing_examples": missing_examples,
            "multi_call_visible": bool(multi_ok),
            "queued_visible": bool(queued_ok),
            "ok": bool(samples > 0 and errors == 0 and all_pong and missing == 0
                       and max_calls >= 1 and multi_ok and queued_ok)}


def timeout_report(observation):
    """Verdict for the timed-out call phase (F3/F4).

    ``observation`` keys: ``timeout_error`` (exc_info of the HOST_TIMEOUT),
    ``samples`` (condensed list rows polled while the late save runs; each
    has ``state``, ``calls`` (list of per-call entries), ``inflight`` bool,
    ``recovered_after_timeout`` and optional ``skipped_calls``), ``post_call``
    ({"ok": bool, ...}) and ``final_row`` ({"state", "inflight"}).  Expected:
    exit 124 / outcome_unknown / session_state unknown; the timed-out call is
    visible in the per-call inflight map with ``timed_out=true``; a sample
    shows state unknown while the call is still in flight; the late completion
    sets ``recovered_after_timeout`` for that save (no error) with no inflight
    left, and the state is STILL unknown at that point; a following successful
    ``info`` call moves it to ``open``.  Skipped queued calls (if any) appear
    in ``skipped_calls`` and must never stand in for / overwrite the late
    completion (t38 R1); they are reported informationally.
    """
    obs = observation or {}
    err = obs.get("timeout_error") or {}
    details = err.get("details") or {}
    samples = obs.get("samples") or []
    post = obs.get("post_call") or {}
    final = obs.get("final_row") or {}
    timeout_ok = bool(
        err.get("code") == "HOST_TIMEOUT" and err.get("exit_code") == 124
        and details.get("outcome") == "outcome_unknown"
        and details.get("session_state") == "unknown"
        and details.get("leave_state") == {"modified": "unknown",
                                           "compiled": "unknown"})
    timed_out_calls = [c for s in samples for c in (s.get("calls") or [])
                       if c.get("timed_out")]
    inflight_timed_out_seen = any(
        c.get("method") == "save" and c.get("timed_out")
        for c in timed_out_calls)
    unknown_while_inflight = any(
        s.get("state") == "unknown" and s.get("inflight") for s in samples)
    recovered = [s for s in samples if s.get("recovered_after_timeout")]
    first_recovery = recovered[0] if recovered else {}
    recovery = first_recovery.get("recovered_after_timeout") or {}
    recovery_ok = bool(
        recovery and recovery.get("method") == "save"
        and recovery.get("error") is None
        and not recovery.get("skipped"))
    unknown_at_recovery = bool(first_recovery) and \
        first_recovery.get("state") == "unknown" and \
        not first_recovery.get("inflight")
    post_ok = bool(post.get("ok"))
    final_open = bool(
        final.get("state") == "open" and not final.get("inflight"))
    skipped_records = [dict(rec) for s in samples
                       for rec in (s.get("skipped_calls") or [])]
    ok = bool(timeout_ok and inflight_timed_out_seen and unknown_while_inflight
              and recovery_ok and unknown_at_recovery and post_ok and final_open)
    report = {
        "timeout_error": err, "timeout_ok": timeout_ok,
        "inflight_timed_out_seen": bool(inflight_timed_out_seen),
        "unknown_while_inflight": bool(unknown_while_inflight),
        "recovery": recovery or None, "recovery_ok": recovery_ok,
        "unknown_at_recovery": bool(unknown_at_recovery),
        "post_call": post, "post_call_ok": post_ok,
        "final_row": final, "final_open": final_open,
        "skipped_calls": skipped_records,
        "samples": len(samples), "ok": ok}
    if obs.get("late_receipt") is not None:
        report["late_receipt"] = obs["late_receipt"]
    return report


def lock_probe_report(probe, *, expect_acquired, daemon_pid=None, lock_path=None,
                      locks_before=None, locks_after=None):
    probe = probe or {}
    acquired = probe.get("acquired")
    code = probe.get("code")
    holder = probe.get("holder")
    report = {"expect_acquired": bool(expect_acquired), "acquired": acquired,
              "code": code, "holder": holder, "lock_path": lock_path,
              "locks_before": locks_before, "locks_after": locks_after}
    if probe.get("error"):
        report["error"] = probe["error"]
    if expect_acquired:
        report["ok"] = bool(acquired is True
                            and (locks_before is None or len(locks_before) == 0))
    else:
        holder_pid = (holder or {}).get("pid") if isinstance(holder, dict) else None
        report["holder_pid"] = holder_pid
        report["holder_is_daemon"] = bool(daemon_pid) and holder_pid == daemon_pid
        report["ok"] = bool(acquired is False and code == "PROJECT_LOCKED"
                            and (locks_before is None or len(locks_before) >= 1)
                            and (daemon_pid is None or report["holder_is_daemon"]))
    return report


def cleanup_report(*, daemon_after, raw_daemon_after, locks_after,
                   daemon_pid_alive, host_pid_alive, children_alive,
                   orphans_after_stop=(), forced_cleanup=()):
    orphans = list(orphans_after_stop)
    forced = list(forced_cleanup)
    registry_clean = daemon_after is None and raw_daemon_after is None
    locks_clean = not locks_after
    processes_clean = not (daemon_pid_alive or host_pid_alive or children_alive)
    clean = bool(registry_clean and locks_clean and processes_clean)
    clean_stop = bool(clean and not orphans and not forced)
    return {"clean": clean, "clean_stop": clean_stop,
            "registry_clean": registry_clean, "locks_clean": locks_clean,
            "processes_clean": processes_clean,
            "daemon_pid_alive": bool(daemon_pid_alive),
            "host_pid_alive": bool(host_pid_alive),
            "children_alive": list(children_alive),
            "orphans_after_stop": orphans, "forced_cleanup": forced,
            "daemon_after": daemon_after, "raw_daemon_after": raw_daemon_after,
            "locks_after": list(locks_after)}


def build_verdict(steps):
    reads = steps.get("reads") or {}
    writers = steps.get("writers") or {}
    visibility = writers.get("ping_visibility") or {}
    second = steps.get("second_writer_open") or {}
    reattach = steps.get("reattach_open") or {}
    readonly_attach = steps.get("readonly_attach_open") or {}
    timeout = steps.get("timeout_semantics") or {}
    lock_open = steps.get("lock_while_open") or {}
    lock_closed = steps.get("lock_after_close") or {}
    cleanup = steps.get("cleanup") or {}
    checks = {
        "reads_ok": bool(reads.get("ok")),
        "single_host": bool(reads.get("single_host")),
        "single_daemon": bool(reads.get("single_daemon")),
        "writers_ok": bool(writers.get("ok")),
        "inflight_visible": bool(visibility.get("ok")),
        "second_writer_locked": bool(second.get("ok")),
        "reattach_ok": bool(reattach.get("ok")),
        "readonly_attach_ok": bool(readonly_attach.get("ok")),
        "timeout_semantics": bool(timeout.get("ok")),
        "lock_held_while_open": bool(lock_open.get("ok")),
        "lock_released_after_close": bool(lock_closed.get("ok")),
        "clean_stop": bool(cleanup.get("clean") and cleanup.get("clean_stop")),
        "source_untouched": bool(steps.get("source_untouched")),
    }
    return {**checks, "ok": all(checks.values())}


def collect_warnings(steps):
    """Non-gating anomalies; a clean post-fix run produces no warnings."""
    warnings = []
    writers = steps.get("writers") or {}
    visibility = writers.get("ping_visibility") or {}
    missing = visibility.get("inflight_missing_while_writer_active") or 0
    if missing:
        warnings.append(
            "ping/list showed no inflight call in %d samples taken while a writer "
            "call was active; the per-call inflight map should list the running "
            "and queued writers" % missing)
    if writers and writers.get("outcome") not in (None, "both_committed_serialized"):
        warnings.append(
            "two concurrent save calls on one session ended as %r (expected "
            "both_committed_serialized: the global lock serialises them and "
            "both commit)" % writers.get("outcome"))
    second = steps.get("second_writer_open") or {}
    if second and second.get("outcome") != "project_locked":
        warnings.append(
            "a second write-mode open of the same project ended as %r, not "
            "PROJECT_LOCKED (holder session %s)"
            % (second.get("outcome"), second.get("session_id")))
    timeout = steps.get("timeout_semantics") or {}
    if timeout and not timeout.get("ok"):
        warnings.append(
            "timed-out call semantics did not match the contract "
            "(see steps.timeout_semantics)")
    return warnings


def receipt_summary(path):
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            rec = json.load(handle)
    except (OSError, ValueError):
        return None
    cold = rec.get("cold_reopen") or {}
    summary = {"op": rec.get("op"), "outcome": rec.get("outcome"),
               "run_id": rec.get("run_id"), "before": rec.get("before"),
               "after": rec.get("after"),
               "cold_reopen": {k: cold.get(k) for k in ("ok", "diff", "errors")},
               "checks_ok": all(c.get("ok") for c in (rec.get("checks") or [])),
               "path": path}
    try:
        duration = float(rec.get("duration_s"))
        mtime = os.path.getmtime(path)
    except (TypeError, ValueError, OSError):
        duration = None
    if duration is not None:
        summary["duration_s"] = round(duration, 3)
        summary["exec_ended_at"] = mtime
        summary["exec_started_at"] = mtime - duration
    return summary


# ---------------------------------------------------------------------------
# Real daemon adapter + foreign-process lock probe
# ---------------------------------------------------------------------------
_LOCK_PROBE_SOURCE = r"""
import json
import sys

sys.path.insert(0, sys.argv[1])
from gxw3ctl import session
from gxw3ctl.errors import Gx3Error

path = sys.argv[2]
try:
    lock = session.acquire_lock(path, "contender")
except Gx3Error as exc:
    print(json.dumps({"acquired": False, "code": exc.code,
                      "exit_code": exc.exit_code,
                      "holder": (exc.details or {}).get("holder"),
                      "message": exc.message}))
else:
    session.release_lock(path)
    print(json.dumps({"acquired": True, "lock": lock}))
"""


def probe_lock(path, timeout=60.0):
    """Attempt the per-project lock from a real second process.

    Returns ``{"acquired": True, ...}`` (lock taken and released again) or
    ``{"acquired": False, "code": "PROJECT_LOCKED", "holder": ...}``.
    """
    env = dict(os.environ)
    env["PYTHONPATH"] = ROOT + (os.pathsep + env["PYTHONPATH"]
                                if env.get("PYTHONPATH") else "")
    env.setdefault("PYTHONUTF8", "1")
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _LOCK_PROBE_SOURCE, ROOT, os.path.abspath(path)],
            capture_output=True, text=True, timeout=timeout, env=env, cwd=ROOT)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"acquired": None,
                "error": {"type": type(exc).__name__, "message": str(exc)[:300]}}
    lines = [line for line in (proc.stdout or "").splitlines() if line.strip()]
    if proc.returncode != 0 or not lines:
        return {"acquired": None,
                "error": {"returncode": proc.returncode,
                          "stderr": (proc.stderr or "")[-500:]}}
    try:
        probe = json.loads(lines[-1])
    except ValueError:
        return {"acquired": None,
                "error": {"returncode": proc.returncode,
                          "stdout": (proc.stdout or "")[-500:]}}
    probe["returncode"] = proc.returncode
    return probe


def _raw_daemon():
    path = session.daemon_path()
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


class DaemonClient:
    """Thin adapter over ``gxw3ctl.session`` (replaceable in offline tests)."""

    def start(self, idle_timeout=240.0):
        return session.start_daemon(idle_timeout=idle_timeout)

    def request(self, payload, timeout=None):
        return session.request(payload, timeout=timeout)

    def stop(self):
        return session.stop_daemon()

    def read_daemon(self):
        return session.read_daemon()

    def raw_daemon(self):
        return _raw_daemon()

    def locks(self):
        try:
            return sorted(os.listdir(session.locks_dir()))
        except OSError:
            return []

    def lock_path(self, path):
        return session._lock_path(path)

    def alive(self, pid):
        return bool(pid) and bool(session._pid_alive(pid))

    def child_pids(self, pid):
        return list(host_mod._child_pids(pid))

    def terminate(self, pid):
        return bool(host_mod._terminate_pid(pid))

    def lock_probe(self, path):
        return probe_lock(path)


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------
def _flush(path, results):
    if not path:
        return
    try:
        state.write_json(path, results)
    except OSError:
        pass


def _state_snapshot(client):
    snapshot = {}
    try:
        ping = client.request({"op": "ping"}, timeout=10.0)
        snapshot["ping"] = {k: ping.get(k) for k in
                            ("pong", "pid", "sessions", "host_pid", "inflight")}
    except Exception as exc:  # noqa: BLE001
        snapshot["ping_error"] = exc_info(exc)
    try:
        lst = client.request({"op": "list"}, timeout=10.0)
        snapshot["list"] = {
            "host_pid": lst.get("host_pid"),
            "sessions": [{"session_id": s.get("session_id"), "state": s.get("state"),
                          "host_pid": s.get("host_pid"),
                          "has_inflight": bool(s.get("inflight"))}
                         for s in (lst.get("sessions") or [])]}
    except Exception as exc:  # noqa: BLE001
        snapshot["list_error"] = exc_info(exc)
    try:
        snapshot["locks"] = client.locks()
    except Exception:  # noqa: BLE001
        snapshot["locks"] = []
    return snapshot


def _timeout_phase(client, session_id, run_dir, *, slice_s=0.05,
                   wait_s=TIMEOUT_PROBE_WAIT, poll_s=0.1):
    """Issue a save with a tiny per-op timeout and observe the state machine.

    Returns the observation consumed by ``timeout_report``.  The late save
    keeps the global host lock while it runs, so ``list`` polling sees the
    timed-out call (state unknown, inflight timed_out) until the late
    completion records ``recovered_after_timeout``; the state must stay
    ``unknown`` there.  A following successful ``info`` call reopens it.
    """
    write_dir = os.path.join(run_dir, "write_timeout")
    observation = {"write_dir": write_dir, "samples": [], "post_call": {},
                   "final_row": {}, "timeout_error": None}
    try:
        data = client.request(
            {"op": "call", "session_id": session_id, "method": "save",
             "timeout": slice_s, "kwargs": {"run_dir": write_dir}},
            timeout=30.0)
    except Exception as exc:  # noqa: BLE001
        observation["timeout_error"] = exc_info(exc)
    else:
        observation["unexpected_result"] = {
            "outcome": data.get("outcome") if isinstance(data, dict) else None}
    samples = observation["samples"]
    deadline = time.time() + wait_s
    # Only poll for the late completion when the call actually timed out; a
    # call that answered in time has no recovered_after_timeout to wait for.
    while observation["timeout_error"] is not None:
        try:
            lst = client.request({"op": "list"})
        except Exception as exc:  # noqa: BLE001
            observation["list_error"] = exc_info(exc)
            break
        row = next((s for s in (lst.get("sessions") or [])
                    if s.get("session_id") == session_id), {})
        raw = row.get("inflight")
        calls = [{"call_id": c.get("call_id", cid), "method": c.get("method"),
                  "phase": c.get("phase"), "timed_out": bool(c.get("timed_out"))}
                 for cid, c in (raw.items() if isinstance(raw, dict) else [])
                 if isinstance(c, dict)]
        samples.append({"at": round(time.time(), 3), "state": row.get("state"),
                        "inflight": bool(calls), "calls": calls,
                        "recovered_after_timeout":
                            row.get("recovered_after_timeout"),
                        "skipped_calls": [dict(rec) for rec in
                                          (row.get("skipped_calls") or [])]})
        if not calls and row.get("recovered_after_timeout"):
            break
        if time.time() >= deadline:
            observation["timed_out_waiting"] = True
            break
        time.sleep(poll_s)
    try:
        data = client.request({"op": "call", "session_id": session_id,
                               "method": "info"})
        observation["post_call"] = {
            "ok": True, "error": None,
            "keys": sorted(data) if isinstance(data, dict) else None}
    except Exception as exc:  # noqa: BLE001
        observation["post_call"] = {"ok": False, "error": exc_info(exc)}
    try:
        lst = client.request({"op": "list"})
        row = next((s for s in (lst.get("sessions") or [])
                    if s.get("session_id") == session_id), {})
        raw = row.get("inflight")
        observation["final_row"] = {
            "state": row.get("state"),
            "inflight": bool(raw),
            "recovered_after_timeout": row.get("recovered_after_timeout"),
            "skipped_calls": [dict(rec) for rec in
                              (row.get("skipped_calls") or [])]}
    except Exception as exc:  # noqa: BLE001
        observation["final_list_error"] = exc_info(exc)
    receipt = os.path.join(write_dir, "receipt.json")
    if os.path.isfile(receipt):
        observation["late_receipt"] = receipt_summary(receipt)
    report = timeout_report(observation)
    # keep results.json bounded: first 3 samples + the last (recovery) one
    picked = samples[:3] + [samples[-1]] if len(samples) > 3 else samples
    report["samples_detail"] = [dict(s) for s in picked]
    report["sample_count"] = len(samples)
    if observation.get("late_receipt") is not None:
        report["late_receipt"] = observation["late_receipt"]
    return report


def execute(client, *, copy, source, run_dir, n=DEFAULT_N, copy_created=None,
            idle_timeout=240.0, progress_path=None, cleanup_wait=CLEANUP_WAIT):
    """Run all contention phases with ``client`` and return the results dict."""
    copy = os.path.abspath(copy)
    source = os.path.abspath(source)
    run_dir = os.path.abspath(run_dir)
    results = {"ts": state.now_iso(), "script": SCRIPT_NAME,
               "engine": "GX Works3 1.130.0.1 / FX5U",
               "args": {"n": int(n), "run_dir": run_dir, "source": source,
                        "copy": copy, "idle_timeout": idle_timeout},
               "copy": {"source": source, "copy": copy, "created": copy_created,
                        "source_is_copy": os.path.normcase(source) == os.path.normcase(copy)},
               "source_sha_before": state.sha256_file(source),
               "copy_sha_before": state.sha256_file(copy),
               "code_verification": [dict(item) for item in CODE_NOTES],
               "steps": {}, "warnings": []}
    steps = results["steps"]
    lock_path = client.lock_path(copy)
    host_pid = None
    daemon_pid = None
    host_children = []
    _flush(progress_path, results)
    try:
        results["daemon_before"] = client.read_daemon()
        if results["daemon_before"]:
            try:
                results["pre_stop"] = client.stop()
            except Exception as exc:  # noqa: BLE001
                results["pre_stop_error"] = exc_info(exc)
            results["daemon_before_after_pre_stop"] = client.read_daemon()
        start = client.start(idle_timeout=idle_timeout)
        steps["start"] = {k: start.get(k) for k in
                          ("started", "already_running", "pid", "port", "log", "recovered")
                          if k in start}
        _flush(progress_path, results)

        # --- 1: daemon + open session on the copy --------------------------
        ping0 = client.request({"op": "ping"})
        daemon_pid = ping0.get("pid")
        steps["ping_before_open"] = {k: ping0.get(k) for k in
                                     ("pong", "pid", "sessions", "host_pid",
                                      "idle_timeout")}
        opened = client.request({"op": "open", "path": copy, "readonly": False})
        sid = opened["session_id"]
        host_pid = (opened.get("owner") or {}).get("host_pid")
        steps["open"] = {k: opened.get(k) for k in
                         ("session_id", "project_path", "canonical_path", "sha256",
                          "mode", "owner", "host_pid", "target", "target_binding",
                          "state", "started_at", "readonly")}
        steps["open"]["lock_path"] = lock_path
        steps["open"]["lock_exists"] = os.path.isfile(lock_path)
        steps["open"]["locks"] = client.locks()
        try:
            host_children = list(client.child_pids(host_pid))
        except Exception:  # noqa: BLE001
            host_children = []
        steps["host_processes"] = {
            "daemon_pid": daemon_pid, "host_pid": host_pid,
            "host_pid_alive": client.alive(host_pid),
            "children": [{"pid": pid, "name": name} for pid, name in host_children],
            "gx_like_children": [{"pid": pid, "name": name}
                                 for pid, name in host_children
                                 if "gx" in str(name).lower()]}
        _flush(progress_path, results)

        # --- 2: N concurrent read calls (info / list alternating) ----------
        plan = read_plan(n)
        read_rows = []
        rlock = threading.Lock()

        def _read(index, kind):
            row = {"i": index, "kind": kind}
            started = time.time()
            try:
                if kind == "info":
                    data = client.request({"op": "call", "session_id": sid,
                                           "method": "info"})
                    row["ok"] = True
                    row["data_keys"] = (sorted(data) if isinstance(data, dict)
                                        else None)
                else:
                    data = client.request({"op": "list"})
                    row["ok"] = True
                    row["host_pid"] = data.get("host_pid")
                    row["sessions"] = [s.get("session_id")
                                       for s in (data.get("sessions") or [])]
            except Exception as exc:  # noqa: BLE001
                row["ok"] = False
                row["error"] = exc_info(exc)
            row["ms"] = round((time.time() - started) * 1000.0, 1)
            with rlock:
                read_rows.append(row)

        read_threads = [threading.Thread(target=_read, args=(p["i"], p["kind"]),
                                         name="contention-read-%d" % p["i"],
                                         daemon=True) for p in plan]
        for thread in read_threads:
            thread.start()
        for thread in read_threads:
            thread.join(150.0)
        ping1 = client.request({"op": "ping"})
        list1 = client.request({"op": "list"})
        observed = [r.get("host_pid") for r in read_rows
                    if r.get("host_pid") is not None]
        observed += [ping0.get("host_pid"), ping1.get("host_pid"), opened.get("host_pid")]
        observed += [s.get("host_pid") for s in (list1.get("sessions") or [])]
        steps["reads"] = read_report(
            read_rows, len(plan), expected_host_pid=host_pid,
            observed_host_pids=observed, daemon_pid=daemon_pid,
            daemon_pids=[ping0.get("pid"), ping1.get("pid")])
        steps["reads"]["plan"] = plan
        steps["reads"]["ping_after"] = {k: ping1.get(k) for k in
                                        ("pong", "pid", "sessions", "host_pid")}
        steps["reads"]["list_after"] = {
            "host_pid": list1.get("host_pid"),
            "sessions": [{"session_id": s.get("session_id"), "state": s.get("state"),
                          "host_pid": s.get("host_pid")}
                         for s in (list1.get("sessions") or [])]}
        try:
            children_after = list(client.child_pids(host_pid))
        except Exception:  # noqa: BLE001
            children_after = []
        steps["reads"]["host_children_after"] = [
            {"pid": pid, "name": name} for pid, name in children_after]
        steps["reads"]["gx_like_children_after"] = [
            {"pid": pid, "name": name} for pid, name in children_after
            if "gx" in str(name).lower()]
        _flush(progress_path, results)

        # --- 3: two concurrent WRITING calls on the same project/session ----
        writers = []
        pings = []
        wlock = threading.Lock()
        wbarrier = threading.Barrier(2)
        poll_stop = threading.Event()
        wstart = time.time()

        def _poll():
            count = 0
            while not poll_stop.is_set() and count < MAX_PINGS:
                count += 1
                row = {"at": time.time()}
                started_ms = time.time()
                try:
                    pong = client.request({"op": "ping"}, timeout=5.0)
                    entries = []
                    for x in (pong.get("inflight") or []):
                        raw = x.get("inflight")
                        calls = {}
                        if isinstance(raw, dict):
                            for cid, call in raw.items():
                                if isinstance(call, dict):
                                    calls[cid] = {
                                        "call_id": call.get("call_id", cid),
                                        "method": call.get("method"),
                                        "phase": call.get("phase"),
                                        "timed_out": bool(call.get("timed_out"))}
                        entries.append({"session_id": x.get("session_id"),
                                        "state": x.get("state"),
                                        "inflight": calls})
                    row.update({
                        "t": round(row["at"] - wstart, 3),
                        "done_at": time.time(),
                        "ms": round((time.time() - started_ms) * 1000.0, 1),
                        "pong": pong.get("pong"),
                        "sessions": pong.get("sessions"),
                        "host_pid": pong.get("host_pid"),
                        "inflight": entries})
                except Exception as exc:  # noqa: BLE001
                    row.update({"t": round(row["at"] - wstart, 3),
                                "error": exc_info(exc)})
                with wlock:
                    pings.append(row)
                poll_stop.wait(0.02)

        def _write(label):
            row = {"label": label,
                   "run_dir": os.path.join(run_dir, "write_" + label)}
            try:
                wbarrier.wait(timeout=60.0)
            except threading.BrokenBarrierError as exc:
                row.update({"ok": False, "started_at": None, "ended_at": None,
                            "error": {"code": "BARRIER_BROKEN", "message": str(exc)}})
                with wlock:
                    writers.append(row)
                return
            started = time.time()
            row["started_at"] = started
            try:
                data = client.request(
                    {"op": "call", "session_id": sid, "method": "save",
                     "kwargs": {"run_dir": row["run_dir"]}},
                    timeout=WRITE_SOCKET_TIMEOUT)
                row["ok"] = True
                if isinstance(data, dict):
                    row["outcome"] = data.get("outcome")
                    row["receipt"] = data.get("receipt")
                    row["run_id"] = data.get("run_id")
                    cold = data.get("cold_reopen") or {}
                    row["cold_reopen"] = {"ok": cold.get("ok"), "diff": cold.get("diff")}
                    row["diff_summary"] = data.get("diff_summary")
                    row["checks_ok"] = all(c.get("ok")
                                           for c in (data.get("checks") or []))
                    row["receipt_summary"] = receipt_summary(data.get("receipt"))
                else:
                    row["outcome"] = None
            except Exception as exc:  # noqa: BLE001
                row["ok"] = False
                row["error"] = exc_info(exc)
            row["ended_at"] = time.time()
            row["elapsed_s"] = round(row["ended_at"] - started, 3)
            with wlock:
                writers.append(row)

        poll_thread = threading.Thread(target=_poll, name="contention-ping",
                                       daemon=True)
        poll_thread.start()
        write_threads = [threading.Thread(target=_write, args=(label,),
                                          name="contention-write-" + label,
                                          daemon=True)
                         for label in ("a", "b")]
        for thread in write_threads:
            thread.start()
        for thread in write_threads:
            thread.join(WRITE_SOCKET_TIMEOUT + 30.0)
        poll_stop.set()
        poll_thread.join(5.0)
        ordered_writers = sorted(writers, key=lambda r: r.get("started_at") or 0)
        writers_report = classify_writers(
            ordered_writers, copy_sha_after=state.sha256_file(copy))
        writers_report["ping_visibility"] = inflight_visibility(pings, ordered_writers)
        writers_report["pings"] = pings
        writers_report["ok"] = bool(writers_report.get("ok")
                                    and writers_report["ping_visibility"].get("ok"))
        writers_report["copy_sha_after_writes"] = state.sha256_file(copy)
        steps["writers"] = writers_report
        steps["after_writers"] = _state_snapshot(client)
        _flush(progress_path, results)

        # --- 3b: timed-out call semantics (F3/F4) ---------------------------
        try:
            steps["timeout_semantics"] = _timeout_phase(
                client, sid, run_dir, slice_s=TIMEOUT_PROBE_SLICE)
        except Exception as exc:  # noqa: BLE001
            steps["timeout_semantics"] = {
                "ok": False,
                "error": (exc_info(exc) if isinstance(exc, Gx3Error) else
                          {"type": type(exc).__name__, "message": str(exc)[:400]})}
        steps["after_timeout"] = _state_snapshot(client)
        _flush(progress_path, results)

        # --- 4a: second WRITE open of the same project (same daemon) --------
        second = {}
        try:
            opened2 = client.request({"op": "open", "path": copy, "readonly": False})
            second = {"returned": True, "session_id": opened2.get("session_id"),
                      "same_session": opened2.get("session_id") == sid,
                      "host_pid": (opened2.get("owner") or {}).get("host_pid"),
                      "mode": opened2.get("mode"), "state": opened2.get("state")}
            second["outcome"] = ("reused_session" if second["same_session"]
                                 else "new_session")
        except Exception as exc:  # noqa: BLE001
            info = exc_info(exc)
            details = info.get("details")
            details = details if isinstance(details, dict) else {}
            holder = details.get("holder")
            holder = holder if isinstance(holder, dict) else {}
            second = {"returned": False, "error": info,
                      "outcome": ("project_locked"
                                  if info.get("code") == "PROJECT_LOCKED"
                                  else "refused"),
                      "stage": info.get("stage"),
                      "exit_code": info.get("exit_code"),
                      "holder": holder or None,
                      "holder_same_session": holder.get("session_id") == sid,
                      "holder_is_daemon": bool(
                          daemon_pid is not None
                          and holder.get("pid") == daemon_pid),
                      "remediation": details.get("remediation")}
        snapshot = _state_snapshot(client)
        second["snapshot"] = snapshot
        second["sessions"] = [s.get("session_id") for s in
                              ((snapshot.get("list") or {}).get("sessions") or [])]
        second["locks"] = snapshot.get("locks") or []
        second["lock_count"] = len(second["locks"])
        second["ok"] = bool(
            second.get("outcome") == "project_locked"
            and second.get("returned") is False
            and (second.get("error") or {}).get("code") == "PROJECT_LOCKED"
            and second.get("stage") == "session"
            and second.get("exit_code") == 2
            and second.get("holder_same_session")
            and second.get("holder_is_daemon")
            and bool(second.get("remediation"))
            and second["sessions"] == [sid]
            and second["lock_count"] == 1)
        steps["second_writer_open"] = second

        # --- 4b: explicit re-attach by session_id (idempotent re-open) ------
        reattach = {}
        try:
            opened3 = client.request({"op": "open", "path": copy,
                                      "readonly": False, "session_id": sid})
            reattach = {"returned": True,
                        "session_id": opened3.get("session_id"),
                        "same_session": opened3.get("session_id") == sid,
                        "host_pid": (opened3.get("owner") or {}).get("host_pid"),
                        "mode": opened3.get("mode"),
                        "state": opened3.get("state")}
        except Exception as exc:  # noqa: BLE001
            reattach = {"returned": False, "error": exc_info(exc),
                        "same_session": False}
        reattach["locks_after"] = client.locks()
        reattach["ok"] = bool(reattach.get("returned")
                              and reattach.get("same_session")
                              and reattach["locks_after"] == second["locks"])
        steps["reattach_open"] = reattach

        # --- 4c: read-only open attaches to the live session ----------------
        readonly_attach = {}
        try:
            opened4 = client.request({"op": "open", "path": copy,
                                      "readonly": True})
            readonly_attach = {"returned": True,
                               "session_id": opened4.get("session_id"),
                               "same_session": opened4.get("session_id") == sid,
                               "mode": opened4.get("mode"),
                               "readonly": bool(opened4.get("readonly"))}
        except Exception as exc:  # noqa: BLE001
            readonly_attach = {"returned": False, "error": exc_info(exc),
                               "same_session": False}
        readonly_attach["locks_after"] = client.locks()
        readonly_attach["ok"] = bool(
            readonly_attach.get("returned")
            and readonly_attach.get("same_session")
            and readonly_attach["locks_after"] == second["locks"])
        steps["readonly_attach_open"] = readonly_attach

        # --- 4d: live foreign-process lock contender ------------------------
        probe_open = client.lock_probe(copy)
        steps["lock_while_open"] = lock_probe_report(
            probe_open, expect_acquired=False, daemon_pid=daemon_pid,
            lock_path=lock_path, locks_before=client.locks())
        steps["lock_while_open"]["locks_after_probe"] = client.locks()
        _flush(progress_path, results)
    except Exception as exc:  # noqa: BLE001
        steps["error"] = (exc_info(exc) if isinstance(exc, Gx3Error) else
                          {"type": type(exc).__name__, "message": str(exc)[:400]})
    finally:
        # --- 5: close, lock release, stop, orphan/lock/registry check ------
        try:
            steps["close"] = client.request({"op": "close", "all": True})
        except Exception as exc:  # noqa: BLE001
            steps["close_error"] = exc_info(exc)
        snapshot_closed = _state_snapshot(client)
        steps["after_close"] = snapshot_closed
        probe_closed = client.lock_probe(copy)
        release = lock_probe_report(
            probe_closed, expect_acquired=True, lock_path=lock_path,
            locks_before=snapshot_closed.get("locks"))
        release["locks_after_probe"] = client.locks()
        steps["lock_after_close"] = release
        pre_children = []
        try:
            pre_children = list(client.child_pids(host_pid)) if host_pid else []
        except Exception:  # noqa: BLE001
            pre_children = []
        steps["stop"] = {}
        try:
            steps["stop"] = client.stop()
        except Exception as exc:  # noqa: BLE001
            steps["stop_error"] = exc_info(exc)

        def _alive_list():
            alive = []
            if daemon_pid and client.alive(daemon_pid):
                alive.append({"kind": "daemon", "pid": daemon_pid})
            if host_pid and client.alive(host_pid):
                alive.append({"kind": "host", "pid": host_pid})
            for pid, name in pre_children:
                if client.alive(pid):
                    alive.append({"kind": "child", "pid": pid, "name": name})
            return alive

        deadline = time.time() + max(0.0, float(cleanup_wait))
        orphans = _alive_list()
        while orphans and time.time() < deadline:
            time.sleep(0.2)
            orphans = _alive_list()
        forced = []
        for item in orphans:
            try:
                if client.terminate(item["pid"]):
                    forced.append(item)
            except Exception:  # noqa: BLE001
                pass
        if forced:
            end = time.time() + 10.0
            while time.time() < end and any(client.alive(item["pid"])
                                            for item in orphans):
                time.sleep(0.2)
        daemon_after = client.read_daemon()
        raw_after = client.raw_daemon()
        try:
            locks_after = client.locks()
        except Exception:  # noqa: BLE001
            locks_after = []
        children_alive = [{"pid": pid, "name": name} for pid, name in pre_children
                          if client.alive(pid)]
        steps["cleanup"] = cleanup_report(
            daemon_after=daemon_after, raw_daemon_after=raw_after,
            locks_after=locks_after,
            daemon_pid_alive=bool(daemon_pid and client.alive(daemon_pid)),
            host_pid_alive=bool(host_pid and client.alive(host_pid)),
            children_alive=children_alive, orphans_after_stop=orphans,
            forced_cleanup=forced)
        results["daemon_after"] = daemon_after
        results["raw_daemon_after"] = raw_after
        results["locks_after"] = locks_after
        results["host_pid"] = host_pid
        results["daemon_pid"] = daemon_pid
        results["host_children"] = [{"pid": pid, "name": name}
                                    for pid, name in host_children]
        results["source_sha_after"] = state.sha256_file(source)
        results["copy_sha_after"] = state.sha256_file(copy)
        same = os.path.normcase(source) == os.path.normcase(copy)
        results["copy"]["source_is_copy"] = same
        results["source_unchanged"] = (True if same else
                                       results["source_sha_after"]
                                       == results["source_sha_before"])
        results["copy_changed"] = results["copy_sha_after"] != results["copy_sha_before"]
        steps["source_untouched"] = bool(results["source_unchanged"])
        results["warnings"] = collect_warnings(steps)
        results["verdict"] = build_verdict(steps)
        results["ok"] = bool(results["verdict"]["ok"])
        _flush(progress_path, results)
    return results


def main(argv=None):
    args = parse_args(argv)
    run_dir = os.path.abspath(args.run_dir or default_run_dir())
    os.makedirs(run_dir, exist_ok=True)
    results_path = os.path.join(run_dir, "results.json")
    source = os.path.abspath(args.project or DEFAULT_PROJECT)
    if not os.path.isfile(source):
        results = {"ts": state.now_iso(), "script": SCRIPT_NAME,
                   "args": {"n": args.n, "run_dir": run_dir, "source": source},
                   "blocked": "source project missing: %s" % source}
        state.write_json(results_path, results)
        print(json.dumps({"results": results_path, "blocked": True},
                         ensure_ascii=False))
        return EXIT_REFUSED
    # The daemon must own its host; never reuse the gx3ctl.ps1 wrapper host.
    os.environ.pop("GXW3HOST_PORT", None)
    os.environ.pop("GXW3HOST_TOKEN", None)
    try:
        copy, created = copy_project(source, run_dir)
    except OSError as exc:
        results = {"ts": state.now_iso(), "script": SCRIPT_NAME,
                   "args": {"n": args.n, "run_dir": run_dir, "source": source},
                   "blocked": "copy failed: %s" % exc}
        state.write_json(results_path, results)
        print(json.dumps({"results": results_path, "blocked": True},
                         ensure_ascii=False))
        return EXIT_REFUSED
    results = execute(DaemonClient(), copy=copy, source=source, run_dir=run_dir,
                      n=args.n, copy_created=created, progress_path=results_path)
    state.write_json(results_path, results)
    summary = {"results": results_path, "ok": results.get("ok"),
               "verdict": results.get("verdict"),
               "warnings": results.get("warnings")}
    print(json.dumps(summary, ensure_ascii=False))
    return EXIT_OK if results.get("ok") else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
