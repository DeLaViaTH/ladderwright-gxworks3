# PITFALLS — evidence-backed lessons (see `docs/experiments/`)

Each item records the symptom, the evidence, and what the tool now does.

## 1. Reusing a run directory produces `RECEIPT_IMMUTABLE`
- **Symptom:** a second operation pointed at the same `--run-dir` fails with
  `RECEIPT_IMMUTABLE: refusing to overwrite …\receipt.json`.
- **Evidence:** E1 first rerun (2026-12-26); the original receipt was kept and
  the second run never executed its mutation.
- **Fix / rule:** every mutation needs a fresh run id (or a fresh `--run-dir`
  holding no `receipt.json`). Preview and its apply *do* share one run dir:
  a preview writes `preview_receipt.json` + `token.json` and leaves
  `receipt.json` for the apply. A token refusal before mutation also writes
  only the preview record, so retrying after fixing drift is allowed.

## 2. `0x1903` is **not** "missing PRM" on 1.130/FX5U
- **Symptom:** the seeded catalog said "import into a project without PRM may
  be partial".
- **Evidence:** E1 — a fresh, **no-PRM** project imported a valid ST FB payload
  with 0 errors, rebuild 0/0/0, committed save and equal cold reopen; the PRM
  preset made no difference. E4a — the same code `0x1903` came back for a
  deliberately invalid payload (comment row inside a rung).
- **Fix / rule:** the catalog entry is now `GX_IMPORT_FAILED` ("validate the
  payload; do not assume missing PRM"). Run `validate --xml` / check comment
  placement before blaming PRM.

## 3. A fresh generated ladder project already has a body row — `END`
- **Evidence:** E1: `prog_body_ladder_count=1`, `export_has_executable_rows`
  saw only `END`.
- **Rule:** the "empty body" factor is effectively true; do not write logic
  assuming zero rows, and do not count `END` as executable user code.

## 4. Ladder comment rows must start a rung
- **Evidence:** E4a good ladder (`;*` before `LD`) committed, read back
  identically and cold-reopened; a comment placed between `LD`/`OUT` returned
  import error (0x1903) and left the file byte-identical; validators report
  `comment_inside_rung` / `comment_row_placement`.
- **Rule:** emit `;* text` only immediately before a rung head (`LD/LDI/…`);
  don't rely on GX to "fix" misplaced rows.

## 5. Device comment import replaces the whole list
- **Evidence:** E4a merge run: existing comments preserved, one added, one
  explicitly removed; readback `comments_readback`, `comments_no_entry_lost`
  and `comments_count` passed. `verify_comments` originally flagged an
  explicitly *changed* existing device as "lost"; fixed to compare against the
  merged expectation.
- **Rule:** always merge `existing + changes - explicit remove` and send the
  full list. `Z`/index-register devices are refused before any host call
  (`DEVICE_NOT_COMMENTABLE`).

## 6. A 1.130 save rewrites the archive; raw export bytes are not a stable oracle
- **Evidence:** E0: saved copy sha changed from the sample
  (`3b6698f5…` → `e1786ef4…`), the saved archive has **no**
  `ConvertData/Progress.txt`, and a cold reopen added 10 chars to the export
  while the semantic diff stayed equal. Canonical hash stayed
  `bc5bd192…7bc3`.
- **Rule:** compare with `diff-xml` / canonical hash; use raw sha only for
  change detection and backup integrity; fingerprint falls back to
  `zip_config_progress_stdb`.

## 7. Backup retention must order by the stamp in the backup name, not mtime
- **Symptom:** live E4a final run failed with
  `BACKUP_FAILED … [WinError 2] … rolling\e4a_comments.<stamp>.<sha8>.gx3`
  even though the backup had just been copied.
- **Cause:** `shutil.copy2` keeps the **source** project mtime on the backup;
  `_prune` sorted by mtime, so once 10 rolling backups existed the brand-new
  backup (with an old copy2 mtime) was treated as the oldest, deleted, and the
  following `getsize` failed.
- **Fix:** `_prune` sorts by the UTC stamp embedded in the backup filename
  (mtime as tiebreaker); regression test
  `test_backup_with_old_source_mtime_keeps_newest`. Backup failure aborts
  before any host mutation (existing `BACKUP_FAILED` test).

## 8. Token binding: same run dir, and a failed check must not burn the token
- **Evidence:** offline tests (`tests/test_m1_m2.py`, `tests/test_token_retry_until_applied.py`) + live M1 acceptance: replay **after APPLIED** → `TOKEN_REPLAYED` (live replay refused with `exit 2` and the file unchanged), `TOKEN_STATE_MISMATCH` when the file drifts, token stays unconsumed after a failed state check.  A token consumed by an attempt that did **not** commit stays retryable with the same token while every binding incl. `state_hash` still holds (G32/t43; §25); failed token-bearing attempts write side receipts (`rejected_receipt(_N).json` / `outcome_unknown_receipt(_N).json` / `saved_unverified_receipt(_N).json` / `no_op_receipt(_N).json`) and `receipt.json` exists only for the committed/APPLIED apply.
- **Rule:** preview and apply share `--run-dir`; bindings are
  run_id + file-sha/flags + payload hash + tool kind + target. Token = accident
  guard, not authorization (same-account tampering is possible).

## 9. `publish` and `restore` are C2 and re-verify before touching the target
- **Evidence:** live M1 acceptance: publish over a target copy `committed`,
  backup sha equalled the original, published file equalled the work copy,
  reopened with the new POU, then restore put the original bytes back; without
  `--apply` publish was `POLICY_REFUSED`. Offline: cold-reopen re-verify
  failure raises `PUBLISH_REFUSED` (exit 6) and leaves the target untouched.
- **Rule:** work on a copy, publish with `--apply`, keep the backup path from
  the receipt.

## 10. `GX3_ATTACH` / `AttachProject` is read-only now
- **Rule:** `GX3_ATTACH=1` (or `attach`) is allowed only for inspection;
  mutating calls are refused with `ATTACH_NOT_ALLOWED` before any host call.
  The old README recipe that mutated a GUI project via attach no longer
  applies. Closing a project only closes handles owned by our host pid.

## 11. Simulator buttons are clicked, but window layout is never changed
- **Rule (v2.1):** clicking GX Simulator3's STOP/RUN/RESET (target-bound by
  pid + title + button text) is allowed; `ShowWindow` minimize/maximize,
  `MoveWindow`, `SetWindowPos` on GX/sim windows are forbidden by a static
  guard (`tests/test_policy_simui.py`). Fallback UIA needs
  `--allow-gui-fallback`.

