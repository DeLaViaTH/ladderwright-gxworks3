# P0d — `remote --sim` through the session daemon (G35 fix) and its live check

A follow-up to [P0c](P0c.md) (finding **G35**): the one-shot CLI
`gx3ctl remote <run|stop|reset> PROJECT --sim` opened a fresh `Project` that
could never own an already-running simulator (`Project._sim_owner` is set only
by `sim_start()` on the same instance), so it always refused
`SIMULATOR_NOT_RUNNING` / `SIMULATOR_FOREIGN`.

## What changed

- **`gxw3ctl/__main__.py` `_session_remote`**: when a live session daemon has an
  open session for the same canonical project, `remote --sim` routes the click
  through that session's `Project` (the daemon keeps the owning instance
  alive).  `run`/`reset` first ensure an owned simulator (`sim_start` when none
  is running; a foreign simulator still refuses `SIMULATOR_FOREIGN`); `stop`
  never starts a simulator.  The click itself still goes through
  `Project.plc_run/plc_stop/plc_reset` (C5 policy/ownership gate, audit,
  target-bound `BM_CLICK`, committed receipt).  With no daemon/session the
  direct path is unchanged (refuses an unowned simulator as before).
- **`gxw3ctl/session.py`**: the daemon `call` response now carries the
  top-level `receipt` path for simulator button methods (`plc_run`, `plc_stop`,
  `plc_reset`, `sim_start`, `sim_stop`); `request(..., full=True)` returns the
  whole response envelope so the CLI can point at the committed receipt.  The
  default `request()` return is unchanged.
- **`gxw3ctl/session.py` `start_daemon`**: the spawned daemon no longer inherits
  the wrapper's per-launch `GXW3HOST_PORT` / `GXW3HOST_TOKEN`.  The wrapper
  shuts its host down when a one-shot command exits; a daemon that reused that
  host would be left pointing at a dead host.  A daemon now always spawns its
  own host lazily on first open.
- New offline tests: `tests/test_remote_session_route.py` (5) — routed
  run/stop/reset receipts and bound clicks, `stop` never auto-starts, foreign
  simulator refused through the daemon, wrapper host env stripped.

## Result

**Offline (2026-12-26, Windows 11, Python 3.13.7):** `Ran 675 tests ... OK
(skipped=11 locally)` — 670 before + 5 new
(`tests/test_remote_session_route.py`).

**Live (GX Works3 1.130.0.1 / FX5U / GX Simulator3, hidden host owned by the
daemon), stamp `20261226T211126`**, sample copy
`tests/work/live_p0d_remote/20261226T211126/project.gx3`
(sha `3b6698f5…b262`; script `tools/live_p0d_remote.py`, run through
`gx3ctl.ps1` with `GX3CTL_ENTRY`):

- The script **poisoned `GXW3HOST_PORT=1` / `GXW3HOST_TOKEN=poison`** before
  `start_daemon`; the daemon (pid 5184, port 13466) still opened the session
  `s-724c69343244` and its own host worked — the strip is effective live.
- `is_simulating` (through the session) was `false` before the run.
- **`remote run COPY --sim --run-dir …`** → exit 0, `ok: true`, `via: session`,
  `session_id s-724c69343244`, `sim_started: true`, `outcome: committed`;
  RUN button hwnd 8719580 of bound simulator window 17368000 (pid 4160); receipt
  steps `preflight`, `gui_run`, checks `preflight_ok` + `gui_action` true,
  `gui_actions[{action: run, window: 17368000, button: 8719580, pid: 4160}]`;
  `plc_state` after run `{sd203: 0, sm403: 1, sd0: 0, mode: "run",
  consistent: true}`.
- **`remote stop COPY --sim --run-dir …`** → exit 0, `ok: true`, `via: session`,
  `outcome: committed`; STOP hwnd 15404752 of the same bound window/pid; receipt
  steps `preflight`, `gui_stop`; `plc_state` after stop `{sd203: 2, sm403: 0,
  sd0: 0, mode: "stop", consistent: true}`.
- **`remote reset COPY --sim --run-dir …`** → exit 0, `ok: true`, `via: session`,
  `outcome: committed`; RESET hwnd 12980106 of the same bound window/pid; receipt
  steps `preflight`, `gui_reset`, `gui_actions[{action: reset, …}]`.
  **New observation (G36):** the immediate `plc_state` read after RESET through
  the same session failed with `GxError: read_devices failed: rc=0x01808201
  hr=0x00000001`; the daemon surfaced `OUTCOME_UNKNOWN` for that read and marked
  the session `unknown`.  The subsequent `sim_stop` call succeeded (session back
  to a settled state), then `close` closed the session.  The RESET click itself
  committed; what the simulator's online state is after RESET (and whether a
  reconnect/online_open is needed before reads) was **not investigated** and is
  recorded as open G36.
- Cleanup: `sim_stop` through the session, `close` → `[s-724c69343244]`,
  `stop` → daemon stopped, `daemon_after: null`, `locks_after: []`; copy and
  sample sha unchanged (`copy_untouched: true`, `sample_untouched: true`); no
  `Gxw3Host` / `GXW3` process left (checked after the run).

Raw data: [data/P0D-remote-results.json](data/P0D-remote-results.json).
Receipts: [receipts/P0D-remote-run.json](receipts/P0D-remote-run.json),
[receipts/P0D-remote-stop.json](receipts/P0D-remote-stop.json),
[receipts/P0D-remote-reset.json](receipts/P0D-remote-reset.json),
[receipts/P0D-sim-stop.json](receipts/P0D-sim-stop.json).

## Conclusion

G35 is fixed for the supported workflow: a live session-daemon session owns the
simulator and `remote --sim` routes RUN/STOP/RESET clicks through it, returning
the committed receipt with `gui_actions`.  `run`/`reset` auto-start an owned
simulator; `stop` needs one already owned.  A foreign simulator is still refused
before any click, and a one-shot CLI invocation without a daemon session keeps
the old refusal (no owner exists in that process).  The daemon no longer
inherits the wrapper's per-launch host port/token.

## Confidence

- Routed run/stop (`via: session`, receipt + `gui_actions`, `plc_state`
  run→stop): **direct live receipts + raw results** on FX5U / GX Works3
  1.130.0.1, daemon-owned hidden host.
- Auto-start of the owned simulator for `run` (`sim_started: true`): direct
  live observation; `stop` refusing to start one and the foreign refusal are
  **offline tests only** (`tests/test_remote_session_route.py`).
- `start_daemon` env strip: live **indirectly** (poisoned env + successful
  daemon-owned open) and offline (mock Popen captures the child env).
- RESET: the click and receipt are live; the post-RESET read failure
  (`0x01808201`) is a new observation (G36) and is not claimed as working.
- Direct one-shot path without a daemon, and the daemon lock/whitelist/host-
  death/socket-timeout paths, remain covered by offline tests only.

## Decision

- Keep the routing design; do not remove the direct refusal (it protects an
  unowned simulator) and do not promote any capability from this run (the
  session/routing change is not a new registry capability).
- Record G35 as **resolved** in STATUS/UNSUPPORTED and update
  COMMANDS/RECIPES/MIGRATION/README/SKILL with the daemon workflow (plus the
  no-daemon refusal caveat and the README example that now needs `session open`).
- Record **G36** (post-RESET read fails `rc=0x01808201` until the session is
  settled) as an open observation in STATUS; investigate separately.
