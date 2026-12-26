# U-19 probe round — **INTERIM** evidence from raw artifacts

> **INTERIM — not final evidence, not a status change, no root-cause verdict.**
> This document transcribes only what the raw probe artifacts under
> `tests/work/live_u19/` contained at the read times stated below.  Final U-19
> evidence and status come from the live operator's **t1** result and **t6**
> integration; this doc does not update `docs/STATUS.md`, `E2c` or the
> UPGRADE-BACKLOG.  Probe 2 was still being written when this doc was produced.
>
> **Superseded (2026-12-26, final docs pass):** the final evidence is
> [E2c.md](E2c.md) (run `20261226T162800` + complete probe record) and the
> status/card rows in [STATUS.md](../STATUS.md) / the backlog; root cause
> (`sum`/`sel` are GX instruction mnemonics; caller rebuild fails `0x1AA0`) and
> the MAIN scan-registration gap are recorded in [E2c.md](E2c.md) and
> [PITFALLS.md](../PITFALLS.md) §22–§23.  This interim transcription is kept
> for provenance only and is **not** a status source.

| | |
|---|---|
| Status | **INTERIM / in progress** — root cause **not yet closed** |
| Date | 2026-12-26 (Asia/Bangkok); probe run stamps `20261226T161736`, `20261226T161856`, `20261226T162352` |
| Engine (operator env) | GX Works3 1.130.0.1 / FX5U — probe2 driver docstring says "fresh FX5U ladder project"; the probe `results.json` files carry no `engine` field |
| Scope | probe artifacts under `tests/work/live_u19/`; E2/E2b results cited only as working references |
| Written | 2026-12-26 16:28 (+07:00); probe2 snapshot read at **16:27:56** (see §3) |
| Raw index | `tests/work/live_u19/probe_20261226T161736/results.json`, `tests/work/live_u19/probe_20261226T161856/results.json`, `tests/work/live_u19/probe2_20261226T162352/results.json` |

## 1. CONFIRMED — first probe (`probe_20261226T161736`)

Source: `tests/work/live_u19/probe_20261226T161736/results.json`
(`ts` = `2026-12-26T16:17:36+07:00`, `work` =
`D:\work\gxw3-control\tests\work\live_u19\probe_20261226T161736`).

- `fb_decl` (declaration): `outcome=committed`, `import.errors=0`,
  `rebuild={errors:0, warnings:0, check_warnings:0}`.
- `fb.v_curr_inside_ldtrue` (caller): error object
  `code=UNKNOWN_GX_CODE`, `exit_code=1`,
  `message="UNKNOWN_GX_CODE: unrecognised GX code 0x00001AA0 for rebuild [0x00001AA0] — record the code and operation; run error_message/doctor"`,
  `details={rc: 6816, hr: 1, data: {errors: 1, warnings: 0, check_warnings: 0}}`,
  `gx_code=6816`; `flags={compiled: false, modified: true}`.
  Receipt path in the results:
  `tests/work/live_u19/probe_20261226T161736/fb_v_curr_inside_ldtrue/receipt.json`.
- `fun` object is empty (`{}`) — no FUN variant in this first probe.
- Receipts read:
  - `tests/work/live_u19/probe_20261226T161736/fb_decl/receipt.json` — op
    `apply_xml`, `outcome=committed`, run `20261226T091822Z-4043c1`,
    `ts=2026-12-26T16:18:38+07:00`; steps `preflight`, `import` (errors 0),
    `rebuild` (errors 0), `verify`, `save`, `cold_reopen` — all `allowed`/`ok`;
    `cold_reopen.diff=equal`; `leave_state={modified:false, compiled:true}`.
  - `tests/work/live_u19/probe_20261226T161736/fb_v_curr_inside_ldtrue/receipt.json`
    — `outcome=rejected`, run `20261226T091838Z-46d9ae`,
    `ts=2026-12-26T16:18:40+07:00`; steps `preflight` and `import` (errors 0)
    only (no rebuild/save/cold_reopen step); `leave_state={modified:true, compiled:false}`;
    `recover_note` carries the same `0x00001AA0` message; `cold_reopen=null`.

## 2. CONFIRMED — 8-variant probe (`probe_20261226T161856`)

Source: `tests/work/live_u19/probe_20261226T161856/results.json`
(`ts` = `2026-12-26T16:18:56+07:00`, `finished` = `2026-12-26T16:23:31+07:00`).
8 variants are present: 4 FB (`FBCALL`, `FB_Add2`) and 4 FUN (`FUNCALL`,
`F_Sel` / `F_Sel2`).