## 12. Real PLC is hard-off in the control plane (not a host boundary)
- `upload-project` from a real PLC, SLMP, and download/upload to a real PLC
  return `REAL_PLC_DISABLED`; `--allow-real-plc` is accepted but ignored.
- **Scope:** the refusal is enforced in the Python control plane.  The default
  host build compiles out the real-PLC-only ops (`online_close`, `logon`,
  `set_status_mode`, `set_run_status`, `upload_project`, `slmp`, `slmp_open`,
  `slmp_close`) and a listening host requires the launch-token `hello`, but
  `online_open`, `download` and `upload` remain callable for the simulator
  path, the token is only an accident guard, and a local process/agent can
  bypass `gxw3ctl` (or launch its own host).  Never treat `REAL_PLC_DISABLED`
  as a host/security boundary or run on a machine connected to a real PLC.

## 13. A RUN program can overwrite a device you just wrote
- **Symptom:** `write_devices(bits={"M0": 1}, words={"D100": 1234})` on the
  sample-derived project returned `READBACK_MISMATCH` with
  `want {M0:1, D100:1234}` vs `got {M0:0, D100:1234}` (exit 3).
- **Cause:** the E4a test ladder is `LD X0; OUT M0; …` with `X0=0`, so each scan
  drives `M0` to 0 in RUN; `D100` is not driven and read back correctly.
- **Rule:** this is the gate working, not a write failure.  Write devices that
  the program does not drive (e.g. `M10`) or stop the PLC first; never disable
  the readback check.  Verified in `SIM-M0-LIVE.md` (M10 write committed,
  readback `{"M10": 1, "D100": 1234}`).

## 14. FBCALL cannot be imported together with its FB declaration (E2)
- **Symptom:** one PLCopen payload that adds a new ST FB **and** a ladder
  program calling it with `FBCALL FB (instance)` fails with
  `GX_IMPORT_FAILED`/`0x1903`, details `rc=6403`, `data.errors=136`, exit 3;
  the FB is not added and the caller stays `["END"]`.
- **Evidence:** E2 same-import case (`E2-same-import-rejected-…json`);
  declarations-only and caller-only imports of the staged path had 0 import
  errors and cold reopen equal, and Simulator3 showed `X0=1 → M0=1`,
  `X0=0 → M0=0` (both without PRM and with PRM-first).
- **Fix / rule:** import the FB declaration first, rebuild/save, then rewrite
  the caller ladder with `edit_ladder(..., allow_fb_call=True)` (or
  `build_pou_update_import(..., allow_fb_call=True)`).  The caller block is
  `;*;FB BLK START / OUT inst.EN / OUT inst.<input> / LD … / FBCALL FB (inst) /
  <param rows> / ;*;FB BLK END`, plus a local label `inst : FB` in the caller.
  `validate_instructions` still refuses a same-import FBCALL list by default.
- **Also fixed:** the comment-row rules treated GX's internal
  `;*;FB BLK START/END` markers as user comment rows and reported
  `comment_row_placement` while building the E2 payload; the markers are now
  exempt (tests `test_fb_block_markers_are_not_comment_rows`,
  `test_fb_call_block_marker_rows_allowed_in_update`).

## 15. Row-level `_DC.db` editing works, but `DelFlag=1` is not a delete (E4b)
- **Evidence:** E4b on 1.130/FX5U: updating `COMMENT_DATA.CmtData`, inserting
  a new `DEVICE_DATA` + `COMMENT_DATA` pair, and deleting the comment row were
  all reflected in GX's export **at open, with no rebuild/save**; setting
  `DelFlag=1` was ignored (comment still exported).  `DEVICE_DATA.SEQ` and
  `COMMENT_DATA.SEQ` are independent sequences; the join is
  `COMMENT_DATA.DeviceSEQ = DEVICE_DATA.SEQ`; `CmtNo=6` maps to XML comment
  number 7.
- **Rule:** GX's explicit remove deletes the `COMMENT_DATA` row and leaves the
  device row (which may then have no comment).  Row-level code must allocate
  unique pairs itself.  The default remains full-list merge + readback +
  explicit remove; row-level stays experimental; GX `save` after a row edit was
  not tested.

