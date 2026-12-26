# E4b — row-level `_DC.db` device-comment editing (U-13, M1)

| | |
|---|---|
| Date | 2026-12-26 15:35 (Asia/Bangkok; run stamp `20261226T153500`) |
| Engine | GX Works3 1.130.0.1, OpenIF 35, FX5U, hidden host |
| Script | `tools/live_e4b_row_level.py` (run via `gx3ctl.ps1` with `GX3CTL_ENTRY`); schema probe: `tools/probe_e4b_dc.py` |
| Raw data | [data/E4b-results.json](data/E4b-results.json), schema dump `tests/work/e4b_schema.json` |
| Source copy | `tests/work/live_e1_e4a/e4a_comments.gx3` (GX-saved, sha256 `0d9e3ef1…a71a`; D100 comment `E4A TEST COMMENT`, SM0 comment explicitly removed by E4a) |
| Archive member | `5dbf54f1a6ce68b0_DC.db` |
| Boundary | copies under `tests/work/live_e4b/20261226T153500/` only; original sample untouched |

## Question and the author-reported claim under test

Ecosystem notes (Anisyo/purinzan, `[A]`) say device comments can be written
row-level in the `.gx3` archive's `*_DC.db`: `DEVICE_DATA` with
`DevCode` (M=1/SM=2/X=16/Y=17/D=32/SD=33/…), `CmtNo 6`, `BitNo`, joined to
`COMMENT_DATA` by `Seq`.  E4b tests whether 1.130/FX5U GX Works3 reads such
row-level edits.

## Schema (1.130 FX5U, opaque constants observed)

`-- probe: read-only from the archive --`

| Table | Rows | Columns |
|---|---|---|
| `DEVICE_DATA` | 2920 | `SEQ PK, DevCode, ExtCode, ExtNo, IsLocal, DevNoHigh, DevNoLow, BitNo` |
| `COMMENT_DATA` | 2919 | `SEQ PK, DeviceSEQ, CmtNo, CmtData, DelFlag` |
| `DEVICE_COMPINFO` | 0 | `DevCode, ExtCode, IsLocal, ExtNo, TypeOrder, StartDeviceNoHigh/Low, EndDeviceNoHigh/Low` |

Sequence facts observed: `DEVICE_DATA.SEQ` 1..2920; `COMMENT_DATA.SEQ` 1..2919
is an **independent** sequence (`SEQ=1` is attached to `DeviceSEQ=2920`, the
D100 device row), and device row `SEQ=1` (SM0) has **no** comment row after
E4a's explicit remove.  All comment rows use `CmtNo=6`; `DelFlag` is `NULL`
everywhere in the GX-written copy.  Every row's `CmtData` was non-null.

## Steps

Each case: copy the source, unzip `*_DC.db`, edit rows with `sqlite3`, repack
the `.gx3` (other members byte-identical), open the repacked file in a hidden
GX host, call `export_xml_text()` and read device comments with
`gate.device_comments`; also run the offline `gx3file.Gx3Reader`.  No save
between the edit and the export.

| Case | Row edit |
|---|---|
| A update | `UPDATE COMMENT_DATA SET CmtData='E4B ROW EDIT'` for D100 |
| B insert | insert `DEVICE_DATA(SEQ=2921, DevCode=32, DevNoLow=101, BitNo=0)`; insert `COMMENT_DATA(SEQ=2920, DeviceSEQ=2921, "E4B ADD D101")` and `COMMENT_DATA(SEQ=2921, DeviceSEQ=1, "E4B ADD SM0")` |
| C delflag | `UPDATE COMMENT_DATA SET DelFlag=1` for D100 |
| D delete | `DELETE FROM COMMENT_DATA WHERE DeviceSEQ=<D100 device seq>` |

## Result

