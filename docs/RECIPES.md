# RECIPES — proven workflows with exact commands

As of 2026-12-26 on GX Works3 1.130.0.1 / FX5U / hidden host (and GX Simulator3
where stated).  Every recipe below uses a CLI command that exists in
[COMMANDS.md](COMMANDS.md) / `gxw3ctl.__main__.command_names()` (checked by
`tools/check_docs.py`).  Paths are examples — choose your own under
`C:\work\...`.

Conventions:

- Run through the wrapper only (`gx3ctl.ps1`; medium integrity, ASCII path).
  `$W` is the wrapper; `$P` is a **work copy**, never the original except the
  two C2 recipes (`publish`, `restore`) that pass `--apply`.
- Every command prints one JSON envelope (`ok`, `data`, `checks`, `steps`,
  `receipt`, `error`); `--json` pretty-prints it.  Exit codes: 0 ok, 1
  failure/`outcome_unknown`, 2 refused/invalid, 3 verification failed, 124
  timeout, 255 host unreachable.
- `--run-dir DIR` is a **directory override** (`state.run_dir`).  Preview and
  its apply must pass the **same** `--run-dir`; a run dir that already has a
  terminal `receipt.json` is immutable (`RECEIPT_IMMUTABLE`) — use a new run
  dir per mutation.  Run-dir files (see [RECOVERY.md](RECOVERY.md) §5):
  `preview.json` + `preview_receipt.json` come from the preview only;
  `receipt.json` is the terminal apply record; a pre-mutation refusal on a
  token apply writes `refusal_receipt.json` (then `_2`, ...) and leaves the
  token unburned; a no-change token apply writes `no_op_receipt.json` (token
  not consumed).  Re-applying an already-applied change with a fresh token is
  `NO_OP_IMPORT` (exit 3) without a second save — file unchanged; that is
  idempotent by design, not a failure to apply.
- State lives in `%LOCALAPPDATA%\gx3host\` (override `GX3_STATE_DIR`): `runs\`,
  `backups\<project-id>\rolling` (keep 10) and `last_known_good` (keep 5),
  `audit\audit.jsonl`, `locks\`, `sessions\`.  See [RECOVERY.md](RECOVERY.md).

```powershell
$W = 'D:\work\gxw3-control\gx3ctl.ps1'
$P = 'C:\work\copy.gx3'
$R = 'C:\work\runs\mut_01'      # unique per mutation; preview + apply share it
```

## 1. Inspect (read-only, C0)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File $W info $P --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W pous $P --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W read-ladder $P ProgPou --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W export-xml $P C:\work\before.xml --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W validate --xml C:\work\payload.xml --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W diff-xml C:\work\before.xml C:\work\after.xml --area comments --json
```

`validate --xml FILE` and `diff-xml` are offline (no host, no project).
`validate FILE` / `verify` require the host.

## 2. Verified save (C1) — preview, then apply with the token

```powershell
# step 1: preview (no host mutation; data.token + run dir, receipt.path is the preview record)
powershell -NoProfile -ExecutionPolicy Bypass -File $W save $P --run-dir $R --dry-run --json
# step 2: apply the same run dir with the token from data.token (state-bound; retryable while all bindings incl. state_hash match — TOKEN_REPLAYED only after the apply committed, PITFALLS §25)
powershell -NoProfile -ExecutionPolicy Bypass -File $W save $P --run-dir $R --token $TOKEN --json
```

A one-step save (`save $P --run-dir C:\work\runs\save_02 --json`, no token) is
also accepted by the CLI, but two-step preview→token is the trust-floor path.
Proof: E0/M1 receipts under `docs/experiments/receipts/` (cold reopen equal,
fingerprint ok).

## 3. Preview → apply a payload (token + run_dir)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File $W apply-xml $P C:\work\payload.xml --run-dir $R --dry-run --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W apply-xml $P C:\work\payload.xml --run-dir $R --token $TOKEN --json
```

`preview $P C:\work\payload.xml --run-dir $R --json` is equivalent to
`apply-xml ... --dry-run`.  The same two-step pattern applies to `import-xml`,
`write-st`, `write-ladder`, `add-st`, `add-ladder`, `apply-model` and
`comments apply`.  If the file's state hash drifts between preview and apply
the token is refused (`TOKEN_STATE_MISMATCH`, exit 2) before mutation; do a
fresh preview.  A failed pre-mutation check does not burn the token.

## 4. Publish a committed run over the original (C2 — needs `--apply`)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File $W publish --from-run <RUN_ID_OR_RUN_DIR> --to C:\work\original.gx3 --apply --json
```

