# Ladderwright

**An AI-native control plane for Mitsubishi GX Works3 — verified PLC projects from the command line and MCP.**

Ladderwright drives **GX Works3** (MELSEC iQ-F **FX5U**, GX Works3 **1.130.0.1**, OpenIF 35) from outside the
IDE: open / create / save projects, rebuild and build, export and import PLCopen XML, author ST / FB / FUN /
ladder logic with validators, run the GX Simulator3 simulator and read/write device memory (M, X, Y, D, W, …)
— with a safety gate designed for agents: preview → token → apply, backup, cold reopen, receipts.

The command-line tool and Python package are named `gxw3ctl` (the host process is `Gxw3Host.exe`).

Current release: **v0.3.1** (2026-12-27) — docs-truth, Python-compatibility and evidence-provenance patch.
See [docs/CHANGELOG.md](docs/CHANGELOG.md) and the repository tags.

> **How this was built — AI disclosure.** This project was designed, implemented, tested and documented by
> an **AI coding agent** (DeepSeek Harness, model `deepseek-flash`) running on a real Windows workstation with
> GX Works3 installed, under the requirements, direction and final sign-off of a human maintainer
> ([DeLaViaTH](https://github.com/DeLaViaTH)). The live runs, experiments and receipts in this repository were
> produced during that work. The human owner is accountable for the release. See [Built with AI](#built-with-ai).

> **Not affiliated with Mitsubishi Electric.** GX Works3, MELSEC, FX5U and GX Simulator3 are trademarks of
> Mitsubishi Electric Corporation. This is an independent, unofficial tool. Real-PLC write / transfer paths are
> **refused by the `gxw3ctl` control plane** (`REAL_PLC_DISABLED`); everything here is tested against the
> **simulator** only. That refusal is a tool-layer policy, **not a security boundary** — read
> [Trust boundary](#trust-boundary).

---

## STATUS BANNER — read before trusting any claim

Capability truth lives in [`registry/capabilities.json`](registry/capabilities.json) and is checked by
`gxw3ctl caps --check` (must be green) plus `python tools/check_docs.py`. **`verified` means a real receipt
exists under `registry/evidence/`** — no receipt, no verified claim.

<!-- claims: verified=8 partial=26 unverified=20 blocked=2 planned=0 -->

| status | count | meaning |
|---|---|---|
| verified | 8 | receipt + `caps --check` green (see [docs/STATUS.md](docs/STATUS.md)) |
| partial | 26 | implemented / partly tested, not promoted |
| unverified | 20 | implemented or seeded, not live-tested for this release |
| blocked | 2 | closed by policy C4 (`transfer.real_plc`, `slmp.real` — real PLC) |
| planned | 0 | seed / stub only |

Milestones (honest, as of 2026-12-26): **M0 pass with one disclosed literal-reading nuance** (G1 visible-GUI
coexistence live `20261226T214941` and G2 E0b/E0d decisions closed in t51; the M0-live #5 mid-save sha-change
nuance is disclosed in [docs/STATUS.md](docs/STATUS.md)), **M1 pass 10/10** per the separate-agent audit
(t47 addendum; AI auditor, not an external human audit), **M2 partial**, **M3 conditional/blocked**
(U-19 experiment pending, U-20 needs a bench PLC). The full gap list is in
[docs/STATUS.md](docs/STATUS.md) §"Known gaps" and [docs/UNSUPPORTED.md](docs/UNSUPPORTED.md).
A separate-agent capability audit (an AI auditor role in the same working session, **not an external human
audit**) is recorded in [docs/experiments/ACCEPTANCE-AUDIT-FINAL.md](docs/experiments/ACCEPTANCE-AUDIT-FINAL.md)
and its [addendum](docs/experiments/ACCEPTANCE-AUDIT-FINAL-ADDENDUM.md).

What the live evidence covers (GX Works3 1.130.0.1 / FX5U / GX Simulator3, on the author's workstation):
project open/save with cold-reopen verification, XML import / export, ST / FB / FUN authoring (including
two-stage FB/FUN callers and MAIN-scan registration), device comments, simulator RUN/STOP/RESET and device
I/O, the U-15 offline reader's LabelData/LDDB layout, session daemon whitelist / lock-leak / host-tree-death /
post-save host-read failure, per-call timeouts and per-project locks, a truly stuck host, FIFO fairness with
24 queued readers and writer hammering, MCP stdio with DSH's bundled MCP client SDK (preview/verify-only/
apply/replay), a foreign pre-existing simulator + already-start, token retry-to-APPLIED, and host-kill
recovery (`OUTCOME_UNKNOWN`, no auto-retry). Visible-GUI coexistence (E0d) is live-verified: a visible GX
Works3 GUI project A (`ui=0`) and a hidden-host copy B (`ui=2`) are separate GX processes with no
window/foreground change and no attach (`data/E0-VISIBLE-COEXIST-live-results.json`). **t54 live capability sweep
(2026-12-26):** all 56 registry capabilities covered on fresh copies — 52 passed, 4 unsupported on GX Works3
1.130.0.1 (`object.rename`, `object.delete`, `object.comments_read`, `monitor.all_pou`); no promotion. **Not covered:**
PRM-first / `PRM_CPU_MISMATCH`, a full DSH headless agent turn (the smoke uses the DSH-bundled client SDK),
human TH/EN sign-off, independent evidence review, and anything against a real PLC. See
[docs/experiments/M1M2-CLOSURE.md](docs/experiments/M1M2-CLOSURE.md) for the t53 closure runs.

---

## Why another GX Works3 automation?

Because "the agent changed my PLC project" has to be *checkable*. Ladderwright is built around a trust floor:

- **Work on a copy.** The original `.gx3` is touched only by an explicit C2 `publish --apply` / `restore --apply`
  after the run is `committed` and its cold reopen passed. There is no "mutate in place" shortcut.
- **Preview → token → apply.** A mutating operation first runs with `--dry-run` (or MCP without `token`), which
  returns a bound token. The apply must present the same run directory and token; the token is bound to state
  hash, payload hash, operation kind and target. A refused pre-mutation check does **not** burn the token; drift
  requires a new preview; `TOKEN_REPLAYED` only means the token already reached APPLIED.
- **Strict gate.** validators → backup → import/rebuild → save → **cold reopen in a fresh hidden host** →
  fingerprint → receipt. `committed` is the only success outcome. `rejected` / `outcome_unknown` /
  `saved_unverified` are failures with their own receipts.
- **Never auto-retry after `outcome_unknown` / `HOST_TIMEOUT`.** Inspect file sha, flags, receipt and backup first
  ([docs/RECOVERY.md](docs/RECOVERY.md)).
- **Real-PLC operations are refused by the control plane.** C4 operations (real-PLC transfer, upload from a
  real PLC, SLMP remote, device writes while online on real hardware) raise `REAL_PLC_DISABLED` in the
  CLI / MCP / Python API; `--allow-real-plc` is ignored by design. This is a tool-layer policy, not a host
  security boundary — see [Trust boundary](#trust-boundary).
- **Attached / visible GUI projects are read-only** (`GX3_ATTACH=1`). Mutations are refused `ATTACH_NOT_ALLOWED`
  before any host call. Edit a copy, then `publish --apply`.
- **Hands off your window layout.** The tool never minimizes, moves, resizes or repositions GX Works3 /
  GX Simulator3 windows (invariant C-1). It only sends target-bound button clicks (RUN / STOP / RESET) to the
  simulator it owns; a foreign running simulator is refused `SIMULATOR_FOREIGN`.
- **Evidence, not assertion.** Each operation writes a JSON receipt (checks, steps, before/after sha, flags,
  diff summary); receipts are immutable and `run_dir` cannot be reused once `receipt.json` exists.

### Trust boundary

`REAL_PLC_DISABLED`, attach read-only, preview→token→apply and receipts are enforced by the Python control
plane (`gxw3ctl/`). They are **mistake guards and an audit trail, not a security boundary**:

- **Default host build:** the real-PLC-only host operations (`online_close`, `logon`, `set_status_mode`,
  `set_run_status`, `upload_project`, `slmp`, `slmp_open`, `slmp_close`) are compiled out and return
  `REAL_PLC_DISABLED` (`host/Gxw3Host.cs`, `#if GXW3HOST_ALLOW_REAL_PLC`; a source rebuild can re-enable
  them — the Python control plane still refuses C4).
- **Listening host (`gx3ctl.ps1`):** the host requires a per-launch token as the first line
  `{"op":"hello","token":...}`; the wrapper generates it (`--token`) and passes it to the Python client as
  `GXW3HOST_TOKEN`. A connection without the hello line is rejected and the host exits 3.
- **What remains:** `online_open`, `download` and `upload` are still callable on the host because the
  simulator path uses the same OpenIF calls (`sim_start → online_open → download`). The host cannot tell
  whether a project's connection destination is a simulator or a real PLC. The hello token is only an accident
  guard: same-user code can read the launch arguments/environment, launch its own host, or call GX Works3
  COM directly. Receipts and flags can likewise be forged by the same account.
- **Therefore: run this on a test machine or VM that is not connected to a real PLC.** Do not treat the guard
  as protection against a hostile or unrestricted agent.

## How it works

```
        agent / CLI / Python                               MCP client (stdio JSON-RPC)
                │                                                    │
                ▼                                                    ▼
   ┌──────────────────────┐                              ┌───────────────────────┐
   │  gxw3ctl (Python)    │◄──── session daemon ────────►│  gxw3ctl mcp          │
   │  CLI · API · gates   │      (locks, timeouts)      │  capability-filtered  │
   └─────────┬────────────┘                              └───────────────────────┘
             │ TCP loopback, one JSON object per line
             ▼
   ┌──────────────────────┐
   │ Gxw3Host.exe (x86)   │  C# / .NET Framework 4, built from host/Gxw3Host.cs
   │ COM vtable → OpenIF  │
   └─────────┬────────────┘
             ▼
   ┌──────────────────────┐        ┌─────────────────────────┐
   │ GX Works3 1.130      │◄──────►│ GX Simulator3 (FX5U)    │
   │ (hidden GXW3.exe)    │        │ target-bound BM_CLICK   │
   └──────────────────────┘        └─────────────────────────┘
```

- `host/Gxw3Host.cs` — 32-bit COM host; resolves `GXW3Call.dll` methods through the real type library
  (`GXW3Call_local_tlb.txt`), opens projects with `lUserInterfaceMode=2` (hidden), and speaks newline-delimited
  JSON on loopback TCP (listening mode requires the launch-token hello; C4-only ops are compiled out).
- `gxw3ctl/` — ~11k lines of stdlib-only Python: host client, project API, authoring/validators, transaction
  pipeline, session daemon, MCP server, receipts, capability registry, offline `.gx3` reader, SLMP client.
- `gx3ctl.ps1` — wrapper that launches the x86 host at the shell's integrity level (a low-integrity shell makes
  the hidden GX Works3 abort) and runs `python -m gxw3ctl` with the host port injected.
- `install.ps1` — builds `bin/Gxw3Host.exe` with the .NET Framework 4 `csc.exe` and copies it to
  `%LOCALAPPDATA%\gx3host\Gxw3Host.exe` (ASCII path; non-ASCII paths crash hidden GX).

## Requirements

- **Supported platform: Windows x64 only.** Tested on Windows 11 with PowerShell 5+; Linux and macOS are
  **not supported** for actual use (the host is a Windows COM/.NET binary). The offline suite is also run
  on `ubuntu-latest` in CI as an import/skip-guard check — Windows-only tests are skipped there, nothing
  live is claimed for Linux.
- **Python 3.12+**, standard library only — there are no third-party dependencies. CI runs the offline suite on
  Python 3.12 and 3.13 on Windows and Ubuntu; the local measurement was Python 3.13.7. The CLI accepts both
  `remote <action> PROJECT --sim` and `remote <action> --sim PROJECT` (argument-order normalisation added in
  0.3.1 for older Python 3.12 patch releases that mis-parse the second form).
- `.NET Framework 4` `csc.exe` (present on Windows) to build the host — no Visual Studio needed.
- **GX Works3 1.130.0.1** with Open Interface (`GXW3Call.dll`) and GX Simulator3 installed for live use.
  Only **GX Works3 1.130.0.1 / FX5U / GX Simulator3** has been exercised; other GX Works3 versions and CPU
  families are untested. Offline tests, validators, registry/doc checks, the offline `.gx3` reader and the
  evidence sweep need **no GX Works3 installation**.

## Quick start

**First 15 minutes, one complete example:** [docs/QUICKSTART.md](docs/QUICKSTART.md) — a start/stop
self-hold program, simulator drive, expected readback and cleanup. The walkthrough uses `preview → token →
apply → cold reopen → simulate`; the timer variant is marked as not yet live-verified in this release.

```powershell
git clone https://github.com/DeLaViaTH/ladderwright-gxworks3.git
cd ladderwright-gxworks3
python -m venv .venv
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1

# version / capabilities (offline)
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 version
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 caps --check

# work with a project
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 info  .\sample.gx3 --json
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 export-xml .\sample.gx3 .\out.xml
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 create .\new.gx3 --cpu FX5U --language ladder --rebuild --save
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 rebuild .\sample.gx3

# devices on the simulator (starts GX Simulator3 if needed)
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 read  .\sample.gx3 M0 D100 X0
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 write .\sample.gx3 --set M0=1 --set D100=1234

# RUN/STOP/RESET buttons need a session daemon (it owns the simulator;
# remote run|reset auto-start it, remote stop needs it already running)
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 session open --project .\sample.gx3
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 remote run  .\sample.gx3 --sim
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 remote stop .\sample.gx3 --sim
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 session close --project .\sample.gx3
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 session stop
```

Mutating commands follow preview → apply:

```powershell
# 1) preview (no mutation) — prints run_dir and token
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 save .\copy.gx3 --run-dir .\run1 --dry-run
# 2) apply with the returned token and the same run dir
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 save .\copy.gx3 --run-dir .\run1 --token <TOKEN>
# 3) publish the committed copy over the original (C2, explicit --apply)
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 publish --from-run .\run1 --to .\original.gx3 --apply
```

Programmatic use (one host, one session):

```python
from gxw3ctl import GxWorks3

with GxWorks3() as gx:
    with gx.open(r".\copy.gx3") as project:
        print(project.plc_type())          # {'name': 'FX5U', ...}
        print(project.pous())
        project.export_xml(r".\out.xml")
        project.sim_start()
        print(project.read_devices(["SD0", "M0", "D0", "X0"]))
        project.write_devices(bits={"M0": 1}, words={"D100": 1234})
        project.plc_stop(); project.plc_reset(); project.plc_run()
        project.download(stop_sim=True, reset_after=True, run_after=True)
        project.sim_stop()
```

**MCP server** (stateless stdio JSON-RPC; project tools go through the session daemon, mutating tools are
two-step preview → token → apply):

```powershell
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m gxw3ctl mcp
```

Example MCP client configuration:

```json
{
  "mcpServers": {
    "ladderwright": {
      "command": "C:\\path\\to\\ladderwright\\.venv\\Scripts\\python.exe",
      "args": ["-m", "gxw3ctl", "mcp"],
      "cwd": "C:\\path\\to\\ladderwright"
    }
  }
}
```

The exact CLI surface (every command, flags, and contract) is in
[docs/COMMANDS.md](docs/COMMANDS.md); workflows with exact commands are in [docs/RECIPES.md](docs/RECIPES.md);
failure semantics in [docs/RECOVERY.md](docs/RECOVERY.md); hard limits in
[docs/UNSUPPORTED.md](docs/UNSUPPORTED.md).

## Verify it yourself (offline, no GX Works3 needed)

<!-- test-count: 738 -->
<!-- test-count note: checked against unittest discovery by tools/check_docs.py -->

```powershell
.\.venv\Scripts\python.exe -W ignore -m unittest discover -s tests -t .   # 738 tests local (11 skipped, 2026-12-27)
.\.venv\Scripts\python.exe tools\check_docs.py                            # README/commands/registry/test-count drift
.\.venv\Scripts\python.exe -m gxw3ctl caps --check                        # registry + evidence hashes
.\.venv\Scripts\python.exe -W ignore tools\evidence_sweep.py              # seed-shuffled, leak-checked probes
```

or `powershell -ExecutionPolicy Bypass -File tools\offline_ci.ps1`. GitHub Actions runs the same offline gate
on `windows-latest` and `ubuntu-latest` with Python 3.12 and 3.13
([`.github/workflows/offline-ci.yml`](.github/workflows/offline-ci.yml),
[latest runs on main](https://github.com/DeLaViaTH/ladderwright-gxworks3/actions/workflows/offline-ci.yml));
the Ubuntu job is a skip-guard check (Windows-only tests are skipped; live GX use is Windows-only).
The vendor sample project used by two sweep probes is not published, so those probes report `skipped`.
The README `<!-- test-count: 738 -->` marker is checked against `unittest` discovery, so the headline count
cannot drift again without `tools/check_docs.py` failing.

## Repository layout

| Path | What |
|---|---|
| `gxw3ctl/` | Python package (CLI `__main__`, `api.py`, `commit.py`, `session.py`, `mcp_server.py`, `registry.py`, `authoring.py`, `validators.py`, `simui.py`, `slmp.py`, `model/…`) |
| `host/Gxw3Host.cs`, `bin/Gxw3Host.exe` | 32-bit C# COM host and prebuilt binary (sha256-pinned in `registry/host.json`) |
| `gx3ctl.ps1`, `install.ps1` | wrapper and host installer |
| `tools/` | offline CI, docs/registry checks, evidence sweep, and the live acceptance scripts (need GX Works3) |
| `tests/` | unittest suite with a fake host, fixtures and recorded transcripts |
| `registry/` | capability registry, evidence files, host pin |
| `docs/` | commands, status, capabilities, recipes, recovery, pitfalls, migration, simulator, provenance, changelog |
| `docs/experiments/` | experiment records with raw results and receipts from live runs |
| `examples/` | `demo.py`, ST example |

## Adversarial agent review (not an external human audit)

Before publication the code went through an adversarial multi-agent review by **separate AI reviewer agents**
(same DeepSeek Harness setup as the author; correctness, lifecycle, contract, security lenses). It was **not an
external human audit** and is **not a proof of correctness**. 38 findings were reported, 6 duplicates merged,
**11 confirmed major defects** were fixed before release; 20 lower-severity findings exceeded the report cap
and were not verified. Details, fixes and regression tests are in
[docs/REVIEW-2026-12-26.md](docs/REVIEW-2026-12-26.md). Please open an issue for anything you find. The audit
snapshots in `docs/experiments/` were likewise produced by a separate AI auditor agent.

**Known limitations of this release (2026-12-26):**

- **Live evidence is post-fix only for the re-run paths.** The 11 review fixes have offline regression
  tests; post-fix live re-runs cover import/rebuild save+cold reopen, reused-run-dir refusal, remote
  `--sim`, G36 post-RESET reads and E0d visible-GUI coexistence (P0c/P0d/G36/t51). The full pre-fix live
  suite was not re-run.
- **One environment only:** Windows 11, GX Works3 1.130.0.1, FX5U, GX Simulator3. Other GX Works3 versions,
  CPU families and real PLC hardware are untested. Linux is unsupported.
- **The real-PLC refusal is still not a host-level security boundary** even though the default host compiles
  out the C4-only ops and a listening host requires the launch-token hello: `online_open` / `download` /
  `upload` remain callable for the simulator path, and a local agent can launch or patch its own host
  ([Trust boundary](#trust-boundary)). Do not use on a workstation connected to a real PLC.
- **Test count is a snapshot:** **738 tests** local / 11 skipped (Python 3.13.7, 2026-12-27; the exact count is
  guarded by the `<!-- test-count: 738 -->` marker in this README, checked by `tools/check_docs.py`). CI runs the
  same suite on Windows and Ubuntu with Python 3.12 and 3.13; see the
  [offline-ci workflow](https://github.com/DeLaViaTH/ladderwright-gxworks3/actions/workflows/offline-ci.yml)
  for the run on the current commit. Historical counts in old docs (576–730) were written before later test
  additions. See [docs/STATUS.md](docs/STATUS.md) §11.
- **Independent verification is still missing:** all 8 evidence files are `self-review`; 0.3.1 adds a
  `commit_sha` provenance field (checked by `caps --check`) but does not make them independent or tamper-proof.
  A human TH/EN sign-off and an external reviewer are still open.
- **Real-PLC boundary is unchanged in 0.3.1:** `online_open` / `download` / `upload` stay callable for the
  simulator path, and the host cannot tell simulator from real PLC. See [Trust boundary](#trust-boundary);
  run only on an isolated test machine.
- **Python compatibility:** CI covers 3.12 and 3.13. The 3.12.3 `remote --sim` ordering failure reported in
  external review is worked around by CLI normalisation; if an older 3.12 patch exposes another argparse edge,
  report it.
- **No external human review or third-party trial is recorded yet.**

## Built with AI

- **Design, code, tests, docs, live-experiment scripts:** written by the DeepSeek Harness agent
  (`deepseek-flash`) over a long working session on the maintainer's machine.
- **Human role:** set the requirements and safety policy, chose what to attempt, supervised live GX Works3 /
  GX Simulator3 sessions, reviewed outputs, and owns the repository.
- **Live evidence is real but machine-specific:** GX Works3 1.130.0.1, FX5U, GX Simulator3 on Windows 11.
  Receipts in `docs/experiments/` were produced there; local Windows paths in them were redacted at
  publication (`C:\Users\user`) and the evidence hashes in `registry/evidence/` were recomputed on the redacted
  files. Nothing here was tested on other GX Works3 versions or on real PLC hardware.
- **Ideas vs code:** several open-source projects were studied for ideas only; no code was copied. See
  [docs/provenance.md](docs/provenance.md) for the source register and licenses (AGPL / proprietary / MIT
  sources were read, not vendored).

## Credits

Built on the GX Works3 Open Interface (`GXW3Call.dll`), the PLCopen XML format, and documented behavior of
GX Works3. Thanks to the authors of the open-source GX Works3 automation projects whose public work informed
this project's scope (recorded in [docs/provenance.md](docs/provenance.md)).

## License

[MIT](LICENSE) © 2026 DeLaViaTH and Ladderwright contributors (AI-assisted). Use on copies, at your own risk;
never let an unreviewed agent write to a production PLC.

---

## ภาษาไทย (สรุปสั้น)

**Ladderwright** คือชุดเครื่องมือควบคุม **GX Works3** (FX5U, GX Works3 1.130.0.1) จากภายนอก — สร้าง/เปิด/บันทึก
โปรเจกต์, rebuild/build, นำเข้า/ส่งออก PLCopen XML, เขียน ST/FB/FUN/ladder พร้อม validator, ควบคุม
GX Simulator3 และอ่าน/เขียน device (M, X, Y, D, W, …) ผ่าน CLI, Python API และ MCP server

ออกแบบมาให้เอเจนต์ใช้อย่างตรวจสอบได้: ทำงานบนสำเนา → preview → token → apply, backup, cold reopen, receipt,
ไม่ retry เองหลัง `outcome_unknown`, โหมด PLC จริงถูกปฏิเสธที่ชั้น control plane (`REAL_PLC_DISABLED` — เป็น
นโยบายของเครื่องมือ **ไม่ใช่ security boundary ของ host**; host ยังมีคำสั่ง online/transfer ดิบและพอร์ต local
ไม่ต้องยืนยันตัวตน — อย่าใช้บนเครื่องที่ต่อ PLC จริง), attach อ่านได้อย่างเดียว, และไม่ย้าย/ย่อ/จัดหน้าต่าง
GX Works3 หรือ GX Simulator3

- เริ่มใช้: clone → `python -m venv .venv` → `.\install.ps1` → `.\gx3ctl.ps1 <command>` (ดู [docs/COMMANDS.md](docs/COMMANDS.md))
- ทดสอบออฟไลน์: `python -W ignore -m unittest discover -s tests -t .` (ไม่ต้องมี GX Works3)
- สถานะจริง: [`registry/capabilities.json`](registry/capabilities.json) + `gxw3ctl caps --check` — **AI เป็นผู้สร้าง**
  (DeepSeek Harness) ภายใต้การกำกับและตัดสินใจของเจ้าของโปรเจกต์; ไม่มีส่วนเกี่ยวข้องกับ Mitsubishi Electric
- สิทธิ์การใช้งาน: [MIT](LICENSE)
- แพลตฟอร์ม: **Windows x64 เท่านั้น** (ทดสอบ Windows 11 + GX Works3 1.130.0.1 + FX5U + GX Simulator3); Linux
  ไม่รองรับการใช้งานจริง แต่ CI รันชุดทดสอบ offline บน `ubuntu-latest` เป็น skip-guard check (เทสต์ที่ต้องใช้
  Windows ถูก skip); หลักฐาน live เป็นรอบก่อนแก้บั๊กจากการรีวิว (fixes ตรวจด้วย offline tests) — ดู
  [docs/STATUS.md](docs/STATUS.md) §11–12
- การรีวิว/audit ทำโดย AI reviewer agent (คนละ agent ในเซสชันเดียวกัน) **ไม่ใช่การตรวจโดยมนุษย์ภายนอก**

รุ่นนี้เป็นงานวิจัย/วิศวกรรมต่อยอด ยังมีข้อจำกัดที่เปิดอยู่ตาม [docs/STATUS.md](docs/STATUS.md) และ
[docs/UNSUPPORTED.md](docs/UNSUPPORTED.md) — โปรดอ่านก่อนนำไปใช้จริง
