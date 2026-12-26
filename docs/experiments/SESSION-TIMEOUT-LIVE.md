# Session daemon live timeout + orphan restart (U-16/U-17, M2, round 4)

| | |
|---|---|
| Date | 2026-12-26 16:05 (timeout) / 16:06 (orphan restart) (Asia/Bangkok; run stamps `20261226T160519` and `20261226T160609`) |
| Engine | GX Works3 1.130.0.1, OpenIF 35, FX5U, hidden host (daemon-owned host) |
| Scripts | `tools/live_session_timeout.py`, `tools/live_orphan_restart.py` (run via `gx3ctl.ps1` with `GX3CTL_ENTRY`) |
| Raw data | [data/SESSION-TIMEOUT-live-results.json](data/SESSION-TIMEOUT-live-results.json) (copy of `tests/work/live_timeout/20261226T160519/results.json`); [data/SESSION-orphan-restart-results.json](data/SESSION-orphan-restart-results.json) (copy of `tests/work/live_orphan/20261226T160609/results.json`) |
| Receipt | [receipts/SESSION-timeout-save-20261226T160519.json](receipts/SESSION-timeout-save-20261226T160519.json) — the save whose caller timed out and which committed late |
| Source copy | `tests/work/live_e2/20261226T153824/two_stage_prm.gx3` (compiled + saved, sha `dcfc818f…591e`) copied under `tests/work/live_timeout/20261226T160519/` and `tests/work/live_orphan/20261226T160609/` |
| Semantics | **Round-4 run, pre-t24**: single-slot `inflight` row and state `open` on late completion.  t24/t38/t42 changed this: per-call `inflight` map, `skipped_calls`, state `unknown` after a late completion until a successful call, second write `open` = `PROJECT_LOCKED`, re-attach with `session_id` (see [VERIFY](../VERIFY.md) §1, PITFALLS §21, and the post-fix live runs `20261226T170305` / `20261226T171217`) |
| Boundary | daemon + hidden host on a copy; no original; no PLC; daemon and host stopped/cleaned at the end |

## Question

Round 3 exercised the per-op timeout / `HOST_TIMEOUT` path only against a
fake slow project (`FastSessionDaemonTest`) and reported orphan handling
offline.  Does the same hold live on a real hidden GX host:

1. does a real `save` that exceeds a tiny per-op timeout return `HOST_TIMEOUT`
   exit 124 with `outcome_unknown` / `leave_state {modified: unknown,
   compiled: unknown}` while the host op keeps running;
2. do `ping` / `list` stay answerable while that op is in flight (and during a
   normal save, with the in-flight row visible);
3. does the late completion set `recovered_after_timeout`, commit the save
   receipt (cold reopen equal), and leave the session usable;
4. do concurrent clients all get an answer;
5. after a daemon kill with a session open, does the restart report the dead
   daemon + stale lock + orphan session and work again?

## Run A — live timeout, in-flight ping, late completion, concurrency (`20261226T160519`)

Script `tools/live_session_timeout.py`.  Daemon pid 27472, port 12801; opened
copy session `s-66d86c3ff9fa` (host pid 28872, mode `copy`, state `open`;
`ping` before the open: `sessions=0`, `host_pid=null` — the host is spawned
lazily on first `open`).

| Step | Result |
|---|---|
| tiny timeout on a real `save` (`timeout=0.02` s, run dir `timeout_save/`) | `HOST_TIMEOUT`, exit **124**, `outcome=outcome_unknown`, `leave_state={modified: unknown, compiled: unknown}`, `session_state=unknown`, `method=save`, `timeout_s=0.02`, elapsed 0.039 s; message: "did not finish within 0.0s; the session state is unknown — inspect GX Works3; recover before retrying" |
| `ping` while the save was in flight | pong true in **15.6 ms**; `inflight` row `{session_id: s-66d86c3ff9fa, state: unknown, inflight: {method: save, timeout_s: 0.02, timed_out: true}}`; `answered_during_inflight=true`; host_pid 28872 |
| `list` while the save was in flight | **1.0 ms**; row `state=unknown`, `has_inflight=true`, `inflight` = the same timed-out save |
| late completion | waited **12.79 s**; `recovered_after_timeout={method: save, at: 16:05:39, error: null}`; `state=open`; `inflight=null`; `receipt_exists=true` |
| committed save receipt | run `20261226T090526Z-cfddc0`, op `save`, `outcome=committed`, `cold_reopen.ok=true`, `diff=equal`, `diff_summary.equal=true`, `changed_areas=[]`; copied to [receipts/SESSION-timeout-save-20261226T160519.json](receipts/SESSION-timeout-save-20261226T160519.json) (receipt `duration_s=12.642`; `before` sha `dcfc818f…591e` → `after` sha `1726006a…622a3b`) |
| call after recovery | `info` ok, keys `flags, global_labels, plc_type, pous, sdts` |
| normal save with pings during it | **366** pings, **all pong**, max **26.4 ms**, `saw_inflight=true`; the save returned ok; separate receipt committed, run `20261226T090539Z-471113` |
| 6 concurrent `info` clients | all ok (30.7, 12.2, 47.5, 72.2, 113.5, 95.8 ms); `all_ok=true` |
| hashes | copy `dcfc818f…591e` → after the timeout save `1726006a…622a3b` (matches the receipt `after.file_sha256`) → after the normal save `6fb9079a…e49f`; source unchanged `dcfc818f…591e` |
| cleanup | `close all` closed `s-66d86c3ff9fa`; daemon stopped (pid 27472); `daemon_after=null`; `locks_after=[]`; host pid 28872 not alive after |

