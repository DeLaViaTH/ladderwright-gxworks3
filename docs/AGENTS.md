# AGENTS — rules for agents working with gxw3-control

As of 2026-12-26.  Short, enforceable rules; the details are in
[STATUS.md](STATUS.md), [CAPABILITIES.md](CAPABILITIES.md),
[UNSUPPORTED.md](UNSUPPORTED.md), [RECIPES.md](RECIPES.md),
[RECOVERY.md](RECOVERY.md) and [PITFALLS.md](PITFALLS.md).

## 1. Read first, claim carefully

1. Read [STATUS.md](STATUS.md) and [CAPABILITIES.md](CAPABILITIES.md) before
   claiming any capability.  **`verified` = a receipt exists under
   `registry/evidence/` and `gxw3ctl caps --check` is green.**  `partial` /
   `unverified` / `blocked` are not support claims; do not promote them in
   prose.
2. Capability counts in docs come from `registry/capabilities.json`; refresh
   `docs/CAPABILITIES.md` with `tools/gen_capabilities.py` (never hand-edit
   it).  `python tools/check_docs.py` must stay green.
3. Receipts and `verified` are team-reviewed evidence under the same Windows
   account — **accident guards, not authorization**; flags/artifacts can be
   forged by the same account (proposal §3.7).

## 2. Trust floor (never skip)

- **Work on a copy.**  The original `.gx3` is touched only by C2
  `publish --apply` / `restore --apply`, after the run is `committed` and its
  cold reopen passed.  There is no "mutate in place" shortcut.
- **Preview → token → apply.**  For a mutating op, first run with `--dry-run`
  (or MCP without `token`) and the chosen `--run-dir`; apply with the same
  run dir and the returned token.  Tokens are state/kind/target bound; a
  failed pre-mutation check does not burn them; a new preview is needed after
  drift.  **Retry-until-APPLIED (G32):** `TOKEN_REPLAYED` means the token
  already reached APPLIED (the apply committed) — a token consumed by an
  attempt that did **not** commit (rejected / `outcome_unknown` /
  `saved_unverified`) stays retryable with the same token while every binding
  incl. `state_hash` still matches; those attempts write
  `rejected_receipt(_N).json` / `outcome_unknown_receipt(_N).json` /
  `saved_unverified_receipt(_N).json` / `no_op_receipt(_N).json`, and
  `receipt.json` exists only for the committed token apply.  Never auto-retry
  after `outcome_unknown`; never reuse a run dir that has a `receipt.json`
  (`RECEIPT_IMMUTABLE`, PITFALLS §25).
- **Strict gate.**  Validators → backup → import/rebuild → save → cold reopen
  (fresh hidden host) → fingerprint → receipt.  Do not disable checks,
  readback comparisons or cold reopen to "make it pass".  `committed` is the
  only success outcome; exit 3 / `rejected` / `outcome_unknown` are not
  success.
- **Never auto-retry after `outcome_unknown` / `HOST_TIMEOUT`.**  Inspect the
  file sha, flags, receipt and backup first; see [RECOVERY.md](RECOVERY.md).
- **No original mutation without C2 consent** (`--apply` for
  `publish`/`restore`/`save-as` overwrite/object ops/`import-plc-format`).
  Without `--apply` they are `POLICY_REFUSED` (exit 2).
- **`GX3_ATTACH` is read-only inspection.**  Every C1/C2 mutation on an
  attached / `GX3_ATTACH` project is refused `ATTACH_NOT_ALLOWED` before the
  host.  Close the GUI project, work on a copy, publish with `--apply`.
- **Real PLC / SLMP / C4 is hard-off in the `gxw3ctl` control plane**
  (`REAL_PLC_DISABLED`).  Do not try to re-enable it with env/flags/artifacts;
  `--allow-real-plc` is ignored.  The default host build also compiles out the
  real-PLC-only host ops and a listening host requires the launch-token hello,
  but `online_open`/`download`/`upload` stay callable for the simulator path and
  same-user code can bypass the guard.  Never run on a machine connected to a
  real PLC.
- **Window-layout invariant (C-1):** never minimize, move, resize or
  reposition GX Works3 / GX Simulator3 windows; only target-bound button
  clicks (`simui` RUN/STOP/RESET); new GUI/UIA paths need
  `--allow-gui-fallback`.

## 3. Live GX host / simulator conventions

- Run through the wrapper `gx3ctl.ps1` (medium integrity, ASCII path):
  `powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 ...`.
  A host launched from a low-integrity shell makes hidden GX Works3 abort;
  non-ASCII exe paths crash it; the host is x86 only.
- One hidden host per invocation; the host accepts one client.  For scripts
  that need many calls use `GX3CTL_ENTRY=<script.py>` with the wrapper, or
  the session daemon (`gxw3ctl session start|open|...`) which owns its host
  and serialises calls under a global lock.  One project = one GX process;
  close project/host in `finally` or the process and file lock remain.
- The simulator must be owned by this invocation (C3/C5): a foreign running
  GX Simulator3 is refused `SIMULATOR_FOREIGN`; FX5U simulator has no SLMP —
  use target-bound buttons.  Write devices that the program does not drive
  (e.g. `M10`, `D100`), otherwise a RUN program can overwrite your value and
  you get `READBACK_MISMATCH` (PITFALLS §13).
- Clean up: close sessions/projects, stop the daemon (`session stop`), stop
  the simulator; leave no `Gxw3Host.exe` / `GXW3.exe` / lock / `daemon.json`
  behind.  Stop orphan host processes by recorded PID (see RECOVERY §6).
