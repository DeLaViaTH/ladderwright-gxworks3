# Session daemon + MCP live smoke (U-16/U-17, M2)

| | |
|---|---|
| Date | 2026-12-26 15:47 (Asia/Bangkok; run stamp `20261226T154744`) |
| Engine | GX Works3 1.130.0.1, OpenIF 35, FX5U, hidden host (daemon-owned host) |
| Script | `tools/live_session_mcp_smoke.py` (run via `gx3ctl.ps1` with `GX3CTL_ENTRY`) |
| Raw data | [data/SESSION-MCP-live-results.json](data/SESSION-MCP-live-results.json) |
| Receipt | [receipts/MCP-save-20261226T154744.json](receipts/MCP-save-20261226T154744.json) (the `save` issued through MCP) |
| Source copy | `tests/work/live_e2/20261226T153824/two_stage_prm.gx3` (compiled + saved, sha `dcfc818f…591e`) copied to `tests/work/live_session/20261226T154744/project.gx3` |
| Boundary | daemon + MCP child on a copy; no original; no PLC; daemon and host stopped at the end |

## Question

Do the session daemon (one host, queue/lock, registry) and the stateless MCP
stdio server work end-to-end against a real hidden GX Works3 host — not only
against the fake host in the offline tests?

## Steps

1. `session.start_daemon(idle_timeout=240)` (spawns `gx3ctl.session --serve`; the
   script removes `GXW3HOST_PORT` so the daemon owns its host).
2. `ping`, `open` the copy read/write (`mode=copy`), then N=5 calls through the
   daemon: `info`, `flags`, `pous`, `info`, `read_ladder(ProgPou)`.
3. `ping`/`list` again; re-open the same path (must return the same session id).
   **Pre-t24 semantics:** this was the round-3 behaviour.  After t24 a second
   **write** `open` without `session_id` is refused `PROJECT_LOCKED` (holder
   details); re-attaching explicitly needs `session open --project P --extra
   SESSION_ID`, and a read-only open attaches to the live session.  (MCP
   `project_open` does not forward `session_id` — `project_close` first or
   reuse the id.)
4. Start `python -m gxw3ctl mcp` as a stdio child and exchange JSON-RPC:
   `initialize`, `tools/list`, then `tools/call` for `sessions_list`,
   `project_info` (with and without `session_id`), `read_ladder`, an unknown
   tool, and `save`; then `project_close` and `sessions_list`.
5. Close all sessions, `stop_daemon`, check `daemon.json`, locks and processes.

## Result

| Step | Result |
|---|---|
| `start_daemon` | `started=true`, daemon pid 12752, port 1248 |
| `ping` | `pong=true`, `sessions=0`, `host_pid=null` (host is spawned lazily on first `open`) |
| `open` copy | session `s-511f3e985ae3`, `mode=copy`, `owner={host_pid:28700, daemon_pid:12752, created_by:gx3d}`, sha = source sha |
| 5 calls through one host | all ok: `info` dict (keys `flags/global_labels/plc_type/pous/sdts`), `flags` dict, `pous` list (2), `info`, `read_ladder` list (14 rows) |
| `ping`/`list` after calls | `host_pid=28700` (same host for all calls; the `host_pid_stable=false` in the raw JSON is a script artifact — the first ping ran before the lazy host existed); 1 session |
| re-open same path | same session id (`open_again_same_id=true`) — **pre-t24 result**; t24 changed a second write open to `PROJECT_LOCKED` (re-attach with session_id) |
| MCP `initialize` | `serverInfo={name:gx3ctl-mcp, version:0.2.0}`, protocol `2024-11-05` |
| MCP `tools/list` | 24 tools; no real-PLC/upload tool (`real_plc_tools_present=[]`); includes the 4 session tools + read/write/sim tool set |
| MCP `sessions_list` | `isError=false`, 1 session |
| MCP `project_info` with session | `isError=false`, `ok=true`, data keys `flags/global_labels/plc_type/pous/sdts` |
| MCP `read_ladder("ProgPou")` | `isError=false`, `ok=true`, value list returned |
| MCP `project_info` without session | `isError=true`, `INVALID_INPUT` "session_id is required" |
| MCP unknown tool | `isError=true`, `UNKNOWN_TOOL` |
| MCP `save` | `isError=false`, `ok=true`, `outcome=committed`, receipt `docs/experiments/receipts/MCP-save-20261226T154744.json` (cold reopen ok); copy sha changed `dcfc818f…` → `04fa578a…` (the save wrote the copy; source sha unchanged) |
| MCP `project_close` | `isError=false`; `sessions_list` afterwards: `sessions=[]`, `host_pid=28700` |
| MCP child | exit 0 (stdin closed) |
| `close_all` / `stop_daemon` | `closed=[]`; `stopped=true`, pid 12752; `daemon_after=null`; locks after `[]`; no GX/host/python daemon process left |

Two real bugs were found by this smoke and fixed in `gxw3ctl/session.py`:

1. **Daemon start under a venv launcher shim**: `start_daemon` waited for
   `daemon.json.pid == proc.pid`, but on this machine `.venv/Scripts/python.exe`
   is a launcher shim, so the registry pid is the child interpreter pid; the
   daemon was actually running while `start_daemon` raised
   `HOST_UNAVAILABLE` after 20 s.  Readiness is now "a live registry entry that
   answers `ping`"; the launcher pid is returned as `launcher_pid`.
2. **Daemon crash on list results**: `serve()` checked
   `(response.get("data") or {}).get("shutdown")`, so the first `call` that
   returned a list (`pous`, `read_ladder`) raised `AttributeError` in the serve
   loop and killed the daemon (the client saw `ConnectionResetError`).  The
   check is now `_is_shutdown_ack(response)` (dict data with `shutdown` truthy).

Regression tests: `test_start_daemon_accepts_child_pid_and_ping`,
`test_shutdown_ack_ignores_list_results` (`tests/test_m1_m2.py`).

## Conclusion

Against a real hidden GX Works3 host, the session daemon served five calls
over one lazily-started host and an MCP stdio child performed initialize,
tools/list, read tools, refusals and one mutating tool (`save`, committed with
receipt) over the running daemon; sessions closed cleanly, the daemon and host
stopped, no lock or process remained.  The MCP capability filter exposed no
real-PLC tool.

Known gaps that this (round-2/round-3) smoke did **not** close — kept as
history; round 3 below added cross-target refusal and forced two-step, round 4
added live timeout/orphan, and round 5 added the post-t24 contention + MCP
timeout runs: hung-op → `124` + `leave_state=unknown` semantics were not driven
in this smoke; a distinct cross-target refusal check was not yet implemented
here; the live `save` through MCP committed **without** a preview token
(confirmed here), so the two-step preview/transaction was available in the
CLI/API but not enforced in the MCP surface at that time (it is enforced now:
`TOKEN_TOOLS`, Round 3 rows).

## Round 3 (2026-12-26 15:53, run stamp `20261226T155359`)

After implementing the round-3 session/MCP changes the same script was run
again against the same source copy (sha `dcfc818f…591e`; source unchanged):

| Step | Result |
|---|---|
| `start_daemon` / `open` | daemon pid 30492 (port from `daemon.json`); session `s-…` opened on the copy; `owner.host_pid` = `ping_after.host_pid` = `list.host_pid` = 29920 → `host_pid_stable=true` |
| 5 calls through one host | unchanged: all ok (info/flags/pous/info/read_ladder 14 rows) |
| cross-target | `target="real"` → `SESSION_TARGET_MISMATCH` exit 2; `target={"mode":"simulator"}` → `SESSION_TARGET_MISMATCH` exit 2; `target={"path": other}` → `SESSION_TARGET_MISMATCH` exit 2; `kwargs={"allow_real_plc":true}` → `REAL_PLC_DISABLED` exit 2; `target={"path": copy, "mode":"project"}` → ok |
| MCP `save` (no token) | `isError=false`, `outcome=preview`, `preview_required=true`, `preview_receipt.json`, no `receipt.json`; `next={token, run_id, run_dir}` — forced preview, no mutation |
| MCP `save` (token, no run_dir) | `isError=true`, `INVALID_INPUT` "token requires run_dir (the preview run_id)" — refused before the daemon |
| MCP `save` (token + bare run_id as run_dir) | `isError=false`, `outcome=committed`, `receipt_token_consumed=true`, receipt `receipts/SESSION-mcp-save-20261226T155359.json`; copy sha changed `dcfc818f…` → `220cce55…` (save wrote the copy; source unchanged) |
| `project_close` / `sessions_list` | `sessions=[]`, host pid still the same daemon-owned host |
| `stop_daemon` | `stopped=true`; `daemon_after=null`; locks after `[]`; no host/daemon process left |

Notes:

- The first live attempt of the two-step apply passed the bare `run_id` into
  the API's `run_dir` *directory override* (and the script captured `run_id`
  instead of the preview's `run_dir`), so `validate_token` looked in the wrong
  directory and returned `TOKEN_INVALID`.  MCP now resolves a bare run id
  under the runs root and also accepts the absolute `run_dir` path; the script
  passes the preview's `run_id` in the second call and the live commit above
  proves the resolution.  See PITFALLS (MCP two-step `run_dir` vs `run_id`).
- `MCP-save-20261226T154744.json` is the earlier smoke's receipt (one-step
  `save`); `SESSION-mcp-save-20261226T155359.json` is the two-step receipt.
- Raw results for this run: `data/SESSION-MCP-live-results.json` (copied from
  `tests/work/live_session/20261226T155359/results.json`); the earlier run
  stays at `tests/work/live_session/20261226T154744/results.json`.

Round-3 offline tests added (`tests/test_m1_m2.py`): `SaveTokenTest` (save
preview token binds/consumes, wrong kind + state drift refuse before save),
`McpTwoStepTest` (forced preview, token+run_dir apply, refusal without
run_dir, NOT_COMMITTED, token params only on two-step tools),
`FastSessionDaemonTest` (per-op timeouts, hung op → 124 + leave_state unknown +
state unknown + ping while stuck + late recovery, cross-target refusals,
orphan registry report).

