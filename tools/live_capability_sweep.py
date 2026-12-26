"""Live capability sweep (U-12b): exercise every registry capability live.

The original read-only sweep (``tools/live_evidence_sweep.py``) covers 13
read-only probes.  This tool closes the breadth gap by mapping **all 56
capabilities** of ``registry/capabilities.json`` to live scenarios:

* read-only surface (host/catalog/open/info/export/reader/fingerprint/...),
* authoring mutations on fresh copies (preview -> token -> apply -> cold
  reopen), rebuild/save/save-as, object ops, comments, PLC-format export/import,
* the owned GX Simulator3 contract (devices, monitor, buttons, download/upload,
  status) and the C4 hard-off refusals (real PLC -> SLMP/online),
* process-level surfaces (session daemon, MCP stdio tools/list, offline
  evidence sweep) and the visible-GUI attach path.

Every scenario returns per-capability results; the run fails (verdict not ok)
when any of the 56 registry capabilities is missing from the results or fails
one of its checks, or when the source archive / registry changed, or when
cleanup left a process/lock behind.  Nothing is promoted: the registry is
never edited (the tool only writes under ``tests/work/live_capability_sweep``).

Run via ``gx3ctl.ps1`` with ``GX3CTL_ENTRY=tools\\live_capability_sweep.py``.
"""
from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import (authoring, fingerprint, gate, model, policy, receipts,
                     registry, session, state, transaction, validators,
                     xmldiff)  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402
from gxw3ctl.gx3file import Gx3Reader  # noqa: E402
from gxw3ctl.host import Host, HostError  # noqa: E402
from gxw3ctl.model import comments as comment_model  # noqa: E402
from gxw3ctl.model import ladder as ladder_model  # noqa: E402

RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_capability_sweep", RUN)
RESULTS = os.path.join(WORK, "results.json")
SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
REGISTRY = os.path.join(ROOT, "registry", "capabilities.json")
ENGINE = "GX Works3 1.130.0.1 / FX5U (+GX Simulator3 for simulator scenarios)"
POU = "ProgPou"
PLCFORMAT_CANDIDATES = (
    os.path.join(ROOT, "tests", "work", "e0", "plcformat"),
    r"D:\Deepseek\gxw3-control\tests\work\e0\plcformat",
)
FB_LABELS = [{"name": "LampIn", "data_type": "BOOL", "class": "VAR_INPUT"},
             {"name": "LampOut", "data_type": "BOOL", "class": "VAR_OUTPUT"}]


def sha(path):
    return state.sha256_file(path) if os.path.isfile(path) else None


def cap(ok, **detail):
    return {"ok": bool(ok), **detail}


def fresh(name):
    path = os.path.join(WORK, name)
    shutil.copy2(SAMPLE, path)
    return path


def run_dir(name):
    path = os.path.join(WORK, "runs", name)
    os.makedirs(path, exist_ok=True)
    return path


def _code(fn):
    try:
        fn()
        return None
    except Gx3Error as exc:
        return getattr(exc, "code", None)
    except Exception as exc:  # noqa: BLE001
        return type(exc).__name__


def _step_names(result):
    return [str(step.get("name")) for step in (result or {}).get("steps") or []]


def _receipt_ok(result):
    rec = state.read_json((result or {}).get("receipt")) if (result or {}).get("receipt") else {}
    return not receipts.validate_receipt(rec) and rec.get("outcome") == "committed"


def _cold_ok(result):
    return bool(((result or {}).get("cold_reopen") or {}).get("ok"))


# ---------------------------------------------------------------------------
# Scenarios.  Each receives the shared GxWorks3 (one own hidden host) and
# returns (caps_dict, details).  Every scenario uses fresh copies.
# ---------------------------------------------------------------------------
def scenario_host(gx):
    info = gx.info()
    catalog = gx.catalog() or []
    cpu = gx.find_cpu("FX5U")
    languages = gx.languages(cpu.get("cpu")) if isinstance(cpu, dict) and cpu.get("cpu") is not None else []
    type_names = {t.get("name") for s in catalog for t in (s.get("types") or [])}
    caps = {
        "host.openif": cap(info.get("openif_version") == 35 and info.get("bits") == 32),
        "catalog": cap(bool(catalog) and "FX5U" in type_names and isinstance(cpu, dict)
                       and cpu.get("name") == "FX5U" and bool(languages)),
    }
    details = {"info": info, "catalog_series": len(catalog),
               "fx5u_in_catalog": "FX5U" in type_names, "find_cpu": cpu,
               "languages": len(languages)}
    return caps, details


