# E2c — U-19 live variants: INT-wired FB pins, multi-instance, FUN called from ST

| | |
|---|---|
| Date | 2026-12-26 16:28–16:33 (Asia/Bangkok; final run stamp `20261226T162800`, ~5 min 50 s) |
| Engine | GX Works3 1.130.0.1, OpenIF 35, FX5U (fresh ladder projects), GX Simulator3, hidden host |
| Script | `tools/live_u19_variants.py` (run via `gx3ctl.ps1` with `GX3CTL_ENTRY`; own `Host(use_env_port=False)`) |
| Raw data | [data/E2c-results.json](data/E2c-results.json) (final suite) |
| Receipts | `receipts/E2c-<run>-20261226T162800.json` (37, final suite) + `E2c-probe1-*-20261226T161856.json` (16) + `E2c-probe2-*-20261226T162352.json` (8) |
| Work copies | `tests/work/live_u19/20261226T162800/` (final), `20261226T161208/` (first attempt), `probe_20261226T161856/`, `probe2_20261226T162352/` |
| Boundary | fresh `gx.create` projects only under `tests/work/live_u19/`; no original / GUI project / `D:\work\gxworks-work` touched; one own host per tool run, simulator target-bound via the existing API, `sim_stop` after every case |

## Question

E2 proved two-stage FB BOOL pins (`FBCALL`), E2b proved two-stage FUN INT pins
(`FUNCALL`).  E2c covers the remaining live U-19 items on fresh FX5U ladder
projects:

1. FB with **INT VAR_INPUT pins wired by MOV** (`FB_Add2`: inA/inB INT,
   vSum INT VAR_OUTPUT, `vSum := inA + inB;`), declaration first then ladder
   `FBCALL` caller.
2. **Multi-instance**: two instances of that FB in one ladder program with
   different constants.
3. **FUN called from an ST program** (new ST program `ProgST`,
   `D0 := F_Add(inA := 3, inB := 4);`).
4. FUN with a **BOOL input** (optional): `F_Sel` (INT function, BOOL `vSel` +
   INT `vOn`/`vOff`, `IF vSel THEN F_Sel := vOn; ELSE F_Sel := vOff; END_IF;`)
   called from ladder with `LD X0 / OUT vSel`.

For every case: import/rebuild/outcome/receipt, cold reopen, export readback
(pin walker), and Simulator3 `sim_start` -> `plc_run` -> read D0/D1/M0 ->
`plc_stop` -> `sim_stop`.

## Payloads (final, accepted names)

**FB_Add2** (ST FB, `functionBlock`): `inputVars` inA:INT, inB:INT;
`outputVars` vSum:INT; ST `vSum := inA + inB;`; GX `pouProperties
isEnEno="true"`.  Ladder caller `ProgPou` (19 rows, local label
`FB_Add2_1 : FB_Add2`):

```
;*;FB BLK START
LD SM400
OUT FB_Add2_1.EN
LD TRUE
MOV K3 FB_Add2_1.inA
LD TRUE
MOV K4 FB_Add2_1.inB
FBCALL FB_Add2 (FB_Add2_1)
EN IN:BOOL
inA IN:INT
inB IN:INT
ENO OUT:BOOL
vSum OUT:INT
LD TRUE
MOV FB_Add2_1.vSum D0
;*;FB BLK END
LD SM400
OUT M0
END
```

**fb_multi_instance** (35 rows): the same block twice — `FB_Add2_1` with
K10/K20 -> `MOV FB_Add2_1.vSum D0`, then `FB_Add2_2` with K30/K40 ->
`MOV FB_Add2_2.vSum D1` — local labels `FB_Add2_1`, `FB_Add2_2`, then the
`LD SM400 / OUT M0 / END` tail.

