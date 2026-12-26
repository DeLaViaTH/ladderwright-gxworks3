# E2b — two-stage FUN (Function) path on GX Works3 1.130 / FX5U

| | |
|---|---|
| Date | 2026-12-26 16:00 (Asia/Bangkok; run stamp `20261226T155835`) |
| Engine | GX Works3 1.130.0.1, OpenIF 35, FX5U (fresh ladder project), GX Simulator3 |
| Script | `tools/live_e2b_fun_path.py` |
| Raw data | `tests/work/live_e2b/20261226T155835/results.json` |
| Receipts | `docs/experiments/receipts/E2b-decl-…json`, `E2b-call-…json` (committed), `E2b-same-import-rejected-…json`, `E2b-sim_start/plc_run/plc_stop/sim_stop-…json` |
| Boundary | hidden host on copies under `tests/work/live_e2b/20261226T155835/`; no original touched; simulator stopped at the end |

## Question

Does the staged (two-stage) authoring path that E2 verified for **FB**
(`FBCALL`) also work for **FUN** (`FUNCALL`) — and does a same-import FUN
declaration + caller fail the same way (0x1903 / 6403 / 136)?

## Payloads

* **Function declaration** (`F_Add`, ST):
  `pouType="function"`, `interface` = `<returnType><INT/></returnType>` +
  `inputVars` `inA:INT`, `inB:INT`; ST body `F_Add := inA + inB;`;
  `addData` `pouProperties isEnEno="false"`, `pouFolder name="FUNFILE"`,
  `projectFolders` folder `FUNFILE` type `function`.  Built by
  `authoring.build_import({"pous":[{...,"pou_type":"function","return_type":"INT",...}]})`.
* **Caller** (`ProgPou`, ladder): native MLD block
  `;*;FUN BLK START`, `LD TRUE`, `MOV K3 inA`, `LD TRUE`, `MOV K4 inB`,
  `FUNCALL F_Add`, `inA IN:INT`, `inB IN:INT`, `F_Add OUT:INT`, `LD TRUE`,
  `MOV F_Add D0`, `;*;FUN BLK END`, then `LD SM400`, `OUT M0`, `END`.
  Built by `authoring.build_pou_update_import(..., allow_fb_call=True)`.

## Factors / results

| Case | Import | Outcome |
|---|---|---|
| `same_import` (F_Add declaration + ladder caller in ONE payload) | `ImportProjectXml` 0x1903 | `rc=6403`, `importErrors=136`, exit 3; project export unchanged (only `ProgPou`, ladder `["END"]`), flags still compiled/not modified |
| `two_stage_decl` (declaration only) | `import` 0 errors, `rebuild` 0 errors | `committed`; export has `F_Add` (`pou_type=function`, `language=st`, ST `F_Add := inA + inB;`, `inputVars=[inA,inB]`) + `ProgPou`; cold reopen equal; receipt `E2b-decl-…json` |
| `two_stage_call` (caller only, after declaration) | `import` 0, `rebuild` 0 | `committed`; export ladder = the exact 15 lines above (pin walker: `has_fun_call=true`, `has_block_markers=true`, post block `LD SM400 / OUT M0 / END`); cold reopen equal; receipt `E2b-call-…json` |
| Simulator3 (staged project, `sim_start` only — no download — then `plc_run`) | — | `D0 = 7` (`K3 + K4`), `M0 = 1`; `plc_stop` + `sim_stop` clean |

## What went wrong first (and the fix)

The first live attempt failed the **declaration** import itself with the same
`0x1903 / 6403 / importErrors=136` as the FB same-import case (so it looked
like a same-import problem, but the declaration alone failed too).  Cause: the
first payload wrote `<returnType>INT</returnType>` as **text**, while GX
Works3 exports `<returnType><INT/></returnType>` (a child element).  After the
payload was changed to the child-element form, the declaration imported with
0 errors and the staged path committed.  This also explains why the FB
declaration never needed a return type (FB has no `returnType`).  Recorded in
[PITFALLS](../PITFALLS.md) §19; the text form is now a unit-tested negative.

## Conclusion

* FUN two-stage path verified on 1.130 / FX5U: declaration → caller with
  `FUNCALL` block imports with 0 errors, rebuild 0, cold reopen equal, export
  readback identical to the intended pin walker, and the function executes in
  Simulator3 (`D0=7`).
* Same-import FUN declaration + caller fails exactly like FB:
  `0x1903` / `6403` / `importErrors=136`.
* `PRM` is still not imported in this experiment (E1/E2 already showed no PRM
  is needed on 1.130 FX5U).

## Confidence

High for the covered scope: one fresh FX5U ladder project, one INT function of
two INT inputs (`F_Add`), one caller program, hidden host + Simulator3.
Limits / still open for U-19: INT-wired **FB** inputs, multi-instance FB/FUN,
FUN with BOOL/EN-ENO or non-primitive return types, a non-empty existing
caller body, and an ST caller using `F_Add(...)` instead of a ladder
`FUNCALL` block.

## Decision

* `two_stage_fb` promoted to `verified` L4 with evidence
  `registry/evidence/two_stage_fb.json` → `E2b-call-20261226T155835.json`.
* `authoring.build_import` supports `pou_type="function"` with `return_type`
  (and `api.add_st_pou(..., return_type=...)`, CLI `add-st --type function
  --return-type INT`); offline tests cover the payload shape and the two
  negative rules.
* U-19 remaining scope (INT-wired FB inputs, multi-instance, ST caller, helper
  ergonomics) stays open in STATUS.

## Follow-up (2026-12-26, rounds 4/5): E2c + helper + scan fix

[E2c.md](E2c.md) (run `20261226T162800`, 6/6 committed) covered INT-wired FB
pins, two FB instances, a FUN BOOL input and ST callers (incl. same-import);
the one-call helper `Project.add_st_pou_with_caller` landed in t4; core MAIN
scan registration landed in t15 and was live re-verified in t16 run
`20261226T171420` (25/25 checks, `D0=7`).  The E2c probes also found that GX
mnemonic label names (`sum`/`sel`) fail the caller rebuild (`0x1AA0`); see
[E2c.md](E2c.md) and [PITFALLS](../PITFALLS.md) §22.  Still open: PRM-first /
`PRM_CPU_MISMATCH` not experimentally verified, non-empty caller bodies, and
broader FUN/type shapes ([STATUS](../STATUS.md) U-19).
