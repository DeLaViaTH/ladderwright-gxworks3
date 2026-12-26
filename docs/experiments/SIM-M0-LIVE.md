# Simulator live acceptance (M0-live #4) — not E5

| | |
|---|---|
| Date | 2026-12-26 15:28 (Asia/Bangkok; run stamp `20261226T152858`) |
| Engine | GX Works3 1.130.0.1, OpenIF 35, FX5U, GX Simulator3, hidden GX host + visible simulator window |
| Script | `tools/live_sim_acceptance.py` (run via `gx3ctl.ps1` with `GX3CTL_ENTRY`) |
| Raw data | [data/SIM-live-results.json](data/SIM-live-results.json) |
| Receipts | [receipts/SIM-*-20261226T152858.json](receipts/) (7 receipts, all validate) |
| Work copy | `tests/work/live_sim/20261226T152858/sim.gx3` — copy of the E4a work copy (compiled); source sample untouched |

This covers the M0-live #4 *simulator* flow (start/stop, device write + readback,
target-bound RUN/STOP/RESET clicks, download with STOP click).  It is **not** E5
(the E5 contract: SD203/SM403/SD0, X-bit names vs K4X0, Y readback, download vs
start compare — still not run).

## Steps

1. Copy a compiled project; open hidden; `sim_start(wait=60)`.
2. List the GX Simulator3 window/buttons (visible, enabled).
3. Read `M10, D100, SD0, SD203, SM403`; `write_devices(bits={"M10": 1},
   words={"D100": 1234})`; read back.
4. `plc_stop()`, `plc_run()`, `plc_reset()` (target-bound `BM_CLICK`, each
   verifies the window rect immediately around the click).
5. `download(stop_sim=True, reset_after=False, run_after=False)` — the default
   STOP click must be recorded as `gui_action`.
6. `sim_stop()`; list windows again; compare the project copy sha.

## Result

| Step | Result |
|---|---|
| `sim_start` | `ok=true`, `simulating=true`, receipt `SIM-sim_start-…json` |
| Window/buttons | one `GX Simulator3` window (pid 9620, title matched); STOP/RUN/RESET all enabled and visible |
| Read before | `M10=0, D100=0, SD0=0, SD203=0, SM403=1` |
| `write_devices` | `outcome=committed`; readback `{"M10": 1, "D100": 1234}`; read after `[1, 1234]`; checks `preflight_ok`, `readback` true |
| `plc_stop` | clicked hwnd 5902028; `gui_actions=[{action:stop, pid:9620, title:GX Simulator3}]`; checks true |
| `plc_run` | clicked hwnd 7277084; `gui_actions=[{action:run, …}]`; checks true |
| `plc_reset` | clicked hwnd 7276884; `gui_actions=[{action:reset, …}]`; checks true |
| `download` (stop_sim default) | `outcome=committed`; `gui_action_stop` true; `download_rc` true; receipt records the STOP click with pid 9620 |
| `sim_stop` | `ok=true`; receipt `SIM-sim_stop-…json`; windows after = none (no leftover GXW3/host process at end) |
| Work copy sha | unchanged by the simulator flow (sim state, not project bytes) |
| Window rect | [1147,1181,1417,1440] when first recorded → [1149,1176,1419,1435] after the action sequence.  Each click asserts the rect is identical before and after **that click** (all passed) and the tool calls no window-layout API (static guard test).  The few-pixel difference appeared between recorded steps and was not isolated to a specific action — reported here rather than claimed away. |

Note (t45, 2026-12-26): the re-measurement runs `20261226T175332` /
`20261226T175434` recorded **0** rect changes and 0 flag changes over 26
boundary snapshots each (creation sampler 68 samples, 0 changes; layout-changer
API hits 0); GX Works3 rect `[289,65,2209,1124]` and GX Simulator3
`[1149,1176,1419,1435]` were constant.  The few-pixel shift in this earlier run
was not reproduced; see [VERIFY](../VERIFY.md) and `data/SIM-RECT-live-results.json`.

## A real observation: writing a program-driven device

The first attempt wrote `M0=1`.  The E4a test program is `LD X0; OUT M0; …` with
`X0=0`, so in RUN the scan overwrote `M0` back to 0 while `D100=1234` stayed —
the gate returned `READBACK_MISMATCH` (exit 3, receipt recorded `want {M0:1,
D100:1234}` vs `got {M0:0, D100:1234}`).  That is the gate working as designed:
device writes must be verified, and a RUN program may legitimately drive a
device.  The successful rerun writes `M10` (not driven by the program).

## Conclusion

On this machine the upgraded tool can start/stop GX Simulator3 through the
hidden host, write and read back devices on an owned simulator, click the
target-bound RUN/STOP/RESET buttons, and download with the STOP click recorded
in the receipt, leaving no simulator window or GX/host process behind and not
touching the project file.  The layout guard held for every click; the simulator
window's own few-pixel movement between steps was observed and is reported as
unexplained rather than denied.

## Confidence

High for the listed steps (each has a receipt and the result JSON).  Not
covered: E5 contract details (SD203/SM403/SD0 semantics, X bit naming vs K4X0,
Y readback timing, download-then-start comparison), multiple simultaneous
simulator windows, a foreign simulator, and `stop_sim=False` live (offline test
only).  `sim_start`/`write_devices` etc. capabilities stay `partial` in the
registry because no L4 cold-reopen evidence applies to simulator operations.

## Decision

- The simulator was not broken by the upgrade; the safety policy (owner binding
  + target-bound clicks + readback verification) behaves as designed.
- E5 remains open and is listed as a gap in [../STATUS.md](../STATUS.md).
- Documented in [../PITFALLS.md](../PITFALLS.md) §13 (RUN program can overwrite a
  written device → READBACK_MISMATCH is correct).