## 16. Simulator: `StartSimulator` alone runs the program; `K4X0` is not a device (E5)
- **Evidence:** E5 on 1.130/FX5U: after only `sim_start` (no `download`) and a
  `plc_run` click, `write_devices(bits={"X0": 1})` made the ladder
  `LD X0; OUT M0` drive `M0=1`; `X0=0` gave `M0=0` — identical to
  download-then-sim.  `write_devices(bits={"K4X0": 1})` was refused before the
  host (`DEVICE_NOT_ALLOWED`, exit 2).
- **State reads:** `SD203` 0 (RUN) / 2 (STOP), `SM403` 1 / 0, `SD200` 0 / 1,
  `SD0` 0 over the run.  Right after `sim_start` `SD203=0`/`SM403=1` while
  `SD201` (LED) still reads `0`; after the RUN click `SD201=16`, after STOP
  `SD201=0`.
- **Rule:** default = compile copy → `StartSimulator` (no download); write
  bit names (`X0`), not block forms; read `SD203/SM403/SD0` (not
  `GetPlcRunStatus`, which fails `0x2C039001`); see
  [SIMULATOR.md](SIMULATOR.md).

## 17. Session daemon: venv launcher pid and list-result responses (live-found)
- **Symptom 1:** `session.start_daemon()` raised `HOST_UNAVAILABLE` after 20 s
  even though `daemon.json` existed and answered `ping`.
  **Cause:** on this machine `.venv\Scripts\python.exe` is a launcher shim;
  the child interpreter's pid is in `daemon.json`, not the `Popen` pid.
  **Fix:** readiness = a live registry entry that answers `ping`; the result
  carries `pid` (daemon) and `launcher_pid` (Popen).
- **Symptom 2:** the first daemon `call` returning a list (`pous`,
  `read_ladder`) killed the daemon; the client saw `ConnectionResetError`.
  **Cause:** the serve loop did `(response.get("data") or {}).get("shutdown")`,
  which fails on a list.
  **Fix:** `_is_shutdown_ack(response)` (dict data with truthy `shutdown`);
  regression tests `test_start_daemon_accepts_child_pid_and_ping`,
  `test_shutdown_ack_ignores_list_results` (`tests/test_m1_m2.py`).  Live
  evidence: [experiments/SESSION-MCP-LIVE.md](experiments/SESSION-MCP-LIVE.md).
- **Symptom 3 (round 3, live):** MCP two-step apply returned `TOKEN_INVALID`
  although the token came from the preview of the same call.
  **Cause:** the script passed the bare preview `run_id` (`20261226T085335…`) as
  the API's `run_dir` kwarg; `run_dir` is a **directory override**
  (`state.run_dir(run_id, override)` treats it as a path), so
  `validate_token` looked for `token.json` in the wrong directory.
  **Fix:** the MCP surface resolves a bare run id under the runs root and also
  accepts the absolute `run_dir` returned by the preview; `next` now carries
  both `run_id` and `run_dir`.  Pass `run_dir` = preview `run_dir` (or the
  bare `run_id` through MCP).  Proof: live run `20261226T155359` committed with
  the token consumed ([SESSION-MCP-LIVE](experiments/SESSION-MCP-LIVE.md)).

## 18. Session ids are target-bound; hung host ops are 124 with unknown state (round 3)
- **Rule:** a session id is bound to one target (`target_binding = {mode,
  path, real_plc:false}` at open).  A `call` may carry `target` (string or
  `{mode|kind, path, real_plc}`); anything that does not match the binding is
  refused `SESSION_TARGET_MISMATCH` (exit 2) before the host is touched, and
  `allow_real_plc`/`real_plc` is always refused `REAL_PLC_DISABLED`.  `save_as`
  is the only method whose `path` kwarg is a target and must match the
  session's canonical path.
- **Rule:** a host call that does not finish within the per-op timeout
  (default 120 s; build/import/save-as style 300 s; override with
  `"timeout"` seconds on the call) returns `HOST_TIMEOUT` with exit **124**
  and `details = {outcome: outcome_unknown, leave_state: {modified: unknown,
  compiled: unknown}, session_state: unknown}`.  The row stays `unknown` until
  the late op returns (`recovered_after_timeout`), and `ping`/`list` stay
  answerable while the op is stuck (op runs in its own thread under the global
  host lock).  Do not auto-retry; re-read the file sha and the receipt first.
  Covered offline by `FastSessionDaemonTest` in `tests/test_m1_m2.py`; not
  driven against a really stuck GX host.  **Round-5 update (t24/t38/t42):** the
  late completion records `recovered_after_timeout` but leaves the row
  `unknown`; only a later successful call moves it to `open`.  A queued call
  skipped by a timeout/close goes to `skipped_calls`, never to
  `recovered_after_timeout` — see §21.
- **Rule (MCP two-step):** file-mutating MCP tools (`apply_xml`, `write_st`,
  `write_ladder`, `add_st_pou`, `add_ladder_pou`, `apply_model`,
  `comments_apply`, `save`) never commit without a preview token: a call
  without `token` is forced to `dry_run=True` and returns
  `preview_required`, `token`, `run_id`, `run_dir`; the apply call passes
  `token` + `run_dir` (the preview `run_dir` path or bare `run_id`).  Token
  without `run_dir` or `run_dir` without token is refused before the daemon.
  `save` validates and consumes the token like the import paths.  Simulator
  and device tools stay single-step (no project file to bind a preview to).

