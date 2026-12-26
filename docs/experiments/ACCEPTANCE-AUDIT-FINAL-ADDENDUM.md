# Acceptance audit — final addendum (t47): delta after t43–t49

| | |
|---|---|
| Date / time | 2026-12-26, 18:07–18:25 +07:00 (Asia/Bangkok) |
| Auditor | `acceptance-auditor` — a separate **AI agent** role in the same working session (not an external human audit); read-only member; no code / no other doc edited |
| Scope | Delta re-audit after t43 (G32), t44 (G29/G30/G31 tests), t45 (live G34/G22/G3), t46 (docs), t48 (`SESSION_ERROR` wire exit code), t49 (`TOKEN_REPLAYED` wording) |
| Predecessor | [ACCEPTANCE-AUDIT-FINAL.md](ACCEPTANCE-AUDIT-FINAL.md) (t29, 576 tests / 119 receipts). This file supersedes only the delta items below; the t29 body stays historical. |
| Only file written | this file (`docs/experiments/ACCEPTANCE-AUDIT-FINAL-ADDENDUM.md`) |

Method: every claim below was checked against the tree, the test source (read + run) or the raw
artefact (`results.json`, receipt, log) — not against doc wording. No live GX work was started;
the live host was not contacted. `%PYTHONUTF8=1`, `D:\work\gxw3-control\.venv`.

## 0. Audited tree

Core modules that changed since the t29 snapshot (full sha256, lines):

| File | sha256 | Lines | Changed by |
|---|---|---|---|
| `gxw3ctl/session.py` | `a31d460cfc3273a410027840e02b3864d47e50b453014539b372355991c83101` | 1106 | t48 (was `b96c4c2b…e9d2dd`) |
| `gxw3ctl/errors.py` | `946b4421ec2a95570378eeace02ee5e7cc9bdc630201d0a645ed5b0fc81a2578` | 379 | t49 |
| `gxw3ctl/state.py` | `6e576158be7f09c7227c8db3884d8c7bae5577cc821a248b6372533bfa190d33` | 465 | t43 |
| `gxw3ctl/commit.py` | `6cbb0e9eab07fb59b7f3bfb57feb499c87b9e32ccc31ca245331dabe626d25e6` | 1363 | t43 (was `0d1d859a…7518885`) |

Unchanged vs the t29 snapshot (same full sha256): `gxw3ctl/authoring.py` `cd7f1a77…cd25d9`,
`gxw3ctl/api.py` `224809d5…484ee6`, `gxw3ctl/mcp_server.py` `5c76bc94…5d48a1`,
`gxw3ctl/__main__.py` `ed42517c…4f8205`, `gxw3ctl/doctor.py` `6cb011b0…0a3f8c`,
`gxw3ctl/validators.py` `a3d34c37…aac4c`.

New / changed tests:

| File | sha256 | Lines |
|---|---|---|
| `tests/test_token_retry_until_applied.py` (t43, new) | `add68caa134dfa5b6c75ff2bd23e058b837afba63a10930d7cd3dfdbdfbc360d` | 491 |
| `tests/test_acceptance_gaps_final.py` (t44, new; +1 test t48) | `58b7e81b9e8215e9bdf33a79f3ed103a8d2f5978f0fe9514d54f91e9877a12c4` | 1408 |
| `tests/test_token_replay_message.py` (t49, new) | `ad18ed4bfbcd2f15b8b90df31bee08ab938f6808a22ddaaf2f6fbe2319b2745e` | 174 |
| `tests/test_m0_gate.py` (G32-aware assertion update, t43) | `1ac620032bbec5d93064af0598889792e4a0a309311b61141adbd422ccfb3194` | 613 |

Evidence copies under `docs/experiments/data/` are byte-identical to the work results:
`E0-LOGS-live-results.json` = `20cb74f8…7945`, `SIM-RECT-live-results.json` = `ef6903f8…0a39`,
`KILL-HOST-live-results.json` = `48f6f759…c3ba` (each equal to its `tests/work/…/results.json`).

## 1. Checks executed (exact outputs)

