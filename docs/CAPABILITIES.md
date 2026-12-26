# CAPABILITIES — capability registry snapshot

Generated from `registry/capabilities.json` by `tools/gen_capabilities.py` — **do not edit by hand**; re-run the generator after a registry change and `tools/check_docs.py` will fail if the file drifts from the registry.  Counts and rows below are a snapshot as of 2026-12-26.

`verified` means a receipt exists under `registry/evidence/` and passes `gxw3ctl caps --check`; it is team-reviewed evidence under the same Windows account, not tamper-proof authorization (see [STATUS.md](STATUS.md) and [PITFALLS.md](PITFALLS.md)).

## Summary (from the registry)

| Status | Count | Meaning |
|---|---|---|
| verified | 8 | receipt + evidence file under `registry/evidence/`, checked by `caps --check` |
| partial | 26 | implemented and/or exercised, not promoted (no complete receipt/review, or a sub-path is untested) |
| unverified | 20 | implemented or seeded, not exercised live on this machine |
| blocked | 2 | policy-hard-off or waiting on a bench/experiment that is not done |
| planned | 0 | stub/seed only |

- **Total capabilities:** 56
- **By kind:** operation 42, probe 14, negative 0, scenario 0
- **By level:** L1 30, L2 17, L3 2, L4 7

## Capabilities

Rows are in registry order.  The last column is the evidence receipt recorded in the registry (`—` when none); every `verified` row also has its evidence file at `registry/evidence/<id>.json`.