**F_Add** (ST function, the E2b shape: INT return, inA/inB INT,
`F_Add := inA + inB;`).  **ProgST** (new ST program, `pouType="program"`):
`D0 := F_Add(inA := 3, inB := 4);` built by `authoring.build_import` and, **at
run time**, registered in the MAIN scan resource by the tool's
`_register_program_in_scan` (mirrors the reference `_append_scan_pous`:
copies the MAIN resource and appends a `pouInstance name="ProgST"` with
`pouInstancePosition order=1` / `pouInstanceExecuteOrder order=2`).  That
workaround was removed in t30 and the equivalent registration now lives in
core `authoring._main_scan_resource` (t15); the live re-verify is the t16
run `20261226T171420` (see Follow-up).

**F_Sel** ladder caller (18 rows, no local labels):

```
;*;FUN BLK START
LD X0
OUT vSel
LD TRUE
MOV K11 vOn
LD TRUE
MOV K22 vOff
FUNCALL F_Sel
vSel IN:BOOL
vOn IN:INT
vOff IN:INT
F_Sel OUT:INT
LD TRUE
MOV F_Sel D0
;*;FUN BLK END
LD SM400
OUT M0
END
```

Payload files: `tests/work/live_u19/20261226T162800/<case>_{decl,call,st,same_import}.xml`.

## Final run — per-case result

All cases: declaration stage and caller stage `outcome=committed`, import
`errors=0`, rebuild `errors=0 warnings=0 check_warnings=0`, cold reopen
`ok=true diff=equal`, offline fingerprint `ok=true`, flags after
`compiled=true modified=false`.

| Case | Import / rebuild / cold reopen | Export readback (pin walker, GX re-export) | Simulator3 (start -> run -> read -> stop) |
|---|---|---|---|
| `fb_int_pins` | decl committed; caller committed (0/0/0, cold equal) | POUs `FB_Add2`, `ProgPou`; `FB_Add2` ST `vSum := inA + inB;`, interface `inputVars [inA,inB]`, `outputVars [vSum]`; `ProgPou` 19 rows **equal to the payload**, labels `[FB_Add2_1]`, block markers, `FBCALL FB_Add2 (FB_Add2_1)`, pin lines `inA IN:INT`, `inB IN:INT`, `vSum OUT:INT`, post-block `LD SM400 / OUT M0 / END` | `sim_start` ok, `plc_run` hwnd 3607204, **D0=7, D1=0, M0=1**, `plc_stop` ok, `sim_stop` ok |
| `fb_multi_instance` | decl committed; caller committed (0/0/0, cold equal) | `ProgPou` 35 rows **equal to the payload**; labels `[FB_Add2_1, FB_Add2_2]`; two `FBCALL FB_Add2 (...)` rows and both output moves | **D0=30, D1=70, M0=1**; stop/stop ok |
| `fun_st_caller` | F_Add decl committed; `st_apply` committed (0/0/0, cold equal) | POUs `F_Add`, `ProgPou`, `ProgST`; scan registration `[ProgPou, ProgST]`; `ProgST` ST `D0 := F_Add(inA := 3, inB := 4);` | **D0=7, D1=0, M0=0** (ProgPou is `END` only); stop/stop ok |
| `fun_st_caller_plain` (no scan registration in payload) | F_Add decl committed; `st_apply` committed (0/0/0, cold equal) | POUs `F_Add`, `ProgPou`, `ProgST`; **scan registration `[ProgPou]` only**; `ProgST` ST same | **D0=0, D1=0, M0=0** — program exists and compiles but is not scanned; stop/stop ok |
| `fun_bool_pin` | F_Sel decl committed; caller committed (0/0/0, cold equal) | `F_Sel` ST `IF vSel THEN F_Sel := vOn; ELSE F_Sel := vOff; END_IF;`, interface `inputVars [vOff,vOn,vSel]`; `ProgPou` 18 rows **equal to the payload**, pin lines `vSel IN:BOOL`, `vOn IN:INT`, `vOff IN:INT`, `F_Sel OUT:INT` | initial X0=0: **D0=22**; write X0=1 -> **D0=11**; write X0=0 -> **D0=22**; M0=1 throughout; writes committed, stop/stop ok |
| `fun_st_same_import` (F_Add decl + ProgST in ONE payload, scan registration included) | `apply` committed (0/0/0, cold equal) | POUs `F_Add`, `ProgPou`, `ProgST`; scan `[ProgPou, ProgST]` | **D0=7, D1=0, M0=0**; stop/stop ok |

