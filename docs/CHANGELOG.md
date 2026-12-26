# CHANGELOG

Current release: **`gxw3ctl 0.3.1`** (protocol 1), 2026-12-27.  This is a human
summary of what the repo's own evidence supports; the authoritative status is
[STATUS.md](STATUS.md) / [CAPABILITIES.md](CAPABILITIES.md), and the live proof
is under [docs/experiments/](experiments/).  No new `verified` capability is
claimed by documentation changes alone.  The package/`errors.VERSION` constants
were still `0.2.0` in the published tree while this changelog already described
a 0.3.0 first public release; **0.3.1 corrects the version constants, tags the
release and records the patch below.**

## 0.3.1 — post-publication fixes and trust/docs patch (2026-12-26 → 2026-12-27)

- **Docs truth pass #2 (2026-12-27):** README, STATUS and CHANGELOG now agree on
  the test count (**739** local, 11 skipped) and point at the current CI workflow;
  stale 693/711 counts and "Not covered: a sweep of every capability" removed.
  README now prominently records the closed t51 visible-GUI coexistence test and
  the t54 full 56-capability live sweep (52 passed, 4 unsupported on 1.130).
- **Test-count guard:** `tools/check_docs.py` checks the README
  `<!-- test-count: N -->` marker against `unittest` discovery; a doc-only test
  addition can no longer drift silently.  New `tests/test_trust_docs_p0.py` (9)
  covers the guard, remote argv order, evidence commit binding and shallow-clone
  handling (a shallow clone cannot disprove an older `commit_sha`; CI uses
  `fetch-depth: 0` so the full history is checked there).
