# Acceptance re-audit — final (round-5/6 tree)

- **Audit date:** 2026-12-26 (checks run ~17:40–18:10 +07; tree snapshot pinned by hashes below)
- **Auditor:** acceptance-auditor — a separate **AI agent** role in team gxw3-upgrade-round4 (not an external human audit); task **t29** (final re-audit after t6 docs integration)
- **Engine / version:** gxw3ctl **0.2.0** (Python 3.13.7); live evidence recorded against GX Works3 **1.130.0.1**, OpenIF 35, FX5U, hidden host; proposal **v2.1** (§5.2 cards, §6.1–6.2, Appendix E) and `UPGRADE-BACKLOG.md`
- **Scope:** final read-only acceptance re-audit of `D:\work\gxw3-control` + `D:\work\research\gxw3-upgrade\UPGRADE-BACKLOG.md`: re-check of the round-5 audit snapshot (`docs/experiments/ACCEPTANCE-AUDIT-ROUND5.md`: G1–G34, 17 over-claim rows, D1–D3), the review findings (t12 F1–F7; t31 R1–R7), and the round-5/6 live evidence (t1/E2c, t2 doctor+sweep, t14 baseline, t28 contention, t16 scan re-verify, t27/t34 MCP timeout, t20 D1, t15/t17/t19, t24/t38/t42 session, t25/t40 authoring, t26 MCP, t18 U-18 docs, t6 docs integration).
- **Read-only:** **no code or docs were changed by this task other than creating this one file.** Throwaway scripts were under `%TEMP%` only. No live GX Works3/SIM automation was started by me (I ran only offline checks; `doctor --offline` was run and verified to spawn no host). Repo file mtimes after 17:40 were empty (no repo mutation during the audit).
- **Freshness:** historical snapshot. Findings are as of the time above; the authoritative current status remains `docs/STATUS.md`, and current test counts are in `docs/STATUS.md` §11 (663 tests / 12 skipped on Windows as of 2026-12-26, after the review regression tests). `ACCEPTANCE-AUDIT-ROUND5.md` is historical (217 tests / 116 receipts at that time); numbers in this audit are **576 tests / 119 receipts** (below).

## 0. Audited tree snapshot (sha256 of core modules)

| File | sha256 (full) |
|---|---|
| `gxw3ctl/session.py` | `B96C4C2BA4DD16DE9B6DCAD250F325DB297D40D4F2DC5D6BB017344670E9D2DD` |
| `gxw3ctl/commit.py` | `0D1D859AD232523478218C251D8E15021D0902AA9B260462DD73CBCDC7518885` |
| `gxw3ctl/authoring.py` | `CD7F1A77D71D799E42551BD0D3670BFA011B187C4AE4D2F00C1729B964CD25D9` |
| `gxw3ctl/api.py` | `224809D5596CC4B4DDA6CDA707D946D03AACA611B4855E1D98620955B2484EE6` |
| `gxw3ctl/mcp_server.py` | `5C76BC94597DB0FCFC632A7E3D59F8C9133EC1E6E5DF87A7DB903F8A5F5D48A1` |
| `gxw3ctl/__main__.py` | `ED42517CD46B05ACEAA8AF5DD92578BE536DB774E4B9A97844F1C568C74F8205` |
| `gxw3ctl/doctor.py` | `6CB011B022331B22B347B6A0810195DF1799FE455EAA433C487715A1890A3F8C` |
| `gxw3ctl/validators.py` | `A3D34C37AA9D1BEE260CE604F4AE9D7A52DD9FC502F11214BC5B470F465AAC4C` |

(No `.git` in the repo — the hashes pin the tree.)

## 1. Checks executed (all offline; exact outputs)

| Check | Command | Result |
|---|---|---|
| Full offline suite | `& '.venv\Scripts\python.exe' -m unittest discover -s tests -t .` | `Ran 576 tests in 58.751s` / `OK` (log `%TEMP%\final_audit_unittest.log`) |
| Offline CI (script) | `powershell -NoProfile -ExecutionPolicy Bypass -File tools\offline_ci.ps1` | `offline CI: OK`, exit 0: unit tests `Ran 576 tests in 61.769s` / `OK`; check_docs `{'ok': True, 'problems': []}`; caps --check `{"ok":true,"data":{"problems":[],"summary":{"total":56,"by_status":{"verified":8,"partial":26,"unverified":20,"blocked":2,"planned":0},"by_kind":{"operation":42,"probe":14}}}}`; evidence sweep `{"ok": true, "seed": 2017340408, "same_order_identical": true, "leak_free": true, "state_dir_listing_changed": false}` (12 probes, run `20261226T104228Z-f20a98`) |
| Receipts | throwaway script: `receipts.validate_receipt` over `docs/experiments/receipts/*.json` | **119** files, **0 invalid** (prefix counts: E0 1, E1 3, E2 11, E2b 7, E2c 61, E4a 3, E5 15, M1 4, MCP 1, SESSION 2, SIM 7, U12B 1, daemon 2, recover 1) |
| Selftest | `& '.venv\Scripts\python.exe' -m gxw3ctl selftest` | `ok True`, operations 42, all 56, registry_problems [], ids_unique True, op_checks_non_empty True |
| Doctor offline (D2 re-check) | `& '.venv\Scripts\python.exe' -m gxw3ctl doctor --offline --json` with process list before/after | `ok True`, total 15, failed 0, warnings 0; `host_spawn`/`openif_version`/`host_bits` = `skipped (offline mode)`; `registry_check` = `registry and evidence: ok`; **no Gxw3Host/GXW3/GXW3Simulator process before or after** |
| Generated docs | `& '.venv\Scripts\python.exe' tools\gen_capabilities.py --check` | `{'ok': True, 'problems': []}`, exit 0 |
| Command surface | `gxw3ctl.__main__.command_names()` | 54 commands, 54 unique; check_docs matches COMMANDS.md exactly (CommandParityTest) |
| Call-site inventory | independent recount over `D:\work\gxworks-work` (read-only) | 128 `.py` files, 92 gx-related, 69 files calling a public `Project` method, 479 call sites, 21 distinct methods — matches `docs/MIGRATION.md:82-89` exactly |
| Registry | `registry/capabilities.json` + `registry/evidence/*.json` | 56 caps: 8 verified / 26 partial / 20 unverified / 2 blocked; 8 evidence files, every `reviewer` is `self-review…` |
| Audit read-only proof | repo files modified after 17:40 | none |