## 19. Function POU `<returnType>` is a child element; FUNCALL is two-stage like FBCALL (E2b)
- **Symptom (live, E2b first attempt):** importing a new ST Function POU failed
  `ImportProjectXml` `0x1903` / `rc=6403` / `importErrors=136` — the same
  numbers as the FB same-import case — and the declaration alone failed too.
- **Cause:** the first payload wrote `<returnType>INT</returnType>` as text;
  GX Works3 exports `<returnType><INT/></returnType>` (child element).  The
  FB declaration never needed a return type, so E2 did not see this.
- **Fix:** `authoring.build_import` now writes the child-element form for
  `pou_type="function"` (`return_type` required, primitive, plus at least one
  `VAR_INPUT`; `pouProperties isEnEno="false"`, folder `FUNFILE`).  After the
  fix the declaration import was 0 errors / rebuild 0 / cold reopen equal and
  the staged caller committed ([E2b](experiments/E2b.md)).
- **Two-stage rule for FUN:** same as FB — same-import FUN declaration + ladder
  caller with `FUNCALL` fails `0x1903`/`6403`/136; import the declaration
  first, then the caller (`build_pou_update_import(..., allow_fb_call=True)`).
  The native MLD block is `;*;FUN BLK START`, pin moves (`LD TRUE` + `MOV src
  pin` for INT, `LD src` + `OUT pin` for BOOL), `FUNCALL <FunName>`, pin lines
  `<pin> IN:<type>` … `<FunName> OUT:<type>`, result transfer, `;*;FUN BLK END`.
  Readback is exact and Simulator3 computes `F_Add(K3,K4)=D0=7`.  Covered by
  `test_function_pou_return_type_is_a_child_element` and
  `test_fun_call_ladder_block_needs_allow_fb_call` (`tests/test_toolchain.py`).

## 20. `daemon.json` must carry the session summary while serving (round 4)
- **Gap found while building round 4's live orphan test:** `daemon.json` was
  written only at serve start with port/token metadata, so a daemon killed
  with a session open left no session rows and the next start could not report
  the orphan session.
- **Fix:** `SessionDaemon._write_registry` now includes `_registry_sessions()`
  — `session_id`, `project_path`, `canonical_path`, `state`, `mode`,
  `readonly`, `started_at`, `host_pid` (no `project` object, no
  `target_binding`) — and is called on open, close, late completion of a
  timed-out op, and serve start.  The next start's `_previous_registry()`
  feeds `recovered.orphan_sessions`.
- **Evidence:** live orphan run `20261226T160609`
  ([SESSION-TIMEOUT-LIVE](experiments/SESSION-TIMEOUT-LIVE.md)): daemon PID
  10940 killed → stale `daemon.json` (with the session row) + lock, host alive;
  restart PID 14420 reported `recovered.stale_daemon` 10940 +
  `recovered.orphan_sessions` and cleaned the stale lock.  Regression test
  `test_registry_records_orphan_sessions` (`tests/test_m1_m2.py`).
- **Rule:** if `daemon.json` is the handoff between a dead daemon and the next
  one, every session state change that matters must refresh it.  The row is a
  summary only — the orphan host is reported and cleaned, never re-attached.

## 21. Run-dir receipt paths and per-call session state (round 5/6)
- **Run-dir files (t20/t39/t43):** a preview owns `preview.json` +
  `preview_receipt.json`; an apply never rewrites them.  `receipt.json` is the
  immutable terminal apply record **of the committed (APPLIED) token apply
  only** (t43).  A token apply that stops **before** mutation writes
  `refusal_receipt.json` (`_2`, `_3`, ... on repeat) and leaves the token
  unburned (retry in the same run dir after fixing the cause is allowed) and
  leaves the preview's `payload.xml` / `export_before.xml` byte-identical.  A
  token-bearing apply that **consumed** the token but did not reach
  committed/APPLIED writes a non-colliding side record instead:
  `rejected_receipt(_N).json` (post-consume rejection: GX import/build errors,
  verify fail, save `GxError`), `outcome_unknown_receipt(_N).json` (host death),
  `saved_unverified_receipt(_N).json` (cold reopen failed),
  `no_op_receipt(_N).json` (action `NO_CHANGE`; token not consumed).  A
  `token` + `dry_run` call is **verify-only** (always an apply call, never a
  preview): the binding is validated without consuming the token or mutating;
  result `verify_only=True`, `token=None`; the record goes to
  `verify_receipt.json` (`_N`); MCP answers `NOT_COMMITTED` with
  `data.verify_only=True`.  Do not look for `receipt.json` after a
  refusal/no-op/verify or after a failed post-consume attempt; it exists only
  for the committed token apply.  `RECEIPT_IMMUTABLE` is per path.  (Source:
  `gxw3ctl/commit.py` `finish_preview_receipt`, `finish_side_receipt`,
  `side_receipt_path`, `Pipeline.apply_with_token`.)
- **Idempotent re-apply:** applying an already-applied change with a fresh
  token ends as `NO_OP_IMPORT` (exit 3) after import/rebuild **without a
  second save**; the file stays unchanged and the original byte-identical.
  Non-zero exit is by design — not "not applied", and not a reason to retry
  in a loop.
- **Comment failure codes:** `COMMENT_ENTRY_LOST` is catalog-only; commit maps
  comment check failures to `COMMENT_COUNT_UNCHANGED`.  Abort-before-save and
  the receipt's `comments_no_entry_lost` check are real and tested.
