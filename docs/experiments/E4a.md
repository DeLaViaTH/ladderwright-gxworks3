# E4a — ladder comment rows and device comment full-list merge (U-13, M0)

| | |
|---|---|
| Date | 2026-12-26 15:22 (Asia/Bangkok; run stamp `20261226T152252`) |
| Engine | GX Works3 1.130.0.1, OpenIF 35, FX5U, hidden UI mode 2 |
| Script | `tools/live_e1_e4a.py` (E4a section), run via `gx3ctl.ps1` with `GX3CTL_ENTRY` |
| Raw data | [data/E1-E4a-results.json](data/E1-E4a-results.json) (copy of `tests/work/live_e1_e4a/results.json`) |
| Receipts | final run's `run_e4a_*`, `run_apply_*`, PRM and recover receipts copied under [receipts/](receipts/) |
| Work copies | `tests/work/live_e1_e4a/e4a_comments.gx3` (copy of `sample_FX5U.gx3`, sha before `3b6698f5…b262`) |
| Boundary | copies only; no original; no PLC; no GUI window driven |

## Questions

1. Does a ladder body that uses own-line comment rows (`;* text` before a rung)
   import, rebuild, save, cold-reopen and read back **exactly**?
2. What does a comment row **inside** a rung do (import result, file sha,
   in-memory flags, recovery)?
3. Does device comment apply work as a **full-list merge** (existing 2,919
   entries preserved, one added, one explicitly removed), with exact readback?
4. Is `Z0` refused before any host call with the file untouched?

## Steps

1. Copy the sample to `tests/work/live_e1_e4a/e4a_comments.gx3`, record sha;
   open it hidden; read the existing `ProgPou` ladder rows (62 rows).
2. Good payload (`write_ladder` through the gate):
   `[";* E4A: comment before first rung", "LD X0", "OUT M0",
     ";* E4A: comment before second rung", "LD X1", "OUT M1", "END"]`
   → import, rebuild, save, cold reopen, fingerprint, receipt; then export and
   read back the ladder rows; parse them with `model.ladder` (structured).
3. Bad payload: take the current export and replace the ladder with
   `["LD X0", ";* E4A bad comment inside rung", "OUT M0", "END"]`, encode
   UTF-16, call `commit.run_xml_change(..., validate_payload=False)` so the
   native GX import decides.  Record error code, exit code, details, file sha
   before/after, and flags; then call `rebuild()` to recover the in-memory
   project.
4. Device comments: `apply_comments({"D100": "E4A TEST COMMENT"}, remove=["SM0"])`
   — merge into the existing export, import the full list, rebuild, save, cold
   reopen, receipt; export and count comments; check `D100` present and `SM0`
   absent.
5. `apply_comments({"Z0": "must be rejected"})` — must fail before any host call;
   compare file sha with the pre-call sha.

## Result

| Check | Result |
|---|---|
| Good ladder | `outcome=committed`, `cold_reopen.ok=true`, 14/14 checks true |
| Readback rows | exactly the 7 requested rows (both comments before `LD`, `END` last) |
| Structured ladder | `rungs=2`, `comments=2`; comment before rung 1 and rung 2; rung 2 carries `LD X1, OUT M1, END` |
| Diff | `pou:ProgPou` changed; comments/labels/sdts/tasks/settings unchanged |
| Bad comment (inside rung) | error `GX_IMPORT_FAILED` (RC `6403` = `0x1903`; details `rc=6403, hr=1, errors=136`), exit 3; **work file byte-identical** (`file_unchanged=true`) |
| Flags after bad import | in-memory `compiled=false, modified=true` — why `recover` is required; the on-disk file was untouched |
| Recover rebuild | `errors=0, warnings=0, check_warnings=0`; flags back to `compiled=true, modified=true` |
| Comments merge | `outcome=committed`, cold reopen ok; `added=["D100"], removed=["SM0"], changed=[]`; `count_before=2919, count_after=2919` (one added, one removed) |
| Comments readback | count 2919; `D100 = {"7": "E4A TEST COMMENT"}` present; `SM0` absent; 13/13 checks true |
| `Z0` refusal | `DEVICE_NOT_COMMENTABLE` before any host call; file sha unchanged; no receipt (nothing ran) |
| File sha | changed from `3b6698f5…` to the final sha recorded in the results JSON |