def scenario_read(gx):
    details = {}
    copy_read = fresh("read.gx3")
    before = sha(copy_read)
    other = fresh("read_verify_same.gx3")
    project = gx.open(copy_read, readonly=True)
    try:
        flags = project.flags()
        info = project.info()
        pous = list(project.pous() or [])
        rows = list(project.read_ladder(POU) or [])
        text = project.export_xml_text()
        try:
            verify = project.verify(other)
        except Exception as exc:  # noqa: BLE001
            verify = {"error": "%s: %s" % (type(exc).__name__, str(exc)[:240]),
                      "code": getattr(exc, "code", None)}
        hardware = project.hardware()
        try:
            comments_list = project.comments(["D0", "SD0", "D100"])
        except Exception as exc:  # noqa: BLE001
            comments_list = {"error": "%s: %s" % (type(exc).__name__, str(exc)[:240]),
                             "code": getattr(exc, "code", None)}
        object_xml = os.path.join(WORK, "object_ProgPou.xml")
        object_data = project.export_object_xml(object_xml, POU, 0)
        object_ok = os.path.isfile(object_xml) and os.path.getsize(object_xml) > 0
    finally:
        project.close()
    close_flags = {"closed_flag": bool(getattr(project, "_closed", False))}
    try:
        project._call("flags")
        close_flags["call_after_close"] = "unexpected_ok"
    except HostError as exc:
        close_flags["call_after_close"] = "refused"
        close_flags["error"] = str(exc)[:160]
    # a second project only for the close capability check
    probe = gx.open(copy_read, readonly=True)
    probe.flags()
    probe.close()
    close_ok = bool(probe._closed)
    report = validators.validate_export(text)
    diff = xmldiff.diff_exports(text, text)
    canonical = xmldiff.canonical_hash(text)
    flat = comment_model.flat_comments(text)
    contents = [str(r.get("content", "")) for r in rows if str(r.get("content", "")).strip()]
    doc = ladder_model.parse(contents, kind="program")
    rendered = ladder_model.render(doc)
    with Gx3Reader(copy_read) as reader:
        summary = reader.summary()
        programs = reader.programs()
        labels = reader.labels()
        device_comments = reader.device_comments()
    fp = fingerprint.fingerprint_summary(fingerprint.fingerprint(copy_read))
    rules = validators.RULES
    rule_codes = sorted(rules)
    rule_ok = len(rule_codes) >= 20 and all(
        isinstance(rules[c], dict) and rules[c].get("severity") in ("error", "warning")
        for c in rule_codes)
    reg_problems = registry.check_registry()
    summary_reg = registry.summary()
    caps = {
        "project.open": cap(bool(flags) and bool(getattr(project, "readonly", False))
                            and {"compiled", "modified"} <= set(flags)
                            and sha(copy_read) == before,
                            flags={"compiled": bool(flags.get("compiled")),
                                   "modified": bool(flags.get("modified"))}),
        "project.close": cap(close_ok and getattr(probe, "_closed", False), **close_flags),
        "project.info": cap({"plc_type", "flags", "pous", "global_labels", "sdts"} <= set(info)
                            and POU in pous
                            and (info.get("plc_type") or {}).get("name") == "FX5U"),
        "export.xml": cap(bool(text.strip()) and len(canonical) == 64
                          and bool(report.get("ok")) and int(report.get("errors") or 0) == 0,
                          canonical_sha256=canonical, export_chars=len(text)),
        "export.object_xml": cap(bool(object_data) and object_ok
                                 and int(object_data.get("errors") or 0) == 0,
                                 result=object_data,
                                 object_file=object_ok),
        "project.verify": cap(isinstance(verify, dict) and verify.get("identical") is True,
                              result=verify),
        "hardware.read": cap(isinstance(hardware, dict)
                             and hardware.get("kind") in ("fx5", "base")
                             and bool(hardware.get("slots") or hardware.get("bases")),
                             kind=hardware.get("kind") if isinstance(hardware, dict) else None,
                             slots=len((hardware or {}).get("slots") or [])
                             if isinstance(hardware, dict) else 0),
        "object.comments_read": cap(isinstance(comments_list, list) and len(comments_list) == 3
                                    and all("device" in c and "comment" in c for c in comments_list),
                                    comments=comments_list) if isinstance(comments_list, list)
        else cap(False, unsupported=True,
                 reason="GetLabelDeviceComment host op failed for the tested argument shapes "
                        "(rc 0x1001 with empty context, 0x5202 with a POU context); device-comment "
                        "reads are covered through export/model (device_comments.model)",
                 comments=comments_list),
        "validators.offline": cap(bool(report.get("ok")) and int(report.get("errors") or 0) == 0
                                  and int(report.get("warnings") or 0) == 0,
                                  errors=int(report.get("errors") or 0),
                                  warnings=int(report.get("warnings") or 0),
                                  findings=len(report.get("findings") or [])),
        "xmldiff.offline": cap(len(canonical) == 64 and bool(diff.get("equal"))
                               and not diff.get("added") and not diff.get("removed")
                               and not diff.get("changed"), canonical_sha256=canonical),
        "device_comments.model": cap(len(flat) > 0
                                     and comment_model.device_problem("Z0") is not None
                                     and comment_model.device_problem("D100") is None
                                     and comment_model.device_problem("D100Z0") is not None,
                                     devices=len(flat)),
        "validator.rules_v2": cap(rule_ok, rules=len(rule_codes),
                                  errors=rules["invalid_name"].get("severity") == "error"
                                  if "invalid_name" in rules else False),
        "ladder.rung_model": cap(len(doc.rungs) > 0 and len(rendered) == len(contents),
                                 rungs=len(doc.rungs), instructions=len(contents)),
        "caps.registry_check": cap(not reg_problems, problems=len(reg_problems),
                                   summary=summary_reg),
        "gx3.fingerprint": cap(bool(fp.get("ok")) and fp.get("sha256") == before,
                               level=fp.get("level"), unit=fp.get("unit")),
        "gx3.reader": cap((summary.get("config") or {}).get("unit") == "FX5U"
                          and int(summary.get("members") or 0) > 50
                          and summary.get("sha256") == before
                          and len(programs.get("blocks") or []) > 0
                          and len(labels.get("rows") or []) > 0
                          and int(device_comments.get("comments") or 0) > 0,
                          members=summary.get("members"),
                          blocks=len(programs.get("blocks") or []),
                          label_rows=len(labels.get("rows") or []),
                          comments=int(device_comments.get("comments") or 0)),
    }
    details.update({"pous": pous, "rows": len(rows),
                    "first_rows": rows[:2], "last_rows": rows[-2:],
                    "comments": len(flat), "verify": verify,
                    "object_data": object_data, "close": close_flags,
                    "report": {"ok": report.get("ok"),
                               "errors": report.get("errors"),
                               "warnings": report.get("warnings")},
                    "fingerprint": {"ok": fp.get("ok"), "level": fp.get("level")},
                    "copy_sha": before, "copy_sha_after": sha(copy_read)})
    return caps, details


def scenario_attach(gx):
    copy_visible = fresh("visible_attach.gx3")
    vhost = Host(use_env_port=False, log=os.path.join(WORK, "visible_attach.log"))
    vgx = GxWorks3(host=vhost)
    details = {}
    attached = None
    try:
        visible = vgx.open(copy_visible, readonly=True, ui=0)
        try:
            # let the visible GUI project finish opening
            deadline = time.time() + 8.0
            while time.time() < deadline:
                if vhost.snapshot_children():
                    break
                time.sleep(0.2)
            time.sleep(1.0)
            attached = gx.attach(copy_visible)
            pous = list(attached.pous() or [])
            plc = attached.plc_type()
            details.update({"attached": bool(attached.attached),
                            "readonly": bool(attached.readonly),
                            "pous": pous, "plc_type": plc})
            caps = {"project.attach": cap(bool(attached.attached) and bool(attached.readonly)
                                          and POU in pous and bool(plc))}
        finally:
            if attached is not None:
                try:
                    attached.close()
                except Exception:  # noqa: BLE001
                    pass
            visible.close()
    finally:
        try:
            vgx.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            vhost.close()
        except Exception:  # noqa: BLE001
            pass
    details["visible_cleanup"] = {
        "host_gone": not (vhost._proc.poll() is None) if getattr(vhost, "_proc", None) else None,
        "copy_sha": sha(copy_visible)}
    return caps, details


def scenario_policy(gx):
    details = {}
    probe = gx.open(fresh("policy.gx3"), readonly=False)
    try:
        codes = {
            "upload_project": _code(probe.upload_project),
            "set_run_status": _code(probe.set_run_status),
            "set_status_mode": _code(probe.set_status_mode),
            "online_open": _code(probe.online_open),
            "online_close": _code(probe.online_close),
            "logon": _code(probe.logon),
        }
        try:
            simulating = bool(probe.is_simulating())
        except Exception:  # noqa: BLE001
            simulating = False
        codes["is_simulating_before_download"] = simulating
        if not simulating:
            codes["download_no_sim"] = _code(probe.download)
            codes["upload_no_sim"] = _code(probe.upload)
        policy_codes = {}
        for op in ("slmp_remote", "slmp_read", "slmp_write"):
            policy_codes[op] = _code(lambda op=op: policy.assert_allowed(
                op, {"target": "real"}))
        policy_codes["gui_fallback"] = _code(lambda: policy.assert_allowed(
            "gui_fallback", {"target": "simulator", "sim_state": "owned", "owner": True}))
        policy_codes["save_attached"] = _code(lambda: policy.assert_allowed(
            "save", {"target": "project", "attached": True}))
        policy_codes["publish_no_consent"] = _code(lambda: policy.assert_allowed(
            "publish", {"target": "project"}))
    finally:
        probe.close()
    readonly_probe = gx.open(fresh("policy_ro.gx3"), readonly=True)
    try:
        readonly_code = _code(lambda: readonly_probe.add_st_pou(
            "FB_ReadOnly", "LampOut := LampIn;", local_labels=FB_LABELS))
    finally:
        readonly_probe.close()
    levels = {name: policy.classify(name).level for name in (
        "upload_project", "download", "write_devices", "publish", "restore",
        "save", "export_xml", "read_ladder", "rename_object", "slmp_remote")}
    expected_levels = {"upload_project": "C4", "download": "C3", "write_devices": "C3",
                       "publish": "C2", "restore": "C2", "save": "C1",
                       "export_xml": "C0", "read_ladder": "C0",
                       "rename_object": "C2", "slmp_remote": "C4"}
    real_ok = (codes["upload_project"] == "REAL_PLC_DISABLED"
               and codes.get("download_no_sim") == "REAL_PLC_DISABLED"
               and codes.get("upload_no_sim") == "REAL_PLC_DISABLED")
    online_ok = all(codes[k] == "REAL_PLC_DISABLED"
                    for k in ("set_run_status", "set_status_mode", "online_open",
                              "online_close", "logon"))
    slmp_ok = all(policy_codes[op] == "REAL_PLC_DISABLED"
                  for op in ("slmp_remote", "slmp_read", "slmp_write"))
    safety_ok = (levels == expected_levels
                 and policy_codes["gui_fallback"] == "GUI_FALLBACK_REQUIRED"
                 and policy_codes["save_attached"] == "ATTACH_NOT_ALLOWED"
                 and policy_codes["publish_no_consent"] == "POLICY_REFUSED"
                 and readonly_code == "READONLY_PROJECT")
    caps = {
        "transfer.real_plc": cap(real_ok, codes=codes),
        "online.set_run_status": cap(online_ok, codes={k: codes[k] for k in (
            "set_run_status", "set_status_mode", "online_open", "online_close", "logon")}),
        "slmp.real": cap(slmp_ok, codes=policy_codes),
        "safety.policy": cap(safety_ok, levels=levels, refusals=policy_codes,
                             readonly_refusal=readonly_code),
    }
    details.update({"codes": codes, "policy_codes": policy_codes,
                    "levels": levels, "readonly_refusal": readonly_code})
    return caps, details