- **Session call state (t24/t38/t42):** active calls are a `call_id`-keyed
  `inflight` map (phase `queued` -> `running`) visible in `ping`/`list`/registry;
  a timeout marks only its own call (`call_id` in the `HOST_TIMEOUT` details)
  and a call that never ran is recorded in `row["skipped_calls"]` as
  `{method, at, error: None, call_id, skipped: True, reason, note}` with
  `reason` one of `timeout` (still queued when its caller timed out), `closed`
  (the session was closed), `gone` (no longer tracked when dequeued), and never
  executes.  `recovered_after_timeout` (`{method, at, error, call_id}`) is
  **only** the late completion of a timed-out **running** call; a skipped
  queued call never writes or overwrites it (t38; the t42 residual race where a
  skipped call's caller timeout could record it during skip bookkeeping is
  fixed and pinned in `tests/test_m1_m2.py`).  A late completion leaves the row
  `unknown`; only a successful call moves it to `open` (or `in_flight` while
  another call is active).  `close` takes the global lock, sets the row
  `closed`, refuses queued calls with `SESSION_ERROR` (exit 1, details
  `reason="session_closed"`, `executed=False`) without touching the project
  while a running call keeps its wait/timeout semantics; calls on a closed row
  are `NOT_FOUND`.  The round-4 live timeout run (`20261226T160519`) predates
  this and recorded state `open` at late completion — historical, do not
  generalise it; the post-fix live run is `20261226T170305`
  (`docs/experiments/data/DAEMON-CONTENTION-results.json`).
- **Second writer / re-attach:** a second WRITE `open` on a project with a
  live write session in the same daemon is `PROJECT_LOCKED` (stage `session`,
  exit 2, `details.holder` session_id/pid/mode, remediation project_close or
  re-attach with session_id); re-attach explicitly with `session open
  --project P --extra SESSION_ID`; a read-only open attaches to the live
  session.  A live foreign-process lock holder still raises `PROJECT_LOCKED`
  from `acquire_lock`.
- **MCP `project_open`:** does not forward `session_id`; after a write session
  is open a second MCP `project_open` gets `PROJECT_LOCKED` — `project_close`
  first or reuse the `session_id` from the first open.

## 22. FB/FUN pin or label names that equal GX instruction mnemonics fail the caller rebuild (E2c)
- **Symptom:** the declaration imports/rebuilds with 0 errors and commits; the
  **caller** rebuild fails with exactly one error, `0x00001AA0` (`rc=6816`,
  `hr=1`, `errors=1`), receipt `rejected`, file unchanged, flags
  `modified=true, compiled=false`.  Before the mapping landed the error surfaced
  as `UNKNOWN_GX_CODE`; now it is `GX_REBUILD_FAILED` (exit 3).
- **Live-confirmed names:** `sum` (SUM) and `sel` (SEL) — FB output `sum` and
  FUN BOOL input `sel` in the E2c probes; renaming to `vSum` / `vSel` committed
  with 0/0, cold reopen equal, exact export readback and correct Simulator3
  values (run `20261226T162800`; probe rounds `20261226T161856` /
  `20261226T162352`).  GX does not expose compile-error text, so the cause is
  established by the controlled rename, not by a GX message.
- **Guard:** `validators.label_name_problems` reports a reserved name as
  `reserved_word` (error severity, "... rename it") and the FB/FUN pin check as
  `fb_call_pin_mnemonic`; `gxw3ctl/mnemonics.py` holds a **984-name** seed
  derived from the reference instruction tables under `refs/` (t17).  Only
  `sum`/`sel` are live-verified (case-insensitive); all other seed names are
  matched for all-lower / all-upper spellings only, so camelCase labels such as
  `bIn` are accepted.  Treat the seed as a conservative pre-check, not a proof
  that every other name is safe: **when in doubt, rename**.
- **Evidence:** [E2c](experiments/E2c.md) "What failed first" + Follow-up;
  `tests/test_validators_v3.py` (`0x1AA0` catalog, mnemonic guard, block
  pre-check); `tests/test_acceptance_gaps.py` `RuleEvidenceHonestyTest`
  (full seed derived from refs, composite rule state).

## 23. A new ST program must be in the MAIN scan resource to execute (E2c → t15/t16)
- **Symptom:** a new ST **program** POU imported with `authoring.build_import`
  commits, cold-reopens equal and compiles, but the simulator reads `D0=0` and
  the export's MAIN scan list contains only `[ProgPou]` — the program exists
  and is simply never scanned (E2c `fun_st_caller_plain` vs `fun_st_caller`:
  D0=0 vs 7).
- **Cause/fix (t15):** the builder added a `<pou>` but no `<pouInstance>` to the
  `<resource name="MAIN">` scan resource.  `authoring._main_scan_resource`
  now deep-copies the original export's single MAIN scan resource and appends
  `pouInstance` entries (position/execute order); `build_import` /
  `build_st_pou_import` / `build_pou_import` take `register_scan=True` by
  default, `Project.add_st_pou(..., register_scan=True)` forwards it, and a
  program request with no single verified MAIN resource **raises** instead of
  silently emitting an unscanned program (`register_scan=False` = old
  behaviour opt-out).  Pinned by `tests/test_program_scan.py` (22 tests).
