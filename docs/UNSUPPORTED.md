# UNSUPPORTED — what this build refuses, gates, or does not cover

As of 2026-12-26.  This is the honest list of refusals and untested boundaries
for `gxw3-control` on GX Works3 1.130 / FX5U.  It is grounded in the code and
the live evidence under [docs/experiments/](experiments/); the authoritative
capability status is [CAPABILITIES.md](CAPABILITIES.md) /
`registry/capabilities.json`.  `partial` / `unverified` registry rows are **not**
support claims.

**Platform:** Windows x64 only (tested on Windows 11); Linux and macOS are unsupported for live use.  The
offline suite is imported/run on `ubuntu-latest` in CI as a skip-guard check only: `gxw3ctl.simui` imports
without Win32 and its default backend refuses with `GUI_TARGET_MISMATCH`, Windows-only tests are skipped
(STATUS §11).  **Tested
environment:** GX Works3 1.130.0.1, FX5U, GX Simulator3 — other GX Works3 versions and CPU families are
untested.  **Evidence freshness:** the live evidence predates the pre-publication review fixes; those fixes
have offline regression tests only (STATUS §12).

## 1. Real PLC, SLMP and C4 — refused by the control plane

**Scope — control-plane policy plus partial host hardening, still not a security boundary.**  `REAL_PLC_DISABLED`
is enforced by `gxw3ctl`.  The default `host/Gxw3Host.cs` build compiles out the real-PLC-only host operations
(`online_close`, `logon`, `set_status_mode`, `set_run_status`, `upload_project`, `slmp`, `slmp_open`,
`slmp_close`) and a listening host requires the per-launch `hello` token passed by `gx3ctl.ps1`.  However,
`online_open`, `download` and `upload` remain callable because the simulator path uses the same OpenIF calls,
and the token is only an accident guard: same-user code can read the launch arguments/environment, launch its
own host or call GX Works3 COM directly; receipts and flags are likewise forgeable.  **Do not run on a
workstation connected to a real PLC.**  See README "Trust boundary".

- **Real PLC is hard-disabled in the control plane** (`C4`): `policy.assert_allowed` refuses every
  C4 operation with `REAL_PLC_DISABLED` (exit 2) before any host call —
  `gxw3ctl/policy.py` (`assert_allowed`, C4 branch), catalog in
  `gxw3ctl/errors.py`.  C4 ops in `policy.POLICIES`: `upload_project`,
  `set_run_status`, `set_status_mode`, `online_open`, `online_close`, `logon`,
  `slmp_remote`, `slmp_read`, `slmp_write`, `real_download`, `real_upload`.
  No flag, environment variable or artifact re-enables C4; `--allow-real-plc`
  is accepted as deprecated and ignored (`gxw3ctl/__main__.py` download/upload
  parser help; README).
- Registry rows `transfer.real_plc` and `slmp.real` are `blocked`; U-20 is
  blocked: no bench PLC, no wiring, no separate trust boundary/operator.
- **SLMP**: `gxw3ctl/slmp.py` exists for a real FX5U over Ethernet, but any
  SLMP endpoint is C4-off (CLI `--slmp` help: "C4 hard-off").  An FX5U
  simulated project has **no SLMP** (GX Simulator3 exposes SLMP only for
  iQ-R/iQ-L; `gxw3ctl/simui.py` module docstring, README — use target-bound
  button clicks instead).
- A session id can never be used for a real target: `target="real"`,
  `real_plc: true` or `allow_real_plc` in a session call are refused
  `SESSION_TARGET_MISMATCH` / `REAL_PLC_DISABLED` (`gxw3ctl/session.py`
  `_check_target`).

## 2. Attach / a project open in the GX Works3 GUI — read-only

- `GX3_ATTACH=1` / `AttachProject` is **inspection only** (`attach-info`,
  `info`, `export-xml`, `pous`, `validate`).  Every C1/C2 mutation through an
  attached or `GX3_ATTACH` project is refused `ATTACH_NOT_ALLOWED` (exit 2)
  before the host is called (`gxw3ctl/policy.py` `assert_allowed`, attach
  branch; catalog `gxw3ctl/errors.py`).  There is no `--allow-attach-edit`.
  An attached project is read-only (`READONLY_PROJECT`); see PITFALLS §10 and
  README "ข้อจำกัด (สำคัญ)".
