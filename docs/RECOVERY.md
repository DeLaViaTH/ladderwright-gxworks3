# RECOVERY — failure semantics and recovery steps

As of 2026-12-26.  Grounded in the implemented gate (`gxw3ctl/commit.py`,
`gxw3ctl/receipts.py`, `gxw3ctl/errors.py`, `gxw3ctl/session.py`,
`gxw3ctl/transaction.py`), the proposal §4 / §6, and the live evidence in
[docs/experiments/](experiments/) and [PITFALLS.md](PITFALLS.md).

## Golden rule

After a mutating call, treat `outcome_unknown` / `HOST_TIMEOUT` as **"the file
may have changed"**: never auto-retry the mutation; inspect the file sha256,
flags, the receipt, backup and run dir first, then decide.  The catalog
remediation for both codes is "do not auto-retry; inspect the file sha and run
recover" (`gxw3ctl/errors.py` `OUTCOME_UNKNOWN` / `HOST_TIMEOUT`).  The gate
records `outcome` and `leave_state` in the receipt; `leave_state` values are
`true`, `false` or `"unknown"` (`errors.LEAVE_VALUES`), outcomes are `preview`,
`no_op`, `aborted`, `rejected`, `saved_unverified`, `committed`, `rolled_back`,
`outcome_unknown` (`errors.OUTCOMES`).  `committed` is the only success outcome.

## 1. Exit codes and the codes you will see

| Exit | Meaning | Typical codes |
|---|---|---|
| 0 | command succeeded | — |
| 1 | software/host failure; `outcome_unknown`; receipt write failed | `OUTCOME_UNKNOWN`, `RECEIPT_WRITE_FAILED`, `RECEIPT_IMMUTABLE`, `RECEIPT_INVALID`, `UNKNOWN_GX_CODE` |
| 2 | invalid input / policy refused / token refused / not executed | `POLICY_REFUSED`, `REAL_PLC_DISABLED`, `ATTACH_NOT_ALLOWED`, `PROJECT_LOCKED`, `PROJECT_LOCKED_BY_USER`, `BACKUP_FAILED`, `TOKEN_*`, `STATE_DRIFT` (3), `VALIDATION_FAILED` |
| 3 | executed, verification failed (checks / cold reopen / publish) | `COLD_REOPEN_FAILED`, `GX_IMPORT_FAILED`, `GX_REBUILD_FAILED`, `GX_BUILD_FAILED`, `VERIFY_FAILED`, `NO_OP_IMPORT`, `PUBLISH_REFUSED` (re-verify) |
| 124 | host call timed out; session state unknown | `HOST_TIMEOUT` |
| 255 | host unreachable | `HOST_UNAVAILABLE` |

The full catalog is `gxw3ctl/errors.py` (`INTERNAL` + `GX_CATALOG`).
`GX_IMPORT_FAILED` / `GX_REBUILD_FAILED` return exit 3; a rebuild failure
(`0x1AA0`) leaves the project `modified=true, compiled=false` and the file
unchanged (live E2c; the receipt is `rejected`).

## 2. `outcome_unknown` / `HOST_TIMEOUT`

**Gate path (`gxw3ctl/commit.py`).** If the host dies or times out during a
mutating call, `_host_death` (and the save/action handlers) write a receipt
with `outcome="outcome_unknown"` + `recover_note`, set
`details={"cause": ...}`, and raise `OUTCOME_UNKNOWN` (exit 1) or
`HOST_TIMEOUT` (exit 124).  `HOST_TIMEOUT` is the mapped timeout; `retriable`
is false.  `saved_unverified` is the separate case where the save happened but
the cold reopen failed: the receipt says `saved_unverified` and the
remediation is to restore the backup and rerun.