**Common to all 8 variants (read from the results and the receipts):**

- Declaration: `decl_result.outcome=committed`,
  `import.errors=0`, `rebuild={errors:0, warnings:0, check_warnings:0}`.
- Caller: `code=UNKNOWN_GX_CODE`, `exit_code=1`, `gx_code=6816`,
  `details={rc: 6816, hr: 1, data: {errors: 1, warnings: 0, check_warnings: 0}}`;
  same message as §1; `flags={compiled: false, modified: true}`.
- Caller receipts: `outcome=rejected`; steps `preflight` + `import`
  (`errors=0`); `leave_state={modified:true, compiled:false}`; `recover_note`
  is the `0x00001AA0` message; no rebuild/save/cold_reopen step.
  (So the caller **import** reported 0 errors; the failure is recorded at
  **rebuild**.)

| Variant | Caller-side difference (from `instructions`) | Decl receipt | Caller receipt |
|---|---|---|---|
| `fb_v_curr_inside_ldtrue` | `FBCALL FB_Add2 (FB_Add2_1)`; pins `EN IN:BOOL`, `inA IN:INT`, `inB IN:INT`, `ENO OUT:BOOL`, `sum OUT:INT`; output read `LD TRUE` / `MOV FB_Add2_1.sum D0` **inside** the block before `;*;FB BLK END` | `…/fb_v_curr_inside_ldtrue_decl/receipt.json` | `…/fb_v_curr_inside_ldtrue_call/receipt.json` |
| `fb_v_out_after_sm400` | same pins; block ends after `sum OUT:INT`; output read **after** the block: `LD SM400` / `MOV FB_Add2_1.sum D0` | `…/fb_v_out_after_sm400_decl/receipt.json` | `…/fb_v_out_after_sm400_call/receipt.json` |
| `fb_v_out_after_ldtrue` | same pins; output read **after** the block: `LD TRUE` / `MOV FB_Add2_1.sum D0` | `…/fb_v_out_after_ldtrue_decl/receipt.json` | `…/fb_v_out_after_ldtrue_call/receipt.json` |
| `fb_v_no_out_read` | same pins; **no** output read; block ends after `sum OUT:INT`, then `LD SM400` / `OUT M0` / `END` | `…/fb_v_no_out_read_decl/receipt.json` | `…/fb_v_no_out_read_call/receipt.json` |
| `fsel_curr` | `FUNCALL F_Sel`; pins `sel IN:BOOL`, `vOn IN:INT`, `vOff IN:INT`, `F_Sel OUT:INT`; `sel` wired `LD X0` / `OUT sel`; `vOn=K11`, `vOff=K22`; `MOV F_Sel D0` | `…/fsel_curr_decl/receipt.json` | `…/fsel_curr_call/receipt.json` |
| `fsel_simple_body` | `FUNCALL F_Sel2`; same pins and values as `fsel_curr`; `sel` wired; `MOV F_Sel2 D0` | `…/fsel_simple_body_decl/receipt.json` | `…/fsel_simple_body_call/receipt.json` |
| `fsel_simple_nowire` | `FUNCALL F_Sel2`; same pins/values; **no** `LD X0` / `OUT sel`; `MOV F_Sel2 D0` | `…/fsel_simple_nowire_decl/receipt.json` | `…/fsel_simple_nowire_call/receipt.json` |
| `fsel_no_sel_wire` | `FUNCALL F_Sel`; same pins/values; **no** `LD X0` / `OUT sel`; `MOV F_Sel D0` | `…/fsel_no_sel_wire_decl/receipt.json` | `…/fsel_no_sel_wire_call/receipt.json` |

All `…/` receipt paths above are under
`tests/work/live_u19/probe_20261226T161856/`.  Full instruction lists are in
`tests/work/live_u19/probe_20261226T161856/results.json`; all 8 caller
receipts were read and show the common pattern above.

## 3. IN PROGRESS — probe 2 (`probe2_20261226T162352`)

**Snapshot read at `2026-12-26T16:27:56+07:00`** from
`tests/work/live_u19/probe2_20261226T162352/results.json`
(file mtime `16:27:11`, size 6237 bytes, sha256
`007be77d8190af8fbb4602b5ac58229f0b98cf0d324bff5ea32c2937471f6b4a`;
in-file `ts` = `2026-12-26T16:23:52+07:00`).  **No `finished` key** was present
— the run was still appending variants (an earlier read at `16:27:05` saw only
the first 3 variants, sha `eef03846…b05d9`).  Only the 4 variants present in
this snapshot are recorded below; later writes may add more.

