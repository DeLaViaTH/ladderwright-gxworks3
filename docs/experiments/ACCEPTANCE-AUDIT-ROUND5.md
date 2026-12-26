# Acceptance audit — round-5 snapshot (persisted from t11)

- **Audit date:** 2026-12-26 (checks run ~16:34–16:45 +07; receipt/tests state at that time)
- **Auditor:** acceptance-auditor (team gxw3-upgrade-round4), task t11; persisted to this file by task t22
- **Engine / version:** gxw3ctl **0.2.0** (Python 3.13.7); audit target GX Works3 via `GX3` OpenIF 35 (32-bit host); proposal **v2.1** (`D:\work\research\gxw3-upgrade\upgrade-proposal.md` §5.2 cards, §6.1–6.2, Appendix E) and `UPGRADE-BACKLOG.md`
- **Scope:** read-only audit of `D:\work\gxw3-control` (tool repo) against the proposal v2.1 Appendix E / milestone exit criteria / card acceptance lists, verified by opening actual test source, results JSON and receipts — never by trusting docs wording.
- **Read-only:** **no code changes, no repo file was edited** during the audit. Throwaway scripts were written under `%TEMP%` only. No live GX automation was started (one accidental hidden-host spawn happened via `doctor --offline` — see the Auditor note in §0; it closed cleanly and no GX/host process remains).
- **Freshness caveat:** these are findings **as of the time of the audit**. Later round-4 tasks (t15–t21) may close some of these gaps. The final `docs/STATUS.md` produced by the docs integrator (t6) is authoritative for current status; this file is the audit snapshot behind it.

---

## 0. Read-only checks executed (audit time 2026-12-26 ~16:34–16:45 +07)

| Check | Command | Result |
|---|---|---|
| Full offline suite | `& '.venv\Scripts\python.exe' -m unittest discover -s tests -t .` | `Ran 217 tests in 26.359s` / `OK` / exit 0 (includes `test_u19_helper.py`, `test_u19_live_shape.py`, `test_mcp_timeout.py`) |
| Docs drift guard | `& '.venv\Scripts\python.exe' tools\check_docs.py` | `{'ok': True, 'problems': []}`, exit 0 |
| Registry | `& '.venv\Scripts\python.exe' -m gxw3ctl caps --check` | `ok=true, problems=[]`, total 56: verified 8 / partial 26 / unverified 20 / blocked 2 / planned 0 (42 operation, 14 probe) |
| Receipt validity (throwaway script) | `receipts.validate_receipt` over `docs/experiments/receipts/*.json` | 116 receipts, 0 invalid |
| Selftest | `& '.venv\Scripts\python.exe' -m gxw3ctl selftest` | ok=true, 42 operations / 56 caps, checks non-empty, ids unique |
| Doctor (offline flag) | `& '.venv\Scripts\python.exe' -m gxw3ctl doctor --offline` | exit 0, 15 checks; **but it still spawned a hidden GX host** (defect D2) |

Auditor note (disclosure): `doctor --offline` is not offline. `gxw3ctl/doctor.py:120` defaults `check_openif=True` and the OpenIF block at `doctor.py:209-236` runs before `spawn_host` is consulted (`spawn_host=False` only appends a “skipped (offline mode)” row). My run therefore spawned a hidden host/OpenIF 35, closed it (`host.close()`), and `Get-Process` showed no GXW3/Gxw3Host left. No project was opened and no simulator/PLC was touched. I did not run any other live path.

## 1. Appendix E — M0 offline test list (17 enumerated items)