The 0.02 s timeout is deliberately tiny so the op outlives it.  The host was
**not stuck**: the save completed late and committed.  The timeout reply is a
124 with `outcome_unknown` and unknown `leave_state`; the row stays `unknown`
until the late completion.

## Run B — daemon killed with a session open, restart, orphan report, lock cleanup (`20261226T160609`)

Script `tools/live_orphan_restart.py`; copies `orphan.gx3` and
`after_restart.gx3`.

| Step | Result |
|---|---|
| daemon + open | daemon pid **10940**, port 13410; session `s-e7c1815ae0cd`, host pid **18484**, target `project` |
| `daemon.json` while open | file exists, pid 10940, `sessions=[["s-e7c1815ae0cd", "open"]]`, **no project object** (`has_project_object=false`); lock `c07835cb33b6f8e0.lock` |
| kill daemon PID 10940 (host not killed) | `terminate_returned=true`, daemon pid dead; raw `daemon.json` still exists with pid 10940 **and the open session row**; the lock file is still there; **host pid 18484 alive** |
| restart | new daemon pid **14420**, port 13443; pid differs |
| `recovered` in the new `daemon.json` | `stale_daemon.pid=10940`; `orphan_sessions` = the session summary `{session_id: s-e7c1815ae0cd, project_path: …\orphan.gx3, canonical_path: …, state: open, mode: copy, readonly: false, started_at: 16:06:15, host_pid: 18484}`; `stale_locks=[…\locks\c07835cb33b6f8e0.lock]`; sessions now `[]`; locks now `[]`; host pid now null |
| `ping` after restart | pong true, sessions 0, pid 14420 |
| open after restart | new session `s-37cc7e6a510d` (differs from the orphan), target `project`, host pid 26332 |
| call after restart | `info` ok, keys `flags, global_labels, plc_type, pous, sdts` |
| close / stop | closed `s-37cc7e6a510d`; daemon 14420 stopped; `daemon_after=null`; `raw_daemon_after=null`; `locks_after=[]` |
| orphan cleanup | old host pid 18484 was **already gone** (`host_alive_before=false`) and had no children left; nothing needed killing; copy + source sha unchanged `dcfc818f…591e` |

## Code change (round 4)

`gxw3ctl/session.py`: `SessionDaemon._write_registry` now writes the open
session summary into `daemon.json` — `_registry_sessions()` emits
`session_id`, `project_path`, `canonical_path`, `state`, `mode`, `readonly`,
`started_at`, `host_pid` (no `project` object, no `target_binding`).  It is
called on open, on close, on late completion of a timed-out op, and at serve
start.  Before this, `daemon.json` was only written at serve start, so a daemon
killed with sessions open left nothing for the next start to report as
orphans.  The next start's `_previous_registry()` reads `sessions` into
`recovered.orphan_sessions`.

Regression test: `test_registry_records_orphan_sessions`
(`tests/test_m1_m2.py`, `FastSessionDaemonTest`) — `_write_registry` includes
the session summary without `project`/`target_binding`, and with the registry
pid forced dead `_previous_registry()` returns the session row.

## Result

- **Timeout path (live, real host):** a real `save` with a 0.02 s per-op
  timeout returned `HOST_TIMEOUT` exit 124, `outcome_unknown`,
  `leave_state {modified: unknown, compiled: unknown}`, session state unknown,
  while the host op kept running.
- **In-flight liveness:** `ping` answered in 15.6 ms and `list` in 1.0 ms while
  the save was in flight (session state unknown); during a normal save 366
  pings were sent, **all pong**, max 26.4 ms, and the in-flight row was
  visible.