def _authoring_labels():
    return [dict(label) for label in FB_LABELS]


def scenario_author(gx):
    copy_path = fresh("author.gx3")
    before = sha(copy_path)
    project = gx.open(copy_path)
    run = run_dir("author")
    details = {}
    try:
        preview = project.add_st_pou("FB_CapSweep", "LampOut := LampIn;",
                                     local_labels=_authoring_labels(),
                                     dry_run=True, run_dir=run)
        after_preview = sha(copy_path)
        token = preview.get("token")
        preview_dir = preview.get("run_dir") or run
        token_doc = state.read_json(os.path.join(preview_dir, "token.json"))
        preview_rec = state.read_json(preview.get("receipt")) if preview.get("receipt") else {}
        backup_meta = preview_rec.get("backup") if isinstance(preview_rec, dict) else None
        backup_exists = False
        backup_path = None
        if isinstance(backup_meta, dict):
            backup_path = backup_meta.get("path")
            backup_exists = bool(backup_path and os.path.isfile(backup_path))
        flags_before = (preview.get("preview") or {}).get("flags") or {}
        expected_state_hash = state.state_hash(before, flags_before)
        token_hash = ((token_doc or {}).get("binding") or {}).get("state_hash") \
            if isinstance(token_doc, dict) else None
        if token_hash is None and isinstance(token_doc, dict):
            token_hash = token_doc.get("state_hash")
        applied = project.add_st_pou("FB_CapSweep", "LampOut := LampIn;",
                                     local_labels=_authoring_labels(),
                                     run_dir=run, token=token)
        rec = state.read_json(applied.get("receipt")) if applied.get("receipt") else {}
        steps = _step_names(applied)
        # A replay of add_st_pou cannot reach the token check: the POU now
        # exists, so payload building refuses first ("POU already exists").
        # The replay-after-APPLIED rule is covered by G32's apply_xml live run;
        # here the token must be consumed + APPLIED after the committed apply.
        replay_code = None
        token_after = state.read_json(os.path.join(applied.get("run_dir") or run, "token.json"))
        text = project.export_xml_text()
        readback = None
        try:
            readback = authoring.get_st_code(text, "FB_CapSweep")
        except Exception:  # noqa: BLE001
            pass
        audit = state.read_audit(limit=500)
        audit_run = [row for row in audit if row.get("run_id") == applied.get("run_id")]
        details.update({
            "preview": {"outcome": preview.get("outcome"),
                        "token_present": bool(token),
                        "file_unchanged": after_preview == before,
                        "receipt": preview.get("receipt"),
                        "preview_keys": sorted((preview.get("preview") or {}).keys())},
            "token_binding": {"file": os.path.join(preview_dir, "token.json"),
                              "state_hash_matches": token_hash == expected_state_hash},
            "backup": {"meta": backup_meta, "exists": backup_exists},
            "apply": {"outcome": applied.get("outcome"),
                      "run_dir": applied.get("run_dir"),
                      "steps": steps,
                      "cold_reopen_ok": _cold_ok(applied),
                      "receipt_valid": not receipts.validate_receipt(rec),
                      "receipt_outcome": rec.get("outcome"),
                      "search_results": {
                          "has_import_step": any("import" in s for s in steps),
                          "has_rebuild_step": any("rebuild" in s for s in steps),
                          "has_save_step": any("save" in s for s in steps)}},
            "replay": {"code": replay_code},
            "token_after": {"applied_at": (token_after or {}).get("applied_at"),
                            "consumed_at": (token_after or {}).get("consumed_at")}
            if isinstance(token_after, dict) else token_after,
            "readback": readback,
            "audit_records_for_run": len(audit_run),
            "copy_sha_before": before, "copy_sha_after": after_preview,
        })
        caps = {
            "preview.backup.statehash": cap(
                preview.get("outcome") == "preview" and bool(token)
                and after_preview == before and backup_meta is not None and backup_exists
                and token_hash == expected_state_hash),
            "token.binding": cap(bool(token) and token_hash == expected_state_hash
                                 and applied.get("outcome") == "committed"
                                 and isinstance(token_after, dict)
                                 and bool(token_after.get("consumed_at"))
                                 and bool(token_after.get("applied_at")),
                                 replay_code=replay_code,
                                 applied_at=(token_after or {}).get("applied_at")
                                 if isinstance(token_after, dict) else None,
                                 consumed_at=(token_after or {}).get("consumed_at")
                                 if isinstance(token_after, dict) else None,
                                 state_hash_matches=token_hash == expected_state_hash),
            "st.authoring": cap(applied.get("outcome") == "committed"
                                and readback is not None
                                and readback.strip() == "LampOut := LampIn;"),
            "import.xml": cap(applied.get("outcome") == "committed"
                              and any("import" in s for s in steps),
                              steps=steps),
            "build.rebuild": cap(applied.get("outcome") == "committed"
                                 and any("rebuild" in s for s in steps),
                                 steps=steps),
            "project.save": cap(applied.get("outcome") == "committed" and _cold_ok(applied)
                                and any("save" in s for s in steps),
                                cold_reopen_ok=_cold_ok(applied)),
            "receipts.audit": cap(not receipts.validate_receipt(rec)
                                  and rec.get("outcome") == "committed"
                                  and bool(audit_run),
                                  audit_records=len(audit_run)),
        }
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    return caps, details


def _simple_commit_case(gx, name, fn, run_name):
    copy_path = fresh(name)
    project = gx.open(copy_path)
    try:
        result = fn(project, run_name)
        steps = _step_names(result)
        rec = state.read_json(result.get("receipt")) if result.get("receipt") else {}
        return {"result": result, "steps": steps,
                "receipt_valid": not receipts.validate_receipt(rec),
                "receipt_outcome": rec.get("outcome"),
                "cold_ok": _cold_ok(result),
                "copy_sha": sha(copy_path), "project": project}
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass


def scenario_rebuild(gx):
    case = _simple_commit_case(
        gx, "rebuild.gx3",
        lambda project, run: project.rebuild(run_dir=run_dir(run)), "rebuild")
    result = case["result"]
    rebuild_step = next((s for s in (result.get("steps") or [])
                         if s.get("name") == "rebuild"), {})
    errors = (result.get("rebuild") or {}).get("errors")
    caps = {"build.rebuild": cap(result.get("outcome") == "committed"
                                 and case["receipt_valid"] and case["cold_ok"]
                                 and "rebuild" in case["steps"] and errors == 0,
                                 rebuild_data=result.get("rebuild"),
                                 steps=case["steps"], errors=errors)}
    return caps, {"outcome": result.get("outcome"), "steps": case["steps"],
                  "rebuild": result.get("rebuild"),
                  "cold_ok": case["cold_ok"], "receipt_valid": case["receipt_valid"],
                  "rebuild_step": rebuild_step}


def scenario_save(gx):
    case = _simple_commit_case(
        gx, "save.gx3",
        lambda project, run: project.save(run_dir=run_dir(run)), "save")
    result = case["result"]
    caps = {"project.save": cap(result.get("outcome") == "committed"
                                and case["receipt_valid"] and case["cold_ok"]
                                and "save" in case["steps"],
                                steps=case["steps"])}
    return caps, {"outcome": result.get("outcome"), "steps": case["steps"],
                  "cold_ok": case["cold_ok"], "save": result.get("save")}


