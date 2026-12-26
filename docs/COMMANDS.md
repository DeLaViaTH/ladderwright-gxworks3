# gxw3ctl CLI commands

This list is checked against `gxw3ctl.__main__.command_names()` by
`python tools/check_docs.py`; adding or removing a parser command without
updating this file fails the docs check.  Every command prints exactly one JSON
envelope (`ok`, `command`, `data`, `checks`, `steps`, `receipt`, `error`) and
`--json` pretty-prints it; without `--json` the same object is printed compactly.
`--run-dir DIR` selects the run directory (preview + apply must share it when a
token is used).  Mutation safety classes (C1/C2/C3/C4/C5) are described in
`docs/STATUS.md`; real-PLC commands are refused by the control plane (`REAL_PLC_DISABLED`; control-plane
policy only — see README "Trust boundary").
Every command also accepts `--allow-gui-fallback` (C5 policy op `gui_fallback`;
without it a *new* GUI/UIA path is refused `GUI_FALLBACK_REQUIRED`).  The flag is
plumbing + guard only — no new UIA/GUI path exists in this repo, and the
established target-bound `simui` RUN/STOP/RESET clicks need no flag.

## Read / inspection

- `version` — client version and protocol.
- `catalog` — OpenIF version, CPU series/catalog (host required).
- `info` — open a project read-only: PLC type, flags, POUs.
- `pous` — list POUs.
- `export-xml` — write the whole project PLCopen XML export to a file.
- `export-object` — export one object's XML.
- `read` — read devices (requires the simulator/online session; policy gated).
- `status` — online/simulator status.
- `monitor` — poll devices (requires simulator/online session).
- `hardware` — read hardware configuration.
- `pou-info` — inspect one POU via the XML export.
- `read-st` — read ST body of a POU.
- `read-ladder` — read ladder rows; `--flat` returns the legacy instruction list.
- `attach-info` — report whether a project is open in a visible GUI and whether it is attached.
- `validate` — offline validators v2 on `--xml FILE` (or the project export); findings carry severity, code and fix.
- `diff-xml` — semantic diff of two exports (`--area pous|comments|labels|sdts|tasks|settings`).
- `caps` — capability registry: list, `--status/--kind` filters; `--check` validates evidence and exits 1 on problems.
- `doctor` — environment/doctor checks; `--offline` skips host spawn (a true no-host path: 15 checks incl. the offline-only `registry_check`, with `host_spawn`/`openif_version`/`host_bits` reported "skipped (offline mode)"; tests `tests/test_doctor.py`); without `--offline` it spawns the hidden host (14 checks live); `--pin-host` writes the host pin.
- `selftest` — registry self-test (ids unique, checks non-empty, host pin).
- `fingerprint` — offline `.gx3` fingerprint (ZIP config/progress/stdb level).
- `gx3-read` — offline read-only `.gx3` reader (`--section summary|config|progress|comments|labels|programs`).
- `session` — session daemon client (`list|status|start|stop|open|close`); daemon calls use per-op timeouts (120 s default, 300 s build/import style, or `timeout` 0.01–3600 s on the call; a call that exceeds it returns `HOST_TIMEOUT` exit 124 with `outcome_unknown` and `leave_state=unknown`, and the row stays `unknown` until a later successful call); a session id is target-bound and never valid for a real PLC. `open` without `--extra` on a project that already has a live **write** session is refused `PROJECT_LOCKED` (stage `session`, exit 2, `details.holder`); re-attach explicitly with `session open --project P --extra SESSION_ID` (a read-only open attaches automatically). After t24/t38/t42: active calls are a `call_id`-keyed `inflight` map (`queued`/`running`), the timeout marks only its own call, queued calls that never ran are recorded in `skipped_calls` (`reason: timeout|closed|gone`), `recovered_after_timeout` is only the late completion of a timed-out running call, and `close` refuses queued calls (`SESSION_ERROR`, exit **1** over the wire — the daemon response carries `exit_code` (t48), `reason=session_closed`).
- `mcp` — run the stateless MCP stdio server (project tools via the session daemon). File-mutating tools are two-step: call without `token` → forced preview (`preview_required`, `token`, `run_id`, `run_dir`); call again with `token` + `run_dir` → apply. `token` + `run_dir` + `dry_run` is verify-only (`verify_only=true`, `token=None`, binding checked without consuming/mutating; MCP answers `NOT_COMMITTED`). Every project tool accepts an optional `timeout` (number, 0.01–3600 s) forwarded to the daemon call; invalid/overflow values are `INVALID_INPUT`. Simulator/device tools are single-step and policy-gated. `project_open` does not forward `session_id`: after a write session is open, call `project_close` first or reuse the `session_id` from the first open.

## Import / authoring (gated; C1 by default)