- Hidden-host convention: `OpenProject` uses `lUserInterfaceMode=2` (hidden);
  the host is spawned lazily by the daemon on first `open`; `start_daemon`
  readiness is "live registry entry answers ping" (venv launcher pid differs
  from the daemon pid).  Visible-GUI coexistence is live-verified (E0d,
  `20261226T214941`): a visible GX GUI project A (`ui=0`) and a hidden-host
  copy B (`ui=2`) on a different file coexist as separate processes with no
  window/foreground change and no attach — keep `ui=2` as the default; the
  E0b/E0d decisions live in `registry/decisions.json` + `gxw3ctl/policy.py`.
- Session ids are target-bound; never pass a real/simulator/other-path target
  with a session id (`SESSION_TARGET_MISMATCH`).  Per-op timeouts: 120 s
  default, 300 s build/import style; timeout = `HOST_TIMEOUT` exit 124 with
  unknown state — recover, don't retry.  A second **write** `open` on a project
  that already has a live write session is `PROJECT_LOCKED`; re-attach with
  `session open --project P --extra SESSION_ID` (read-only open attaches).
  Calls that never ran appear in `skipped_calls`; `recovered_after_timeout` is
  only a timed-out running call's late completion and leaves the row `unknown`
  until a successful call (PITFALLS §21).  Calls are served FIFO in arrival
  order (`exec_order` on success); a timeout while still `queued` does NOT
  retire the host, while a timeout of a RUNNING call retires it (own host/GX
  PIDs only, via `Host.abort()`); close then open creates a fresh host
  (PITFALLS §28, live `20261226T221612`/`20261226T221845`).

## 4. Authoring rules that cost live rounds

- Ladder callers are two-stage: FB/FUN declaration first, then the caller
  with `allow_fb_call=True` (`edit_ladder` / `add_st_pou_with_caller`).  Do
  not put an FB/FUN declaration and an `FBCALL`/`FUNCALL` ladder caller in one
  import (`0x1903`/`6403`/136).  ST caller + FUN declaration in one import is
  allowed.
- Never name pins/labels after GX instruction mnemonics (`sum`, `sel`, ...):
  the caller rebuild fails with `0x1AA0` / `GX_REBUILD_FAILED`; use `vSum`,
  `vSel`.  Validators reject those names (`reserved_word`).
- A new ST **program** must be registered in the MAIN scan resource to run;
  current `authoring.build_import` / `add_st_pou` do this by default
  (`register_scan=True`; live-verified t16 `20261226T171420`); a program
  without it commits/compiles but reads `D0=0` (E2c `fun_st_caller_plain`).
- Warning-severity validation findings (`comment_too_long`, `empty_comment`,
  `fb_call_pin_type`, incl. derived FBCALL pin types) do **not** block
  authoring; only errors plus the authoring-promoted `fb_call_label_undeclared`
  do.  Warnings come back in `result["warnings"]` / `instruction_warnings` —
  report them, don't treat them as failure and don't ignore them (PITFALLS §24).
- Full list of limits: [UNSUPPORTED.md](UNSUPPORTED.md).

## 5. Evidence and docs discipline

- Do not invent numbers.  Counts come from `registry/capabilities.json`, the
  receipt dir or a command you ran; mark the read time ("as of 2026-12-26").
  Check `docs/CAPABILITIES.md` is generated, not hand-edited.
- A live run: keep raw results under `tests/work/...`, copy the raw JSON to
  `docs/experiments/data/<NAME>-results.json`, copy receipts to
  `docs/experiments/receipts/`, write the experiment doc, add a row to
  [VERIFY.md](VERIFY.md).  Receipts are immutable — never edit one.
- No auto-promotion: `evidence run` writes an evidence file; `evidence
  verify` checks it; `evidence promote` is the explicit review step.  Write
  capabilities need L4 (cold reopen).
- After doc/registry changes run: `tools/gen_capabilities.py --check`,
  `tools/check_docs.py`, `gxw3ctl caps --check`, the offline suite
  (`& '.venv\Scripts\python.exe' -W ignore -m unittest discover -s tests -t .`)
  and optionally `tools/offline_ci.ps1`.
- `AGENT_PROMPT.md` at the repo root predates the upgrade: its
  `GX3_ATTACH` mutation section is superseded — attach is read-only; follow
  this file, [MIGRATION.md](MIGRATION.md) and [STATUS.md](STATUS.md) instead.
- Keep `docs/STATUS.md` honest: gaps are listed there; do not delete a known
  gap to make a milestone look done.

## 6. Where things are

| Need | File |
|---|---|
| Honest status, gaps, milestones | [STATUS.md](STATUS.md) |
| Registry snapshot (generated) | [CAPABILITIES.md](CAPABILITIES.md) |
| Refusals and untested boundaries | [UNSUPPORTED.md](UNSUPPORTED.md) |
| Exact commands for each workflow | [RECIPES.md](RECIPES.md) |
| Failure semantics and recovery | [RECOVERY.md](RECOVERY.md) |
| Live run history | [VERIFY.md](VERIFY.md) |
| Idea/idea-licence origins | [provenance.md](provenance.md) |
| CLI commands (parser-checked) | [COMMANDS.md](COMMANDS.md) |
| Migration from the old API | [MIGRATION.md](MIGRATION.md) |
| Simulator boundary | [SIMULATOR.md](SIMULATOR.md) |
| Lessons with evidence | [PITFALLS.md](PITFALLS.md) |
| Live experiment records | [experiments/](experiments/) |
| Changes | [CHANGELOG.md](CHANGELOG.md) |