`--from-run` is a run id under the state runs root or a path to a run
directory holding `receipt.json` (take the `run_id` from the apply envelope's
`receipt.run_id`).  Publish refuses (`PUBLISH_REFUSED`) unless the run receipt
is `committed`, its `cold_reopen.ok` is true, the run copy still re-verifies
(cold reopen + canonical hash + fingerprint) and it is not the target itself.
It backs up the original (rolling), atomically replaces the target and records
a receipt.  **Without `--apply` it is `POLICY_REFUSED` (exit 2)**; see the live
M1 acceptance in [data/M1-acceptance-results.json](experiments/data/M1-acceptance-results.json).

## 5. Restore a backup (C2 — needs `--apply`)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File $W restore $P C:\Users\<you>\AppData\Local\gx3host\backups\<project-id>\last_known_good\<file>.gx3 --apply --json
# or: --backup-path <file>.gx3  (the positional backup is optional)
```

Backup paths are in the apply/publish receipt (`backup.path`,
`backup.lkg_path`) and under `%LOCALAPPDATA%\gx3host\backups\<project-id>\`
(`rolling` keep 10, `last_known_good` keep 5; `gxw3ctl/state.py`
`ROLLING_KEEP` / `LKG_KEEP`).  The choose-before-write guard: a restore also
backs up the current target first.  Outcome is `rolled_back`; checks
`backup_sha`, `restored_sha` must pass.  Live proof: M1 restore is
byte-identical to the original.

## 6. Device comments

```powershell
# export (read-only)
powershell -NoProfile -ExecutionPolicy Bypass -File $W comments export $P --out C:\work\comments.json --json
# apply: full-list merge by default; --set adds/updates, --remove removes explicitly
powershell -NoProfile -ExecutionPolicy Bypass -File $W comments apply $P --set "D100=Conveyor start" --run-dir $R --dry-run --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W comments apply $P --set "D100=Conveyor start" --run-dir $R --token $TOKEN --json
```

`comments apply FILE --changes changes.json` takes a full device→text map.
`Z`/index-register devices are refused before any host call
(`DEVICE_NOT_COMMENTABLE`); SFC/SD-style comments are not covered.  Live
proof: E4a merge/readback/remove (PITFALLS §5, [E4a](experiments/E4a.md)).

**Diff** (fixed in t37; previously a parser bug made the subcommand unusable):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File $W comments diff --before C:\work\before.xml --after C:\work\after.xml --json
```

It reads two export XML files offline (UTF-16 or UTF-8-sig, same as other
export reads) and returns `{action, added, removed, changed, equal}`; a missing
`--before` or `--after` is `INVALID_INPUT` exit 2.  The equivalent whole-project
route is:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File $W diff-xml C:\work\before.xml C:\work\after.xml --area comments --json
```

or the model directly:

```python
from gxw3ctl import model, validators
before = model.comments.parse_comments(validators.read_xml_text(r"C:\work\before.xml"))
after = model.comments.parse_comments(validators.read_xml_text(r"C:\work\after.xml"))
```

## 7. Add an ST FB or FUN declaration (CLI)

CLI `--var` is **CLASS:NAME:TYPE** (`__main__._parse_vars`), e.g.
`VAR_INPUT:inA:INT`.

```powershell
# FB declaration
powershell -NoProfile -ExecutionPolicy Bypass -File $W add-st $P FB_Lamp C:\work\lamp.st --var VAR_INPUT:LampIn:BOOL --var VAR_OUTPUT:LampOut:BOOL --run-dir C:\work\runs\fb_decl --dry-run --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W add-st $P FB_Lamp C:\work\lamp.st --var VAR_INPUT:LampIn:BOOL --var VAR_OUTPUT:LampOut:BOOL --run-dir C:\work\runs\fb_decl --token $TOKEN --json
# FUN declaration: --type function needs --return-type (primitive) + at least one VAR_INPUT
#   f_add.st contains:  F_Add := inA + inB;
powershell -NoProfile -ExecutionPolicy Bypass -File $W add-st $P F_Add C:\work\f_add.st --type function --return-type INT --var VAR_INPUT:inA:INT --var VAR_INPUT:inB:INT --run-dir C:\work\runs\fun_decl --dry-run --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W add-st $P F_Add C:\work\f_add.st --type function --return-type INT --var VAR_INPUT:inA:INT --var VAR_INPUT:inB:INT --run-dir C:\work\runs\fun_decl --token $TOKEN --json
```

Declaration only — a ladder caller must be a separate import (see §8).
Do not name pins/labels after GX instruction mnemonics: the caller rebuild
fails with `0x1AA0` / `GX_REBUILD_FAILED` (live-verified `sum`/`sel`; the
validator's 984-name seed from the reference instruction tables is a
conservative guard — other names are matched for all-lower/all-upper
spellings only, so camelCase like `bIn` is accepted).  The finding is
`reserved_word` with "rename it".  See [UNSUPPORTED.md](UNSUPPORTED.md) §5.

## 8. Two-stage FB/FUN ladder caller (API helper; no CLI fast path)

`write-ladder` rewrites a ladder body without an allow-FBCALL flag, and there
is no CLI `edit-ladder` command; `FBCALL`/`FUNCALL` callers use the API inside
a `GX3CTL_ENTRY` script (the wrapper owns the host session — README "เรียกผ่าน
wrapper").  Proven shape: E2 (FB, `iVal IN:BOOL`/`oVal OUT:BOOL`), E2b (FUN,
`inA IN:INT`/`inB IN:INT`/`F_Add OUT:INT`, simulator `D0=7`), E2c (INT-wired FB
pins `D0=7`, multi-instance `D0=30/D1=70`, `F_Sel` BOOL input `X0=1 → D0=11`,
`X0=0 → D0=22`).

```python
# C:\work\u19_caller.py — run: $env:GX3CTL_ENTRY = (Resolve-Path C:\work\u19_caller.py)
from gxw3ctl import GxWorks3