- **Live re-verify (t16, run `20261226T171420`, 25/25 checks):** the payload
  built by core has one MAIN scan resource with `[ProgPou order 0/1, ProgST
  order 1/2]`; the GX re-export has the same scan list; `D0=7` on the
  simulator; `Project.plc_state()` reads `{sd203:0, sm403:1, sd0:0, mode:"run",
  run:true, consistent:true}` and `{sd203:2, sm403:0, mode:"stop"}` after stop;
  `Project.stimulate()` writes `M10=1, D100=1234` with readback and `D0` stays
  7.  No tool-side scan workaround remains in `tools/live_u19_variants.py`
  (t30).  Raw: `docs/experiments/data/SCAN-VERIFY-live-results.json`; work dir
  `tests/work/live_scan_verify/20261226T171420/`.
- **Rule:** a program POU that must run needs a MAIN scan entry; check the
  scan list in the export, not only `pous()` and the committed receipt.

## 24. Validator warnings do not block authoring; only errors plus one promoted code (t40)
- **Rule:** authoring gates (`build_import`, `build_pou_update_import`,
  `write_ladder`, `edit_ladder`, `add_st_pou_with_caller`, `apply_model`) refuse
  only **error-severity** validation findings plus the authoring-promoted
  `fb_call_label_undeclared` (a warning in validators, hard refusal in
  authoring: an FBCALL/FUNCALL whose instance label is not declared).  Warning
  findings — `comment_too_long`, `empty_comment`, `fb_call_pin_type` including
  derived FBCALL pin types — are reported without blocking: `result["warnings"]`
  (message strings `"<code>: <message>"`) and `result["instruction_warnings"]`
  (structured findings); plain bodies keep `warnings == []` with no
  `instruction_warnings` key.
- **Why:** a live payload with an empty/long comment row or a non-conservative
  pin type must not be rejected as if it were a compile failure; the
  compile/import gate still decides.  Do not treat a non-empty `warnings` list
  as failure, and do not assume warnings are silent.
- **Evidence:** `tests/test_authoring_warnings.py`,
  `tests/test_authoring_guards.py`, t41 verification (R3 closed).

## 25. Token consumed ≠ applied — a non-committed token apply is retryable until APPLIED (G32, t43)
- **Rule:** `TOKEN_REPLAYED` means the token already reached **APPLIED**
  (`applied_at` is set) — the apply committed.  A token consumed by an attempt
  that did not reach APPLIED (post-consume rejection, host death, failed cold
  reopen) is still retryable with the **same** token while every binding
  re-validates: token hash, TTL, tool kind, target, `state_hash`, payload hash.
  `state_hash` is the safety net — file or flags drift →
  `TOKEN_STATE_MISMATCH` → create a fresh preview.  `consume_token` keeps the
  first `consumed_at`: a failed attempt never extends the TTL or refreshes
  bindings.  `mark_token_applied` keeps the first `applied_at`; both are
  idempotent.
- **Run-dir records:** those failed attempts never occupy `receipt.json` —
  they write `rejected_receipt(_N).json` / `outcome_unknown_receipt(_N).json` /
  `saved_unverified_receipt(_N).json` / `no_op_receipt(_N).json`.
  `receipt.json` exists only for the committed (APPLIED) token apply, so a
  retry is not blocked by `RECEIPT_IMMUTABLE`.
- **After `outcome_unknown`:** never auto-retry.  Read the file sha/flags and
  the attempt receipt first; an explicit retry with the same token is allowed
  only when the state is unchanged.  A failed import that left the host project
  flagged modified (e.g. rebuild errors) makes a retry fail
  `TOKEN_STATE_MISMATCH` → create a fresh preview.
- **Evidence:** `tests/test_token_retry_until_applied.py` (9 tests: state
  replay-only-after-applied, `apply_xml` import-error retry, rebuild-error
  drift refusal, save `outcome_unknown` retry vs drift, `run_action` retry, MCP
  two-step retry); `tests/test_m0_gate.py` consumed-alone assertion updated;
  offline only — [t43 RESULT](../../tests/work/t43-offline/RESULT.md) and the
  negative control (`old_behavior_control.py`: 9/9 new tests fail under the
  old semantics).

## 26. A simulator RESET drops the Open Interface link for ~0.5–1.5 s — reads retry, writes don't loosen (G36)
- **Rule:** after a committed RESET click (`plc_reset` / `remote reset --sim`)
  `is_online` reports `online:false` and `ReadDeviceRandom` returns
  `rc=0x01808201` (`hr=1`) for roughly 0.5–1.5 s on FX5U/Simulator3; the link
  then returns **by itself** — no `online_open`, no host restart, no
  `online_close`/`logon` (both compiled out).  `plc_reset` waits for
  `is_online` after the click; `read_devices`/`plc_state` retry only
  `0x01808201` (0.2 s poll, 5 s window).  A read that still fails surfaces the
  mapped `GX_LINK_DOWN` and must not be read as "nothing happened".
- **Session classification:** a raw `GxError` from a **read-only** method
  (`session.READ_ONLY_METHODS`) is a plain mapped host error — the session
  stays `open` and the host is not retired.  A raw `GxError` from a mutating or
  connection method still yields `OUTCOME_UNKNOWN` + `state=unknown` and
  retires the host.  Do not widen the read-only set to anything that can
  change the project or the connection.