**Session path (`gxw3ctl/session.py` `_handle_call`).** A call exceeding its
per-op timeout (120 s default, 300 s build/import style, or `timeout`
0.01–3600 s) returns `HOST_TIMEOUT` exit **124** with
`details={outcome: outcome_unknown, leave_state: {modified: unknown,
compiled: unknown}, session_state: unknown, call_id, timeout_s, remediation}`
and the per-call entry is marked `timed_out: true`.  Active calls are kept in
a per-session `inflight` map keyed by `call_id` (phase `queued` while waiting
for the host lock, `running` while executing); `ping`, `list` and the registry
show all of them.  The timeout marks **only its own call**; a call that never
ran is appended to `row["skipped_calls"]` (`{method, at, error: None, call_id,
skipped: True, reason, note}`, `reason` = `timeout` | `closed` | `gone`) and is
never executed.  `recovered_after_timeout` (`{method, at, error, call_id}`) is
written **only** for the late completion of a timed-out **running** call; a
skipped queued call never writes or overwrites it (t38; residual race fixed in
t42).  A late completion of a timed-out call records
`recovered_after_timeout` but **leaves the row state `unknown`** — only a later
successful call moves the session back to `open` (or `in_flight` while another
call is active).  The late receipt may still be `committed` (round-4 live: a
real `save` with a 0.02 s timeout completed ~12.8 s later, receipt committed,
cold reopen equal); that run predates the per-call change and recorded state
`open` at late completion — do not rely on that old state transition
([SESSION-TIMEOUT-LIVE.md](experiments/SESSION-TIMEOUT-LIVE.md); post-fix live
run `20261226T170305` in `data/DAEMON-CONTENTION-results.json`).  `close`
takes the global lock, sets the row `closed` and refuses queued calls with
`SESSION_ERROR` (exit 1, `details.reason="session_closed"`, `executed=False`)
without touching the project; a running call keeps its wait/timeout semantics,
and calls on a closed row are `NOT_FOUND`.

**t52 (U-16/M2) additions.**  Calls queue in FIFO arrival order (`_call_queue`;
the success envelope carries `call_id` and monotonic `exec_order`).  A call
that times out while still `queued` **does not** retire the host: the healthy
running call continues, the timed-out call is skipped later, and the session
reopens when that running call succeeds.  A call that times out while actually
RUNNING retires the daemon's host (`Host.abort()` terminates the daemon's own
host process first so a worker blocked in `readline()` wakes, then reaps the
recorded GX children by PID); live rows show `outcome_unknown` / `HOST_TIMEOUT`
124 / session `unknown`, `host_pid` cleared, and the late completion is
recorded as `recovered_after_timeout` (with the error, e.g. `HostError`) while
the state stays `unknown`.  Recover with `close` (releases the per-project
lock), then `open` again — the next open creates a fresh host (live
`20261226T221612`; [U16-STUCK-FAIRNESS.md](experiments/U16-STUCK-FAIRNESS.md)).

**What to do after `outcome_unknown` / `HOST_TIMEOUT`:**

1. **Do not retry the mutation.**  Read the error object and its `receipt`
   path; open `<run_dir>/receipt.json` and inspect:
   - `outcome`, `leave_state`, `recover_note`, `run_id`, `ts`, `duration_s`;
   - `before.file_sha256` / `after.file_sha256`, `before.flags` /
     `after.flags`, `state_hash`;
   - `backup.path` / `backup.lkg_path` / `backup.sha256`;
   - `checks[]` and `steps[]` (how far the pipeline got), `cold_reopen`,
     `validations`, `artifacts` (payload / export_before / export_after).
2. Compare the current file sha256 (and flags, if the host still reaches it)
   with `before.file_sha256` / `after.file_sha256`.  If the sha equals
   `before`, the mutation most likely did not change the file; if it equals
   `after` (or differs from `before`), it did — the receipt outcome may still
   be `outcome_unknown` because the pipeline could not verify it.
3. Choose recovery on a **copy / fresh run dir**:
   - restore the recorded backup over the copy (`restore --apply`, C2), then
     re-run the workflow; or
   - if the late receipt committed and cold reopen is equal, verify by
     export/diff and use the result; or
   - run `recover <copy>` (gated rebuild + before/after diff; see §3) and
     inspect `diff_equal`/`flags`.
4. If the run dir already holds a `receipt.json`, use a **new run dir** for the
   next mutation (`RECEIPT_IMMUTABLE`, exit 1).  A token apply that failed
   after consume wrote a side record instead (`outcome_unknown_receipt(_N).json`
   / `rejected_receipt(_N).json`); an explicit retry of the same preview with
   the same token is allowed only when the file and flags are unchanged, else
   `TOKEN_STATE_MISMATCH` → fresh preview (PITFALLS §25).