| Check | Command | Result |
|---|---|---|
| Full offline suite | `& '.venv\Scripts\python.exe' -m unittest discover -s tests -t .` | `Ran 622 tests in 73.334s` / `OK` (log `%TEMP%\t47_fullsuite.log`) |
| Offline CI (script) | `powershell -NoProfile -ExecutionPolicy Bypass -File tools\offline_ci.ps1` | `offline CI: OK`, **EXITCODE=0**; unit tests `Ran 622 tests in 66.504s` / `OK`; check_docs `{'ok': True, 'problems': []}`; caps --check 56 (8/26/20/2); sweep `same_order_identical: true`, `leak_free: true`, `state_dir_listing_changed: false` (seed 21571292) |
| Delta test modules | `-m unittest tests.test_token_retry_until_applied tests.test_acceptance_gaps_final tests.test_token_replay_message -v` | `Ran 46 tests in 8.327s` / `OK` (9 + 30 + 7) |
| Test composition | `unittest.TestLoader().discover` | 622 total: `test_acceptance_gaps_final` 30, `test_token_retry_until_applied` 9, `test_token_replay_message` 7, `test_m0_gate` 40, `test_preview_token_order` 18, `test_acceptance_gaps` 37, `test_authoring_guards` 32, `test_daemon_contention_tool` 32, `test_mcp_timeout_tool` 94, `test_validators_v2` 29, v3 22, v4 15, … |
| G32 negative control | `tests\work\t43-offline\old_behavior_control.py` | `OLD-BEHAVIOR CONTROL: run=9 failures=9 errors=0` — all 9 t43 tests fail under the old semantics, pass unpatched |
| Docs drift | `tools\check_docs.py` | `{'ok': True, 'problems': []}`, exit 0 |
| Generated docs | `tools\gen_capabilities.py --check` | `{'ok': True, 'problems': []}`, exit 0 |
| Caps | `-m gxw3ctl caps --check` | exit 0; total 56, `verified 8 / partial 26 / unverified 20 / blocked 2`; by_kind operation 42 / probe 14 |
| Receipts | throwaway script `receipts.validate_receipt` over `docs/experiments/receipts/*.json` | **130** files, **0 invalid**; prefixes: E0 2, E1 3, E2 11, E2b 7, E2c 61, E4a 3, E5 15, KILL 2, M1 4, MCP 1, SESSION 2, SIM 7, SIMRECT 8, U12B 1, daemon 2, recover 1 (= 130) |
| Selftest | `-m gxw3ctl selftest` | `ok true`, `registry_problems []`, `ids_unique true`, `operation_checks_non_empty true`, operations 42 / all 56 |
| Doctor offline | `-m gxw3ctl doctor --offline --json` | `ok true`, 15 checks, 0 failed, 0 warnings; `host_spawn`/`openif_version`/`host_bits` = `skipped (offline mode)`; registry check ok |
| Host-process check | `Get-Process` for `Gxw3Host|GXW3|GPPW3|GXW3Call` before/after | 0 before, 0 after; `%LOCALAPPDATA%\gx3host\locks` empty; `sessions\daemon.json` absent |
| Command surface | `command_names()` | 54 commands, 54 unique |
| Rule registry | `len(validators.RULES)` | **29** rules: 15 error / 14 warning (codes listed: comment_row_placement … st_block_balance) |
| Read-only proof | `Get-ChildItem -Recurse -File` with `LastWriteTime > 18:07:40` (excluding `__pycache__`, `.venv`) | none before this file was written; the `research` tree also unchanged |

## 2. Delta gap closure table

