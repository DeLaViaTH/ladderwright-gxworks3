# U-12b — live doctor host run + live read-only evidence sweep

| | |
|---|---|
| Date | 2026-12-26 16:36–16:39 (Asia/Bangkok; doctor stamp `20261226T163635`, sweep stamp `20261226T163928`) |
| Engine | GX Works3 1.130.0.1, OpenIF 35, FX5U, hidden host |
| Commands | `gx3ctl.ps1 doctor --json` (no `--offline`) · `python -m gxw3ctl selftest --json` · `GX3CTL_ENTRY=tools\live_evidence_sweep.py gx3ctl.ps1 --seed 20261226 --json` |
| Raw data | [data/DOCTOR-live.json](data/DOCTOR-live.json) · [data/U12B-live-sweep-results.json](data/U12B-live-sweep-results.json) |
| Receipt | [receipts/U12B-live-sweep-20261226T163928.json](receipts/U12B-live-sweep-20261226T163928.json) (run id `20261226T093945Z-c50443`) |
| Work dirs | `tests/work/live_doctor/20261226T163635/` (doctor/selftest raw stdout) · `tests/work/live_sweep/20261226T163928/` (work copy, host log, results, receipt copy) |
| Boundary | one work copy of the sample in `tests/work/live_sweep/`; read-only probes; no simulator; no download; no real PLC; no original project touched; no edits to `gxw3ctl/` core, `STATUS`, backlog, README or `registry/` |

## Question

1. **Doctor full, live**: does `doctor` pass with the real host spawn (no
   `--offline`) on this machine, and does `selftest` confirm the registry is
   consistent for the current capabilities/operations?
2. **Live evidence sweep**: do a fixed set of read-only probes give identical
   per-probe results in a seed-shuffled order over two same-order passes
   through ONE real hidden host/session, with no state leak on the registry,
   the sample archive or the work copy, recorded as a receipt-shaped run
   record without promoting anything?

## Part 1 — doctor (live host) and selftest

Steps:

1. `powershell -NoProfile -ExecutionPolicy Bypass -File gx3ctl.ps1 doctor --json`
   WITHOUT `--offline`; raw stdout kept as
   `tests/work/live_doctor/20261226T163635/doctor.stdout.txt`; exit code `0`.
   The captured JSON envelope was written to `docs/experiments/data/DOCTOR-live.json`.
2. `python -m gxw3ctl selftest --json` (`.venv` Python); raw stdout kept as
   `tests/work/live_doctor/20261226T163635/selftest.stdout.txt`; exit code `0`.
3. Process check after doctor: no `GXW3`, `Gxw3Host` or `Simulator3` process
   left.

Doctor result: envelope `ok=true`, `command=doctor`, `error=null`; `summary`
`{total: 14, failed: 0, warnings: 0}`.

| Check | ok | Message |
|---|---|---|
| `python_version` | true | Python 3.13.7 |
| `host_exe` | true | host exe: `D:\work\gxw3-control\bin\Gxw3Host.exe` |
| `host_path_ascii` | true | host exe path is ASCII |
| `host_sha_pin` | true | host sha256 `51d61f055c4b` (pinned `51d61f055c4b`) |
| `integrity` | true | process integrity: high |
| `gxw3call_dll` | true | `GXW3Call.dll`: `D:\Program\MELSOFT\GPPW3\GXW3Call.dll` |
| `gx_works3_version` | true | GX Works3 1.130.0.1 (expected 1.130) |
| `gx_running` | true | GXW3.exe running: False |
| `simulator_window` | true | GX Simulator3 windows visible: 0 |
| `state_dir_writable` | true | writable: `C:\Users\user\AppData\Local\gx3host` |
| `temp_writable` | true | writable: `C:\Users\user\AppData\Local\Temp` |
| `host_spawn` | true | host started; OpenIF 35, 32-bit |
| `openif_version` | true | OpenIF version 35 (expected 35) |
| `host_bits` | true | host bits: 32 |

`checks[]` in the envelope carries the same 14 rows with `want=true`, `got=true`,
`ok=true`, `gating=true`.

Selftest result (`ok=true`, `command=selftest`, exit `0`):

| Field | Value |
|---|---|
| `registry_problems` | `[]` |
| `ids_unique` | true |
| `operation_checks_non_empty` | true |
| `operations` | 42 |
| `all` | 56 |