| ID | Family | Status | Kind | Level | Summary | Evidence / receipt |
|---|---|---|---|---|---|---|
| `host.openif` | host | partial | operation | L1 | OpenIF x86 COM host + JSON loopback (OpenIF 35) | — |
| `project.open` | project | partial | operation | L2 | OpenProject (default ui=2 hidden; ui=0 visible E0d) / CreateNewProject | — |
| `project.attach` | project | partial | operation | L2 | AttachProject (read-only inspection) | — |
| `project.close` | project | partial | operation | L1 | CloseProject | — |
| `catalog` | host | partial | operation | L1 | catalog / find_cpu / languages | — |
| `project.info` | read | partial | operation | L2 | plc_type / flags / pous / global_labels / sdts | — |
| `export.xml` | read | verified | operation | L2 | export_xml whole project | `docs/experiments/receipts/E1-apply-noprm-20261226T152252.json` |
| `export.object_xml` | read | unverified | operation | L1 | export_object_xml | — |
| `import.xml` | authoring | verified | operation | L4 | import_xml (bodyMLD/ST payload) | `docs/experiments/receipts/E1-apply-noprm-20261226T152252.json` |
| `build.rebuild` | authoring | partial | operation | L3 | build / rebuild | — |
| `project.save` | project | verified | operation | L4 | SaveProject | `docs/experiments/receipts/E0-save-20261226T080011Z-a332bc.json` |
| `project.save_as` | project | unverified | operation | L2 | SaveAsProject | — |
| `object.comments_read` | read | unverified | operation | L1 | GetLabelDeviceComment (comments read) | — |
| `object.rename` | object | unverified | operation | L2 | rename_object (C2, explicit consent) | — |
| `object.delete` | object | unverified | operation | L2 | delete_object (C2, explicit consent) | — |
| `object.change_plc_type` | object | unverified | operation | L2 | change_plc_type (C2, explicit consent) | — |
| `project.verify` | read | unverified | operation | L1 | verify project against another file | — |
| `st.authoring` | st | partial | operation | L3 | add_st / write_st / read_st | — |
| `ladder.authoring` | ladder | verified | operation | L4 | read/write/add_ladder (bodyMLD) | `docs/experiments/receipts/E4a-write-ladder-20261226T152252.json` |
| `ladder.fb_call` | ladder | verified | operation | L4 | FBCALL/FUNCALL in an imported ladder list | `docs/experiments/receipts/E2-call-prm-20261226T153824.json` |
| `model.apply` | authoring | partial | operation | L2 | apply_model (SDT + global labels + POUs) | — |
| `device.read` | devices | partial | operation | L2 | read devices (bit via K4 group) | — |
| `device.write` | devices | partial | operation | L2 | write devices (owned simulator only) | — |
| `monitor.read_typed` | read | unverified | operation | L1 | read_typed / monitor_read (:32/:64) | — |
| `monitor.all_pou` | read | unverified | operation | L1 | monitor_all / monitor_pou | — |
| `sim.lifecycle` | sim | partial | operation | L2 | sim_start / sim_stop / is_simulating | — |
| `sim.buttons` | sim | partial | operation | L1 | read GX Simulator3 button state | — |
| `sim.run_stop_reset` | sim | partial | operation | L2 | RUN/STOP/RESET via GX Simulator3 window (C5) | — |
| `transfer.download_sim` | transfer | partial | operation | L2 | download to owned simulator | — |
| `transfer.upload_sim` | transfer | partial | operation | L2 | upload from owned simulator | — |
| `transfer.real_plc` | transfer | blocked | operation | L1 | real PLC download/upload/SLMP/run | — |
| `transfer.download_files` | transfer | partial | operation | L1 | download_files / plc_files list | — |
| `hardware.read` | read | partial | operation | L2 | hardware configuration (FXV) | — |
| `plc_format.export` | transfer | partial | operation | L2 | export_plc_format ($MELPRJ$) | — |
| `plc_format.import` | transfer | unverified | operation | L1 | import_plc_format (C2, explicit consent) | — |
| `online.status` | read | unverified | operation | L1 | online_open/close, logon, plc_mode/run_status | — |
| `online.set_run_status` | read | unverified | operation | L1 | set_run_status / set_status_mode | — |
| `slmp.real` | transfer | blocked | operation | L1 | SLMP 3E/4E client (real PLC) | — |
| `validators.offline` | analysis | partial | probe | L1 | offline validators v2 | — |
| `xmldiff.offline` | analysis | partial | probe | L1 | xmldiff v2 + canonical content hash | — |
| `safety.policy` | offline | unverified | probe | L1 | safety policy (C0-C5, C4 hard-off, layout guard) | — |
| `preview.backup.statehash` | offline | unverified | probe | L1 | preview record + backup + state_hash | — |
| `receipts.audit` | offline | unverified | probe | L1 | receipt schema + immutable runs + audit JSONL | — |
| `caps.registry_check` | offline | unverified | probe | L1 | registry + caps --check | — |
| `gx3.fingerprint` | offline | unverified | probe | L1 | offline .gx3 fingerprint (ZIP/Config/Progress/STDB) | — |
| `device_comments.write` | comments | verified | operation | L4 | device comment list write (full-list merge) | `docs/experiments/receipts/E4a-comments-20261226T152252.json` |
| `device_comments.model` | comments | partial | probe | L1 | device comments read/merge/diff model | — |
| `validator.rules_v2` | analysis | unverified | probe | L1 | validator rule registry + severity gating | — |
| `ladder.rung_model` | ladder | unverified | probe | L1 | ladder rung model + comment placement | — |
| `transaction.publish` | project | verified | operation | L4 | transaction + publish (C2 explicit) | `docs/experiments/receipts/M1-publish-20261226T152544.json` |
| `token.binding` | offline | unverified | probe | L1 | preview token binding (replay/expired/kind/target) | — |
| `gx3.reader` | read | partial | probe | L1 | offline .gx3 full reader (read-only) | — |
| `session.daemon` | session | partial | probe | L1 | session daemon + queue + lock | — |
| `mcp.server` | session | partial | operation | L1 | stateless MCP server (read-only first) | — |
| `evidence.sweep` | offline | partial | probe | L1 | evidence sweep + selftest | — |
| `two_stage_fb` | authoring | verified | operation | L4 | two-stage FB/FUN import + PRM-first | `docs/experiments/receipts/E2b-call-20261226T155835.json` |

## Regenerate / check

```powershell
& '.venv\Scripts\python.exe' tools\gen_capabilities.py --check
& '.venv\Scripts\python.exe' tools\gen_capabilities.py
& '.venv\Scripts\python.exe' tools\check_docs.py
```

The machine-readable source is `registry/capabilities.json`; `gxw3ctl caps --json` prints the same rows, and `gxw3ctl caps --check` validates the registry and its evidence files.
