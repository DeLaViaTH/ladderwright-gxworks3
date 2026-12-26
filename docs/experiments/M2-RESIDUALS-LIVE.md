# M2 residuals — host-only kill, orphan host re-attach, CLI modes, 56-capability sweep

| | |
|---|---|
| Date | 2026-12-26 (Asia/Bangkok) |
| Engine | GX Works3 1.130.0.1, OpenIF 35, FX5U; GX Simulator3 where stated |
| Scope | The four remaining "can do on this machine" M2/U-12b items: host-only kill timing, orphan host re-attach, close-in-finally / CLI with-and-without daemon, and the live sweep breadth (all 56 registry capabilities) |
| Scripts | `tools/live_host_orphan.py`, `tools/live_cli_modes.py`, `tools/live_capability_sweep.py`; probes `tools/probe_sweep_failures.py`, `tools/probe_visible_ops.py`, `tools/probe_delete_object.py` |
| Raw data | [data/HOST-ORPHAN-live-results.json](data/HOST-ORPHAN-live-results.json), [data/CLI-MODES-live-results.json](data/CLI-MODES-live-results.json), [data/CAPABILITY-SWEEP-live-results.json](data/CAPABILITY-SWEEP-live-results.json) |
| Registry | unchanged **8 verified / 26 partial / 20 unverified / 2 blocked** (no promotion; no registry edit) |
| Host pin | rebuilt host `Gxw3Host.exe` sha256 `42b5aa2ec23a6427d400f810dbce659e04066e13d312296ccd2dab7a3339ee7f` (`registry/host.json`, protocol 1) |

All runs used copies under `tests/work/...`; the vendor sample stayed
byte-identical (`3b6698f5…b262`); no original project and no real PLC were
touched.

## Product changes (each found by a live run or needed for one)

1. **Host transport reads with `select` in short slices and polls host-process
   liveness** (`gxw3ctl/host.py`).  A host-only kill (the GX child still holds
   the inherited socket) used to wait for the per-call timeout; the daemon now
   sees the dead host process in **0.078 s** (live A below) and answers
   `OUTCOME_UNKNOWN` exit 1.  A real timeout (live process, no reply) still maps
   to `HOST_TIMEOUT` exit 124.
2. **Reconnectable host mode** (`--reaccept`): the daemon starts its host with
   `--listen PORTFILE --token TOKEN --reaccept`; the host keeps listening after
   a client disconnects and requires the hello token on every new connection.
   A client that disconnects abruptly (killed daemon) can raise
   `IOException`/reset instead of EOF — the reaccept loop now drops that client
   and waits for the next one instead of exiting (first live attempt
   `20261226T234046` found this: the orphan host died on the reset and the new
   daemon got `WinError 10054` during hello).  `gx3ctl.ps1`'s one-client
   wrapper mode is unchanged.