Registry summary at the same time (from the sweep's registry probe): 56
capabilities — `verified 8`, `partial 26`, `unverified 20`, `blocked 2`;
`operation 42`, `probe 14`, `negative 0`, `scenario 0`.

Two truthful observations about the doctor output (not failures):

- `gx_running` and `openif_version` are `ok=true` but keep
  `severity="warning"`; doctor's `summary.warnings` counts only non-ok
  warning rows, hence `warnings: 0`.  The severity label is informational here.
- Doctor was invoked without a project argument, so the project checks
  (`project_exists`, `project_not_locked`, `project_path_allowed`) did not run
  in this live pass.

## Part 2 — live read-only evidence sweep

Tool: `tools/live_evidence_sweep.py` (new).  It copies
`tests/archive/sample_FX5U.gx3` to `tests/work/live_sweep/<stamp>/project.gx3`,
starts ONE own hidden host (`Host(use_env_port=False)`) with one `GxWorks3`
session, opens the copy **read-only**, and runs 13 probes in a
`random.Random(seed).shuffle` order twice (same order, export cached per pass
and re-exported each pass).  After **every** probe the sha256 of
`registry/capabilities.json`, the sample archive and the work copy is compared
with the pre-sweep value; any change is a leak.  The run record is built with
`receipts.new_receipt`, carries `seed` + `order` + both `passes`, and its
outcome is `committed` only when `same_order_identical` and `leak_free` and
`all_probes_ok` are true; otherwise `rejected`.  Nothing is promoted (the
registry is never edited).

Run: `GX3CTL_ENTRY=tools\live_evidence_sweep.py gx3ctl.ps1 --seed 20261226 --json`
(exit `0`).  Seed `20261226` produced this order (not the sorted order):

```
project.export_xml, project.pous, xmldiff.export, gx3file.reader,
project.open_readonly, validators.export, caps.registry_check,
project.read_ladder, policy.classify, project.info, comments.model,
receipts.validation, gx3.fingerprint
```

Per-probe results (pass 1; pass 2 was JSON-identical):

| Probe | ok | Result |
|---|---|---|
| `project.export_xml` | true | canonical sha `163b2476…b57c`; canonical 626,240 chars; raw export 715,452 chars; validators ok, 0 errors / 0 warnings / 0 findings |
| `project.pous` | true | `["ProgPou"]` |
| `xmldiff.export` | true | canonical sha `163b2476…b57c` (same twice); self-diff equal; added/removed/changed 0 |
| `gx3file.reader` | true | FX5U, unit id 528, title `Coffe`; 83 members; 23 ladder blocks; 18 label rows; 2,919 device comments; archive sha `3b6698f5…b262` |
| `project.open_readonly` | true | `readonly=true`; flags `compiled=true, modified=false`; project id type `str`; copy sha `3b6698f5…b262` |
| `validators.export` | true | 0 errors, 0 warnings, 0 findings, codes `[]` |
| `caps.registry_check` | true | 0 problems; 56 capabilities (`verified 8 / partial 26 / unverified 20 / blocked 2`) |
| `project.read_ladder` | true | `ProgPou`: 62 rows, row digest `ae2c46eb…bd6d`; first `LD X1`, `OUT Y3`, `LD M1`; last `RST M1`, `END` |
| `policy.classify` | true | `upload_project C4`, `download C3`, `write_devices C3`, `publish C2`, `restore C2`, `save C1`, `export_xml C0`, `read_ladder C0` |
| `project.info` | true | keys `flags, global_labels, plc_type, pous, sdts`; plc_type `{name FX5U, series 11, type 528}`; pous `["ProgPou"]`; 1 global label; 0 SDTs |
| `comments.model` | true | 2,919 devices / 2,919 comment numbers; sample `SD0 Latest Error Code`, `SD1 Latest Error Time (Year)`, `SD10 Error Code [0]`, `SD100 Information[0] Error Information [19]`, `SD10050 IP Address Setting`; `Z0`/`D100Z0` refused, `D100` accepted |
| `receipts.validation` | true | constructed receipt `[]` problems; empty object 35 problems; real receipt `E0-save-20261226T080011Z-a332bc.json` `[]` problems |
| `gx3.fingerprint` | true | `level=zip_config_progress_stdb`, progress 0 errors / 0 warnings, unit FX5U, title `Coffe`, sha `3b6698f5…b262` |

Run-level result:

| Check | Result |
|---|---|
| Seed / order | `20261226`; shuffled order above, both passes in the same order |
| Passes | pass 1 16:39:28–16:39:41, pass 2 16:39:41–16:39:42; 715,452 raw export chars in BOTH passes |
| `same_order_identical` | true — the two passes' per-probe results are JSON-identical |
| `leak_free` | true — no per-probe leaks, no post-cleanup leak |
| `all_probes_ok` | true — 13/13 |
| Hashes before = after | registry `bd89805e…3809`; sample `3b6698f5…b262`; work copy `3b6698f5…b262` (all unchanged) |
| Receipt outcome | `committed` (run id `20261226T093945Z-c50443`, op `evidence_sweep`, level C0, approval `not_applicable`) |
| Receipt checks | `same_order_identical` / `leak_free` / `all_probes_ok` all true and gating; `cleanup_ok` true (non-gating) |
| Receipt steps | `pass1` ok, `pass2` ok, `host_stop_cleanup` ok |
| Receipt validations / diff | validations `ok` with 0/0/0; diff_summary canonical sha `163b2476…b57c`, self-diff equal |
| Leave state | `{modified: false, compiled: true}` |
| Promotion | `none: no registry/capabilities.json change, no auto-promotion` |
| Cleanup | own host pid 752 exited; GX child `GXW3.exe` pid 4356 not alive after close; copy not locked; invoked via `gx3ctl.ps1` (wrapper port present); after the command returned: 0 `GXW3`/`Gxw3Host` processes |

Cleanup note: the in-tool `running_images` snapshot lists `Gxw3Host.exe` because
the `gx3ctl.ps1` wrapper's own host is still alive while the entry script runs;
it is closed by the wrapper when the entry returns, and the external check right
after the command found no `GXW3`/`Gxw3Host` process.

Transparency: a first live run `20261226T163856` (run id
`20261226T093914Z-2be5e1`) also committed with the same order, seed and
canonical hash.  The tool was then changed only so `project.read_ladder`
returns its rows as structured dicts instead of `repr` strings; the final run
`20261226T163928` above supersedes it (kept under `tests/work/live_sweep/`).

## Findings

1. **Doctor full, live**: all 14 checks pass on this machine (host spawn, OpenIF
   35, 32-bit, host sha pin match, high integrity, GX Works3 1.130.0.1, state
   and temp dirs writable); exit 0.
2. **Selftest**: registry consistent — 42 operations / 56 capabilities, unique
   ids, every operation has non-empty checks; exit 0.
3. **Live sweep**: a 13-probe read-only set ran twice in one seed-shuffled
   order through one hidden host on a work copy: identical results, no leak on
   the registry/sample/copy, all probes ok, cleanup clean; the receipt-shaped
   run record is `committed` with seed+order+passes, and nothing was promoted.
4. The sample export is semantically stable in both passes (canonical hash
   `163b2476…b57c`, self-diff equal); the offline `.gx3` reader on the live copy
   agrees with the archive (2,919 comments, 23 ladder blocks, 18 labels).

## Limits

- **Read-only only**: no mutating probe, no cold reopen, no simulator, no
  download, no real PLC; the sweep cannot verify write capabilities and does
  not replace per-capability `evidence run` + review.  It produces a run record
  for the read-only surface, not a verification of any capability.
- **No promotion**: registry sha unchanged before/after and no cap status was
  changed; a reviewer/manual promotion and a `docs/VERIFY.md` run-history entry
  are outside this task (STATUS/backlog/README/registry untouched here).
- One machine / one GX build / one copy / one host / one read-only project
  handle; 13 probes, one seed, two same-order passes only.  Raw export bytes are
  not compared (canonical hash + self-diff are used, per E0).
- Doctor ran without a project path, so the project lock/path checks were not
  exercised live; visible-GUI coexistence was not tested.
- The in-tool process image snapshot includes the `gx3ctl.ps1` wrapper host (see
  cleanup note); the tool's own host and GX child were verified gone.

## Decision

- U-12b live doctor: **passes** on this machine in full mode (real host spawn);
  `selftest` passes.  Keep both as-is.
- Keep `tools/live_evidence_sweep.py` as the live read-only sweep tool; the
  final receipt is the run record for seed `20261226` at
  `docs/experiments/receipts/U12B-live-sweep-20261226T163928.json`.
- No promotion from this run.  The read-only surface (open -> info / pous /
  read_ladder / export -> validators / xmldiff / comments / reader /
  fingerprint / policy / receipts) is exercised end-to-end against a real
  hidden host with leak-free evidence.
- Follow-up for the team's doc sync (captain/scribe, out of scope here):
  STATUS/backlog/VERIFY entries for U-12b.
