"""Safety policy: confirm levels, target rules and refusals (U-04, v2.1).

Levels (proposal §3.3):

* **C0 READ** — read/export/validate/diff, device read.
* **C1 MUTATE_COPY** — edit a hidden project copy.
* **C2 MUTATE_PROJECT** — write the original file / explicit publish / object ops.
* **C3 SIM_WRITE** — write GX Simulator3 (must be owned by this invocation).
* **C4 REAL_PLC** — hard-disabled for M0-M2 (``REAL_PLC_DISABLED``).
* **C5 GUI_FALLBACK** — clicking inside GX windows; ``simui`` is an allowed path
  (BM_CLICK only, no window-layout change); any *new* GUI/UIA path needs
  ``--allow-gui-fallback``.

Nothing in this module is an authorization: flags/artifacts are accident guards
that the same account can forge (proposal §3.7).

Recorded E0 decisions (U-00 acceptance: decision recorded in registry/policy;
machine record ``registry/decisions.json``, checked by ``tests/test_e0_decisions.py``
and evidence in ``docs/experiments/E0.md``):

* **E0b — commit oracle.** ``committed`` requires save + cold reopen in a fresh
  hidden host with the semantic export diff equal.  Raw XML export bytes drift
  (10-char noise) and are never the comparison oracle; verification uses the
  semantic diff + canonical hash + offline fingerprint, and the fingerprint
  accepts 1.130 archives without ``ConvertData/Progress.txt`` (level
  ``zip_config_progress_stdb``).
* **E0d — visible-GUI coexistence.** Keep the hidden-host (``ui=2``) copy-first
  default.  A visible GX Works3 GUI project A (its own visible GX process) and
  a hidden-host copy B on a different project file coexist as separate host and
  GX processes: B has no visible window, the foreground window and A's window
  rects/titles do not change, A stays usable, and neither instance uses
  ``AttachProject``.  ``GX3_ATTACH`` is read-only attach and C1/C2 mutations on
  attached/``GX3_ATTACH`` projects are refused ``ATTACH_NOT_ALLOWED``; a project
  file locked by another process is refused ``PROJECT_LOCKED_BY_USER`` before
  any open (``allow_locked`` is the explicit opt-out).  GX Works3 /
  GX Simulator3 windows are never minimized, moved or resized (C-1).
"""
from __future__ import annotations

import os
from collections import namedtuple

from .errors import EXIT_REFUSED, Gx3Error
from . import state

OpPolicy = namedtuple("OpPolicy", "level mutating target_rule gui needs_consent")

GUARD = "accident guard under the same Windows account; not an authorization"


def _p(level, mutating, target_rule, gui=False, needs_consent=False):
    return OpPolicy(level, mutating, target_rule, gui, needs_consent)


