"""Generate the initial capability registry seed (registry/capabilities.json).

All entries are partial / unverified / blocked / planned: there is no native
receipt yet, so nothing may claim verified (proposal §2.6/§5 U-12a).  Evidence
is captured later with ``gxw3ctl evidence``; review promotes a capability.
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gxw3ctl import registry  # noqa: E402
from gxw3ctl.errors import PROTOCOL  # noqa: E402

ENGINE = "1.130.0.1"
CPU = "FX5U"


def cap(cap_id, family, title, status, level="L2", kind="operation", *,
        target="project_file", sim=False, real=False, params=None, checks=None,
        notes="", write=None):
    row = {
        "id": cap_id,
        "family": family,
        "kind": kind,
        "title": title,
        "params": params or {},
        "checks": checks or [{"name": "operation_ok", "want": True}],
        "level": level,
        "status": status,
        "conditions": {"target": target, "sim": sim, "real": real,
                       "engine": ENGINE, "cpu": CPU},
        "evidence": {"boundary": "none", "engine": ENGINE, "cpu": CPU,
                     "target": target, "date": None, "receipt": None},
        "notes": notes,
    }
    if write is not None:
        row["write"] = write
    return row


def build():
    rows = [
        # --- host / read ------------------------------------------------------
        cap("host.openif", "host", "OpenIF x86 COM host + JSON loopback (OpenIF 35)",
            "partial", "L1", target="host", checks=[
                {"name": "openif_version", "want": 35}, {"name": "bits", "want": 32}],
            notes="README live table; no formal receipt yet"),
        cap("project.open", "project",
            "OpenProject (default ui=2 hidden; ui=0 visible E0d) / CreateNewProject",
            "partial", "L2", params={"path": "str", "readonly": "bool"},
            checks=[{"name": "open_rc", "want": 0}, {"name": "flags", "want": "compiled"}],
            notes="README live table; E0 baseline (hidden ui=2) and E0d visible-GUI coexistence "
                  "(visible ui=0 project A + hidden ui=2 copy B) live 20261226T214941; "
                  "decisions registry/decisions.json; still partial (no L4 evidence file)"),
        cap("project.attach", "project", "AttachProject (read-only inspection)",
            "partial", "L2", params={"path": "str"},
            checks=[{"name": "attach_rc", "want": 0}, {"name": "attached_readonly", "want": True}],
            notes="Read-only; mutating attach is refused (ATTACH_NOT_ALLOWED)"),
        cap("project.close", "project", "CloseProject", "partial", "L1",
            checks=[{"name": "close_rc", "want": 0}]),
        cap("catalog", "host", "catalog / find_cpu / languages", "partial", "L1",
            target="host", checks=[{"name": "catalog_rc", "want": 0}]),
        cap("project.info", "read", "plc_type / flags / pous / global_labels / sdts",
            "partial", "L2", checks=[{"name": "plc_type", "want": CPU}]),
        cap("export.xml", "read", "export_xml whole project", "partial", "L2",
            params={"path": "str"}, checks=[{"name": "export_errors", "want": 0}]),
        cap("export.object_xml", "read", "export_object_xml", "unverified", "L1",
            params={"path": "str", "name": "str"}, checks=[{"name": "export_errors", "want": 0}]),
        cap("import.xml", "authoring", "import_xml (bodyMLD/ST payload)", "partial", "L3",
            params={"path": "str", "flags": "int", "mode": "int"}, write=True,
            checks=[{"name": "import_errors", "want": 0}, {"name": "rebuild_errors", "want": 0}]),
        cap("build.rebuild", "authoring", "build / rebuild", "partial", "L3", write=True,
            checks=[{"name": "errors", "want": 0}]),
        cap("project.save", "project", "SaveProject", "partial", "L3", write=True,
            checks=[{"name": "save_rc", "want": 0}, {"name": "file_sha256", "want": "changed"}]),
        cap("project.save_as", "project", "SaveAsProject", "unverified", "L2", write=True,
            params={"path": "str", "title": "str"}, checks=[{"name": "save_as_rc", "want": 0}]),
        cap("object.comments_read", "read", "GetLabelDeviceComment (comments read)",
            "unverified", "L1", params={"devices": "list"}, checks=[
                {"name": "comments_list", "want": "non_empty"}]),
        cap("object.rename", "object", "rename_object (C2, explicit consent)",
            "unverified", "L2", write=True, params={"name": "str", "new_name": "str"},
            checks=[{"name": "rename_rc", "want": 0}, {"name": "diff", "want": "changed"}]),
        cap("object.delete", "object", "delete_object (C2, explicit consent)",
            "unverified", "L2", write=True, params={"name": "str"},
            checks=[{"name": "delete_rc", "want": 0}, {"name": "diff", "want": "changed"}]),
        cap("object.change_plc_type", "object", "change_plc_type (C2, explicit consent)",
            "unverified", "L2", write=True, params={"cpu": "str"},
            checks=[{"name": "change_rc", "want": 0}]),
        cap("project.verify", "read", "verify project against another file",
            "unverified", "L1", params={"other_path": "str"}, checks=[{"name": "verify_rc", "want": 0}]),
        # --- authoring --------------------------------------------------------
        cap("st.authoring", "st", "add_st / write_st / read_st", "partial", "L3", write=True,
            params={"pou": "str", "code": "str"},
            checks=[{"name": "import_errors", "want": 0}, {"name": "body_st", "want": "match"}]),
        cap("ladder.authoring", "ladder", "read/write/add_ladder (bodyMLD)", "partial", "L3",
            write=True, params={"pou": "str", "instructions": "list"},
            checks=[{"name": "import_errors", "want": 0}, {"name": "body_ladder", "want": "match"}]),
        cap("ladder.fb_call", "ladder", "FBCALL/FUNCALL in an imported ladder list",
            "blocked", "L2", write=True,
            checks=[{"name": "import_errors", "want": 0}],
            notes="1.128 refused (0x6403, importErrors=136); E2 staged FB import pending"),
        cap("model.apply", "authoring", "apply_model (SDT + global labels + POUs)",
            "partial", "L2", write=True,
            checks=[{"name": "pou_present", "want": True}, {"name": "label_present", "want": True}]),
        cap("device.read", "devices", "read devices (bit via K4 group)", "partial", "L2",
            params={"devices": "list"}, sim=True,
            checks=[{"name": "read_rc", "want": 0}, {"name": "bit_value", "want": "0|1"}]),
        cap("device.write", "devices", "write devices (owned simulator only)",
            "partial", "L2", write=True, params={"bits": "dict", "words": "dict"}, sim=True,
            checks=[{"name": "write_rc", "want": 0}, {"name": "readback", "want": "match"}]),
        cap("monitor.read_typed", "read", "read_typed / monitor_read (:32/:64)",
            "unverified", "L1", sim=True, checks=[{"name": "read_rc", "want": 0}]),
        cap("monitor.all_pou", "read", "monitor_all / monitor_pou", "unverified", "L1",
            sim=True, checks=[{"name": "monitor_rc", "want": 0}]),
        # --- simulator --------------------------------------------------------
        cap("sim.lifecycle", "sim", "sim_start / sim_stop / is_simulating", "partial", "L2",
            sim=True, target="simulator", checks=[
                {"name": "sim_status", "want": True}, {"name": "sim_owned", "want": True}]),
        cap("sim.buttons", "sim", "read GX Simulator3 button state", "partial", "L1",
            sim=True, target="simulator", checks=[{"name": "buttons", "want": "RUN|STOP|RESET"}]),
        cap("sim.run_stop_reset", "sim", "RUN/STOP/RESET via GX Simulator3 window (C5)",
            "partial", "L2", sim=True, target="simulator", write=True,
            params={"action": "run|stop|reset"}, checks=[
                {"name": "gui_action", "want": "recorded"}, {"name": "window_rect", "want": "unchanged"}],
            notes="Allowed C5 path (BM_CLICK only); never resize/move/minimize"),
        cap("transfer.download_sim", "transfer", "download to owned simulator",
            "partial", "L2", sim=True, target="simulator", write=True,
            params={"stop_sim": "bool", "reset_after": "bool", "run_after": "bool"},
            checks=[{"name": "download_rc", "want": 0}, {"name": "gui_action", "want": "recorded"}]),
        cap("transfer.upload_sim", "transfer", "upload from owned simulator",
            "partial", "L2", sim=True, target="simulator", write=True,
            checks=[{"name": "upload_rc", "want": 0}]),
        cap("transfer.real_plc", "transfer", "real PLC download/upload/SLMP/run",
            "blocked", "L1", target="real_plc", real=True, write=True,
            checks=[{"name": "real_plc_disabled", "want": True}],
            notes="C4 hard-off; needs bench PLC + separate trust boundary (M3)"),
        cap("transfer.download_files", "transfer", "download_files / plc_files list",
            "partial", "L1", checks=[{"name": "files", "want": "list"}]),
        cap("hardware.read", "read", "hardware configuration (FXV)", "partial", "L2",
            checks=[{"name": "slots", "want": "non_empty"}]),
        cap("plc_format.export", "transfer", "export_plc_format ($MELPRJ$)", "partial", "L2",
            params={"folder": "str"}, checks=[{"name": "files_written", "want": "non_empty"}]),
        cap("plc_format.import", "transfer", "import_plc_format (C2, explicit consent)",
            "unverified", "L1", write=True, params={"folder": "str"},
            checks=[{"name": "import_rc", "want": 0}]),
        cap("online.status", "read", "online_open/close, logon, plc_mode/run_status",
            "unverified", "L1", sim=True, checks=[{"name": "online_rc", "want": 0}],
            notes="SetPlcRunStatus/GetPlcRunStatus fail on FX5U simulator"),
        cap("online.set_run_status", "read", "set_run_status / set_status_mode",
            "unverified", "L1", sim=True, checks=[{"name": "rc", "want": 0}],
            notes="0x1001 on FX5U simulator; C4 for real PLC"),
        cap("slmp.real", "transfer", "SLMP 3E/4E client (real PLC)", "blocked", "L1",
            target="real_plc", real=True, write=True,
            checks=[{"name": "real_plc_disabled", "want": True}],
            notes="FX5U simulator exposes no SLMP; real PLC is C4-off"),
        # --- analysis / safety ------------------------------------------------
        cap("validators.offline", "analysis", "offline validators v2", "partial", "L1",
            kind="probe", target="offline", checks=[{"name": "unit_tests", "want": "pass"}]),
        cap("xmldiff.offline", "analysis", "xmldiff v2 + canonical content hash",
            "partial", "L1", kind="probe", target="offline",
            checks=[{"name": "unit_tests", "want": "pass"}]),
        cap("safety.policy", "offline", "safety policy (C0-C5, C4 hard-off, layout guard)",
            "unverified", "L1", kind="probe", target="offline",
            checks=[{"name": "policy_tests", "want": "pass"}]),
        cap("preview.backup.statehash", "offline", "preview record + backup + state_hash",
            "unverified", "L1", kind="probe", target="offline",
            checks=[{"name": "state_tests", "want": "pass"}]),
        cap("receipts.audit", "offline", "receipt schema + immutable runs + audit JSONL",
            "unverified", "L1", kind="probe", target="offline",
            checks=[{"name": "receipt_tests", "want": "pass"}]),
        cap("caps.registry_check", "offline", "registry + caps --check", "unverified", "L1",
            kind="probe", target="offline", checks=[{"name": "caps_check", "want": "green"}]),
        cap("gx3.fingerprint", "offline", "offline .gx3 fingerprint (ZIP/Config/Progress/STDB)",
            "unverified", "L1", kind="probe", target="offline",
            checks=[{"name": "fingerprint_ok", "want": True}]),
        cap("device_comments.write", "comments", "device comment list write (full-list merge)",
            "partial", "L2", write=True, params={"changes": "dict", "remove": "list"},
            checks=[{"name": "comments_readback", "want": "match"},
                    {"name": "comments_no_entry_lost", "want": "none"}],
            notes="Out-of-tree log exists; in-repo path needs a live receipt (E4a)"),
        cap("device_comments.model", "comments", "device comments read/merge/diff model",
            "unverified", "L1", kind="probe", target="offline",
            checks=[{"name": "merge_preserves", "want": True}]),
        cap("validator.rules_v2", "analysis", "validator rule registry + severity gating",
            "unverified", "L1", kind="probe", target="offline",
            checks=[{"name": "pos_neg_fixtures", "want": "pass"}]),
        cap("ladder.rung_model", "ladder", "ladder rung model + comment placement",
            "unverified", "L1", kind="probe", target="offline",
            checks=[{"name": "round_trip", "want": "equal"},
                    {"name": "comment_placement", "want": "validated"}]),
        cap("transaction.publish", "project", "transaction + publish (C2 explicit)",
            "unverified", "L2", write=True, target="project_file",
            checks=[{"name": "publish_verified", "want": True},
                    {"name": "backup_sha", "want": "match"}]),
        cap("token.binding", "offline", "preview token binding (replay/expired/kind/target)",
            "unverified", "L1", kind="probe", target="offline",
            checks=[{"name": "negative_tests", "want": "pass"}]),
        cap("gx3.reader", "read", "offline .gx3 full reader (read-only)", "planned", "L1",
            kind="probe", target="offline", checks=[{"name": "synthetic_read", "want": "pass"}]),
        cap("session.daemon", "session", "session daemon + queue + lock", "planned", "L1",
            kind="probe", checks=[{"name": "single_host", "want": True}]),
        cap("mcp.server", "session", "stateless MCP server (read-only first)", "planned", "L1",
            checks=[{"name": "tools_list", "want": "registry_operations"}]),
        cap("evidence.sweep", "offline", "evidence sweep + selftest", "planned", "L1",
            kind="probe", target="offline",
            checks=[{"name": "selftest", "want": "pass"}]),
        cap("two_stage_fb", "authoring", "two-stage FB/FUN import + PRM-first",
            "planned", "L2", write=True,
            checks=[{"name": "import_errors", "want": 0}, {"name": "cold_reopen", "want": True}],
            notes="Conditional on E1/E2 passing on 1.130 FX5U"),
    ]
    return {
        "schema": "gxw3.capabilities/1",
        "engine": ENGINE,
        "cpu": CPU,
        "generated_by": "tools/build_registry.py",
        "rules": "verified requires registry/evidence/<id>.json with matching receipt; "
                 "L2+ (write: L4 + cold_reopen); nothing here is tamper-proof",
        "capabilities": rows,
    }


def main():
    data = build()
    os.makedirs(os.path.dirname(registry.CAPABILITIES_PATH), exist_ok=True)
    with open(registry.CAPABILITIES_PATH, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.makedirs(registry.EVIDENCE_DIR, exist_ok=True)
    keep = os.path.join(registry.EVIDENCE_DIR, ".gitkeep")
    if not os.path.exists(keep):
        open(keep, "w").close()
    host_exe = os.path.join(ROOT, "bin", "Gxw3Host.exe")
    if os.path.isfile(host_exe):
        registry.write_host_pin(host_exe, PROTOCOL)
    print("wrote %d capabilities" % len(data["capabilities"]))


if __name__ == "__main__":
    main()