F_ADD_CALLER = [
    ";*;FUN BLK START",
    "LD TRUE", "MOV K3 inA",
    "LD TRUE", "MOV K4 inB",
    "FUNCALL F_Add",
    "inA IN:INT", "inB IN:INT", "F_Add OUT:INT",
    "LD TRUE", "MOV F_Add D0",
    ";*;FUN BLK END",
    "LD SM400", "OUT M0", "END",
]

with GxWorks3() as gx:
    with gx.open(r"C:\work\copy.gx3") as project:
        res = project.edit_ladder("ProgPou", F_ADD_CALLER, allow_fb_call=True,
                                  run_dir=r"C:\work\runs\fun_caller")
        print(res["outcome"], res["receipt"])
```

```powershell
$env:GX3CTL_ENTRY = (Resolve-Path C:\work\u19_caller.py)
powershell -NoProfile -ExecutionPolicy Bypass -File $W --json
Remove-Item Env:GX3CTL_ENTRY
```

FB caller: same script with `FBCALL FB_Add2 (FB_Add2_1)`, pin rows
`EN IN:BOOL` / `inA IN:INT` / `inB IN:INT` / `ENO OUT:BOOL` / `vSum OUT:INT`,
read `MOV FB_Add2_1.vSum D0`, and
`caller_labels=[{"name": "FB_Add2_1", "data_type": "FB_Add2", "class": "VAR"}]`.
One-call helper (declaration then caller, each with its own receipt under
`<run_dir>/declaration` and `<run_dir>/caller`):

```python
from gxw3ctl import GxWorks3
with GxWorks3() as gx:
    with gx.open(r"C:\work\copy.gx3") as project:
        res = project.add_st_pou_with_caller(
            "FB_Add2", "vSum := inA + inB;", FB_CALLER,
            pou_type="function_block",
            local_labels=[{"name": "inA", "data_type": "INT", "class": "VAR_INPUT"},
                          {"name": "inB", "data_type": "INT", "class": "VAR_INPUT"},
                          {"name": "vSum", "data_type": "INT", "class": "VAR_OUTPUT"}],
            caller_labels=[{"name": "FB_Add2_1", "data_type": "FB_Add2", "class": "VAR"}],
            run_dir=r"C:\work\runs\u19_helper")