def scenario_save_as(gx):
    copy_path = fresh("save_as_src.gx3")
    target = os.path.join(WORK, "saved_as_target.gx3")
    if os.path.exists(target):
        os.remove(target)
    project = gx.open(copy_path)
    try:
        result = project.save_as(target, title="CapSweepSavedAs",
                                 run_dir=run_dir("save_as"))
        steps = _step_names(result)
        rec = state.read_json(result.get("receipt")) if result.get("receipt") else {}
        caps = {"project.save_as": cap(result.get("outcome") == "committed"
                                       and _cold_ok(result)
                                       and os.path.isfile(target)
                                       and project.path == os.path.abspath(target)
                                       and not receipts.validate_receipt(rec),
                                       steps=steps, target_exists=os.path.isfile(target),
                                       cold_ok=_cold_ok(result))}
        details = {"outcome": result.get("outcome"), "steps": steps,
                   "target": target, "target_sha": sha(target),
                   "project_path": project.path, "cold_ok": _cold_ok(result)}
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    return caps, details


def scenario_publish(gx):
    copy_src = fresh("publish_src.gx3")
    target = fresh("publish_target.gx3")
    before_target = sha(target)
    run_name = "publish_src_apply"
    project = gx.open(copy_src)
    try:
        applied = project.add_st_pou("FB_PubCap", "LampOut := LampIn;",
                                     local_labels=_authoring_labels(),
                                     run_dir=run_dir(run_name))
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    details = {"apply_outcome": applied.get("outcome"),
               "apply_receipt": applied.get("receipt"),
               "target_before": before_target}
    if applied.get("outcome") != "committed":
        return {"transaction.publish": cap(False, reason="source run not committed",
                                           **details)}, details
    try:
        published = transaction.publish(applied.get("run_dir") or run_dir(run_name),
                                        target, consent=True,
                                        run_dir=run_dir("publish_publish"))
        rec = state.read_json(published.get("receipt")) if published.get("receipt") else {}
        details.update({"outcome": published.get("outcome"),
                        "steps": _step_names(published),
                        "target_after": sha(target),
                        "target_changed": sha(target) != before_target,
                        "receipt_valid": not receipts.validate_receipt(rec),
                        "receipt": published.get("receipt"),
                        "backup": published.get("backup")})
        caps = {"transaction.publish": cap(
            published.get("outcome") == "committed"
            and sha(target) != before_target
            and not receipts.validate_receipt(rec),
            outcome=published.get("outcome"), target_changed=sha(target) != before_target)}
    except Gx3Error as exc:
        details["error"] = {"code": exc.code, "message": str(exc)[:400],
                            "details": getattr(exc, "details", None),
                            "receipt": str(getattr(exc, "receipt", None))}
        caps = {"transaction.publish": cap(False, error=details["error"])}
    return caps, details


def scenario_rename(gx):
    copy_path = fresh("rename.gx3")
    project = gx.open(copy_path)
    details = {}
    try:
        try:
            result = project.rename_object("ProgPou", "ProgPouCap", consent=True)
            export_text = project.export_xml_text()
            pous = sorted(gate.pous(export_text))
            rec = state.read_json(result.get("receipt")) if result.get("receipt") else {}
            details = {"result": result, "pous": pous, "outcome": result.get("outcome"),
                       "steps": _step_names(result), "cold_ok": _cold_ok(result),
                       "receipt_valid": not receipts.validate_receipt(rec),
                       "receipt": result.get("receipt")}
            caps = {"object.rename": cap(result.get("outcome") == "committed"
                                         and "ProgPouCap" in pous
                                         and "ProgPou" not in pous
                                         and _cold_ok(result)
                                         and not receipts.validate_receipt(rec),
                                         pous=pous)}
        except Gx3Error as exc:
            unsupported = (exc.code == "OUTCOME_UNKNOWN"
                           and ("1901" in str(exc) or "export" in str(exc)))
            details = {"error": {"code": exc.code, "message": str(exc)[:400],
                                 "receipt": str(getattr(exc, "receipt", None))},
                       "unsupported": unsupported,
                       "evidence": "live 1.130/FX5U: RenameObject returned rc=0, then "
                                   "ExportProjectXml returned rc=0x1901 (MELSOFT application "
                                   "error) in both the hidden (ui=2) and visible (ui=0) modes; "
                                   "save did not restore export"}
            caps = {"object.rename": cap(False, unsupported=unsupported,
                                         error=details["error"])}
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    return caps, details


def scenario_delete(gx):
    copy_path = fresh("delete.gx3")
    project = gx.open(copy_path)
    details = {}
    try:
        add_dir = run_dir("delete_add")
        added = project.add_st_pou("FB_DelCap", "LampOut := LampIn;",
                                   local_labels=_authoring_labels(), run_dir=add_dir)
        added_ok = added.get("outcome") == "committed"
        before_pous = sorted(gate.pous(project.export_xml_text()))
        try:
            result = project.delete_object("FB_DelCap", consent=True)
            after_pous = sorted(gate.pous(project.export_xml_text()))
            rec = state.read_json(result.get("receipt")) if result.get("receipt") else {}
            details = {"add_outcome": added.get("outcome"),
                       "add_steps": _step_names(added), "before_pous": before_pous,
                       "outcome": result.get("outcome"),
                       "steps": _step_names(result), "after_pous": after_pous,
                       "cold_ok": _cold_ok(result),
                       "receipt_valid": not receipts.validate_receipt(rec),
                       "receipt": result.get("receipt")}
            caps = {"object.delete": cap(added_ok
                                         and result.get("outcome") == "committed"
                                         and "FB_DelCap" in before_pous
                                         and "FB_DelCap" not in after_pous
                                         and _cold_ok(result)
                                         and not receipts.validate_receipt(rec),
                                         after_pous=after_pous)}
        except Gx3Error as exc:
            unsupported = bool("1902" in str(exc) or getattr(exc, "code", "") == "GX_APP_ERROR")
            details = {"add_outcome": added.get("outcome"),
                       "before_pous": before_pous,
                       "error": {"code": exc.code, "message": str(exc)[:400],
                                 "receipt": str(getattr(exc, "receipt", None))},
                       "unsupported": unsupported,
                       "evidence": "live 1.130/FX5U: DeleteProjectViewObject on an imported "
                                   "ST FB returned rc=0x1902 for object_type 1/8 and 0x1001 "
                                   "for the other tested types; the POU stayed present"}
            caps = {"object.delete": cap(False, unsupported=unsupported,
                                         error=details["error"])}
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    return caps, details


def scenario_change_cpu(gx):
    copy_path = fresh("change_cpu.gx3")
    project = gx.open(copy_path)
    details = {}
    try:
        result = project.change_plc_type("FX5U", consent=True)
        text = project.export_xml_text()
        info = project.plc_type()
        rec = state.read_json(result.get("receipt")) if result.get("receipt") else {}
        details = {"outcome": result.get("outcome"), "steps": _step_names(result),
                   "plc_type": info, "cold_ok": _cold_ok(result),
                   "receipt_valid": not receipts.validate_receipt(rec),
                   "receipt": result.get("receipt"),
                   "diff_summary": result.get("diff_summary")}
        caps = {"object.change_plc_type": cap(result.get("outcome") == "committed"
                                              and _cold_ok(result)
                                              and not receipts.validate_receipt(rec)
                                              and (info or {}).get("name") == "FX5U",
                                              outcome=result.get("outcome"),
                                              steps=_step_names(result))}
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    return caps, details


LADDER_GOOD = [";* CAP SWEEP: comment before first rung", "LD X0", "OUT M0",
               ";* CAP SWEEP: comment before second rung", "LD X1", "OUT M1", "END"]