POLICIES = {
    # --- C0 read ---------------------------------------------------------
    "info": _p("C0", False, "host"),
    "catalog": _p("C0", False, "host"),
    "find_cpu": _p("C0", False, "host"),
    "catalog_languages": _p("C0", False, "host"),
    "ping": _p("C0", False, "host"),
    "offset": _p("C0", False, "host"),
    "plc_type": _p("C0", False, "project"),
    "flags": _p("C0", False, "project"),
    "pous": _p("C0", False, "project"),
    "global_labels": _p("C0", False, "project"),
    "sdts": _p("C0", False, "project"),
    "export_xml": _p("C0", False, "project"),
    "export_xml_text": _p("C0", False, "project"),
    "export_snapshot": _p("C0", False, "project"),
    "is_compiled": _p("C0", False, "project"),
    "is_modified": _p("C0", False, "project"),
    "export_object_xml": _p("C0", False, "project"),
    "read_st": _p("C0", False, "project"),
    "read_ladder": _p("C0", False, "project"),
    "validate": _p("C0", False, "project"),
    "validate_export": _p("C0", False, "offline"),
    "diff_exports": _p("C0", False, "offline"),
    "diff_xml": _p("C0", False, "offline"),
    "pou_info": _p("C0", False, "project"),
    "read_devices": _p("C0", False, "simulator_or_online"),
    "plc_state": _p("C0", False, "simulator_or_online"),
    "read_typed": _p("C0", False, "simulator_or_online"),
    "monitor_read": _p("C0", False, "simulator_or_online"),
    "monitor_all": _p("C0", False, "simulator_or_online"),
    "monitor_pou": _p("C0", False, "simulator_or_online"),
    "is_online": _p("C0", False, "project"),
    "is_simulating": _p("C0", False, "project"),
    "sim_state": _p("C0", False, "project"),
    "plc_mode": _p("C0", False, "project"),
    "plc_run_status": _p("C0", False, "project"),
    "download_files": _p("C0", False, "project"),
    "plc_files": _p("C0", False, "project"),
    "hardware": _p("C0", False, "project"),
    "status": _p("C0", False, "project"),
    "error_message": _p("C0", False, "host"),
    "comments": _p("C0", False, "project"),
    "verify": _p("C0", False, "project"),
    "attach": _p("C0", False, "project"),
    "attach_info": _p("C0", False, "project"),
    "open": _p("C0", False, "project"),
    "close": _p("C0", False, "project"),
    "sim_buttons": _p("C0", False, "gui"),
    "caps": _p("C0", False, "offline"),
    "caps_check": _p("C0", False, "offline"),
    "doctor": _p("C0", False, "offline"),
    "selftest": _p("C0", False, "offline"),
    "selftest_registry": _p("C0", False, "offline"),
    "evidence": _p("C0", False, "offline"),
    "session_list": _p("C0", False, "offline"),
    "session_status": _p("C0", False, "offline"),
    "fingerprint": _p("C0", False, "offline"),
    "gx3_read": _p("C0", False, "offline"),
    "check_docs": _p("C0", False, "offline"),
    # --- C1 mutate copy ---------------------------------------------------
    "create": _p("C1", True, "project_file_new"),
    "import_xml": _p("C1", True, "project"),
    "apply_xml": _p("C1", True, "project"),
    "write_st": _p("C1", True, "project"),
    "write_ladder": _p("C1", True, "project"),
    "edit_ladder": _p("C1", True, "project"),
    "add_st_pou": _p("C1", True, "project"),
    # U-19 two-stage helper: add_st_pou (declaration) then edit_ladder (caller)
    # with allow_fb_call=True, both already classified C1/project; never publishes.
    "add_st_pou_with_caller": _p("C1", True, "project"),
    "add_ladder_pou": _p("C1", True, "project"),
    "apply_model": _p("C1", True, "project"),
    "apply_comments": _p("C1", True, "project"),
    "build": _p("C1", True, "project"),
    "rebuild": _p("C1", True, "project"),
    "save": _p("C1", True, "project"),
    "save_as": _p("C1", True, "project_file_new"),
    "export_plc_format": _p("C0", False, "project"),
    # --- C2 mutate project (explicit consent required) --------------------
    "publish": _p("C2", True, "project_file_original", needs_consent=True),
    "restore": _p("C2", True, "project_file_original", needs_consent=True),
    "save_as_overwrite": _p("C2", True, "project_file_original", needs_consent=True),
    "rename_object": _p("C2", True, "project", needs_consent=True),
    "delete_object": _p("C2", True, "project", needs_consent=True),
    "change_plc_type": _p("C2", True, "project", needs_consent=True),
    "import_plc_format": _p("C2", True, "project", needs_consent=True),
    # --- C3 simulator write ------------------------------------------------
    "sim_start": _p("C3", True, "simulator"),
    "sim_stop": _p("C3", True, "simulator_owner"),
    "download": _p("C3", True, "simulator_owner"),
    "upload": _p("C3", True, "simulator_owner"),
    "write_devices": _p("C3", True, "simulator_owner"),
    "stimulate": _p("C3", True, "simulator_owner"),
    "prepare_test_copy": _p("C1", True, "project"),
    # --- C4 real PLC (hard-disabled) ---------------------------------------
    "upload_project": _p("C4", True, "real"),
    "set_run_status": _p("C4", True, "real"),
    "set_status_mode": _p("C4", True, "real"),
    "online_open": _p("C4", True, "real"),
    "online_close": _p("C4", True, "real"),
    "logon": _p("C4", True, "real"),
    "slmp_remote": _p("C4", True, "real"),
    "slmp_read": _p("C4", True, "real"),
    "slmp_write": _p("C4", True, "real"),
    "real_download": _p("C4", True, "real"),
    "real_upload": _p("C4", True, "real"),
    # --- C5 GUI fallback (simui allowed; new GUI/UIA opt-in) ---------------
    "plc_run": _p("C5", True, "simulator_owner", gui=True),
    "plc_stop": _p("C5", True, "simulator_owner", gui=True),
    "plc_reset": _p("C5", True, "simulator_owner", gui=True),
    "simui_click": _p("C5", True, "simulator_owner", gui=True),
    "gui_fallback": _p("C5", True, "simulator_owner", gui=True),
}

