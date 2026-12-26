# U-16 — truly stuck host + FIFO queue fairness + high-contention writer run

Two U-16/M2 live gaps from [STATUS.md](../STATUS.md) (§Known gaps item 5) closed on
2026-12-26: (a) a **truly stuck host that never returns** during a daemon call,
and (b) **high-contention queue fairness / writer hammering**.  The runs also
drove four small daemon/host fixes described below.  Copies only; no real PLC;
no capability status changed (8 verified / 26 partial / 20 unverified / 2
blocked).

## What changed

- **FIFO call queue (`gxw3ctl/session.py`).**  The global host lock used to be
  a bare `RLock` acquisition raced by one worker thread per call, with no FIFO
  guarantee.  A `_call_queue` + `_call_queue_cond` (bound to `_state_lock`) now
  holds call_ids in arrival order: only the call at the queue head may take
  `self.lock`; the head is removed when its worker finishes (also on skip).
  `_handle_call` enqueues under the state lock before starting the worker; a
  worker that fails to start is removed from the queue.  Each call that actually
  reaches the host gets a monotonic `exec_order` under the state lock, and the
  success response now carries top-level `call_id` and `exec_order` (the
  default `request()` data return is unchanged).
- **Queued timeout no longer retires a healthy host.**  When a caller timed out
  while its call was still `phase == "queued"`, the old code retired the host
  (killing the healthy in-flight call it was queued behind).  `_handle_call`
  now records the timed-out call's phase and retires the host only for a call
  that was RUNNING (or the boundary "running" late-completion case).  A queued
  timeout still marks only that call timed out, leaves the session `unknown`
  for its caller, and is skipped/recorded in `skipped_calls` when its turn
  arrives; the running call completes and reopens the session.  New offline
  tests pin both behaviours (`tests/test_session_fair_queue.py`).
- **`Host.abort()` (`gxw3ctl/host.py`).**  A truly stuck host may have a worker
  blocked in `_stream.readline()` holding the buffered reader's lock; the old
  `_retire_host()` called `mark_dead()` → `_close_transport()` first, whose
  `close()` on the buffered stream blocks while that reader is stuck (verified
  with a socket experiment: closing the stream or `shutdown()` on the reading
  socket on Windows does not wake the blocked reader).  `Host.abort()` now
  sets the dead/closed flags, terminates **this host's own process first**
  (never by image name), waits for it, reaps the recorded GX children by PID,
  then closes the transport; the daemon's `_retire_host` prefers `abort()`.
  This is what lets the per-call timeout actually return on a host that never
  answers.
- **`read_daemon()` retries transient registry reads.**  The live stuck-host
  attempt exposed `HOST_UNAVAILABLE: no session daemon is running` while the
  daemon was alive and rewriting `daemon.json` (atomic replace; a reader can
  briefly see a sharing violation / invalid read on Windows).  `read_daemon()`
  now retries the file read/pid check a few times (12 × 10 ms) before reporting
  no daemon.  Pinned by `ReadDaemonRetryTest` (2 tests).
- New offline tests: `tests/test_session_fair_queue.py` (6), `tests/test_host_abort.py`
  (2), `tests/test_daemon_fairness_tool.py` (4) — full suite **705 tests OK
  (skipped=11 locally)** on Windows 11 (2026-12-26).

## Live run 1 — truly stuck host (stamp `20261226T221612`)

Engine: GX Works3 1.130.0.1 / FX5U, hidden host (ui=2) on a sample copy
`tests/work/live_stuck_host/20261226T221612/project.gx3`.  Driver:
`tools/live_session_stuck_host.py` via `gx3ctl.ps1` + `GX3CTL_ENTRY` (daemon
owns its host; wrapper env stripped).

Method: start the real daemon, open the copy (host pid 18344, GX child
`GXW3.exe` pid 27744, baseline `info` ok), then **suspend the host process**
with `NtSuspendProcess` (NTSTATUS 0) so it truly never answers, and issue an
`info` call with a 0.5 s per-call timeout while polling `ping`/`list`.

- Caller: `HOST_TIMEOUT` **exit 124**, `outcome_unknown`,
  `leave_state {modified: unknown, compiled: unknown}`, `session_state: unknown`,
  `call_id c-33bcab4666`, elapsed **0.639 s** (host timeout fired, host retired,
  no auto-retry; one call only).
- While stuck: `ping` 10/10 `pong` (max **30.4 ms**), `list` 2/2 answered (max
  **1.9 ms**); inflight showed `info` running then `timed_out: true`; row state
  `in_flight` → `unknown`, `host_pid` 18344 → null.
- Late completion: `recovered_after_timeout {method: info, error: HostError,
  call_id c-33bcab4666}`; session stays `unknown`; `close` released the project
  lock; reopening the same copy created a **fresh host** (pid 2932) whose
  `info` succeeded.
- Cleanup: old host and GX child gone (`wait_gone` 0.0 s), no daemon registry,
  no lock, no new GX/Gxw3Host process; copy and sample sha unchanged
  (`3b6698f5…b262`).  **24/24 checks passed.**

Failed first attempt `20261226T221509`: 23/24 checks, only
`ping_while_stuck_answered` false — one ping hit the `daemon.json` read race
above while the daemon was writing the retire registry (`HOST_UNAVAILABLE: no
session daemon is running`) even though the daemon was alive and answering the
next ping.  Fixed by the `read_daemon()` retry; kept as an attempt, not evidence.