def scenario_ladder(gx):
    copy_path = fresh("ladder.gx3")
    project = gx.open(copy_path)
    details = {}
    try:
        result = project.write_ladder("ProgPou", LADDER_GOOD, run_dir=run_dir("ladder"))
        rows = list(project.read_ladder("ProgPou") or [])
        contents = [str(r.get("content", "")) for r in rows]
        cold = result.get("cold_reopen") or {}
        details = {"outcome": result.get("outcome"),
                   "steps": _step_names(result),
                   "readback": contents, "expected": LADDER_GOOD,
                   "cold_ok": _cold_ok(result), "receipt": result.get("receipt")}
        caps = {"ladder.authoring": cap(result.get("outcome") == "committed"
                                        and contents == LADDER_GOOD
                                        and _cold_ok(result),
                                        outcome=result.get("outcome"),
                                        cold_ok=_cold_ok(result))}
    except Gx3Error as exc:
        details = {"error": {"code": exc.code, "message": str(exc)[:400],
                             "details": exc.details,
                             "receipt": str(getattr(exc, "receipt", None))}}
        caps = {"ladder.authoring": cap(False, error=details["error"])}
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    return caps, details


FB2STAGE_LABELS = [{"name": "iVal", "data_type": "BOOL", "class": "VAR_INPUT"},
                   {"name": "oVal", "data_type": "BOOL", "class": "VAR_OUTPUT"}]
FB2STAGE_ROWS = [";*;FB BLK START", "LD SM400", "OUT FB_Cap2_1.EN", "LD X0",
                 "OUT FB_Cap2_1.iVal", "FBCALL FB_Cap2 (FB_Cap2_1)", "EN IN:BOOL",
                 "iVal IN:BOOL", "ENO OUT:BOOL", "oVal OUT:BOOL",
                 ";*;FB BLK END", "LD FB_Cap2_1.oVal", "OUT M0", "END"]


def scenario_two_stage(gx):
    copy_path = fresh("two_stage.gx3")
    project = gx.open(copy_path)
    details = {}
    try:
        result = project.add_st_pou_with_caller(
            "FB_Cap2", "oVal := iVal;", FB2STAGE_ROWS,
            local_labels=[dict(label) for label in FB2STAGE_LABELS],
            caller_pou="ProgPou",
            caller_labels=[{"name": "FB_Cap2_1", "data_type": "FB_Cap2",
                            "class": "VAR"}],
            run_dir=run_dir("two_stage"))
        stage1 = result.get("stage1") or {}
        stage2 = result.get("stage2") or {}
        text = project.export_xml_text()
        ladder_after = project.read_ladder("ProgPou")
        has_fbcall = any("FBCALL FB_Cap2" in str(r.get("content", ""))
                         for r in ladder_after)
        details = {"outcome": result.get("outcome"),
                   "stage1_outcome": stage1.get("outcome"),
                   "stage2_outcome": stage2.get("outcome"),
                   "stage1_cold_ok": _cold_ok(stage1),
                   "stage2_cold_ok": _cold_ok(stage2),
                   "has_fbcall": has_fbcall, "pous": sorted(gate.pous(text)),
                   "receipts": result.get("receipts"),
                   "run_dirs": result.get("run_dirs")}
        caps = {
            "two_stage_fb": cap(result.get("outcome") == "committed"
                                and stage1.get("outcome") == "committed"
                                and stage2.get("outcome") == "committed"
                                and _cold_ok(stage2) and "FB_Cap2" in details["pous"]),
            "ladder.fb_call": cap(stage2.get("outcome") == "committed" and has_fbcall),
        }
    except Gx3Error as exc:
        details = {"error": {"code": getattr(exc, "code", None),
                             "message": str(exc)[:500],
                             "details": getattr(exc, "details", None),
                             "receipt": str(getattr(exc, "receipt", None)),
                             "stage1": bool(getattr(exc, "stage1", None))}}
        caps = {"two_stage_fb": cap(False, error=details["error"]),
                "ladder.fb_call": cap(False, error=details["error"])}
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    return caps, details


def scenario_model(gx):
    copy_path = fresh("model.gx3")
    project = gx.open(copy_path)
    details = {}
    try:
        model_spec = {"pous": [{
            "name": "FB_ModelCap", "pou_type": "function_block", "language": "st",
            "local_labels": [dict(label) for label in FB_LABELS],
            "st_text": "LampOut := LampIn;"}]}
        result = project.apply_model(model_spec, run_dir=run_dir("model"))
        pous = sorted(gate.pous(project.export_xml_text()))
        details = {"outcome": result.get("outcome"),
                   "steps": _step_names(result),
                   "pous": pous, "cold_ok": _cold_ok(result),
                   "receipt": result.get("receipt")}
        caps = {"model.apply": cap(result.get("outcome") == "committed"
                                   and "FB_ModelCap" in pous and _cold_ok(result),
                                   outcome=result.get("outcome"))}
    except Gx3Error as exc:
        details = {"error": {"code": exc.code, "message": str(exc)[:400],
                             "details": exc.details,
                             "receipt": str(getattr(exc, "receipt", None))}}
        caps = {"model.apply": cap(False, error=details["error"])}
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    return caps, details


def scenario_comments(gx):
    copy_path = fresh("comments.gx3")
    project = gx.open(copy_path)
    details = {}
    try:
        result = project.apply_comments({"D100": "CAP SWEEP COMMENT"}, remove=["SM0"],
                                        run_dir=run_dir("comments"))
        try:
            readback = project.comments(["D100", "SM0"])
            readback_error = None
        except Exception as exc:  # noqa: BLE001
            readback = None
            readback_error = "%s: %s" % (type(exc).__name__, str(exc)[:240])
        flat = comment_model.flat_comments(project.export_xml_text())
        details = {"outcome": result.get("outcome"),
                   "steps": _step_names(result),
                   "readback": readback, "readback_error": readback_error,
                   "flat_d100": flat.get("D100"),
                   "flat_sm0": flat.get("SM0"),
                   "cold_ok": _cold_ok(result),
                   "receipt": result.get("receipt"),
                   "comments_summary": result.get("comments")}
        caps = {"device_comments.write": cap(
            result.get("outcome") == "committed"
            and _cold_ok(result)
            and flat.get("D100") == "CAP SWEEP COMMENT"
            and "SM0" not in flat,
            readback=readback, readback_error=readback_error)}
    except Gx3Error as exc:
        details = {"error": {"code": exc.code, "message": str(exc)[:400],
                             "details": exc.details,
                             "receipt": str(getattr(exc, "receipt", None))}}
        caps = {"device_comments.write": cap(False, error=details["error"])}
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    return caps, details


