# Simulator contract (U-14, after E5)

Scope: **GX Works3 1.130.0.1 / OpenIF 35 / FX5U / GX Simulator3** on this
machine (hidden GX host, visible simulator window).  Evidence:
[experiments/E5.md](experiments/E5.md) and
[experiments/SIM-M0-LIVE.md](experiments/SIM-M0-LIVE.md).

## Default flow

1. Work on a **copy** (`gx.create` or a copied `.gx3`), compile/rebuild and save.
2. Open the copy in a hidden host (`GxWorks3().open(copy)`).
3. `sim_start(wait=60)` — **`StartSimulator` alone is enough; no `download` to
   the simulator is required** (E5: after `sim_start` + `plc_run`, `X0=1` drives
   `M0=1` through the program; identical to download-then-sim).
4. `plc_run()` / `plc_stop()` / `plc_reset()` — target-bound `BM_CLICK` on the
   GX Simulator3 window; the click verifies the window rect is unchanged around
   the click (no window layout API is called).
5. `write_devices(bits={"X0": 1}, ...)` — writes **bit names**, waits for the
   gate readback (`readback` check); `read_devices([...])` for the readback.
6. `plc_stop()` when finished, then `sim_stop()`.  No simulator window or
   GX/host process is left behind in the covered runs.

## Devices

- Bits: `X`, `Y`, `M`, `B`, `L`, `SM`; words: `D`, `W`, `R`, `SD`
  (`read_devices` / `write_devices`).  X/Y numbers are octal, B is hex.
- **Use the bit name (`X0`, `Y0`, `M10`); block forms such as `K4X0` are
  refused before the host** (`DEVICE_NOT_ALLOWED`, exit 2, no receipt).
- `write_devices` is allowed only on a simulator **owned by this invocation**;
  a foreign simulator is refused (`SIMULATOR_FOREIGN`), and a real PLC is
  refused by the control plane (`REAL_PLC_DISABLED`; control-plane policy only,
  not a host boundary — see README "Trust boundary").  A second `sim_start` on the owned simulator
  returns `already=true` with a committed receipt.

## State / diagnostics

Read the simulator state with `read_devices(["SD0", "SD203", "SM403", ...])`
(`GetPlcRunStatus` is unavailable on the FX5U simulator — `0x2C039001`).
U-14 helpers (t23): `Project.stimulate(bits=..., words=...)` is the gated
owned-simulator write with readback receipt, and `Project.plc_state()` maps
`SD203`/`SM403`/`SD0` to `{mode: run|stop|pause|unknown, run, stop, pause,
consistent, error}` — live smoke in the t16 scan re-verify run
`20261226T171420` (`data/SCAN-VERIFY-live-results.json`):

| Device | RUN | STOP | Note |
|---|---|---|---|
| `SD203` | `0` | `2` | CPU action state (`3` = PAUSE per FX5 manual) |
| `SM403` | `1` | `0` | RUN monitor (first scan after start may read 0) |
| `SD200` | `0` | `1` | CPU switch state |
| `SD201` | `16` after RUN click | `0` after STOP | LED state; reads `0` right after `sim_start` even though `SD203=0`/`SM403=1` |
| `SD0` | `0` | `0` | latest error code (0 = no error in E5) |

`SM400` stayed 1, `SM401`/`SM402`/`SM404` stayed 0 in E5.

## Observations from E5

- After `sim_start` without any download the CPU already reports RUN-like state
  (`SD203=0`, `SM403=1`), while `SD201=0`; the explicit RUN click changes
  `SD201` to `16`.  Recorded as-is, not claimed away.
- The program-driven device case (M0 driven by `OUT M0`): writing a device the
  program drives can legitimately fail readback (`READBACK_MISMATCH`); write a
  device the program does not drive or select a dedicated test address.
- `SD0=0` in both parts; no simulator window or GX/host process remained after
  `sim_stop`.

## Not covered

`FUNCALL` (function, not FB), other simulator CPUs, and multiple simultaneous
simulator windows.  The foreign simulation case is covered live by t53
(`20261226T225042`): an attached read-only host sees the running project as
foreign, `write_devices` is refused `SIMULATOR_FOREIGN` before the host and
`sim_start` is refused before the host (`READONLY_PROJECT`).  The owner second
`sim_start` takes the idempotent `already=true` path; the raw host second
`View.StartSimulator` returned **hr=1 rc=0x1015** on 1.130 (mapped and accepted
as `GX_ALREADY_SIMULATING` alongside the older 0x1026 alias).  See
[experiments/M1M2-CLOSURE.md](experiments/M1M2-CLOSURE.md).