## 2. Round-5 audit GAP list (G1–G34) — final disposition

| Gap | Disposition | Evidence / what remains |
|---|---|---|
| **G1** E0 visible-GUI coexistence | **OPEN** | `data/E0-results.json:211` "not exercised in this run"; `E0.md:43`; VERIFY §1.2; STATUS Known gaps 3 |
| **G2** E0b/E0d decisions in registry/policy | **OPEN** | no coexist/visible entries in `registry/capabilities.json` or `policy.py`; STATUS Known gaps 3 |
| **G3** live kill host mid-import/mid-save | **OPEN** | VERIFY §1.2; E0 killed only after a raw save (`E0.md:28`); offline host-death tests exist |
| **G4** offline host-death lock/orphan | **CLOSED** | `tests/test_acceptance_gaps.py:294` `test_host_death_in_session_releases_lock_and_leaves_no_orphan` (lock owned, removed on close, `cleanup_stale_locks() == []`) |
| **G5** no auto-retry after outcome_unknown (host/commit level) | **CLOSED** | `test_acceptance_gaps.py:232` (import host death: one attempt, no retry, exit 1) + `:264` (save timeout: one attempt, exit 124) |
| **G6** no_change → no save | **CLOSED** | `test_acceptance_gaps.py:166` (outcome `no_op`, no import/rebuild/save, sha unchanged, no token) |
| **G7** idempotent re-apply | **CLOSED — by documented semantics** | `test_acceptance_gaps.py:201` (fresh-token re-apply → `NO_OP_IMPORT` exit 3, no second save, file unchanged); `STATUS.md:72`, `CHANGELOG.md:105-110` document it is not a second commit (literal "apply twice diff empty" resolved as this design) |
| **G8** receipt write failure → envelope + exit 1 + `mutation_completed` | **CLOSED** | `test_acceptance_gaps.py:335` + `:373` + `:396` (write failure after commit, unwritable run dir, CLI envelope exit 1) |
| **G9** locked original / locked path | **CLOSED** | `test_acceptance_gaps.py:429` (`PROJECT_LOCKED_BY_USER` before host) + `:446` (live lock holder → `PROJECT_LOCKED`, holder lock not overwritten) |
| **G10** `--allow-gui-fallback` | **CLOSED as guard+plumbing** | `tests/test_gui_fallback_cli.py` (5 tests: parser opt-in, help, only `_gx` constructs GxWorks3, flag reaches `GxWorks3`, refused without / allowed with); `GuiFallbackOptInTest` (`test_acceptance_gaps.py:481`); **no new GUI/UIA path exists** (documented `STATUS.md:54`, `UNSUPPORTED.md`) |
| **G11** SLMP / `set_run_status` → `REAL_PLC_DISABLED` | **CLOSED** | `test_acceptance_gaps.py:576` (every `policy.C4_OPS` incl. slmp_remote/read/write, set_run_status, upload_project, logon) + `:594` (`project.*` refused before host call) + `:618` (`remote --slmp` before click) |
| **G12** `write_devices` foreign/real/unknown | **CLOSED** | `test_acceptance_gaps.py:640` (foreign → SIMULATOR_FOREIGN; real-only → REAL_PLC_DISABLED; Z0 → DEVICE_NOT_ALLOWED; no write sent) |
| **G13** doctor bad-env + tests + true offline | **CLOSED** | `tests/test_doctor.py` (15 tests): `:127` offline 15 checks + host spies 0; `:153` D2 regression (`check_openif=True` default); `:204` missing exe exit 1; `:224` non-ASCII path exit 1; `:244`/`:257`/`:273`/`:290`; online path `:360+`; my own run confirms 0 host processes |
| **G14** selftest unit test | **CLOSED** | `test_acceptance_gaps.py:950` (offline selftest, no host constructed, 1 JSON envelope, registry_problems [], ops ≥40, ids unique) + `:984` (failure exit 1) |
| **G15** run history (`VERIFY.md`) | **CLOSED** | `docs/VERIFY.md` exists with 119-receipt inventory, live-run table, baseline/incident §1.1, open items §1.2, evidence table §2; required by check_docs |
| **G16** exit-code matrix incl. 255 | **CLOSED** | `test_acceptance_gaps.py:689` `ExitCodeMatrixTest` (constants 0/1/2/3/124/255; every internal code; GX catalog never 124/255; CLI returns 255 only for `HOST_UNAVAILABLE`) |
| **G17** parser command-set equality | **CLOSED** | `test_acceptance_gaps.py:796` `CommandParityTest` (documented set == `command_names()`, no dup/missing/extra, mutation/invention detected) |
| **G18** 54 vs 35 commands | **RESOLVED as documented deviation** | `docs/MIGRATION.md:153-164` "Command count (M0 deviation, documented)"; `CHANGELOG.md:189-190`; 35 originals kept. Residual doc nit: STATUS item 10 lists G18 in both closed (L236) and still-open (L248) — see NF3 |
| **G19** `read-ladder --flat` | **CLOSED** | `test_acceptance_gaps.py:824` `ReadLadderFlatTest` (`--flat` data shape + one content per stderr line, default structured) |
| **G20** comments abort (count < expected / entry lost) | **CLOSED** | `test_acceptance_gaps.py:887` (`verify_comments` flags lost entry + shortfall) + `:911` (apply aborts exit 3, no save, receipt rejected with `comments_no_entry_lost`/`comments_count`) |
| **G21** `stimulate`/`plc_state` + foreign sim + `already_simulating` | **PARTIAL** | Helpers landed (`tests/test_sim_helpers.py` 25 tests; `api.py` `stimulate`/`plc_state`) and live smoke in t16 (`data/SCAN-VERIFY-live-results.json`: stimulate readback, plc_state run/stop consistent); **still open:** foreign pre-existing simulator live and host `0x1026` `already_simulating` (only wrapper `already_simulating:true` in `E5-*-sim_start_again` receipts; admitted `STATUS.md:79`, `UNSUPPORTED.md:75`, `E5.md:80-82`) |
| **G22** window-rect invariance | **OPEN** | SIM rect moved a few px between steps (`SIM-live-results.json`, `SIM-M0-LIVE.md:43`); not re-run; admitted `STATUS.md:164-166` |
| **G23** MCP param override changes ≥1 check | **CLOSED** | `tests/test_mcp_timeout.py:402` `ParamOverrideChecksTest` (`write_devices` bits → readback want/got; `comments_apply` remove → comment checks; real MCP handler+daemon) |
| **G24** DSH MCP-client smoke | **OPEN** | live smoke used a direct JSON-RPC child; admitted `STATUS.md:82,210-211`, VERIFY §1.2 |
| **G25** mutating MCP tools while U-12b partial | **OPEN (mitigated, disclosed)** | `STATUS.md:82,222-224`: mitigated by live doctor 14/14 + read-only sweep; no "U-12b Done" claim |
| **G26** U-18 deliverables | **CLOSED (docs) / TH-EN sign-off OPEN** | `CAPABILITIES.md` (generated; `gen_capabilities --check` ok), `UNSUPPORTED.md`, `RECIPES.md`, `RECOVERY.md`, `VERIFY.md`, `provenance.md`, `AGENTS.md`, `SKILL.md`, `CHANGELOG.md` all exist and are required by check_docs; inventory verified by recount. **Open:** Thai/English reviewer sign-off, independent (non-self) evidence review (`STATUS.md:83,216-218`) |
| **G27** `PRM_CPU_MISMATCH` experiment / non-empty caller body | **OPEN** | `errors.py:233` catalog only (`GX_PRM_CPU_MISMATCH`, `0xA00E`; `errors.py:335`), no test references `PRM_CPU_MISMATCH`; no experiment; non-empty caller body still untested (`E2c.md:206-220`, `STATUS.md:90`) |
| **G28** E2c integrated | **CLOSED** | `E2c.md` (292 lines), `data/E2c-results.json` (6 cases, all decl/call or st/same-import `committed`), 61 `E2c-*` receipts valid; STATUS/VERIFY/backlog rows present |
| **G29** no `ERROR:` string from tool layer | **OPEN** | no such assertion in `tests/test_*.py` (grep); admitted `STATUS.md:53,179-180` |
| **G30** CLI dispatch tests (verify/recover/save-as/rename-object/delete-object/change-plc-type/monitor/setup) | **OPEN** | no `main([...])` dispatch tests for these (grep 0); admitted `STATUS.md:65`, VERIFY §1.2 |
| **G31** U-16 "close in finally" + CLI with/without daemon | **OPEN** | `finally` blocks exist in `session.py`; close behaviour tested at daemon level (`test_m1_m2.py:1135,1210,1260`), but no close-in-finally test and no explicit CLI daemon/no-daemon test found |
| **G32** retry until APPLIED (consumed ≠ applied) | **OPEN** | no test (grep `APPLIED` none in tests; D3's dead line replaced by token-record checks only); admitted `STATUS.md:180-181` |
| **G33** "factors" section absent in E4a/E4b/E5 | **OPEN** | headings: E0/E1/E2b have Factors; `E4a.md`, `E4b.md`, `E5.md` have none (Questions/Steps/Result/Conclusion/Confidence/Decision) |
| **G34** per-flow raw logs for E0 | **OPEN (partial)** | `tests/work/live_e0/coexist_0.log`, `coexist_1.log`, `kill_host.log`, `own.log`, `reopen.log`, `save.log` all **0 bytes**; only `run.log` (236 B) and aggregated `results.json`; admitted `STATUS.md:246` |

**Summary: 19 closed / 2 partial / 12 open / 1 resolved as documented deviation.** Closed: G4–G17 (except G18), G19, G20, G23, G26, G28. Partial: G21 (helpers + live smoke closed; foreign-live / host `0x1026` open), G34 (log files exist but are 0 bytes). Open: G1, G2, G3, G22, G24, G25, G27, G29, G30, G31, G32, G33. Resolved deviation: G18.

## 3. Round-5 over-claims table (17 rows) — disposition

| # | Round-5 item | Current state |
|---|---|---|
| 1 | `STATUS.md:47` U-12a Done, doctor `--offline` exit 0 | **Corrected** — now `Done (offline; doctor tested)`, true no-host path reproduced (15 checks, host spies 0; `test_doctor.py`) |
| 2 | `STATUS.md:73` U-18 "full Done" | **Corrected** — "Done (docs) — with caveats"; TH/EN sign-off and independent review explicitly open (`STATUS.md:83`) |
| 3 | `STATUS.md:49` U-18 M0 part Done / changelog | **Closed** — `docs/CHANGELOG.md` now exists (263 lines) and is required by check_docs |
| 4 | `STATUS.md:69`, backlog:51 U-14 Done (live) | **Corrected** — now `Implemented + offline tests + live smoke`; helpers landed; remaining live gaps listed (G21 residual, G22) |
| 5 | backlog:35 U-04 Done | **Corrected** — backlog now `Partial` with the untested sub-items named |
| 6 | backlog:32-34 U-01/U-02/U-03 Done | **Softened by disclosure** — cards define "Done" as code+offline tests+listed live evidence (STATUS L42-44) and explicitly keep G3/G32/G29 open; acceptance items themselves remain open (see GAP list) |
| 7 | `STATUS.md:62` M1 live acceptance Passed | **Corrected** — "Passed (live) for the listed flow" + NO_OP_IMPORT idempotency note |
| 8 | `STATUS.md:111` copied "M1-preview" receipt | **Corrected** — renamed `receipts/M1-replay-refused-20261226T152544.json`; its content sha256 equals `tests/work/live_m1/20261226T152544/run_tx/preview_receipt.json` (rejected, `TOKEN_REPLAYED`, run `20261226T082609Z-6e7386`); preview record in `data/M1-acceptance-results.json` |
| 9 | `STATUS.md:25-26` milestone "met for listed flows" | **Corrected** — milestones now `partial` (M0/M1/M2); M3 conditional/blocked |
| 10 | backlog:13 "verified 7/56" | **Corrected** — 8/56 everywhere (registry, README marker, caps --check, STATUS, backlog) |
| 11 | "128 tests" | **Corrected** — 576 tests (measured twice this audit); older counts kept only as historical context |
| 12 | "46 live receipts" | **Corrected** — 119 receipts, all validate |
| 13 | "MCP timeout NOT exercised" | **Corrected** — offline (test_mcp_timeout) + live t34 `20261226T171217`; historical note in backlog |
| 14 | U-19 remaining stale | **Corrected** — E2c/E2b/helper/scan results reflected (`STATUS.md:90`); open items restated accurately |
| 15 | `SESSION-MCP-LIVE.md:138-145` stale Decision | **Corrected** — Decision marked historical/superseded; round-3/4/5/6 sections referenced |
| 16 | `SESSION-MCP-LIVE.md:169`, `SESSION-TIMEOUT-LIVE.md:110` "128 tests" | **Corrected** — contextualised as round-4 historical, final 576 tests |
| 17 | `test_m0_gate.py:3-4` stale docstring | **Corrected** — docstring now cites `test_m1_m2.py`; dead assertion replaced by token-record checks (`test_m0_gate.py:263-268`) |

## 4. Defects D1–D3 (round-5 audit) — all closed

| Defect | Status | Evidence |
|---|---|---|
| **D1** preview record overwritten by token apply/replay refusal | **CLOSED** (t20 + t39) | `commit.py:180` `apply_with_token = token is not None`; `write_preview` no-op for token calls (`:225-235`); token binding validated before run-dir artifacts (`:996-1015`); artifacts written only after clearance (`:1065-1076`); `_issue_preview_token` refuses token-bearing pipe (`:393-401`). Tests: `tests/test_preview_token_order.py` (18 tests incl. `:637` state mismatch keeps preview payload+export, `:659` different payload keeps payload.xml, `:683` replay keeps preview artifacts, `:456` token+dry_run verify-only, `:714` save refusal). The old receipt was renamed without content change (sha equal, §3 row 8) |
| **D2** `doctor --offline` spawned a hidden GX host | **CLOSED** (t21) | `doctor.py:126` signature; `:215-218` host probes only `if spawn_host and check_openif ...`; `:243-255` offline skip rows + `registry_check`; my run: 15 checks, 0 failed, no host process before/after; `test_doctor.py:127,153,165` (spies 0, D2 regression) |
| **D3** dead assertion `test_m0_gate.py:264` | **CLOSED** (t20) | `test_m0_gate.py:263-268` reads `token.json` (`consumed_at`/`applied_at` None; same expired token still reports `TOKEN_EXPIRED`); `:270` real non-burn test |

## 5. Review findings F1–F7 (t12) and R1–R7 (t31) — all closed

| Finding | Status | Evidence |
|---|---|---|
| **F1** instruction list stringified (corrupt body) | **CLOSED** (t25) | `authoring.instruction_rows` (`authoring.py:145-185`) used at all ladder entry points; `api.write_ladder` (`:1102+`); `tests/test_authoring_guards.py` (32 tests incl. `:115` bare string, `:128` read_ladder dict rows, `:248` helper refused before stage 1) |
| **F2** `write_ladder` bypassed FB/FUN block pre-check | **CLOSED** (t25) | `api.write_ladder` calls `authoring.instruction_rows` + instruction findings; `test_authoring_guards.py:352,364,374,382,387,400`; commit test zero host ops |
| **F3** shared inflight slot / misattributed timeouts | **CLOSED** (t24 + t38 + t42) | per-call `inflight` map keyed by call_id (`session.py` `_handle_call`, `phase` queued/running); `tests/test_m1_m2.py:938` (queued/running visible), `:989` (timeout marks only its call), `:1453` (second writer `PROJECT_LOCKED`); live t28 13/13 gates, warnings [] |
| **F4** late completion left state `open` | **CLOSED** (t24) | `session.py` leaves row `unknown` on timeout/OUTCOME_UNKNOWN and after late completion until a successful call; `test_m1_m2.py:989,1063,1314`; live t28 (`unknown_at_recovery=true` → open only after successful `info`) and t34 |
| **F5** `fb_call_label_undeclared` dead in authoring | **CLOSED** (t25) | `authoring.py:908-910` forwards `local_labels` (interface + globals + added); tests `test_authoring_guards.py:477,495,506,514,526,538`; rule text corrected t36 |
| **F6** MCP timeout overflow → `OverflowError` | **CLOSED** (t26) | `mcp_server.parse_timeout` (`mcp_server.py:92-105`); `tests/test_mcp_timeout.py:146` (huge ints → INVALID_INPUT), `:160`, `:172` (bounds 0.01/3600 inclusive), `:181` |
| **F7** test robustness / vacuous passes | **CLOSED** (t25/t26 + t40) | `test_u19_live_shape.py:388` real `skipTest`; `test_mcp_timeout.py:285-400` real `call_tool` → daemon → HOST_TIMEOUT + late completion; `test_authoring_guards.py` helper negative; rule evidence honesty `test_acceptance_gaps.py:1008-1143` (29 rules = 15 error / 14 warning; states/evidence pinned) |
| **R1** recovery overwritten by skipped call (residual raced) | **CLOSED** (t38 + t42) | `session.py:528-560` (`_record_recovery` only from running-phase late completion; skips in `skipped_calls`); boundary `:692-717` reads `entry["phase"] == "running"`; `test_m1_m2.py:1063` and `:1314` (gated deterministic test) |
| **R2** close let queued calls execute | **CLOSED** (t38) | `close_session` marks/refuses; `test_m1_m2.py:1135` (close refuses queued call before project touch), `:1210`, `:1260` |
| **R3** warning findings hard-blocked | **CLOSED** (t40) | `authoring.py:212-268` (`AUTHORING_BLOCKING_WARNING_CODES={"fb_call_label_undeclared"}`, `refuse_instruction_findings`, warning out-lists); `tests/test_authoring_warnings.py` (22 tests: `:123`, `:187` long comment accepted+warning, `:202`, `:211` derived pin type, `:271+` API paths, `:398` CLI envelope warnings) |
| **R4** token+dry_run rewrote preview / re-returned token | **CLOSED** (t39) | verify-only path (`commit.py:1018-1050`; `pipeline_dry_run_finish` `:459-506`); `test_preview_token_order.py:456,506,542,576` (`verify_receipt(_N).json`, token=None, unburned); `test_mcp_timeout.py:500-610` MCP verify-only with real handler |
| **R5** refused token apply overwrote preview payload.xml | **CLOSED** (t39) | `commit.py:919-926,996-1015,1065-1076`; `test_preview_token_order.py:637,659,683,714` (byte-identical payload/export asserted) |
| **R6** dead `_open_project` helper | **CLOSED** (t40) | removed from `__main__.py`; `test_authoring_warnings.py:427` `test_dead_open_project_helper_is_gone` |
| **R7** stale docs (STATUS U-16 row, SESSION-MCP-LIVE re-open, VERIFY t27) | **CLOSED** (t6) | STATUS U-16 row updated; `SESSION-MCP-LIVE.md:149-156` marked historical + superseded; VERIFY lists t27 runs as incident + t34 row |

## 6. Live evidence verification (read from raw JSON / receipts, not narration)

| Run | Claim checked | Verified actual |
|---|---|---|
| t1/E2c `20261226T162800` | 6/6 cases committed; sim reads D0/D1/scan; 61 receipts | `data/E2c-results.json`: all decl/call or st/same-import outcomes `committed`; 6 cases present (`fb_int_pins`, `fb_multi_instance`, `fun_st_caller`, `fun_st_caller_plain`, `fun_bool_pin`, `fun_st_same_import`); 61 `E2c-*` receipts validate; `E2c.md` exists with limits |
| t2 U-12b doctor live | 14 checks, failed 0 | `data/DOCTOR-live.json`: `ok=True`, summary `{total:14, failed:0, warnings:0}`, 14 check names incl. host_spawn/openif/host_bits |
| t2 U-12b live sweep `20261226T163928` | 13 probes, seed 20261226, 2 passes same order, leak-free, nothing promoted | `data/U12B-live-sweep-results.json`: seed 20261226, sorted_order 13 probes, 2 passes, `same_order_identical=true`, `leak_free=true`, `outcome=committed`, before==after registry/sample/copy hashes (`bd89805e…`, `3b6698f5…`), run `20261226T093945Z-c50443`; `receipts/U12B-live-sweep-…json` validates |
| t14 baseline `20261226T164350` | pre-fix baseline only | `tests/work/live_daemon_contention/20261226T164350/results.json` exists (214,072 B); VERIFY §1.1 labels baseline, receipts `daemon-contention-write_*` (2) valid |
| t28 post-fix `20261226T170305` | 13/13 gates, warnings [] | `data/DAEMON-CONTENTION-results.json`: `ok=true`, `warnings=[]`, verdict 13 gates all true; contains writer runs `20261226T100315Z-23be39`/`20261226T100328Z-3b9983`, late receipt `20261226T100339Z-d98af0`, session `s-0403282ef2dd`, call `c-bf4fc5248b`, `PROJECT_LOCKED`; run dir + `write_a/write_b/write_timeout` present |
| t16 scan re-verify `20261226T171420` | 25/25 checks, D0=7, scan `[0/1,1/2]`, stimulate/plc_state | `data/SCAN-VERIFY-live-results.json`: `ok=true`, `failed=[]`, 25 checks/25 true; verdict keys confirm `export_scan_orders_0_1_1_2`, `d0_is_7`, `plc_state_run`, `stimulate_committed`, `stimulate_readback`, `d0_still_7_after_stimulate`, `plc_state_after_stimulate_consistent` |
| t27 failed runs `20261226T170013/170157` | driver expectation bug, not product | recorded as incident/baseline in VERIFY §1.1 (t27 task failed; not evidence); t33 fixed driver; t34 re-ran |
| t34 MCP timeout `20261226T171217` | 17/17 checks, HOST_TIMEOUT 124, late 11.182 s, receipt/token run ids | `data/MCP-TIMEOUT-live-results.json`: summary `{ok:true, checks_total:17, failed:[]}`; contains `11.182`, `c-e2e5f6b335`, apply receipt run `20261226T101226Z-4b7158` (= token run, receipt file run_id verified), preview run `20261226T101225Z-4faa52`; run dir has receipt.json/preview_receipt.json/project.gx3 |
| t20 D1 evidence | preview record survives; M1 receipt renamed | `data/M1-acceptance-results.json` preview record (run `20261226T082552Z-17668a`, `dry_run:true`, `file_unchanged` true); `receipts/M1-replay-refused-…json` sha == run_tx `preview_receipt.json` sha (`262A584E…`) |
| t24/t38/t42 session | skipped_calls / close / recovered_after_timeout | code + tests (see §5 R1/R2); live t28/t34 |
| t25/t40 authoring | F1/F2/F5/R3/R6 | code + 32 + 22 tests (above) |
| t26 MCP | F6/F7/G23 | code + test_mcp_timeout 16 tests (above) |
| t18 U-18 docs | doc set present, generated capabilities, inventory, provenance | all docs exist; `gen_capabilities --check` ok; inventory recount matches (128/92/69/479/21); TH/EN sign-off still open |

No new capability was promoted (registry 8 verified unchanged; README marker 8/26/20/2 checked by check_docs).

## 7. New findings in the final tree (low severity; documentation only)

- **NF1 — wrong source hash in the changelog.** `docs/CHANGELOG.md:154` says "Session state is final at t42 (`session.py` sha256 `FB94BE9FBE7962C2…`)". Actual `gxw3ctl/session.py` sha256 is `B96C4C2BA4DD16DE…` (the hash t42 itself reported), file mtime 17:32:45. No file in the repo or logs contains `FB94BE9F`. **Fix:** correct the hash or drop it.
- **NF2 — stale validator rule count.** `docs/STATUS.md:66` (U-08) and `UPGRADE-BACKLOG.md:47` say "23-rule registry" / "23 rules pos/neg". Actual `validators.RULES` has **29** rules (15 error, 14 warning); `tests/test_validators_v2.py` contains 23 positive/negative pairs (the remaining 6 block/pin rules have tests in `test_validators_v3.py`, `test_validators_v4.py`, `test_authoring_guards.py`, `test_authoring_warnings.py`, `test_acceptance_gaps.py:1008-1143`). **Fix:** state 29 rules (23 v2 pairs + 6 block/pin rules).
- **NF3 — G18 / G21 inconsistency in STATUS Known gaps item 10.** `docs/STATUS.md:236` lists G18 as "closed … documented deviation", while `:248` still lists "35 vs 54 command-count deviation" under "Still open"; `:239` lists G21 as closed, while the U-14 row `:79` and `UNSUPPORTED.md:75` still list the foreign-simulator live / host `0x1026` part as open. **Fix:** remove the duplicate G18 "still open" item and label G21 as closed-for-helpers / open-for-foreign-live.
- **NF4 — imprecise fix description.** `docs/VERIFY.md:62-64` attributes the MCP cleanup-check fix to "fixed check ordering"; the actual t34 fix was a `wait_host_exit` grace-poll helper in `tools/live_mcp_timeout.py` (+ 5 `HostExitWaitTest` tests in `test_mcp_timeout_tool.py`). Wording only.

None of these are blockers or capability over-claims; they are docs/backlog precision items for the scribe.

## 8. Final milestone verdicts (against proposal §6.2 exit criteria)

### M0 — Trust floor

| Criterion set | Verdict | Notes |
|---|---|---|
| M0-offline (8 criteria) | **PASS** (with documented 35→54 command deviation) | unittest 576 OK incl. Appendix E mapped; fake-host gates; policy (C4 incl. SLMP/set_run_status, attach, gui-fallback guard); state/preview/no_change/path/canonical; caps+check_docs+banner; receipt schema/immutable/audit/envelope/exit-code matrix incl. 255; parser command-set equality; fake-host kill mid-import → outcome_unknown + lock released + no orphan (offline `test_acceptance_gaps.py:294`) |
| M0-live #1 E0 | **PARTIAL** | hidden baseline, cold reopen, kill-after-save, fingerprint, paths pass; **visible-GUI coexistence not exercised (G1)**; E0b/E0d decisions not in registry/policy (G2) |
| M0-live #2 bad/good apply | **PASS** | E4a bad payload exit 3/sha same/recover; good committed/cold equal |
| M0-live #3 dry-run/apply/publish/restore | **PASS** | M1 results + receipts; preview record protected (D1 fixed); "apply twice" = `NO_OP_IMPORT` exit 3 no second save (tested, documented) |
| M0-live #4 simulator flow | **PARTIAL** | download STOP click/gui_action, stop_sim=False, write_devices readback, RUN/STOP/RESET clicks, E5 pass; **window rect moved px (G22)**; `--allow-gui-fallback` is guard+plumbing only |
| M0-live #5 live kill mid-import/save | **OPEN** | not run (G3); offline only |
| M0-live #6 decisions/promotion/banner | **PASS** | E1/E4a decisions; 8 promoted with receipts; README marker |
| M0-live #7 failure paths | **PASS** | backup fail, receipt write fail (G8), locked original (G9) tested |
| **M0 overall** | **PARTIAL** | offline PASS; live has 2 PARTIAL + 1 OPEN; not cleanly closed under §6.2 |

### M1 — Authoring truth

| Criterion | Verdict | Notes |
|---|---|---|
| validators pos/neg/rule; severity gating; code/fix; native→fix ≥5; loop | **PASS** | 29 rules, 15 error/14 warning; `test_validators_v2.py` 29 tests, v3 22, v4 15; U-08 closed offline |
| ladder round-trip/golden/placement/empty/ST FB/--flat | **PASS** | E4a live + tests; G19 closed |
| comments merge/readback/remove/Z0/diff/abort | **PASS** | E4a/E4b live + tests; G20 closed |
| diff v2 | **PASS** | tests + E0/E4a usage |
| transaction/publish/failure semantics | **PASS** | tests + live M1 |
| token negatives (expired/replay/kind/target/not-burn/retry-to-APPLIED) | **PARTIAL** | all negatives tested; **retry-until-APPLIED (G32) untested** |
| evidence sweep / no auto-promote / caps --check / R-1 shuffle+seed | **PASS** | offline sweep 12 probes + live read-only sweep 13 probes seed 20261226 (t2); live coverage not every cap (U-12b still partial, disclosed) |
| doctor full; selftest | **PASS** | live doctor 14/14 (`data/DOCTOR-live.json`), offline 15 no-host (`test_doctor.py`), selftest 42 ops/56 caps + offline test |
| E2/E4b/E5 decisions | **PASS** | docs have Result/Conclusion/Confidence/Decision; raw results match |
| M1 live acceptance | **PASS for listed flow** | preview→apply→publish→restore; replay refused; preview record in data JSON |
| **M1 overall** | **PARTIAL — 9/10 criteria pass; only G32 open** | also U-12b card remains Partial by its own (disclosed) scope |

### M2 — Surface & evidence

| Criterion | Verdict | Notes |
|---|---|---|
| session 5 calls / timeout / lock / orphan / cross-target | **PARTIAL** | live t28 13/13 gates (per-call inflight, 2 writers serialised, writer-2 PROJECT_LOCKED, re-attach, timeout 124/unknown→late→open), orphan restart round 4, timeout round 4; **no truly stuck host; fairness not benchmarked; close-in-finally test (G31) not present** |
| MCP tools/list/session tools/read-only first/param override/kind hidden/refusal isError/timeout/no COM/DSH client smoke | **PARTIAL** | 24 tools live; forced two-step; refusal isError; **param override PASS (G23 closed)**; offline+live per-call timeout (t34 17/17); **DSH MCP-client smoke open (G24)**; **mutating tools while U-12b partial (G25)**; no COM by inspection |
| offline reader | **PASS** | sample+synthetic+schema+deterministic+no-write+offline_verify; LabelData/LDDB unverified (disclosed) |
| sim contract E5 (+U-14) | **PASS core** | E5 both parts, t16 stimulate/plc_state live; residual G21 (foreign live/0x1026) + G22 (rect px) |
| docs/migration/check_docs | **PASS with caveat** | check_docs green; 54 commands; U-18 doc set + inventory (verified by recount) + provenance; **TH/EN sign-off and independent review open** |
| **M2 overall** | **PARTIAL** | matches STATUS |

### M3 — Frontier (conditional)

- **U-19 — PARTIAL / unblocked (P1).** E2 (staged FB), E2b (FUN `F_Add`), E2c (`20261226T162800`, 6/6 committed: INT-wired FB pins D0=7, multi-instance D0=30/D1=70, FUN BOOL pin D0=11/22, ST callers, same-import ST, `fun_st_caller_plain` D0=0 pre-fix) are verified with receipts/cold reopen/export readback. Helper `Project.add_st_pou_with_caller` (`api.py:1215`, `tests/test_u19_helper.py` 19 tests); core MAIN-scan registration (t15, `tests/test_program_scan.py` 22 tests) live-verified t16 (25/25, D0=7). **Open:** `PRM_CPU_MISMATCH` catalog/hint only (`errors.py:233`; no test/experiment), non-empty existing caller body, FUN EN/ENO / non-primitive returns, DINT/REAL pins, FB `VAR_IN_OUT`, global FB instances, other CPUs, positional/compact ST forms, ST local `VAR` labels; same-import ladder FBCALL/FUNCALL still refused by default. **No M3 DONE.**
- **U-20 — BLOCKED as designed.** No PLC/bench/operator; C4 hard-off `REAL_PLC_DISABLED`; no hardware claims.

## 9. Remaining honest gaps and the evidence needed

1. **G1** — visible-GUI coexistence live run (**needs:** E0d visible-GUI variant with documented result; `E0-results.json:211` says not exercised).
2. **G2** — record E0b/E0d decisions in registry/policy (**needs:** policy/registry entries or documented decision).
3. **G3** — live kill of host mid-import and mid-save (**needs:** live run with outcome_unknown + lock/orphan check; currently offline only).
4. **G21 residual** — live foreign pre-existing simulator refusal; host `0x1026` already-simulating (**needs:** live experiments; `UNSUPPORTED.md:75`).
5. **G22** — strict window-rect invariance (**needs:** re-measure/re-run where the rect stays identical, or accept and narrow the claim).
6. **G24** — DSH MCP-client smoke (**needs:** run through the real DSH MCP client, not a direct JSON-RPC child).
7. **G25 / U-12b** — U-12b remains Partial (13 read-only probes live; not every capability swept; mutating MCP enabled under this condition) (**needs:** full cap-by-cap live sweep evidence + explicit gate or accepted decision).
8. **G27** — `PRM_CPU_MISMATCH` actual CPU-mismatch experiment; non-empty existing caller body (**needs:** experiment + test).
9. **G29** — assertion that the tool layer never emits `ERROR:` strings (**needs:** test).
10. **G30** — CLI dispatch tests for `verify`, `recover`, `save-as`, `rename-object`, `delete-object`, `change-plc-type`, `monitor`, `setup` (**needs:** tests; `STATUS.md:65`).
11. **G31** — close-in-finally and CLI with/without daemon (**needs:** explicit tests; code has `finally`).
12. **G32** — consumed≠applied retry-to-APPLIED (**needs:** real test; `STATUS.md:180-181`).
13. **G33** — "factors" section in E4a/E4b/E5 (**needs:** doc sections, or remove from the U-13 claim).
14. **G34** — per-flow raw logs for E0 (**needs:** non-empty per-flow logs; current `.log` files under `tests/work/live_e0/` are 0 bytes).
15. **U-18** — Thai/English reviewer sign-off; independent (non-self) evidence review (**needs:** named reviewer; all 8 evidence files are `self-review`).
16. **G18** — 54-vs-35 is a documented deviation (`MIGRATION.md:153-164`); only fix the STATUS item-10 duplicate mention (NF3).

**Bottom line:** D1–D3, F1–F7, R1–R7 and all 17 round-5 over-claim rows are closed/answered in the final tree; all 576 offline tests, offline CI, check_docs, caps --check, selftest, doctor --offline, receipt validation (119/119) and the live runs (E2c, doctor/sweep, t28 contention 13/13, t34 MCP timeout 17/17, t16 scan 25/25) verify against the raw artifacts. **M0-offline passes; M0 overall remains PARTIAL** (G1/G2/G3/G22), **M1 is PARTIAL with only G32 open** (plus U-12b's disclosed live scope), **M2 is PARTIAL** (G24/G25/G31 plus no truly-stuck-host run), **M3: U-19 partial/unblocked, U-20 blocked as designed.** The status is honest; the four new findings are documentation precision items only.

---

*Created by task t29 (2026-12-26). This is a read-only audit document; no code, tests, receipts or other docs were modified. `docs/STATUS.md` remains the authoritative current status; `ACCEPTANCE-AUDIT-ROUND5.md` is the historical earlier snapshot.*