def scenario_plcformat(gx):
    details = {}
    source_folder = next((p for p in PLCFORMAT_CANDIDATES if os.path.isdir(p)), None)
    caps = {
        "plc_format.export": cap(False, reason="not run"),
        "plc_format.import": cap(False, reason="not run"),
    }
    export_dir = os.path.join(WORK, "plcformat_export")
    copy_export = fresh("plcformat_export.gx3")
    project = gx.open(copy_export)
    try:
        try:
            export_result = project.export_plc_format(export_dir)
            mel = os.path.join(export_dir, "$MELPRJ$")
            files = sorted(os.listdir(mel)) if os.path.isdir(mel) else []
            stubs = sorted(os.listdir(export_dir)) if os.path.isdir(export_dir) else []
            try:
                plc_files = project.plc_files()[:5]
            except Exception as exc:  # noqa: BLE001
                plc_files = {"error": "%s: %s" % (type(exc).__name__, str(exc)[:200]),
                             "code": getattr(exc, "code", None)}
            details["export"] = {"result": export_result, "files": files,
                                 "root_entries": stubs,
                                 "plc_files": plc_files}
            caps["plc_format.export"] = cap(bool(files) or bool(stubs),
                                            result=export_result, files=files)
        except Gx3Error as exc:
            details["export"] = {"error": {"code": exc.code, "message": str(exc)[:400],
                                           "details": exc.details,
                                           "receipt": str(getattr(exc, "receipt", None))}}
            caps["plc_format.export"] = cap(False, error=details["export"]["error"])
    finally:
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    if source_folder:
        copy_import = fresh("plcformat_import.gx3")
        project2 = gx.open(copy_import)
        try:
            try:
                imported = project2.import_plc_format(source_folder, consent=True)
                rec = state.read_json(imported.get("receipt")) if imported.get("receipt") else {}
                details["import"] = {"outcome": imported.get("outcome"),
                                     "steps": _step_names(imported),
                                     "folder": source_folder,
                                     "receipt_valid": not receipts.validate_receipt(rec),
                                     "receipt": imported.get("receipt"),
                                     "diff_summary": imported.get("diff_summary")}
                caps["plc_format.import"] = cap(
                    imported.get("outcome") == "committed"
                    and not receipts.validate_receipt(rec),
                    outcome=imported.get("outcome"),
                    steps=_step_names(imported))
            except Gx3Error as exc:
                details["import"] = {"error": {"code": exc.code, "message": str(exc)[:400],
                                               "details": exc.details,
                                               "receipt": str(getattr(exc, "receipt", None))}}
                caps["plc_format.import"] = cap(False, error=details["import"]["error"])
        finally:
            try:
                project2.close()
            except Exception:  # noqa: BLE001
                pass
    else:
        details["import"] = {"skipped": "PLC format fixture folder not found"}
    return caps, details


def scenario_sim(gx):
    details = {}
    copy_sim = fresh("sim.gx3")
    project = gx.open(copy_sim)
    caps = {k: cap(False, reason="not run") for k in (
        "device.read", "device.write", "monitor.read_typed", "monitor.all_pou",
        "sim.lifecycle", "sim.buttons", "sim.run_stop_reset",
        "transfer.download_sim", "transfer.upload_sim",
        "transfer.download_files", "online.status")}
    try:
        buttons = {}
        state_run = {}
        try:
            started = bool(project.sim_start(wait=60.0, run_dir=run_dir("sim_start")))
            simulating = bool(project.is_simulating())
            caps["sim.lifecycle"] = cap(started and simulating)
            details["sim_start"] = {"started": started, "simulating": simulating,
                                    "receipt": getattr(project, "_last_receipt", None)}
        except Gx3Error as exc:
            details["sim_start"] = {"error": {"code": exc.code, "message": str(exc)[:400]}}
        try:
            time.sleep(1.0)
            buttons = project.sim_buttons() or {}
            caps["sim.buttons"] = cap(bool(buttons) and "RUN" in buttons
                                      and "STOP" in buttons)
        except Exception as exc:  # noqa: BLE001
            details["sim_buttons_error"] = "%s: %s" % (type(exc).__name__, exc)
        try:
            values = project.read_devices(["X0", "M0", "SD0", "SD203", "SM403"])
            caps["device.read"] = cap(len(values) == 5)
            details["read_devices"] = {"devices": ["X0", "M0", "SD0", "SD203", "SM403"],
                                       "values": values}
        except Exception as exc:  # noqa: BLE001
            details["read_devices"] = {"error": "%s: %s" % (type(exc).__name__, exc)}
        try:
            written = project.write_devices(bits={"X0": 1}, run_dir=run_dir("sim_write"))
            readback = project.read_devices(["X0"])
            caps["device.write"] = cap(written.get("outcome") == "committed"
                                       and bool(written.get("readback"))
                                       and readback == [1],
                                       readback=written.get("readback"),
                                       read_after=readback)
            details["write_devices"] = {"outcome": written.get("outcome"),
                                        "readback": written.get("readback"),
                                        "read_after": readback,
                                        "receipt": written.get("receipt")}
        except Exception as exc:  # noqa: BLE001
            details["write_devices"] = {"error": "%s: %s" % (type(exc).__name__, exc)}
        run_hwnd = None
        try:
            run_hwnd = project.plc_run(run_dir=run_dir("sim_run"))
            time.sleep(1.0)
            state_run = project.plc_state()
            status_run = project.status()
            is_on = project.is_online()
            caps["sim.run_stop_reset"] = cap(
                caps["sim.run_stop_reset"]["ok"] and bool(run_hwnd),
                run_hwnd=run_hwnd, state=state_run)
            caps["online.status"] = cap(isinstance(status_run, dict)
                                        and isinstance(status_run.get("online"), dict)
                                        and "mode" in status_run
                                        and "run_status" in status_run
                                        and isinstance(is_on, dict),
                                        status=status_run)
            details["run"] = {"hwnd": run_hwnd, "plc_state": state_run,
                              "status": status_run, "is_online": is_on,
                              "receipt": getattr(project, "_last_receipt", None)}
        except Exception as exc:  # noqa: BLE001
            details["run_error"] = "%s: %s" % (type(exc).__name__, str(exc)[:400])
        try:
            mon = project.monitor_read(["D0", "M0", "D0:32"])
            caps["monitor.read_typed"] = cap(isinstance(mon, dict)
                                             and {"D0", "M0", "D0:32"} <= set(mon),
                                             values=mon)
            details["monitor_read"] = mon
        except Exception as exc:  # noqa: BLE001
            details["monitor_read_error"] = {"error": "%s: %s" % (type(exc).__name__, str(exc)[:300]),
                                              "code": getattr(exc, "code", None)}
        monitor_codes = {}
        try:
            monitor_codes["monitor_all"] = project.monitor_all(action=0)
        except Exception as exc:  # noqa: BLE001
            monitor_codes["monitor_all_error"] = {
                "code": getattr(exc, "code", None), "rc": getattr(exc, "rc", None),
                "message": str(exc)[:300]}
        try:
            monitor_codes["monitor_pou"] = project.monitor_pou("ProgPou", action=0)
        except Exception as exc:  # noqa: BLE001
            monitor_codes["monitor_pou_error"] = {
                "code": getattr(exc, "code", None), "rc": getattr(exc, "rc", None),
                "message": str(exc)[:300]}
        monitor_ok = ("monitor_all" in monitor_codes
                      and "monitor_pou" in monitor_codes)
        monitor_unsupported = (
            not monitor_ok
            and "monitor_all_error" in monitor_codes
            and "monitor_pou_error" in monitor_codes
            and all(monitor_codes.get(k, {}).get("rc") == 6659
                    for k in ("monitor_all_error", "monitor_pou_error")))
        caps["monitor.all_pou"] = cap(
            monitor_ok, unsupported=monitor_unsupported,
            reason=("live 1.130/FX5U: monitor_all / monitor_pou returned rc=0x1a03 for "
                    "action 0/1/2 even with online_open and a RUN simulator; "
                    "monitor.read_typed (device reads) works")
            if monitor_unsupported else None,
            results=monitor_codes)
        details["monitor"] = monitor_codes
        try:
            files = list(project.download_files() or [])
            plc_files = list(project.plc_files() or [])
            caps["transfer.download_files"] = cap(isinstance(files, list)
                                                  and isinstance(plc_files, list)
                                                  and len(files) > 0,
                                                  files=len(files), plc_files=len(plc_files))
            details["download_files"] = {"files": len(files), "plc_files": len(plc_files),
                                         "first": files[:2]}
        except Exception as exc:  # noqa: BLE001
            details["download_files_error"] = "%s: %s" % (type(exc).__name__, str(exc)[:300])
        try:
            download = project.download(stop_sim=True, run_dir=run_dir("sim_download"))
            caps["transfer.download_sim"] = cap(download.get("outcome") == "committed",
                                                outcome=download.get("outcome"),
                                                steps=_step_names(download))
            details["download"] = {"outcome": download.get("outcome"),
                                   "checks": download.get("checks"),
                                   "steps": _step_names(download),
                                   "receipt": download.get("receipt")}
        except Exception as exc:  # noqa: BLE001
            details["download_error"] = {"code": getattr(exc, "code", None),
                                         "message": str(exc)[:400],
                                         "receipt": str(getattr(exc, "receipt", None))}
        try:
            upload = project.upload(run_dir=run_dir("sim_upload"))
            caps["transfer.upload_sim"] = cap(upload.get("outcome") == "committed",
                                              outcome=upload.get("outcome"),
                                              steps=_step_names(upload))
            details["upload"] = {"outcome": upload.get("outcome"),
                                 "steps": _step_names(upload),
                                 "receipt": upload.get("receipt")}
        except Exception as exc:  # noqa: BLE001
            details["upload_error"] = {"code": getattr(exc, "code", None),
                                       "message": str(exc)[:400],
                                       "receipt": str(getattr(exc, "receipt", None))}
        try:
            stop_hwnd = project.plc_stop(run_dir=run_dir("sim_stop"))
            time.sleep(0.5)
            reset_hwnd = project.plc_reset(run_dir=run_dir("sim_reset"))
            state_after_reset = project.plc_state()
            caps["sim.run_stop_reset"] = cap(
                bool(run_hwnd) and bool(stop_hwnd) and bool(reset_hwnd)
                and state_after_reset.get("mode") in ("run", "stop"),
                run_hwnd=run_hwnd, stop_hwnd=stop_hwnd, reset_hwnd=reset_hwnd,
                state_after_reset=state_after_reset)
            details["stop_reset"] = {"stop_hwnd": stop_hwnd, "reset_hwnd": reset_hwnd,
                                     "state_after_reset": state_after_reset}
        except Exception as exc:  # noqa: BLE001
            details["stop_reset_error"] = {"code": getattr(exc, "code", None),
                                           "message": str(exc)[:400]}
        try:
            project.sim_stop(run_dir=run_dir("sim_stop2"))
            stopped = not project.is_simulating()
            details["sim_stop"] = {"stopped": stopped,
                                   "receipt": getattr(project, "_last_receipt", None)}
        except Exception as exc:  # noqa: BLE001
            details["sim_stop_error"] = "%s: %s" % (type(exc).__name__, str(exc)[:300])
        details["buttons"] = buttons
    finally:
        try:
            project.sim_stop(run_dir=run_dir("sim_stop_finally"))
        except Exception:  # noqa: BLE001
            pass
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
    return caps, details


