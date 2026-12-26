# MIGRATION — from the pre-upgrade `gxw3-control` scripts to the gated toolchain

The upgrade keeps the old CLI surface (all 35 original commands still exist)
and the same `gx3ctl.ps1` wrapper / hidden host, but changes the **semantics**
of mutating calls.  This file lists what changed, what is refused now, and how
to do the old task with the new flow.

## Exit codes and output

| Code | Meaning |
|---|---|
| 0 | envelope `ok=true` |
| 1 | failure: write/read failure, doctor, caps check, receipt write failure, selftest |
| 2 | refused by policy / input / token / locked / validation (`ok=false`, `error.code`) |
| 3 | verification failure (`GX_IMPORT_ERRORS`, `COLD_REOPEN_FAILED`, `PUBLISH_REFUSED` re-verify, …) |
| 124 | host/session timeout |
| 255 | host unavailable |

Every command prints **one JSON object** on stdout (`ok`, `command`, `data`,
`checks`, `steps`, `receipt`, `error`); `--json` pretty-prints it.  Do not grep
for `ERROR:` strings.  Error objects carry `code`, `gx_code`, `stage`,
`remediation`, `retriable`, `details`.

## Command-by-command changes

| Old usage | Now |
|---|---|
| `import-xml`, `apply-xml`, `write-st`, `write-ladder`, `add-st`, `add-ladder`, `apply-model` mutate directly | **Gated**: preflight policy, backup, export snapshot, payload validators (L1), import `errors==0`, rebuild errors (`GX_IMPORT_ERRORS`/`GX_REBUILD_ERRORS`), presence checks, post-import body checks, `save`, **cold reopen** (new hidden host + export + semantic diff), offline fingerprint, immutable receipt.  Rebuild/save are skipped when errors > 0. |
| a failed payload may still leave GX memory dirty | The work file stays byte-identical on rejection; the receipt records `outcome=rejected`; rebuild afterwards if the hidden GX session is dirty. |
| no preview | `--dry-run` (or `preview`) writes `preview.json`, `preview_receipt.json`, a bound single-use `token.json` and returns `token` + `run_dir`.  Apply with `--token T --run-dir R` (same dir). A state/payload/kind/target change is refused without burning the token; replay **after APPLIED** is `TOKEN_REPLAYED`, while a consumed-but-not-applied retry is allowed with the same token while every binding incl. `state_hash` still holds (G32, t43; drift → `TOKEN_STATE_MISMATCH`).  Failed token-bearing attempts write side receipts (`rejected_receipt(_N).json` / `outcome_unknown_receipt(_N).json` / `saved_unverified_receipt(_N).json` / `no_op_receipt(_N).json`); `receipt.json` exists only for the committed/APPLIED apply. |
| `save` saved blindly | `save` runs the same gate: backup, save, cold reopen, fingerprint, receipt; `--dry-run` previews.  The receipt now also carries `canonical_sha256`. |
| no backups | Rolling backup in `%LOCALAPPDATA%\gx3host\backups\<project-id>\` (10 kept), LKG in `last_known_good/` (5).  `recover PROJECT` opens the project and runs a **gated rebuild + before/after diff** (it is not a read-only report); backup/LKG files live in the state dir and are applied with `restore ... --apply` — see [RECOVERY.md](RECOVERY.md). |
| `GX3_ATTACH=1` + mutate a GUI project | **Removed for mutation**: attach is read-only inspection; mutations are refused with `ATTACH_NOT_ALLOWED` before any host call.  Work on a copy and use `publish`. |
| `attach-info` + add-st on a GUI project | Use `attach-info`/`export-xml` for inspection only.  To change the project, close it in GX Works3, copy it, edit the copy, `publish --from-run RUN --to ORIGINAL --apply`. |
| `upload-project` / real PLC download / SLMP | `REAL_PLC_DISABLED` (refused by the control plane; not a host boundary). `upload` still works against the **simulator**. |
| `download(stop_sim=True)` clicks STOP | Kept; the STOP click is target-bound (visible pid/title/button check), recorded as `gui_action` in the receipt, and window layout is never changed; `--no-stop`/`stop_sim=False` does not click. |
| `download --allow-real-plc` | Flag accepted but ignored; real PLC stays disabled. |
| `comments` did not exist | `comments export|diff|apply`; apply merges the **full** existing list + changes − explicit `--remove`; Z/index devices are rejected before any host call; readback checks every entry. |
| `remote run/stop/reset PROJECT --sim` | New contract routes through the target-bound button click with policy/ownership checks and a committed receipt. **G35 fix (P0d):** with a live session-daemon session for the project, the click routes through that session's simulator-owning `Project` (`data.via="session"`, `session_id`); `run`/`reset` auto-start an owned simulator, `stop` needs one already owned. Without a daemon session the one-shot CLI still has no owned simulator and refuses `SIMULATOR_NOT_RUNNING` / `SIMULATOR_FOREIGN`; use the daemon session (`session start` + `session open --project P`) or an in-process API script that called `sim_start()`. `--run-dir` is supported. |
| direct `.gx3` inspection scripts | `gx3-read --section summary|config|progress|comments|labels|programs` (offline, read-only, cache under state dir, never writes the archive). |
| batch scripts reading no receipts | Every mutation returns `receipt` (path) and embeds the summary; receipts are immutable per run dir. Start a new run dir per mutation. `evidence run --receipt R` records a capability evidence file; promotion is a separate explicit `evidence promote`. |
| `caps` did not exist | `caps [--check] [--status] [--kind]` against `registry/capabilities.json`; README claims marker is checked by `python tools/check_docs.py`. |
| N parallel scripts invoking GX | One host per process still; for serialised multi-call use, `session start`, then `session open PROJECT`, `session status`, `session close` (single writer per project via locks) or the MCP stdio server (`python -m gxw3ctl mcp`, tools require a `session_id`).  See `docs/STATUS.md` for M2 limits. |

## Recommended flow for a real change

1. `Copy-Item project.gx3 work.gx3` (never open the original writable).
2. `gxw3ctl validate --xml payload.xml` (offline; fix findings first).
3. Dry run preview: `gxw3ctl apply-xml work.gx3 payload.xml --dry-run --run-dir C:\runs\change1`
   → check `preview.json`, `validations`, and `token`.
4. Apply: `gxw3ctl apply-xml work.gx3 payload.xml --run-dir C:\runs\change1 --token <token>`
   → `outcome=committed`, `cold_reopen.ok=true`, `receipt.json`.
5. Publish over the original (C2): `gxw3ctl publish --from-run C:\runs\change1 --to project.gx3 --apply`
   → backup of the old original + hash check + receipt.
6. If needed: `gxw3ctl restore project.gx3 <backup-path> --apply`.
7. Record evidence for a capability only after review:
   `gxw3ctl evidence run --ids <cap> --receipt <receipt.json> --level L2|L4 --reviewer <name>`
   then `gxw3ctl evidence verify <cap>` and `gxw3ctl evidence promote <cap>`;
   `gxw3ctl caps --check` and `python tools/check_docs.py` must stay green.

## Python API changes

- `Project.apply_xml/write_st/write_ladder/edit_ladder/add_st_pou/add_ladder_pou/apply_model/apply_comments`
  accept `dry_run`, `run_dir`, `token`; dry-run returns `token`.
- `Transaction(project, run_dir).preview(op, **params)` → `.apply(token)`.
- New modules: `transaction` (`publish`, `restore`, `evidence`), `commit` (gate),
  `receipts`, `state` (backup/token/audit), `policy`, `registry`, `doctor`,
  `fingerprint`, `xmldiff`, `model.ladder`, `model.comments`, `session`,
  `mcp_server`, `gx3file`.
- `GxWorks3.cold_reopen(path, warm_export)` opens a fresh host to verify a saved file.
- `Project.info()` returns `{plc_type, flags, pous, global_labels, sdts}` (used by the session/MCP).

## Call-site inventory (`D:\work\gxworks-work`)

Counted 2026-12-26 over the pre-upgrade script corpus
`D:\work\gxworks-work` (the `Project.*` call sites the upgrade must keep
working).  Method: parse `gxw3ctl/api.py` `class Project` public methods
(68 at count time) and regex `.<method>(` over every `.py` file under that
directory; `gx.open(` counted separately.  The scripts were **not** rewritten
by this inventory (read-only count; scripts outside this repo are not edited).

| Metric | Count |
|---|---|
| `.py` files in `gxworks-work` | **128** (plus 17 `.ps1`, 12 `.txt`) |
| files referencing `gxw3ctl` / `GxWorks3` | 92 |
| files calling at least one public `Project` method | 69 |
| **`Project.*` call sites** | **479** |
| distinct public `Project` methods called | 21 of 68 (47 have no call site in this corpus) |
| `gx.open(` call sites | 31 (in 31 files) |

The proposal's "~300 scripts" figure is not what exists at this path at count
time: the enumerated corpus is 128 `.py` files (92 gx-related).  The numbers
above are the actual count for this directory, not an estimate.

Top `Project.*` methods by call sites:

| Method | Sites | Method | Sites |
|---|---|---|---|
| `flags` | 71 | `is_online` | 10 |
| `close` | 69 | `pous` | 8 |
| `export_xml` | 66 | `read_ladder` | 5 |
| `write_devices` | 55 | `online_close` | 3 |
| `rebuild` | 42 | `download` | 1 |
| `import_xml` | 32 | `read_st` | 1 |
| `read_devices` | 30 | `info` | 1 |
| `sim_stop` | 25 | `global_labels` | 1 |
| `save` | 22 | `validate` | 1 |
| `is_simulating` | 18 | `error_message` | 1 |
| `sim_start` | 17 | | |

Top files by `Project.*` call sites:

| File (under `gxworks-work\`) | Sites |
|---|---|
| `wh_v2_t7.py` | 18 |
| `quick_test_rm.py` | 17 |
| `wh_v3_deploy.py` | 16 |
| `wh_sim_bug.py` | 12 |
| `wh_sim_diag.py` | 12 |
| `wh_sim_diag2.py` | 12 |
| `wh_v2_deploy.py` | 12 |
| `wh_apply_fix.py` | 11 |
| `wh_unload_test.py` | 11 |
| `wh_v2_test.py` | 11 |
| `ensure_clean.py` | 10 |
| `wh_btn_logic_test.py` | 10 |
| `wh_cm_test.py` | 10 |
| `wh_dedupe_m530.py` | 10 |
| `wh_unload_deploy.py` | 10 |

Old → new example (one of the common patterns in those scripts):

```python
# old (mutates directly; no preview/backup/receipt)
with GxWorks3() as gx:
    p = gx.open(r"D:\work\proj_copy.gx3")
    p.import_xml(payload)
    p.rebuild()
    p.save()
    p.write_devices(bits={"M10": 1}, words={"D100": 1234})
    p.sim_stop()
```

new flow: work on a copy; `import-xml`/`apply-xml` with `--dry-run` then
`--token` (same `--run-dir`), which gates validators → backup → import →
rebuild → save → cold reopen → fingerprint → receipt; device writes and
simulator stop go through `write` / `sim_stop`-style C3 calls with receipts;
publish over the original only with `publish --from-run RUN --to original
--apply`.  Exact commands: [RECIPES.md](RECIPES.md).  The original
`p.save()` call must become the gated `save` (or the apply's save) — it is no
longer a blind save.

## Command count (M0 deviation, documented)

This build exposes **54 CLI commands** (`gxw3ctl.__main__.command_names()`)
while the proposal's M0 target said 35.  This is a documented deviation
(audit G18), not a defect: the 35 original names and positional arguments are
kept (above), and the M0/M1/M2 surface (`save`, `save-as`, `comments`,
`verify`, `preview`, `recover`, `restore`, `caps`, `doctor`, `selftest`,
`evidence`, `session`, `mcp`, `fingerprint`, `gx3-read`, `validate`,
`diff-xml`, `rename-object`, `delete-object`, `change-plc-type`, ...) added
the rest.  `python tools/check_docs.py` checks the documented command list in
[COMMANDS.md](COMMANDS.md) against the parser exactly; the count is not
pinned to 35.

## What did not change

- `install.ps1`, the x86 COM host (`bin/Gxw3Host.exe`), `GXW3Call.dll` OpenIF 35,
  and the 32-bit `GXW3Call` type library.
- Hidden UI mode 2 for opens/creates; the `simui` click helper for the visible
  GX Simulator3 window (now target-bound and layout-guarded).
- The 35 original command names and most positional arguments; `gx3ctl.ps1`
  and `GX3CTL_ENTRY` scripting.
