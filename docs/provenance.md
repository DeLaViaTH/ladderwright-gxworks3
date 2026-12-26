# provenance — where the capability ideas came from

As of 2026-12-26.  This follows the provenance-log pattern of proposal §3.5 /
Appendix F: for each item, record the origin, the pattern taken, whether code
was copied, and the licence **as shown by the files present at write time**.
It is not a legal review.  The repo's recorded position (proposal §3.5, RV
F-17): all items are **independent reimplementation from documented
behaviour/spec; no code copied** — not "clean-room" (the sources were read).
Third-party checkouts live only under `refs/` and nothing from them is
vendored into `gxw3ctl/`; this table records the idea source for review.

## 1. Source register (checkouts / reports present at write time)

| Source | Local copy | Licence as shown by files at write time | Use here |
|---|---|---|---|
| Arienax/gxworks-agent | `refs/gxworks-agent` | **AGPL-3.0** (`LICENSE`, `LICENSE-SCOPE.md`, `NOTICE`) | ideas/process only; no code copied |
| purinzan/gx3-cli-mcp | `refs/gx3-cli-mcp` and `refs/eco/gx-trace` | **Source-available proprietary** (`LICENSE` / `LICENSE.txt`: "SOURCE-AVAILABLE PROPRIETARY LICENSE", Copyright 2026 purinzan) | ideas only; no code copied |
| Anisyo/gx3-mcp | `refs/eco/gx3-mcp-anisyo` | **MIT** (`LICENSE`, Copyright 2026 Anisyo) | schema/process ideas only; no code copied |
| LegnA12/gx3-mcp | `refs/eco/gx3-mcp-legna12` | **MIT** (`LICENSE`, Copyright 2026 LegnA12) | ideas only; no code copied |
| py-gxw3call | `refs/eco/py-gxw3call` | **MIT** (`LICENSE`, Copyright 2026 Wadangzz) | measured facts/ideas only; no code copied |
| GXBridge-MCP | `refs/GXBridge-MCP` (README only) | **no LICENSE file in the copy** — treated as proprietary / ideas-only | feature-surface ideas only; no code copied |
| CMsoft Import for Melsec | not checked out under `refs/`; described in `research/gxw3-upgrade/reports/05-ecosystem-scan.md` | commercial EULA per proposal §3.5 (not re-checked here) | error codes/rules as facts; no template/manual text copied |
| NSA-toolchain | not under `refs/` at write time; described in `research/gxw3-upgrade/reports/01-nsa-toolchain.md` | MIT per proposal §3.5 / report 01 (not re-checked here) | process/template ideas only; no code copied |
| Local GX Works3 observations | this machine: GX Works3 1.130.0.1 / FX5U / OpenIF 35 | local evidence (receipts under `docs/experiments/receipts/`) | the live facts behind every verified/partial status |
| Public/vendor facts | `GXW3Call_local_tlb.txt` (type-library dump in repo), GX Works3/OpenIF behaviour, Win32 `BM_CLICK`, Python stdlib | public interfaces / local dump | API names, protocol facts, Win32 constant |

No code from the AGPL/proprietary sources is bundled in `gxw3ctl/`; `refs/`
holds the study checkouts as-is.  No compliance claim beyond the licence files
shown above; a reviewer should confirm before any redistribution.

## 2. Per-item provenance

`code_copied` is the repo's recorded state: **no** for every item
(independent reimplementation).  "Origin" names the idea/observation source;
the implementation is in `gxw3ctl/` and the evidence is under
`docs/experiments/`.