- **Visible-GUI coexistence (E0d, live `20261226T214941`):** a visible GX
  Works3 GUI project A (`ui=0`, read-only) and a hidden-host copy B (`ui=2`,
  different file) are separate host/GX processes; B has no visible window, the
  foreground window and A's window rects/titles do not change, A remains
  usable, neither instance attaches, and both files stay byte-identical
  (`data/E0-VISIBLE-COEXIST-live-results.json`).  The default remains the
  hidden-host (`ui=2`) copy-first path; A was opened by our own host with
  `ui=0`, not a human double-click (one run).  Do not claim a visible GX
  Works3 window is a supported *mutation* target — editing a GUI-open project
  still requires close-project → work on a copy → C2 publish (`--apply`).
- Editing a GUI-open project: close the project in GX Works3, work on a copy
  through the gate, then publish with C2 consent (`--apply`) — see
  [MIGRATION.md](MIGRATION.md) and [RECIPES.md](RECIPES.md).

## 3. Window-layout invariant (C-1)

- GX Works3 and GX Simulator3 windows are **never minimized, moved, resized or
  repositioned**.  `gxw3ctl/simui.py` only posts `BM_CLICK` to target-bound
  buttons (`RUN`/`STOP`/`RESET`) with a rect check before/after each click;
  the static guard and target-binding tests are in
  `tests/test_policy_simui.py`.  A detected layout change is
  `WINDOW_LAYOUT_VIOLATION` (`gxw3ctl/errors.py`).
- `simui` RUN/STOP/RESET are the established C5 path.  The C5 opt-in flag
  `--allow-gui-fallback` is plumbed (CLI + `GxWorks3(allow_gui_fallback=...)`)
  and the policy op `gui_fallback` exists (C5; refused `GUI_FALLBACK_REQUIRED`
  exit 2 with an audit line unless opted in), but **no new UIA/GUI path is
  implemented in this repo yet** — the flag is plumbing + guard, not a tested
  alternative automation path (`policy.ops_is_new_gui_path`,
  `policy.assert_allowed`).
- Window-layout changes are outside scope (proposal §3.6).

## 4. Simulator and device boundaries

- C3/C5 operations require a simulator **owned by this invocation**; a
  foreign running simulator is refused `SIMULATOR_FOREIGN`, an unstarted one
  `SIMULATOR_NOT_RUNNING` (`gxw3ctl/policy.py` `assert_allowed`;
  `gxw3ctl/errors.py`).  A stale pre-existing simulation must be stopped;
  start simulation from the same invocation that writes.  Offline tests cover
  the foreign/unstarted refusal for `write_devices` and the PLC button path
  (`tests/test_acceptance_gaps.py`).  **t53 live `20261226T225042`:** a
  foreign pre-existing simulator (B attached read-only to A's visible owner
  project) is refused `SIMULATOR_FOREIGN` before the host for `write_devices`
  and `sim_start` is refused before the host (`READONLY_PROJECT`); the owner
  second `sim_start` is `already=true`.  The raw host second
  `View.StartSimulator` returned **hr=1 rc=0x1015** on 1.130 and maps to
  `GX_ALREADY_SIMULATING` (both 0x1015/0x1026 accepted; 0x1026 not reproduced
  live, unit-tested; `tests/test_sim_already.py`).
  `Project.stimulate()` / `Project.plc_state()` are the U-14 helper
  API (t23; live smoke in the scan re-verify run `20261226T171420`).  Window
  rect: the earlier SIM live run recorded a few-px shift between steps (each
  click's own rect check passed); the t45 re-measurement (`20261226T175332` /
  `T175434`) recorded **0** rect changes over 26 boundary snapshots (creation
  sampler 68 samples, 0 changes; layout-changer API hits 0), GX Works3
  `[289,65,2209,1124]` and GX Simulator3 `[1149,1176,1419,1435]` constant — the
  shift was not reproduced (audit G22 closed by measurement, not by changing
  the tool).
- Device writes are limited to the simulator allowlist
  `X/Y/M/B/L/SM/D/W/R/SD`; anything else is `DEVICE_NOT_ALLOWED` before the
  host (`gxw3ctl/errors.py`; README).  Devices outside those families have no
  `K4` mapping (README).  `Z` / index-register devices cannot carry a device
  comment (`DEVICE_NOT_COMMENTABLE`, PITFALLS §5).