Known gaps that remain after round 3: the hung-op path is exercised only with
a fake slow project (`FastSessionDaemonTest`) — not against a really stuck GX
host; queue fairness/parallel clients and daemon-restart-with-live-orphan are
not driven live; visible-GUI coexistence remains open; kill *mid-import/mid-save*
and window-rect invariance were covered live in round 6 (t45, runs
`20261226T175809`, `20261226T175332`/`T175434`), see [VERIFY](../VERIFY.md).

## Confidence

High for the covered flows on this machine/build: all steps produced the
stated results/JSON and one receipt, and no daemon/host/lock was left behind.
Limits: one daemon, one session, one MCP child; no concurrency/hung-op test; no
cross-target session test.
(Those limits were for the **round-2** run; see the Round 3 and Round 4
sections and [VERIFY](../VERIFY.md) for what later live runs cover.)

## Decision

- **Round-2 decision (historical):** U-16/U-17 moved from "offline-only" to
  partially live; hung-op/cross-target and MCP forced-preview were open.
  **Superseded:** cross-target refusal and forced two-step were proven live in
  round 3 (`20261226T155359`); timeout/orphan in round 4 (`20261226T160519` /
  `20261226T160609`, pre-t24); post-t24 contention `20261226T170305` and MCP
  per-call timeout `20261226T171217` in round 5/6.
- The two session.py fixes are kept with regression tests.
- Registry: no new `verified` capability from this smoke (it proves the
  surface, not a per-capability receipt; the `save` receipt is evidence of the
  `project.save` path already verified).

## Receipts

`docs/experiments/receipts/MCP-save-20261226T154744.json` (op `save`, outcome
`committed`, cold reopen ok, run id `20261226T084752Z-bf2327`).

## Round 4 (2026-12-26 16:05/16:06, stamps `20261226T160519` / `20261226T160609`)

Live timeout + orphan-restart runs are documented in
[SESSION-TIMEOUT-LIVE.md](SESSION-TIMEOUT-LIVE.md) (raw data
[data/SESSION-TIMEOUT-live-results.json](data/SESSION-TIMEOUT-live-results.json),
[data/SESSION-orphan-restart-results.json](data/SESSION-orphan-restart-results.json);
receipt [receipts/SESSION-timeout-save-20261226T160519.json](receipts/SESSION-timeout-save-20261226T160519.json)).

| Run | Result |
|---|---|
| timeout (`20261226T160519`, `tools/live_session_timeout.py`) | real `save` with `timeout=0.02` s → `HOST_TIMEOUT` exit 124, `outcome_unknown`, `leave_state {modified: unknown, compiled: unknown}`; `ping` 15.6 ms + `list` 1.0 ms answered while the save was in flight (state unknown); late completion ~12.8 s → `recovered_after_timeout`, state `open`, committed receipt with cold reopen equal, normal call worked; 366 pings during a normal save all pong, max 26.4 ms; 6 concurrent `info` clients all ok; clean stop (no daemon/lock/host left) |
| orphan restart (`20261226T160609`, `tools/live_orphan_restart.py`) | `daemon.json` carried the open session summary (new `_write_registry`); daemon PID 10940 killed → stale `daemon.json` + lock, host alive; restart PID 14420 reported `recovered.stale_daemon` 10940 + `recovered.orphan_sessions` with the session summary, cleaned the stale lock; ping/open/call ok; no processes or locks left |

The round-4 runs predate t24: their late completion set state `open` and there
was no second-writer `PROJECT_LOCKED`; do not quote them as current.  The
round-4 `session.py` registry change has regression test
`test_registry_records_orphan_sessions` (`tests/test_m1_m2.py`).

**Round 5/6 (post-t24, 2026-12-26 17:03–17:12):** daemon contention
`20261226T170305` (13/13 gates; per-call `inflight`, two writers serialised,
second write `open` → `PROJECT_LOCKED`, re-attach `--extra`, state `unknown`
after late completion, clean stop) and MCP per-call timeout `20261226T171217`
(17/17 checks; `save` with `timeout=0.02` through the MCP tool → `HOST_TIMEOUT`
124, ping 6.4 ms + list 23.3 ms in flight, late completion 11.182 s with row
`unknown`, `open` after a successful call, apply receipt run_id == token run_id,
clean stop).  Raw: `data/DAEMON-CONTENTION-results.json`,
`data/MCP-TIMEOUT-live-results.json`; details in [VERIFY](../VERIFY.md) §1.

Remaining gaps after round 5/6: not driven against a truly stuck host that
never returns; high writer contention / queue fairness not benchmarked (2
writers serialised; the 6 concurrent readers were round 4 / pre-t24); the live
MCP smoke used a direct JSON-RPC child, not the DSH MCP client; mutating MCP
tools are enabled while U-12b is still partial.  Offline suite at the final
round-6 docs pass: **622 tests** OK (`unittest discover -s tests -t .`) — 576
at the round-5/6 docs pass, 128 at round-4 time.
