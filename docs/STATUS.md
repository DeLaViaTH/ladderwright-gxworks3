# STATUS — honest implementation and verification status

Last updated: 2026-12-27 (Asia/Bangkok).  This file is the human-readable
companion to `registry/capabilities.json`; the machine check for README claims
is `tools/check_docs.py`.

Scope of this pass: it integrates the round-5/6 work (E2c live, U-12b live
doctor/sweep, MCP per-call timeout, validators, MAIN-scan fix, audit fixes,
U-18 doc set), the **round-6 delta** (t43 token retry-until-APPLIED G32,
t44 G29–G31 tests, t45 live G34 per-flow logs / G22 rect measurement / G3
host kill, G33 Factors sections), the **M0 closure t51** (E0d visible-GUI
coexistence G1 live `20261226T214941`; E0b/E0d decisions in
`registry/decisions.json` + `gxw3ctl/policy.py` G2; `tests/test_e0_decisions.py`),
the **U-16/M2 closure pass t52** (truly stuck host live `20261226T221612`;
FIFO call queue + queued-timeout retire scope + `Host.abort()` +
`read_daemon()` retry; FIFO fairness/3-writer live `20261226T221845`;
`tests/test_session_fair_queue.py`, `tests/test_host_abort.py`,
`tests/test_daemon_fairness_tool.py`), the **M1–M2 closure pass t53**
(U-15 LabelData/LDDB live verification `20261226T224002`; daemon
whitelist/lock-leak/host-tree-death live `20261226T224241`; post-save host-read
death live `20261226T224400`; G32 token retry-to-APPLIED live
`20261226T224606`; 24-reader fairness `20261226T225300`; G21 foreign
simulator + already-start `20261226T225042`; G24 DSH-bundled MCP-client smoke
`20261226T225426`; generated-payload timestamp determinism + preview-artifact
preservation fixes; [experiments/M1M2-CLOSURE.md](experiments/M1M2-CLOSURE.md)), the **M2 residual closure pass t54** (host-only kill live `20261226T234203` 40/40; CLI modes live `20261226T234228` 50/50; live capability sweep `20261226T234536` 56/56 covered, 52 passed, 4 unsupported on 1.130; [experiments/M2-RESIDUALS-LIVE.md](experiments/M2-RESIDUALS-LIVE.md)), the **0.3.1 trust/docs patch (2026-12-27: README/STATUS test-count truth plus a discovery-checked README marker; remote argv order normalisation; CI Python 3.12/3.13 matrix; evidence `commit_sha` provenance; package/tag version 0.3.1; [QUICKSTART.md](QUICKSTART.md))**, and the audit snapshots in
[experiments/ACCEPTANCE-AUDIT-ROUND5.md](experiments/ACCEPTANCE-AUDIT-ROUND5.md)
and [experiments/ACCEPTANCE-AUDIT-FINAL.md](experiments/ACCEPTANCE-AUDIT-FINAL.md)
(t29).  Those audit sections are **historical**: items they flagged are fixed
below, and the remaining open GAPs are listed under "Known gaps / honesty
notes" (item 10).  The final re-audit addendum (t47) is
[experiments/ACCEPTANCE-AUDIT-FINAL-ADDENDUM.md](experiments/ACCEPTANCE-AUDIT-FINAL-ADDENDUM.md);
its findings NF5–NF7 are folded into this file and the other docs (t50), and
this file remains the authoritative status summary.

**Audit provenance (2026-12-26):** the audits in `docs/experiments/` were performed by a separate **AI
auditor agent** role in the same working session (`acceptance-auditor`, team
gxw3-upgrade-round4) — they are **not an external human audit**. Their test counts are historical snapshots;
see §11 for the current count, and README "Trust boundary" for the scope of `REAL_PLC_DISABLED`.

## How to read "status"

| Registry status | Meaning here |
|---|---|
| `verified` | a capability with a **receipt** under `registry/evidence/<id>.json`, checked by `gxw3ctl caps --check`; every promoted entry lists its receipt in this file |
| `partial` | implemented and/or exercised, but not promoted (no complete receipt/review, or a sub-path is untested) |
| `unverified` | implemented or seeded, not exercised live on this machine |
| `blocked` | policy-hard-off or depended on an experiment/bench that is not done (C4 real PLC: `transfer.real_plc`, `slmp.real`) |
| `planned` | stub/seed only |

`verified` is **not** a tamper-proof authorization: evidence and receipts live
under the same Windows account as the agent.  It means "a receipt exists and
matches the registry"; see `docs/PITFALLS.md`.  All 8 evidence files carry a
`self-review` reviewer string, not an independent review (audit caveat).

## Milestones