Receipts: `E2c-<run>-20261226T162800.json` for every stage; the simulator
receipts are `E2c-<case>_sim_start`, `_plc_run`, `_plc_stop`, `_sim_stop`, and
`E2c-fun_bool_pin_x0_{1,0}`.  Cold reopen equality and offline fingerprint are
also recorded in each committed receipt (`checks.cold_reopen`,
`checks.offline_fingerprint`).

## What failed first, probe, and why

**First attempt (run `20261226T161208`, 16:12:08–16:16:50).**  The declaration
stages, `fun_st_caller` (D0=7), `fun_st_caller_plain` (D0=0, not scanned) and
`fun_st_same_import` (D0=7) already behaved as in the final run.  The three
ladder cases with the original label names (`sum` for the FB output, `sel` for
the FUN BOOL input) failed at the **caller rebuild** with `errors=1`:
`UNKNOWN_GX_CODE 0x00001AA0` (GX rc `6816`, `hr=1`, `data={errors:1,
warnings:0, check_warnings:0}`); flags `compiled=false modified=true`, receipt
`rejected` (import was 0 errors, preflight/payload-validator/import checks
all `ok`), file not saved (sha unchanged, equal to the receipt backup).
After a failed rebuild GX also refuses to export the in-memory project
(`export_xml rc=0x00001901`), so the failed state has no readback.

**Probe 1 (`probe_20261226T161856`, 16:18:56–16:23:31, ~4.5 min, fresh project
per variant).**  8 variants, all fail with the same 1 rebuild error: FB output
read inside the block (`LD TRUE/ MOV`), after the block with `LD SM400`, after
the block with `LD TRUE`, or not read at all; F_Sel with the `IF` body, with a
trivial `F_Sel2 := vOn + vOff;` body, with the BOOL pin unwired, or the simple
body unwired.  So the cause is not the output-read placement, not the ST `IF`
body and not the BOOL wiring alone.

**Probe 2 (`probe2_20261226T162352`, started 16:23:52, last write 16:27:11,
fresh project per variant; script preserved as
`probe2_20261226T162352/probe_script.py`).**

| Variant | Change | Result |
|---|---|---|
| `fb_rename_sum_inside` | output label `sum` -> `vSum`, read inside block | **committed** 0/0, cold equal, exported ladder equal (19 rows) |
| `fb_rename_sum_out_after` | `vSum`, read after block | **committed** 0/0, cold equal, exported ladder equal |
| `fb_orig_inside_control` | keep `sum` | **rejected** rebuild `errors=1`, `0x1AA0`/rc 6816, file unchanged |
| `fsel_rename_sel_wired` | BOOL input `sel` -> `vSel` (vOn/vOff, IF body, `LD X0/OUT vSel`) | **committed** 0/0, cold equal, exported ladder equal (18 rows) |

Planned 5th/6th probe variants (INT-only FUN control, BOOL-only FUN) did not
run: the probe script's `vA` label was refused locally by
`authoring.build_import` ("'vA' looks like a device (VA)"), so the script
stopped before GX saw them; not a GX result and not claimed here.  The final
suite's `fun_bool_pin` covers the BOOL+INT ladder call, and E2b covers INT-only.

**Cause.**  `sum` and `sel` collide with GX instruction mnemonics (SUM / SEL).
The POU declaration itself imports and rebuilds with 0 errors; the single
compile error appears when the FB/function is referenced from a caller.  The
same payloads with `vSum` / `vSel` rebuild with 0 errors and behave correctly
in Simulator3.  (GX's compile-error text is not exposed by the host — only
counts — so the collision is established by the controlled rename, not by a
GX message.  At the time of these runs `gxw3ctl/validators.py` did not flag
`sum`/`sel`; round-4 t8 has since added that check (see Follow-up).)