| # | Criterion (proposal) | Actual test / evidence | Verdict |
|---|---|---|---|
| 1 | `test_gate_import_errors_call_order` | `tests/test_m0_gate.py:53` (errors=1 → GX_IMPORT_ERRORS exit 3; no rebuild/save; receipt rejected) | PASS |
| 2 | `test_gate_presence_program_not_created` | `test_m0_gate.py:71` (PROGRAM_NOT_CREATED, no save) | PASS |
| 3 | `test_gate_noop_import_rejected` | `test_m0_gate.py:84` (NO_OP_IMPORT, no save) | PASS |
| 4 | `test_gate_comment_count_unchanged_fails` | `test_m0_gate.py:92` (COMMENT_COUNT_UNCHANGED, no save) | PASS |
| 5 | `test_gate_build_errors` | `test_m0_gate.py:106` (GX_BUILD_ERRORS; no save) | PASS |
| 6 | `test_preview_no_mutation_file_hash` | `test_m0_gate.py:157` (dry_run → preview, sha unchanged, no import/save, `file_unchanged` check) | PASS |
| 7 | `test_state_drift_rejected`; `test_state_hash_file_bytes_plus_flags` | drift: `test_m1_m2.py:77` (`test_token_state_mismatch_refuses`, no save, token not burned) + `test_m1_m2.py:676`; hash: `test_m0_gate.py:178` | PASS (name differs) |
| 8 | `test_backup_before_write_and_restore_byte_identical`; `test_backup_fail_aborts_before_host` | `test_m0_gate.py:189`; `test_m0_gate.py:200` (`BACKUP_FAILED`, `fake.calls == []`) | PASS |
| 9 | `test_no_window_layout_calls`; `test_simui_target_binding`; `test_download_default_gui_action_recorded` | `tests/test_policy_simui.py:26` (static regex over `gxw3ctl/*.py`, simui has `BM_CLICK`/`PostMessageW`, no MoveWindow/SetWindowPos/ShowWindow/taskkill); binding: `test_policy_simui.py:57,65,73,84,92,105` (wrong title/pid, ambiguous, missing button, rect change, no window); download: `test_policy_simui.py:134` (STOP/RESET/RUN clicks, `gui_actions`, receipt) + `:146` stop_sim=False no click | PASS (split across tests) |
| 10 | `test_attach_env_refused_before_host`; `test_attach_readonly_allowed`; `test_upload_project_disabled` | `test_m0_gate.py:317` (`GX3_ATTACH=1` → ATTACH_NOT_ALLOWED, `fake.calls` unchanged, audit refused line); `:344` (attach read-only OK, mutate refused); `:356` (upload_project → REAL_PLC_DISABLED, no host op) | PASS |
| 11 | `test_policy_op_coverage` | `test_m0_gate.py:364` (every public `Project` method in `policy.POLICIES`; every `MUTATING_METHODS` entry classified and exists) | PASS |
| 12 | `test_exit_codes` / `test_envelope_single_json` / `test_error_registry_mapping` | `test_m0_gate.py:401` (single-line JSON, exit 0 for validate), `:379` (15 GX codes mapped ≥10, unknown → UNKNOWN_GX_CODE, exit 2/3/124 asserted), `:338` (exit 1 OUTCOME_UNKNOWN); **255 (`EXIT_HOST_UNREACHABLE`, `errors.py:25`) never asserted; no matrix test** | PARTIAL |
| 13 | `test_receipt_schema_negative`; `test_receipt_immutable`; `test_audit_refused_before_host` | `test_m0_gate.py:297` (empty checks, bad outcome, bad leave_state, bad check), `:308` (duplicate write → RECEIPT_IMMUTABLE), `:317` | PASS |
| 14 | `test_caps_check_evidence_file`; `test_check_docs_commands_35` | caps negatives: `test_m0_gate.py:566,570,575,580` (verified w/o evidence, dup id, L1-only, bad sha) + `:559` green; docs: `test_selftest_and_check_docs` (`:591`) asserts `len(names) >= 54` and required names; `tools/check_docs.py` compares COMMANDS.md ↔ parser. Parser has **54** commands, not 35 | PARTIAL / spec deviation (35→54) |
| 15 | `test_fake_host_contract`; `test_parser_commands`; `test_fingerprint_synthetic`; `test_path_canonicalization` | `test_policy_simui.py:215` (transcript keys for info/open/flags/export/rebuild/close), `test_m0_gate.py:275` (UNC/`\\?\`/OneDrive refused, canonical path), `test_policy_simui.py:186,200` (synthetic zip, progress-only, not-a-zip). No `test_parser_commands`: only `len>=54` + required names (`test_m0_gate.py:591-600`) | PARTIAL |
| 16 | `test_no_auto_retry_after_outcome_unknown`; `test_host_close_own_pid_only`; `test_kill_mid_save_fake` | no-retry: `test_validators_v2.py:223` (outcome_unknown stops loop at round 1); host close: `test_m0_gate.py:415` (static: no taskkill, `self._proc.kill()`, shutdown); kill/save: `test_m0_gate.py:331` (save_fails → OUTCOME_UNKNOWN exit 1, file sha unchanged, save_count 1). **No lock-released / no-orphan assertion; no import-kill test** | PARTIAL |
| 17 | `test_fb_call_policy_scope_ladder_only`; `test_validator_severity_gating` | `test_validators_v2.py:651` (same-import FBCALL list error; ST FB path builds); `:116` (unverified rules warning, proven rules error, E1/E4a/E2/E2b sources) | PASS |

## 2. §6.2 Milestone exit criteria

### M0-offline (8)
| # | Criterion | Evidence | Verdict |
|---|---|---|---|
| 1 | unittest ≥46 incl. Appendix E, no GX | 217 tests OK; Appendix E mapped above | PASS |
| 2 | fake host gate: errors/no-op/comment/build | `test_m0_gate.py:53,71,84,92,106,114` | PASS |
| 3 | policy: ATTACH refuse before host; download simui+gui_action; stop_sim=False no click; upload/real DL/UL/SLMP → REAL_PLC_DISABLED; ephemeral owner; static layout guard; attach read-only | `test_m0_gate.py:317,344,356`; `test_policy_simui.py:26,134,146,153,162`; `test_toolchain.py:417-455`; SLMP + `set_run_status` only policy-table (`policy.py:130,135-137`), untested | PARTIAL |
| 4 | state_hash; preview record fields; dry-run; backup mkdir/write; no_change no save; path canonicalization; canonical hash separate | `test_m0_gate.py:157,178,189,200,275`; preview record fields verified in `data/M1-acceptance-results.json:10-35`; NO_CHANGE paths (`commit.py:457,688`) untested; canonical hash `test_toolchain.py:352-385` | PARTIAL |
| 5 | caps --json seed; caps --check negatives; check_docs 35; README banner | caps --check green; `test_m0_gate.py:566-580`; `README.md:3,10` + `tools/check_docs.py` green; 54 commands (not 35) | PARTIAL (35→54) |
| 6 | receipt schema negatives; immutable; audit refused before host; envelope single JSON; exit-code matrix; error mapping | `test_m0_gate.py:297,308,317,401,379`; 116/116 live receipts validate; exit 255 & “no `ERROR:` string” untested | PARTIAL |
| 7 | parser command count = 35 + new expected list; fake-host transcript contract | `test_m0_gate.py:591-600` (only ≥54 + required); `test_policy_simui.py:215`; `tools/check_docs.py` docs↔parser | PARTIAL |
| 8 | fake-host kill mid-import → file equal, lock released, no orphan | `test_host_death_is_outcome_unknown` covers file-equal + outcome_unknown on **save**; lock release/no-orphan not asserted; host-close only static (`test_m0_gate.py:415`) | PARTIAL |

### M0-live (7)
| # | Criterion | Evidence | Verdict |
|---|---|---|---|
| 1 | E0 baseline + cold reopen + open side effect + coexistence + fingerprint → E0.md + receipts | `docs/experiments/E0.md` result table; `data/E0-results.json` (E0a/E0b/E0b_kill_after/E0d_hidden/E0e/E0f); receipt `E0-save-…json` (committed, cold ok=true diff=equal, steps preflight/save/cold_reopen). **Visible-GUI coexistence not exercised** (`E0.md:43`, `E0-results.json:211`); decisions not in registry/policy (registry has no coexist/visible entries) | PARTIAL |
| 2 | bad payload → sha same + exit 3 + leave_state + recover; good → committed/cold equal; original byte-identical | `data/E1-E4a-results.json` E4a.bad_comment: GX_IMPORT_FAILED exit 3, rc 6403, errors 136, sha before==after, file_unchanged true, flags compiled=false/modified=true; receipt `E4a-bad-…json` (rejected, rejected steps preflight+import); `recover-20261226T082448Z-1a3242.json`; `E4a-write-ladder-…json` committed/cold equal; `M1-acceptance-results.json:162-163` sample_untouched true | PASS |
| 3 | dry-run leaves sha/flags; apply backup+receipt; publish original changed + backup original + hash; original byte-identical before publish; apply twice diff empty | `M1-acceptance-results.json`: preview file_unchanged true (but preview receipt was overwritten — D1); apply committed; publish backup_sha_matches_original true, published_equals_work_copy true, target sha changed; restore byte-identical; **apply twice = replay refused, not idempotent re-apply** (`M1-acceptance-results.json:119-123`); no "idempot" anywhere in tests/code | PARTIAL |
| 4 | download sim RUN → simui STOP + gui_action; stop_sim=False no click; window rect/flags unchanged; write_devices ephemeral + readback; RUN/STOP/RESET via simui; UIA needs `--allow-gui-fallback` | `data/SIM-live-results.json` (sim_start, buttons, write_devices {M10:1,D100:1234} readback, stop/run/reset clicks, download stop gui_action, sim_stop, no windows after, copy sha unchanged); `SIM-M0-LIVE.md:43` **window rect moved [1147,1181,1417,1440]→[1149,1176,1419,1435] between steps**; stop_sim=False only offline (`test_policy_simui.py:146`); `--allow-gui-fallback` opt-in has no test and no driven path | PARTIAL |
| 5 | kill host mid import/save → file equal/outcome_unknown; no orphan; lock released; no auto-retry | Live not run (`E0.md:60`, `STATUS.md:150`); offline `test_m0_gate.py:331` (save-fail, file equal, outcome_unknown); no lock/orphan assertion; no-retry only at validator loop | PARTIAL |
| 6 | E1/E4a decisions; caps promote only with receipt; README banner + claims map | `E1.md`/`E4a.md` Decision; registry 8 promoted entries each with evidence file + `caps --check` green; `README.md:3-16` claims marker checked | PASS (reviewer = “self-review”, see notes) |
| 7 | backup fail (read-only dir) → abort; receipt write fail → envelope + exit 1 + mutation_completed; locked original → refuse | backup fail `test_m0_gate.py:200`; receipt write-fail branch `gxw3ctl/receipts.py:151` **untested** (`test_receipt_immutable_and_write_failure` tests only the duplicate); locked project not tested (path_problems covers UNC/OneDrive only, `test_m0_gate.py:275-281`) | PARTIAL |

### M1 (proposal §6.2 + exit criteria)
| Criterion | Evidence | Verdict |
|---|---|---|
| validators fixtures pos/neg/rule; severity gating; code/fix; native→fix ≥5; loop | `test_validators_v2.py` (RuleRegistry, 20+ rules, pos/neg per rule, 12 native codes, loop incl. outcome_unknown, cap 3); `test_validators_v3.py` (0x1AA0 catalog, mnemonic labels, block precheck) | PASS |
| ladder round-trip/golden/comment placement/empty body/ST FB/--flat | `test_m1_m2.py:351`; E4a live write_ladder (committed, 14/14 checks, readback exact); `test_validators_v2.py:449`; `test_toolchain.py:125`; **`--flat` CLI untested** | PARTIAL |
| comments merge/readback/explicit remove/Z reject/diff/abort count<expected | `test_m1_m2.py:304,329,337`; E4a live: count 2919 before/after, D100 present, SM0 absent, Z0 refused pre-host sha unchanged (`data/E1-E4a-results.json` E4a); abort path (COMMENT_ENTRY_LOST) only success-path tested | PARTIAL |
| diff v2: comment change, POU change, identical, deterministic, --area, canonical hash, raw hash separate | `test_m0_gate.py:447,467`; `test_m1_m2.py:337-349`; `test_toolchain.py:340-403`; E0.md:51 records raw export vs canonical separation | PASS |
| transaction state machine + publish + failure semantics | `test_m1_m2.py:51-108` (preview→token→apply→consume; replay; state mismatch; wrong kind), `:111-196` (consent, uncommitted, backup+hash, reverify failure keeps original, restore); live `M1-acceptance-results.json` | PASS (idempotent re-apply missing → PARTIAL for that item) |
| token negatives expired/replay/wrong kind/wrong target/not-burn | `test_m0_gate.py:239,266`; `test_m1_m2.py:77,97,655-694`. **Retry-until-APPLIED (consumed≠applied) not really tested** — dead assertion at `test_m0_gate.py:264` (`assertIsNone(... if False else None)`) | PARTIAL |
| evidence sweep receipts / no auto-promote / caps --check after promote / R-1 shuffle+seed | `test_m1_m2.py:255-295` (evidence run never auto-promotes; write cap needs L4; tamper → sha fail; promote → check_registry []); `:634` (sweep(12345) twice, same_order, leak_free, seed in receipt); `tools/evidence_sweep.py` offline 12 probes | PASS (live sweep not automated — disclosed) |
| doctor full; selftest | doctor has full checks (ran 15 OK incl. host spawn), but no doctor tests, `--offline` mislabeled (D2); selftest works (I ran it) but no unit test invokes it | PARTIAL |
| E2/E4b/E5 decisions | `E2.md`, `E2b.md`, `E4b.md`, `E5.md` all have Result/Conclusion/Confidence/Decision (`check_docs.py` enforces headings); raw results JSONs match (`E2-results.json`, `E2b … D0_after_run {D0:7,M0:1}`, `E5-results.json` SD203 0/2, SM403 1/0, SD200 0/1, SD0=0, K4X0 refused; E4b-results.json) | PASS |
| M1 live acceptance (copy→preview→token apply→publish→restore) | `data/M1-acceptance-results.json` + receipts `M1-apply/publish/restore` (committed/rolled_back, hashes); preview record only in results JSON (D1) | PASS except idempotency item |

### M2 (§6.2 + exit criteria)
| Criterion | Evidence | Verdict |
|---|---|---|
| session 5 calls / timeout / lock / orphan / cross-target | live 5 calls one host (`data/SESSION-MCP-live-results.json` calls 5, host_pid_stable true, 155359); timeout live tiny-timeout (`SESSION-TIMEOUT-live-results.json` HOST_TIMEOUT 124, outcome_unknown, leave_state unknown, ping 15.6 ms, list 1.0 ms, late recovery 12.79 s, committed receipt cold equal, 366 pings max 26.4 ms, 6 reader clients ok); orphan live (`SESSION-orphan-restart-results.json` stale_daemon 10940, orphan_sessions, stale_locks, cleanup); offline hung op `test_m1_m2.py:839`, cross-target `:872`, lock `:447`, orphan registry `:896,908`; **never a truly stuck host; lock/writer contention not live-hammered** (disclosed) | PASS with documented limits |
| MCP tools/list + session tools + read-only first + param override ≥1 check + kind≠operation hidden + refusal isError + timeout + no COM + DSH client smoke | offline `test_m1_m2.py:568-630,697-791`; timeout `test_mcp_timeout.py` (6 tests, now offline); live smoke 24 tools, refusals isError, forced preview, token+run_dir committed, token consumed (`SESSION-MCP-LIVE.md:87-101`). **Param override is blocked/dropped, not “changes ≥1 check”** (`test_m1_m2.py:601-616`); live smoke used a direct JSON-RPC child, not the DSH MCP client; MCP timeout not live; mutating tools enabled while U-12b is Partial | PARTIAL |
| offline reader sample/synthetic/schema guard/no write/deterministic/offline_verify | `test_m1_m2.py:393,416,424` (synthetic sections, schema guard, sample deterministic + sha unchanged, >1000 comment rows); `offline_verify` present in receipts (`E0-save`, session receipts); LabelData/LDDB layouts unverified (disclosed) | PASS |
| sim contract E5 (+U-14) | `E5.md` + `E5-results.json` both parts: start-without-download, state reads, X0 bit name → M0, K4X0 refused pre-host, SIMULATOR.md; see U-14 gaps | PASS core |
| docs/migration/check_docs | check_docs green; COMMANDS.md ↔ parser 54; MIGRATION.md old→new table; **no changelog, no call-site inventory, no provenance, several U-18 docs absent** | PARTIAL |

## 3. Card Verification/Acceptance items (M0–M2; M3 conditional)

| Card | Acceptance items → verdict / evidence |
|---|---|
| **U-00** | E0 tables + cold reopen + open side-effect + coexistence + fingerprint + path + raw data ✓ (`E0.md`, `E0-results.json`); no original/PLC/GUI ✓ (boundary `E0.md:11`, sample sha unchanged); every flow pass/fail/unknown ✓ (table); decisions for E0b/E0d in registry/policy ✗ (only E0.md Decision; registry has no coexist/visible); visible-GUI coexistence ✗; GX3_ATTACH default → ATTACH_NOT_ALLOWED covered by offline tests, not E0 live. **PARTIAL** |
| **U-01** | 1–5 ✓ (`test_m0_gate.py:53,71,84,92,106`; E4a good/bad live, recover); 6 kill mid-import/save → file equal / outcome_unknown / lock / no orphan / no retry: offline save-fail only, live not run, lock+orphan not asserted → PARTIAL; 7 dry-run ✓, no_change → no save untested → PARTIAL; 8 publish ✓ live+tests, idempotent re-apply ✗; 9 backup fail ✓, receipt write fail untested, host death ✓. **PARTIAL** |
| **U-02** | M0 preview no mutation/no import ✓; drift reject ✓; backup+restore byte-identical ✓ (live + `test_m0_gate.py:189`); backup fail abort ✓; locked path untested; no_change no save untested; state_hash=file+flags ✓. M1 expired/replay/wrong kind/wrong target ✓; validation fail not burn ✓; consumed≠applied retry untested; canonical hash stable ✓; raw hash separate ✓. **PARTIAL** |
| **U-03** | ≥10 GX codes ✓ (15 pairs, `test_m0_gate.py:379`); unknown → UNKNOWN_GX_CODE ✓; `--json` single object ✓; exit codes partial (0/1/2/3/124 asserted, 255 never, no matrix); “no `ERROR:` string” untested. **PARTIAL** |
| **U-04** | (1) static layout guard ✓ (`test_policy_simui.py:26`) ; (2) download default simui+gui_action ✓ `:134`, stop_sim=False ✓ `:146`; (3) simui RUN/STOP/RESET ✓ live+offline, wrong PID/title/button ✓ `:57-110`; (4) `--allow-gui-fallback` required for new GUI/UIA path ✗ (policy/error only, no test, no path); (5) ATTACH refuse before host ✓ `test_m0_gate.py:317`, read-only attach ✓ `:344`; (6) write_devices real/unknown/foreign refuse — allowlist/readback ✓, foreign/real untested; (7) upload_project/download/upload ✓, SLMP/set_run_status untested; (8) host close own PID — static only; (9) audit refused + gui_action lines ✓; (10) window rect/flags unchanged — SIM rect moved a few px, click-level checks passed. **PARTIAL→ (not clean Done)** |
| **U-05** | docstring command ✓ (217 tests); components green; `tools/offline_ci.ps1` not executed by me (runs tests+docs+caps+sweep); ≥15 new + Appendix E ✓; contract test ✓; probes not in CI ✓; check_docs 35 → 54. **PASS w/ deviation** |
| **U-06** | schema negatives ✓; receipts on save/apply/download/refuse ✓ (116 valid: apply_xml 35 committed/12 rejected, save 4, download 2, write_devices 9, …); artifacts referenced ✓; immutable ✓; audit refused ✓; steps[] import/rebuild/save/cold_reopen ✓ (`E4a-write-ladder`); no-secrets not asserted; preview record not immutable (D1). **PASS w/ caveat** |
| **U-07** | 54 commands documented + parser-checked ✓; `--json` single ✓; help/remediation present; dispatch fake only for `validate`; no offline tests for `verify`/`recover`/`save-as`/`rename-object`/`delete-object`/`change-plc-type`/`monitor`; M2 items present. **PARTIAL** |
| **U-08** | see M1 validators row; Status “Partial” honest. **PARTIAL** |
| **U-09** | round-trip ✓; placement ✓; empty body ✓; golden payload live ✓ (E4a-write-ladder); ST FB regression ✓ (`test_toolchain.py:125`); `--flat` untested. **PARTIAL (minor)** |
| **U-10** | merge preserves ✓; explicit remove only listed ✓; Z0 pre-host ✓; diff added/removed/changed ✓; live copy 1 entry readback ✓ (E4a counts/D100/SM0); abort count<expected negative test missing. **PASS w/ caveat** |
| **U-11** | comment change ✓; POU change ✓; identical ✓; deterministic ✓; `--area comments` ✓; canonical stable ✓; raw hash separate ✓ (E0 note). **PASS** |
| **U-12a** | caps --json/--check ✓ (I ran); negatives ✓ 4 tests; README banner+claims ✓; check_docs 54 (not 35); doctor exits non-zero on bad env ✗ (no test); doctor checks present; `--offline` bug D2. **PARTIAL** |
| **U-12b** | selftest works, untested in suite; evidence run/verify/promote ✓, no auto-promote ✓, L4 rule ✓; sweep offline receipt + seed/order/leak ✓; docs/VERIFY.md run history absent; live sweep not automated; doctor full not re-run/tested. **PARTIAL (as claimed)** |
| **U-13** | E1 factors ✓; E2 causal factor ✓; E4a receipt ✓; E5 verdict ✓; E4b optional ✓; E2b extra ✓; no original/PLC/GUI ✓; docs have Result/Conclusion/Confidence/Decision ✓ — “factors” section only in E0/E1/E2b (E4a/E4b/E5 lack one). **PASS (minor)** |
| **U-14** | unit `stimulate`/`plc_state` ✗ (no such functions; policy.py:126 only); live M write+readback ✓ (SIM); X bit result ✓ (E5); SD203/SM403 track RUN/STOP ✓; foreign sim refuse — download/upload offline ✓, write_devices/live ✗; already_simulating — wrapper `already=true` only, host 0x1026 ✗; simui clicks ✓ + no layout change static/click-level, rect moved between steps; no download default ✓; docs+registry ✓ (caps stay partial). **PARTIAL (STATUS “Done” over-claims)** |
| **U-15** | sample+synthetic ✓; deterministic ✓; schema guard ✓; offline_verify in receipts ✓; no write ✓; LabelData/LDDB unverified (disclosed). **PASS (scope)** |
| **U-16** | N=5 one host ✓ live; hung op 124/leave_state ✓ offline + live tiny-timeout (not stuck) → PARTIAL; lock writer-2 ✓ offline only; no orphan ✓ live+offline; cross-target ✓ live+offline; restart orphan ✓ live+offline; CLI with/without daemon — with daemon live, without = host-per-call M0 tests, no explicit CLI test; close-in-finally — code `finally` (`session.py:356,399,523,644`), untested. **PARTIAL** |
| **U-17** | handshake/tools/list ✓ offline+live (24 tools); session tools ✓; read structured ✓; refusal isError ✓; mutating two-step✓; session_id required ✓; cross-target ✓; kind≠operation hidden ✓; param override ≥1 check ✗ (blocked/dropped instead); timeout offline ✓/live ✗; no COM ✓ (by inspection); DSH-client smoke ✗ (direct JSON-RPC child); “mutating only after U-12b” violated (U-12b Partial). **PARTIAL** |
| **U-18** | check_docs green ✓; claims/ids ✓; command table vs parser ✓; PITFALLS 20 sections with experiment refs ✓; MIGRATION old→new ✓; migration inventory count/list ✗; provenance per item ✗; TH/EN review ✗; CHANGELOG ✗; docs/CAPABILITIES.md, UNSUPPORTED.md, RECIPES.md, RECOVERY.md, VERIFY.md, provenance.md, AGENTS.md/SKILL.md absent. **PARTIAL (STATUS “full Done” over-claims)** |
| **U-19** | E1 factors ✓; E2 same-import 6403/136 + staged 0 + pin walker + cold reopen ✓; E2b FUN path ✓ (`E2b.md`, `two_stage_fb` L4, D0=7); golden tests ✓ (`test_u19_helper.py`, `test_u19_live_shape.py`); helper `add_st_pou_with_caller` present (`api.py:1107`); round-4 raw live run `tests/work/live_u19/results.json` (stamp 20261226T162800, 6 cases all committed: fb_int_pins D0=7, fb_multi_instance D0=30/D1=70, fun_bool_pin D0=22, fun_st_caller/plain/same_import committed; E2c receipts copied) not yet in STATUS/backlog and no E2c.md; PRM CPU mismatch `PRM_CPU_MISMATCH` only catalog/hint (`errors.py:233`, `validators.py:240`) — no test; non-empty existing caller body still open. **PARTIAL / conditional-unblocked** |
| **U-20** | Blocked honestly: no bench/operator; C4 hard-off verified (`REAL_PLC_DISABLED` tests, policy C4); registry `transfer.real_plc`/`slmp.real` blocked; approval-digest tests N/A until unblocked; no hardware claims. **BLOCKED (as designed)** |

## 4. Explicit GAP list (criterion with no / only partial evidence)

- **G1** E0 visible-GUI coexistence (U-00 E0d): only hidden/hidden (`E0-results.json:205-212`); also E0d “project A still usable / no foreground change” unverified.
- **G2** E0b/E0d decisions not recorded in registry/policy (U-00 acceptance) — registry contains no coexistence/visible entries.
- **G3** Live kill of host mid-import / mid-save (M0-live #5, U-01 acc. 6): not run; E0 killed only after a raw save (`E0.md:28,60`).
- **G4** Offline host-death test asserts only file-equal + outcome_unknown; lock released and no orphan after host death are not asserted (M0-offline #8, App E #16).
- **G5** No host/commit-level “no auto-retry after outcome_unknown” test (only validator loop `test_validators_v2.py:223`).
- **G6** `no_change → no save` (U-01 acc. 7, U-02 M0) not directly tested; NO_CHANGE branches (`commit.py:457,688`) uncovered.
- **G7** Idempotent re-apply “apply twice diff empty” (U-01 acc. 8, M0-live #3) not evidenced; the live flow refused the replay instead (`M1-acceptance-results.json:119-123`); no “idempot” in code/tests.
- **G8** Receipt write failure → envelope + exit 1 + `mutation_completed` (U-01 acc. 9, M0-live #7): branch exists (`receipts.py:151`) but `test_receipt_immutable_and_write_failure` only tests the duplicate-write case (`test_m0_gate.py:308-315`).
- **G9** Locked original / locked path refusal (U-02 M0, M0-live #7): only UNC/`\\?\`/OneDrive in `state.path_problems` (`test_m0_gate.py:275-281`); `PROJECT_LOCKED` tested only at session lock level (`test_m1_m2.py:447`).
- **G10** `--allow-gui-fallback` required for a new GUI/UIA path (U-04 acc. 4): policy C5 row (`policy.py:145`) + error (`errors.py:69`), no test, no path exercised.
- **G11** SLMP and `set_run_status` → `REAL_PLC_DISABLED` (U-04 acc. 7): policy table only (`policy.py:130,135-137`); no test.
- **G12** `write_devices` on real / unknown / foreign simulator (U-04 acc. 6): allowlist + readback tested (`test_policy_simui.py:162`); foreign/real refusal for write_devices untested.
- **G13** Doctor: no test that it exits non-zero on a bad env (non-ASCII path / missing host) (U-12a acc.); no doctor tests at all; `doctor --offline` still spawns a host (D2) so no true offline-doctor evidence.
- **G14** Selftest: works when run (42 ops / 56 caps), but no unit test invokes `selftest`; only command-name check (`test_m0_gate.py:591-600`).
- **G15** U-12b run history (`docs/VERIFY.md`) absent; live evidence sweep not automated (disclosed `STATUS.md:60`).
- **G16** Exit-code matrix: 255 never asserted; no matrix test (App E #12, U-03, M0-offline #6).
- **G17** `test_parser_commands` (App E #15) absent; expected-command-list equality not asserted (only `len>=54` + required names); check_docs compares docs↔parser, not count 35.
- **G18** `check_docs` command count is 54, not the 35 in App E #14 / U-05 / U-12a acceptance (deviation, not a defect; docs guard drift).
- **G19** `read-ladder --flat` compatibility (U-09 acc.) not tested (no test uses the CLI flag).
- **G20** Device comments “abort when count < expected / no entry loss” (U-10 acc.): `verify_comments` exercised only on the success path (`test_m1_m2.py:324`); no negative test of `COMMENT_ENTRY_LOST`.
- **G21** U-14 `stimulate()` / `plc_state()` helpers absent; foreign simulator and `already_simulating` (host `0x1026`) not exercised (`E5.md:80-82`).
- **G22** Window-layout invariance live: SIM window rect changed a few px between recorded steps (`SIM-live-results.json:23-27` vs `:179-184`; `SIM-M0-LIVE.md:43`); each click’s own rect check passed, but “window rect unchanged” is not strictly evidenced.
- **G23** MCP “param override changes ≥1 check” (U-17 acc.) not implemented as written — overrides are dropped (`test_m1_m2.py:601-616`); no check-change test.
- **G24** MCP live smoke used a direct JSON-RPC child, not the DSH MCP client (U-17 “smoke with DSH MCP client (manual)”); MCP timeout only offline (live not exercised).
- **G25** MCP mutating tools enabled although U-12b is Partial (U-17 “mutating tools enabled only after U-12b”).
- **G26** U-18 deliverables absent: CHANGELOG, call-site inventory (count/list top sites), provenance per item, docs/CAPABILITIES.md, UNSUPPORTED.md, RECIPES.md, RECOVERY.md, VERIFY.md, AGENTS.md/SKILL.md; TH/EN review not evidenced.
- **G27** U-19 `PRM_CPU_MISMATCH`: only catalog entry (`errors.py:233`) + hint (`validators.py:240`) for `0xA00E`; no test/experiment of an actual CPU mismatch. Non-empty existing caller body still not exercised.
- **G28** U-19 round-4 live evidence (stamp `20261226T162800`) not integrated: no `docs/experiments/E2c.md`, no STATUS/backlog row, no registry evidence (raw `tests/work/live_u19/results.json` + `E2c-*` receipts exist and check out).
- **G29** U-03 “no `ERROR:` string from tool layer” not asserted by any test.
- **G30** U-07: no CLI dispatch tests beyond `validate`; `verify`, `recover`, `save-as`, `rename-object`, `delete-object`, `change-plc-type`, `monitor` have no offline tests.
- **G31** U-16 “close in finally” and explicit “CLI works with/without daemon”: code has `finally` blocks, no test; no-daemon path only indirect.
- **G32** U-02 “retry allowed until APPLIED (consumed ≠ applied)”: dead assertion at `test_m0_gate.py:264`; no real test.
- **G33** U-13 “factors” section: present in E0/E1/E2b, absent in E4a/E4b/E5 docs.
- **G34** E0 “raw log” per flow: only aggregated `E0-results.json`, no per-flow log files.

## 5. Over-claims / unsupported or stale Status lines (with file:line)

Claims the evidence does not support as of the audit:

| # | file:line | Claim | Actual / why |
|---|---|---|---|
| 1 | `docs/STATUS.md:47` | U-12a **Done**, incl. “`doctor --offline` exit 0 on this machine” | `--offline` spawns a hidden host (D2); no bad-env/non-ASCII test; doctor has no tests. Same claim in `UPGRADE-BACKLOG.md:38`. |
| 2 | `docs/STATUS.md:73` | U-18 “full **Done (docs)** … migration inventory” | No inventory count/list, no changelog, no provenance, 7 card docs absent (G26). `UPGRADE-BACKLOG.md:55` same. |
| 3 | `docs/STATUS.md:49` | U-18 M0 part **Done** | M0 deliverable “changelog” does not exist in the repo. |
| 4 | `docs/STATUS.md:69`, `UPGRADE-BACKLOG.md:51` | U-14 **Done (live)** | Card acceptance “unit `stimulate`/`plc_state` (fake host)” has no such API; foreign-sim / `already_simulating` not exercised. |
| 5 | `UPGRADE-BACKLOG.md:35` | U-04 “Partial→**Done** … window rect passed for the covered flows” | SIM rect moved (G22); `--allow-gui-fallback` (G10), SLMP/`set_run_status` (G11) untested. |
| 6 | `UPGRADE-BACKLOG.md:32` / `:33` / `:34` | U-01/U-02/U-03 **Done** | kill/lock/orphan (G3,G4), receipt-write-fail (G8), locked path (G9), no_change (G6), idempotency (G7), retry-to-APPLIED (G32), exit 255 (G16), no-`ERROR:` (G29) unsupported. |
| 7 | `docs/STATUS.md:62` | “M1 live acceptance **Passed**” | “apply twice diff empty (idempotent)” item not evidenced; the replay was refused instead. |
| 8 | `docs/STATUS.md:111` + `docs/STATUS.md:62` | Copied `M1-preview-20261226T152544.json` is a preview receipt | It is the `TOKEN_REPLAYED` rejected record (run `20261226T082609Z-6e7386`, identical to `tests/work/live_m1/20261226T152544/run_tx/preview_receipt.json`); the preview record survives only in `data/M1-acceptance-results.json:5-36`. |
| 9 | `docs/STATUS.md:25` / `:26` | Milestone Overall “**met for the listed flows**” | Hedged, but the enumerated §6.2 exit criteria are not all evidenced (this GAP list); honest label should be “partial”. |
| 10 | `UPGRADE-BACKLOG.md:13` | “verified **7**/56 (`project.save` … `ladder.fb_call`)” | Registry / README claims marker / `caps --check` say **8** verified incl. `two_stage_fb`; contradicts `:17` (“verified 8”). |
| 11 | `UPGRADE-BACKLOG.md:13`, `:15`/`:36`, `docs/STATUS.md:43,45` | “128 tests” | Actual suite is **217** tests OK. (Stale, understates.) |
| 12 | `docs/STATUS.md:46`, `UPGRADE-BACKLOG.md:19` | “46 live receipts” | `docs/experiments/receipts/` has **116**, all validating. (Stale.) |
| 13 | `docs/STATUS.md:71-72`, `UPGRADE-BACKLOG.md:54` | “MCP timeout pass-through NOT exercised” | Now has 6 offline tests in `tests/test_mcp_timeout.py` (16:28); only the live MCP call is unexercised. (Stale understatement.) |
| 14 | `docs/STATUS.md:80`, `UPGRADE-BACKLOG.md:61` | U-19 “Remaining: INT-wired FB inputs with MOV, multi-instance, FUN with BOOL/EN-ENO …, ST caller `F_Add(...)`, … a one-call API helper” | Stale — `add_st_pou_with_caller` (`gxw3ctl/api.py:1107`) and the round-4 live run (`20261226T162800`: `fb_int_pins`, `fb_multi_instance`, `fun_bool_pin`, `fun_st_caller`, `fun_st_caller_plain`, `fun_st_same_import` all committed with cold reopen equal + sim reads) cover these; STATUS/backlog/E2c doc not updated (G28). (Understatement, not over-claim.) |
| 15 | `docs/experiments/SESSION-MCP-LIVE.md:138-145` | Decision still says hung-op / cross-target / MCP forced-preview “remain open” | Superseded by its own round 3/4 sections (`:87-169`). (Stale.) |
| 16 | `docs/experiments/SESSION-MCP-LIVE.md:169`, `SESSION-TIMEOUT-LIVE.md:110` | “128 tests” | Stale; actual 217. |
| 17 | `tests/test_m0_gate.py:3-4` | Docstring cites `test_registry_docs.py` | That file does not exist (registry tests are in this file). (Stale docstring.) |

Reviewer caveat: all 8 `registry/evidence/*.json` files carry `"reviewer": "self-review: receipt+cold_reopen…"`; `caps --check` verifies receipt sha/run_id/outcome/cold_reopen but is not an independent review (proposal §3.7 trust note). Not an over-claim, a limitation.

## 6. Other defects found (code/evidence integrity)

- **D1 — preview artifacts are not append-only / mislabeled receipt.** In `gxw3ctl/commit.py`, `run_xml_change` runs preflight and writes `preview.json` (`commit.py:755-760, 834`) *before* `validate_token` (`commit.py:866`); a refused replay writes `preview_receipt.json` again (`commit.py:875`). Live consequence: in `tests/work/live_m1/20261226T152544/run_tx/`, the original preview record (run `20261226T082552Z-17668a`, token matches `token.json`) was overwritten by the replay attempt (run `20261226T082609Z-6e7386`, `dry_run:false`, `recover_note: TOKEN_REPLAYED`); the copied “M1-preview” receipt is that rejected record. The preview evidence exists only in `data/M1-acceptance-results.json`.
- **D2 — `doctor --offline` still spawns a hidden GX host.** `gxw3ctl/doctor.py:120` (`check_openif=True` default) and `:209-236`: the OpenIF block runs regardless of `spawn_host`; `spawn_host=False` only appends a “skipped (offline mode)” check. Observed: doctor printed “host started; OpenIF 35, 32-bit” then “skipped (offline mode)”. This contradicts the CLI help “`--offline` skips host spawn” (`__main__.py:984`) and the STATUS wording “doctor offline”. It also means `doctor --offline` can collide with the single-instance host owned by live-operator. (No test covers doctor.)
- **D3 — `tests/test_m0_gate.py:264`** is a dead assertion (`assertIsNone(... if False else None)`), so the “validation failure does not consume token” case is partly vacuous (the real check at `:266` is fine).

## 7. Honest verdict per milestone

- **M0 — Trust floor: SUBSTANTIALLY MET, NOT FULLY CLOSED (PARTIAL).** Offline suite (217 OK, check_docs green, caps --check green, 116 receipts valid) and the live core (E0 hidden, E1, E4a good/bad/merge/Z0, save cold reopen, M1 preview→apply→publish→restore, SIM flow, E5) are evidenced by real results/receipts. It is not a clean M0 pass under §6.2: visible-GUI coexistence (G1), live kill-mid-save + lock/orphan (G3,G4), idempotent re-apply (G7), receipt-write-fail (G8), locked path (G9), `--allow-gui-fallback` (G10), SLMP/set_run_status (G11), window-rect invariance (G22), exit-code 255 (G16), doctor bad-env (G13), and the 35→54 command-count deviation (G18) remain unevidenced.
- **M1 — Authoring truth: PARTIAL.** Validators v2 (pos/neg, severity gating, native→fix, loop), ladder model + E4a golden live, comments merge/readback/remove/Z0 + E4b, diff v2, transaction/publish/restore + token negatives are well evidenced. Open: U-08/U-12b remain Partial; doctor full/selftest untested (G13,G14), no run history (G15), idempotent re-apply (G7), retry-until-APPLIED (G32), comments-abort negative (G20), `--flat` (G19), live sweep not automated. “M1 live acceptance passed” holds for the run copy→preview→apply→publish→restore flow only.
- **M2 — Surface & evidence: PARTIAL (as STATUS says).** Daemon/session single-host 5-call live, timeout 124/leave_state unknown (tiny timeout, not a stuck host), in-flight ping/list, late recovery, orphan restart, cross-target refusal, MCP 24-tool live smoke, forced two-step preview→token live, offline reader tests, E5 sim contract are real. Open: truly stuck host, writer contention, MCP param-override semantics (G23), MCP timeout live (G24), DSH-client smoke (G24), U-18 docs/migration inventory/provenance (G26), mutating MCP before U-12b (G25), doctor (G13).
- **M3 — Frontier (conditional): U-19 partially verified / U-20 blocked as designed.** U-19 staged FB (`ladder.fb_call` L4) and FUN (`two_stage_fb` L4) are verified live with receipts; round-4 raw evidence (`20261226T162800`) shows INT-wired FB pins, multi-instance, FUN BOOL pin and ST callers (incl. same-import ST caller) committing with cold-reopen equal and sim reads, and the helper `add_st_pou_with_caller` now exists — but that evidence is not yet documented (no E2c.md, STATUS/backlog stale, G28), `PRM_CPU_MISMATCH` is catalog-only (G27), and non-empty caller bodies / more FUN return types remain open. U-20: no PLC/bench; C4 hard-off with tests; no hardware claims — honest.

Overall: the implementation is real and unusually well evidenced at the raw-artifact level, but “Done” labels on U-00/U-01/U-02/U-03/U-04/U-12a/U-14/U-18 and the M0/M1 “met” wording outrun the enumerated acceptance items; the trustworthy status is the GAP list above plus STATUS.md’s own known-gaps section, with 8 self-reviewed verified capabilities (not tamper-proof).

---

*End of audit snapshot (persisted 2026-12-26 from task t11 output). Numbers quoted (217 tests, 116 receipts, 56 caps: 8/26/20/2) are as of the audit time. This document is read-only evidence; no code was changed by the audit. Current status: see the final `docs/STATUS.md` (docs integrator t6).*