- **Evidence:** live probe `20261226T213349` (`data/G36-probe-results.json`)
  and live fix `20261226T213835` (`data/G36-reset-reconnect-live-results.json`,
  [G36](../experiments/G36.md)); offline `tests/test_g36_reset_reconnect.py`
  (6) — the retry window itself was not exercised live because the RESET wait
  covered it.

## 27. Visible-GUI coexistence (E0d) and Windows process-liveness probes (G1/G2, t51)
- **Rule:** `GxWorks3.open(path, ..., ui=2)` defaults to the hidden UI mode;
  `ui=0`/`1` open a **visible** GX Works3 GUI window that stays open after
  `CloseProject` (the GX child is not exited by closing the project).  A host
  whose visible GX child outlives the host shutdown must still terminate that
  child by recorded PID (`Host.close` -> `cleanup_children`); never by image
  name.  The E0d decision (recorded in `registry/decisions.json` and
  `gxw3ctl/policy.py`) keeps hidden `ui=2` copy-first as the default and states
  that a visible GX GUI project A + a hidden-host copy B on a different file
  coexist as separate processes with no window/foreground change and no attach.
- **Liveness probe:** `host._pid_alive()` uses `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)`
  alone, which can return true for a **terminated** process whose kernel object
  is still referenced (e.g. `Popen` keeps a handle open).  Do not use it to
  prove "no host left"; check `Popen.poll()` for a host you spawned, or
  `GetExitCodeProcess == 259` (as `_terminate_pid` does) for a PID.  The first
  two E0d attempts (`20261226T214707`, `T214832`) failed only in harness
  cleanup checks because of this (and an unhashable PID list); they are not
  evidence and did not indicate a product failure.
- **Evidence:** live `20261226T214941`
  ([data/E0-VISIBLE-COEXIST-live-results.json](../experiments/data/E0-VISIBLE-COEXIST-live-results.json),
  20/20 checks; [E0](../experiments/E0.md)); `tests/test_e0_decisions.py` (7)
  covers the decision record, policy text, ui=0/ui=2 forwarding and no-attach
  on open.

## 28. Stuck host, FIFO call queue and daemon.json read race (U-16/M2, t52)
- **Never close a buffered stream from another thread while a reader is
  blocked in it.**  On Windows (Python 3.13) the session worker can be blocked
  in `_stream.readline()` holding the buffered reader's lock; the old
  `_retire_host` path called `mark_dead()` → `_close_transport()` →
  `stream.close()` first, which blocks on that buffer lock (a socket-pair test
  hung; `shutdown()`/`close()` on the reading socket did not wake the blocked
  reader either).  `Host.abort()` now sets dead/closed, terminates **this
  object's own host process first** (its socket handles close, waking the
  reader), waits, reaps recorded GX children by PID, then closes the transport.
  The daemon prefers `abort()`; never kill by image name.
- **A queued timeout must not retire a healthy host.**  The caller's wait can
  expire while its call is still `phase == "queued"` behind a running call.
  Retiring the host then would kill the healthy in-flight operation.  Only a
  RUNNING (or boundary "running") timed-out call retires; a queued timeout is
  skipped/recorded in `skipped_calls` and the running call still completes.
- **FIFO queue, not an RLock race.**  One worker thread per call racing for
  `self.lock` is not FIFO.  `_call_queue` + `_call_queue_cond` (bound to
  `_state_lock`) lets only the arrival-order head take the lock; a successful
  call response carries top-level `call_id` and monotonic `exec_order`
  (assigned when the worker becomes running) for callers that need the order.
- **`daemon.json` read race.**  The daemon atomically rewrites
  `daemon.json`; a reader can transiently see a sharing violation/invalid read.
  `read_daemon()` retries (12 × 10 ms) and a single failed read must not become
  a spurious `HOST_UNAVAILABLE: no session daemon is running`.  The first
  stuck-host attempt (`20261226T221509`) failed only on this check; fixed.
- **Evidence:** live stuck host `20261226T221612` (real hidden host suspended
  with `NtSuspendProcess`, 24/24 checks; [U16-STUCK-FAIRNESS](../experiments/U16-STUCK-FAIRNESS.md));
  FIFO fairness + 3-writer `20261226T221845` (21/21 checks); tests
  `test_session_fair_queue.py` (6), `test_host_abort.py` (2),
  `test_daemon_fairness_tool.py` (4).

## 30. Host liveness, reconnectable host, and GX 1.130 app-error codes (M2 residuals, t54)

- **Host-only kill vs socket inheritance.** The hidden GX child inherits the
  host's socket, so killing only `Gxw3Host.exe` can leave the TCP connection
  open.  `Host` now reads with `select` in short slices and polls host-process
  liveness (`Popen.poll` / `GetExitCodeProcess`); live `20261226T234203`:
  `OUTCOME_UNKNOWN` exit 1 in 0.078 s with a 20 s per-call timeout.  A real
  timeout still maps to `HOST_TIMEOUT` 124 and retires the transport.
- **Orphan host must survive a client reset.** The daemon's host runs
  `--reaccept` (listens on a loopback port, hello token per connection).  When
  the daemon is killed, the host's `StreamReader.ReadLine` can throw
  `IOException`/reset instead of returning EOF; the reaccept loop must catch
  that per client and keep accepting (otherwise the orphan host dies and the
  new daemon gets `WinError 10054` during hello — live `20261226T234046`).
  `daemon.json` carries `host_endpoint {pid, port, token}` and
  `host_project_id`; the next daemon adopts the still-open host/sessions
  (same pid, state `open`, lock re-acquired, `call info` ok); an in-flight
  call adopts as `unknown` with `reattached_inflight`.  `stale_daemon` strips
  the tokens.  Host pin updated (`registry/host.json`, sha256 `42b5aa2e…`).
