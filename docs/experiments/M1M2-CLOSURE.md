# M1–M2 closure pass — U-15, U-16 live, G21, G24, G32 live

| | |
|---|---|
| Date | 2026-12-26 (Asia/Bangkok) |
| Engine | GX Works3 1.130.0.1, OpenIF 35, FX5U; GX Simulator3 where stated |
| Scope | M1/M2 remaining live gaps: U-15 reader layout, U-16 daemon whitelist / lock leak / host death / post-save host-read failure / 24-reader fairness, G21 foreign simulator + already-start return code, G24 DSH-bundled MCP client smoke, G32 retry-until-APPLIED live |
| Scripts | `tools/live_u15_reader.py`, `tools/live_session_lifecycle.py`, `tools/live_post_save_death.py`, `tools/live_token_retry.py`, `tools/live_g21_foreign_sim.py`, `tools/live_mcp_dsh_client.py` + `.mjs`; `tools/live_daemon_fairness.py` with `GX3_FAIR_READERS=24` |
| Raw data | `data/U15-READER-live-results.json`, `data/SESSION-LIFECYCLE-live-results.json`, `data/POST-SAVE-DEATH-live-results.json`, `data/TOKEN-RETRY-live-results.json`, `data/FAIRNESS24-live-results.json`, `data/G21-FOREIGN-SIM-live-results.json`, `data/MCP-DSH-CLIENT-live-results.json` |
| Offline suite | **711 tests OK (skipped=11)** on Windows 11 after these changes |
| CI | [51972443374](https://github.com/DeLaViaTH/ladderwright-gxworks3/actions/runs/51972443374) on `275f23d` — success on windows-latest + ubuntu-latest |
| Registry | unchanged **8 verified / 26 partial / 20 unverified / 2 blocked** (no promotion in this pass) |

All runs used copies under `tests/work/...`; the vendor sample stayed
byte-identical (`3b6698f5…b262`); no real PLC was involved.

## Fixes discovered by the live runs

1. **Generated payloads carried a volatile GX export timestamp.**  Every live
   export stamps a new `fileHeader/@creationDateTime`.  `add-st` / `add-ladder`
   / `apply-model` rebuilt the import payload from a fresh export on the apply
   call, so when preview and apply crossed a second the raw payload hash
   changed and the token was refused `TOKEN_INVALID`.  `write_st` and
   `write_ladder` did string replacement on the fresh export and had the same
   problem; `comments_apply` copied the raw header too.  Fixed in
   `authoring.stable_header_copy` / `normalize_export_header` (header
   `creationDateTime` normalised to the source project's
   `modificationDateTime`; fixed fallback when absent) and used by
   `build_import`, `build_pou_update_import`, `set_st_code`, `set_ladder` and
   `comments_import_payload`.  Pinned by
   `tests/test_preview_token_order.py::GeneratedPayloadTokenTest`.
2. **Token applies rewrote the preview's `export_before.xml` with a fresh GX
   export.**  Even after the payload fix, the apply's export differed only in
   the new `creationDateTime`, so the preview artifact was not byte-identical.
   `_write_before_export` and the new `_write_or_preserve_payload` now reuse
   an existing preview artifact on a token-bearing apply (R5 stays true with a
   real host, not only the static fake host).  Pinned by the same test.
3. **`sim_start` already/missing receipt bookkeeping.**  Live 1.130 returned
   `hr=1 rc=0x1015` for a second `View.StartSimulator` on the same project
   (the catalog only knew the older `0x1026`).  Both codes now map to
   `GX_ALREADY_SIMULATING` and are accepted by `GxWorks3.sim_start`; the
   owner early-return path now updates `_last_receipt`; the host branch
   records `already_simulating=true` when it saw one of the codes.  Pinned by
   `tests/test_sim_already.py` (2 tests).
4. **Reader labels view.**  `Gx3Reader.labels()` now joins `LabelTbl` and
   exposes `label_type_id` plus a `mapped` view (column 1 class, 2 name,
   3 data-type id) when those columns exist; `programs()` notes the verified
   LDDB count relation.  Pinned by the live U-15 run below.

## Live runs

| Run | Stamp | Result |
|---|---|---|
| **U-15 reader** | `20261226T224002` | **26/26 checks.** Read-only sample: live `read_ladder` 62 rows → **23 rungs**, reader `LadderBlocks` **23**, `MIL` **23**, all data begin `V1:`. Then preview → token → apply added ST FB `FB_Lab` with `LampIn:BOOL VAR_INPUT`, `LampOut:BOOL VAR_OUTPUT`, `CounterVal:INT VAR` (preview file unchanged; apply committed; cold reopen equal, export diff equal). Live export has those 3 variables/classes/types. `LabelData.db` (LabelType **5126**) mapped column 1 = `VAR_INPUT` / `VAR_OUTPUT` / `VAR`; column 2 = the names; column 3 = **1** for both BOOL rows and **4** for the INT row. `label_type_id` 5126. Copy sha `3b6698f5…` → `37c411a9…`; sample unchanged. |
| **U-16 lifecycle** | `20261226T224241` | **29/29 checks.** (a) raw daemon `call method=close` → `INVALID_INPUT` exit 2, row open, lock held, `info` still ok, file unchanged. (b) host **tree** death (host 9840 + GX child 18940): `info` → `OUTCOME_UNKNOWN` exit 1, row `unknown`, `host_pid` null in row/ping/registry, lock kept, GX children gone, file unchanged; close released lock; fresh open made a fresh host (pid) and `info` ok; daemon stop reaped it. (c) visible GUI project A (`ui=0`, GX 14680/26492) opened; daemon started with `GX3_ATTACH=1`; non-readonly open attached **readonly** with row `mode=readonly`, `readonly=true`, **`lock_acquired=true`**, lock file present, `info` ok; close **released the lock** (the old leak). |
| **U-16 post-save host-read death** | `20261226T224400` | **18/18 checks.** Save response observed, then host 26724 + GX child 13688 killed; next pipeline read (`export_after`/`export_xml`) failed. Error `OUTCOME_UNKNOWN` exit 1 (not bare `HostError`), **1** save attempt, no retry (`ops_after_save` = `export_xml`, `flags`, `close`), receipt `outcome_unknown` run `20261226T154406Z-41b020`, file changed by the save (`3b6698f5…` → `3272fed0…`), fresh host reopened `ProgPou`/flags ok, pids gone, no daemon/locks, source unchanged. |
| **U-16 fairness 24 readers** | `20261226T225300` | **21/21 checks.** `GX3_FAIR_READERS=24`, 3 writer calls. One committed `save` + 24 queued `info` readers: **`queued_max=24`**; arrival call_ids = `exec_order` **1..25**; all 25 ok/completed; reader durations 13.4–15.6 s; row `open`. Then 3 queued `save` calls: arrival = exec_order **26, 27, 28** (all committed, distinct receipts, cold reopen `ok/equal`), **612 pings** all pong (max 133.9 ms), queue visible then empty; clean stop. |
| **G32 token retry live** | `20261226T224606` | **24/24 checks.** Preview `apply_xml` payload (adds `FB_Retry`) on a copy. Token apply + real host kill during `import_xml` (host 30020 + GX child 24532): `OUTCOME_UNKNOWN` exit 1 stage `import`, **`outcome_unknown_receipt.json`** (not `receipt.json`), token `consumed_at` set / `applied_at` null, file sha unchanged `3b6698f5…`. Retry with the **same token and payload** on a fresh host: `committed` (receipt run `20261226T154631Z-835b2f`, cold reopen equal, `FB_Retry` present, `applied_at` set), preview artifacts byte-identical, file `feca0ec6…`. Replay after APPLIED: `TOKEN_REPLAYED` exit 2, file unchanged. |
| **G21 foreign simulator + already start** | `20261226T225042` | **17/17 checks.** Visible owner A (`ui=0`, host 14856, GX 8828) started its simulator; owner second `sim_start` returned `already=true` and the receipt of **that** run (stale `_last_receipt` fixed). Host B attached read-only to A's GUI project (host 22836, `attached=true`, `is_simulating=true`); B `sim_start` refused `READONLY_PROJECT` exit 2 with **no `sim_start` sent to host**; B `write_devices` refused **`SIMULATOR_FOREIGN`** exit 2 before host; A still simulating. Raw host `sim_start` on A returned **`hr=1 rc=0x1015`** and maps to `GX_ALREADY_SIMULATING` (both 0x1015 and 0x1026 accepted; 0x1026 not reproduced live on 1.130). A `sim_stop` committed, simulator window gone, sample unchanged. |
| **G24 DSH MCP client** | `20261226T225426` | **23/23 checks.** DSH's Electron Node (v24.18.1, Electron 44.0.0) imported the `@modelcontextprotocol/client` SDK bundled in DSH's `app.asar` (the dependency of `@deepseek-ai/dsh-mcp-client`) and connected real MCP stdio to `python -m gxw3ctl mcp`: **24 tools**, `ping`, `sessions_list`, `project_info`, `read_ladder` (62 rows) ok; `save` preview `preview_required` (run `20261226T155435Z-331c39`); verify-only `verify_only=true` with `consumed_at`/`applied_at` null; apply `committed` (cold reopen `ok/equal`, final receipt run `20261226T155435Z-75db50`, copied as `receipts/MCPDSH-save-final-20261226T225426.json`), `project_info` after save ok, replay `isError TOKEN_REPLAYED`. Token strings are redacted as `<preview token>` in the stored result. Session `s-89103196854a`, host 27188, daemon 4196; clean stop, source unchanged. |

## Failed earlier attempts / driver corrections (not evidence)

- **U-15** `20261226T223717`: `TOKEN_INVALID` because the payload hash
  changed with the export timestamp (fix 1).
- **Token retry** `20261226T224443`: only
  `retry_preview_files_unchanged` false — `export_before.xml` was rewritten
  with a new timestamp by the successful apply (fix 2).
- **Post-save** `20261226T224333`: only `no_retry_after` false because the
  driver counted the pipeline's post-failure `flags`/`close` as retry; fixed
  the driver to require no `save`/`import_xml`/`rebuild`/`build`.
- **Lifecycle** `20261226T224111`: `host_death_call_outcome_unknown` and
  `exit1` false — killing **only** `Gxw3Host.exe` left the daemon socket open
  (the hidden GX child inherits the host connection), so the call ended as
  `HOST_TIMEOUT` 124 after 20 s; `visible_cleanup` false was a `_pid_alive`
  false-positive on terminated PIDs.  The driver now kills the host **tree**
  and uses `GetExitCodeProcess == STILL_ACTIVE`.  The host-only case is
  disclosed as a timing nuance (still outcome unknown, no auto-retry).
- **G21** `20261226T224722`: using a second copy made a **second** simulator
  start successfully (simulators are per project); the test now attaches B to
  A's own project and uses `write_devices` for the `SIMULATOR_FOREIGN`
  refusal.  The same run found 0x1015 and the stale `_last_receipt`.
- **MCP DSH** `20261226T225154`: blocked by an `os.path.isdir(app.asar)` check
  (asar is a file to Python; Electron Node treats it as a directory) — fixed
  to `os.path.exists`.  `20261226T225200` passed but stored the live preview
  token; redaction added and `20261226T225426` is the evidence run.

## Result

All seven runs report `ok=true` with 26/26, 29/29, 18/18, 21/21, 24/24,
17/17 and 23/23 checks.  Combined with the earlier t45/t52 and M1 runs, the
remaining M1/M2 live gaps in `STATUS.md` "Known gaps" (U-15 LabelData/LDDB,
U-16 whitelist / lock leak / host death / post-save host-read, G21 foreign
simulator + already start, G24 DSH-client smoke, G32 token retry live, and the
dozens-of-clients fairness benchmark) are exercised.

## Limits

- **G26** (TH/EN reviewer sign-off + independent non-self evidence review)
  cannot be produced by an agent; the 8 capped evidence files and these runs
  still carry self-review provenance.  A human reviewer must sign off.
- **G25 / U-12b** remains partial by design: live sweep still covers 13
  read-only probes, not every capability.  This pass adds live evidence for
  U-15, the token-retry apply_xml path and an MCP `save` apply through DSH's
  client, but it is **not** a claim that every capability is swept live;
  mutating MCP tools stay enabled under the existing disclosed mitigation.
- **G27 / M3** (`PRM_CPU_MISMATCH` experiment, non-empty caller body, other
  FUN/FB variants) is M3 frontier work, not closed here.  U-20 real PLC stays
  blocked/hard-off.
- The hidden GX child can inherit the host connection; a host-only kill can
  therefore wait for the per-call timeout before the daemon retires it (then
  `HOST_TIMEOUT`/outcome unknown).  Host-tree death was the live-test target.
- `0x1026` was not reproduced by the live 1.130 second-start path; the actual
  live return was `0x1015` (both accepted/mapped; `0x1026` remains unit-tested).
- The MCP client smoke runs the **DSH-bundled MCP client SDK** under DSH's
  Electron Node, not a full DSH headless agent turn (headless boot lacks the
  desktop credential route on this machine).
- Orphan report on daemon restart still does **not** re-attach the old orphan
  host (documented unsupported; the new daemon creates a fresh host).

## Confidence

High for the observed checks (raw JSON + valid receipts + source/copy sha
readback).  Medium for generalisation beyond the single machine/build:
one GX Works3 1.130.0.1 / FX5U, one simulator, named-only ST calls, no real PLC.

## Decision

- Close U-15, the U-16 live residuals, G21, G24 and the G32 live qualifier in
  the status docs with this evidence; do **not** promote capabilities
  (registry counts unchanged).
- Keep M2 marked **partial** because G25/U-12b, G26 and the M3 items remain
  open; M1 stays **PASS** with its U-12b/sign-off qualifiers.
- Record the generated-payload timestamp fix, preview-artifact preservation,
  sim already-code handling and reader mapping changes in CHANGELOG/PITFALLS.
