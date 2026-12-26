# VERIFY — live run history

As of 2026-12-26.  Only facts read from the raw result files in
`docs/experiments/data/*.json` and the receipts in
`docs/experiments/receipts/*.json` (plus the experiment docs) are recorded
here.  One machine / one GX build (GX Works3 1.130.0.1, OpenIF 35, FX5U,
hidden host; GX Simulator3 where the engine string says so); state dir
`C:\Users\user\AppData\Local\gx3host`.  This is a run history, not a proof of
support for every capability: the authoritative status is
[CAPABILITIES.md](CAPABILITIES.md) / `registry/capabilities.json`, checked by
`gxw3ctl caps --check`.

Receipt inventory at write time: **135** files under
`docs/experiments/receipts/` — daemon 2 (contention pre-fix writers),
E0 2 (incl. t45 logs save), E1 3, E2 11, E2b 7, E2c 61, E4a 3, E5 15, KILL 2,
M1 4, MCP 1, P0C 5, recover 1, SESSION 2, SIM 7, SIMRECT 8, U12B 1.  (`E4b` produces
no receipt — it edits the archive offline; `doctor` is an envelope in
`data/DOCTOR-live.json`, not a receipt.)  The 11 new copies are t45 evidence:
`E0-logs-save-20261226T175038.json`, `SIMRECT-*-20261226T175434.json` (8),
`KILL-mid-import-20261226T175809.json`, `KILL-mid-save-20261226T175809.json`.
`M1-replay-refused-20261226T152544.json` is the `TOKEN_REPLAYED` rejected
record (formerly mislabelled `M1-preview-…`, renamed without touching its
contents); the preview record lives in `data/M1-acceptance-results.json`.
Post-fix runs (t16/t28/t34) keep their receipts inside their
`tests/work/.../<stamp>/` run dirs (t45's were copied, see rows below).

## 1. Live run history

| Run | Date/time (+07:00; stamp) | Engine / CPU | Target (seed) | Key readback | Raw data / receipts |
|---|---|---|---|---|---|
| E0 baseline, save round-trip, cold reopen, coexistence, fingerprint | 14:59:44 (`20261226T145944`; save receipt run `20261226T080011Z-a332bc`) | 1.130.0.1 / FX5U | sample copy, hidden host | open read-only 6.69 s, sha unchanged `3b6698f5…b262`, `open_side_effect=false`; save `committed`, sha `e1786ef4…1ae4`, cold reopen `equal`, canonical `bc5bd192…7bc3`; fingerprint level `zip_config_progress_stdb`; two hidden hosts different pids — `visible_gui_coexistence` **not exercised** | [data/E0-results.json](experiments/data/E0-results.json); `receipts/E0-save-20261226T080011Z-a332bc.json` |
| E1 PRM factors | 15:22:52 (`20261226T152252`) | 1.130.0.1 / FX5U | fresh projects (+ PRM folder) | case A no-PRM: apply `committed`, import 0, rebuild 0/0/0, cold reopen ok; case B PRM-first: `import_plc_format` committed (3 files), rebuild 0, apply committed 0/0/0, cold reopen ok | [data/E1-E4a-results.json](experiments/data/E1-E4a-results.json); `receipts/E1-apply-noprm-…json`, `E1-apply-prm-…json`, `E1-prm-import-…json` |
| E4a ladder, comments | 15:22:52 (`20261226T152252`) | 1.130.0.1 / FX5U | copy | `write_ladder` committed (structured 2 rungs / 2 comments); bad comment `GX_IMPORT_FAILED` `0x1903` exit 3, file byte-identical; `recover` rebuild ok; comments apply committed, readback `count=2919`, `D100={7:"E4A TEST COMMENT"}`, `SM0_present=false`; `Z0` `DEVICE_NOT_COMMENTABLE`, sha unchanged | [data/E1-E4a-results.json](experiments/data/E1-E4a-results.json); `receipts/E4a-write-ladder-…json`, `E4a-comments-…json`, `E4a-bad-…json`, `recover-…json` |
| M1 acceptance (preview → apply → publish → restore) | 15:25:44 (`20261226T152544`) | 1.130.0.1 / FX5U | sample-derived copy; publish target copy | preview `outcome=preview`, token present, `file_unchanged=true` (preview record in results JSON; copied `M1-replay-refused-…json` is the `TOKEN_REPLAYED` rejected record); apply `committed`, cold reopen ok, POUs `[FB_Acc, ProgPou]`; replay `TOKEN_REPLAYED` exit 2, file unchanged; publish `committed`, backup sha = original `3b6698f5…b262`, published reopens with `FB_Acc`; restore `rolled_back`, restored sha = original; publish without `--apply` → `POLICY_REFUSED` exit 2; sample sha unchanged | [data/M1-acceptance-results.json](experiments/data/M1-acceptance-results.json); `receipts/M1-apply/publish/restore/replay-refused-20261226T152544.json` |
| SIM-M0 live (simulator buttons, device write/readback) | 15:28:58 (`20261226T152858`) | 1.130.0.1 / FX5U | work copy, GX Simulator3 | `sim_start` ok; buttons STOP/RUN/RESET enabled; `write_devices(M10=1, D100=1234)` committed with readback `{M10:1, D100:1234}`; read-after `[1, 1234]`; `plc_stop`/`plc_run`/`plc_reset` via target-bound `gui_action`; `sim_stop` ok; window rect moved a few px between recorded steps (each click's own rect check passed) | [data/SIM-live-results.json](experiments/data/SIM-live-results.json); `receipts/SIM-*` (7) |
| E5 simulator contract | 15:31:41 (`20261226T153141`) | 1.130.0.1 / FX5U | fresh project copy, GX Simulator3 | `StartSimulator` without download; `X0=1 → M0=1`, `X0=0 → M0=0`; `K4X0` refused before host; `SD203` 0/2, `SM403` 1/0, `SD200` 0/1, `SD0=0`; both A (no download) and B (download) | [data/E5-results.json](experiments/data/E5-results.json); `receipts/E5-*` (15) |
| E4b `_DC.db` row-level | 15:35:00 (`20261226T153500`) | 1.130.0.1 / FX5U | offline archive edit of a copy | update `D100` row → export `E4B ROW EDIT`; insert new device+comment → `SM0` comment visible; `DelFlag=1` ignored; delete `COMMENT_DATA` row → `D100` comment gone (count 2918); source sha unchanged `0d9e3ef1…` | [data/E4b-results.json](experiments/data/E4b-results.json); no receipts |
| E2 two-stage FB | 15:38:24 (`20261226T153824`) | 1.130.0.1 / FX5U / Simulator3 | fresh projects | same-import FB decl + FBCALL caller: `GX_IMPORT_FAILED` `0x1903`/`6403`/`importErrors=136`, exit 3; `two_stage_noprm` and `two_stage_prm`: decl + call `committed` 0/0/0, cold reopen `equal`, `has_fbcall=true`; sim readbacks `{"X0":1}` / `{"X0":0}` | [data/E2-results.json](experiments/data/E2-results.json); `receipts/E2-*` (11) |
| E2b two-stage FUN (`F_Add` FUNCALL) | 15:58:35 (`20261226T155835`) | 1.130.0.1 / FX5U / Simulator3 | fresh project | decl + call `committed`, import 0, rebuild 0/0/0, cold reopen `equal`, `has_fun_call=true`, FUN BLK rows exact; sim `D0=7, M0=1`; same-import FUN decl+caller `0x1903`/`6403`/136 | [data/E2b-results.json](experiments/data/E2b-results.json); `receipts/E2b-*` (7) |
| Session daemon + MCP live smoke (round 3; **pre-t24**) | 15:53:59 (`20261226T155359`; first smoke 15:47:44) | 1.130.0.1 / FX5U | copy; daemon-owned hidden host | daemon-owned host, 5 calls over one host (`host_pid_stable`), 1 session; MCP `initialize`/24 tools; cross-target refusals; MCP `save` preview `preview_required` → refusal (token w/o run_dir) → `committed`, token consumed; copy sha `dcfc818f…` → `220cce55…`; clean stop (no locks/processes).  The step-3 "re-open same path returns the same session id" is **pre-t24**: after t24 a second write `open` without `session_id` is `PROJECT_LOCKED` — re-attach needs `session_id` (`--extra`) | [data/SESSION-MCP-live-results.json](experiments/data/SESSION-MCP-live-results.json); `receipts/SESSION-mcp-save-20261226T155359.json`, `MCP-save-20261226T154744.json` |
| Session timeout / in-flight ping / late completion / concurrency (round 4; **pre-t24 semantics**) | 16:05:19 (`20261226T160519`) | 1.130.0.1 / FX5U | copy; daemon-owned hidden host | real `save` with 0.02 s timeout → `HOST_TIMEOUT` exit 124, `outcome_unknown`, `leave_state {modified:unknown, compiled:unknown}`; ping 15.6 ms + list 1.0 ms while the save was in flight; late completion 12.79 s → `recovered_after_timeout`, state `open`, receipt committed (run `20261226T090526Z-cfddc0`, cold reopen `equal`), normal `info` ok; 366 pings all pong (max 26.4 ms) during a normal save; 6 concurrent `info` clients ok; clean stop.  **Pre-t24**: under t24/t38/t42 a late completion leaves the row `unknown` until a successful call — the post-fix live runs are the contention and MCP-timeout rows below | [data/SESSION-TIMEOUT-live-results.json](experiments/data/SESSION-TIMEOUT-live-results.json); `receipts/SESSION-timeout-save-20261226T160519.json` |
| Session orphan restart (round 4) | 16:06:09 (`20261226T160609`) | 1.130.0.1 / FX5U | copy; daemon-owned hidden host | `daemon.json` carried the open session summary; killed daemon PID 10940 → stale `daemon.json` + lock, old host alive; restart PID 14420 reported `recovered.stale_daemon` 10940 + `recovered.orphan_sessions`, cleaned the stale lock; ping/open/call ok; old host already gone by cleanup, no processes/locks left | [data/SESSION-orphan-restart-results.json](experiments/data/SESSION-orphan-restart-results.json); no dedicated receipt |
| E2c final suite (U-19 live variants) | 16:28:00 (`20261226T162800`) | 1.130.0.1 / FX5U / Simulator3 | fresh ladder projects | 6/6 cases `committed`, import 0 / rebuild 0, cold reopen `equal`, exact export readback; sim: `fb_int_pins` **D0=7**, `fb_multi_instance` **D0=30, D1=70**, `fun_st_caller` **D0=7**, `fun_st_caller_plain` **D0=0** (no MAIN scan registration), `fun_bool_pin` **D0=11 (X0=1) / 22 (X0=0)**, `fun_st_same_import` **D0=7** | [data/E2c-results.json](experiments/data/E2c-results.json); `receipts/E2c-*` (61 incl. probes); [E2c.md](experiments/E2c.md) |
| E2c probes (label/name round) | probe1 16:17:36 (`20261226T161736`) & 16:18:56 (`20261226T161856`); probe2 16:23:52 (`20261226T162352`) | 1.130.0.1 / FX5U | fresh projects per variant | probe1 (8 variants): declarations committed 0/0; every caller rebuild failed `0x00001AA0` (`rc=6816`, `hr=1`, `errors=1`) with labels `sum`/`sel`; probe2 snapshot 16:27:56: rename `sum→vSum` (2) and `sel→vSel` (1) committed, control `sum` failed `0x1AA0`; planned 5th/6th variants not run (local `vA` name rejection) | receipts `E2c-probe1-*-20261226T161856.json` (16), `E2c-probe2-*-20261226T162352.json` (8); raw `tests/work/live_u19/probe*/`; see [E2c.md](experiments/E2c.md) |
| U-12b doctor full (live host) + selftest | stamp `20261226T163635` | 1.130.0.1 / FX5U | no project argument; hidden host spawn | doctor `ok=true`, summary `{total:14, failed:0, warnings:0}` (host spawn, OpenIF 35, 32-bit, host sha pin, high integrity, GX 1.130.0.1, writable state/temp); selftest `ok=true`: 42 operations / 56 capabilities, ids unique, checks non-empty, `registry_problems=[]` | [data/DOCTOR-live.json](experiments/data/DOCTOR-live.json); stdout under `tests/work/live_doctor/20261226T163635/`; no receipt |
| U-12b live read-only evidence sweep | 16:39:28 (`20261226T163928`) | 1.130.0.1 / FX5U (hidden host, read-only copy) | sample copy; **seed `20261226`** | 13 read-only probes, 2 same-order passes, per-probe results identical (`same_order_identical=true`), `leak_free=true`, `all_probes_ok=true`; hashes before = after (registry `bd89805e…3809`, sample/copy `3b6698f5…b262`); nothing promoted | [data/U12B-live-sweep-results.json](experiments/data/U12B-live-sweep-results.json); `receipts/U12B-live-sweep-20261226T163928.json` (run `20261226T093945Z-c50443`, `committed`) |
| Daemon contention baseline (**pre-fix**, labelled baseline) | 16:43:50 (`20261226T164350`) | 1.130.0.1 / FX5U | copy; daemon-owned hidden host | **Baseline before the per-call inflight-slot fix** (kept as a baseline, not final): daemon 28596, host 26804, session `s-5bf815acd806`; 5 mixed `info`/`list` reads all ok (7.1–185.9 ms, median 150.5); 2 concurrent writers both `committed`, serialised by the daemon's global lock (`project_locked=0`; a second open returns the same session, not `PROJECT_LOCKED`); a foreign live lock holder is `PROJECT_LOCKED` while open; lock released after close; clean stop, source untouched.  Recorded warning: ping/list showed no in-flight row in 306 samples while a writer was active (per-session inflight slot overwritten by a queued call / cleared by the first finisher) | raw `tests/work/live_daemon_contention/20261226T164350/results.json` (not copied under `docs/experiments/data`); writer receipts copied as `receipts/daemon-contention-write_a-20261226T094411Z-e4b214.json`, `receipts/daemon-contention-write_b-20261226T094357Z-e39873.json` |
| **Daemon contention post-fix (t28)** | 17:03:08 (`20261226T170305`) | 1.130.0.1 / FX5U | copy; daemon-owned hidden host; source sha `dcfc818f…591e` | **exit 0, `ok=true`, warnings=[]; 13/13 gates true** (`reads_ok`, `single_host`, `single_daemon`, `writers_ok`, `inflight_visible`, `second_writer_locked`, `reattach_ok`, `readonly_attach_ok`, `timeout_semantics`, `lock_held_while_open`, `lock_released_after_close`, `clean_stop`, `source_untouched`).  daemon 27708 / host 28336 / session `s-0403282ef2dd`; 5 mixed reads ok; 2 concurrent writers serialised (`write_b` run `20261226T100315Z-23be39` then `write_a` run `20261226T100328Z-3b9983`, both committed, cold reopen equal); second write `open` → `PROJECT_LOCKED` holder `s-0403282ef2dd`; `open --extra` re-attached same session; read-only open attached; timeout `HOST_TIMEOUT` 124 / `outcome_unknown` / `call_id` `c-bf4fc5248b`, state `unknown` while in flight, late completion `recovered_after_timeout` with `unknown_at_recovery=true`, late receipt `20261226T100339Z-d98af0` committed cold reopen equal, final state `open` only after a successful `info`; lock held while open, released after close; clean stop; source sha unchanged | [data/DAEMON-CONTENTION-results.json](experiments/data/DAEMON-CONTENTION-results.json) ← `tests/work/live_daemon_contention/20261226T170305/results.json`; receipts/previews under that run dir (`write_a/`, `write_b/`, `write_timeout/`) |
| MCP per-call timeout — failed cleanup checks (incident only) | 17:09:48 (`20261226T170948`) & 17:10:29 (`20261226T171029`) | 1.130.0.1 / FX5U | copy; MCP stdio child over daemon | 16/17 checks true, only `host_stopped` false (script cleanup-check; host exited after the measured wait) — **not a product failure**, superseded by the passing run below | raw `tests/work/live_mcp_timeout/20261226T170948/results.json`, `…T171029/results.json` |
| **MCP per-call timeout (t34)** | 17:12:17 (`20261226T171217`) | 1.130.0.1 / FX5U | copy; daemon-owned hidden host; MCP stdio child (pid 28344); session `s-7243fe4d3421`; host 15680 | **exit 0, `ok=true`, 17/17 checks**. 24 tools, `save` schema carries `timeout`; preview run `20261226T101225Z-4faa52`; `save(token, run_dir, timeout=0.02)` → `HOST_TIMEOUT` 124 / `outcome_unknown` / `session_state=unknown` / `call_id c-e2e5f6b335` (elapsed 0.06 s); `ping` 6.4 ms + `sessions_list` 23.3 ms answered in flight (state `unknown`, inflight row `c-e2e5f6b335`); late completion waited 11.182 s → `recovered_after_timeout` `{method:save, error:null, call_id:c-e2e5f6b335}`, row stays `unknown`; `project_info` ok then row `open`; apply receipt run `20261226T101226Z-4b7158` == `token.run_id`, preview run distinct, copy sha == receipt after sha `4833f06d…`, source unchanged, clean stop (no daemon/lock/host) | [data/MCP-TIMEOUT-live-results.json](experiments/data/MCP-TIMEOUT-live-results.json) ← `tests/work/live_mcp_timeout/20261226T171217/results.json`; `receipt.json`, `preview_receipt.json` in that run dir |
| **Program-POU MAIN-scan re-verify + `stimulate`/`plc_state` (t16)** | 17:14:20 (`20261226T171420`) | 1.130.0.1 / FX5U / Simulator3 | fresh project; core-built payload (no tool workaround) | **ok=true, failed=[]; 25/25 checks**. Payload after decl has no MAIN resource; `ProgST` payload has one MAIN scan resource with `[ProgPou position 0/execute 1, ProgST 1/2]`; GX re-export has the same scan list; decl run `20261226T101507Z-27ff0f`, ST run `20261226T101523Z-b1386c` (both committed, import 0, rebuild 0, cold reopen equal); sim `D0=7`; `plc_state` run `{sd203:0, sm403:1, sd0:0, mode:run, consistent:true}`, stop `{sd203:2, sm403:0, mode:stop, consistent:true}`; `stimulate` committed `M10=1, D100=1234` readback, `D0` still 7; clean stop | [data/SCAN-VERIFY-live-results.json](experiments/data/SCAN-VERIFY-live-results.json) ← `tests/work/live_scan_verify/20261226T171420/results.json`; receipts in its subdirs (`create`, `decl_apply`, `prog_st`, `sim_start`, `plc_run`, `stimulate`, `plc_stop`, `sim_stop`) |
| U-12b `doctor --offline` no-host path (t21) | measured 2026-12-26 ~17:00 +07:00 (run for this doc; no stamp) | 1.130.0.1 / FX5U, **host not spawned** | — | `ok=true`, summary `{total: 15, failed: 0, warnings: 0}`; `host_spawn` / `openif_version` / `host_bits` = "skipped (offline mode)"; offline-only `registry_check` ok; all other checks (python, host exe/path/sha pin, integrity, DLL, GX version, gx_running, simulator_window, state/temp writable) ok; pinned by `tests/test_doctor.py` | command output; no artifact copied (see [RECIPES.md](RECIPES.md) §10) |
| Offline review verification (t41) | 17:23–17:29 (`tests/work/live_daemon_contention/t38-offline/` etc.) | no GX host | — | R1–R6 original repros closed (session t38, commit t39, authoring t40); full suite `Ran 575 tests … OK` (17:30 snapshot); tree hashes stable during the run; one Low residual R1 race noted and fixed in t42.  **Offline — not live evidence** | t41 report in team task output; offline logs under `tests/work/live_daemon_contention/t38-offline/` |
| **E0 per-flow logs (t45, G34)** | 17:50:38–17:52:38 (`20261226T175038`) | 1.130.0.1 / FX5U | sample copy `3b6698f5…`; separate hidden hosts per flow | **ok=true, failed=[]; 8 flows with non-empty per-flow logs** — open_rw 2,428 B (open 6.48 s, export 715,452 chars, sha unchanged), save 5,027 B (`committed`, receipt run `20261226T105055Z-18c1f7`, cold reopen `equal`, export sha `5d0177fe…`, canonical `4ef6bd48…`, sha `f14b2afb…`), close 2,248 B (export 715,450 chars, sha unchanged), cold_reopen 2,799 B (`ok`, `diff equal`, export 715,449 chars), fingerprint 1,317 B (level `zip_config_progress_stdb`, FX5U/528, progress 0/0, stdb 0), hidden_coexist 2,543 B (pids 25956 / 26664, different, sha unchanged; visible GUI **not** exercised), path_space_thai 3,397 B (spaces + Thai path open ok), kill_after_save 3,253 B (raw save 0.747 s, host killed, sha `8f164281…`, reopen ok, diff equal).  `*_host.log` stdout captures are 0 bytes (hidden host writes nothing to stdout); the flow `.log` files carry the transcript | [data/E0-LOGS-live-results.json](experiments/data/E0-LOGS-live-results.json) ← `tests/work/live_e0_logs/20261226T175038/results.json`; receipt `receipts/E0-logs-save-20261226T175038.json` |
| **SIM window-rect invariance (t45, G22)** | 17:53:32 / 17:54:34 (`20261226T175332` and `20261226T175434`) | 1.130.0.1 / FX5U / GX Simulator3 | copy; hidden GX + visible simulator; one host each | **both runs `ok=true`, `invariance=true`**: 26 boundary snapshots each, `rect_change_count=0`, `flag_change_count=0`; final run creation sampler 68 samples / 0 rect changes; layout-changer API hits 0 (only `PostMessageW` BM_CLICK + read-only `EnumWindows`/`GetWindowRect`/`IsWindowVisible`); GX Works3 window rect `[289,65,2209,1124]` (hidden) and GX Simulator3 `[1149,1176,1419,1435]` (visible) constant from first appearance to before `sim_stop`; actions sim_start / write_devices (`M10=1, D100=1234` readback) / plc_stop / plc_run / plc_reset / plc_run2 / download / sim_stop all ok | [data/SIM-RECT-live-results.json](experiments/data/SIM-RECT-live-results.json) ← `tests/work/live_sim_rect/20261226T175434/results.json`; 8 receipts `receipts/SIMRECT-*-20261226T175434.json`; second run `tests/work/live_sim_rect/20261226T175332/results.json` not copied |
| **Host kill mid-import / mid-save (t45, G3)** | 17:58:09–17:58:51 (`20261226T175809`) | 1.130.0.1 / FX5U | sample copies `3b6698f5…`; hidden host per case | **ok=true.** mid_save: host killed at t+0.314 s during `save`; `OUTCOME_UNKNOWN` exit 1, receipt `outcome_unknown` run `20261226T105817Z-796764`, one save attempt; sha unchanged at kill then `3b6698f5…` → `fc3f5211…` after +2 s (GX child `GXW3.exe` completed the save after host death; outcome stays `outcome_unknown`), file locked until the orphan child was killed; reopen `ok`, `diff_equal=true`, export 715,461 chars. mid_import: killed during `apply_xml`; `OUTCOME_UNKNOWN` exit 1 stage `import`, run `20261226T105838Z-1e4edb`, one import attempt, sha unchanged, reopen `ok`, `diff_equal=true`, export 715,463 chars. No retry, no orphan/lock left (locks after: []) | [data/KILL-HOST-live-results.json](experiments/data/KILL-HOST-live-results.json) ← `tests/work/live_kill_host/20261226T175809/results.json`; receipts `receipts/KILL-mid-import-20261226T175809.json`, `receipts/KILL-mid-save-20261226T175809.json`; failed first attempt `tests/work/live_kill_host/20261226T175617/` (probe race, `host_exited_after_kill: null`) kept as attempt |
| Offline gap tests (t43/t44/t48/t49) | 17:51–18:08 +07:00 (offline; no GX host) | no GX host | — | t43 `tests/test_token_retry_until_applied.py` (9 tests; G32 token retry until APPLIED; negative control `tests/work/t43-offline/RESULT.md`); t44 `tests/test_acceptance_gaps_final.py` (29 tests; G29/G30/G31; +1 t48 wire exit-code test); t48 `SESSION_ERROR` over the daemon wire carries documented exit 1 (`session.py`); t49 `tests/test_token_replay_message.py` (7 tests; `TOKEN_REPLAYED` catalog message "preview token was already applied (used to the end)" + new remediation — the commit-pipeline refusals override the message to "token replayed", audit NF5); full suite 585 OK at t43, 614 OK at t44, **622 OK** at the t46/t50 docs passes.  **Offline — not live evidence** | test files; `tests/work/t43-offline/` |
| **Post-fix live re-run (P0c)** | 20:08:24 (`20261226T200824`; no simulator) / 20:10:55 (`20261226T201055`; GX Simulator3) | 1.130.0.1 / FX5U / Simulator3 (second segment) | sample copies `3b6698f5…b262`; hidden host, own `Host(use_env_port=False)` per script | no-sim: `import_xml` defaults `committed` (receipt `P0C-import-xml-…`, steps preflight/import/rebuild/verify/save/cold_reopen, 11/11 checks, `saved_file_changed`, `cold_reopen`, `offline_fingerprint`, `FB_PostFix` in `pous_after`, sha `3b6698f5…` → `559ca998…`); `rebuild` action `committed` (steps preflight/rebuild/save/cold_reopen, 8/8 checks, cold reopen ok, `diff_equal=true`, `file_changed=true`); reused run dir → `RECEIPT_IMMUTABLE` exit 1, `file_unchanged=true`, previous receipt intact; fresh read-only reopen pous `[FB_PostFix, ProgPou]`, flags compiled/not modified; sample untouched.  sim: `sim_start` ok; `status()` online+simulation true, `plc_mode` rc 0 mode 0 → `status().mode == 0`, `plc_run_status` rc `738430977` (`0x2C039001`) → `run_status=null` (mapping not observable live); `plc_stop` committed with `gui_actions` (`stop`, window 8261522, button 4329740, pid 752); `sim_stop` ok.  Fresh CLI `remote stop <copy> --sim` → `SIMULATOR_NOT_RUNNING` exit 2 (P0c finding G35). | [data/P0C-postfix-results.json](experiments/data/P0C-postfix-results.json), [data/P0C-sim-results.json](experiments/data/P0C-sim-results.json); receipts `receipts/P0C-*` (5); doc [experiments/P0c.md](experiments/P0c.md) |
| **`remote --sim` via session daemon (P0d, G35 fix)** | 21:11:26 (`20261226T211126`) | 1.130.0.1 / FX5U / Simulator3 (daemon-owned hidden host) | sample copy `3b6698f5…b262`; script `tools/live_p0d_remote.py` via `gx3ctl.ps1` + `GX3CTL_ENTRY`; env poisoned with `GXW3HOST_PORT=1`/`GXW3HOST_TOKEN=poison` before `start_daemon` | daemon pid 5184 port 13466; session `s-724c69343244` opened despite the poisoned env (daemon-owned host; env strip effective); `is_simulating` false before. `remote run` → exit 0 committed, `via=session`, `sim_started=true`, RUN hwnd 8719580 of bound window 17368000/pid 4160, receipt steps `preflight`,`gui_run`, checks `preflight_ok`+`gui_action`; `plc_state` `{sd203:0, sm403:1, sd0:0, mode:"run", consistent:true}`. `remote stop` → exit 0 committed, STOP hwnd 15404752 same window/pid, receipt steps `preflight`,`gui_stop`; `plc_state` `{sd203:2, sm403:0, mode:"stop", consistent:true}`. `remote reset` → exit 0 committed, RESET hwnd 12980106 same window/pid, receipt steps `preflight`,`gui_reset`, `gui_actions[{action:reset,…}]`; **immediate `plc_state` read failed** `GxError: read_devices failed: rc=0x01808201 hr=0x00000001` → daemon `OUTCOME_UNKNOWN` for that read (new open observation **G36**; not investigated). Cleanup: `sim_stop` ok (session settled), `close` closed the session, `stop` stopped the daemon, `daemon_after=null`, `locks_after=[]`, no `Gxw3Host`/`GXW3` process left; copy + sample untouched. Offline `tests/test_remote_session_route.py` (5; suite 675 OK). Direct one-shot path without a daemon still refuses. | [data/P0D-remote-results.json](experiments/data/P0D-remote-results.json); receipts `receipts/P0D-remote-run.json`, `receipts/P0D-remote-stop.json`, `receipts/P0D-remote-reset.json`, `receipts/P0D-sim-stop.json`; doc [experiments/P0d.md](experiments/P0d.md) |

### 1.1 Baseline / incident runs (not evidence for a capability)

- **Daemon contention pre-fix baseline** `20261226T164350` — see the table row;
  kept only as the before picture (inflight row never visible; second open
  reused the session instead of `PROJECT_LOCKED`).
- **MCP timeout driver-bug runs** `20261226T170013` and `20261226T170157` —
  16/17 checks true, only `committed_receipt` false because the script compared
  the apply receipt's `run_id` with the preview `run_id` (driver bug fixed in
  t33; the product receipt was correct).  `tests/work/live_mcp_timeout/…`; do
  not read these as core failures.
- **MCP timeout cleanup-check runs** `20261226T170948` / `20261226T171029` —
  only `host_stopped` false (script wait too short after stop, host exited
  later); the fix added a `wait_host_exit` grace-poll helper in
  `tools/live_mcp_timeout.py` (+ 5 `HostExitWaitTest` tests in
  `tests/test_mcp_timeout_tool.py`), after which `20261226T171217` passed
  17/17 (audit NF4 corrected this wording).
- **Kill-host first attempt** `20261226T175617` — both cases failed
  `host_exited_after_kill: null` (probe race); kept as an attempt, not
  evidence; the passing run is `20261226T175809` (t45/G3).
- **`doctor --offline` pre-fix** (audit time ~16:34–16:45) spawned a hidden
  host (defect D2, fixed in t21); the audit disclosure is in
  [ACCEPTANCE-AUDIT-ROUND5.md](experiments/ACCEPTANCE-AUDIT-ROUND5.md) §0.

### 1.2 Live items still open

- **Truly stuck host** — no timeout has been driven against a host that never
  returns; all live timeouts were tiny timeouts on ops that completed late
  (round 4 daemon run, t28 contention, t34 MCP run).
- **High-contention queue fairness** — 2 concurrent writers serialised
  (t28), 6 concurrent readers (round 4); no writer-hammering benchmark.
- **Visible-GUI coexistence** — not exercised (hidden/hidden only; audit G1;
  E0b/E0d decisions still absent from registry/policy, G2).  The live kill
  mid-import/mid-save (G3) and the window-rect invariance measurement (G22)
  are covered by t45 rows above; the foreign pre-existing simulator and host
  `0x1026` stay unexercised (G21 residual).
- **U-19 / M3 conditional** — `PRM_CPU_MISMATCH` actual CPU mismatch, non-empty
  existing caller body, EN/ENO or non-primitive FUN returns, DINT/REAL pins,
  FB `VAR_IN_OUT`, global FB instances, other CPUs, positional/compact ST call
  forms were not exercised; U-20 bench is blocked (C4 hard-off).  No M3 "DONE".
- **`--allow-gui-fallback`** — flag plumbing + C5 guard only; no new UIA/GUI
  path exists or is tested.  (The live smoke used the established target-bound
  `simui` clicks, which need no flag.)

Offline tests cover these paths; they are not live evidence until recorded in
this table with raw data and receipts.

## 2. Verified capabilities and their evidence

From `registry/evidence/*.json` (checked by `gxw3ctl caps --check`; 8 of 56
capabilities verified, 26 partial, 20 unverified, 2 blocked — snapshot in
[CAPABILITIES.md](CAPABILITIES.md)).  `verified` = team-reviewed evidence
under the same Windows account, not tamper-proof authorization; every evidence
file carries a `self-review` reviewer string.

| Capability | Level | Evidence run_id | Receipt | Engine / CPU / target | Evidence date |
|---|---|---|---|---|---|
| `project.save` | L4 | `20261226T080011Z-a332bc` | `receipts/E0-save-20261226T080011Z-a332bc.json` | 1.130.0.1 / FX5U / project_file | 2026-12-26T15:00:23+07:00 |
| `export.xml` | L2 | `20261226T082337Z-7ee876` | `receipts/E1-apply-noprm-20261226T152252.json` | 1.130.0.1 / FX5U / project_file | 2026-12-26T15:23:51+07:00 |
| `import.xml` | L4 | `20261226T082337Z-7ee876` | `receipts/E1-apply-noprm-20261226T152252.json` | 1.130.0.1 / FX5U / project_file | 2026-12-26T15:23:51+07:00 |
| `ladder.authoring` | L4 | `20261226T082431Z-14d609` | `receipts/E4a-write-ladder-20261226T152252.json` | 1.130.0.1 / FX5U / project_file | 2026-12-26T15:24:47+07:00 |
| `device_comments.write` | L4 | `20261226T082449Z-3e854b` | `receipts/E4a-comments-20261226T152252.json` | 1.130.0.1 / FX5U / project_file | 2026-12-26T15:25:02+07:00 |
| `transaction.publish` | L4 | `20261226T082632Z-36d4dd` | `receipts/M1-publish-20261226T152544.json` | 1.130.0.1 / FX5U / project_file | 2026-12-26T15:26:32+07:00 |
| `ladder.fb_call` | L4 | `20261226T084046Z-ac8180` | `receipts/E2-call-prm-20261226T153824.json` | 1.130.0.1 / FX5U / project_file | 2026-12-26T15:40:59+07:00 |
| `two_stage_fb` | L4 | `20261226T085957Z-34a928` | `receipts/E2b-call-20261226T155835.json` | 1.130.0.1 / FX5U / project_file | 2026-12-26T16:00:10+07:00 |

Each evidence file records `reviewer` (self-review variants such as
`self-review: receipt+cold_reopen` / `+sim`) and `outcome=committed`.  The
E2c receipts, the session/MCP receipts, the contention run, the MCP-timeout
run and the U-12b sweep receipt are **run evidence**, not promoted
capabilities (no registry row was changed by them).

## 3. How to append a future run

1. Run the experiment/script through the wrapper (`GX3CTL_ENTRY` script or the
   named CLI command) under `%LOCALAPPDATA%\gx3host`; keep raw results under
   `tests/work/<area>/<stamp>/results.json`.
2. Copy the raw JSON to `docs/experiments/data/<NAME>-results.json` and every
   committed/refused receipt to `docs/experiments/receipts/<name>-<stamp>.json`
   (receipt names are copy-verbatim; do not edit a receipt).  The current
   inventory is 130 receipts — recount if you add.
3. Add/update the experiment doc under `docs/experiments/` with the question,
   per-case table and limits.
4. Add one row to the table in §1 with: date/time + stamp, engine/CPU, target
   (and seed if the run shuffles), the **readback** actually observed, and the
   raw data + receipt paths.  Only state what the file records.  Mark
   baselines/incident runs in §1.1 so they are not read as evidence.
5. For a capability to become `verified`: write the evidence from an existing
   receipt (`gxw3ctl evidence run --ids <id> --receipt <path> --level L4
   --reviewer ...`), verify it (`gxw3ctl evidence verify <id>`), and after
   review promote it (`gxw3ctl evidence promote <id>`).  There is **no
   auto-promotion**; write capabilities need L4 (cold reopen).
6. Refresh the derived docs and checks: `tools/gen_capabilities.py` (do not
   hand-edit `docs/CAPABILITIES.md`), `tools/check_docs.py`,
   `gxw3ctl caps --check`, the full offline suite
   (`unittest discover -s tests -t .`), `tools/evidence_sweep.py`, and
   `tools/offline_ci.ps1`.  If a live sweep is the new evidence, record its
   seed + pass results (see [U12B-LIVE.md](experiments/U12B-LIVE.md)).