```

Main-scan caveat for an **ST program** caller (e.g. `D0 := F_Add(inA := 3,
inB := 4);`): a program POU executes only when it is listed in the MAIN scan
resource.  E2c showed a program added without registration committed/compiled
but read `D0=0` (`fun_st_caller_plain`), while the same program registered in
MAIN (`[ProgPou, ProgST]`) read `D0=7` (`fun_st_caller`).  **Current core**
registers new programs in MAIN by default:
`authoring.build_import` / `authoring.build_st_pou_import` and
`Project.add_st_pou(..., register_scan=True)`; pinned by
`tests/test_program_scan.py`.  With `register_scan` left on and no single
verified MAIN resource in the export, the build raises instead of silently
producing an unscanned program; `register_scan=False` opts out (old
behaviour).  Payloads built before the fix remain unscanned.  E2c's final
results and receipts predate the core fix and still show the pre-fix failure
mode; the **live re-verify of the fixed core** is t16 run `20261226T171420`
(25/25 checks, `D0=7`, scan `[ProgPou 0/1, ProgST 1/2]`; raw
`data/SCAN-VERIFY-live-results.json`) — see [E2c](experiments/E2c.md),
[VERIFY](VERIFY.md) §1 and STATUS for the current honest state.

## 9. Simulator: start, write devices, read back, RUN/STOP, stop

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File $W sim-test $P --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W write $P --set M10=1 --set D100=1234 --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W read $P M10 D100 --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W status $P --json
```

`sim-test`/`read`/`write` start GX Simulator3 on a compiled project if it is
not running and stop what they started.  **RUN/STOP/RESET clicks go through a
session daemon (G35 fix, P0d):** the daemon keeps the simulator-owning
`Project` alive across CLI invocations:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File $W session start
powershell -NoProfile -ExecutionPolicy Bypass -File $W session open --project $P
powershell -NoProfile -ExecutionPolicy Bypass -File $W remote run $P --sim --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W remote stop $P --sim --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W remote reset $P --sim --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W session close --project $P
powershell -NoProfile -ExecutionPolicy Bypass -File $W session stop
```

`remote run`/`reset` start an owned simulator through the session when none is
running (`data.sim_started=true`); `remote stop` needs the session to own a
running simulator.  The click still goes through the C5 policy/ownership gate
and writes a committed receipt with `gui_actions` (`data.via="session"`); a
foreign simulator (started elsewhere) is refused `SIMULATOR_FOREIGN` before any
click.  **No daemon session:** the one-shot CLI opens a fresh `Project`, which
never acquires simulator ownership, so it refuses `SIMULATOR_NOT_RUNNING` /
`SIMULATOR_FOREIGN`; that path is not supported.  Write devices the running
program does not drive (e.g. `M10`, `D100`) — a RUN program can overwrite e.g.
`M0` and you get `READBACK_MISMATCH` (PITFALLS §13).  After a RESET click the
Open Interface link drops briefly (G36): `plc_reset` waits for `is_online` to
return, and `read_devices`/`plc_state` retry only `rc=0x01808201` for up to
5 s; the link returns by itself — no reconnect call is needed.  A read error
over the daemon is surfaced as the mapped code (`GX_LINK_DOWN`) without
marking the session unknown; if it persists past the window, re-read the state
instead of treating the read as an unknown outcome.
For explicit start/stop control use the API in a `GX3CTL_ENTRY` script:

```python
from gxw3ctl import GxWorks3
with GxWorks3() as gx:
    with gx.open(r"C:\work\copy.gx3") as project:
        project.sim_start()
        project.write_devices(bits={"M10": 1}, words={"D100": 1234})
        project.plc_run()
        print(project.read_devices(["M10", "D100", "SD203", "SM403"]))
        project.plc_stop()
        project.sim_stop()
```

U-14 helper API (t23): `project.stimulate(bits={"M10": 1}, words={"D100":
1234})` writes through the same owned-simulator gate with a readback receipt,
and `project.plc_state()` maps `SD203`/`SM403`/`SD0` to
`{mode: run|stop|pause|unknown, run, stop, pause, consistent, error}`.  Live
smoke in the t16 scan re-verify run `20261226T171420`: `stimulate` committed
with readback `M10=1, D100=1234` (and `D0` stayed 7); `plc_state` returned
`{sd203:0, sm403:1, sd0:0, mode:"run", consistent:true}` then
`{sd203:2, sm403:0, mode:"stop"}` after stop.

`sim-test` writes `M0=1`/`D0=1234` then stops the simulator; it is a smoke,
not a persistent write.  See [SIMULATOR.md](SIMULATOR.md) and E5.

## 10. Diagnostics, doctor, evidence

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File $W doctor --offline --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W doctor --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W selftest --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W caps --check --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W caps --status verified --json
```

`doctor --json` without `--offline` spawns the hidden host and runs the full
check set (live pass: 14/14 checks, exit 0; [U12B-LIVE](experiments/U12B-LIVE.md),
[data/DOCTOR-live.json](experiments/data/DOCTOR-live.json)).  `doctor
--offline` never constructs the host: it runs 15 checks, the offline-only
`registry_check` included, and `host_spawn` / `openif_version` / `host_bits`
report "skipped (offline mode)" (measured 2026-12-26: `ok=true`, total 15,
failed 0, warnings 0).  `selftest` checks the registry (ids unique, checks
non-empty, host pin); `caps --check` validates the registry + evidence files
and exits 1 on any problem.