| Variant (present at snapshot) | Decl | Caller result | Cold / flags | Receipts (run id) |
|---|---|---|---|---|
| `fb_rename_sum_inside` | `FB_Add2`, committed (`import 0`, `rebuild 0`) | `outcome=committed`, `import.errors=0`, `rebuild={errors:0, warnings:0, check_warnings:0}`; output label/pin **`vSum`**; read inside block `LD TRUE` / `MOV FB_Add2_1.vSum D0`; `ladder_after` equals `instructions` | `cold=equal`; `flags={compiled:true, modified:false}` | decl `…/fb_rename_sum_inside_decl/receipt.json` (run `20261226T092439Z-91b5c9`, committed); call `…/fb_rename_sum_inside_call/receipt.json` (run `20261226T092454Z-05d9fa`, committed) |
| `fb_rename_sum_out_after` | `FB_Add2`, committed (`import 0`, `rebuild 0`) | committed, import 0 / rebuild 0; output label/pin `vSum`; read after block `LD SM400` / `MOV FB_Add2_1.vSum D0`; `ladder_after` equals `instructions` | `cold=equal`; `flags={compiled:true, modified:false}` | decl `…/fb_rename_sum_out_after_decl/receipt.json` (run `20261226T092523Z-973485`, committed); call `…/fb_rename_sum_out_after_call/receipt.json` (run `20261226T092539Z-5a8d6c`, committed) |
| `fb_orig_inside_control` | `FB_Add2`, committed (`import 0`, `rebuild 0`) | **error** `UNKNOWN_GX_CODE`, `exit_code=1`, `gx_code=6816`, `rc=6816`, `hr=1`, `data={errors:1, warnings:0, check_warnings:0}`; output label/pin **`sum`**; read inside block `LD TRUE` / `MOV FB_Add2_1.sum D0` | no result (`cold` absent); `flags={compiled:false, modified:true}` | decl `…/fb_orig_inside_control_decl/receipt.json` (run `20261226T092606Z-d0661f`, committed); call `…/fb_orig_inside_control_call/receipt.json` (run `20261226T092621Z-29f07c`, rejected, steps preflight + import 0) |
| `fsel_rename_sel_wired` | `F_Sel`, committed (`import 0`, `rebuild 0`) | committed, import 0 / rebuild 0; `FUNCALL F_Sel`; BOOL input label/pin **`vSel`** wired `LD X0` / `OUT vSel`; pins `vOn IN:INT`, `vOff IN:INT`, `F_Sel OUT:INT`; `MOV F_Sel D0`; `ladder_after` equals `instructions` | `cold=equal`; `flags={compiled:true, modified:false}` | decl `…/fsel_rename_sel_wired_decl/receipt.json` (run `20261226T092637Z-ec6ccc`, committed); call `…/fsel_rename_sel_wired_call/receipt.json` (run `20261226T092654Z-e87820`, committed) |

All `…/` receipt paths are under
`tests/work/live_u19/probe2_20261226T162352/`.

Probe2 driver (scratch): `tests/work/live_u19/_probe_fb_int.py`, docstring
"Scratch probe 2: label-name conflicts vs BOOL pins for FB/FUN call blocks."
It defines 6 variants: `fb_rename_sum_inside`, `fb_rename_sum_out_after`,
`fb_orig_inside_control`, `fsel_rename_sel_wired`, `fsel_no_bool_control`,
`fsel_bool_only_wired`.  At the 16:27:56 snapshot only the first 4 were in
`results.json`; the remaining two were not yet recorded.

## 4. Working references (E2 / E2b) — read for contrast only

- `tests/work/live_e2/20261226T153824/results.json` (`ts` 15:38:24): cases
  `two_stage_noprm` and `two_stage_prm` both have
  `decl_apply.outcome=committed` (`import.errors=0`, `rebuild={errors:0,
  warnings:0, check_warnings:0}`), `call_apply.outcome=committed` (same
  numbers), `cold_reopen.diff=equal`, `flags_after={compiled:true,
  modified:false}`, `pin_walker.has_fbcall=true`,
  `has_block_markers=true`; ladder read back:
  `;*;FB BLK START`, `LD SM400`, `OUT FB_E2_1.EN`, `LD X0`,
  `OUT FB_E2_1.iVal`, `FBCALL FB_E2 (FB_E2_1)`, `EN IN:BOOL`,
  `iVal IN:BOOL`, `ENO OUT:BOOL`, `oVal OUT:BOOL`, `;*;FB BLK END`,
  `LD FB_E2_1.oVal`, `OUT M0`, `END`; sim `x0_1` readback `{"X0": 1}`
  (committed), `x0_0` readback `{"X0": 0}` (committed).
  — This working FB caller has **BOOL** pins (`EN`/`ENO`, `iVal IN:BOOL`,
  `oVal OUT:BOOL`) and committed.