| Milestone | Offline | Live on this machine | Overall |
|---|---|---|---|
| **M0 — Trust floor** | implemented + tests | E0, E1, E4a, live M1 preview/apply/publish/restore, live simulator M0 flow; **t45 live kill mid-import/mid-save (G3)** and rect-invariance measurement (G22); **t51 live E0d visible-GUI coexistence `20261226T214941` (G1) + E0b/E0d decision record (G2)** | **PASS — G1/G2 closed (t51), one disclosed literal-reading nuance**: a visible GX GUI project A (`ui=0`) and a hidden-host copy B (`ui=2`, different file) are separate GX processes with no window/foreground change, A usable, no attach (`data/E0-VISIBLE-COEXIST-live-results.json`); decisions in `registry/decisions.json` + `policy.py`; the M0-live #5 clause is PASS against the design failure table, with one literal reading PARTIAL — the mid-save sha changed after the kill (`3b6698f5…` → `fc3f5211…`) because the GX child completed the save, while the outcome stays `outcome_unknown` (disclosed, t47 addendum §3; see item 4) |
| **M1 — Authoring truth** | implemented + tests | E1/E4a/E2/E2b/E2c/E4b/E5 + transaction/publish + live sim + simulator M0 flow; **t53 G32 retry-until-APPLIED live `20261226T224606` (24/24)** | **PASS — 10/10 criteria per the t47 addendum** (auditor re-audit after t43–t49; G32 closed offline + now live, replay after APPLIED still refused, verify-only intact): validators, ladder/comments, diff, transaction, E2/E2b/E2c paths are evidenced.  Honest qualifiers: U-12b stays `partial` (live sweep 13 read-only probes, not every capability); TH/EN reviewer sign-off + independent evidence review are U-18/M2 items and still open; see gaps |
| **M2 — Surface & evidence** | session/MCP/reader/sim contract code + offline tests; U-18 docs + registry/evidence | simulator M0 flow + E5; session daemon + MCP live smoke x2; round-4 timeout/orphan; **post-t24 contention `20261226T170305` (13/13 gates)**; **MCP per-call timeout `20261226T171217` (17/17 checks)**; close-in-finally + CLI daemon/no-daemon tests (G31); **t52 truly stuck host `20261226T221612` (24/24) + FIFO fairness/3-writer `20261226T221845` (21/21) + FIFO queue + `Host.abort()` + `read_daemon()` retry**; **t53 U-15 reader `20261226T224002` (26/26), daemon whitelist/lock-leak/host-tree-death `20261226T224241` (29/29), post-save host-read death `20261226T224400` (18/18), 24-reader fairness `20261226T225300` (21/21), G21 foreign simulator + already-start `20261226T225042` (17/17), G24 DSH-bundled MCP client `20261226T225426` (23/23)**; **t54 host-only kill + orphan re-attach `20261226T234203` (40/40), CLI direct/daemon modes `20261226T234228` (50/50), live capability sweep `20261226T234536` (56/56 covered: 52 passed, 4 unsupported on 1.130)** | **partial** (only **G26** human TH/EN reviewer sign-off + independent evidence review remains for M2; G25 condition met by t54's 56-capability live sweep; U-12b live breadth, orphan re-attach and host-only kill timing closed t54; M3/G27 frontier is not M2 — see [M2-RESIDUALS-LIVE](experiments/M2-RESIDUALS-LIVE.md)) |
| **M3 — Frontier** | E2/E2b/E2c passed → INT-wired FB pins, multi-instance, FUN BOOL pin and ST callers verified on 1.130/FX5U; U-19 helper + MAIN-scan fix | staged FB (`FBCALL`) and FUN (`FUNCALL`) verified live; U-16/t16 live scan re-verify 25/25 | **partially unblocked; C4 blocked as designed** — priority P1; PRM-first / `PRM_CPU_MISMATCH` not experimentally verified; no M3 "DONE" |

## Card-by-card

Status values below are the backlog view; **"Done" means code + offline tests +
the listed live evidence exist**, not that every edge case in the card's
acceptance list was exercised.  Remaining gaps are listed at the end.

### M0 trust floor

| Card | Status | Evidence / notes |
|---|---|---|
| U-00 E0 baseline | **Done (live)** | [experiments/E0.md](experiments/E0.md), `data/E0-results.json`, `receipts/E0-save-…json`. **G1 closed (t51)**: E0d visible-GUI coexistence live `20261226T214941` — visible GX GUI project A (`ui=0`, GX 13964, window hwnd 16056600 rect `[289,65,2209,1124]`) + copy-first hidden host copy B (`ui=2`, GX 4616, no visible window); separate hosts/GX, foreground and A's rects unchanged, A usable (flags/POUs/export equal), no attach, shas unchanged, clean cleanup — [data/E0-VISIBLE-COEXIST-live-results.json](experiments/data/E0-VISIBLE-COEXIST-live-results.json). **G2 closed (t51)**: E0b/E0d decisions in `registry/decisions.json` + `gxw3ctl/policy.py`; `tests/test_e0_decisions.py` (7). Limits: one run; A opened by our own host (`ui=0`), not a human double-click. |
| U-01 strict gate + cold reopen (M0) / transaction + publish (M1) | **Done (live + offline)** | `commit.py`, `transaction.py`; offline `tests/test_m0_gate.py`, `tests/test_m1_m2.py`, `tests/test_acceptance_gaps.py`. Live M1 flow below. Live kill *during* save/import is covered in t45 (run `20261226T175809`, G3): `OUTCOME_UNKNOWN` exit 1, one attempt, no retry, no orphan/lock; offline host-death tests assert `outcome_unknown`, lock release, no orphan and no retry (`test_host_death_in_session_releases_lock_and_leaves_no_orphan`, `test_import_host_death_is_outcome_unknown_without_retry`, `test_save_timeout_is_exit_124_without_retry`). |
| U-02 backup + preview + file hash / token binding | **Done (live + offline)** | backup/restore/retention + preview/token in `state.py`/`commit.py`; live preview→apply→publish→restore. Fixed: stamp-ordered prune (PITFALLS §7); token/preview receipt separation + non-burning failed check (PITFALLS §1, §8); preview record is never overwritten by a token apply/refusal (D1 → t20/t39; `verify_receipt(_N).json` for token+dry_run verify-only). Offline: `test_no_change_local_diff_equal_is_no_op_without_import_or_save`, `test_locked_file_open_refused_before_any_host_call`, `test_receipt_write_failure_after_commit_reports_mutation_completed`. **Token retry until APPLIED (G32, t43; offline)**: `TOKEN_REPLAYED` only when `applied_at` is set; a consumed-but-not-applied token is retryable with the same token while every binding re-validates incl. `state_hash` (drift → `TOKEN_STATE_MISMATCH`); `consume_token`/`mark_token_applied` idempotent (first timestamps, TTL/bindings never refreshed); a non-committed token apply writes `rejected_receipt(_N).json` / `outcome_unknown_receipt(_N).json` / `saved_unverified_receipt(_N).json` / `no_op_receipt(_N).json` instead of `receipt.json`; `outcome_unknown` = one attempt / no auto-retry. `tests/test_token_retry_until_applied.py` (9 tests); retry-to-APPLIED tested **offline and live** (t53 `20261226T224606`, 24/24 — [M1M2-CLOSURE](experiments/M1M2-CLOSURE.md); PITFALLS §25). The `TOKEN_REPLAYED` **catalog** entry (t49, `errors.py`; code/stage/exit unchanged, exit 2) reads message "preview token was already applied (used to the end)" with remediation "create a new preview and token; an APPLIED token cannot be reused" — that message surfaces only via a default `Gx3Error("TOKEN_REPLAYED")` / the MCP unit construction.  The real commit-pipeline refusals (`commit.py`, four sites: `pipeline_dry_run_finish`/`run_save`/`run_action`/`run_xml_change`, lines 497/709/775/1031) override the message, so the surfaced text is `TOKEN_REPLAYED: token replayed — create a new preview and token; an APPLIED token cannot be reused` (message "token replayed", new remediation); `tests/test_token_replay_message.py` (7 tests) pins the catalog message/remediation, not the overridden pipeline message (audit NF5). |
| U-03 error model + envelope + exit codes | **Done (offline + live error path)** | `errors.py`; exit-code matrix test (`tests/test_acceptance_gaps.py::ExitCodeMatrixTest`, incl. 255 only for `HOST_UNAVAILABLE`); live `GX_IMPORT_FAILED` RC 6403 = 0x1903 exit 3 (E4a bad payload; E2 same-import FBCALL with importErrors=136); `0x1AA0` → `GX_REBUILD_FAILED` exit 3 (t8). **G29 closed (t44)**: `tests/test_acceptance_gaps_final.py` (`NoErrorStringTest`, 6 tests) scans 27 `gxw3ctl/**/*.py` modules and error catalogs / CLI envelopes / API / session wire / MCP for a bare/leading `ERROR:` string (`SESSION_ERROR` legitimately contains the substring). |
| U-04 safety gate (layout guard, C4 off, C5 opt-in, ephemeral owner) | **Implemented + offline tests + live sim flow (partial, not "Done")** | `policy.py`, `simui.py`; static layout guard + target-bound clicks (`tests/test_policy_simui.py`); [SIM-M0-LIVE.md](experiments/SIM-M0-LIVE.md) (start/stop, device write + readback, RUN/STOP/RESET clicks, download STOP click + `gui_actions`). Real PLC refused by the Python control plane (`REAL_PLC_DISABLED`; the C# host is not a security boundary — README "Trust boundary"); every C4 policy op (incl. SLMP and `set_run_status`) tested `REAL_PLC_DISABLED`; `write_devices` foreign/real refusal tested. `--allow-gui-fallback` is plumbed on every command + `GxWorks3(allow_gui_fallback=...)`, policy op `gui_fallback` refuses `GUI_FALLBACK_REQUIRED`, tests `tests/test_gui_fallback_cli.py` / `test_acceptance_gaps.py::GuiFallbackOptInTest` — **no new UIA/GUI path is implemented** (plumbing + guard only). Window rect: the earlier SIM live run recorded a few-px shift; the **t45 re-measurement** (`20261226T175332` / `T175434`) recorded 0 rect changes / 0 flag changes over 26 snapshots (creation sampler 68 samples, 0 changes; layout-changer API hits 0) — G22 closed by measurement. |
| U-05 test runner + offline CI + fake host | **Done (offline)** | `tests/` package, fake host contract + recorded transcript, **739 tests / 11 skipped** (Windows, 2026-12-27: `Ran 739 tests … OK (skipped=11)` after the 0.3.1 tests; README `test-count` marker guarded by `tools/check_docs.py`; older snapshots 730/711/… are listed in §11); `tools/offline_ci.ps1` runs tests + docs + caps + sweep; CI runs Python 3.12 and 3.13 on Windows and Ubuntu. New test files/areas: `test_acceptance_gaps.py` (37), `test_acceptance_gaps_final.py` (30), `test_token_retry_until_applied.py` (9), `test_token_replay_message.py` (7), `test_doctor.py`, `test_authoring_warnings.py`, `test_comments_diff_cli.py`, `test_gui_fallback_cli.py`, `test_program_scan.py` (22). |
| U-06 receipts + audit + steps[] | **Done (offline + live)** | `receipts.py`; schema negatives, immutable write, audit-refused-before-host, `steps[]`; **182** live/run receipts copied under `experiments/receipts/` (daemon 2, E0 2, E1 3, E2 11, E2b 7, E2c 61, E4a 3, E5 15, KILL 2, M1 4, MCP 1, MCPDSH 2, P0C 5, P0D 4, FAIRNESS 4, FAIRNESS24 4, G36 4, G21 3, POSTSAVE 1, TOKEN 3, U15 2, recover 1, SESSION 2, SIM 7, SIMRECT 8, U12B 1; all validate; t53 added 15). The 11 new copies are t45 evidence (`E0-logs-save-20261226T175038.json`, 8 `SIMRECT-*-20261226T175434.json`, `KILL-mid-import-20261226T175809.json`, `KILL-mid-save-20261226T175809.json`). E4b produced none (offline archive edit). **Naming note:** the file formerly copied as `M1-preview-20261226T152544.json` is the `TOKEN_REPLAYED` **rejected** record and is now named `receipts/M1-replay-refused-20261226T152544.json`; the preview record exists only in `data/M1-acceptance-results.json` (contents of receipts untouched, rename only). |
| U-12a registry seed + caps --check + README banner + doctor | **Done (offline; doctor tested)** | registry 56 entries (8 verified / 26 partial / 20 unverified / 2 blocked); claims marker in README checked by `tools/check_docs.py`; `caps --check` green; `doctor --offline` is a true no-host path (15 checks incl. offline `registry_check`; measured `ok=true`, total 15, failed 0) pinned by `tests/test_doctor.py`; the earlier D2 hidden-host spawn is fixed (t21). |
| U-13 E1/E4a (M0 part) | **Done (live)** for tested factors | [E1](experiments/E1.md), [E4a](experiments/E4a.md). E1 refuted "no PRM → 0x1903" for a valid ST FB import; E4a confirmed comment-row rules + full-list merge. |
| U-18 docs/skills/migration/provenance (M0 part) | **Done (docs)** | README banner + claims map, [COMMANDS.md](COMMANDS.md), [MIGRATION.md](MIGRATION.md), [PITFALLS.md](PITFALLS.md), [CHANGELOG.md](CHANGELOG.md), experiment docs; `check_docs` requires the U-18 doc set and fails on drift. |

### M1 authoring truth

| Card | Status | Evidence / notes |
|---|---|---|
| U-07 CLI/API parity | **Mostly done** | 54 commands documented in COMMANDS.md and matched to the parser by `check_docs`; `--json` single envelope; `project.info()` added for session/MCP; `comments diff --before/--after` fixed (t37, `tests/test_comments_diff_cli.py`); `read-ladder --flat` tested (t19); `selftest` offline tested. Not an exhaustive 46-tool parity claim; **G30 closed (t44)** — `CliDispatchGapTest` (8 tests, `tests/test_acceptance_gaps_final.py`) covers CLI dispatch for `verify`, `recover`, `save-as`, `rename-object`, `delete-object`, `change-plc-type`, `monitor`; `setup` is **not** a CLI command (54 commands; no global `--session`/`--auto` switch — `session` is a subcommand). |
| U-08 validators v2 + error-driven loop | **Closed (offline tests; E2/E2b evidence)** | `validators.py`: **29-rule registry** (15 error / 14 warning) — 23 positive/negative pairs in `tests/test_validators_v2.py` plus 6 block/pin rules tested in `test_validators_v3.py`/`test_validators_v4.py`/`test_authoring_guards.py`/`test_authoring_warnings.py`/`test_acceptance_gaps.py` — with severity gating, native-code→fix mapping, error-driven loop (cap 3, stops on `outcome_unknown`); `FUNCALL`/`FBCALL` rule metadata carries the `E2/E2b` evidence; `tests/test_validators_v3.py` (22: 0x1AA0 catalog, mnemonic guard, FB/FUN block pre-check); stale rule text corrected (t36). Remaining limits: mnemonic guard is conservative (only `sum`/`sel` live-verified); rule metadata is evidence-level, not a proof for every CPU. |
| U-09 ladder rung model + comment placement | **Done (live)** | `model/ladder.py`; E4a readback + structured parse; tests; `read-ladder --flat` CLI tested (t19). |
| U-10 device comments first-class | **Done (live)** | `model/comments.py`; E4a live merge/readback/remove/Z0; tests; fixed "changed entry reported lost" bug; abort-when-count<expected negative test (`test_apply_comments_aborts_without_save_when_an_entry_is_lost`); failure code mapped to `COMMENT_COUNT_UNCHANGED` (`COMMENT_ENTRY_LOST` catalog-only). |
| U-11 xmldiff v2 + canonical content hash | **Implemented + offline tests** | `xmldiff.py`; comment change detected (`commentlist:`), canonical hash stable, `--area` filter; E0/E4a used it live; `comments diff` CLI works (t37). |
| U-12b doctor full + evidence sweep + selftest | **Done (live) — full 56-capability sweep t54** | `doctor` (live 14/14 checks incl. host spawn, `data/DOCTOR-live.json`; offline 15 checks, tests `tests/test_doctor.py`); `selftest` works (42 operations / 56 capabilities) and is offline-tested; `evidence run/verify/promote` (no auto-promote, write caps need L4); `tools/evidence_sweep.py` offline 12-probe sweep (seed, same order twice, leak check, seed in run record); **live sweep** `tools/live_evidence_sweep.py` run `20261226T163928` (seed `20261226`): 13 read-only probes, 2 same-order passes identical, leak-free, hashes before=after, nothing promoted ([U12B-LIVE](experiments/U12B-LIVE.md), `data/U12B-live-sweep-results.json`, `receipts/U12B-live-sweep-20261226T163928.json`); run history in [VERIFY.md](VERIFY.md). **t54 close:** `tools/live_capability_sweep.py` exercises **all 56** registry capabilities live on fresh copies (`20261226T234536`: 56/56 covered, 52 passed, 4 unsupported on 1.130 — `object.rename`, `object.delete`, `object.comments_read`, `monitor.all_pou`; cleanup ok; registry unchanged; no promotion) — [M2-RESIDUALS-LIVE](experiments/M2-RESIDUALS-LIVE.md). The 13-probe read-only sweep remains read-only by design. |
| U-13 E2 (two-stage FB/FUN), E4b (`_DC.db` row-level), E5 (simulator I/O contract) | **Done (live, 2026-12-26)** | **E2**: same-import FB decl + FBCALL caller → `0x1903`/`6403`/`importErrors=136`; staged declaration→caller (no PRM and PRM-first) import 0/rebuild 0/cold reopen equal, pin walker intact, Simulator3 `X0→M0` ([E2](experiments/E2.md), 11 receipts). **E2b** (stamp `20261226T155835`): FUN path (`F_Add` FUNCALL) verified; same-import FUN fails the same way. **E2c** (stamp `20261226T162800`, 6/6 cases committed): INT-wired FB pins, multi-instance, FUN BOOL pin, ST callers ([E2c](experiments/E2c.md), 61 receipts incl. probes). **E4b**: row-level `_DC.db` update/insert/delete reflected in GX export; `DelFlag=1` not honored; GX reads at open without rebuild ([E4b](experiments/E4b.md)). **E5**: `StartSimulator` without download runs the program (`X0→M0`), `K4X0` refused before host, `SD203 0/2` + `SM403 1/0` + `SD200 0/1` track RUN/STOP, `SD0=0` ([E5](experiments/E5.md), 15 receipts). |
| M1 live acceptance (copy → preview → token apply → publish → restore) | **Passed (live) for the listed flow** | run `20261226T152544`: preview `file_unchanged=true` + token; apply `committed`, cold reopen ok, `FB_Acc` added; replay refused exit 2 (`TOKEN_REPLAYED`); publish committed with backup sha = original and target = work copy; published reopened with `FB_Acc`; restore byte-identical; publish without consent `POLICY_REFUSED`; sample untouched. **Preview evidence** is `data/M1-acceptance-results.json` (the copied `M1-replay-refused-…json` is the rejected replay, not the preview receipt). **"Apply twice diff empty"**: a fresh-token re-apply of the same payload ends as `NO_OP_IMPORT` exit 3 after import/rebuild **without a second save**, file unchanged (`test_reapplying_same_payload_is_refused_without_second_save`); it is not an idempotent second commit. |
| U-12b offline evidence sweep (shuffle+seed) | **Done (offline)** | `tools/evidence_sweep.py --seed N`: 12 offline probes in seed-shuffled order, same order run twice, per-probe state-leak check (registry/sample sha), seed + order + both passes in a receipt-shaped run record; `test_sweep_shuffle_seed_same_order_and_leak_free`. |

### M2 surface & evidence

| Card | Status | Evidence / notes |
|---|---|---|
| U-14 simulator I/O contract | **Implemented + offline tests + live smoke** | [SIMULATOR.md](SIMULATOR.md); `simui.py` target-bound buttons + layout guard, `sim_start/stop` (no download needed), `plc_run/stop/reset`, `write_devices`/`read_devices` by bit name, `SD203/SM403/SD0` state reads; `Project.stimulate()` + `Project.plc_state()` landed (t23) and were exercised live in the scan re-verify run `20261226T171420` (`stimulate` committed with readback `M10=1, D100=1234`, `D0` stayed 7; `plc_state` run `{sd203:0, sm403:1, sd0:0, mode:"run"}` then stop `{sd203:2, sm403:0, mode:"stop"}`). Live [SIM-M0-LIVE](experiments/SIM-M0-LIVE.md) + [E5](experiments/E5.md). Registry sim/device caps stay `partial` (write-family rule asks for L4 project cold reopen, not applicable to simulator-boundary receipts). **G21 closed t53 (live `20261226T225042`, 17/17):** a foreign pre-existing simulator (B attaches read-only to the visible owner project) is refused `SIMULATOR_FOREIGN` before the host for `write_devices`, and `sim_start` is refused before host (`READONLY_PROJECT`); A stays simulating. The owner second `sim_start` is `already=true` (fresh receipt); raw second View.StartSimulator on 1.130 returned **hr=1 rc=0x1015** (not 0x1026) and maps to `GX_ALREADY_SIMULATING`; both 0x1015/0x1026 accepted, 0x1026 unit-tested.  `tests/test_sim_already.py` (2). Window rect re-measured in t45 (`20261226T175332`/`T175434`): 0 rect changes over 26 snapshots, creation sampler 68 samples 0 changes — G22 closed (the earlier few-px shift was not reproduced). |
| U-15 offline `.gx3` reader | **Done (layout verified live, t53)** | `gx3file.py`; synthetic archive tests + real sample (83 members, 2,919 device comments, 18 label rows, 23 ladder blocks) read-only; **E4b verified the `*_DC.db` schema on 1.130 FX5U** (update/insert/delete readback, `DelFlag` not honored).  **t53 live `20261226T224002` (26/26):** LDDB `LadderBlocks` 23 = live `read_ladder` 23 rungs (62 rows) = `MIL` 23, data `V1:`; on a copy, preview->token->apply added ST FB `FB_Lab` (committed, cold reopen equal) and `LabelData.db` (LabelType **5126**) column 1 class (`VAR`/`VAR_INPUT`/`VAR_OUTPUT`), column 2 name, column 3 data-type id (BOOL 1, INT 4) matched the live export; reader now exposes `label_type_id` + `mapped` and the programs note.  Registry `gx3.reader` remains `partial` (no promotion). |
| U-16 session daemon + queue + locks | **Done (live + offline) — t54 closed orphan re-attach, host-only kill, CLI live** | `session.py`: single host, global call lock, per-project single-writer lock, per-call `inflight` map (`call_id` keyed, `queued`/`running`), stale-lock/orphan report on restart, daemon registry (`_write_registry`), per-op timeout (120 s default, 300 s build/import style, `timeout` 0.01–3600 s override), threaded accept. Live: [SESSION-MCP-LIVE](experiments/SESSION-MCP-LIVE.md) `20261226T155359` (5 calls one host, cross-target refusals); **round-4 timeout/orphan** `20261226T160519` / `20261226T160609` ([SESSION-TIMEOUT-LIVE](experiments/SESSION-TIMEOUT-LIVE.md)) — **pre-t24**; **t28 post-fix contention** `20261226T170305` (13/13 gates, warnings=[]): daemon 27708 / host 28336 / session `s-0403282ef2dd`, 5 mixed reads ok, 2 concurrent writers serialised (`write_b` `20261226T100315Z-23be39`, then `write_a` `20261226T100328Z-3b9983`; both committed, cold reopen equal), second write `open` refused `PROJECT_LOCKED` holder `s-0403282ef2dd`, re-attach `--extra` ok, read-only open ok, timeout `HOST_TIMEOUT` 124 / `outcome_unknown` / `call_id c-bf4fc5248b` with state `unknown` then late completion `recovered_after_timeout` + `unknown_at_recovery=true`, late receipt `20261226T100339Z-d98af0` committed cold reopen equal, final state `open` after a successful `info`, lock held while open / released after close, clean stop, source sha `dcfc818f` unchanged. Offline: `test_registry_records_orphan_sessions`, `FastSessionDaemonTest`, `tests/test_daemon_contention_tool.py` (29+ tests), t38/t42 fix tests. **t52 (M2)**: a truly stuck host (real hidden host process suspended with `NtSuspendProcess`, NTSTATUS 0) answered `info` with `HOST_TIMEOUT` 124 / `outcome_unknown` / `leave_state` unknown in 0.639 s while `ping` 10/10 (max 30.4 ms) and `list` 2/2 stayed answerable; the session became `unknown`, `host_pid` cleared, late completion `recovered_after_timeout` (`HostError`), old host + `GXW3.exe` child gone, close released the lock, a fresh host reopened and `info` succeeded (`20261226T221612`, 24/24 checks; `data/STUCK-HOST-live-results.json`). FIFO queue + writer hammering (`20261226T221845`, 21/21 checks): one committed `save` (13.101 s) + six queued `info` readers ran in arrival/exec_order 1..7; three queued `save` calls ran in arrival/exec_order 8, 9, 10 (11.756 / 23.194 / 34.928 s), all committed with distinct receipts and cold reopen `ok/equal`; 580 pings all pong (max 139.5 ms) (`data/FAIRNESS-live-results.json`, 4 receipts). New code: FIFO `_call_queue` + per-call `exec_order`/`call_id` on success, queued-timeout no longer retires a healthy host, `Host.abort()` kills our own host process before closing a stuck buffered stream, `read_daemon()` retries transient `daemon.json` reads. Offline: `tests/test_session_fair_queue.py` (6), `tests/test_host_abort.py` (2), `tests/test_daemon_fairness_tool.py` (4); full suite **711 tests OK**. **t53 live:** whitelist `call method=close` refused `INVALID_INPUT` (row/lock/host kept), lock-leak attach read-only row `lock_acquired=true` with close releasing the lock, host-tree death `OUTCOME_UNKNOWN` exit 1 with row `unknown`/fresh-host reopen (`20261226T224241`, 29/29); post-save host-read death `20261226T224400` (18/18); 24-reader fairness `20261226T225300` (21/21; queued_max 24, exec_order 1..25, 612 pings). **t54 closed the remaining items:** host-only kill fast detection (0.078 s), reconnectable `--reaccept` host, daemon re-attach of the orphan host and lock re-acquire, host-orphan live 40/40 and CLI direct/daemon live 50/50 ([M2-RESIDUALS-LIVE](experiments/M2-RESIDUALS-LIVE.md)); close-in-finally/CLI are now live-tested. `SESSION_ERROR` over the daemon wire now carries the documented exit **1** (daemon response includes `exit_code`; the client stops defaulting to 2 — t48, tests in `test_acceptance_gaps_final.py`). |
| U-17 MCP server | **Done (live + offline) — G25 closed by t54 full sweep; caveat: DSH smoke is bundled client SDK** | `mcp_server.py` stateless JSON-RPC stdio; initialize/tools/list (24 tools); session tools; capability filter hides `kind != operation` and real transfer; refusal → `isError`; parameters are forwarded and change the checks reported (G23: `write_devices` `bits` feeds `readback`, `comments_apply` `remove` feeds count/readback; offline tests). **Forced two-step** for file-mutating tools (`TOKEN_TOOLS`: apply_xml, write_st, write_ladder, add_st_pou, add_ladder_pou, apply_model, comments_apply, save): no `token` → forced preview (`preview_required`, `token`, `run_id`, `run_dir`); apply needs `token` + `run_dir`; `token` + `run_dir` + `dry_run` = verify-only (`verify_only=true`, token unburned); `save` validates/consumes the token. Optional per-call `timeout` (0.01–3600 s) forwarded to the daemon; overflow/invalid → `INVALID_INPUT`. **Live MCP timeout** `20261226T171217` (17/17 checks, exit 0): `save` with `timeout=0.02` → `HOST_TIMEOUT` 124 / `outcome_unknown` / `session_state=unknown` / `call_id c-e2e5f6b335`; `ping` 6.4 ms and `sessions_list` 23.3 ms answered in flight; late completion 11.182 s → `recovered_after_timeout`, row stays `unknown`; `project_info` ok then row `open`; receipt `20261226T101226Z-4b7158` == token run_id, preview run `20261226T101225Z-4faa52`, copy sha == receipt after sha, source unchanged, clean stop ([data/MCP-TIMEOUT-live-results.json](experiments/data/MCP-TIMEOUT-live-results.json)). Simulator/device tools are single-step, policy-gated. **t53 G24 closed (live `20261226T225426`, 23/23):** the DSH-bundled `@modelcontextprotocol/client` (dependency of `@deepseek-ai/dsh-mcp-client`, run under DSH Electron Node) connected real MCP stdio to `python -m gxw3ctl mcp`: 24 tools; `ping`/`sessions_list`/`project_info`/`read_ladder`; `save` forced preview -> verify-only (token unburned) -> committed (cold reopen equal) -> replay `isError TOKEN_REPLAYED`; token strings redacted.  Mutating tools remain enabled while U-12b is still partial (G25; mitigated by live doctor 14/14 + read-only sweep + these live mutating paths; no "U-12b Done" claim); no COM by inspection. |
| U-18 docs/skills/migration/provenance (full) | **Done (docs) — with caveats** | [CAPABILITIES.md](CAPABILITIES.md) (generated by `tools/gen_capabilities.py`, `--check`), [UNSUPPORTED.md](UNSUPPORTED.md), [RECIPES.md](RECIPES.md), [RECOVERY.md](RECOVERY.md), [VERIFY.md](VERIFY.md), [provenance.md](provenance.md), [AGENTS.md](AGENTS.md), [SKILL.md](SKILL.md), [CHANGELOG.md](CHANGELOG.md); [MIGRATION.md](MIGRATION.md) has the enumerated call-site inventory (128 `.py` files, 92 gx-related, 69 files, 479 `Project.*` call sites across 21 of 68 public methods); provenance per item; `tools/check_docs.py` requires the doc set and fails on drift. **Not evidenced:** Thai/English reviewer sign-off (a U-18 acceptance item) and an independent (non-self) evidence review. |
| UI/runtime session test | **Done (live smoke, post-t24 evidence included)** | [SESSION-MCP-LIVE.md](experiments/SESSION-MCP-LIVE.md) (round 3, pre-t24) + [SESSION-TIMEOUT-LIVE.md](experiments/SESSION-TIMEOUT-LIVE.md) (round 4, pre-t24) + post-t24 contention `20261226T170305` (`data/DAEMON-CONTENTION-results.json`) + MCP timeout `20261226T171217` (`data/MCP-TIMEOUT-live-results.json`). Remaining open: timeout against a truly stuck host (visible-GUI coexistence closed t51, G1). |

### M3 frontier (conditional)

| Card | Status | Reason |
|---|---|---|
| U-19 two-stage FB/FUN + PRM-first | **Unblocked / partial (P1)** | E2 verified the staged **FB** path (declaration → caller with `allow_fb_call`, cold reopen, Simulator3) and that PRM-first is not needed; **E2b** (`20261226T155835`) verified the FUN path (`F_Add` FUNCALL, `D0=7`); **E2c** (`20261226T162800`, 6/6 committed, cold reopen equal, exact export readback) verified INT-wired FB pins (`fb_int_pins` D0=7), multi-instance (`fb_multi_instance` D0=30/D1=70), FUN BOOL input (`fun_bool_pin` D0=11/22 by X0), ST callers incl. same-import (`fun_st_caller` D0=7; `fun_st_caller_plain` D0=0 because it lacked MAIN scan registration), and the mnemonic-label failure (`sum`/`sel` → `0x1AA0`; renamed `vSum`/`vSel` works) ([E2c](experiments/E2c.md), 61 receipts). `Project.add_st_pou_with_caller` one-call helper landed (t4, `tests/test_u19_helper.py`). Core MAIN-scan registration landed (t15, `tests/test_program_scan.py`) and was **live re-verified** (t16, `20261226T171420`, 25/25 checks: scan `[ProgPou 0/1, ProgST 1/2]`, D0=7, `plc_state`/`stimulate` smoke). Validators reject mnemonic labels (`reserved_word`) and map `0x1AA0` → `GX_REBUILD_FAILED` (t8/t17/t36). `two_stage_fb` → `verified` L4. **Open:** `PRM_CPU_MISMATCH` is catalog/hint only — no test or experiment of an actual CPU mismatch; non-empty existing caller body; FUN beyond E2c (EN/ENO, non-primitive return, DINT/REAL pins); FB `VAR_IN_OUT`; global FB instances; other CPUs; positional/compact ST call forms; `validate_instructions` still refuses same-import FBCALL/FUNCALL lists by default. No M3 "DONE". |
| U-20 real-PLC bench + C4 activation | **Blocked** | No PLC/bench/operator; C4 hard-off (`REAL_PLC_DISABLED`). |

## Promoted capabilities (`verified`)

`gxw3ctl caps --check` is green.  Promoted entries (see
`registry/evidence/<id>.json`; each points at a copied receipt under
`docs/experiments/receipts/`):

| Capability | Level | Receipt |
|---|---|---|
| `project.save` | L4 | `experiments/receipts/E0-save-20261226T080011Z-a332bc.json` (op save, committed, cold reopen ok) |
| `ladder.authoring` | L4 | `experiments/receipts/E4a-write-ladder-20261226T152252.json` (op write_ladder, committed, cold reopen ok) |
| `device_comments.write` | L4 | `experiments/receipts/E4a-comments-20261226T152252.json` (op apply_comments, committed, cold reopen ok) |
| `import.xml` | L4 | `experiments/receipts/E1-apply-noprm-20261226T152252.json` (op apply_xml, committed, cold reopen ok) |
| `transaction.publish` | L4 | `experiments/receipts/M1-publish-20261226T152544.json` (op publish, committed, reverified copy) |
| `export.xml` | L2 | `experiments/receipts/E1-apply-noprm-20261226T152252.json` (export before/after + cold reopen export) |
| `ladder.fb_call` | L4 | `experiments/receipts/E2-call-prm-20261226T153824.json` (op apply_xml staged caller, import 0, rebuild 0, cold reopen ok; same-import failure in `E2-same-import-rejected-…json` / [E2](experiments/E2.md)) |
| `two_stage_fb` | L4 | `experiments/receipts/E2b-call-20261226T155835.json` (op apply_xml FUNCALL caller, import 0, rebuild 0, cold reopen ok, D0=7 in Simulator3; decl + same-import rejected in `E2b-decl-…json` / `E2b-same-import-rejected-…json` / [E2b](experiments/E2b.md)) |

Everything else stays `partial` / `unverified` / `blocked` / `planned`; the
README claims marker is generated from the registry summary and checked by
`python tools/check_docs.py`.  No capability was promoted by round-5 work: the
E2c receipts, session/MCP runs, contention run, MCP timeout run and U-12b sweep
are **run evidence**, not L4 capability evidence.

## Live acceptance receipts (copied)

| Flow | File |
|---|---|
| E0 save round-trip | `docs/experiments/receipts/E0-save-20261226T080011Z-a332bc.json` |
| E1 no-PRM apply / PRM-first apply / PRM import | `E1-apply-noprm-20261226T152252.json`, `E1-apply-prm-20261226T152252.json`, `E1-prm-import-20261226T082403Z-e6c1e3.json` |
| E4a write ladder / bad payload / comments / recover | `E4a-write-ladder-20261226T152252.json`, `E4a-bad-20261226T152252.json`, `E4a-comments-20261226T152252.json`, `recover-20261226T082448Z-1a3242.json` |
| M1 apply/publish/restore (+ rejected replay) | `M1-apply-20261226T152544.json`, `M1-publish-20261226T152544.json`, `M1-restore-20261226T152544.json`, `M1-replay-refused-20261226T152544.json` (this last one is the `TOKEN_REPLAYED` rejected record; the **preview record** is in `data/M1-acceptance-results.json`) |
| Simulator live flow | `SIM-sim_start-…json`, `SIM-write_devices-…json`, `SIM-plc_stop/run/reset-…json`, `SIM-download-…json`, `SIM-sim_stop-…json` (stamp `20261226T152858`) |
| E2 two-stage FB | `E2-same-import-rejected-20261226T153824.json`, `E2-decl-noprm-…json`, `E2-call-noprm-…json`, `E2-decl-prm-…json`, `E2-call-prm-…json`, `E2-sim_start/x0_1/x0_0/plc_run/sim_stop-noprm-…json`, `E2-prm-import-20261226T084028Z-3d6cce.json` |
| E5 simulator contract | `E5-A-sim_start/write_x0_1/write_x0_0/plc_run/plc_stop/sim_stop-20261226T153141.json` and `E5-B-…` incl. `E5-B-download-20261226T153141.json` |
| E2b two-stage FUN | `E2b-same-import-rejected-20261226T155835.json`, `E2b-decl-…json`, `E2b-call-…json`, `E2b-sim_start/plc_run/plc_stop/sim_stop-…json`; raw `tests/work/live_e2b/20261226T155835/results.json` |
| E2c U-19 live variants | `E2c-<run>-20261226T162800.json` (37 final) + `E2c-probe1-*-20261226T161856.json` (16) + `E2c-probe2-*-20261226T162352.json` (8); raw `data/E2c-results.json`; run `tests/work/live_u19/20261226T162800/` |
| U-12b doctor + sweep | `data/DOCTOR-live.json` (14 checks live) + `data/U12B-live-sweep-results.json` + `receipts/U12B-live-sweep-20261226T163928.json`; [U12B-LIVE.md](experiments/U12B-LIVE.md) |
| Session daemon + MCP live smoke | `MCP-save-20261226T154744.json` (first smoke, op save via MCP committed, cold reopen ok); `SESSION-mcp-save-20261226T155359.json` (second smoke: two-step preview → token → committed, token consumed, cold reopen ok); raw `data/SESSION-MCP-live-results.json` + run dir `tests/work/live_session/20261226T155359/results.json` |
| Session daemon live timeout + orphan restart (round 4, **pre-t24**) | `SESSION-timeout-save-20261226T160519.json` (late-committed save from the timeout run, cold reopen equal); raw `data/SESSION-TIMEOUT-live-results.json`, `data/SESSION-orphan-restart-results.json`; runs `tests/work/live_timeout/20261226T160519/results.json`, `tests/work/live_orphan/20261226T160609/results.json`; see [SESSION-TIMEOUT-LIVE.md](experiments/SESSION-TIMEOUT-LIVE.md) |
| Session post-fix contention (t28) | raw `data/DAEMON-CONTENTION-results.json` ← `tests/work/live_daemon_contention/20261226T170305/results.json`; writer receipts/preview in that run dir (`write_a`, `write_b`, `write_timeout`); pre-fix baseline `tests/work/live_daemon_contention/20261226T164350/results.json` (writer receipts `receipts/daemon-contention-write_*.json`) |
| MCP per-call timeout (t34) | raw `data/MCP-TIMEOUT-live-results.json` ← `tests/work/live_mcp_timeout/20261226T171217/results.json`; `receipt.json` + `preview_receipt.json` in that run dir; failed driver/cleanup runs `20261226T170013`/`T170157`/`T170948`/`T171029` are incident/baseline only |
| Program-POU MAIN-scan re-verify + `stimulate`/`plc_state` (t16) | raw `data/SCAN-VERIFY-live-results.json` ← `tests/work/live_scan_verify/20261226T171420/results.json`; receipts in its subdirs (`decl_apply`, `prog_st`, `sim_start`, `plc_run`, `stimulate`, `plc_stop`, `sim_stop`) |
| E0 per-flow logs (t45, G34) | raw `data/E0-LOGS-live-results.json` ← `tests/work/live_e0_logs/20261226T175038/results.json`; 8 non-empty per-flow `.log` files (1.3–5.0 KB); save receipt `receipts/E0-logs-save-20261226T175038.json` (committed, run `20261226T105055Z-18c1f7`) |
| SIM window-rect invariance (t45, G22) | raw `data/SIM-RECT-live-results.json` ← `tests/work/live_sim_rect/20261226T175434/results.json` (also `T175332`); receipts `receipts/SIMRECT-*-20261226T175434.json` (8: sim_start, write_devices, plc_stop, plc_run, plc_reset, plc_run2, download, sim_stop) |
| **M1-M2 closure t53** | 22:40-22:54 (`U15 224002`, `lifecycle 224241`, `postsave 224400`, `token 224606`, `fairness24 225300`, `G21 225042`, `MCP-DSH 225426`) | 1.130.0.1 / FX5U (+Simulator3 for G21) | sample copies (no real PLC) | **all ok** 26/26, 29/29, 18/18, 24/24, 21/21, 17/17, 23/23; see [M1M2-CLOSURE.md](experiments/M1M2-CLOSURE.md). | raw `data/U15-READER-live-results.json`, `data/SESSION-LIFECYCLE-live-results.json`, `data/POST-SAVE-DEATH-live-results.json`, `data/TOKEN-RETRY-live-results.json`, `data/FAIRNESS24-live-results.json`, `data/G21-FOREIGN-SIM-live-results.json`, `data/MCP-DSH-CLIENT-live-results.json`; receipts `receipts/U15-*`, `POSTSAVE-*`, `TOKEN-*`, `FAIRNESS24-*`, `G21-*`, `MCPDSH-*` (15 new, inventory 162) |
| Host kill mid-import / mid-save (t45, G3) | raw `data/KILL-HOST-live-results.json` ← `tests/work/live_kill_host/20261226T175809/results.json`; receipts `receipts/KILL-mid-import-20261226T175809.json` (run `20261226T105838Z-1e4edb`), `receipts/KILL-mid-save-20261226T175809.json` (run `20261226T105817Z-796764`); failed first attempt `tests/work/live_kill_host/20261226T175617/` (probe race on `host_exited_after_kill`) kept as an attempt, not evidence |
| **M2 residuals t54** | 23:42:03 host-only kill + orphan re-attach (`20261226T234203`, 40/40); 23:42:28 CLI direct/daemon modes (`20261226T234228`, 50/50); 23:45:36 live capability sweep (`20261226T234536`, 56/56 covered: 52 passed, 4 unsupported) | 1.130.0.1 / FX5U (+Simulator3 in sweep) | sample copies; isolated state for CLI | **all ok**; raw `data/HOST-ORPHAN-live-results.json`, `data/CLI-MODES-live-results.json`, `data/CAPABILITY-SWEEP-live-results.json`; 20 sweep receipts copied as `receipts/CAPSWEEP-*.json`; [M2-RESIDUALS-LIVE.md](experiments/M2-RESIDUALS-LIVE.md) |

Raw results: `docs/experiments/data/E0-results.json`,
`E1-E4a-results.json`, `E2-results.json`, `E2b-results.json`, `E2c-results.json`,
`E4b-results.json`, `E5-results.json`, `M1-acceptance-results.json`,
`SIM-live-results.json`, `SESSION-MCP-live-results.json`,
`SESSION-TIMEOUT-live-results.json`, `SESSION-orphan-restart-results.json`,
`U12B-live-sweep-results.json`, `DOCTOR-live.json`,
`DAEMON-CONTENTION-results.json`, `MCP-TIMEOUT-live-results.json`,
`SCAN-VERIFY-live-results.json`, `E0-LOGS-live-results.json`,
`SIM-RECT-live-results.json`, `KILL-HOST-live-results.json`,
`U15-READER-live-results.json`, `SESSION-LIFECYCLE-live-results.json`, `POST-SAVE-DEATH-live-results.json`, `TOKEN-RETRY-live-results.json`, `FAIRNESS24-live-results.json`, `G21-FOREIGN-SIM-live-results.json`, `MCP-DSH-CLIENT-live-results.json`.
E4b's schema dump is `tests/work/e4b_schema.json` (raw, not copied).

## Known gaps / honesty notes

1. **E2/E2b/E2c ran on 2026-12-26** (see the three experiment docs).  Scope
   limits: E2 covered the **FB** (`FBCALL`) path with BOOL pins and a fresh
   project; **E2b** covered one INT function (`F_Add`, ladder `FUNCALL` caller);
   **E2c** covered INT-wired FB pins, two FB instances, FUN BOOL input and ST
   callers (named arguments only).  Not covered: EN/ENO on functions,
   non-primitive returns, DINT/REAL pins, FB `VAR_IN_OUT`, global FB instances,
   other CPUs, non-empty existing caller bodies, positional/compact ST call
   forms, multiple ST programs/scan order beyond appending, ST local `VAR`
   labels.  E4b covered one `CmtNo` (6) and did not call GX `save` after the row
   edit; E5 covered a single CPU/build; the foreign pre-existing simulator
   live case is covered by t53 (G21 `20261226T225042`) and is no longer a
   residual; `DelFlag=1` is not a delete flag (delete the
   `COMMENT_DATA` row instead).  `PRM_CPU_MISMATCH` is catalog/hint only —
   **no actual CPU-mismatch experiment**.
2. **Simulator**: the M0 live flow (15:28:58, [SIM-M0-LIVE.md](experiments/SIM-M0-LIVE.md))
   and the E5 contract (15:31:41, [E5.md](experiments/E5.md),
   [SIMULATOR.md](SIMULATOR.md)) passed; `stimulate`/`plc_state` passed live in
   the scan re-verify run `20261226T171420`.  The earlier SIM live run recorded
   a few-px rect shift between steps (each click's own rect check passed); the
   t45 re-measurement (`20261226T175332`/`T175434`) recorded **0** rect changes
   over 26 boundary snapshots, 0 flag changes, creation sampler 68 samples /
   0 changes, layout-changer API hits 0 — the "window rect unchanged" criterion
   is measured (G22 closed).  Registry `sim.*`/`device.*` caps remain `partial`
   (simulator-boundary receipts lack L4 project cold reopen).  Real PLC is
   hard-off by design.  **G21 closed t53** (`20261226T225042`, 17/17): foreign pre-existing simulator refused (`SIMULATOR_FOREIGN` for `write_devices`, `READONLY_PROJECT` before host for `sim_start` on an attached copy), owner second `sim_start` `already=true`; raw host second start on 1.130 returned hr=1 **rc=0x1015** mapping to `GX_ALREADY_SIMULATING` (0x1026 is the older alias, both accepted/unit-tested); `tests/test_sim_already.py`.
3. **Visible-GUI coexistence (G1) and E0b/E0d decisions (G2) are closed (t51,
   live `20261226T214941`):** a visible GX Works3 GUI project A (`ui=0`,
   read-only) and a hidden-host copy B (`ui=2`, different file) coexist as
   separate host/GX processes (host 29020/26412, GX 13964/4616); B has no
   visible window, the foreground window and A's window rects/titles do not
   change, A stays usable (flags/POUs/export equal), neither instance attaches,
   and both files stay `3b6698f5…b262`.  Evidence
   [data/E0-VISIBLE-COEXIST-live-results.json](experiments/data/E0-VISIBLE-COEXIST-live-results.json)
   (20/20 checks; earlier attempts `T214707`/`T214832` failed only in harness
   cleanup checks, not product checks); decisions in
   `registry/decisions.json` + `gxw3ctl/policy.py`; `tests/test_e0_decisions.py`
   (7).  Limits: one run; A was opened by our own host with `ui=0`, not a human
   double-click; the default remains the hidden (`ui=2`) copy-first path.  The
   original hidden/hidden E0 run stays the baseline record.
4. **Kill host *mid-save* / *mid-import*** is now covered **live** (t45, run
   `20261226T175809`, G3): one attempt each, `OUTCOME_UNKNOWN` exit 1, receipt
   `outcome_unknown`, no auto-retry, host exited, GX child held the file lock
   until stopped, no orphan/lock left.  mid-save: sha unchanged at kill then
   `3b6698f5…` → `fc3f5211…` after +2 s because the child completed the save
   (outcome stays `outcome_unknown`), reopen `ok` / `diff_equal=true`;
   mid-import: sha unchanged, reopen `ok` / `diff_equal=true`.  Offline
   coverage stays in `tests/test_acceptance_gaps.py::HostDeathAndNoRetryTest`.
   **Closed in t44**: G29 (no `ERROR:` string from the tool layer — 27 modules
   + catalogs/envelopes/API/wire/MCP), G30 (CLI dispatch for `verify`,
   `recover`, `save-as`, `rename-object`, `delete-object`, `change-plc-type`,
   `monitor`; `setup` is not a CLI command), G31 (close-in-finally + CLI
   with/without daemon).  **Closed offline in t43**: G32 token retry until
   APPLIED.  The exit-code matrix, `read-ladder --flat`, comments abort,
   selftest, doctor, `comments diff` were already tested (t19–t37).  Remaining
   untested in this area: none of the audit gaps; see item 10 for the still-open
   list.
5. **Session daemon / MCP**: live smoke passed twice (15:47/15:53,
   [SESSION-MCP-LIVE.md](experiments/SESSION-MCP-LIVE.md)); round-4 timeout
   `20261226T160519` and orphan restart `20261226T160609` are **pre-t24**
   (old single-slot/open-on-late semantics) — kept as history.  **Post-t24:**
   per-call `inflight` map; timeout marks only its own call; queued calls that
   never ran go to `skipped_calls` (`timeout`/`closed`/`gone`); late completion
   of a timed-out running call records `recovered_after_timeout` and leaves the
   row `unknown` until a successful call; second write `open` → `PROJECT_LOCKED`
   (holder details); re-attach with `session open --extra SESSION_ID`; read-only
   open attaches; `close` sets `closed` and refuses queued calls
   `SESSION_ERROR` (`reason=session_closed`, `executed=False`).  Live proof:
   contention run `20261226T170305` (13/13 gates) and MCP timeout run
   `20261226T171217` (17/17 checks; `ping` 6.4 ms / `sessions_list` 23.3 ms in
   flight; late 11.182 s; row `unknown` at recovery then `open` after a
   successful call; apply receipt run_id == token run_id; preview run distinct;
   clean stop).  **t52 (M2) adds:** truly stuck host live `20261226T221612`
   (24/24 checks; real hidden host suspended with `NtSuspendProcess`; `info`
   timeout 0.5 s → `HOST_TIMEOUT` 124 / `outcome_unknown` / unknown state in
   0.639 s, `ping` 10/10 max 30.4 ms and `list` 2/2 answerable, late
   `recovered_after_timeout` `HostError`, old host + `GXW3.exe` child gone,
   close released the lock, fresh host pid 2932 reopened `info` ok) and FIFO
   fairness/3-writer live `20261226T221845` (21/21 checks; `save` 13.101 s +
   6 queued `info` in arrival/exec_order 1..7; three queued `save` calls in
   arrival/exec_order 8, 9, 10, durations 11.756 / 23.194 / 34.928 s, all
   committed with distinct receipts and cold reopen `ok/equal`; 580 pings all
   pong max 139.5 ms).  New: FIFO `_call_queue` so only the arrival-order head
   takes the global host lock (`exec_order` + `call_id` on success), a call that
   timed out while still `queued` no longer retires the healthy host, and
   `Host.abort()` kills the daemon's own host process before closing the
   buffered stream a stuck worker holds (a cross-thread stream close would
   block).  **t53:** daemon whitelist/lock-leak/host-tree-death live `20261226T224241` (29/29), post-save host-read death `20261226T224400` (18/18), 24-reader fairness `20261226T225300` (21/21; queued_max 24, exec_order 1..25, 612 pings).  **t54 closed:** host-only kill is detected by host-process liveness polling (`20261226T234203`: `OUTCOME_UNKNOWN` exit 1 in 0.078 s with a 20 s timeout; GX child reaped); the daemon's reconnectable `--reaccept` host is adopted by the next daemon (same host pid/session, state `open`, `host_project_id` restored, lock re-acquired, info works; inflight → `unknown`); close-in-finally / CLI with and without a daemon live `20261226T234228` 50/50.  Remaining limit: an orphan host from a connect-mode/older daemon or with a dead pid is reported only (endpoint cleaned); host token is stored in the same-user `daemon.json` (accident guard).  Review
   rounds R1–R6 (session/commit/authoring) were fixed in t38–t40 and verified
   in t41; the Low residual R1 race was fixed in t42.  t48: `SESSION_ERROR`
   over the daemon wire returns the documented exit 1 (response carries
   `exit_code`; client no longer defaults to 2).
6. **MCP two-step scope**: forced for project-file mutating tools only.
   Simulator/device tools (`sim_start`, `sim_stop`, `plc_*`, `write_devices`,
   `download`) have no project-file state to bind a preview token; they are
   policy-gated and write receipts but single-step.  `run_dir` in the MCP
   schema accepts the preview's `run_dir` path or its bare `run_id`.  `timeout`
   is 0.01–3600 s; overflow/invalid → `INVALID_INPUT`.  `project_open` does not
   forward `session_id` (second write open → `PROJECT_LOCKED`; close first or
   reuse the id).  t53 G24 closed: the DSH-bundled MCP client SDK (inside `app.asar`,
   under DSH Electron Node) connected to `python -m gxw3ctl mcp` live
   `20261226T225426` (23/23; 24 tools; read + save preview/verify-only/apply/replay);
   see [M1M2-CLOSURE.md](experiments/M1M2-CLOSURE.md).
7. **`receipt.target.mode = "copy"` is a workflow label**: the caller opens a
   work copy; `publish --apply` is the only step intended to touch the
   original.  The tool records `copy` and keeps backups, but it cannot prove
   the path is not the original.
8. **Evidence is receipt-bound, not tamper-proof** (same Windows account); all
   8 evidence files use a `self-review` reviewer string.  No independent review
   of evidence exists.
9. **`project.info()`** was added for the session/MCP; the CLI `info` command
   still opens read-only and returns its own shape.  `doctor --offline` is now
   a true no-host path (15 checks; t21, `tests/test_doctor.py`); the live doctor
   (t2) is 14/14 with the host.  Mutating MCP tools are enabled while U-12b is
   still `partial` (audit G25): the live doctor 14/14 + 13-probe read-only sweep
   justify the U-12b live condition, but they do not sweep every capability.
10. **Audit gaps after the final re-audit and the round-6 delta** (audit
    snapshots: [ACCEPTANCE-AUDIT-ROUND5.md](experiments/ACCEPTANCE-AUDIT-ROUND5.md),
    [ACCEPTANCE-AUDIT-FINAL.md](experiments/ACCEPTANCE-AUDIT-FINAL.md), and the
    t47 delta addendum
    [ACCEPTANCE-AUDIT-FINAL-ADDENDUM.md](experiments/ACCEPTANCE-AUDIT-FINAL-ADDENDUM.md);
    closed items are noted there in history only, and the addendum's NF5–NF7 are
    folded into these docs):
    - **Closed:** D1 (preview record overwritten), D2 (`doctor --offline`
      hidden host), D3 (dead assertion); G4 (offline host-death lock/orphan),
      G5, G6 (no_change no save), G7 (idempotent re-apply semantics tested),
      G8 (receipt write failure), G9 (locked project), G10
      (`--allow-gui-fallback` guard + flag plumbing; no new GUI path), G11
      (SLMP/`set_run_status`), G12 (write_devices foreign/real), G13 (doctor
      tests), G14 (selftest offline test), G15 (run history), G16 (exit-code
      matrix incl. 255), G17 (parser command-set equality), G19 (`--flat`),
      G20 (comments abort), G23 (param override changes checks), G26 (U-18
      doc set; TH/EN reviewer sign-off still open), G28 (E2c integrated);
      **round-6 closures:** G3 (t45 live host kill mid-import/mid-save),
      G22 (t45 rect invariance: 0 rect changes, 26 snapshots, two runs),
      G29/G30/G31 (t44, `tests/test_acceptance_gaps_final.py`; 29 tests,
      +1 t48 wire-exit-code test → 30),
      G32 (t43 token retry until APPLIED, offline), G33 ("Factors" sections
      added to E4a/E4b/E5, t46), G34 (t45 per-flow E0 logs: 8 non-empty flow
      logs; `*_host.log` stdout captures remain 0 bytes).  **t53 closures:**
      U-15 LabelData/LDDB, U-16 whitelist/lock/host-tree-death/post-save read,
      G21 foreign + already-start, G24 DSH-bundled MCP-client smoke, G32 live
      retry and the 24-reader fairness benchmark -- see
      [M1M2-CLOSURE.md](experiments/M1M2-CLOSURE.md).
    - **Resolved as documented deviation:** G18 — 54 vs 35 commands
      (`MIGRATION.md` "Command count"); listed once, here.
    - **Closed (t51):** G1 visible-GUI coexistence (E0d live `20261226T214941`,
      `data/E0-VISIBLE-COEXIST-live-results.json`) and G2 E0b/E0d decisions
      (`registry/decisions.json`, `gxw3ctl/policy.py`; `tests/test_e0_decisions.py`
      7).
    - **Closed (t52, U-16/M2):** truly stuck host live `20261226T221612`
      (`data/STUCK-HOST-live-results.json`, 24/24) + FIFO queue fairness /
      3-writer hammering live `20261226T221845`
      (`data/FAIRNESS-live-results.json`, 21/21; receipts
      `FAIRNESS-fifo-writer-…`, `FAIRNESS-writer0/1/2-…`).  The first attempts
      (`T221509`, `T221737`) found the `daemon.json` read race and a driver
      check bug; both fixed and kept only as attempts
      ([U16-STUCK-FAIRNESS.md](experiments/U16-STUCK-FAIRNESS.md)).
    - **Closed (t53, M1-M2):** U-15 LabelData/LDDB live
      (`20261226T224002`, 26/26; `data/U15-READER-live-results.json`); U-16
      whitelist/lock-leak/host-tree-death (`20261226T224241`, 29/29), post-save
      host-read death (`20261226T224400`, 18/18) and 24-reader fairness
      (`20261226T225300`, 21/21); G32 retry-to-APPLIED live
      (`20261226T224606`, 24/24); G21 foreign simulator + already-start
      (`20261226T225042`, 17/17; 1.130 returned 0x1015, 0x1026 alias unit-tested);
      G24 DSH-bundled MCP-client smoke (`20261226T225426`, 23/23).
      Other live-unverified items in the P0c notes are covered by t53.
    - **Still open:** G26 TH/EN reviewer sign-off + independent evidence review
      (human; cannot be produced by an agent); G27 `PRM_CPU_MISMATCH`
      experiment + non-empty existing caller body (M3 frontier); M3 limits
      (FUN EN/ENO, non-primitive returns, DINT/REAL pins, FB `VAR_IN_OUT`,
      global FB instances, other CPUs, positional/compact ST call forms;
      same-import ladder FBCALL/FUNCALL refused by default).
      **Closed t54:** G25 condition (live capability sweep covers all 56
      registry capabilities; mutating MCP apply route live-proven t53);
      U-12b live sweep breadth; orphan host re-attach; host-only kill timing
      nuance; CLI with/without daemon live.  **Live unsupported findings
      (documented, not promoted):** `object.rename` (RenameObject rc 0 then
      ExportProjectXml 0x1901), `object.delete` (0x1902 on an imported FB),
      `object.comments_read` (GetLabelDeviceComment 0x1001/0x5202),
      `monitor.all_pou` (MonitorAll/MonitorPOU 0x1a03) — see
      [M2-RESIDUALS-LIVE](experiments/M2-RESIDUALS-LIVE.md) and
      [UNSUPPORTED.md](UNSUPPORTED.md).
      G35 is **resolved for the supported workflow (P0d)**: `remote --sim`
      routes through a live session-daemon session that owns the simulator
      (`run`/`reset` auto-start an owned simulator; `stop` needs one already
      owned; live `20261226T211126`).  Without a matching daemon session the
      one-shot CLI still owns no simulator and refuses before any click.
      **G36 resolved (live `20261226T213835`):** the P0d post-RESET read failure
      (`rc=0x01808201 hr=0x00000001`) is a brief Open Interface link drop
      (~0.5–1.5 s, `is_online` false→true) while the simulator restarts; the
      link returns by itself.  `plc_reset` now waits for `is_online`, and
      `read_devices` retries only on that code (bounded, 5 s); a daemon session
      treats a raw `GxError` from a read-only method as a mapped host error
      (`GX_LINK_DOWN`) instead of `OUTCOME_UNKNOWN` and keeps the host/session
      state.  Live: two `remote reset --sim` clicks, each followed by an
      immediate `plc_state` through the same session (`mode:"stop"`,
      `consistent:true`), session stays `open`, host pid unchanged.  Mutating
      methods still yield `OUTCOME_UNKNOWN` on a raw `GxError`.
      Live-unverified after the review fixes: **now covered by t53** --
      whitelist / lock-leak (attach read-only) / host-tree death, post-save
      host-read death, stuck-host timeout/retirement, FIFO fairness + 24-reader
      benchmark, and the daemon socket/timeout paths; see
      [M1M2-CLOSURE.md](experiments/M1M2-CLOSURE.md) and known gaps item 5.
      G25, U-12b breadth and orphan re-attach were closed by t54; **G26** (human TH/EN sign-off + independent evidence review) remains open (item 10).
11. **Test count (authoritative source)**: the count printed by the latest green
    `offline-ci` run on `windows-latest` is the current count; quote it with its date and commit/run.
    `& '.venv\Scripts\python.exe' -m unittest discover -s tests -t .`
    -> **Ran 739 tests, `OK`** on Windows 11, measured 2026-12-27 (0.3.1 trust/docs
    patch; local run: 11 skipped because the sample archive exists on this machine).
    The README `<!-- test-count: 739 -->` marker is checked against unittest discovery
    by `tools/check_docs.py`, so this count cannot drift unnoticed. CI now runs the
    suite on Windows and Ubuntu with Python 3.12 and 3.13 (matrix added in 0.3.1).
    History: the t54 commit's CI failed on `ubuntu-latest` at
    `test_adopted_host_death_is_detected` (`os.kill(pid, 0)` reports an unreaped
    zombie as alive); fixed by treating a `/proc/<pid>/stat` state of Z/X as not
    running, with session `_pid_alive` sharing the same check. The t53 commit CI
    [51972443374](https://github.com/DeLaViaTH/ladderwright-gxworks3/actions/runs/51972443374)
    on `275f23d` was green on both runners; the t52 run
    [51967676926](https://github.com/DeLaViaTH/ladderwright-gxworks3/actions/runs/51967676926)
    on `f138ae2` was green on both `windows-latest` and `ubuntu-latest`. Live drivers
    lazy-import Win32; exact per-runner skipped counts were not extracted from CI logs.

    | Snapshot | Tests | Note |
    |---|---|---|
    | after 0.3.1 trust/docs patch (2026-12-27) | **739** (11 skipped locally) | current -- +8 `test_trust_docs_p0.py`: remote argv order, evidence commit binding, docs test-count guard, shallow-clone handling |
    | after POSIX zombie-liveness fix (2026-12-26) | 730 (11 skipped locally) | historical -- +2: `test_host_liveness.py` `/proc/<pid>/stat` zombie parsing + mocked POSIX liveness |
    | after M2 residuals (t54) | 728 (11 skipped locally) | historical -- +5: `tests/test_m2_residuals.py` (4: verify temp report path, app-error catalog, sweep cap coverage contract ×2) + `test_host_hardening.py` reaccept disconnect guard (1) |
    | after M1-M2 closure (t53) | 711 (11 skipped locally) | historical -- +6: `test_preview_token_order.py` +3 (timestamp-stable payloads, write_ladder token, preview artifact), `test_sim_already.py` (2), `test_m1_m2.py` +1 (reader LabelData mapping) |
    | after U-16 stuck-host + FIFO fairness (t52) | 705 (11 skipped locally) | historical -- +12: `test_session_fair_queue.py` (6), `test_host_abort.py` (2), `test_daemon_fairness_tool.py` (4) |
    | after M0 closure (t51) | **693** (11 skipped locally; green CI 51964353413 both runners) | +7 `test_e0_decisions.py` |
    | after G36 fix | **686** (11 skipped locally; 12 Windows CI / 28 ubuntu) | +6 `test_g36_reset_reconnect.py` |
    | after platform guards | **680** (11 skipped locally; 28 on ubuntu) | +5: `test_platform_guards.py` (2), host pin guard (2), split Windows-only drive-letter `run_dir` test (1) |
    | after remote routing fix (P0d) | 675 (11 skipped locally) | +5 `test_remote_session_route.py` |
    | after host hardening (P0b) | 670 (12 skipped) | +7 `test_host_hardening.py` |
    | after the review regression tests (P0a) | 663 (12 skipped) | +41 review regression tests (`test_review_fixes_a/b/c.py`) |
    | pre-publication review time | 622 | before those 41 tests |
    | t29 final audit | 576 | historical audit snapshot |
    | round-5 audit | 217 | historical |
    | round-4 | 128 | historical |

    A non-Windows run is not a supported platform (live GX use stays Windows-only), but the offline
    suite now runs on `ubuntu-latest` in the `offline-ci` workflow as a skip-guard check:
    `gxw3ctl.simui` imports without Win32 (its default backend refuses with `GUI_TARGET_MISMATCH`;
    tests install a fake backend), the Windows-only doctor tests and the drive-letter `run_dir` test
    are skipped with `@unittest.skipUnless(os.name == "nt", ...)`, and the rest passes (the G36 run had
    686 tests, 28 skipped on ubuntu; the t51 `test_e0_decisions.py` tests are platform-neutral). An
    earlier external Linux run (663 tests, 27 skipped, 1 failure, 7 errors) was the trigger for these guards.
12. **Post-review verification (P0c, 2026-12-26) and host hardening (P0b).** The 11 confirmed review fixes
    have offline regression tests; a post-fix live re-run ([P0c](experiments/P0c.md), stamps
    `20261226T200824` / `20261226T201055`, GX Works3 1.130.0.1 / FX5U, hidden host, GX Simulator3 for the
    second segment) now covers the paths whose live behaviour changed: `import_xml` defaults commit only
    after save + cold reopen (committed, 11 checks, `FB_PostFix` present after a fresh reopen), the
    `rebuild` action commits only after save + cold reopen (8 checks), a reused run dir is refused
    `RECEIPT_IMMUTABLE` before mutation with the file unchanged, and the owned simulator STOP click still
    writes a committed receipt with `gui_actions`.  `status().mode` mapping is live-observed with the
    simulator; the `run_status` mapping is **not** observable live (FX5U `GetPlcRunStatus` returns
    `0x2C039001`, `run_status` stays null — offline fake-host mapping test only).  Now live-verified (t53): daemon whitelist / lock-leak / host-tree death,
    post-save host-read death and 24-reader fairness; see
    [M1M2-CLOSURE.md](experiments/M1M2-CLOSURE.md).  **G35 fixed
    (P0d, live `20261226T211126`):** `remote --sim` routes through a live session-daemon session that
    owns the simulator (`data.via="session"`, `session_id`), the daemon `call` response reports the
    committed receipt path, and `start_daemon` strips the wrapper's per-launch
    `GXW3HOST_PORT`/`GXW3HOST_TOKEN` so the daemon owns its host (verified live with a poisoned env).
    Live on FX5U/Simulator3: `remote run` auto-started an owned simulator and committed `gui_actions`
    (RUN hwnd 8719580; `plc_state` mode run), `remote stop` committed (STOP hwnd 15404752; mode stop),
    `remote reset` committed (RESET hwnd 12980106) but the immediate `plc_state` read failed
    `rc=0x01808201 hr=0x00000001` (observation **G36**, resolved below).  Cleanup left no daemon/lock/process;
    copy + sample sha unchanged.  Offline `tests/test_remote_session_route.py` (5) covers routed
    run/stop/reset receipts, stop-never-starts, foreign refusal through the daemon, and the env strip.
    Without a matching daemon session the direct one-shot CLI still refuses an unowned simulator
    (G35 residual).  Docs (RECIPES/COMMANDS/MIGRATION/UNSUPPORTED/README/SKILL) updated; see
    [P0d](experiments/P0d.md).
    **G36 fixed (live `20261226T213835`):** probe `tools/live_g36_probe.py` (`20261226T213349`) showed a
    RESET click drops the Open Interface link for ~0.5–1.5 s (`is_online` false; `ReadDeviceRandom`
    rc `0x01808201`); the link returns by itself (no `online_open`; `online_close`/`logon` compiled
    out).  `plc_reset` waits for `is_online` after the click (committed receipt unchanged; a warning if
    the link never returns), `read_devices` retries only `0x01808201` up to 5 s, `GX_LINK_DOWN` is in
    the error catalog, and a daemon session maps a raw `GxError` from a read-only method
    (`READ_ONLY_METHODS`) to a structured error instead of `OUTCOME_UNKNOWN` (host/session kept;
    mutating methods unchanged).  Live `tools/live_g36_verify.py`: routed `remote run` → `plc_state`
    run; two `remote reset` clicks (RESET hwnd 17305086, window 17564608, pid 20636) each followed by
    an immediate `plc_state` through session `s-9eac57e5901f` → `{sd203:2, sm403:0, sd0:0,
    mode:"stop", consistent:true}`, `is_online` true; session stays `open`, daemon host pid 25640
    unchanged, receipts `warnings: []`; cleanup `sim_stop`/close/stop, `daemon_after: null`,
    `locks_after: []`, copy/sample sha unchanged.  Offline `tests/test_g36_reset_reconnect.py` (6).
    See [G36](experiments/G36.md).
    **Host hardening (P0b):** the default `host/Gxw3Host.cs` build compiles out the real-PLC-only operations
    (`online_close`, `logon`, `set_status_mode`, `set_run_status`, `upload_project`, `slmp`, `slmp_open`,
    `slmp_close`, returning `REAL_PLC_DISABLED`), and a listening host (`gx3ctl.ps1`) requires the per-launch
    `{"op":"hello","token":...}` line (`GXW3HOST_TOKEN`). Rebuilt `bin/Gxw3Host.exe` and re-pinned
    `registry/host.json`; local host smoke: no-hello rejected (exit 3), hello accepted, 8 C4-only ops returned
    `REAL_PLC_DISABLED`, `shutdown` exit 0. **Still not a security boundary:** `online_open`, `download` and
    `upload` stay callable for the simulator path; the token is an accident guard (same-user code can read the
    launch args/env, launch its own host or call COM directly). Do not run on a machine connected to a real PLC.
    **Platform guards (2026-12-26, offline):** `gxw3ctl/simui.py` only binds Win32 (`ctypes.WinDLL` /
    `WINFUNCTYPE` / `wintypes`) when `os.name == "nt"`; on any other platform the module imports and the
    default backend refuses with `GUI_TARGET_MISMATCH` instead of an import-time `AttributeError`, so
    `api`/`__main__`/`doctor`/`tests/helpers.py` import everywhere and fake backends still work. The
    `offline-ci` workflow now runs the offline suite on `ubuntu-latest` in addition to `windows-latest`
    (both green on `640b7e1`, run `51960845913`: Windows 680 tests / 12 skipped, Ubuntu 680 / 28 skipped);
    Windows-only tests carry `@unittest.skipUnless(os.name == "nt", ...)` (doctor local checks, and the
    MCP drive-letter `run_dir` pass-through, which is absolute only on Windows). `tests/test_platform_guards.py`
    (2) emulates a missing Win32 `ctypes` in a child interpreter. **Host pin guard:** `tests/test_host_hardening.py`
    now checks the committed `bin/Gxw3Host.exe` sha256 against `registry/host.json` (`gxw3.hostpin/1`,
    protocol 1, path `bin/Gxw3Host.exe`) and that `install.ps1` still builds that binary from
    `host/Gxw3Host.cs`; a rebuilt host without `gxw3ctl doctor --pin-host` fails that offline test (it ran
    green on both CI runners). No live GX run was needed or done for these changes; no capability status
    changed.