- **Late completion (pre-t24):** after ~12.8 s the row carried
  `recovered_after_timeout` and state `open`, the save receipt was committed
  (cold reopen equal), and a normal `info` call worked again.  Under t24/t38 a
  late completion leaves the row `unknown` — the next successful call moves it
  to `open` (post-fix live: `20261226T170305`, `20261226T171217`).
- **Concurrency:** 6 concurrent `info` clients all got an answer.
- **Orphan restart:** `daemon.json` carried the open session summary; killing
  daemon PID 10940 left a stale `daemon.json` + lock and the host alive;
  restart (new pid 14420) reported `recovered.stale_daemon` pid 10940 and
  `recovered.orphan_sessions` with the session summary, cleaned the stale
  lock, and ping/open/call worked; the old host was already gone by cleanup
  and no processes or locks remained.
- **Offline suite:** 128 tests at round-4 time (2026-12-26); at the final
  round-6 docs pass the same command runs **622 tests** OK (576 at the
  round-5/6 docs pass), including `test_registry_records_orphan_sessions`.
  (Historical counts kept in context: the suite grew with rounds 5/6 and the
  t43–t45 delta.)

## Conclusion

The round-3 offline timeout/orphan contract holds live on a real hidden GX
Works3 host: a timed-out `save` reports `HOST_TIMEOUT` exit 124 with
`outcome_unknown` and unknown `leave_state`, `ping`/`list` stay answerable
while the op is in flight, and the late completion recovers the session and
commits a receipt with an equal cold reopen.  The new registry write makes a
daemon killed with a session open leave an orphan session summary that the
next daemon reports (with the dead daemon and stale locks) and cleans up
before serving again.

## Confidence

High for the covered flows on this machine/build: every step produced the
stated JSON, hashes match the receipt, and no daemon/host/lock was left
behind.  Limits: one daemon, one session; the timeout was a tiny timeout on an
op that completed late (not a permanently stuck host); the 6 concurrent
clients were readers (`info`); no MCP child was involved in these two runs.
The per-field semantics of this round-4 run are pre-t24 (see the Semantics
row); later live runs cover the per-call behaviour.

## Decision

- **Historical (round-4, pre-t24) decision:** U-16/U-17 were **partial** — the
  hung-op/timeout path and orphan-restart path had live evidence, but the
  timeout was not driven against a truly stuck host, MCP timeout pass-through
  was not exercised and writer contention was not live-hammered.
- **Superseded in part by post-fix live runs:** daemon contention
  `20261226T170305` (13/13 gates: per-call `inflight` visible, two writers
  serialised, second write `open` → `PROJECT_LOCKED`, re-attach, unknown-state
  timeout recovery; [VERIFY](../VERIFY.md) §1) and MCP per-call timeout
  `20261226T171217` (17/17 checks: `timeout=0.02` through the MCP tool,
  `HOST_TIMEOUT` 124, in-flight ping/list, row `unknown` after late completion
  then `open` after a successful call).  U-16/U-17 remain **partial** only for
  the open items below.
- The `_write_registry` change is kept with its regression test; no registry
  capability is promoted by these runs (they prove the session surface, not a
  per-capability receipt; the committed `save` receipt is evidence of the
  already-verified `project.save` path).

## Known gaps that remain

- Not driven against a truly stuck host that **never** returns (the round-4
  timeout was 0.02 s on an op that completed late; t28/t34 also used tiny
  timeouts on ops that completed late).
- Queue fairness / high writer contention is not benchmarked: two concurrent
  writers were serialised in t28, and the 6 concurrent clients in round 4 were
  readers (`info`) only; there is no writer-hammering / many-writer run.
- Orphan session reporting does not re-attach or resume the orphan host; the
  orphan is reported and the stale lock is cleaned.
- The round-4 single-slot/late-`open` behaviour is **historical** — do not
  quote it as current (t24/t38/t42 in PITFALLS §21).

## Raw data and receipts

- [data/SESSION-TIMEOUT-live-results.json](data/SESSION-TIMEOUT-live-results.json)
  ← `tests/work/live_timeout/20261226T160519/results.json`
- [data/SESSION-orphan-restart-results.json](data/SESSION-orphan-restart-results.json)
  ← `tests/work/live_orphan/20261226T160609/results.json`
- [receipts/SESSION-timeout-save-20261226T160519.json](receipts/SESSION-timeout-save-20261226T160519.json)
  (committed late save, run id `20261226T090526Z-cfddc0`, cold reopen equal)