| Gap / item | Disposition | Verified evidence |
|---|---|---|
| **G29** no `ERROR:` string from the tool layer | **CLOSED** | `tests/test_acceptance_gaps_final.py` `NoErrorStringTest` (305-715; 7 tests incl. t48): `test_tool_source_and_catalogs_never_embed_ERROR_string` (306) walks every `gxw3ctl/**/*.py` (27 modules — independently counted 27), asserts no case-sensitive `ERROR:` in source, every `INTERNAL`/`GX_CATALOG` message+remediation free of it, `str(err)` starts with the stable code; `test_cli_error_envelopes_are_structured_json_without_ERROR_prefix` (363: INVALID_INPUT, HostError→HOST_UNAVAILABLE 255, GxError 0x1903→GX_IMPORT_FAILED 3, `--json` parity); `test_api_Gx3Error_is_structured…` (419: POLICY_REFUSED, GX_IMPORT_ERRORS); `test_session_wire_and_client_errors_are_structured` (454: NOT_FOUND, bad token, UNKNOWN_COMMAND, raw one-JSON, SESSION_ERROR exit 1 — t48, lines 502-523); `test_session_wire_exit_codes_match_documented_catalog` (532; t48); `test_mcp_error_results_are_iserror_payloads_with_code` (625); `test_mcp_stdio_errors_stay_json_rpc_on_stdout` (691). All run green (30/30 in the module). |
| **G30** CLI dispatch for `verify` / `recover` / `save-as` / `rename-object` / `delete-object` / `change-plc-type` / `monitor` | **CLOSED** (the audit row's `setup` does not exist) | `CliDispatchGapTest` (717-1012; 9 tests): parser surface (718) + docs check; `verify` (752) readonly open + `other_path` absolute + one envelope; `recover` (779) writable open, gated rebuild, `diff_equal`, committed receipt; rebuild error (809) → `GX_BUILD_ERRORS` exit 3, rejected receipt, **no save**; `save-as` (827) new path C1 committed, overwrite C2 refused without `--apply` (audit row, no host `save_as`, target bytes unchanged) then committed with `--apply`; rename (879) / delete (920) / change-plc-type (953) refusal (audit rows, file unchanged) then commit with `--apply` (non-equal diff / POU change / `cpu_name`); `monitor` (987) 2 counted polls, envelope on stdout, lines on stderr, closed. `command_names()` = 54, `setup` absent (`assertNotIn("setup", names)`, 726). |
| **G31** close-in-`finally` + CLI with/without daemon | **CLOSED** | `CloseInFinallyTest` (1014-1267; 8 tests): `Project.__exit__` closes on a raising body (1015, `_closed` + one close op); `GxWorks3.__exit__` closes an owned host (1025); `cmd_create` finally closes when `flags()` raises (1037, one close op); failing CLI `verify` closes via context (1059); daemon open failure releases lock + no session (1079); failing daemon call clears inflight, returns row to `open`, next call succeeds, close releases lock (1096); `_shutdown` closes sessions / releases lock / removes registry even when `close()` raises (1138); `session.request` closes its socket in `finally` on success/timeout/dropped/remote refusal (1179). `CliDaemonModesTest` (1269-1404; 6 tests): no `--session`/`--auto` global switch (1270); direct CLI works without a daemon and never calls `session.request` (1292, patched to `AssertionError`); `session list` without daemon → `HOST_UNAVAILABLE` 255 (1310); `session status/start/list` against a real in-process daemon (1319); open/list/close/stop with injected fake GX — lock held then released, daemon.json removed (1339); direct `verify` still works while a daemon runs (1390). |
| **G32** retry until APPLIED (consumed ≠ applied) | **CLOSED (offline)** | Implementation: `state.py:382-417` `validate_token` — `TOKEN_REPLAYED` only when `applied_at` is set; `consumed_at` alone does not refuse; every binding re-validated (token hash, TTL, kind, target, state_hash, payload hash); `applied_at` check precedes expiry; state drift → `TOKEN_STATE_MISMATCH`; `consume_token` (420-431) keeps the first `consumed_at` and never refreshes TTL/bindings; `mark_token_applied` (434-441) idempotent. `commit.py` `finish_receipt` (314-339): a token-bearing apply (`apply_with_token`, set at 180) whose outcome is not `committed` is written to a non-colliding `<outcome>_receipt(_N).json` (358-375, 141-157) — `receipt.json` stays reserved for the committed (APPLIED) apply; `run_save` (703-722 validate/consume, 739-743 mark applied), `run_action` (769-787, 866-870), `run_xml_change` (1020-1039 validate, 1041-1087 dry/no-change side records, 1089-1100 consume, 1296-1297 / 1309-1310 mark applied, 1336-1352 `_host_death` → `outcome_unknown` one attempt). Tests: `tests/test_token_retry_until_applied.py` (9): replay only after APPLIED (64), consume idempotent / TTL not refreshed (84), consumed token obeys TTL and failed validation burns nothing (111), import-error retry until APPLIED (169), rebuild-error + state drift refuses the retry (242), save host-death retry allowed when state unchanged (278), refused when state changed (314), build error retry (344), MCP save token retry after outcome_unknown (445). Negative control run this audit: 9/9 fail under old semantics. `tests/test_m0_gate.py:256-262` updated (consumed alone validates; after `mark_token_applied` → `TOKEN_REPLAYED`); not-burn at `:275`. **Replay after APPLIED still refused**: probe this audit — real FakeHost apply → committed → replay raises `TOKEN_REPLAYED`, `exit_code=2`, zero new import/save calls. **outcome_unknown** stays one attempt / no auto-retry (`HostDeathAndNoRetryTest` in `test_acceptance_gaps.py`, 37-test module green). |
| **t39 verify-only** (token + `dry_run`) | **INTACT** | `commit.py` `pipeline_dry_run_finish` (471-518) and `run_xml_change` step 5 (1041-1087) write `verify_receipt(_N).json` via `finish_side_receipt`, never consume the token, never re-issue it, never rewrite `preview.json`/`preview_receipt.json`/artifacts. Tests all green: `test_preview_token_order.py:456` (verify-only for apply_xml: `verify_only=True`, `token=None`, `verify_receipt.json` then `verify_receipt_2.json`, preview files unchanged, token still applies afterwards), `:506` (different payload refused), `:542` (save), `:576` (action). |
| **G33** "Factors" sections | **CLOSED** | Headings verified: `docs/experiments/E4a.md:93`, `E4b.md:83`, `E5.md:75` = `## Factors (kept separate)` (E0/E1/E2b already had one). |
| **G34** per-flow E0 raw logs | **CLOSED** | Run `tests/work/live_e0_logs/20261226T175038/` (`results.json` 11,341 B; `ok=true`, `failed=[]`; `log_status` all `non_empty=true`). 8 flow logs, all non-empty and real transcripts (`HOST.SPAWN/REQ/RESP`, `API`, `SHA`, `SUMMARY`): open_rw 2,428 B, save 5,027 B, close 2,248 B, cold_reopen 2,799 B, fingerprint 1,317 B, hidden_coexist 2,543 B, path_space_thai 3,397 B, kill_after_save 3,253 B — byte sizes match `CHANGELOG.md:213-215`. Sample read: open_rw.log head/tail (open 6.48 s; export 715,452 chars; sha `3b6698f5…` unchanged); save.log (save 0.761 s; receipt run `20261226T105055Z-18c1f7`, `outcome=committed`, cold reopen `equal`). `*_host.log` stdout captures remain 0 bytes — disclosed (`CHANGELOG.md:216-218`, `VERIFY.md:54`); the flow `.log` files are the raw logs. |
| **G22** window-rect invariance | **CLOSED** | Two runs `tests/work/live_sim_rect/20261226T175332` and `…T175434`: both `ok=true`, `verdict.invariance=true`, `snapshots=26`, `rect_change_count=0`, `flag_change_count=0`; final run `creation_sampler_samples=68`, `creation_sampler_rect_changes=0`; `layout_changer_hits` all 0 (layout APIs in the script: `PostMessageW` 1 = BM_CLICK; read-only `EnumWindows`/`GetWindowRect`/`IsWindowVisible`). Independent recompute over the 26 snapshots: one distinct rect per key window — GX Works3 `[289,65,2209,1124]` (hidden, 25 snapshots) and GX Simulator3 `[1149,1176,1419,1435]` (visible, 21 snapshots); consecutive-snapshot rect changes across all windows = 0. Actions all ok: sim_start / write_devices (`M10=1, D100=1234`) / plc_stop / plc_run / plc_reset / plc_run2 / download (gui_action `stop` on the bound simulator hwnd, `gui_action_stop=true`) / sim_stop. Honest caveat: the earlier few-px shift in `SIM-live-results.json` remains unexplained and is disclosed at `SIM-M0-LIVE.md:43` + `:45-50`; it was not reproduced in these two runs. |
| **G3** live host kill mid-import / mid-save | **CLOSED as evidence coverage** (with the mid-save sha caveat, see §3) | Run `tests/work/live_kill_host/20261226T175809/` (`ok=true`): **one attempt each** (`attempts` length 1, `attempt_used=1`; `attempt_counts` save 1 / import_xml 1, rebuild 0), host killed in the expected stage (`t_kill` 0.314 s save, 0.224 s import), `OUTCOME_UNKNOWN` exit 1 (`mid_save` run `20261226T105817Z-796764`, `mid_import` run `20261226T105838Z-1e4edb`; both receipts `outcome_unknown`), no auto-retry, `children_killed` `GXW3.exe`, `children_after []`, `locks_after []`, `daemon_after null`. mid_save: `sha_after_kill` = `3b6698f5…` (unchanged at the instant of kill) then `sha_after_kill_+2s` = `fc3f5211…` — the GX child completed the save; file locked until the child was killed (`file_locked_after_kill=true`, `file_locked_after_children=false`); reopen `ok`, `diff_equal=true`, export 715,461 chars. mid_import: sha unchanged, reopen `ok`, `diff_equal=true`, export 715,463 chars. The failed first attempt `tests/work/live_kill_host/20261226T175617/` (`host_exited_after_kill: null`, probe race) is kept as an attempt, not evidence (`VERIFY.md:75-77`). |
| **t48** `SESSION_ERROR` wire exit code | **VERIFIED** | `session.py:459-461` (bad token refusal) and `:478-483` (generic `except Exception`: `internal = Gx3Error("SESSION_ERROR", str(exc))`, response carries `exit_code=internal.exit_code` = 1); client uses the wire `exit_code`. Test: `tests/test_acceptance_gaps_final.py:502-523` (raw wire `code=SESSION_ERROR`, `exit_code=1`, `stage=session`; client `err.exit_code=1`, `err.message="kaboom"`; session row stays `open`, inflight cleared) and `:532-623` (HOST_TIMEOUT 124, INVALID_INPUT 2, NOT_FOUND 2, PROJECT_LOCKED 2 across real loopback sockets). All green. |
| **t49** `TOKEN_REPLAYED` wording | **VERIFIED, with one docs over-claim (NF5)** | `errors.py:172-175`: message "preview token was already applied (used to the end)"; remediation "create a new preview and token; an APPLIED token cannot be reused"; code/stage/exit unchanged (exit 2). `tests/test_token_replay_message.py` 7 tests green (catalog tuple, default error, MCP payload, wire dict round-trip, real apply→APPLIED→replay). **But** the four real refusal paths override the message (`commit.py:497, 709, 775, 1031` → message `"token replayed"`), so docs claiming the surfaced message "now says … already applied" overstate it — see NF5. |
| **NF1** wrong `session.py` hash | **FIXED** | `CHANGELOG.md:154-156`: `B96C4C2B…` at t42/t29, `FB94BE9F…` explicitly marked wrong, `A31D460C…` for t48. Actual `gxw3ctl/session.py` sha256 = `a31d460c…c83101`. |
| **NF2** stale validator count | **FIXED** | `STATUS.md:69` and `research/…/UPGRADE-BACKLOG.md:47`: **29 rules** (15 error / 14 warning; 23 v2 pos/neg pairs + 6 block/pin). Actual `validators.RULES` = 29 (15/14) — probed. |
| **NF3** G18 duplicate / G21 label | **FIXED** | `STATUS.md:245-281`: G18 appears once ("Resolved as documented deviation", 269-270); G21 labelled `open (G21 partial)` (265-268) with helpers closed and the foreign-simulator/`0x1026` residual in "Still open" (272-273); closed list consistent with the delta (G3, G22, G29-G34). |
| **NF4** incident wording | **FIXED** | `VERIFY.md:69-74`: names the `wait_host_exit` grace-poll helper in `tools/live_mcp_timeout.py` + 5 `HostExitWaitTest` tests in `tests/test_mcp_timeout_tool.py` — class present, 5 test methods (`test_no_pid_returns_not_alive`, `test_returns_immediately_when_host_already_gone`, `test_polls_until_the_host_exits`, `test_times_out_while_the_host_is_still_alive`, `test_first_probe_after_stop_is_not_immediately_final`). |
| **t44 non-blocking finding** (`COMMANDS.md` save-as C2) | **FIXED** | `COMMANDS.md:60` now "C1 for a new path; overwriting an existing target is C2 and needs `--apply`" — matches `policy.py:111` (`save_as` C1) / `:116` (`save_as_overwrite` C2). `recover`/`verify` lines 63-64 also match the parser (`verify` has no `--report-dir`, `__main__.py:1043-1046`). |

## 3. Updated milestone verdicts (strict, against proposal §6.1/§6.2)

### M0 — Trust floor

| Criterion set | t29 verdict | t47 verdict | Why |
|---|---|---|---|
| M0-offline (8 criteria) | PASS | **PASS** (unchanged) | 622 tests OK; fake-host gates, policy, state/preview/no-change, caps+check_docs+banner, receipt schema/immutable/audit/envelope/exit-code matrix, parser equality (54 commands; 35→54 documented deviation, G18), fake-host kill mid-import. |
| M0-live #1 E0 | PARTIAL | **PARTIAL** | G34 closed (8 non-empty flow logs); **G1** visible-GUI coexistence still not exercised (hidden/hidden only; `E0-LOGS-live-results.json` `visible_gui_coexistence: "not exercised in this run"`); **G2** E0b/E0d decisions still not in registry/policy. |
| M0-live #2 bad/good apply | PASS | **PASS** | unchanged; E4a evidence. |
| M0-live #3 dry-run/apply/publish/restore | PASS | **PASS** | unchanged live M1 run; the live replay refusal was after APPLIED, so it remains valid under t43 semantics; apply-twice = `NO_OP_IMPORT` exit 3, tested. |
| M0-live #4 simulator flow | PARTIAL (G22) | **PASS on the t45 re-measurement** | G22 closed: 0 rect / 0 flag changes (26 snapshots each in 2 runs), creation sampler 68/0, layout-changer hits 0; rects constant; download STOP `gui_action` recorded. The earlier few-px shift (SIM-M0-LIVE.md:43) remains unexplained but is disclosed and not reproduced. |
| M0-live #5 live kill mid-import/save | OPEN (G3) | **PASS against the design failure table** (proposal lines 313-314); one literal reading stays PARTIAL | Both cases: outcome_unknown exit 1, one attempt, no retry, no orphan/lock; mid-import file equal; mid-save sha recorded before/after and **changed** after +2 s because the GX child completed the save; reopen ok/diff_equal. Proposal §6.2 M0-live #5's shorthand "file equal/outcome_unknown" read literally as requiring file-equal for save too would make that one clause PARTIAL; the detailed table (line 314) only requires "outcome_unknown; file sha before/after; lock/orphan check; exit 1; recover reports", which is met. Docs disclose the sha change (`STATUS.md:183-189`, `CHANGELOG.md:229-240`, `UNSUPPORTED.md:263-268`). |
| M0-live #6 decisions / promotion / banner | PASS | **PASS** | unchanged. |
| M0-live #7 failure paths | PASS | **PASS** | unchanged. |
| **M0 overall** | PARTIAL | **PARTIAL** | Offline PASS; live open only on **G1** and **G2** (plus the M0-live #5 literal-reading nuance if the team adopts that reading). G3 and G22 are now closed. `STATUS.md:38` is consistent; see NF7 for the #5 nuance. |

### M1 — Authoring truth

The t29 audit had 10 criteria, 9 PASS and one PARTIAL: "token negatives (expired/replay/kind/target/not-burn/retry-to-APPLIED) — G32 untested". G32 is now implemented and tested, so that last criterion passes:

| Criterion | t29 | t47 | Evidence for the delta |
|---|---|---|---|
| validators pos/neg/rule; severity gating; code/fix; native→fix ≥5; loop | PASS | **PASS** | 29 rules (15 error / 14 warning) re-probed; v2 29 / v3 22 / v4 15 tests green. |
| ladder round-trip/golden/placement/empty/ST FB/`--flat` | PASS | **PASS** | unchanged; suite green. |
| comments merge/readback/remove/Z0/diff/abort | PASS | **PASS** | unchanged; suite green. |
| diff v2 | PASS | **PASS** | unchanged. |
| transaction/publish/failure semantics | PASS | **PASS** | unchanged; suite green. |
| **token negatives (expired/replay/kind/target/not-burn/retry-to-APPLIED)** | PARTIAL (G32) | **PASS** | G32: 9 tests + 9/9-fail negative control + replay-after-APPLIED probe; expired `test_m0_gate.py:263-273` / `test_token_retry_until_applied.py:111`; kind/target `:249-251`; drift `:242, :314`; not-burn `:275`; verify-only intact (`test_preview_token_order.py:456, 506, 542, 576`). |
| evidence sweep / no auto-promote / caps --check / R-1 shuffle+seed | PASS | **PASS** | sweep `same_order_identical: true`, `leak_free: true`, 12 probes; caps --check green; live read-only sweep 13 probes (t2-era) unchanged. |
| doctor full; selftest | PASS | **PASS** | doctor offline 15/0; live doctor 14/14 (`data/DOCTOR-live.json`, unchanged); selftest 42/56. |
| E2/E4b/E5 decisions | PASS | **PASS** | docs have Result/Conclusion/Confidence/Decision + new Factors sections. |
| M1 live acceptance | PASS for listed flow | **PASS for listed flow** | live M1 run `20261226T152544` (pre-t43 code): preview→apply→publish→restore; replay refused; the `TOKEN_REPLAYED` replay in that run was after APPLIED, so the semantic change does not invalidate it. No live re-run after t43/t48/t49; those changes are offline-tested only. |
| **M1 overall** | PARTIAL — 9/10; only G32 open | **PASS — 10/10 criteria** | Disclosures (not failures): retry-to-APPLIED is tested **offline only** (no live retry run); U-12b card remains `partial` by its own acceptance (live sweep 13 read-only probes, not every capability; no receipt per cap for every capability); TH/EN reviewer sign-off + independent evidence review are U-18/M2 items. `STATUS.md:39` still says "M1 partial" — conservative and now stale vs this verdict (see NF7). |

### M2 — Surface & evidence

| Criterion | t29 | t47 | Why |
|---|---|---|---|
| session 5 calls / timeout / lock / orphan / cross-target | PARTIAL | **PARTIAL** | G31 now closed (close-in-finally + CLI daemon/no-daemon tests, 14 tests). Still open: **no live run against a truly stuck host** that never returns; **high-contention queue fairness not benchmarked**; live contention 13/13 and timeout/late-completion runs are pre-t43 (session changed only in t48 — wire `exit_code`; covered by offline tests). |
| MCP tools/list/session tools/read-only first/param override/kind hidden/refusal isError/timeout/no COM/DSH client smoke | PARTIAL | **PARTIAL** | G23 closed; offline + live per-call timeout (t34 17/17) unchanged; **G24** DSH MCP-client smoke still open (direct JSON-RPC child used); **G25** mutating MCP tools enabled while U-12b partial (mitigated by live doctor 14/14 + read-only sweep, disclosed). |
| offline reader | PASS | **PASS** | unchanged. |
| sim contract E5 (+U-14) | PASS core | **PASS core** | G22 closed; residual **G21** (foreign pre-existing simulator live; host `0x1026` `already_simulating`; helpers + live smoke closed) remains. |
| docs/migration/check_docs | PASS with caveat | **PASS with caveat** | check_docs green; 54 commands; U-18 doc set; inventory (t29 recount) unchanged; **TH/EN reviewer sign-off and independent evidence review still open**; all 8 evidence files are `self-review`. |
| **M2 overall** | PARTIAL | **PARTIAL** | Blocking: G24, G25, no truly-stuck-host live run, no queue-fairness benchmark, G21 residual, U-18 TH/EN sign-off + independent review. |

### M3 — Frontier (conditional)

- **U-19 — PARTIAL / unblocked (P1).** Unchanged: E2/E2b/E2c live; helper + MAIN-scan fix live-verified t16; open — `PRM_CPU_MISMATCH` experiment (catalog only, `errors.py:233`), non-empty existing caller body, FUN EN/ENO, non-primitive returns, DINT/REAL pins, FB `VAR_IN_OUT`, global FB instances, other CPUs, positional/compact ST forms; same-import ladder FBCALL/FUNCALL refused by default. **No M3 DONE.**
- **U-20 — BLOCKED as designed** (C4 real PLC hard-off; no bench receipt).
- t43–t49 does not change the M3 position.

## 4. Remaining open gaps (after this delta)

- **G1** visible-GUI coexistence (E0 hidden/hidden only) — `E0-LOGS-live-results.json` `visible_gui_coexistence: "not exercised in this run"`.
- **G2** E0b/E0d decisions not in registry/policy.
- **G21 residual** foreign pre-existing simulator live run; host `0x1026` `already_simulating`.
- **G24** DSH MCP-client smoke (direct JSON-RPC child used).
- **G25** mutating MCP tools enabled while U-12b `partial` (mitigated/disclosed).
- **G26 residual** Thai/English reviewer sign-off + independent (non-self) evidence review.
- **G27** `PRM_CPU_MISMATCH` experiment / non-empty existing caller body.
- **M3 limits** (U-19 list above; U-20 blocked).
- **M2 residuals** no live truly-stuck-host run; high-contention queue-fairness not benchmarked.
- **G18** resolved as documented deviation (54 vs 35 commands).
- Closed in this delta: G3, G22, G29, G30, G31, G32, G33, G34, NF1–NF4, t48, t49 (with NF5). Earlier closed items (D1–D3, F1–F7, R1–R7, G4–G17, G19, G20, G23, G28) remain closed; the 622-test suite covers them.

## 5. New findings in the delta tree (documentation; none blocking)

- **NF5 — `TOKEN_REPLAYED` "message" over-claim (low/medium).** `docs/STATUS.md:55`, `docs/CHANGELOG.md:206-208` and `research/…/UPGRADE-BACKLOG.md:15` say the `TOKEN_REPLAYED` message now reads "preview token was already applied (used to the end)". True only for the catalog entry / a default `Gx3Error("TOKEN_REPLAYED")` (and the MCP unit test that constructs it). Every real refusal path overrides the message: `commit.py:497, 709, 775, 1031` build `Gx3Error(code, code.lower().replace("_", " "), stage="token", exit_code=EXIT_REFUSED)`, i.e. message `"token replayed"`. Probe this audit after a real apply→APPLIED→replay: `MESSAGE 'token replayed'`, `STR TOKEN_REPLAYED: token replayed — create a new preview and token; an APPLIED token cannot be reused` (only the remediation is the new catalog text). `tests/test_token_replay_message.py:131-170` checks only "create a new preview and token" + "APPLIED" on the pipeline path (`:158-162`) and the MCP test (`:88-102`) uses the default-constructed error, so the suite does not catch the mismatch. t49 flagged the override as out of scope; t46 integrated the unqualified wording. **Fix:** drop the message override in `commit.py` (let the catalog message surface) or qualify the docs ("catalog message/remediation …; pipeline refusals currently surface `TOKEN_REPLAYED: token replayed — <remediation>`").
- **NF6 — stale token wording in two older docs (low).** `docs/PITFALLS.md:74-78` §8 still says "preview → `TOKEN_REPLAYED` on reuse" and `docs/MIGRATION.md:30` "replay is `TOKEN_REPLAYED`", without the APPLIED condition now stated at `PITFALLS.md:405-420` §25 and `RECOVERY.md:198`. t49 flagged this to t46; §8 and MIGRATION were not updated. Fix: "reuse after APPLIED → `TOKEN_REPLAYED`; a consumed-but-not-applied retry is allowed while bindings hold".
- **NF7 — stale / missing pointers after this addendum (low).** `docs/STATUS.md:16`, `docs/STATUS.md:248` and `docs/UNSUPPORTED.md:271-272` still say the "t47 addendum is pending" — now delivered (this file). `docs/STATUS.md:39` still calls M1 "partial" with G32 closed; per §3 M1 is PASS (10/10) with the U-12b-partial disclosure — update or annotate. `docs/STATUS.md:38` M0 row lists only G1/G2 as reasons for partial and omits the M0-live #5 literal-"file equal" nuance that `STATUS.md:183-189` itself discloses.
- **O1 (info).** `docs/VERIFY.md:57` intermediate counts: 585 OK is evidenced in `tests/work/t43-offline/RESULT.md`; 614 OK exists in the t44 task output (team state), not as a standalone log file; 622 was re-measured in this audit.
- **O2 (info).** `setup` is not a parser command (54 commands, 54 unique); the G30 test records this and `COMMANDS.md` has no setup command.
- **O3 (info).** G34 `*_host.log` stdout captures remain 0 bytes (disclosed); the per-flow `.log` files carry the transcript.

## 6. Claimability statement (per proposal §6.1/§6.2)

- **M0-offline — complete / claimable (PASS).** 8/8 criteria; the 35→54 command count is the documented deviation (G18). Measured this audit: 622 tests OK, check_docs/caps/gen_capabilities green.
- **M0 (full) — NOT complete; claimable only as PARTIAL.** Blocking criteria: **G1** (visible-GUI coexistence not exercised) and **G2** (E0b/E0d decisions not in registry/policy). G3 and G22 are closed; if the team reads §6.2 M0-live #5's "file equal" as applying to save too, that clause is also partial (mid-save sha `3b6698f5…` → `fc3f5211…`; disclosed).
- **M1 — complete per the §6.2 M1 acceptance list; claimable as PASS (10/10) with disclosure.** The last open criterion (G32) is implemented + 9 tests + 9/9-fail negative control; replay after APPLIED still refused; verify-only/t39 intact; full suite green. Do **not** claim: a live retry-to-APPLIED run (offline only), U-12b Done (card remains `partial`: live sweep 13 read-only probes, not every capability), or independent evidence review / TH-EN sign-off (U-18, still open).
- **M2 — NOT complete; still PARTIAL.** Blocking: **G24** DSH MCP-client smoke; **G25** mutating MCP tools while U-12b partial; no live truly-stuck-host run; high-contention queue fairness not benchmarked; **G21 residual** (foreign pre-existing simulator live; host `0x1026`); **U-18** TH/EN reviewer sign-off + independent evidence review. G31 is closed.
- **M3 — not claimable.** U-19 partial/unblocked (open items above); U-20 blocked as designed (C4 hard-off). No M3 DONE.

**Bottom line:** after t43–t49 the tree is consistent with the 622-test suite, 130 valid receipts, caps 8/26/20/2, check_docs/caps/gen_capabilities green, and the t45 live artefacts (E0-LOGS, SIM-RECT, KILL-HOST) read from raw JSON. G32/G29/G30/G31/G33/G34/G22/G3 and NF1–NF4 are closed/verified; G3's mid-save sha change and G22's earlier unexplained shift are disclosed, not hidden. The only new over-claim is the `TOKEN_REPLAYED` "message" wording (NF5), documentation-only. **M0-offline PASS; M0 PARTIAL (G1, G2); M1 PASS (10/10, U-12b partial disclosed); M2 PARTIAL (G24, G25, G21 residual, stuck-host/fairness, U-18 sign-off); M3 U-19 partial/unblocked, U-20 blocked.**