- **`SimpleVerifyProject` needs a non-empty report path.** On 1.130 an empty
  report path returns rc `0x1001`; a temp file path succeeds with
  `{"identical": true}` (probe `20261226T233505`).  `Project.verify` now uses a
  temporary report file when `report_dir` is empty.
- **0x1901/0x1902 are MELSOFT application errors** (`error_message`: "A
  MELSOFT application error has occurred. Please restart.").  Live: after
  `RenameObject` (hidden or visible) `ExportProjectXml` returns `0x1901`; save
  does not restore export.  `DeleteProjectViewObject` on an imported ST FB
  returns `0x1902` for object_type 1/8, `0x1001` otherwise.  The catalog maps
  them to `GX_APP_ERROR` / `GX_EXPORT_WARNING` with a restart remediation;
  restart GX Works3 / reopen a fresh host and do not rely on those two
  operations on 1.130/FX5U.

## 29. Live GX exports are timestamped; token artifacts and host-death tests (M1/M2, t53)
- **A generated payload rebuilt from a fresh export is different bytes every
  second.**  Every real GX export carries a new `fileHeader/@creationDateTime`.
  `build_import` / `build_pou_update_import` / `set_st_code` / `set_ladder` /
  `comments_import_payload` copied it, so an `add-st` / `add-ladder` /
  `write-st` / `write-ladder` / `comments apply` preview→token apply rebuilt a
  different raw payload when preview and apply crossed a second and was refused
  `TOKEN_INVALID` (`20261226T223717`).  `authoring.normalize_export_header` /
  `stable_header_copy` set the generated payload's header time to the source
  project's `modificationDateTime` (fixed fallback); the token still binds the
  raw payload hash.  Tests: `GeneratedPayloadTokenTest` (3;
  `test_preview_token_order.py`).
- **A token apply must reuse the preview's artifacts, not rewrite them with a
  fresh export.**  Even with a stable payload, the apply's `before_text` export
  differs only in `creationDateTime`; writing it over `export_before.xml`
  broke R5's byte-identical preview artifact requirement
  (`20261226T224443`).  `_write_before_export` and `_write_or_preserve_payload`
  keep an existing preview artifact on a token-bearing apply (after the token
  binding is validated).
- **Host-only kill may not wake the daemon immediately.**  The hidden GX child
  can inherit the host's socket; killing only `Gxw3Host.exe` left the daemon's
  connection open, so the next call became `HOST_TIMEOUT` 124 after the 20 s
  timeout instead of an immediate `OUTCOME_UNKNOWN`
  (`20261226T224111`, 23/24 checks).  Killing the host **tree** (host + recorded
  GX child) gives `OUTCOME_UNKNOWN` exit 1 immediately; either case is outcome
  unknown and must not auto-retry.  The live host-death evidence kills the tree
  and discloses the host-only timing nuance.
- **Simulator already-start is `0x1015` on 1.130, not only `0x1026`.**  The
  second `View.StartSimulator` on a running project returned `hr=1 rc=0x1015`
  (`20261226T225042`); `ALREADY_SIMULATING_CODES = {0x1026, 0x1015}` and both
  map to `GX_ALREADY_SIMULATING`.  A foreign simulator is not a second start:
  on a **different** copy GX starts a second simulator successfully; the
  foreign case needs the same project (e.g. B attaches read-only to A's visible
  owner project), where `write_devices` is refused `SIMULATOR_FOREIGN`.
  Owner early-return now updates `_last_receipt`; pinned by
  `tests/test_sim_already.py` (2).
- **Reader mapping and LDDB count.**  `LabelData.db` (LabelType 5126) column 1
  is the class string, 2 the name, 3 the data-type id (observed BOOL=1,
  INT=4) on 1.130; `LadderBlocks` row count equals live `read_ladder` rungs
  (23 on the sample) and `MIL` count.  The V1 DSL remains an opaque readback
  oracle.  Live `20261226T224002` (26/26; [M1M2-CLOSURE](../experiments/M1M2-CLOSURE.md)).
- **DSH's MCP client SDK lives inside `app.asar`.**  The DSH-bundled
  `@modelcontextprotocol/client` is importable by running the DeepSeek Harness
  executable with `ELECTRON_RUN_AS_NODE=1` and `pathToFileURL` into
  `resources/app.asar/dsh/node_modules/@modelcontextprotocol/client/dist/`.
  Python's `os.path.isdir(app.asar)` is false (asar is a file to Python but a
  directory to Electron Node) — use `os.path.exists`.  `save` verify-only
  through MCP intentionally returns `isError`/`NOT_COMMITTED` with
  `data.verify_only=true` (existing test contract); the token stays unburned.
- **Evidence:** live U-15 `20261226T224002` (26/26); lifecycle
  `20261226T224241` (29/29); post-save `20261226T224400` (18/18); token retry
  `20261226T224606` (24/24); G21 `20261226T225042` (17/17); MCP DSH
  `20261226T225426` (23/23); fairness 24 `20261226T225300` (21/21); all in
  [M1M2-CLOSURE](../experiments/M1M2-CLOSURE.md).  Offline suite 711 tests OK
  (11 skipped locally).