| Item | Origin (idea/observation) | Source location | Pattern used | code_copied | Licence (as shown) | In this repo / evidence |
|---|---|---|---|---|---|---|
| U-00 baseline, cold reopen, fingerprint | local GX 1.130.0.1/FX5U; NSA-toolchain doc/verify templates | reports/01; E0 | baseline, open side effect, cold reopen, ZIP fingerprint fallback | no | local; NSA MIT per report 01 | `gxw3ctl/fingerprint.py`, `docs/experiments/E0.md`, `data/E0-results.json` |
| U-01 strict gate, transaction, publish | proposal §4 design; local E0/E1/M1 runs | upgrade-proposal v2.1; E0/E1/M1 | gate before save, cold-reopen verify, preview→token→apply, C2 publish | no | local design | `gxw3ctl/commit.py`, `gxw3ctl/transaction.py`, `data/M1-acceptance-results.json` |
| U-02 backup, preview, token binding | local; backend patterns from reports/01/04 | PITFALLS §7/§8; PITFALLS §1 | rolling + LKG backup, preview record, hash/flags/kind/target-bound token | no | local design | `gxw3ctl/state.py`, `gxw3ctl/commit.py`, `data/M1-acceptance-results.json` |
| U-03 error model + envelope + exit codes | local GX codes; CMsoft/GX error facts as reference | E1/E4a/E2; PITFALLS §2 | GX code catalog → code/exit/stage/remediation, single JSON envelope | no | local; error-code facts | `gxw3ctl/errors.py`, `docs/experiments/E1.md` |
| U-04 safety policy (C-levels, C4 off, C5 opt-in, layout invariant, ownership) | proposal §3.3/§3.7; ecosystem: py-gxw3call hidden/close facts, CMsoft/LegnA12 allowlist idea | reports/05; PITFALLS §10–§12 | C0–C5, hard-off C4, attach read-only, BM_CLICK-only layout guard, own-simulator ownership | no | local design; ideas only | `gxw3ctl/policy.py`, `gxw3ctl/simui.py`, `tests/test_policy_simui.py` |
| U-05 test runner, offline CI, fake-host contract | local; NSA shuffle/seed + selftest idea | reports/01/04 | fake host + recorded transcript, seed shuffle, two same-order passes | no | local | `tests/`, `tools/offline_ci.ps1`, `tools/evidence_sweep.py` |
| U-06 receipts, audit, steps[] | local; NSA evidence/verify idea | reports/01; proposal Appendix B | receipt schema, immutable runs, `checks[]`/`steps[]`, best-effort audit JSONL | no | local design | `gxw3ctl/receipts.py`, `docs/experiments/receipts/` |
| U-07 CLI/API parity | local | COMMANDS.md; `__main__.command_names()` | parser = expected command table, one JSON envelope | no | local | `gxw3ctl/__main__.py`, `tools/check_docs.py` |
| U-08 validators v2 | local E4a/E2/E2b/E2c; CMsoft/Arienax comment/FB-call rules as reference | reports/05; E4a/E2/E2b/E2c | rule registry, severity gating, reserved mnemonics, comment-row placement, FB-call policy | no | local; rules as facts | `gxw3ctl/validators.py`, `tests/test_validators_v2.py` / `_v3.py` |
| U-09 ladder rung model | local E4a; Arienax `ld_mld.py:326` idea `[A]` per proposal §4F | reports/05; E4a | LD/OUT rung model + comment-row placement | no | ideas only (Arienax AGPL) | `gxw3ctl/model/ladder.py`, `docs/experiments/E4a.md` |
| U-10 device comments | local E4a/E4b; `_DC.db` schema idea from Anisyo/purinzan `[A]` | proposal §4F; PITFALLS §5/§15 | full-list merge + readback + explicit remove; row-level update experimental | no | ideas only (MIT / proprietary) | `gxw3ctl/model/comments.py`, `docs/experiments/E4a.md`, `E4b.md` |
| U-11 xmldiff v2 + canonical hash | local E0/E4a/E2 | PITFALLS §6 | section diff, canonical content hash, `--area` | no | local | `gxw3ctl/xmldiff.py` |
| U-12a registry, caps --check, doctor, README banner | local; NSA judgement-first capability registry / generated snapshot idea | reports/01/04; proposal §4G | JSON registry, per-cap evidence files, `caps --check`, doctor, claims marker | no | ideas only (NSA MIT) | `gxw3ctl/registry.py`, `registry/capabilities.json`, `docs/CAPABILITIES.md`, `tools/check_docs.py` |
| U-12b selftest, evidence sweep, live doctor | local; NSA selftest + shuffle/seed/leak run idea (proposal R-1) | reports/01; U12B-LIVE | selftest, `evidence run/verify/promote` (no auto-promote), seed/order/leak receipt, 14-check live doctor | no | ideas only | `gxw3ctl/transaction.py` `evidence`, `tools/evidence_sweep.py`, `tools/live_evidence_sweep.py`, `docs/experiments/U12B-LIVE.md` |
| U-13 experiments E1/E4a/E2/E4b/E5 | local GX observations | `docs/experiments/` | experiment docs + receipts + raw data | no | local | E1/E4a/E2/E4b/E5 + receipts |
| U-14 simulator I/O contract | local E5; SD203/SM403/SD0 + bit-name facts from Arienax `GxWorks3ComBridge.cs` via reports/05 | E5, SIM-M0-LIVE, SIMULATOR.md | `StartSimulator` without download, bit names, state reads, target-bound buttons | no | local; facts/ideas only | `gxw3ctl/simui.py`, `gxw3ctl/api.py`, `docs/SIMULATOR.md` |
| U-15 offline `.gx3` reader | local; DB schema idea from Anisyo/purinzan `[A]` | proposal §4F; E4b | read-only ZIP + `*_DC.db` reader, synthetic + real sample tests | no | ideas only | `gxw3ctl/gx3file.py`, `docs/experiments/E4b.md` |
| U-16 session daemon + queue + locks | local design; MCP/stateless-server pattern from report 02 (GXBridge/tovex) | reports/02; SESSION-MCP-LIVE, SESSION-TIMEOUT-LIVE | single host, global lock, per-project lock, daemon registry (`_write_registry`), per-op timeout, orphan report | no | local design | `gxw3ctl/session.py`, `docs/experiments/SESSION-*.md` |
| U-17 MCP server | local; MCP stdio idea (report 02 B6 / GX-* patterns) | SESSION-MCP-LIVE; COMMANDS.md | stateless JSON-RPC stdio, capability filter, two-step token, refusal `isError`, per-call timeout | no | local design | `gxw3ctl/mcp_server.py`, `docs/experiments/SESSION-MCP-LIVE.md` |
| U-18 docs, skills, generated capabilities | local; NSA docs templates (PITFALLS/UNSUPPORTED/VERIFY/SKILL + checks) | reports/01; proposal §4I/§6 | required docs, generated CAPABILITIES, check_docs drift guard, AGENTS/SKILL | no | ideas only | `docs/CAPABILITIES.md` + `UNSUPPORTED`/`RECIPES`/`RECOVERY`/`VERIFY`/`provenance`/`AGENTS`/`SKILL`, `tools/gen_capabilities.py`, `tools/check_docs.py` |
| U-19 two-stage FB/FUN + PRM-first | local E2/E2b/E2c; Arienax staged-import process and py-gxw3call PRM-first/RebuildProject(2) ideas `[A]` | reports/05; E2/E2b/E2c; PITFALLS §14/§19 | declaration → caller (`allow_fb_call`), FUNCALL pin rows, pin walker, `<returnType>` child element, MAIN scan registration | no | local; AGPL/MIT ideas only | `gxw3ctl/authoring.py`, `gxw3ctl/api.py` (`add_st_pou_with_caller`), `tools/live_u19_variants.py`, `docs/experiments/E2.md` / `E2b.md` / `E2c.md` |
| U-20 real-PLC bench / C4 | local design; no bench/hardware | — | blocked by design (no hardware, no separate trust boundary) | no | — | `gxw3ctl/policy.py` (`REAL_PLC_DISABLED`), `docs/UNSUPPORTED.md` §1 |

## 3. Notes for reviewers

- Where the source is AGPL-3.0 (Arienax/gxworks-agent) or proprietary
  (purinzan, GXBridge), only the **idea/process** is used; the implementation
  here is written against the public OpenIF type library
  (`GXW3Call_local_tlb.txt`), GX Works3 exports and live observations.  No
  source file, comment text or template from those repos was copied.
- MIT sources (Anisyo, LegnA12, py-gxw3call, NSA-toolchain) are still recorded
  as idea-only; if a future change copies code or text from them, add the
  copyright + permission notice and a `NOTICE.md` entry (proposal §3.5).
- CMsoft: only error codes / rules as facts; no manual/template text.
- The commit-level check "PITFALLS ทุกข้อมี evidence" and the provenance
  reviewer sign-off (Appendix F: `reviewer`, `date`) remain a team review step
  — this file records the sources, not an approval signature.
