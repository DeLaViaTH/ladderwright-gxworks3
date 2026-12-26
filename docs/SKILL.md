---
name: gxw3-control
description: Safely drive GX Works3 1.130 / FX5U through gxw3-control (gx3ctl.ps1 wrapper, CLI + Python API + session daemon/stdio MCP). Use when a task needs to open/export/import/save a .gx3 project, author ST/ladder/device comments, run GX Simulator3, read/write simulator devices, or inspect evidence/receipts. Trust floor: work on a copy, preview→token→apply, verify cold reopen, never mutate the original without explicit C2 publish consent; real PLC is hard-off.
---

# gxw3-control skill (short)

Engine: **GX Works3 1.130.0.1, OpenIF 35, FX5U only** (hidden host; GX
Simulator3 for simulation).  Repo: `D:\work\gxw3-control`.

## Read first

1. [STATUS.md](STATUS.md) — honest status and known gaps.
2. [CAPABILITIES.md](CAPABILITIES.md) — generated registry snapshot;
   `verified` only with a receipt under `registry/evidence/`.
3. [UNSUPPORTED.md](UNSUPPORTED.md) — what is refused / not exercised.
4. [RECIPES.md](RECIPES.md) — exact commands per workflow.
5. [RECOVERY.md](RECOVERY.md) if anything fails; [PITFALLS.md](PITFALLS.md)
   for lessons.

## Four rules that matter

1. **Work on a copy; publish only with consent.**  The original `.gx3` is
   touched only by `publish --from-run RUN --to original --apply` or
   `restore ... --apply` after a `committed` run with cold reopen ok.  Never
   mutate through `GX3_ATTACH` (read-only; `ATTACH_NOT_ALLOWED`).
2. **Preview → token → apply.**  `--dry-run` with a unique `--run-dir` →
   read `data.token` → apply with the same run dir + `--token`.  State-bound;
   a token consumed by a failed attempt stays retryable with the same token
   while every binding incl. `state_hash` still matches (`TOKEN_REPLAYED` only
   after the apply committed; failed attempts write side receipts, not
   `receipt.json`).  Never reuse a run dir that has a `receipt.json`
   (`RECEIPT_IMMUTABLE`).  MCP forces this for file-mutating tools
   (PITFALLS §25).
3. **Verify, don't assume.**  `committed` = validators + backup + import /
   rebuild 0 + save + cold reopen equal + fingerprint + receipt.  Exit 3 /
   `rejected` / `outcome_unknown` are not success; never auto-retry a
   mutating call after `outcome_unknown` or `HOST_TIMEOUT` (exit 124) — read
   the receipt, file sha and flags first.
4. **Real PLC / SLMP / C4 is refused in the `gxw3ctl` control plane**
   (`REAL_PLC_DISABLED`); the default host compiles out the C4-only ops and a
   listening host requires the launch-token hello, but this is still not a
   security boundary — never run on a machine connected to a real PLC.  Never
   move, resize or reposition GX windows (target-bound `simui` buttons only).

## Call convention

```powershell
$W = 'D:\work\gxw3-control\gx3ctl.ps1'
powershell -NoProfile -ExecutionPolicy Bypass -File $W info C:\work\copy.gx3 --json
```

Wrapper only (medium integrity, ASCII path).  One JSON envelope per command;
exit codes 0 ok / 1 failure or unknown / 2 refused / 3 verification failed /
124 timeout / 255 host unreachable.  Scripts that need one host for many calls:
`$env:GX3CTL_ENTRY = (Resolve-Path script.py)` then run the wrapper (or use
the session daemon: `session start|open|list|close|stop`).

## Common commands

| Need | Command |
|---|---|
| Inspect | `info`, `pous`, `read-ladder`, `export-xml`, `read-st` |
| Save a copy | `save $P --run-dir $R --dry-run --json` → `save $P --run-dir $R --token $TOKEN --json` |
| Apply XML | `apply-xml/import-xml $P payload.xml --run-dir $R --dry-run` → same + `--token` |
| Write ST / ladder | `write-st $P Pou file.st ...`, `write-ladder $P ProgPou file.txt ...` (two-step) |
| Add declaration | `add-st $P F_Add f_add.st --type function --return-type INT --var VAR_INPUT:inA:INT ...` (two-step) |
| Caller (FBCALL/FUNCALL) | API only: `Project.edit_ladder(..., allow_fb_call=True)` or `add_st_pou_with_caller` in a `GX3CTL_ENTRY` script |
| Comments | `comments export $P --out comments.json`, `comments apply $P --set "D100=text"` (two-step); diff via `comments diff --before a.xml --after b.xml` (or `diff-xml --area comments`) |
| Publish / restore | `publish --from-run RUN --to original --apply`, `restore $P <backup> --apply` |
| Simulator | `sim-test $P`, `write $P --set M10=1 --set D100=1234`, `read $P M10 D100`; RUN/STOP/RESET: `session open --project $P` then `remote run|stop|reset $P --sim` (daemon owns the simulator) |
| Diagnostics | `doctor --offline|doctor`, `selftest`, `caps --check`, `evidence run|verify|promote`, `session ...` |

Details and caveats: [RECIPES.md](RECIPES.md).

## Authoring reminders (live-confirmed)

- Ladder callers are **two-stage**: declaration first, then caller with
  `allow_fb_call=True`.  Same-import FB/FUN declaration + FBCALL/FUNCALL
  ladder caller fails `0x1903`/`6403`/136.
- Never use GX mnemonics (`sum`, `sel`, ...) as pin/label names → caller
  rebuild `0x1AA0` (`GX_REBUILD_FAILED`); use `vSum`, `vSel`.
- A new ST **program** runs only when registered in the MAIN scan resource;
  current `build_import` / `add_st_pou` register by default
  (`register_scan=True`); a program without it commits but reads `D0=0`.
- Function declarations: `--type function --return-type INT` + at least one
  `VAR_INPUT`; ST body assigns the function name (`F_Add := inA + inB;`).
- Write devices the program does not drive (`M10`, `D100`); a RUN program
  can overwrite `M0` (`READBACK_MISMATCH` is the gate working).

## Claims and cleanup

- Never claim a capability beyond the registry; `partial`/`unverified`/
  `blocked` are not support claims.  Counts come from
  `registry/capabilities.json` (or `tools/gen_capabilities.py`), not prose.
- Evidence lives in `docs/experiments/` (+ `data/`, `receipts/`); receipts
  are immutable; nothing is auto-promoted.
- Clean up: close sessions, `session stop`, stop the simulator; no
  `Gxw3Host.exe` / `GXW3.exe` / lock / `daemon.json` left behind.  Hidden
  host is lazily spawned by the daemon on first open.

Full rules: [AGENTS.md](AGENTS.md).