# Public Project methods that mutate something.  The op-coverage test checks
# that every one of these names is classified above (P4/P12).
MUTATING_METHODS = (
    "create", "import_xml", "apply_xml", "write_st", "write_ladder", "edit_ladder",
    "add_st_pou", "add_st_pou_with_caller", "add_ladder_pou", "apply_model",
    "apply_comments", "build", "rebuild",
    "save", "save_as", "import_plc_format", "export_plc_format", "publish", "restore",
    "rename_object", "delete_object", "change_plc_type", "download", "upload",
    "upload_project", "write_devices", "stimulate", "sim_start", "sim_stop", "plc_run",
    "plc_stop",
    "plc_reset", "set_run_status", "set_status_mode", "online_open", "online_close",
    "logon",
)

C4_OPS = frozenset(name for name, p in POLICIES.items() if p.level == "C4")


def classify(op):
    policy = POLICIES.get(op)
    if policy is None:
        raise Gx3Error("POLICY_REFUSED", "operation %r has no safety classification" % (op,),
                       stage="policy", exit_code=EXIT_REFUSED)
    return policy


def env_attach_enabled():
    value = os.environ.get("GX3_ATTACH")
    return bool(value) and str(value).strip().lower() not in ("0", "false", "no", "off")


def audit(op, level, target, decision, reason="", *, run_id=None, extra=None,
          actor=None):
    record = {
        "ts": state.now_iso(),
        "actor": actor or os.environ.get("USERNAME") or os.environ.get("USER") or "unknown",
        "op": op,
        "level": level,
        "target": target,
        "decision": decision,
        "reason": reason,
        "run_id": run_id,
        "pid": os.getpid(),
        "guard": GUARD,
    }
    if extra:
        record.update(extra)
    state.append_audit(record)
    return record


def refuse(op, level, target, reason, code="POLICY_REFUSED", *, message=None, run_id=None,
           details=None):
    """Audit a refusal *before* any host call, then raise."""
    audit(op, level, target, "refused", reason, run_id=run_id)
    raise Gx3Error(code, message or reason, stage="policy", exit_code=EXIT_REFUSED,
                   details=dict(details or {}, reason=reason))