Evidence and sweeps (nothing is auto-promoted):

```powershell
# record an evidence file for a capability from an existing receipt (does NOT promote)
powershell -NoProfile -ExecutionPolicy Bypass -File $W evidence run --ids ladder.fb_call --receipt C:\work\runs\e2_call\receipt.json --level L4 --reviewer "self-review: receipt+cold_reopen+sim" --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W evidence verify ladder.fb_call --json
# explicit review step; write capabilities need L4 + cold reopen
powershell -NoProfile -ExecutionPolicy Bypass -File $W evidence promote ladder.fb_call --json
```

```powershell
# offline read-only sweep (seed-shuffled, twice in the same order, leak check)
& '.venv\Scripts\python.exe' -W ignore tools\evidence_sweep.py
# live read-only sweep over one hidden host on a work copy (13 probes; seed in the receipt)
$env:GX3CTL_ENTRY = (Resolve-Path .\tools\live_evidence_sweep.py)
powershell -NoProfile -ExecutionPolicy Bypass -File $W --seed 20261226 --json
Remove-Item Env:GX3CTL_ENTRY
```

Live sweep proof: [U12B-LIVE.md](experiments/U12B-LIVE.md) (seed `20261226`,
13 probes, two identical passes, leak-free, receipt
`experiments/receipts/U12B-live-sweep-20261226T163928.json`).

## 11. Session daemon and MCP

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File $W session start --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W session open --project $P --json
# explicit re-attach to an existing session (write or read-only):
powershell -NoProfile -ExecutionPolicy Bypass -File $W session open --project $P --extra <SESSION_ID> --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W session status --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W session list --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W session close --project $P --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W session stop --json
```

The daemon owns one hidden host (lazy on first open); `stop` removes the
registry and closes the host.  A session id is target-bound; per-op timeouts
are 120 s default / 300 s build-import style (`timeout` override on the call
request).  A timed-out call is `HOST_TIMEOUT` exit 124 with `outcome_unknown`;
active calls appear in a per-call `call_id`-keyed `inflight` map (phase
`queued`/`running`), and a late completion leaves the row `unknown` until a
successful call moves it to `open`.  A second **write** `session open` on a
project that already has a live write session is refused `PROJECT_LOCKED`
(stage `session`, exit 2) — close it first or re-attach with `--extra
<SESSION_ID>`; a read-only open attaches to the live session automatically.
See [RECOVERY.md](RECOVERY.md) and
[SESSION-TIMEOUT-LIVE.md](experiments/SESSION-TIMEOUT-LIVE.md) (round-4 run,
pre-per-call semantics).

MCP is a stateless JSON-RPC **stdio** server; point an MCP client at:

```powershell
python -m gxw3ctl mcp
```

Use the session tools (`sessions_list`, `project_open`, `project_close`...);
every file-mutating tool is forced two-step — call without `token` for a
preview, then again with `token` + `run_dir`.  Simulator/device tools are
single-step and policy-gated.  Parameters are forwarded to the operation and
change the checks it reports (e.g. `write_devices` `bits` feeds `readback`,
`comments_apply` `remove` feeds the count/readback checks); an optional
`timeout` (0.01–3600 s) is forwarded to the daemon call.  `project_open` does
not forward `session_id`: after a write session is open, a second MCP
`project_open` gets `PROJECT_LOCKED` — call `project_close` first or reuse the
`session_id` from the first `project_open`.  Live smoke:
[SESSION-MCP-LIVE.md](experiments/SESSION-MCP-LIVE.md); post-t24 live runs:
daemon contention `20261226T170305` (`data/DAEMON-CONTENTION-results.json`) and
MCP per-call timeout `20261226T171217` (`data/MCP-TIMEOUT-live-results.json`).

## 12. Rebuild / recover a dirty copy (C1)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File $W rebuild $P --json
powershell -NoProfile -ExecutionPolicy Bypass -File $W recover $P --json
```

`recover` opens the project, runs a gated rebuild, compares the export before
and after (`diff_equal`) and reports `flags`/`outcome`/`receipt`.  It is not a
read-only report; do not run it on an original you did not intend to touch —
see [RECOVERY.md](RECOVERY.md).