3. **Daemon adoption of the orphan host + sessions** (`gxw3ctl/session.py`):
   `daemon.json` records `host_endpoint {pid, port, token}` and per-session
   `host_project_id` (the host's open-project handle id); on restart the new
   daemon connects to the still-listening host, rebuilds the `Project` handles,
   re-acquires writer locks (stale locks were cleaned first) and adopts the
   sessions.  A session that had in-flight calls is adopted as `unknown` with
   the old calls kept in `reattached_inflight`; an idle session comes back
   `open`.  If the host pid is dead / endpoint missing / lock is held by a
   foreign process, the orphan is reported only and the listening host is shut
   down/terminated by recorded PID.  `recovered.stale_daemon` strips both the
   daemon and host tokens.
4. **`Project.verify` default report path**: GX 1.130 `SimpleVerifyProject`
   returns `0x1001` for an empty report path (probe `20261226T233505`: empty
   failed for both other/self, a temp file path succeeded with
   `{"identical": true}`).  The API now uses a temporary report file when
   `report_dir` is empty; an explicit path is passed through.
5. **Error catalog**: `0x1901`/`0x1902` map to `GX_APP_ERROR`/`GX_EXPORT_WARNING`
   with the real GX message (`error_message`: "A MELSOFT application error has
   occurred. Please restart."), no longer `UNKNOWN_GX_CODE`.
6. **Live unsupported findings** (kept non-verified): see "Unsupported on
   1.130/FX5U" below; the sweep records them as negative evidence.

## Live runs

| Run | Stamp | Result |
|---|---|---|
| **Host-only kill + orphan re-attach** | `20261226T234203` | **40/40 checks.** A: daemon 25432, host 16416, GX child; kill ONLY host → next `info` (timeout 20 s) returned **`OUTCOME_UNKNOWN` exit 1 in 0.078 s** (`HostError: host process exited during plc_type`), row `unknown`, ping `host_pid` null, GX child (alive right after the host kill) reaped, lock kept, file unchanged, close released the lock. B: daemon 28500, host 28212, session `s-365b639e17b1`, lock; kill daemon → host stayed alive, lock kept; new daemon 5912 **re-attached the same host 28212**, session `s-365b639e17b1` state `open`, `host_project_id` restored (`102c…0001`), `call info` ok on the still-open project, close released lock, stop reaped host + GX child 11280, `daemon_after=null`, copy unchanged. `stale_daemon`/`host_endpoint` tokens stripped. |
| **CLI direct / daemon modes** | `20261226T234228` | **50/50 checks.** Phase 1 (no daemon, wrapper host env stripped): `info`, `verify`, `read-ladder ProgPou` exit 0; `read-ladder NoSuchPou` exits 2 `INVALID_INPUT` (error after open, project/host closed in finally); after each command no new GXW3/Gxw3Host process, no lock, no daemon. Phase 2 (daemon via CLI): `session start` → `session open` (session `s-30e8e20dc010`, host 26300, lock held) → `session list`/`status`; direct `info`/`read-ladder` on another copy still work, direct failing command still leaves the daemon session intact; `info` on the daemon-locked copy refused `PROJECT_LOCKED_BY_USER` exit 2; `session close --project` releases the lock; `session stop` stops daemon 25112 and reaps host + GX child 22056; no leftover process/lock; copies unchanged. |
| **Live capability sweep** | `20261226T234536` | **56/56 capabilities covered, 52 passed, 4 unsupported** (below), cleanup ok (own host pid gone, GX children gone, no locks, no daemon, source + registry sha unchanged), verdict ok, elapsed 529.6 s, seed `20261226` (shuffled scenario order recorded). Every scenario used fresh copies; mutating scenarios ran preview→token→apply or the verified pipeline; C4/SLMP caps pass via policy refusal. Nothing promoted. |
| Failed attempt (not evidence) | `20261226T232659` | first sweep: 27/56 because driver bugs (verify called with empty report path; add-POU replay can't reach the token check because the POU already exists; `plc_files` after export; `session.request` not `full=True`; comments readback) and the new live findings. Fixed and rerun as `20261226T234536`. |

Probes (not evidence, raw under `tests/work/probe_*`):

- `probe_sweep_failures 20261226T233505`: verify requires a non-empty report
  path (`other_empty_report`/`self_empty_report` → 0x1001; with a file/dir
  report → `identical=true`). `comments` (`GetLabelDeviceComment`) failed with
  every tested shape: empty context → 0x1001; POU context/object types →
  0x5202 or 0x1001; `error_message(0x1001/0x1901/0x1902)` all return "A
  MELSOFT application error has occurred. Please restart.". `rename_object`
  object_type 0 and 2–7 → 0x1001; **type 1 → rc 0 but then `export_xml` rc
  0x1901** even after `save` (hidden mode). `delete_object` on an imported ST
  FB: type 1/8 → 0x1902, others 0x1001; POU stayed present.
- `probe_visible_ops 20261226T233856`: same rename failure on a **visible
  (ui=0)** project (rc 0 then export 0x1901; save did not help); deleting the
  renamed object then returned rc 0 but the POU tree was gone/corrupt. `global
  labels = ["Global"]`; comments op variants still failed. Simulator:
  `monitor_all`/`monitor_pou` returned **rc 0x1a03** for actions 0/1/2, both
  before and after `online_open`, and after a RUN click (is_online true,
  simulation true); monitor_read/read_typed work.

## Sweep scenario → capability map (52 passed)

`host` (host.openif, catalog); `read` (project.open, project.info, export.xml,
export.object_xml, project.verify, hardware.read, validators.offline,
xmldiff.offline, device_comments.model, validator.rules_v2, ladder.rung_model,
caps.registry_check, gx3.fingerprint, gx3.reader, project.close);
`attach` (project.attach via visible ui=0 project + second host);
`policy` (transfer.real_plc, online.set_run_status, slmp.real refused
REAL_PLC_DISABLED; safety.policy refusals GUI_FALLBACK_REQUIRED /
ATTACH_NOT_ALLOWED / POLICY_REFUSED / READONLY_PROJECT);
`author` (preview.backup.statehash, token.binding, st.authoring, import.xml,
build.rebuild, project.save, receipts.audit — preview→token→apply of an ST FB,
token consumed+APPLIED, backup + state_hash bound);
`rebuild`, `save`, `save_as`, `publish` (transaction.publish of the committed
run over a target copy with consent), `ladder` (write_ladder + readback),
`two_stage` (two_stage_fb, ladder.fb_call), `model` (apply_model), `comments`
(device_comments.write D100 add + SM0 remove readback via export),
`plcformat` (export_plc_format wrote SYSTEM/CPU/UNIT/FILE PRM set; import of the
fixture `$MELPRJ$` committed), `sim` (sim.lifecycle, sim.buttons,
sim.run_stop_reset, device.read, device.write, monitor.read_typed,
transfer.download_files, transfer.download_sim, transfer.upload_sim,
online.status), `session` (session.daemon: start/open/call/close/stop with the
new reconnectable host), `mcp` (mcp.server: JSON-RPC initialize + tools/list
24 tools), `evidence` (evidence.sweep offline subprocess seed 20261226, 12
probes, ok).

## Unsupported on 1.130/FX5U (negative live evidence, NOT promoted)

| Capability | Observed |
|---|---|
| `object.rename` | `RenameObject` object_type 1 returns rc 0 then every `ExportProjectXml` in the same session returns `0x1901` (MELSOFT application error) for hidden and visible modes; save/reopen did not restore export; pipeline ends `OUTCOME_UNKNOWN` before save (file unchanged). |
| `object.delete` | `DeleteProjectViewObject` on an imported ST FB: types 1/8 → `0x1902`, others `0x1001`; POU stayed. |
| `object.comments_read` | `GetLabelDeviceComment` (host `comments`) fails with the tested argument shapes (`0x1001`/`0x5202`); device-comment reads work via export/model (`device_comments.model` passed). |
| `monitor.all_pou` | `MonitorAll`/`MonitorPOU` rc `0x1a03` for actions 0/1/2, online simulated and after RUN; `monitor_read`/`read_typed` work. |

Registry statuses for these four stay `unverified`; they are listed in
[UNSUPPORTED.md](../UNSUPPORTED.md).  No capability was promoted.

## Limits

- One machine/build: GX Works3 1.130.0.1, FX5U, GX Simulator3; one seed; one
  scenario pass (the 12-probe offline and 13-probe read-only sweeps keep the
  same-order/leak contract).
- The sweep exercises every registry capability but several capabilities share
  one scenario; a passing scenario is live run evidence, not a full per-cap
  L4 evidence file/review.  No promotion.
- Orphan re-attach needs the previous daemon to have run with the new
  reconnectable host mode and a readable `daemon.json` (host endpoint +
  `host_project_id`).  A connect-mode/older host or a dead host pid is reported
  only; the listening endpoint is cleaned up.  Host token is stored in the
  same-user `daemon.json` (accident guard, not a security boundary).
- A session that was mid-call when the daemon died is adopted as `unknown`,
  never replayed; its GX state must be re-read before mutating.
- The CLI live test used an isolated `GX3_STATE_DIR` under the work dir; the
  wrapper-started host env was stripped so each direct command owned and closed
  its own host.
- `object.rename`/`object.delete`/`object.comments_read`/`monitor.all_pou` are
  documented as not usable on this build; other builds/CPUs are not covered.

## Decision

- Close **U-12b live sweep breadth** (all 56 capabilities covered live; 52
  passed; 4 documented unsupported), **host-only kill timing**, **orphan host
  re-attach** and **CLI with/without daemon live** in STATUS/VERIFY/UNSUPPORTED.
- Close the **G25 condition** (mutating MCP tools were enabled while U-12b was
  partial): the live capability sweep now covers every registry capability and
  the mutating MCP apply route was live-proven in t53 (G24).
- Keep M2 marked **partial** only for **G26** (human TH/EN sign-off +
  independent evidence review); M3/G27 stays frontier; U-20 stays blocked.
- Do not promote any capability (registry unchanged); record the four
  unsupported operations honestly.