- FX5U simulator quirks (README "ข้อจำกัด (สำคัญ)"): `SetPlcRunStatus` /
  `GetPlcRunStatus` fail (`rc = 0x1001` / `0x2C039001`), `SetPlcStatusMode`
  returns 0 but does not change RUN/STOP; download while RUN returns `0x1023`
  (STOP first — `download` defaults `stop_sim=True`); `write_mode` 1/2/3
  returns `0x1001`.  RUN/STOP/RESET go through the target-bound
  `GX Simulator3` buttons (`plc_run`/`plc_stop`/`plc_reset`).
- **`remote run|stop|reset PROJECT --sim` with no live session-daemon session
  still cannot own a simulator (G35 residual).**  The daemon route
  (`session start` + `session open --project P`, then `remote ... --sim`)
  keeps a simulator-owning `Project` alive and is the supported CLI path
  (P0d live: `20261226T211126`).  Without a matching daemon session `remote`
  opens a fresh `Project` whose `_sim_owner` is false, so a simulator started
  elsewhere is refused `SIMULATOR_FOREIGN` (or `SIMULATOR_NOT_RUNNING` when
  none is running) before any click; the in-process API path (call
  `sim_start()` first) still works and its committed receipt carries
  `gui_actions`.  `remote stop` never auto-starts a simulator.
- **Post-RESET read through the same simulator session (G36; resolved live
  2026-12-26 `20261226T213835`).**  After a committed `remote reset` /
  `plc_reset` click the Open Interface link drops for ~0.5–1.5 s (`is_online`
  false, `read_devices` rc `0x01808201`); `plc_reset` waits for `is_online` and
  `read_devices`/`plc_state` retry only that code (5 s window), after which
  reads succeed on the same session/host.  Remaining boundary: the live RESET
  already waited for the link, so the retry window itself is **offline-tested
  only**; a link still down after 5 s fails with `GX_LINK_DOWN` and the session
  stays open.  No online reconnect is required (`online_close`/`logon` are
  compiled out and were not used).
- Hardware configuration is **read-only** (`hardware()`); OpenIF has no
  method to create/edit modules — use `export-plc-format` /
  `import-plc-format` (C2, `--apply`) + rebuild/save (README).
- `download` / `upload` target the simulator only; real-PLC operations are refused by the control plane
  (control-plane policy only — see §1).

## 5. Authoring limits (live-observed on 1.130/FX5U)

- **Ladder callers are two-stage.**  One import carrying an FB/FUN declaration
  *and* a ladder caller with `FBCALL`/`FUNCALL` fails
  `GX_IMPORT_FAILED` `0x1903` / `rc 6403` / `importErrors=136` (E2, E2b;
  PITFALLS §14, §19).  Import the declaration first, then the caller with
  `allow_fb_call=True` (`Project.edit_ladder`, `authoring.
  build_pou_update_import`, or the one-call helper
  `Project.add_st_pou_with_caller`).  `validate_instructions` still refuses a
  same-import FBCALL/FUNCALL list by default.
- **Same-import with an ST caller is allowed**: `fun_st_same_import` (F_Add
  declaration + ST `ProgST` in one import, with scan registration) committed
  and read `D0=7` (E2c).  The `0x1903` failure is specific to the ladder
  call-block caller.