- `tests/work/live_e2b/20261226T155835/results.json` (`ts` 15:58:35): case
  `two_stage`: `decl_apply` and `call_apply` both `outcome=committed`
  (`import.errors=0`, `rebuild={errors:0, warnings:0, check_warnings:0}`),
  `cold_reopen.diff=equal`, `flags_after={compiled:true, modified:false}`,
  `pin_walker.has_fun_call=true`, `has_block_markers=true`; ladder read back:
  `;*;FUN BLK START`, `LD TRUE`, `MOV K3 inA`, `LD TRUE`, `MOV K4 inB`,
  `FUNCALL F_Add`, `inA IN:INT`, `inB IN:INT`, `F_Add OUT:INT`,
  `LD TRUE`, `MOV F_Add D0`, `;*;FUN BLK END`, `LD SM400`, `OUT M0`, `END`;
  sim `D0_after_run={"D0": 7, "M0": 1}`.
  — This working FUN caller has **INT** pin rows (`inA IN:INT`, `inB IN:INT`,
  `F_Add OUT:INT`) and committed.

## 5. HYPOTHESIS — not fact (under probe)

The probe round is isolating candidate causes for the `0x00001AA0` rebuild
failure.  As of this writing the following are **hypotheses under probe, not
findings**:

- **BOOL-pin wiring / BOOL pins** in a call block (e.g. `LD X0 / OUT sel`,
  `OUT <inst>.EN`, `EN IN:BOOL` / `ENO OUT:BOOL`).
- **Label-name conflict** between an interface variable / instance label and
  something else in the call block (e.g. output label `sum`, BOOL input label
  `sel`; the probe2 driver docstring names "label-name conflicts vs BOOL
  pins").
- **INT pin rows** in the call block.
- Other differences in how the call block is built (name of the called POU,
  `F_Sel` vs `F_Sel2`, read placement inside/after the block).

Facts that constrain the hypotheses (no conclusion drawn here):

- In probe 1 all 4 FB caller variants fail — output-read placement
  (inside/after/no read) does not change the error — and all 4 FUN variants
  fail — `sel` wired vs not wired and `F_Sel` vs `F_Sel2` do not change it.
- In the 16:27:56 probe2 snapshot, the variants that **rename** the FB output
  label `sum`→`vSum` (two variants) and the FUN BOOL input `sel`→`vSel`
  (one variant) committed, while the unchanged `sum` control failed with
  `0x1AA0`/errors=1.  Probe2 is still in progress (2 of the driver's 6
  variants not yet in the snapshot), and the rename changes the declaration
  label and the caller wire/pin/read together.
- E2 and E2b already committed call blocks with BOOL pins (E2) and INT pin
  rows (E2b), so neither "BOOL pins" nor "INT pin rows" as a blanket cause is
  established by the probe results.

**Verdict: probe2 in progress / root cause not yet closed.**  Final evidence
and status come from the live operator's t1 result and t6 integration; do not
cite this doc as a root cause or as a status change.

## 6. Baseline checks run for this doc (2026-12-26 16:28:39 +07:00)

Run from the repo root `D:\work\gxw3-control` with the venv interpreter:

| Command | Result |
|---|---|
| `& '.venv\Scripts\python.exe' -X utf8 tools\check_docs.py` | `{'ok': True, 'problems': []}`, exit 0 |
| `& '.venv\Scripts\python.exe' -W ignore -m unittest discover -s tests -t .` | `Ran 181 tests in 24.606s` … `OK`, exit 0 |

The test count is the repo state at the read time (other round-4 work was
landing concurrently — an earlier run at ~16:27 measured `Ran 175 tests …
OK`; the count then moved to 181 as round-4 tests landed).  It is not a claim
about the final tree.

## 7. Scope / what this doc does not do

- No edits to `docs/STATUS.md`, `E2c` (does not exist at the time of writing),
  the UPGRADE-BACKLOG, `tests/work/live_u19/`, `gxw3ctl/` or `tools/`.
- No receipts copied (the receipts stay in `tests/work/live_u19/…`; paths are
  given above).
- No root cause, no new GX-code meaning, no speculation beyond the
  hypotheses section.