## Conclusion

Comment rows on rung boundaries round-trip exactly on 1.130/FX5U, and the
ladder model reconstructs the two rungs and two comments.  A comment inside a
rung makes the GX import fail with `0x1903`/`6403` and **136 import errors**,
leaving the **on-disk** work copy unchanged while the hidden GX session is left
dirty (`modified=true, compiled=false`); a rebuild recovers it.  Device comment
apply works as a full-list merge with exact readback and `Z0` is rejected before
any host call.

The earlier E4a run (before the backup-retention fix) failed all three gate
paths with `BACKUP_FAILED [WinError 2]` — the retention prune deleted the
just-written backup because copy2 kept the source mtime.  See
[../PITFALLS.md](../PITFALLS.md) §7; the fix is the stamp-ordered prune and the
final run above.

## Confidence

High for the covered flows: exact readback, cold reopen, receipt, and a bad
payload that leaves the file unchanged are all evidenced.  Remaining scope:
row-level `_DC.db` (E4b), nested/multi-rung comment data, ST function-block
callers (E2), and >2,919-comment lists were not exercised.

## Decision

- Comment-row placement rule is enforced by validators (`comment_inside_rung`,
  `comment_row_placement`) and documented in PITFALLS.
- Device comments default to full-list merge; `remove` is explicit; `verify_comments`
  compares the readback against the merged expectation (the earlier "changed
  entry reported as lost" bug is fixed and covered by `tests/test_m1_m2.py`).
- E4a is **done on this environment**; E4b (row-level `_DC.db`) stays open.

## Factors (kept separate)

- **Run history** — an earlier E4a run, before the backup-retention fix, failed
  all three gate paths with `BACKUP_FAILED [WinError 2]`: the retention prune
  deleted the just-written backup because `copy2` kept the source mtime.  The
  results above are from the final run after the stamp-ordered prune
  ([PITFALLS](../PITFALLS.md) §7).
- **Comment-row position** — a `;*` comment row on a rung boundary
  round-trips; a comment inside a rung makes the native GX import fail
  (`0x1903` / `6403` / 136) with the on-disk file byte-identical but the
  in-memory session left `compiled=false, modified=true`, which is why a
  rebuild (`recover`) is required.
- **Payload validation off for the bad case** — the bad payload was sent with
  `validate_payload=False` so the native GX import decided the outcome rather
  than the local validator.
- **Device-comment scope** — full-list merge (2,919 entries preserved, `D100`
  added, `SM0` explicitly removed), with the readback compared against the
  merged expectation; `Z0` is refused before any host call.
- **Build/CPU** — all values are from GX Works3 1.130.0.1, OpenIF 35, FX5U,
  hidden UI mode 2; no other build or CPU was exercised.  PRM is a separate
  factor tested in E1, not in these E4a flows.

## Receipts

The final run's receipts are copied to `docs/experiments/receipts/`:

- `E4a-write-ladder-20261226T152252.json` (op `write_ladder`, committed)
- `E4a-bad-20261226T152252.json` (op `import_xml`, rejected)
- `E4a-comments-20261226T152252.json` (op `apply_comments`, committed)
- `E1-prm-import-20261226T082403Z-e6c1e3.json` (op `import_plc_format`, committed)
- `recover-20261226T082448Z-1a3242.json` (op `rebuild`, committed)

plus `E1-apply-noprm-20261226T152252.json` / `E1-apply-prm-20261226T152252.json`
for the E1 cases.  All copied receipts pass `receipts.validate_receipt`.