- **Python compatibility:** `.github/workflows/offline-ci.yml` now runs both
  Windows and Ubuntu with **Python 3.12 and 3.13**.  The CLI normalises
  `remote <action> --sim PROJECT` to the positional-first form before argparse,
  so older Python 3.12 patch releases that mis-parse the option-first order (the
  external reviewer's 3.12.3 failure) no longer break it; both orders are tested.
- **Evidence provenance:** every `registry/evidence/*.json` now carries
  `commit_sha`; new evidence written by `evidence run` records HEAD via
  `registry.current_commit()`.  `caps --check` requires the field, validates the
  SHA and (when the checkout is a git tree) checks that the commit exists in
  history.  The existing 8 files are bound to `a2ad49c` (the commit that first
  recorded them; the live runs predate this field), and still say `self-review`.
  This is provenance, not independent verification.
- **Release hygiene:** package version, `errors.VERSION` and the receipt tool
  version are **0.3.1**; `gxw3ctl version` now includes the package `version`
  alongside the OpenIF/host info; git tag `v0.3.1`; new one-page
  [QUICKSTART.md](QUICKSTART.md) + `examples/quickstart_start_stop.py` (start/stop
  self-hold plus a clearly-marked *paper* timer line; the combined program is not
  live-verified in this docs-only patch and remains the first behaviour-benchmark task).
- **Unsupported-on-1.130 notes:** `object.rename`, `object.delete`,
  `object.comments_read` and `monitor.all_pou` keep status `unverified` but now carry
  the t54 live-sweep result in their registry notes.
- **Explicitly unchanged:** the real-PLC boundary (`online_open`/`download`/`upload`
  still callable for the simulator path; host cannot prove simulator vs real PLC),
  self-review evidence, single-environment live evidence (GX Works3 1.130.0.1 /
  FX5U), and the lack of an independent external review.

- **CI fix — POSIX zombie liveness (2026-12-27):** on `ubuntu-latest`,
  `test_adopted_host_death_is_detected` timed out (10 s `HOST_TIMEOUT`) because
  `os.kill(pid, 0)` still succeeds for an unreaped zombie; `_pid_running` now
  reads `/proc/<pid>/stat` and treats state `Z`/`X` as not running, and
  `session._pid_alive` delegates to the same check.  Windows behavior is
  unchanged (`GetExitCodeProcess == STILL_ACTIVE`).  +2 tests (730 total);
  offline suite **730 tests OK** (11 skipped locally); `check_docs.py` OK.
- **M2 residual closure pass, t54, 2026-12-26:** host-only kill fast detection
  (`Host` transport select + process-liveness polling; live 0.078 s
  `OUTCOME_UNKNOWN`), reconnectable `--reaccept` host mode (host survives an
  abrupt client reset), daemon adoption of the orphan host + sessions
  (`host_endpoint`/`host_project_id` in `daemon.json`, lock re-acquire, inflight
  → `unknown`, token-stripped `stale_daemon`), `Project.verify` temp report
  path (0x1001 fix), error catalog `GX_APP_ERROR` for 0x1901/0x1902, and
  `tools/live_capability_sweep.py` covering **all 56 registry capabilities**
  (live `20261226T234536`: 52 passed, 4 unsupported on 1.130 —
  `object.rename`, `object.delete`, `object.comments_read`,
  `monitor.all_pou`).  Live: host-orphan `20261226T234203` 40/40, CLI modes
  `20261226T234228` 50/50; offline suite **728 tests OK**; host rebuilt and
  re-pinned (`42b5aa2e…`); registry unchanged (no promotion).  See
  [experiments/M2-RESIDUALS-LIVE.md](experiments/M2-RESIDUALS-LIVE.md).
- **M1–M2 closure pass, t53, 2026-12-26:** seven live runs closed the remaining M1/M2 live
  gaps and exposed three real defects.
  * **Generated payload determinism:** every real GX export stamps a new
    `fileHeader/@creationDateTime`; `build_import`, `build_pou_update_import`, `set_st_code`,
    `set_ladder` and `comments_import_payload` copied it, so an `add-st`/`add-ladder`/
    `write-st`/`write-ladder`/`comments apply` preview→token apply rebuilt a different raw
    payload when the calls crossed a second (`TOKEN_INVALID`).  `authoring.normalize_export_header`
    / `stable_header_copy` now set the generated header time to the source project's
    `modificationDateTime` (fixed fallback).  Pinned by
    `tests/test_preview_token_order.py::GeneratedPayloadTokenTest` (3 tests).
  * **Preview artifact immutability:** a token apply no longer rewrites the preview's
    `export_before.xml`/`payload.xml` with a fresh export; `_write_before_export` and
    `_write_or_preserve_payload` reuse the preview artifact (R5 holds with a real host).
  * **Simulator already-start:** live 1.130 `View.StartSimulator` on an already-running project
    returned hr=1 `rc=0x1015`; the catalog and `GxWorks3.sim_start` now accept/map both
    0x1015 and the older 0x1026 to `GX_ALREADY_SIMULATING`.  The owner early-return path now
    updates `_last_receipt` and the host branch records `already_simulating`; pinned by
    `tests/test_sim_already.py` (2 tests).
  * **U-15 reader:** `Gx3Reader.labels()` now exposes `label_type_id` and a `mapped`
    class/name/data-type-id view; live `20261226T224002` (26/26) verified LDDB 23 blocks =
    live `read_ladder` 23 rungs and LabelData LabelType 5126 column roles against the export;
    `gx3ctl/gx3file.py` notes updated.
  * **U-16 live:** whitelist/`lock_acquired` lock-leak/host-tree-death `20261226T224241`
    (29/29); post-save host-read death `20261226T224400` (18/18); 24-reader + 3-writer
    fairness `20261226T225300` (21/21; `queued_max=24`, `exec_order` 1..25, 612 pings).
  * **G21/G24/G32 live:** foreign pre-existing simulator + already-start `20261226T225042`
    (17/17); DSH-bundled `@modelcontextprotocol/client` smoke (real MCP stdio, 24 tools, save
    preview/verify-only/apply/replay) `20261226T225426` (23/23); G32 retry-to-APPLIED live
    `20261226T224606` (24/24).
  * Docs: [experiments/M1M2-CLOSURE.md](experiments/M1M2-CLOSURE.md), STATUS/VERIFY/UNSUPPORTED/
    SIMULATOR/README updated; 15 new receipts (inventory 162); offline suite **711 tests OK**
    (11 skipped locally); CI run
    [51972443374](https://github.com/DeLaViaTH/ladderwright-gxworks3/actions/runs/51972443374)
    on `275f23d` green on windows-latest + ubuntu-latest.  No capability was promoted
    (registry 8/26/20/2 unchanged).
  * Remaining: G25/U-12b sweep breadth, G26 human sign-off, M3/G27, orphan host not re-attached,
    host-only kill timing nuance (all disclosed).
- **U-16/M2: truly stuck host timeout + FIFO queue fairness + 3-writer hammering, t52, 2026-12-26:**
  `gxw3ctl/session.py` now has a FIFO `_call_queue` (`_call_queue_cond`) so only the
  arrival-order head call takes the global host lock; success responses carry top-level
  `call_id` and monotonic `exec_order`; a call that timed out while still `queued` no
  longer retires the healthy host (the running call continues and reopens the session).
  `gxw3ctl/host.py` adds `Host.abort()`: a cross-thread retire now terminates the daemon's
  own host process first (so its socket closes and a worker blocked in `readline()` wakes)
  and only then closes the buffered stream (closing it first could block on the reader's
  buffer lock).  `read_daemon()` retries transient `daemon.json` reads (atomic replace on
  Windows).  New live scripts `tools/live_session_stuck_host.py` (real hidden host
  suspended via `NtSuspendProcess`; `info` 0.5 s timeout → `HOST_TIMEOUT` 124 /
  `outcome_unknown` / `leave_state` unknown in 0.639 s, `ping` 10/10 max 30.4 ms and
  `list` 2/2 answerable, session `unknown`, `host_pid` cleared, late
  `recovered_after_timeout` `HostError`, old host + `GXW3.exe` child gone, close released
  lock, fresh host reopened `info`; `20261226T221612`, 24/24 checks) and
  `tools/live_daemon_fairness.py` (one committed `save` 13.101 s + six queued `info`
  readers executed in arrival/exec_order 1..7; three queued `save` calls in arrival/exec_order
  8, 9, 10 with durations 11.756 / 23.194 / 34.928 s, all committed, distinct receipts,
  cold reopen `ok/equal`, 580 pings all pong max 139.5 ms; `20261226T221845`, 21/21 checks).
  New offline tests `tests/test_session_fair_queue.py` (6), `tests/test_host_abort.py` (2),
  `tests/test_daemon_fairness_tool.py` (4); suite 693 → **705 tests OK** (11 skipped
  locally).  First attempts `20261226T221509` (daemon.json read race → `read_daemon`
  retry) and `20261226T221737` (driver check read `cold_reopen.equal` instead of
  `diff:"equal"`) are kept as attempts, not evidence.  Caps unchanged; no capability
  promoted.  Offline CI
  [51967676926](https://github.com/DeLaViaTH/ladderwright-gxworks3/actions/runs/51967676926)
  on `f138ae2` succeeded on both `windows-latest` and `ubuntu-latest`.  Docs:
  STATUS / VERIFY / PITFALLS / RECOVERY / AGENTS / experiments/
  U16-STUCK-FAIRNESS.md.
- **M0 closure — E0d visible-GUI coexistence (G1) + E0b/E0d decision record (G2), t51, 2026-12-26:**
  new live script `tools/live_e0_visible_coexist.py` (`20261226T214941`).  A visible GX Works3 GUI
  project A (`ui=0`, read-only) and a copy-first hidden-host copy B (`ui=2`, different file) ran as
  separate host/GX processes (host 29020/26412, GX 13964/4616); A's window `MELSOFT GX Works3
  ...\visible_A.gx3 (Read Only)` (hwnd 16056600, rect `[289,65,2209,1124]`) was not hung and its
  rects/titles and the foreground window (Edge, hwnd 329808, pid 23980) were unchanged; B had no
  visible window and no new visible window appeared; copy-first while A was open worked; A stayed
  usable (flags/POUs/export equal), neither instance attached, sample/A/B sha stayed
  `3b6698f5…b262`, and cleanup left no GX/host child.  Raw
  `docs/experiments/data/E0-VISIBLE-COEXIST-live-results.json` (20/20 checks; earlier attempts
  `T214707`/`T214832` failed only in the harness's own cleanup checks, not evidence).  E0b/E0d
  decisions are recorded in `registry/decisions.json` + `gxw3ctl/policy.py` (`registry.load_decisions`
  / `check_decisions`; new `tests/test_e0_decisions.py`, 7 tests: decision record, policy text,
  negative checks, green evidence data, `ui` forwarding default 2 / explicit 0, open does not attach).
  Suite 686 → **693 tests** (11 skipped locally; green offline CI
  [run 51964353413](https://github.com/DeLaViaTH/ladderwright-gxworks3/actions/runs/51964353413)
  on `86530b1`, both `windows-latest` and `ubuntu-latest` jobs completed successfully).
  M0 milestone marked PASS with the existing disclosed M0-live #5 mid-save sha-change literal-reading
  nuance; caps unchanged (8 verified / 26 partial / 20 unverified / 2 blocked); no capability promoted.
  Docs: STATUS / UNSUPPORTED / VERIFY / E0 / README / PITFALLS §27.
- **G36 fixed — reads after a simulator RESET (link drop + session classification, 2026-12-26):** live
  probe `tools/live_g36_probe.py` (`20261226T213349`) showed a RESET click drops the Open Interface link
  for ~0.5–1.5 s (`is_online` false, `ReadDeviceRandom` rc `0x01808201`); the link returns by itself and
  no `online_open` is needed (`online_close`/`logon` stay compiled out).  `plc_reset` now waits for
  `is_online` after the click (the committed receipt is unchanged; a warning is recorded when the link
  does not return in 5 s); `read_devices` retries only `rc=0x01808201` (0.2 s poll, 5 s window); the
  error catalog maps `0x01808201` to `GX_LINK_DOWN`; a daemon session maps a raw `GxError` from a
  read-only method (`READ_ONLY_METHODS`) to the structured host error and keeps the session `open` and
  the host alive (mutating methods still yield `OUTCOME_UNKNOWN`).  New
  `tests/test_g36_reset_reconnect.py` (6).  Suite 680 → **686** tests; green offline CI
  [run 51962593053](https://github.com/DeLaViaTH/ladderwright-gxworks3/actions/runs/51962593053) on
  `8e43acf` (both windows-latest and ubuntu-latest).  Live `20261226T213835`
  (`tools/live_g36_verify.py`): routed `remote run` → `plc_state` run; two `remote reset --sim` clicks,
  each followed by an immediate `plc_state` through the same session → `mode:"stop"`,
  `consistent:true`, `is_online` true, session stays `open`, host pid unchanged, receipts
  `warnings: []`, cleanup clean, copy/sample sha unchanged.  Offline-only parts: the read retry window
  and the read-vs-mutating session classification (the live reset already waited for the link).  No
  capability status change; [G36](experiments/G36.md).
- **Platform guards, Ubuntu offline CI, host pin guard (2026-12-26):** `gxw3ctl/simui.py` binds Win32
  (`ctypes.WinDLL` / `WINFUNCTYPE` / `wintypes`) only when `os.name == "nt"`; on other platforms the
  module imports and the default backend raises `GUI_TARGET_MISMATCH` instead of an import-time
  `AttributeError`. The `offline-ci` workflow now runs the offline suite on both `windows-latest` and
  `ubuntu-latest` (Windows-only tests — doctor local checks and the MCP drive-letter `run_dir`
  pass-through — carry `@unittest.skipUnless(os.name == "nt", ...)`). New `tests/test_platform_guards.py`
  (2) emulates a missing Win32 `ctypes`; `tests/test_host_hardening.py` gained 2 checks that the
  committed `bin/Gxw3Host.exe` sha256 equals the `registry/host.json` pin and that `install.ps1` still
  builds it from `host/Gxw3Host.cs`. Suite 675 → **680** tests. Green run
  [`640b7e1` / 51960845913](https://github.com/DeLaViaTH/ladderwright-gxworks3/actions/runs/51960845913):
  Windows 680 tests / 12 skipped, Ubuntu 680 / 28 skipped / 0 failures. Offline only; no live GX run, no
  capability status change.
- **`remote --sim` through the session daemon (P0d, G35 fix):** when a live session daemon has an open
  session for the project, the CLI routes RUN/STOP/RESET clicks through that session's
  simulator-owning `Project` (`data.via="session"`, `session_id`, `sim_started` for `run`/`reset`);
  the daemon `call` response carries the committed receipt path for button methods
  (`request(..., full=True)`); `start_daemon` strips `GXW3HOST_PORT`/`GXW3HOST_TOKEN` so the daemon
  owns its host.  `run`/`reset` auto-start an owned simulator, `stop` never does; a foreign simulator
  is still refused.  Without a daemon session the one-shot CLI still refuses an unowned simulator.
  New tests `tests/test_remote_session_route.py` (5; suite 675).  Live `20261226T211126`: routed
  run/stop/reset committed with `gui_actions`; **observation G36** — an immediate `plc_state` read
  after the RESET click failed `rc=0x01808201` (resolved in the G36 entry above).  Docs
  COMMANDS/RECIPES/MIGRATION/UNSUPPORTED/README/SKILL/STATUS updated; [P0d](experiments/P0d.md).
- **Docs truth pass (P0a):** reconciled test-count snapshots (670 tests / 12 skipped current after P0b;
  663 before the host-hardening tests; 622 pre-review; 576 audit snapshot — STATUS §11); renamed the
  "independent" review/audit wording to separate-agent AI review (not an external human audit); added an
  explicit trust-boundary section (real-PLC refusal is a control-plane policy, not a host security boundary);
  stated Windows-only platform support and the remaining post-review live-verification gap (STATUS §12).
- **Host hardening (P0b):** the default `host/Gxw3Host.cs` build compiles out the real-PLC-only operations
  (`online_close`, `logon`, `set_status_mode`, `set_run_status`, `upload_project`, `slmp`, `slmp_open`,
  `slmp_close`; rebuild with `GXW3HOST_ALLOW_REAL_PLC` re-enables them in the host, the Python control
  plane still refuses C4).  A listening host requires a per-launch `hello` token (`--token` /
  `GXW3HOST_TOKEN`), implemented in `gx3ctl.ps1` and `gxw3ctl/host.py`.  `bin/Gxw3Host.exe` rebuilt and
  `registry/host.json` re-pinned.  Still not a security boundary: `online_open`, `download` and `upload`
  stay callable for the simulator path and same-user code can bypass the control plane.  New tests:
  `tests/test_host_hardening.py` (7); live tools strip `GXW3HOST_TOKEN` alongside the port.  Local host
  smoke: no-hello rejected (exit 3), hello accepted, the 8 C4-only ops returned `REAL_PLC_DISABLED`, shutdown
  exit 0.  No GX project session was run for this change.
- **Post-fix live re-run (P0c):** [docs/experiments/P0c.md](experiments/P0c.md), live GX Works3 1.130.0.1 / FX5U,
  samples `20261226T200824` (no simulator) and `20261226T201055` (GX Simulator3).  Verified live: `import_xml`
  defaults commit only after save + cold reopen (11 checks, `saved_file_changed`, `cold_reopen`,
  `offline_fingerprint`; new POU `FB_PostFix` present after a fresh reopen); the `rebuild` action commits only
  after save + cold reopen (8 checks); a reused run dir is refused `RECEIPT_IMMUTABLE` before mutation with the
  file unchanged; the owned simulator STOP still writes a committed receipt with `gui_actions`.  `status().mode`
  mapping is live-observed with the simulator; `run_status` is not observable there (`GetPlcRunStatus` →
  `0x2C039001`, `run_status` null; offline mapping tests only).  **New open limitation G35:** the one-shot CLI
  `remote <run|stop|reset> PROJECT --sim` opens a fresh Project that never owns the simulator (`_sim_owner` is
  set only by `sim_start()` in the same instance), so it refuses `SIMULATOR_NOT_RUNNING` / `SIMULATOR_FOREIGN`
  and its "owned" success path is only reachable from an in-process API script; docs corrected.  New live
  scripts `tools/live_postfix_rerun.py`, `tools/live_postfix_sim.py`; 5 receipts + 2 raw results added under
  `docs/experiments/`; test count unchanged (670 / 12 skipped).  Daemon whitelist/lock/host-death, socket
  timeout, post-save host-read failure and `remote` routing remain offline-only.

## 0.3.0 — first public release (Ladderwright) — 2026-12-26

- Repository renamed from `DeLaViaTH/ladderwright` to **`DeLaViaTH/ladderwright-gxworks3`** so the name says
  which IDE it targets (GX Works3); GitHub redirects the old URLs.
- Renamed the public project to **Ladderwright** (repository `DeLaViaTH/ladderwright-gxworks3`); the CLI and package
  stay `gxw3ctl`.  The public tree excludes vendor sample projects, bundled Python / venv, third-party study
  checkouts (`refs/`), raw live-work dirs and the stale pre-upgrade `AGENT_PROMPT.md`.  Local Windows user
  paths in evidence were redacted (`C:\Users\user`); `registry/evidence/*.json` sha256 values were recomputed
  on the redacted receipt files.
- License: MIT.  README rewritten (English + Thai summary) with an explicit AI-built disclosure.
- **Pre-publication adversarial agent-review fixes** (AI reviewers, not an external human audit; details and regression tests in
  [REVIEW-2026-12-26.md](REVIEW-2026-12-26.md)): `status` key mapping; daemon `call` method whitelist;
  `remote` policy/ownership/receipt routing (new contract `remote <action> PROJECT --sim`); run-dir
  immutability enforced before any mutation; per-project lock release for read-only opens; host made dead
  on socket timeout; post-save host failure classified with receipts; host death ⇒ session `unknown`;
  dead-host cache retirement + real daemon shutdown; `import_xml` through the strict gate
  (`rebuild=True, save=True`); `run_action` (build/rebuild/object ops/import-plc-format) saves and
  cold-reopens before `committed`.  New regression tests `test_review_fixes_a.py`,
  `test_review_fixes_b.py`, `test_review_fixes_c.py` (41 tests).
- `tools/evidence_sweep.py`: sample-dependent probes (`gx3.reader`, `gx3.fingerprint`) report `skipped` when
  the vendor sample project is absent (public repo) instead of failing.
- `examples/demo.py`: takes a project path argument (or `GX3_SAMPLE`) instead of a non-published sample.
- Offline CI workflow (`.github/workflows/offline-ci.yml`) for `windows-latest`.

## Added

- **Docs set for U-18** ([proposal §4I/§6]): [CAPABILITIES.md](CAPABILITIES.md)
  (generated from `registry/capabilities.json` by `tools/gen_capabilities.py`),
  [UNSUPPORTED.md](UNSUPPORTED.md), [RECIPES.md](RECIPES.md),
  [RECOVERY.md](RECOVERY.md), [VERIFY.md](VERIFY.md),
  [provenance.md](provenance.md), [AGENTS.md](AGENTS.md),
  [SKILL.md](SKILL.md), this changelog.  `tools/check_docs.py` now requires
  them and fails on drift (CAPABILITIES vs registry; RECIPES commands vs the
  parser; SKILL frontmatter/size).
- **[MIGRATION.md](MIGRATION.md) call-site inventory** — enumerated count of
  `Project.*` call sites over the pre-upgrade corpus
  `D:\work\gxworks-work`: 128 `.py` files (92 gx-related), 69 files
  calling a public `Project` method, **479 call sites** across 21 of 68
  public methods (top methods/files listed there).  The proposal's "~300
  scripts" is not what exists at that path; the inventory is the actual
  count.
- **`tools/gen_capabilities.py`** — deterministic generator and `--check` for
  `docs/CAPABILITIES.md` (counts + one row per capability: id, family, status,
  kind, level, summary, evidence receipt).
- **Live evidence docs**: [E2c.md](experiments/E2c.md) (U-19 live variants:
  INT-wired FB pins, multi-instance, FUN ST caller, FUN BOOL input),
  [U12B-LIVE.md](experiments/U12B-LIVE.md) (live doctor + read-only evidence
  sweep with seed), [SESSION-TIMEOUT-LIVE.md](experiments/SESSION-TIMEOUT-LIVE.md)
  (session timeout / in-flight ping / late completion; orphan restart).
- **MCP per-call `timeout` passthrough** (`gxw3ctl/mcp_server.py`): optional
  number on every project tool, forwarded to the session daemon call request,
  validated 0.01–3600 s; offline tests in `tests/test_mcp_timeout.py`.
- **U-19 one-call helper** `Project.add_st_pou_with_caller`
  (`gxw3ctl/api.py`): declaration then ladder caller with `allow_fb_call=True`,
  separate receipts per stage; never publishes.  Offline tests
  (`tests/test_u19_helper.py`).
- **Daemon contention tool** `tools/live_daemon_contention.py` (offline part
  of the U-16 queue/contention work).

## Changed

- **Authoring: MAIN scan registration** — `authoring.build_import` /
  `build_st_pou_import` (and `build_pou_import`) take `register_scan=True` by
  default and `Project.add_st_pou(..., register_scan=True)` add a new ST
  program's `pouInstance` to the project's MAIN scan resource; a program
  without it commits/compiles but never executes (E2c `fun_st_caller_plain`
  D0=0 vs `fun_st_caller` D0=7).  With `register_scan` left on and no single
  verified MAIN resource in the export, the build raises instead of silently
  producing an unscanned program; `register_scan=False` opts out (old
  behaviour).  Pinned by `tests/test_program_scan.py` (22 tests).  **Live
  re-verify t16** run `20261226T171420` (25/25 checks, `D0=7`, scan
  `[ProgPou 0/1, ProgST 1/2]`; `data/SCAN-VERIFY-live-results.json`).  The
  E2c receipts predate the fix and still show the pre-fix failure mode.
- **Validators** — a 984-name MELSEC instruction-mnemonic seed
  (`gxw3ctl/mnemonics.py`, derived from the reference instruction tables
  under `refs/`) is checked for labels/pins; **only `sum`/`sel` are
  live-verified** (case-insensitive) and the rest is a conservative guard
  matched for all-lower/all-upper spellings only (camelCase like `bIn` is
  accepted).  Findings: `reserved_word` ("rename it") /
  `fb_call_pin_mnemonic`.  `FUNCALL`/`FBCALL` rule metadata updated with
  E2/E2b evidence; `errors.py` maps `0x1AA0` → `GX_REBUILD_FAILED` (exit 3).
  Tests: `tests/test_validators_v2.py`, `tests/test_validators_v3.py`.
- **Session registry** — `SessionDaemon._write_registry` writes the open
  session summary into `daemon.json` on open/close/late completion so a
  killed daemon leaves orphan sessions for the next start (PITFALLS §20);
  `tests/test_m1_m2.py::test_registry_records_orphan_sessions`.
- **U-12b evidence** — live doctor (14/14 checks) and a 13-probe read-only
  sweep with seed/order/leak checks; no auto-promotion (receipt
  `U12B-live-sweep-20261226T163928.json`, seed `20261226`).

## Changed (round 5)

- **Session per-call state, t24 + t38 + t42** — active calls are a
  `call_id`-keyed `inflight` map (phase `queued` -> `running`) shown in
  `ping`/`list`/registry; a timeout marks only its own call; a call that never
  ran goes to `row["skipped_calls"]` (`{method, at, error: None, call_id,
  skipped: True, reason: timeout|closed|gone, note}`) and is never executed;
  `recovered_after_timeout` is **only** the late completion of a timed-out
  running call (a skipped queued call never writes/overwrites it — t38, with
  the t42 residual race fixed); a late completion leaves the row `unknown`
  until a successful call moves it to `open`; `close` sets the row `closed`,
  takes the global lock and refuses queued calls `SESSION_ERROR` (exit 1,
  `reason=session_closed`, `executed=False`) without touching the project while
  a running call keeps its wait/timeout semantics (calls on a closed row are
  `NOT_FOUND`); a second write `open` on a live write session is
  `PROJECT_LOCKED` (stage `session`, exit 2, holder session_id/pid,
  remediation); explicit re-attach via `session open --project P --extra
  SESSION_ID`; read-only open attaches.  MCP `project_open` does not forward
  `session_id` (project_close first or reuse the id).  PITFALLS §21; the
  round-4 live timeout run is pre-t24; post-fix live runs `20261226T170305`
  (13/13 gates) and `20261226T171217` (17/17 checks).
- **Run-dir receipt paths, t20 + t39** — `preview.json`/`preview_receipt.json`
  only from previews; `receipt.json` is the terminal apply record only;
  `verify_receipt.json` (`_N`) for a `token` + `dry_run` verify-only call
  (binding validated without consuming the token or mutating; `verify_only=True`,
  `token=None`; MCP answers `NOT_COMMITTED`); `refusal_receipt.json` (`_2`,
  ...) for pre-mutation token/validation/preflight refusals (token unburned,
  preview artifacts byte-identical); `no_op_receipt.json` (`_N`) for a
  no-change token apply (token not consumed).  PITFALLS §21, RECOVERY.md §5.
- **Idempotent re-apply** — a fresh-token apply of an already-applied change
  ends as `NO_OP_IMPORT` (exit 3) after import/rebuild without a second save;
  file unchanged (non-zero exit by design).  `COMMENT_ENTRY_LOST` is
  catalog-only; commit maps comment check failures to
  `COMMENT_COUNT_UNCHANGED`; abort-before-save + `comments_no_entry_lost`
  check are real and tested.
- **`doctor --offline`, t21** — true no-host path: 15 checks, offline-only
  `registry_check` included, `host_spawn`/`openif_version`/`host_bits` report
  "skipped (offline mode)" (measured: ok, 15 total, 0 failed).  The live
  doctor (t2) remains 14/14 with the host spawn.
- **MCP parameter forwarding + live per-call timeout, G23 / t26 / t34** —
  schema parameters are forwarded and change the reported checks (e.g.
  `write_devices` `bits` feeds `readback`; `comments_apply` `remove` feeds
  comment count/readback); `timeout` `10**400` -> `INVALID_INPUT`; `HOST_TIMEOUT`
  driven end-to-end through `call_tool` offline (`tests/test_mcp_timeout.py`),
  and **live** through the MCP stdio child over the daemon in run
  `20261226T171217` (17/17 checks: `save` with `timeout=0.02` → `HOST_TIMEOUT`
  124 / `outcome_unknown` / `session_state=unknown` / `call_id`; ping 6.4 ms +
  `sessions_list` 23.3 ms in flight; late completion 11.182 s with row
  `unknown`; `open` after a successful call; apply receipt run_id == token
  run_id; clean stop; `data/MCP-TIMEOUT-live-results.json`).  The
  mutating-tools condition cites the U-12b live doctor run (t2); U-12b remains
  partial and the live read-only sweep `20261226T163928` (13 probes) is
  recorded in [U12B-LIVE.md](experiments/U12B-LIVE.md).
- **`comments diff` CLI bug, t37** — `--before FILE` / `--after FILE` were
  added to the `comments` subparser and validated in `cmd_comments`; diff works
  offline (`{action, added, removed, changed, equal}`), a missing side is
  `INVALID_INPUT` exit 2.  `tests/test_comments_diff_cli.py` (5 tests); the
  old "do not use comments diff" note in RECIPES is replaced.  Command count
  stays 54.
- **Warning-severity instruction findings, t40** — `comment_too_long`,
  `empty_comment`, `fb_call_pin_type` (incl. derived FBCALL pin types) are
  reported without blocking; only error findings plus the authoring-promoted
  `fb_call_label_undeclared` refuse.  `result["warnings"]` (strings) +
  `result["instruction_warnings"]` (findings) are surfaced through
  `write_ladder`/`edit_ladder`/`add_ladder_pou`/`apply_model`/
  `add_st_pou_with_caller`; `tests/test_authoring_warnings.py`.  The dead
  `_open_project` helper was removed (R6).
- **Review-round fixes, t38–t42** — earlier review findings F1/F2/F5
  (authoring instruction errors carry a structured code, `InstructionRefused`,
  t25), F6 (MCP `timeout` overflow → `INVALID_INPUT`) and F7 (MCP timeout test)
  landed in t25/t26; G23 (parameter override changes checks) in t26/t19.
  t38: skipped queued calls no longer
  overwrite `recovered_after_timeout`; `close` cannot let queued calls execute.
  t39: `token` + `dry_run` never rewrites `preview.json`/preview artifacts and
  never re-returns the old token (verify-only `verify_receipt`), and a refused
  token apply leaves preview `payload.xml`/`export_before.xml` byte-identical.
  t40: R3/R6 above.  t41 verified R1–R6 with the original repros (offline,
  575 tests OK at 17:30); one Low residual R1 race was fixed in t42.  Session
  state was final at t42 (`session.py` sha256 `B96C4C2BA4DD16DE…` — the hash
  at the t29 audit; the earlier `FB94BE9F…` value was wrong, audit NF1) and
  changed only in t48 to `A31D460CFC3273A4…` (SESSION_ERROR wire `exit_code`).
- **`--allow-gui-fallback` plumbing, t35** — the flag exists on the CLI and
  `GxWorks3(allow_gui_fallback=...)`; the C5 policy op `gui_fallback` /
  `GUI_FALLBACK_REQUIRED` guard exists.  **No new UIA/GUI path is implemented
  in this repo** — the flag is plumbing + guard only.
- **Ladder write pre-check** — `write-ladder` now runs the FB/FUN block
  pre-check with `allow_fb_call=False` by default; `Project.write_ladder(...,
  allow_fb_call=True)` is API-only (CLI has no allow-FBCALL flag).  The stale
  `fb_call_label_undeclared` rule text was corrected in t36, together with
  four other stale/contradicted wording spots in `validators.py` (wording
  only; rule codes, severities and logic unchanged).
- **U-19 live tool, t30** — `tools/live_u19_variants.py` no longer injects
  the MAIN-scan workaround; t16 re-verified the core-built payload live
  (`20261226T171420`, 25/25 checks, plus `stimulate`/`plc_state` smoke).

## Round 6 — t43–t46 final delta

- **Token retry until APPLIED (G32, t43; offline)** — `TOKEN_REPLAYED` is
  returned only when `applied_at` is set (the apply committed).  A token
  consumed by an attempt that did **not** reach APPLIED is retryable with the
  same token while every binding re-validates (token hash, TTL, tool kind,
  target, `state_hash`, payload hash); state drift →
  `TOKEN_STATE_MISMATCH` → create a fresh preview.  `consume_token` /
  `mark_token_applied` are idempotent (the first `consumed_at` / `applied_at`
  is kept; TTL and bindings are never refreshed).  A token-bearing apply whose
  outcome is not `committed` writes `rejected_receipt(_N).json` /
  `outcome_unknown_receipt(_N).json` / `saved_unverified_receipt(_N).json` /
  `no_op_receipt(_N).json` instead of `receipt.json`; `receipt.json` belongs
  only to the committed (APPLIED) apply, so a retry can complete.
  `outcome_unknown` stays one attempt / **no auto-retry**; an explicit retry
  is allowed only when file and flags are unchanged.  `refusal_receipt(_N).json`
  (pre-mutation, token unburned) and `token` + `dry_run` verify-only are
  unchanged.  New `tests/test_token_retry_until_applied.py` (9 tests;
  negative control `tests/work/t43-offline/`); `tests/test_m0_gate.py`
  consumed-alone assertion updated.  Source hashes: `state.py`
  `6e576158be7f09c7…0d33` (465 lines), `commit.py` `6cbb0e9eab07fb59…25e6`
  (1363 lines).
- **Audit-gap tests (G29/G30/G31, t44; offline)** — new
  `tests/test_acceptance_gaps_final.py` (29 tests at t44; +1 t48 → 30): no `ERROR:` string from the
  tool layer (27 `gxw3ctl/**/*.py` modules scanned, error catalogs + CLI
  envelopes + API/wire/MCP all checked; `SESSION_ERROR` legitimately contains
  the substring), CLI dispatch for `verify`, `recover`, `save-as`,
  `rename-object`, `delete-object`, `change-plc-type`, `monitor` (`setup` is
  **not** a CLI command — 54 commands; no `--session`/`--auto` global switch —
  the session subcommand/MCP is the documented interface), and close-in-`finally`
  for `Project`/`GxWorks3`/CLI/daemon shutdown plus CLI with and without a
  daemon.
- **Follow-ups t48/t49** — `SESSION_ERROR` over the daemon wire now returns the
  documented exit **1**: the daemon response carries `exit_code` and the client
  no longer defaults to 2 (t48, `gxw3ctl/session.py`; assertion added to
  `tests/test_acceptance_gaps_final.py`).  `TOKEN_REPLAYED` (t49,
  `gxw3ctl/errors.py`; code/stage/exit unchanged, exit 2): the **catalog**
  message reads "preview token was already applied (used to the end)" with
  remediation "create a new preview and token; an APPLIED token cannot be
  reused" — that message surfaces only through a default
  `Gx3Error("TOKEN_REPLAYED")` / the MCP unit construction.  Every real
  commit-pipeline refusal (`commit.py` four sites: `pipeline_dry_run_finish`,
  `run_save`, `run_action`, `run_xml_change`, lines 497/709/775/1031) overrides
  the message to "token replayed", so the surfaced text is
  `TOKEN_REPLAYED: token replayed — create a new preview and token; an APPLIED
  token cannot be reused` (only the remediation is the new catalog text).
  New `tests/test_token_replay_message.py` (7 tests) pins the catalog
  message/remediation, not the overridden pipeline message (audit NF5).
- **Live G34/G22/G3 (t45)** —
  - **G34 per-flow logs** (run `20261226T175038`): 8 flows with non-empty
    per-flow logs — open_rw 2,428 B, save 5,027 B, close 2,248 B, cold_reopen
    2,799 B, fingerprint 1,317 B, hidden_coexist 2,543 B, path_space_thai
    3,397 B, kill_after_save 3,253 B; each carries the HOST.REQ/RESP/ERR
    transcript.  The `*_host.log` stdout captures are still 0 bytes (the hidden
    host writes nothing to stdout in these flows); the flow logs are the raw
    logs.  Save committed (receipt run `20261226T105055Z-18c1f7`), cold reopen
    `equal`, sha `3b6698f5…` → `f14b2afb…`; hidden/hidden coexistence pids
    25956 / 26664 (visible GUI **not** exercised).
  - **G22 window-rect invariance** (runs `20261226T175332` and
    `20261226T175434`, both `invariance=true`): 26 boundary snapshots, 0 rect
    changes, 0 flag changes; creation sampler 68 samples / 0 rect changes
    (final run); layout-changer API hits 0 (only `PostMessageW` BM_CLICK and
    read-only `EnumWindows`/`GetWindowRect`/`IsWindowVisible`).  GX Works3 rect
    `[289,65,2209,1124]` (hidden) and GX Simulator3 `[1149,1176,1419,1435]`
    (visible) constant from first appearance to before `sim_stop`; the earlier
    few-px shift in `SIM-live-results.json` was not reproduced.
  - **G3 live host kill mid-import / mid-save** (run `20261226T175809`): one
    attempt each, host killed while the op was in flight — mid-save at
    t+0.314 s during `save`: `OUTCOME_UNKNOWN` exit 1, receipt
    `outcome_unknown` run `20261226T105817Z-796764`, sha unchanged at kill then
    changed `3b6698f5…` → `fc3f5211…` after +2 s because the GX child
    (`GXW3.exe`) completed the save after the host died (recorded; outcome
    stays `outcome_unknown`), file stayed locked until the child was killed,
    reopen `ok` / `diff_equal=true`; mid-import during `apply_xml`:
    `OUTCOME_UNKNOWN` exit 1 stage `import`, run `20261226T105838Z-1e4edb`, sha
    unchanged, reopen `ok` / `diff_equal=true`; no retry, no orphan process or
    lock left.  First run `20261226T175617` is kept as a failed attempt
    (`host_exited_after_kill: null` — probe race), not evidence.
- **Docs precision (NF1–NF4, G33)** — `session.py` hash in this changelog
  corrected (NF1); validators count corrected to **29 rules** (15 error /
  14 warning; 23 v2 pos/neg pairs + 6 block/pin rules) in STATUS and the
  backlog (NF2); STATUS known-gaps G18 duplicate removed and G21 labelled
  partial (NF3); VERIFY MCP cleanup-check fix now names the `wait_host_exit`
  grace-poll helper + 5 `HostExitWaitTest` tests (NF4); "Factors" sections
  added to [E4a](experiments/E4a.md), [E4b](experiments/E4b.md),
  [E5](experiments/E5.md) (G33).  `COMMANDS.md` corrected for `save-as`
  (C1 new path / C2 overwrite), `recover` (does not list runs/backups/LKG) and
  `verify` (no `--report-dir` CLI flag).
- **Docs precision (NF5–NF7, t50)** — `TOKEN_REPLAYED` wording fixed in
  STATUS/CHANGELOG/backlog (NF5: catalog message vs the pipeline's overridden
  "token replayed" message + new remediation); PITFALLS §8 and MIGRATION token
  rows aligned to the G32/t43 semantics (NF6: replay refused only when APPLIED;
  consumed-not-applied retry allowed while bindings hold; `TOKEN_STATE_MISMATCH`
  on drift; side receipts; `receipt.json` only on committed/APPLIED); stale
  "t47 addendum pending" pointers replaced by
  [ACCEPTANCE-AUDIT-FINAL-ADDENDUM.md](experiments/ACCEPTANCE-AUDIT-FINAL-ADDENDUM.md)
  and STATUS M1 set to PASS 10/10 per t47 with the U-12b-partial disclosure,
  M0 row carries the M0-live #5 literal-reading nuance (NF7).
- **Evidence copies** — `data/E0-LOGS-live-results.json`,
  `data/SIM-RECT-live-results.json`, `data/KILL-HOST-live-results.json`; 11
  receipts copied (`E0-logs-save-20261226T175038.json`, 8
  `SIMRECT-*-20261226T175434.json`, `KILL-mid-import-20261226T175809.json`,
  `KILL-mid-save-20261226T175809.json`); receipt inventory **130**.

## Fixed (found live)

- Session daemon: venv-launcher pid mismatch on `start_daemon`; serve-loop
  crash on list results; MCP two-step bare `run_id` resolution (round 3) —
  see PITFALLS §17.
- E2c: GX mnemonic label names (`sum`/`sel`) failed the caller rebuild only
  (`0x1AA0`, 1 error) — validators now flag them before the host.
- E2c: ST program POU was not registered in MAIN scan — core now registers
  by default (see Changed).

## Documented deviations (not defects)

- **Command count: 54 vs proposal M0 target 35 (audit G18).**  The 35 original
  command names and positional arguments are kept; the M0/M1/M2 surface added
  the rest (`save`, `save-as`, `comments`, `verify`, `preview`, `recover`,
  `restore`, `caps`, `doctor`, `selftest`, `evidence`, `session`, `mcp`,
  `fingerprint`, `gx3-read`, ...).  `tools/check_docs.py` checks the
  documented list against the parser; the count is not pinned to 35.  See
  MIGRATION.md "Command count".
- **Muted upstream figures**: the proposal said "~300 scripts" for the
  gxworks-work corpus and 35 commands; the enumerated counts at 2026-12-26
  are 128 `.py` scripts (MIGRATION.md inventory) and 54 commands (this
  section).  No claim is made that these upstream numbers were ever measured.

## Evidence added on 2026-12-26 (not promotions)

- E2c final suite `20261226T162800`: 6/6 committed, cold reopen equal, exact
  export readback, simulator `D0` values 7 / 30+70 / 7 / 0 / 11+22 / 7;
  61 E2c receipts (final + probe1 + probe2).
- Session timeout `20261226T160519` and orphan restart `20261226T160609`
  (see SESSION-TIMEOUT-LIVE.md; one receipt `SESSION-timeout-save-…json`).
- U-12b doctor `20261226T163635` + sweep `20261226T163928`
  (`data/DOCTOR-live.json`, `data/U12B-live-sweep-results.json`,
  `receipts/U12B-live-sweep-…json`).
- Daemon contention **baseline (pre-fix)** `20261226T164350` under
  `tests/work/live_daemon_contention/` — 2 concurrent writers both committed
  (serialised; 5 reads ok), plus the recorded inflight-row warning; kept only
  as the before picture.
- **Daemon contention post-fix t28** `20261226T170305` — exit 0, 13/13 gates,
  warnings=[]; writers serialised (`20261226T100315Z-23be39` then
  `20261226T100328Z-3b9983`), second write open `PROJECT_LOCKED` holder
  `s-0403282ef2dd`, re-attach/read-only attach, timeout `call_id`
  `c-bf4fc5248b` with state `unknown` then late `recovered_after_timeout`, late
  receipt `20261226T100339Z-d98af0`, clean stop, source sha unchanged.
- **MCP per-call timeout live t34** `20261226T171217` — exit 0, 17/17 checks,
  `timeout=0.02` through the MCP tool; ping 6.4 ms / `sessions_list` 23.3 ms
  in flight; late completion 11.182 s (row `unknown`); `open` after a
  successful call; apply receipt `20261226T101226Z-4b7158` == token run_id,
  preview run `20261226T101225Z-4faa52`; clean stop.
- **Program-POU MAIN-scan re-verify + `stimulate`/`plc_state` live t16**
  `20261226T171420` — 25/25 checks, `D0=7`, scan `[ProgPou 0/1, ProgST 1/2]`,
  `M10=1, D100=1234` readback, `plc_state` run/stop consistent.
- **Offline review verification t41/t42** — R1–R6 closed with original repros
  (575 tests OK at 17:30 snapshot); t42 fixed the Low residual R1 race.
  **Baseline/incident only** (not evidence): t27 driver-bug runs
  `20261226T170013` / `T170157` (only `committed_receipt` false, driver
  expectation bug fixed in t33) and cleanup-check runs `20261226T170948` /
  `T171029` (only `host_stopped` false; superseded by the passing `T171217`).

## Verification at the docs pass (2026-12-26, t46 final delta)

- `tools/check_docs.py` → `{'ok': True, 'problems': []}` (exit 0) with the
  required-doc set and the CAPABILITIES / RECIPES / SKILL checks.
- `tools/gen_capabilities.py --check` → ok.
- `gxw3ctl caps --check` → exit 0 (56 capabilities: 8 verified / 26 partial /
  20 unverified / 2 blocked; unchanged — no promotion by docs or runs).
- full offline suite `& '.venv\Scripts\python.exe' -m unittest discover -s
  tests -t .` → **`Ran 622 tests`, `OK` (exit 0)**, measured 2026-12-26
  ~18:07 +07:00 (576 at the t29 final audit; +9 t43, +29 t44, +1 t48, +7 t49).
  Historical snapshot: the 41 review regression tests were added afterwards (663 tests), and the 7
  host-hardening tests after that (670 tests / 12 skipped current); see STATUS §11.
  Earlier counts (128 / 116 / 217 / 357 / 484 / 514 / 520 / 575 / 576 / 585 /
  614) are historical or intermediate; audit documents keep their snapshot
  counts with a note.
- receipt inventory: **130** files under `docs/experiments/receipts/`, all
  pass `receipts.validate_receipt` (119 at the t29 final audit + 11 t45 copies:
  `E0-logs-save-…json`, 8 `SIMRECT-*-…json`, 2 `KILL-mid-*-…json`).
  `M1-preview-…json` was renamed `M1-replay-refused-…json` with contents
  untouched.

## Limits still open

See [UNSUPPORTED.md](UNSUPPORTED.md) and the "Known gaps" section of
[STATUS.md](STATUS.md): real PLC hard-off; visible-GUI coexistence (G1) and
E0b/E0d decisions in registry/policy (G2) not exercised/recorded; timeout not
driven against a truly stuck host; high writer contention not benchmarked; DSH
MCP-client smoke not run (direct JSON-RPC child used, G24); mutating MCP tools
enabled while U-12b stays partial (G25); foreign pre-existing simulator live /
host `0x1026` not exercised (G21 residual); TH/EN reviewer sign-off not
evidenced; independent evidence review absent.  U-19/M3 stays conditional:
`PRM_CPU_MISMATCH` / PRM-first was not experimentally verified (G27),
non-empty caller bodies and broader FUN types are not exercised, and U-20 bench
is blocked (C4 hard-off) — no card "DONE".
Known tooling quirk (fixed in t37): the `comments diff` CLI subcommand used to
raise `AttributeError` because `--before`/`--after` were missing from the
parser; use `comments diff --before a.xml --after b.xml` or `diff-xml --area
comments`.  The new U-18 docs are written in English; a Thai/English reviewer
sign-off (a U-18 acceptance item) is **not** evidenced here and remains open.
The audit snapshots in [ACCEPTANCE-AUDIT-ROUND5.md](experiments/ACCEPTANCE-AUDIT-ROUND5.md)
and [ACCEPTANCE-AUDIT-FINAL.md](experiments/ACCEPTANCE-AUDIT-FINAL.md) (t29)
are historical; their GAP lists are closed/remaining per
[STATUS.md](STATUS.md) "Known gaps" item 10; the t47 delta addendum is
[ACCEPTANCE-AUDIT-FINAL-ADDENDUM.md](experiments/ACCEPTANCE-AUDIT-FINAL-ADDENDUM.md),
and its NF5–NF7 findings are folded into the docs (t50).