## Live run 2 — FIFO queue fairness + writer hammering (stamp `20261226T221845`)

Driver: `tools/live_daemon_fairness.py` via `gx3ctl.ps1`; daemon-owned hidden
host 30524, GX child 13692, sample copy
`tests/work/live_daemon_fairness/20261226T221845/project.gx3`.

- **FIFO phase:** one `save` writer (elapsed **13.101 s**, `committed`, receipt
  run `20261226T151852Z-33378c`, cold reopen ok/equal) holds the host; six
  `info` readers are started one at a time, each after its `call_id` appears in
  inflight.  All six were queued while the writer ran
  (`queued_max = 6`, phases `queued ×6 + running ×1`).  Arrival call_ids
  `c-b3882bd958, c-ae6f0a58fc, c-af8d0ac8da, c-574ce8f958, c-4a6f773ef7,
  c-049d326749, c-f8273c47fb`; **exec_order 1..7 in exactly that order**
  (`fifo.ok = true`, all calls ok/completed, row `open` after).
- **Writer hammering phase:** three `save` calls on the same session, started
  one after another (arrival ids `c-2b093397b9, c-63a102f1fa, c-c55434a6fa`),
  **exec_order 8, 9, 10** (FIFO), all three `committed` with durations
  **11.756 / 23.194 / 34.928 s** (serialised, no overlap by the queue), distinct
  receipt run_ids `20261226T151906Z-ebd7cc`, `20261226T151917Z-7ed69d`,
  `20261226T151929Z-128204`; each receipt `op save`, `outcome committed`,
  `cold_reopen.ok true`, `diff equal`.  580 pings all `pong` (max **139.5 ms**);
  inflight showed running+queued (1 running + 2 queued) and drained to empty.
- Cleanup: `close` all, daemon stopped; `daemon_after null`, `locks_after []`,
  host gone, GX child gone; source sample sha unchanged `3b6698f5…b262`; copy
  sha `026fbbc7…821f3e` (saves modified the copy only).  **21/21 checks passed.**

Failed first fairness attempt `20261226T221737`: 20/21, only
`writers_cold_reopen_ok` false because the driver read `cold_reopen.equal`
while the real receipt carries `cold_reopen.diff: "equal"` (driver-check bug;
the three receipts themselves were committed and diff-equal).  Fixed the
driver check and re-ran; kept as an attempt, not evidence.

Raw data: [data/STUCK-HOST-live-results.json](data/STUCK-HOST-live-results.json)
← `tests/work/live_stuck_host/20261226T221612/results.json`;
[data/FAIRNESS-live-results.json](data/FAIRNESS-live-results.json) ←
`tests/work/live_daemon_fairness/20261226T221845/results.json`.
Receipts: [receipts/FAIRNESS-fifo-writer-20261226T221845.json](receipts/FAIRNESS-fifo-writer-20261226T221845.json),
[receipts/FAIRNESS-writer0-20261226T221845.json](receipts/FAIRNESS-writer0-20261226T221845.json),
[receipts/FAIRNESS-writer1-20261226T221845.json](receipts/FAIRNESS-writer1-20261226T221845.json),
[receipts/FAIRNESS-writer2-20261226T221845.json](receipts/FAIRNESS-writer2-20261226T221845.json).

## Result

**PASS for both live scenarios** (exit 0; 24/24 and 21/21 checks) and full
offline suite **705 tests OK** (11 skipped locally).  The stuck-host run proves
the current post-review daemon timeout path (retire the host, mark sessions
unknown, no auto-retry, fresh host on reopen) on a host that never answers; the
fairness run proves FIFO service order for 7 calls queued behind a writer and
3 serialised writer commits under ping polling.

## Conclusion

- A truly stuck host is now bounded by the per-call timeout: the daemon answers
  `HOST_TIMEOUT` 124 + unknown state, retires its own host process (not by image
  name), keeps `ping`/`list` answerable, and recovers by close + fresh open.
- Under contention the daemon serves calls in arrival order (FIFO queue); a
  queued caller timeout no longer destroys the healthy in-flight call; three
  concurrent writers commit serially with cold reopen equal.
- The first attempts found two real defects (the buffered-stream close
  deadlock risk in the cross-thread retire path and the `daemon.json` read
  race) and one driver-check bug; all are fixed and covered offline, and the
  clean re-runs are the evidence.

## Confidence

**Medium-high for the tested scenario:** one machine, GX Works3 1.130.0.1 /
FX5U, hidden host; "stuck" is simulated by suspending the real host process
with `NtSuspendProcess` (not a naturally hanging GX Works3), one stuck call
(`info`) and one 3-writer/6-reader contention run.  FIFO fairness is verified
by the queue's recorded `exec_order` for these calls, not by a long-running
benchmark of dozens of clients.  No real PLC; no capability promotion.

## Decision

Close the U-16 "truly stuck host" and "high-contention queue fairness / writer
hammering" live gaps; keep `U-16` partial for the remaining daemon items not
covered here (whitelist/lock leak/host death live, post-save host-read
failure); keep the rest of M2 open (G21 residual foreign simulator, G24 DSH
MCP-client smoke, G25, G26 reviewer sign-off, G27) and M3 unchanged.