- **Do not use GX instruction mnemonics as FB/FUN pin or label names.**
  Live-confirmed `sum` and `sel` (SUM/SEL) make the caller rebuild fail with
  one error `0x00001AA0` (`rc=6816`, `hr=1`); renaming to `vSum` / `vSel`
  committed and behaved correctly (E2c probe round and "What failed first").
  The validator guard is **conservative, not fully live-verified**:
  `gxw3ctl/mnemonics.py` holds a 984-name seed derived from the reference
  instruction tables under `refs/`; only `sum`/`sel` are live-verified
  (`VERIFIED_INSTRUCTION_LABEL_CONFLICTS`, matched case-insensitively).  The
  other seed names are matched for all-lower or all-upper spellings only, so
  camelCase labels such as `bIn` are accepted.  `validators.label_name_problems`
  reports the conflict as a `reserved_word` error ("... cannot be used as a
  label name; rename it"); `gxw3ctl/errors.py` maps `0x1AA0` →
  `GX_REBUILD_FAILED`.  When in doubt, rename (see the follow-up section of
  [E2c](experiments/E2c.md)).
- **ST programs must be registered in the MAIN scan resource to execute.**
  E2c `fun_st_caller_plain` (no registration) committed, cold-reopened equal
  and compiled but stayed `D0=0`; the same program registered in MAIN
  (`[ProgPou, ProgST]`) read `D0=7` (`fun_st_caller`).  Current core:
  `authoring.build_import` / `authoring.build_st_pou_import` (and
  `build_pou_import`) take `register_scan=True` by default and
  `Project.add_st_pou(..., register_scan=True)` add the new program's
  `pouInstance` to the verified MAIN scan resource
  (`gxw3ctl/authoring.py` `_main_scan_resource` /
  `_register_program_in_scan`; pinned by `tests/test_program_scan.py`).
  With `register_scan` left on and a new program requested but no single
  verified MAIN resource in the export, the build **raises** instead of
  silently producing an unscanned program; `register_scan=False` opts out and
  builds the old payload (unscanned).  Payloads built before that fix, or
  with the opt-out, remain unscanned.  The E2c receipts predate the core fix
  and still show the pre-fix behaviour.  The U-19 live tool
  (`tools/live_u19_variants.py`) no longer injects the MAIN-scan workaround
  (t30); **live re-verify t16 run `20261226T171420`** (25/25 checks) confirmed
  the core-built payload carries one MAIN scan resource with `[ProgPou 0/1,
  ProgST 1/2]`, the re-export matches and Simulator3 reads `D0=7`, plus the
  `stimulate`/`plc_state` smoke (`data/SCAN-VERIFY-live-results.json`; [VERIFY](VERIFY.md) §1).
- **Functions**: `add-st --type function` needs `--return-type` (primitive)
  and at least one `VAR_INPUT`; the ST body assigns the function name
  (`F_Add := inA + inB;`); functions are declared `isEnEno="false"` (E2b).
  Not exercised: EN/ENO on functions, non-primitive returns, DINT/REAL pins,
  FB `VAR_IN_OUT`, global FB instances, other CPUs, ST programs with local
  `VAR` labels, multiple ST programs, scan order beyond appending after
  `ProgPou`, positional/compact ST call forms (only the named-argument form
  `F_Add(inA := 3, inB := 4)` was sent to GX) — see E2c limits.
- **GX compile-error text is not exposed** by the host (only error counts), so
  the `sum`/`sel` cause was established by the controlled rename, not by a GX
  message (E2c "Confidence and limits").
- **Caller blocks have no CLI fast path**: `write-ladder` rewrites a ladder
  body with `allow_fb_call=False` by default (it now runs the FB/FUN block
  pre-check); `Project.write_ladder(allow_fb_call=True)` is API-only and the
  CLI has no allow-FBCALL flag.  `FBCALL`/`FUNCALL` callers use the API
  (`Project.edit_ladder(..., allow_fb_call=True)` or
  `add_st_pou_with_caller`) inside a `GX3CTL_ENTRY` script — see
  [RECIPES.md](RECIPES.md).  `edit_ladder` is not a CLI command.
- **Idempotent re-apply**: a fresh-token apply of an already-applied change
  ends as `NO_OP_IMPORT` (exit 3) after import/rebuild **without a second
  save**; the file stays unchanged.  Non-zero exit is by design — do not
  claim "apply twice commits twice" and do not retry in a loop.
- **Token retry until APPLIED (G32, t43; offline)**: `TOKEN_REPLAYED` is
  returned only when `applied_at` is set (the apply committed).  A token
  consumed by an attempt that did not reach APPLIED is retryable with the same
  token while every binding re-validates (incl. `state_hash`); drift →
  `TOKEN_STATE_MISMATCH` → fresh preview.  Such failed attempts write
  `rejected_receipt(_N).json` / `outcome_unknown_receipt(_N).json` /
  `saved_unverified_receipt(_N).json` / `no_op_receipt(_N).json` instead of
  `receipt.json`; `outcome_unknown` stays one attempt / no auto-retry.
  Tested offline (`tests/test_token_retry_until_applied.py`) and **live**
  (`20261226T224606`, 24/24): host death during `import_xml` wrote
  `outcome_unknown_receipt.json` with the token consumed/not applied and the
  file unchanged; the same token + payload on a fresh host committed (cold
  reopen equal), and replay after APPLIED returned `TOKEN_REPLAYED` exit 2.
  See [experiments/M1M2-CLOSURE.md](experiments/M1M2-CLOSURE.md).
- **Device-comment failure codes**: `COMMENT_ENTRY_LOST` is in the error
  catalog only — commit maps comment check failures to
  `COMMENT_COUNT_UNCHANGED`; the abort-before-save and the receipt's
  `comments_no_entry_lost` check are real and tested.
- **Row-level `_DC.db` editing** is experimental: `DelFlag=1` is not a
  delete (delete the `COMMENT_DATA` row), and GX `save` after a row edit was
  not tested; default remains full-list merge + readback + explicit remove
  (PITFALLS §15, E4b).
- FBD/SFC body authoring is out of scope; only the tested ladder/ST shapes
  are covered.  Other CPUs (R/L/iQ) were not exercised.

## 6. Session daemon / MCP limits

- Per-op timeouts: 120 s default, 300 s for build/import-style methods,
  override with `timeout` seconds (0.01–3600; `gxw3ctl/session.py`
  `_handle_call`).  A timed-out call returns `HOST_TIMEOUT` exit **124** with
  `outcome_unknown` and `leave_state {modified: unknown, compiled: unknown}`;
  only its own `call_id` is marked.  Calls that never ran (still queued at the
  timeout, closed while queued, or no longer tracked) are recorded in
  `row["skipped_calls"]` (`reason`: `timeout` / `closed` / `gone`) and never
  execute; `recovered_after_timeout` is only the late completion of a timed-out
  **running** call, which leaves the row `unknown` until a later successful
  call moves it to `open` (t24/t38/t42).  `ping`/`list` stay answerable while
  the op is in flight.  A second write `open` without `session_id` is
  `PROJECT_LOCKED`; re-attach with `session open --project P --extra
  SESSION_ID`, read-only open attaches; `close` sets the row `closed` and
  refuses queued calls (`SESSION_ERROR`, `reason=session_closed`, `executed=False`).
- A truly stuck host was driven live in t52 (`20261226T221612`, 24/24: real
  hidden host suspended with `NtSuspendProcess`; `info` timeout 0.5 s →
  `HOST_TIMEOUT` 124 / `outcome_unknown` while `ping`/`list` stayed
  answerable; late `recovered_after_timeout`, host + GX child gone).  FIFO
  fairness / 3-writer hammering `20261226T221845` (21/21) and 24-reader
  fairness `20261226T225300` (21/21; queued_max 24, exec_order 1..25) were
  benchmarked live; [U16-STUCK-FAIRNESS.md](experiments/U16-STUCK-FAIRNESS.md),
  [M1M2-CLOSURE.md](experiments/M1M2-CLOSURE.md).
- Session ids are target-bound; a wrong mode/path is `SESSION_TARGET_MISMATCH`;
  a session never carries a real PLC target.  `save_as`'s `path` must match
  the session's canonical path.
- MCP is a stateless JSON-RPC stdio server: file-mutating tools are two-step
  (`token` + `run`), simulator/device tools are single-step and policy-gated;
  `kind != operation` and real-transfer capabilities are hidden.  Mutating
  tools were gated on the U-12b live condition: the live doctor run completed
  in t2 ([U12B-LIVE.md](experiments/U12B-LIVE.md), 14/14 checks).  Schema
  parameters are forwarded and change the checks reported (e.g.
  `write_devices` `bits` feeds the `readback` check; `comments_apply`
  `remove` feeds the comment count/readback checks — audit G23 covered in
  offline tests); `timeout` `10**400` is refused `INVALID_INPUT`, and
  `HOST_TIMEOUT` is driven end-to-end through `call_tool` offline.  An
  optional per-call `timeout` (0.01–3600 s) is forwarded to the daemon call
  (`gxw3ctl/mcp_server.py`, `tests/test_mcp_timeout.py`).  **Live MCP timeout
  run `20261226T171217`** (17/17 checks): `save` with `timeout=0.02` →
  `HOST_TIMEOUT` 124, in-flight `ping` 6.4 ms / `sessions_list` 23.3 ms, late
  completion 11.182 s with row `unknown`, `open` after a successful call,
  receipt run_id == token run_id, clean stop
  (`data/MCP-TIMEOUT-live-results.json`).  `project_open` does not forward
  `session_id`: after a write session is open, a second MCP `project_open` gets
  `PROJECT_LOCKED` — `project_close` first or reuse the `session_id` from the
  first `project_open`.
- Orphan host/session on restart (t54, live `20261226T234203`): the daemon's
  host runs as a reconnectable `--reaccept` listener; `daemon.json` records the
  host endpoint and each session's `host_project_id`, and the next daemon
  **re-attaches** the still-open host + sessions (same host pid/session, state
  `open`, writer lock re-acquired, `call info` works).  A session that had an
  in-flight call is adopted as `unknown` with the old calls in
  `reattached_inflight` (never replayed).  An orphan from a connect-mode/older
  host, a dead pid, a missing endpoint or a foreign live lock is only
  **reported** (`recovered.stale_daemon`, `orphan_sessions`); the endpoint is
  shut down/terminated by recorded PID.  The host launch token is stored in the
  same-user `daemon.json` (accident guard, not a security boundary); tokens are
  stripped from `recovered.stale_daemon`.
- A host-only kill is detected by host-process liveness polling (live: 0.078 s,
  `OUTCOME_UNKNOWN` exit 1, GX child reaped); a real timeout still maps to
  `HOST_TIMEOUT` 124.
- No remote/HTTP/SSH MCP, no multi-user daemon, no relay.

## 6.x Live unsupported findings on 1.130/FX5U (capability sweep t54)

These are exercised live and found **not usable** on GX Works3 1.130.0.1 /
FX5U (raw [CAPABILITY-SWEEP-live-results.json](experiments/data/CAPABILITY-SWEEP-live-results.json),
[M2-RESIDUALS-LIVE.md](experiments/M2-RESIDUALS-LIVE.md)); they stay
non-verified and are not promoted:

- **`object.rename`** — `RenameObject` object_type 1 returns rc 0, then every
  `ExportProjectXml` in that session returns `0x1901` (MELSOFT application
  error, "Please restart.") in hidden (ui=2) and visible (ui=0) modes; save
  does not restore export. The pipeline ends `OUTCOME_UNKNOWN` before save
  (file unchanged).
- **`object.delete`** — `DeleteProjectViewObject` on an imported ST FB returns
  `0x1902` for object_type 1/8 and `0x1001` for others; the POU remains.
- **`object.comments_read`** — `GetLabelDeviceComment` (host `comments`) fails
  with the tested argument shapes (`0x1001` empty context, `0x5202` with a POU
  context); device-comment reads via export/model work (`device_comments.model`).
- **`monitor.all_pou`** — `MonitorAll`/`MonitorPOU` return rc `0x1a03` for
  actions 0/1/2, even with `online_open` and a RUN simulator; `monitor_read` /
  `read_typed` (device reads) work.

## 7. Explicitly out of scope

From proposal §3.6 / §10 and the README: UI automation as the primary/default
path; FBD/SFC body authoring; MX Component; hardware-configuration editing;
remote SSH/HTTP MCP; multi-user use; library operations; copying of
proprietary/AGPL code; real-PLC operations; minimizing/resizing/moving/
positioning GX windows.

## 8. Evidence caveats

- `verified` = team-reviewed evidence under the same Windows account, not
  tamper-proof authorization; flags/artifacts/receipts can be forged by the
  same account (STATUS, PITFALLS, proposal §3.7).  All 8 evidence files carry
  a `self-review` reviewer string — **no independent evidence review exists**,
  and the Thai/English reviewer sign-off for U-18 is not evidenced.
- Live evidence is from one machine/build: GX Works3 1.130.0.1, FX5U, hidden
  host (and GX Simulator3 where stated).  Other builds/CPUs are not covered.
- **Kill host mid-save / mid-import** is covered live in t45
  (`20261226T175809`): both cases ended `OUTCOME_UNKNOWN` (exit 1, receipt
  `outcome_unknown`), one attempt, no auto-retry, no orphan/lock left; the
  mid-save copy's sha changed after the kill because the GX child completed the
  save (`3b6698f5…` → `fc3f5211…`), the mid-import copy's sha stayed unchanged,
  both reopened `ok`/`diff_equal=true`.  Visible-GUI coexistence was later
  exercised (E0d, live `20261226T214941`; `data/E0-VISIBLE-COEXIST-live-results.json`)
  and the E0b/E0d decisions are recorded in `registry/decisions.json` +
  `gxw3ctl/policy.py` (G1/G2 closed, t51).  The audit snapshot's remaining open
  GAPs are listed in [STATUS.md](STATUS.md) "Known gaps" item 10; the final
  re-audit is [ACCEPTANCE-AUDIT-FINAL.md](experiments/ACCEPTANCE-AUDIT-FINAL.md)
  (t29), with the delta addendum
  [ACCEPTANCE-AUDIT-FINAL-ADDENDUM.md](experiments/ACCEPTANCE-AUDIT-FINAL-ADDENDUM.md)
  (t47, after t43–t49).
- `registry` statuses `partial` / `unverified` / `blocked` are not support
  claims; see [CAPABILITIES.md](CAPABILITIES.md) and [STATUS.md](STATUS.md).