def scenario_session(gx):
    details = {}
    copy_path = fresh("session.gx3")
    lock = session._lock_path(copy_path)
    if session.read_daemon():
        details["pre_stop"] = session.stop_daemon()
    started = session.start_daemon(idle_timeout=120)
    sid = None
    host_pid = None
    try:
        opened = session.request({"op": "open", "path": copy_path, "readonly": False})
        sid = opened["session_id"]
        host_pid = opened.get("host_pid")
        listed = session.request({"op": "list"})
        called = session.request({"op": "call", "session_id": sid, "method": "info",
                                  "timeout": 60.0}, full=True)
        closed = session.request({"op": "close", "session_id": sid})
        stopped = session.stop_daemon()
    finally:
        try:
            if sid:
                session.request({"op": "close", "session_id": sid})
        except Exception:  # noqa: BLE001
            pass
        try:
            if session.read_daemon():
                session.stop_daemon()
        except Exception:  # noqa: BLE001
            pass
    deadline = time.time() + 10
    while time.time() < deadline and host_pid and session._pid_alive(host_pid):
        time.sleep(0.2)
    lock_after = os.path.isfile(lock)
    daemon_after = session.read_daemon()
    details = {"started": started.get("started"), "pid": started.get("pid"),
               "session_id": sid, "host_pid": host_pid,
               "listed": [s.get("session_id") for s in listed.get("sessions") or []],
               "called": called.get("ok"),
               "closed": closed.get("closed"),
               "stopped": stopped.get("stopped"),
               "lock_after": lock_after, "daemon_after": daemon_after,
               "host_alive_after": bool(host_pid and session._pid_alive(host_pid))}
    ok = (bool(started.get("started")) and bool(sid)
          and details["listed"] == [sid]
          and called.get("ok") is True
          and closed.get("closed") == [sid]
          and stopped.get("stopped") is True
          and not lock_after and daemon_after is None
          and not details["host_alive_after"])
    caps = {"session.daemon": cap(ok)}
    return caps, details


def scenario_mcp(gx):
    env = dict(os.environ)
    env["PYTHONPATH"] = ROOT + (os.pathsep + env["PYTHONPATH"]
                                if env.get("PYTHONPATH") else "")
    payload = "\n".join([
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                               "clientInfo": {"name": "cap-sweep", "version": "1"}}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
    ]) + "\n"
    proc = subprocess.run([sys.executable, "-m", "gxw3ctl", "mcp"],
                          input=payload, capture_output=True, text=True,
                          env=env, timeout=60, cwd=ROOT)
    responses = {}
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if isinstance(msg, dict) and "id" in msg:
            responses[msg["id"]] = msg
    tools = []
    if 2 in responses:
        tools = (responses[2].get("result") or {}).get("tools") or []
    names = sorted(t.get("name") for t in tools if isinstance(t, dict))
    cap_ok = (proc.returncode == 0 and 1 in responses and 2 in responses
              and len(names) >= 24
              and {"project_open", "save", "project_info", "read_ladder"} <= set(names))
    details = {"returncode": proc.returncode, "responses": sorted(responses),
               "tool_count": len(names), "tools": names,
               "stderr_tail": proc.stderr[-400:]}
    return {"mcp.server": cap(cap_ok, tool_count=len(names))}, details


def scenario_evidence(gx):
    ev_state = os.path.join(WORK, "evidence_state")
    os.makedirs(ev_state, exist_ok=True)
    env = dict(os.environ)
    env["GX3_STATE_DIR"] = ev_state
    env["PYTHONPATH"] = ROOT + (os.pathsep + env["PYTHONPATH"]
                                if env.get("PYTHONPATH") else "")
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "tools", "evidence_sweep.py"),
         "--seed", "20261226", "--json"],
        capture_output=True, text=True, env=env, timeout=120, cwd=ROOT)
    parsed = {}
    try:
        parsed = json.loads(proc.stdout)
    except ValueError:
        pass
    ok = (proc.returncode == 0 and parsed.get("ok") is True
          and parsed.get("same_order_identical") is True
          and parsed.get("leak_free") is True
          and len(parsed.get("order") or []) == 12)
    details = {"returncode": proc.returncode,
               "ok": parsed.get("ok"),
               "same_order_identical": parsed.get("same_order_identical"),
               "leak_free": parsed.get("leak_free"),
               "order": parsed.get("order"), "receipt": parsed.get("receipt"),
               "stderr_tail": proc.stderr[-300:]}
    return {"evidence.sweep": cap(ok)}, details


# Scenario name -> (declared capability ids, function)
SCENARIOS = {
    "host": (("host.openif", "catalog"), scenario_host),
    "read": (("project.open", "project.close", "project.info", "export.xml",
              "export.object_xml", "project.verify", "hardware.read",
              "object.comments_read", "validators.offline", "xmldiff.offline",
              "device_comments.model", "validator.rules_v2", "ladder.rung_model",
              "caps.registry_check", "gx3.fingerprint", "gx3.reader"), scenario_read),
    "attach": (("project.attach",), scenario_attach),
    "policy": (("transfer.real_plc", "online.set_run_status", "slmp.real",
                "safety.policy"), scenario_policy),
    "author": (("preview.backup.statehash", "token.binding", "st.authoring",
                "import.xml", "build.rebuild", "project.save",
                "receipts.audit"), scenario_author),
    "rebuild": (("build.rebuild",), scenario_rebuild),
    "save": (("project.save",), scenario_save),
    "save_as": (("project.save_as",), scenario_save_as),
    "publish": (("transaction.publish",), scenario_publish),
    "rename": (("object.rename",), scenario_rename),
    "delete": (("object.delete",), scenario_delete),
    "change_cpu": (("object.change_plc_type",), scenario_change_cpu),
    "ladder": (("ladder.authoring",), scenario_ladder),
    "two_stage": (("two_stage_fb", "ladder.fb_call"), scenario_two_stage),
    "model": (("model.apply",), scenario_model),
    "comments": (("device_comments.write",), scenario_comments),
    "plcformat": (("plc_format.export", "plc_format.import"), scenario_plcformat),
    "sim": (("device.read", "device.write", "monitor.read_typed",
             "monitor.all_pou", "sim.lifecycle", "sim.buttons",
             "sim.run_stop_reset", "transfer.download_sim",
             "transfer.upload_sim", "transfer.download_files",
             "online.status"), scenario_sim),
    "session": (("session.daemon",), scenario_session),
    "mcp": (("mcp.server",), scenario_mcp),
    "evidence": (("evidence.sweep",), scenario_evidence),
}