**ST program scan registration.**  At run time `authoring.build_import` added a
program POU but no `<pouInstance>` in the MAIN scan resource: the payload's raw
scan list is empty (`scan_pous_in_payload_raw=[]`), the imported project's scan
list is `[ProgPou]` only, the project commits and compiles, and Simulator3
reads **D0=0** (`fun_st_caller_plain`).  The same ST program with the tool's
`_register_program_in_scan` (scan `[ProgPou, ProgST]`) reads **D0=7**
(`fun_st_caller`).  The workaround lived in `tools/live_u19_variants.py` **at
run time**; core helpers were not edited then.  Round-4 t15 moved the
registration into `authoring._main_scan_resource` (`register_scan=True`
default), t30 removed the tool workaround and t16 re-verified live (Follow-up).

**Same-import for an ST caller.**  `fun_st_same_import` — F_Add declaration +
`ProgST` in one import (with scan registration) — commits 0/0 and reads D0=7.
So the `0x1903 / 6403 / 136` same-import failure is specific to a ladder
caller with an `FBCALL`/`FUNCALL` block, not to an ST caller.

**Unknown code.**  At run time `0x1AA0` (rc 6816) from `RebuildProject` was not
in the error map: the tool and receipt record `UNKNOWN_GX_CODE` with
`leave_state {modified: true, compiled: false}`.  Round-4 t8 has since mapped
`0x1AA0` to `GX_REBUILD_FAILED` (see Follow-up).

## Confidence and limits

High for the covered scope on this machine/build (1.130.0.1 / FX5U / hidden
host / GX Simulator3, fresh ladder projects): INT-wired FB pins with
`LD TRUE / MOV K<n> <inst>.<pin>` (and `MOV <inst>.vSum D0` inside the block),
two instances in one program, ST caller `D0 := F_Add(inA := 3, inB := 4);`
with named arguments, the MAIN scan registration requirement, same-import
FUN declaration + ST caller, and a FUN with a BOOL input wired by
`LD X0 / OUT vSel`.  All are backed by committed receipts, cold-reopen
equality, exact export readback and simulator values.

Not covered / limits:

* ST call syntax: only the named-argument form `F_Add(inA := 3, inB := 4)` was
  needed (it committed on the first try); the planned positional/compact
  fallback forms in `ST_FORMS` were never sent to GX.  ST programs with local
  `VAR` labels, multiple ST programs, or scan order beyond appending after
  ProgPou were not exercised.
* GX compile-error text: the host exposes only error counts, so the
  `sum`/`sel` cause is inferred from the controlled rename.
* Probe 2's last two control variants did not run (local `vA` name rejection);
  probe 1's `fsel_*` variants failed for the name reason, not for their
  structural differences.
* Not covered: DINT/REAL pins or non-INT returns, FB `VAR_IN_OUT`, EN/ENO on
  functions (functions are declared `isEnEno="false"` by `build_import`),
  global FB instances, other CPUs, real PLC.
* No core/validator/registry files were edited by this experiment.  At run
  time `sum`/`sel` were accepted by `validators.label_name_problems` and
  `0x1AA0` was unmapped; round-4 t8 has since closed both (see Follow-up).

## Decision

* U-19 live items (1) INT-wired FB pins, (2) multi-instance FB, (3) FUN from
  an ST program, (4) FUN BOOL input are **verified on 1.130/FX5U** by
  `tools/live_u19_variants.py`; the raw results are
  [data/E2c-results.json](data/E2c-results.json) and the receipts are under
  `receipts/E2c-*`.