5. If a daemon-owned host was involved, check for an orphan host/GX process
   by the recorded PIDs and stop it; see §6.

Live examples: E4a bad payload (import error exit 3, file byte-identical,
receipt `rejected`); E2c failed caller rebuild (`0x1AA0`, flags `compiled=false
modified=true`, file unchanged, receipt `rejected`); M1 publish refused
without `--apply`.

## 3. `recover` — what the command actually does

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 recover C:\work\copy.gx3 --json
```

`gxw3ctl/__main__.py` `cmd_recover` opens the project (C1), runs a gated
`rebuild` (`dry_run=False`), exports before/after and returns
`data={rebuilt: true, diff_equal, flags, outcome, receipt, run_id}` with the
rebuild checks/steps.  It is a **mutating rebuild on the given project** — run
it on a copy, not on an original.  It does **not** list runs/backups and is
not an offline report; the backup/LKG files live in the state dir (§4) and
`restore` is the command that applies a backup.  (The one-line summary in
COMMANDS.md is shorter than the implemented behaviour; trust the code and this
section.)

## 4. Backups, LKG and restore

- Every mutating pipeline call backs up first (`state.backup_project`);
  `BACKUP_FAILED` aborts **before** any host mutation (exit 2).
- Layout under the state dir (`%LOCALAPPDATA%\gx3host`, override
  `GX3_STATE_DIR`):
  `backups\<project-id>\rolling\<name>.<stamp>.<sha8>.gx3` (keep
  `ROLLING_KEEP = 10`) and
  `backups\<project-id>\last_known_good\<...>.gx3` (LKG, `LKG_KEEP = 5`).
  LKG is updated only after a successful cold reopen (`state.update_lkg`) and
  is not evicted by rolling retention.  Backup retention orders by the UTC
  stamp in the name, not mtime (PITFALLS §7).
- **Restore** (`restore <project> <backup> --apply`, or `--backup-path`):
  C2, needs `--apply` (otherwise `POLICY_REFUSED`).  It backs up the current
  target first, checks the backup sha, restores, checks the restored sha
  (`backup_sha`, `restored_sha`) and writes a `rolled_back` receipt.  Live
  M1 acceptance restored byte-identical bytes.
- **Publish** (`publish --from-run RUN --to original --apply`): before
  overwriting the original it re-verifies the run copy (cold reopen, canonical
  hash, fingerprint), refuses (`PUBLISH_REFUSED`) on any problem, backs up the
  original (rolling, sha checked), stages a temp copy, checks its sha and
  atomically replaces the target, then checks `published_sha`.  Without
  `--apply` it is `POLICY_REFUSED`.  A backup path/sha is in the publish
  receipt for a later `restore`.

## 5. Receipt problems and run-dir reuse

**Run-dir files (apply-with-token paths; PITFALLS §21):**

| File | Written by |
|---|---|
| `preview.json`, `preview_receipt.json` | the preview / dry-run / no-change-without-token call only; an apply never rewrites them |
| `receipt.json` | the immutable **terminal** apply record **of the committed (APPLIED) token apply only**; never written by a refusal, a no-op or a failed post-consume attempt (t43) |
| `verify_receipt.json`, `verify_receipt_2.json`, ... | a `token` + `dry_run` **verify-only** call: token binding validated without consuming the token or mutating; result `verify_only=True`, `token=None`; MCP answers `NOT_COMMITTED` with `data.verify_only=True` |
| `refusal_receipt.json`, `refusal_receipt_2.json`, ... | a stop **before mutation** on an apply call that presented a token (token refusal, validation failure, preflight/policy refusal); the token stays unburned, so fixing the cause and retrying in the same run dir is allowed, and the preview's `payload.xml` / `export_before.xml` stay byte-identical |
| `rejected_receipt.json`, `rejected_receipt_2.json`, ... | a token apply **after consume** that was rejected by the gate (GX import/build errors, verify fail, save `GxError`); the token is consumed — retry the **same** preview with the same token only while file and flags are unchanged (`TOKEN_STATE_MISMATCH` → fresh preview) |
| `outcome_unknown_receipt.json`, `outcome_unknown_receipt_2.json`, ... | a token apply whose host died mid-mutation; one attempt only — inspect the file sha/flags and the receipt, an explicit same-token retry is allowed only if the state is unchanged |
| `saved_unverified_receipt.json`, `saved_unverified_receipt_2.json`, ... | a token apply where the save happened but the cold reopen failed; restore the backup on a copy and re-run |
| `no_op_receipt.json`, `no_op_receipt_2.json`, ... | a token apply that ends as a no-change no-op (`NO_CHANGE`); the token is not consumed and the preview records are untouched |

So after a refusal/no-op/failed post-consume attempt do not look for
`receipt.json` — the terminal receipt exists only once the committed (APPLIED)
token apply actually ran.  `RECEIPT_IMMUTABLE` applies per path: a second
terminal apply cannot overwrite `receipt.json`; side records use `_2`, `_3`, ...
instead of overwriting an earlier one.

**Idempotent re-apply (M0-live #3).**  Applying an already-applied change
with a *fresh* token after import/rebuild ends as `NO_OP_IMPORT` (exit 3)
**without a second save**: the file is unchanged and the original stays
byte-identical.  The non-zero exit is by design — do not read it as "the
change was not applied" and do not retry in a loop.

- **`RECEIPT_WRITE_FAILED`** (exit 1): the receipt could not be written after
  the mutation (`receipts.write_receipt`).  `details.mutation_completed` is
  true when the receipt's outcome is `committed`, `saved_unverified` or
  `outcome_unknown`.  Treat it like `outcome_unknown`: inspect the file and
  the run dir; never assume the mutation failed.
- **`RECEIPT_IMMUTABLE`** (exit 1): the run dir already has a `receipt.json`.
  One mutation per run dir; use a fresh `--run-dir` / run id.  Preview and its
  apply share one run dir (preview writes `preview_receipt.json` + the token;
  the apply writes `receipt.json`).  A token refusal before mutation writes
  only the preview record, so retrying after fixing drift is allowed
  (PITFALLS §1, §8).
- **`RECEIPT_INVALID`** (exit 1): schema validation failed — report as a tool
  bug, do not hand-edit a receipt to make it pass.
- **Token refusals** (exit 2): `TOKEN_INVALID`, `TOKEN_EXPIRED` (default TTL
  120 s), `TOKEN_REPLAYED`, `TOKEN_KIND_MISMATCH`, `TOKEN_TARGET_MISMATCH`,
  `TOKEN_STATE_MISMATCH`/`STATE_DRIFT` — create a fresh preview, pass the same
  `--run-dir` in both steps; a failed pre-mutation check does not burn the
  token.  Through MCP, pass the preview's `run_dir` path or its bare `run_id`
  (PITFALLS §17).
- **`TOKEN_REPLAYED` = the token already reached APPLIED (the apply committed)**
  → create a new preview.  A token apply that failed after consume
  (`rejected_receipt(_N).json` / `outcome_unknown_receipt(_N).json` /
  `saved_unverified_receipt(_N).json`): inspect that side receipt; if the
  project file and flags are unchanged you may retry the **same** preview with
  the **same** token and run dir; if `TOKEN_STATE_MISMATCH` → create a new
  preview.  `receipt.json` is written only by the committed token apply
  (PITFALLS §25; t43/G32).

## 6. Locks, stale locks, orphan daemon sessions

- **`PROJECT_LOCKED_BY_USER`** (exit 2): the `.gx3` file is locked by another
  process (e.g. open in GX Works3); `GxWorks3.open` checks
  `state.is_file_locked`.  Close the GUI project or work on a copy.
- **`PROJECT_LOCKED`** (exit 2, session) — two cases:
  (a) the project already has a **live write session in the same daemon**: a
  second write `open` is refused with stage `session`, `details.holder`
  (`session_id`, `pid`, `mode`, `readonly`, `started_at`, `path`) and
  remediation "project_close first or reuse the existing session_id (pass
  session_id on open to re-attach)".  Re-attach explicitly with the existing
  session id (`session open --project P --extra SESSION_ID`); a read-only open
  attaches to the live session for that path automatically;
  (b) a **foreign process** holds the per-project lock file
  `%LOCALAPPDATA%\gx3host\locks\<canonical-sha16>.lock` (`acquire_lock`).
  A dead-pid lock is stale: `acquire_lock` overwrites it and daemon start
  removes all dead-pid locks (`cleanup_stale_locks`).
- **MCP note:** `project_open` does not forward `session_id`.  After a write
  session is open, a second MCP `project_open` gets `PROJECT_LOCKED`; the MCP
  caller must `project_close` first or reuse the `session_id` from the first
  `project_open`.
- **Daemon killed with sessions open** (live: orphan run `20261226T160609`):
  `daemon.json` keeps the last registry write, including the session summary
  (`session_id`, `project_path`, `canonical_path`, `state`, `mode`,
  `readonly`, `started_at`, `host_pid`) written by `_write_registry` on open,
  close and late completion (PITFALLS §20).  `read_daemon()` returns `None`
  when the pid is dead.  On the next `serve` start:
  `recovered = {stale_daemon: <previous registry, token stripped>,
  stale_locks: [...], orphan_sessions: [...]}` is written to `daemon.json`;
  stale locks are removed; ping/open/call work again.  In the live run the
  restart reported `recovered.stale_daemon` pid 10940 +
  `recovered.orphan_sessions` with the session summary and cleaned the stale
  lock ([SESSION-TIMEOUT-LIVE.md](experiments/SESSION-TIMEOUT-LIVE.md)).
- **Orphan host/session re-attach (t54, live `20261226T234203`).**  The
  daemon's host is a reconnectable listener; `daemon.json` carries
  `host_endpoint` and per-session `host_project_id`.  After the daemon dies,
  the host keeps listening; the next `session start` **re-attaches** the same
  host and sessions (state `open`, lock re-acquired, `call info` works).  A
  session that was mid-call is adopted as `unknown` with `reattached_inflight`
  — do not retry blindly; re-read the file/sha and call `info` (a successful
  call returns it to `open`).  Older/connect-mode hosts, dead host pids, missing
  endpoints or a foreign live lock are only reported; the endpoint is cleaned
  up by recorded PID.  Check `session status` / `session list`;
  `daemon_after=null` and an empty `locks_after` are the clean end state.
- **Host-only kill** is detected immediately by host-process liveness polling
  (live: `OUTCOME_UNKNOWN` exit 1 in 0.078 s; GX child reaped), not only
  host-tree death.  If the host process is gone, the daemon retires it; do not
  reuse the old session state.

## 7. Simulator / GUI refusals

`SIMULATOR_FOREIGN` / `SIMULATOR_NOT_RUNNING` — a simulator is running but was
not started by this invocation (stop it, start your own), or none is running
(start it; C3/C5 need ownership).  `GUI_TARGET_MISMATCH` /
`GUI_BUTTON_UNAVAILABLE` — the bound GX Simulator3 window/button was not
ready; `WINDOW_LAYOUT_VIOLATION` — a window-layout change was detected; never
minimize/move/resize GX windows.  These are refusals before/around a GUI
action, not file mutations; no receipt recovery is needed, but inspect the
window state before retrying.

## 8. What NOT to do

- **Never auto-retry a mutating call after `outcome_unknown` / `HOST_TIMEOUT`**
  without inspecting the file sha/flags and the receipt first.
- Do not mutate the original directly or through `GX3_ATTACH`; work on a copy
  and publish with explicit C2 consent (`--apply`) after verifying.
- Do not reuse a run dir that has a terminal `receipt.json`; after a refusal
  or no-op look for `refusal_receipt*.json` / `no_op_receipt*.json` instead
  (no terminal receipt exists yet), and do not treat exit 3 / `NO_OP_IMPORT`
  / `rejected` / `VALIDATION_FAILED` as committed; do not publish a run that
  is not `committed` with a passing cold reopen.
- Do not assume the old "late completion → `open`" transition: since the
  per-call session change a late completion leaves the row `unknown` until a
  successful call; re-read the file and receipt before any mutation.
- Do not disable the readback/cold-reopen checks, and do not hand-edit a
  receipt or evidence file to turn a failure into a pass.
- Do not leave orphan host/GX/simulator processes behind; stop them by the
  recorded PIDs (`Gxw3Host.exe`, `GXW3.exe`, `Simulator3`).
- Do not treat `verified`, receipts, flags or `--apply` as authorization:
  they are accident guards under the same Windows account (PITFALLS,
  proposal §3.7).