| Case | GX export after opening the edited archive | Offline reader | Notes |
|---|---|---|---|
| A update | D100 = `{7: "E4B ROW EDIT"}`; count 2919 | D100 `E4B ROW EDIT` | before: `{7: "E4A TEST COMMENT"}` |
| B insert | D101 = `{7: "E4B ADD D101"}`, SM0 = `{7: "E4B ADD SM0"}`; count 2921 | both present, count 2921 | no rebuild or save was called |
| C delflag | D100 still `{7: "E4A TEST COMMENT"}`; count 2919 | D100 still present | `DelFlag=1` had **no effect** |
| D delete | D100 absent; count 2918 | D100 absent | deletion works by deleting the `COMMENT_DATA` row; the device row remains |

For every case: GX opened the edited archive with
`flags={compiled: true, modified: false}`; the source copy's sha was unchanged
(`0d9e3ef1…a71a` before and after); the edited archives differ only in the
`_DC.db` member.  No save was performed, so "persisted after GX saves" was not
exercised.

## Conclusion

On 1.130/FX5U, GX Works3 reads row-level `_DC.db` changes at open/export time:
**update, insert and delete all reflect in the exported device comments**
without a rebuild.  The row model confirmed: device rows and comment rows are
separate tables with independent `SEQ` spaces, joined by
`COMMENT_DATA.DeviceSEQ = DEVICE_DATA.SEQ`; a comment is removed by deleting
its `COMMENT_DATA` row (`DelFlag=1` is not a delete flag); `CmtNo=6` maps to
XML comment number 7.  A new comment for a new device needs both a
`DEVICE_DATA` row and a `COMMENT_DATA` row; re-adding a comment to an existing
device row only needs the comment row.

Caveat: after `COMMENT_DATA.SEQ=1` was freed by E4a's explicit SM0 remove, GX's
own XML import reused that slot for a new comment; row-level code must
allocate/choose unique `SEQ`/`DeviceSEQ` pairs itself.

## Factors (kept separate)

- **Only the `*_DC.db` member was edited** — the other archive members stayed
  byte-identical, and no rebuild or GX save was called between the row edit and
  the export, so the exported comments are GX's read of the edited table at
  open/export time.
- **Source copy** — `tests/work/live_e1_e4a/e4a_comments.gx3` is the GX-saved
  E4a copy (`0d9e3ef1…a71a`).  Because E4a had explicitly removed SM0,
  `COMMENT_DATA.SEQ=1` was free, and GX's own XML import reused that slot for
  a new comment (caveat: row-level code must allocate unique `SEQ`/`DeviceSEQ`
  pairs itself).
- **One comment number** — every comment row used `CmtNo=6` (`CmtNo=6` maps to
  XML comment number 7); other comment numbers were not exercised.
- **`DelFlag` behaviour** — GX-written rows had `DelFlag=NULL`; setting
  `DelFlag=1` had no effect, whereas deleting the `COMMENT_DATA` row removed
  the comment.  `DelFlag` values other than `1` were not tested.
- **Row shape** — a new device comment needs both a `DEVICE_DATA` row and a
  `COMMENT_DATA` row; re-adding a comment to an existing device row needs only
  the comment row.
- **No save after the edit** — "persisted after GX saves" was not exercised;
  one CPU (FX5U) and one GX build (1.130) only.

## Confidence

High for the four cases on this build: GX export and the offline reader agree in
each case, and the unchanged archive confirms the only input was the row edit.
Limits: one comment number (`CmtNo=6`), one CPU (FX5U), one GX build; not
tested with a concurrent GX session, with a GX save/publish after the row edit,
or with `DelFlag` values other than `1`.

## Decision

- The default device-comment path **stays full-list merge + readback + explicit
  remove** (D-06) — row-level stays an **experimental `[A]`** path, now with a
  verified 1.130 schema/readback receipt.
- `gx3file.Gx3Reader` device-comment note is updated to "layout verified on
  1.130 FX5U (E4b)".
- E4b is **done on this environment** as an experiment; no default switch.