def assert_allowed(op, ctx=None, *, consent=False, allow_gui_fallback=None, run_id=None):
    """Enforce the safety policy for one operation.  Returns the OpPolicy."""
    ctx = dict(ctx or {})
    policy = classify(op)
    target = ctx.get("target") or policy.target_rule
    attached = bool(ctx.get("attached"))
    env_attach = ctx.get("env_attach")
    if env_attach is None:
        env_attach = env_attach_enabled()
    readonly = bool(ctx.get("readonly"))
    allow_gui = ctx.get("allow_gui_fallback")
    if allow_gui_fallback is not None:
        allow_gui = allow_gui_fallback

    # C4 is always off in M0-M2: no env, flag or artifact re-enables it.
    if policy.level == "C4":
        audit(op, "C4", target, "disabled", "REAL_PLC_DISABLED", run_id=run_id)
        raise Gx3Error("REAL_PLC_DISABLED",
                       "%s is a real-PLC operation and is hard-disabled in this build" % op,
                       stage="policy", exit_code=EXIT_REFUSED,
                       details={"op": op, "requested_target": target,
                                "note": "C4 stays off until a bench PLC and a separate "
                                        "trust boundary exist"})

    if policy.level in ("C1", "C2") and (attached or env_attach):
        audit(op, policy.level, target, "refused", "ATTACH_NOT_ALLOWED", run_id=run_id)
        raise Gx3Error("ATTACH_NOT_ALLOWED",
                       "%s cannot mutate an attached/GX3_ATTACH project" % op,
                       stage="policy", exit_code=EXIT_REFUSED,
                       details={"op": op, "attached": attached, "env_attach": env_attach})

    if policy.mutating and readonly:
        audit(op, policy.level, target, "refused", "READONLY_PROJECT", run_id=run_id)
        raise Gx3Error("READONLY_PROJECT", "%s refused: project was opened read-only" % op,
                       stage="policy", exit_code=EXIT_REFUSED, details={"op": op})

    if policy.needs_consent and not (consent or ctx.get("consent")):
        audit(op, policy.level, target, "refused", "C2 consent required", run_id=run_id)
        raise Gx3Error("POLICY_REFUSED",
                       "%s is a C2 (original-project) operation and needs explicit consent" % op,
                       stage="policy", exit_code=EXIT_REFUSED,
                       details={"op": op, "level": "C2",
                                "remediation": "pass consent=True / --apply to confirm this "
                                               "explicit write to the original project"})

    if policy.level == "C3" and op != "sim_start":
        if not ctx.get("owner"):
            state_text = ctx.get("sim_state")
            code = "SIMULATOR_FOREIGN" if state_text == "foreign" else "SIMULATOR_NOT_RUNNING"
            audit(op, "C3", target, "refused", code, run_id=run_id)
            raise Gx3Error(code, "%s refused: the simulator is not owned by this invocation" % op,
                           stage="policy", exit_code=EXIT_REFUSED,
                           details={"op": op, "sim_state": state_text})
    if op == "sim_start" and ctx.get("sim_state") == "foreign":
        audit(op, "C3", target, "refused", "SIMULATOR_FOREIGN", run_id=run_id)
        raise Gx3Error("SIMULATOR_FOREIGN",
                       "a GX Simulator3 session is already running but was not started here",
                       stage="policy", exit_code=EXIT_REFUSED, details={"op": op})

    if policy.level == "C5" and op in ("plc_run", "plc_stop", "plc_reset", "simui_click"):
        if not ctx.get("owner"):
            code = "SIMULATOR_FOREIGN" if ctx.get("sim_state") == "foreign" else \
                "SIMULATOR_NOT_RUNNING"
            audit(op, "C5", target, "refused", code, run_id=run_id)
            raise Gx3Error(code, "%s refused: the simulator is not owned by this invocation" % op,
                           stage="policy", exit_code=EXIT_REFUSED,
                           details={"op": op, "sim_state": ctx.get("sim_state")})

    if policy.gui and ops_is_new_gui_path(op, ctx) and not allow_gui:
        audit(op, "C5", target, "refused", "GUI_FALLBACK_REQUIRED", run_id=run_id)
        raise Gx3Error("GUI_FALLBACK_REQUIRED",
                       "%s is a new GUI path; pass --allow-gui-fallback to opt in" % op,
                       stage="policy", exit_code=EXIT_REFUSED, details={"op": op})

    audit(op, policy.level, target, "allowed", "policy", run_id=run_id)
    return policy


def ops_is_new_gui_path(op, ctx):
    """simui RUN/STOP/RESET are the established allowed path; everything else is new."""
    if op in ("plc_run", "plc_stop", "plc_reset", "simui_click"):
        return bool(ctx.get("gui_fallback"))
    return True


def audit_gui_action(op, *, hwnd, label, pid=None, decision="allowed", run_id=None):
    return audit(op, "C5", "simulator", decision, "gui_action:%s hwnd=%s" % (label, hwnd),
                 run_id=run_id,
                 extra={"gui_action": {"action": str(label).lower(), "hwnd": hwnd,
                                       "pid": pid}})