* Pin/label naming rule for U-19 payloads: do not use GX instruction mnemonics
  (`sum`, `sel`, ...) as FB/FUN pin or label names; the compile fails with 1
  error / `0x1AA0` only when the POU is called.  Round-4 t8 (validator-dev)
  has since landed the follow-up: `validators.label_name_problems` rejects
  `sum`/`sel` as `reserved_word` and `errors.py` maps `0x1AA0` to
  `GX_REBUILD_FAILED` (see Follow-up).
* A new ST program must be registered in the MAIN scan resource (`pouInstance`
  + position/execute order) to execute.  **Core now does this** (t15:
  `authoring._main_scan_resource`, `register_scan=True` default; raises if no
  single verified MAIN resource exists) and the live re-verify is t16 run
  `20261226T171420` (25/25 checks, `D0=7`, scan `[ProgPou 0/1, ProgST 1/2]`;
  [VERIFY](../VERIFY.md) §1).
* Same-import FUN declaration + ST caller is allowed (0 errors); the two-stage
  rule remains required for ladder FBCALL/FUNCALL callers.

## Cleanup

Each case's simulator was stopped (`plc_stop` + `sim_stop` ok) and each tool
run closed its own host; after the final run no `Gxw3Host`, GX Works3 or
simulator process/window remained, no `gx3port_*` temp file younger than the
run existed, and `state.is_file_locked` reported no locked `.gx3` under
`tests/work/live_u19/`.  Work copies and probe artifacts stay under
`tests/work/live_u19/`.

## Follow-up (round 4/5/6 — what changed after this run)

The two core gaps recorded above were closed after these live runs, from the
E2c evidence:

1. **Mnemonic labels (t8, t17, t36):** `validators.label_name_problems` now
   rejects `sum`/`sel` as `reserved_word` (error severity, "... rename it") and
   `errors.py` maps `0x1AA0` to `GX_REBUILD_FAILED` (EXIT_VERIFY, "program
   conversion failed, errors>0; name collides with a ladder instruction
   mnemonic; rename").  t8 added a 173-name set; **t17 replaced it with the
   full 984-name seed** (`gxw3ctl/mnemonics.py`, derived from the reference
   instruction tables under `refs/`; only `sum`/`sel` are live-verified and
   matched case-insensitively, the rest conservatively all-lower/all-upper).
   The `fb_call_label_undeclared` rule text was corrected in t36.  The stale
   rule text / "currently accepts" sentences in this document were updated;
   the receipts, results and simulator values above are unchanged.
2. **MAIN scan registration (t15, t30, t16):** core `authoring.build_import` /
   `build_st_pou_import` / `build_pou_import` now take `register_scan=True` by
   default and add the new program's `pouInstance` to the single verified MAIN
   scan resource (`authoring._main_scan_resource`; raises instead of emitting
   an unscanned program when no single MAIN resource exists; opt-out
   `register_scan=False`); `tests/test_program_scan.py` (22 tests).  t30
   removed the tool-side `_register_program_in_scan` workaround from
   `tools/live_u19_variants.py`.  **Live re-verify t16** run
   `20261226T171420` (25/25 checks): core-built `ProgST` payload carries one
   MAIN scan resource `[ProgPou position 0/execute 1, ProgST 1/2]`, the GX
   re-export matches, Simulator3 reads `D0=7`, and the `Project.stimulate()` /
   `Project.plc_state()` smoke passed (`M10=1, D100=1234`, run/stop states
   consistent) — raw
   [data/SCAN-VERIFY-live-results.json](data/SCAN-VERIFY-live-results.json),
   work dir `tests/work/live_scan_verify/20261226T171420/`.  E2c itself stayed
   the evidence for the *failure* mode (`fun_st_caller_plain` D0=0).

The receipts, results and simulator values above predate these changes and
are unchanged.  Note the mnemonic guard is a conservative pre-check, not a
proof that every other label is safe: only `sum`/`sel` are live-verified — see
[PITFALLS](../PITFALLS.md) §22.