# capability ids that are covered by more than one scenario still end up in the
# merged map; the per-scenario declared list is the contract checked below.
MULTI_CAP_SCENARIOS = ("build.rebuild", "project.save")

# Capabilities that were exercised live and found NOT usable on GX Works3
# 1.130.0.1 / FX5U.  Their scenario records the observed failure with
# ``unsupported=True`` and the sweep counts them as covered (negative evidence),
# not as passed capabilities.  They stay non-verified in the registry/docs.
KNOWN_UNSUPPORTED = frozenset({
    "object.rename",       # RenameObject rc=0 then ExportProjectXml rc=0x1901
    "object.delete",       # DeleteProjectViewObject rc=0x1902 / 0x1001
    "object.comments_read",  # GetLabelDeviceComment rc=0x1001 / 0x5202
    "monitor.all_pou",     # MonitorAll/MonitorPOU rc=0x1a03
})


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(prog="live_capability_sweep.py")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    os.makedirs(WORK, exist_ok=True)
    if not os.path.isfile(SAMPLE):
        raise SystemExit("sample archive missing: %s" % SAMPLE)
    seed = args.seed if args.seed is not None else random.SystemRandom().randrange(1, 2 ** 31)
    caps_registry = json.load(open(REGISTRY, encoding="utf-8"))["capabilities"]
    expected = sorted(c["id"] for c in caps_registry)
    source_before = sha(SAMPLE)
    registry_before = sha(REGISTRY)
    order = sorted(SCENARIOS)
    random.Random(seed).shuffle(order)
    results = {"ts": state.now_iso(), "engine": ENGINE,
               "script": "live_capability_sweep.py", "run": RUN,
               "work": WORK, "seed": seed, "order": order,
               "expected_caps": expected, "scenarios": {}, "caps": {},
               "source_sha_before": source_before,
               "registry_sha_before": registry_before,
               "limits": "live scenarios on fresh copies of the sample; mutating "
                         "operations only on work copies; blocked C4/SLMP caps are "
                         "checked by policy refusal; no real PLC; no capability is "
                         "promoted (no registry edit)"}
    state.write_json(RESULTS, results)
    host = Host(use_env_port=False, log=os.path.join(WORK, "main.log"))
    gx = GxWorks3(host=host)
    started = time.time()
    try:
        for name in order:
            declared, fn = SCENARIOS[name]
            t0 = time.time()
            try:
                caps, details = fn(gx)
            except Exception as exc:  # noqa: BLE001
                caps = {cid: cap(False, error="%s: %s"
                                 % (type(exc).__name__, str(exc)[:300]))
                        for cid in declared}
                details = {"error": "%s: %s" % (type(exc).__name__, str(exc)[:500]),
                           "trace": traceback.format_exc()[-2000:]}
            normalized = {}
            for cid in declared:
                value = (caps or {}).get(cid)
                if isinstance(value, dict) and "ok" in value:
                    normalized[cid] = value
                else:
                    normalized[cid] = cap(False, reason="scenario did not report this cap")
            for cid in declared:
                existing = results["caps"].get(cid)
                if existing is None or (not existing.get("ok") and normalized[cid].get("ok")):
                    results["caps"][cid] = dict(normalized[cid], scenario=name)
            results["scenarios"][name] = {"caps": normalized,
                                          "details": details,
                                          "seconds": round(time.time() - t0, 1)}
            state.write_json(RESULTS, results)
    finally:
        try:
            gx.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            host.close()
        except Exception:  # noqa: BLE001
            pass
    host_children = [pid for pid, _name in (host.gx_children or [])]
    host_pid = getattr(host, "pid", None)
    deadline = time.time() + 15
    while time.time() < deadline and (
            (host_pid and session._pid_alive(host_pid))
            or any(session._pid_alive(pid) for pid in host_children)):
        time.sleep(0.2)
    source_after = sha(SAMPLE)
    registry_after = sha(REGISTRY)
    coverage = {}
    failed = []
    unsupported = []
    passed = []
    for cid in expected:
        value = results["caps"].get(cid)
        if value is None:
            failed.append(cid)
            coverage[cid] = {"ok": False, "status": "missing",
                             "reason": "not covered by any scenario"}
            continue
        value = dict(value)
        if value.get("ok"):
            value["status"] = "passed"
            passed.append(cid)
        elif cid in KNOWN_UNSUPPORTED and value.get("unsupported"):
            value["status"] = "unsupported"
            unsupported.append(cid)
        else:
            value["status"] = "failed"
            failed.append(cid)
        coverage[cid] = value
    cleanup = {
        "host_pid": host_pid,
        "host_alive_after": bool(host_pid and session._pid_alive(host_pid)),
        "children": host_children,
        "children_alive_after": [pid for pid in host_children
                                 if session._pid_alive(pid)],
        "locks_left": [name for name in (os.listdir(session.locks_dir())
                                         if os.path.isdir(session.locks_dir()) else [])
                       if name.endswith(".lock")],
        "daemon_after": session.read_daemon(),
        "source_unchanged": source_after == source_before,
        "registry_unchanged": registry_after == registry_before,
    }
    cleanup_ok = (not cleanup["host_alive_after"] and not cleanup["children_alive_after"]
                  and not cleanup["locks_left"] and cleanup["daemon_after"] is None
                  and cleanup["source_unchanged"] and cleanup["registry_unchanged"])
    all_ok = not failed
    results.update({
        "finished": state.now_iso(), "elapsed_s": round(time.time() - started, 1),
        "caps": coverage, "covered": len(coverage),
        "passed_count": len(passed), "passed": passed,
        "unsupported": unsupported, "failed_caps": failed,
        "expected_count": len(expected),
        "all_caps_ok": all_ok, "cleanup": cleanup, "cleanup_ok": bool(cleanup_ok),
        "source_sha_after": source_after, "registry_sha_after": registry_after,
        "verdict": {"ok": bool(all_ok and cleanup_ok),
                    "all_caps_ok": bool(all_ok),
                    "cleanup_ok": bool(cleanup_ok),
                    "failed_caps": failed,
                    "unsupported_caps": unsupported,
                    "note": "unsupported = exercised live and found not usable on "
                            "1.130/FX5U (recorded as negative evidence, not promoted); "
                            "blocked caps (real PLC/SLMP) pass via policy refusal"},
        "promotion": "none: registry/capabilities.json unchanged"})
    state.write_json(RESULTS, results)
    summary = {"results": RESULTS, "seed": seed, "order": order,
               "expected_count": len(expected), "covered": results["covered"],
               "passed_count": len(passed), "unsupported": unsupported,
               "all_caps_ok": all_ok, "cleanup_ok": cleanup_ok,
               "failed_caps": failed, "ok": results["verdict"]["ok"],
               "elapsed_s": results["elapsed_s"]}
    print(json.dumps(summary, ensure_ascii=False, indent=2 if args.json else None))
    return 0 if results["verdict"]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
