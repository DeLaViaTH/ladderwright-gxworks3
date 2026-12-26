# P0c — post-fix live re-run (2026-12-26)

| | |
|---|---|
| Date | 2026-12-26 20:08–20:11 (Asia/Bangkok; stamps `20261226T200824`, `20261226T201055`) |
| Engine | GX Works3 1.130.0.1, OpenIF 35, FX5U; hidden host (own `Host(use_env_port=False)`); GX Simulator3 for the second segment |
| Scripts | `tools/live_postfix_rerun.py`, `tools/live_postfix_sim.py` (run via `gx3ctl.ps1` with `GX3CTL_ENTRY`) |
| Raw data | [data/P0C-postfix-results.json](data/P0C-postfix-results.json), [data/P0C-sim-results.json](data/P0C-sim-results.json) |
| Receipts | `receipts/P0C-import-xml-20261226T200824.json`, `P0C-rebuild-20261226T200824.json`, `P0C-sim-start-20261226T201055.json`, `P0C-plc-stop-20261226T201055.json`, `P0C-sim-stop-20261226T201055.json` |
| Work copies | `tests/work/live_postfix/20261226T200824/`, `tests/work/live_postfix_sim/20261226T201055/` |
| Boundary | copies of the vendor sample (sha `3b6698f5…b262`) under `tests/work/`; sample never opened writable (`sample_untouched: true`); no original/GUI project touched; one own host per script; simulator stopped in `finally` |

## Question

The pre-publication review fixed 11 defects and the review record (`docs/REVIEW-2026-12-26.md`)
says no live GX session was run after those fixes.  Which post-fix behaviours can be
re-verified live on this machine, and which cannot?

## Method

Two scripts on copies of `tests/archive/sample_FX5U.gx3` (sha `3b6698f5…b262`, not
published in the repo):

1. `tools/live_postfix_rerun.py` (no simulator):
   - read `Project.status()` and compare `mode` / `run_status` with the raw
     `plc_mode` / `plc_run_status` host data (`data["mode"]` / `data["status"]`);
   - `project.import_xml(payload, run_dir=...)` with its **defaults**
     (`rebuild=True, save=True`) for a new ST FB `FB_PostFix` — review fix #10;
   - `project.rebuild(run_dir=...)` — review fix #11 (save + cold reopen before
     `committed`);
   - call `import_xml` again with the **same run dir** (already holds
     `receipt.json`) — review fix #4 (`RECEIPT_IMMUTABLE` before mutation);
   - fresh host, read-only reopen of the saved copy — export/pou readback.
2. `tools/live_postfix_sim.py` (GX Simulator3): `sim_start` → `status()` with raw
   host comparison → `plc_stop` (owned, target-bound button) → receipt/`gui_actions`
   → `sim_stop`.  This also checks the fix #1 mapping for whatever `plc_run_status`
   returns on an FX5U simulator.

## Result

**No-simulator segment (`20261226T200824`)** — exit 0, 18 result keys:

- **B — `import_xml` defaults (fix #10): committed.** Receipt
  `receipts/P0C-import-xml-20261226T200824.json`, `outcome=committed`,
  `cold_reopen.ok=true`, `offline_verify.ok=true`; steps `preflight, import, rebuild,
  verify, save, cold_reopen`; checks all 11 true, incl. `saved_file_exists`,
  `saved_file_changed`, `cold_reopen`, `offline_fingerprint`.  Copy sha
  `3b6698f5…b262` → `559ca998…3fde`, `pous_after=[FB_PostFix, ProgPou]`
  (`file_changed=true`).  Pre-fix this path reported `committed` with no save and
  no cold reopen.
- **C — `rebuild` action (fix #11): committed.** Receipt
  `receipts/P0C-rebuild-20261226T200824.json`; steps `preflight, rebuild, save,
  cold_reopen`; all 8 checks true; `cold_reopen.ok=true`, `offline_verify.ok=true`,
  `diff_equal=true`, `file_changed=true`.
- **D — reused run dir (fix #4): refused before mutation.** `RECEIPT_IMMUTABLE`,
  exit 1, `file_unchanged=true`, no new receipt at the attempted path; the previous
  `run_import/receipt.json` was not overwritten.
- **E — fresh read-only reopen:** `pous=[FB_PostFix, ProgPou]`, sha
  `559ca998…3fde`, `flags={compiled: true, modified: false}`.
- **A — status mapping (fix #1): partially observed.** Offline
  (`online=false`): raw `plc_mode` rc `25199627` / `plc_run_status` rc `738430977`;
  both status fields are `null`, and `run_status_matches_host_status=true`,
  `mode_matches_host_mode=true` (vacuously — both sides null).  With the simulator
  (below), `plc_mode` returns rc 0 `data={"mode":0}` and `status().mode == 0`
  (the mapping is exercised for `mode`); `plc_run_status` still fails with
  `rc=738430977` (`0x2C039001`) on the FX5U simulator — a known simulator limit
  (`UNSUPPORTED.md`: `GetPlcRunStatus` fails), so `status().run_status` stays `null`
  and the `data["status"]` key mapping is **not** observable live on this engine.
- **Sample untouched:** sha after = `3b6698f5…b262`, `sample_untouched=true`.

**Simulator segment (`20261226T201055`)** — exit 0:

- `sim_start` ok (`is_simulating=true`, `receipts/P0C-sim-start-…json`).
- `status()` with simulator: `online={online:true, simulation:true, plc_type:"FX5U",
  session_status:1}`, `mode_rc=0`, `mode=0`; `run_status_rc=738430977`, `run_status=null`;
  `sim_buttons` STOP/RUN/RESET all enabled/visible; raw comparison true for both fields.
- `plc_stop` (owned simulator): committed receipt
  `receipts/P0C-plc-stop-20261226T201055.json`, `gui_actions=[{action:"stop",
  window:8261522, button:4329740, pid:752, title:"GX Simulator3"}]`, checks
  `preflight_ok`, `gui_action` both true.
- `sim_stop` ok (`receipts/P0C-sim-stop-…json`); copy sha unchanged (simulator run
  does not save).

**CLI `remote --sim` live check** — a fresh wrapper invocation
`gx3ctl.ps1 remote stop <copy> --sim --json` returned
`{"ok":false,"error":{"code":"SIMULATOR_NOT_RUNNING","stage":"policy"}}`, exit 2
(simulator was stopped at that point).  Code inspection of this path finds the
limitation recorded under **Decision** below.

## Conclusion

Post-fix live behaviour is verified for the save/cold-reopen paths that changed:
`import_xml` defaults and the `rebuild` action both commit only after save + cold
reopen, and a reused run dir is refused before any mutation.  The fix #1 `status`
mapping is live-observed only for `mode`; `run_status` cannot be observed on
FX5U/Simulator3 because `GetPlcRunStatus` fails there.  The owned simulator STOP
click still produces a committed receipt with `gui_actions`.

Static finding (not a live pass): the one-shot CLI `remote <run|stop|reset>
PROJECT --sim` opens a fresh `Project` in a new invocation, and `_sim_owner` is set
only by `sim_start()` in the same `Project` instance.  A simulator started by
another invocation is therefore "foreign" and is refused `SIMULATOR_FOREIGN` (or
`SIMULATOR_NOT_RUNNING` when it is not running).  The offline "owned" tests inject
ownership by wrapping `GxWorks3.open()` to call `sim_start()`; the CLI does not do
that, so the `remote --sim` success path has **no live reachable path** in a
one-shot CLI invocation.  `docs/RECIPES.md`, `MIGRATION.md`, `COMMANDS.md` and the
review record describe it as opening an owned Project — that description is not
true for the CLI today.

## Confidence

- `import_xml` defaults, `rebuild` action, reused-run-dir refusal, cold reopen:
  **direct live receipts + raw results** on FX5U / GX Works3 1.130.0.1, hidden host.
- Status `mode` mapping with simulator: direct live observation (`rc=0`).
  `run_status` mapping: **offline regression only** — not observable on this
  simulator (known `0x2C039001`).  Do not claim a live pass for it.
- `remote --sim` limitation: **code reading + one live refusal**; not a full
  live matrix.  No fix was made in this run.
- The remaining post-fix items (daemon whitelist / lock leak / host death, socket
  timeout, post-save host read failure, `remote` routing) remain covered by
  offline regression tests only; they were not re-run live here.  See
  `STATUS.md` §12.

## Decision

- Keep `import_xml` / `rebuild` save+cold-reopen behaviour; do not promote any
  capability based on this run (it re-verifies fixed paths, not a new capability).
- Record `remote --sim` on a fresh CLI invocation as an **open limitation** in
  `STATUS.md` §Known gaps and `UNSUPPORTED.md`; correct the "owned Project" wording
  in `RECIPES.md` / `COMMANDS.md` / `MIGRATION.md`.  Fix (e.g. route through the
  session daemon that owns the simulator, or drop the CLI command) requires a
  separate decision.  **Follow-up (P0d):** G35 was fixed by routing `remote --sim`
  through the session daemon that owns the simulator — see
  [P0d](P0d.md) (live `20261226T211126`); this record stays as the finding.
- Next live work (not done): daemon/lock/host-death fixes; a truly stuck host;
  visible-GUI coexistence.  Offline suite unchanged at 670 tests (12 skipped in
  CI without the sample archive; 11 skipped in the local run with
  `tests/archive/sample_FX5U.gx3` present).