- `import-xml` — import a PLCopen XML payload through the strict gate (backup, validations, rebuild/save checks, cold reopen). `--dry-run` previews and issues a token; `--token` applies a preview.
- `apply-xml` — full-project XML apply (same gate) with optional `--no-rebuild/--no-save`.
- `apply-model` — add SDTs / global labels / POUs from a JSON model in one import.
- `write-st` — rewrite an existing ST POU body.
- `add-st` — add a new ST POU (default: function block; `--type function|program`); `--type function` needs `--return-type INT` and at least one `--var "VAR_INPUT:inA:INT"` input (`--var` is `CLASS:NAME:TYPE`); the ST body assigns the function name (`F_Add := inA + inB;`). A new **program** is registered in the MAIN scan resource by default (`register_scan=True`; `--type program` / API opt-out `register_scan=False`); a program without it compiles but never executes (E2c). A ladder caller uses the native `FUNCALL` block via `edit-ladder`/`write-ladder` (`allow_fb_call`); a function declaration and its caller must be two separate imports (E2b).
- `write-ladder` — rewrite an existing ladder POU body (comment rows must start a rung).
- `add-ladder` — add a ladder function block POU (no FBCALL/END in the payload).
- `comments` — device comments: `export`, `diff` (offline: `comments diff --before a.xml --after b.xml`; a missing side is `INVALID_INPUT` exit 2), `apply` (full-list merge by default; explicit `--remove`; Z/index devices refused before any host call).
- `preview` — preview an apply with the current export; prints run_dir, checks and token (same as `--dry-run` for apply-xml).

## Mutating lifecycle / verification

- `create` — create a new project (CPU/language), optional `--rebuild --save`.
- `rebuild` — RebuildProject(2,1) through the gate; errors>0 blocks save.
- `build` — BuildProject through the gate (warnings recorded, 0x1AA4 allowed).
- `save` — verified save: backup, save, cold reopen (fresh hidden host), fingerprint, receipt; `--dry-run` previews only and issues a token; `--token` applies a preview (two-step, bound to the preview state/kind/target).
- `save-as` — save a copy under a new path (C1 for a new path; overwriting an existing target is C2 and needs `--apply`).
- `publish` — publish a committed, cold-reopened run copy over the original copy (C2, `--apply`; backups + hashes + receipt).
- `restore` — restore a hash-checked backup over a project (C2, `--apply`).
- `recover` — open a (work-copy) project, run a **gated rebuild**, compare the export before/after (`diff_equal`) and report flags/outcome/receipt. It does **not** list runs/backups/LKG (the backup/restore commands do; see `RECOVERY.md` §4). Not a read-only report — do not point it at an original you did not intend to touch; see `RECOVERY.md` §3.
- `verify` — CompareProject with another project file. No `--report-dir` CLI flag exists (that is API-only).
- `import-plc-format` — import SYSTEM/CPU/UNIT.PRM from a `$MELPRJ$` folder (C2, `--apply`).
- `export-plc-format` — export PLC-format files to a folder.
- `rename-object` — rename a POU/object (C2, `--apply`).
- `delete-object` — delete a POU/object (C2, `--apply`).
- `change-plc-type` — change the project PLC type (C2, `--apply`).

## Simulator / transfer (simulator only; real-PLC refused by the control plane)

- `sim-test` — start the simulator, read a few devices, stop.
- `download-files` — list the download file set.
- `plc-files` — list PLC files on a drive.
- `download` — download to the **simulator** (default `stop_sim=True` may click the target-bound GX Simulator3 STOP button; `--no-stop` skips it; `--allow-real-plc` is ignored).
- `upload` — upload from the **simulator** (project upload from a real PLC is `REAL_PLC_DISABLED`).
- `remote` — `remote <run|stop|pause|reset> PROJECT --sim [--run-dir DIR] [--slmp HOST:PORT]`: requires `PROJECT` + `--sim` for run/stop/reset. **G35 fix (P0d):** when a live session daemon has an open session for the project (`session start` / `session open --project PROJECT`), the click is routed through that session's `Project` — the daemon keeps the simulator-owning instance alive (`data.via="session"`, `data.session_id`, `data.sim_started` when `run`/`reset` started the simulator). `run`/`reset` first ensure an owned simulator (`sim_start` when none is running); `stop` never starts one (no owned running simulator → `SIMULATOR_NOT_RUNNING`/`SIMULATOR_FOREIGN`). The click still goes through `plc_run`/`plc_stop`/`plc_reset` (C5 policy/ownership gate, target-bound `BM_CLICK`, audit, committed receipt with `gui_actions`; `data.window` = clicked button hwnd). **No daemon session:** the one-shot CLI opens a fresh `Project` that cannot own an already-running simulator, so it refuses `SIMULATOR_NOT_RUNNING` / `SIMULATOR_FOREIGN` before any click (use the daemon session or an in-process API script). `--sim` without `PROJECT` and neither flag for run/stop/reset are `INVALID_INPUT`; `pause` is `GUI_BUTTON_UNAVAILABLE`; `--slmp` is `REAL_PLC_DISABLED`.
- `write` — write devices (requires simulator/online session; C3/C4 policy).

## Evidence

- `evidence` — `run` (record an evidence file from an existing receipt; never auto-promotes), `verify`, `promote` (explicit review step; write capabilities need L4 + cold reopen).
