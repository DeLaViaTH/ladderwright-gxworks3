"""Structured error model, envelope helpers and exit codes (U-03).

Every failure surfaced by the tool layer is a :class:`Gx3Error` carrying a
stable ``code``, an optional GX Works3 return code (``gx_code``), the stage
where it happened, a remediation hint and the process exit code.

Exit codes (upgrade-proposal v2.1 §4.2I):

    0    ok
    1    software / host failure (unexpected, receipt write failure, host death)
    2    invalid input / policy refused / not executed
    3    executed but verification failed (checks, cold reopen, publish)
    124  timeout
    255  host unreachable
"""
from __future__ import annotations

import json

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_REFUSED = 2
EXIT_VERIFY = 3
EXIT_TIMEOUT = 124
EXIT_HOST_UNREACHABLE = 255

VERSION = "0.2.0"
PROTOCOL = 1
HASH_ALGO = "gxw3.file/1"

OUTCOMES = ("preview", "no_op", "aborted", "rejected", "saved_unverified",
            "committed", "rolled_back", "outcome_unknown")
LEAVE_VALUES = (True, False, "unknown")
APPROVAL_VALUES = ("not_applicable", "invalid", "expired", "replayed", "approved_external")

# ---------------------------------------------------------------------------
# Internal error catalog: code -> {exit_code, stage, message, remediation,
# retriable}.  GX codes are mapped through GX_CATALOG below.
# ---------------------------------------------------------------------------
INTERNAL = {
    "INVALID_INPUT": (EXIT_REFUSED, "input", "invalid input", "fix the arguments and retry"),
    "UNKNOWN_COMMAND": (EXIT_REFUSED, "input", "unknown command", "see `gxw3ctl --help`"),
    "POLICY_REFUSED": (EXIT_REFUSED, "policy", "refused by safety policy", "see the policy reason"),
    "REAL_PLC_DISABLED": (EXIT_REFUSED, "policy",
                          "real-PLC operations are hard-disabled (C4 off in M0-M2)",
                          "use GX Simulator3 on a project copy; real PLC needs a bench plus a "
                          "separate trust boundary and is not available in this build"),
    "ATTACH_NOT_ALLOWED": (EXIT_REFUSED, "policy",
                           "GX3_ATTACH / AttachProject is not allowed for a mutating operation",
                           "mutate a copy with a hidden project (open with ui=2); attach is "
                           "read-only for inspection"),
    "ATTACH_EDIT_UNSUPPORTED": (EXIT_REFUSED, "policy",
                                "attached projects are read-only",
                                "close the GUI project and mutate a copy instead"),
    "READONLY_PROJECT": (EXIT_REFUSED, "policy",
                         "project was opened read-only", "open a writable copy"),
    "SIMULATOR_FOREIGN": (EXIT_REFUSED, "policy",
                          "GX Simulator3 is running but was not started by this invocation",
                          "stop the existing simulation; run against a project started here"),
    "SIMULATOR_NOT_RUNNING": (EXIT_REFUSED, "policy",
                              "GX Simulator3 is not running for this project",
                              "start the simulator first (sim_start / sim-test)"),
    "UNKNOWN_TARGET": (EXIT_REFUSED, "policy",
                       "target classification is unknown; write refused",
                       "use a hidden project copy with its own simulator"),
    "DEVICE_NOT_ALLOWED": (EXIT_REFUSED, "policy",
                           "device is outside the simulator write allowlist",
                           "write only X/Y/M/B/L/SM/D/W/R/SD devices on a simulator"),
    "GUI_FALLBACK_REQUIRED": (EXIT_REFUSED, "policy",
                              "this GUI path needs an explicit --allow-gui-fallback opt-in",
                              "pass --allow-gui-fallback when GUI automation is intended"),
    "WINDOW_LAYOUT_VIOLATION": (EXIT_REFUSED, "policy",
                                "a window-layout change was detected (C-1)",
                                "never minimize/resize/move GX Works3 or GX Simulator3 windows"),
    "PATH_NOT_ALLOWED": (EXIT_REFUSED, "preflight",
                         "path is not allowed (network / OneDrive / \\\\?\\ form)",
                         "use a local, non-OneDrive .gx3 path"),
    "PROJECT_LOCKED": (EXIT_REFUSED, "preflight",
                       "project is locked by another writer",
                       "close the other GX Works3 session or wait"),
    "PROJECT_LOCKED_BY_USER": (EXIT_REFUSED, "preflight",
                               "project is open in GX Works3 / locked",
                               "close the GUI project, or work on a copy"),
    "SESSION_TARGET_MISMATCH": (EXIT_REFUSED, "session",
                                "requested target does not match the session binding",
                                "open a session for the target project / simulator; a "
                                "session id is bound to one target and never to a real PLC"),
    "SESSION_ERROR": (EXIT_FAILURE, "session",
                      "unexpected error inside the session daemon",
                      "inspect the daemon log and the session state; do not retry blindly"),
    "PROJECT_EXISTS": (EXIT_REFUSED, "preflight",
                       "target project already exists",
                       "use a new path or pass overwrite=True"),
    "BACKUP_FAILED": (EXIT_REFUSED, "preflight",
                      "backup could not be written; mutation aborted before any host call",
                      "check disk space, permissions and the state dir"),
    "RECEIPT_INVALID": (EXIT_FAILURE, "receipt",
                        "receipt failed schema validation", "report this as a tool bug"),
    "RECEIPT_IMMUTABLE": (EXIT_FAILURE, "receipt",
                          "receipt already exists for this run_id",
                          "start a new run_id"),
    "RECEIPT_WRITE_FAILED": (EXIT_FAILURE, "receipt",
                             "receipt could not be written after the mutation",
                             "the mutation may have completed; inspect the envelope and recover"),
    "STATE_DRIFT": (EXIT_VERIFY, "preflight",
                    "project changed between preview and apply",
                    "create a new preview"),
    "NO_OP_IMPORT": (EXIT_VERIFY, "verify",
                     "import succeeded but the project content did not change",
                     "check the payload and expected readback"),
    "NO_CHANGE": (EXIT_VERIFY, "preview",
                  "payload produces no change", "nothing to apply"),
    "PROGRAM_NOT_CREATED": (EXIT_VERIFY, "verify",
                            "expected POU/program is missing after import",
                            "check the payload and the import result"),
    "COMMENT_COUNT_UNCHANGED": (EXIT_VERIFY, "verify",
                                "device comment count did not change as expected",
                                "check the device comment list payload"),
    "COMMENT_ENTRY_LOST": (EXIT_VERIFY, "verify",
                           "an existing device comment disappeared after import",
                           "restore the backup and merge the full comment list"),
    "BODY_NOT_FOUND": (EXIT_VERIFY, "verify",
                       "expected POU body is empty/missing after import",
                       "check the payload language and body"),
    "READBACK_MISMATCH": (EXIT_VERIFY, "verify",
                          "readback does not match what was written",
                          "re-read the devices; do not retry blindly"),
    "VERIFY_FAILED": (EXIT_VERIFY, "verify", "post-import verification failed",
                      "inspect the checks and the exported diff"),
    "VALIDATION_FAILED": (EXIT_REFUSED, "validate",
                          "offline validation reported errors",
                          "fix the findings before importing"),
    "COLD_REOPEN_FAILED": (EXIT_VERIFY, "cold_reopen",
                           "saved project could not be re-opened and verified",
                           "outcome=saved_unverified; restore the backup if needed"),
    "OFFLINE_FINGERPRINT_FAILED": (EXIT_VERIFY, "fingerprint",
                                   "offline .gx3 fingerprint could not be computed",
                                   "check the file is a valid .gx3 archive"),
    "GX_IMPORT_ERRORS": (EXIT_VERIFY, "import",
                         "the import reported errors; rebuild/save were not attempted",
                         "fix the payload and retry on a fresh copy"),
    "GX_BUILD_ERRORS": (EXIT_VERIFY, "rebuild",
                        "the rebuild reported errors; save was not attempted",
                        "inspect the build errors and fix the source"),
    "UNKNOWN_GX_CODE": (EXIT_FAILURE, "host",
                        "unrecognised GX Works3 return code; call error_message",
                        "record the code and operation; do not treat it as success"),
    "HOST_VERSION_MISMATCH": (EXIT_REFUSED, "host",
                              "host protocol / exe sha256 does not match the pinned value",
                              "rebuild/install the host, or update the pin after review"),
    "HOST_UNAVAILABLE": (EXIT_HOST_UNREACHABLE, "host",
                         "GX host process could not be started or reached",
                         "run doctor; check bin/Gxw3Host.exe and integrity level"),
    "HOST_TIMEOUT": (EXIT_TIMEOUT, "host",
                     "a host call timed out", "inspect GX Works3; recover before retrying"),
    "OUTCOME_UNKNOWN": (EXIT_FAILURE, "host",
                        "the host died or timed out during a mutating call; outcome is unknown",
                        "do not auto-retry; inspect the file sha and run recover"),
    "GUI_TARGET_MISMATCH": (EXIT_REFUSED, "gui",
                            "simulator window/button did not match the bound target",
                            "make sure the expected GX Simulator3 window is the one bound"),
    "GUI_BUTTON_UNAVAILABLE": (EXIT_REFUSED, "gui",
                               "simulator button is missing or disabled",
                               "wait for the simulator window to finish loading"),
    "DEVICE_NOT_COMMENTABLE": (EXIT_REFUSED, "validate",
                               "device cannot carry a device comment (Z/index register)",
                               "remove the device from the comment list"),
    "TOKEN_INVALID": (EXIT_REFUSED, "token", "preview token is invalid",
                      "create a new preview"),
    "TOKEN_EXPIRED": (EXIT_REFUSED, "token", "preview token expired",
                      "create a new preview"),
    "TOKEN_REPLAYED": (EXIT_REFUSED, "token",
                       "preview token was already applied (used to the end)",
                       "create a new preview and token; an APPLIED token cannot "
                       "be reused"),
    "TOKEN_KIND_MISMATCH": (EXIT_REFUSED, "token", "token was issued for a different operation",
                            "create a preview for this operation"),
    "TOKEN_TARGET_MISMATCH": (EXIT_REFUSED, "token", "token was issued for a different target",
                              "create a preview for this target"),
    "TOKEN_STATE_MISMATCH": (EXIT_REFUSED, "token", "project state drifted from the preview",
                              "create a new preview"),
    "NOT_FOUND": (EXIT_REFUSED, "input", "requested object does not exist", "check the id/path"),
    "GX3_SCHEMA_UNSUPPORTED": (EXIT_REFUSED, "offline",
                               "unknown .gx3 schema / archive layout",
                               "use a synthetic fixture or capture a new schema"),
    "PUBLISH_REFUSED": (EXIT_REFUSED, "publish",
                        "publish preconditions failed", "verify the run copy first"),
}

# ---------------------------------------------------------------------------
# GX Works3 return codes (Appendix A).  Values are best-effort seed data:
# entries tagged "A" are author-reported on other versions and must be
# verified on 1.130 before being relied on; unknown codes still fail closed.
# Key = (op-prefix or "*", code).
# ---------------------------------------------------------------------------
GX_CATALOG = {
    ("*", 0x1001): ("GX_GENERIC_FAILURE", "generic failure; context dependent",
                    "inspect the operation; SetPlcRunStatus/download write modes are unsupported"),
    ("*", 0x1004): ("GX_HOST_TIMEOUT", "hidden GX Works3 timeout/crash",
                    "check integrity level and ASCII host path; run doctor"),
    ("download", 0x1023): ("GX_CPU_RUNNING", "download while the CPU is RUN",
                           "STOP the simulator (simui) or use --no-stop only when already stopped"),
    ("read", 0x1026): ("GX_ALREADY_SIMULATING", "simulator already running",
                       "poll is_simulating; reuse the owned simulator"),
    ("*", 0x1026): ("GX_ALREADY_SIMULATING", "already simulating", "poll is_simulating"),
    # Live GX Works3 1.130 FX5U: a second View.StartSimulator on the same
    # project returned hr=1 rc=0x1015.  Treat it as the already-running path
    # alongside the older 0x1026 observation.
    ("sim_start", 0x1015): ("GX_ALREADY_SIMULATING", "simulator already running",
                            "poll is_simulating; reuse the owned simulator"),
    ("download", 0x1800): ("GX_MEMCARD_IN_LIST", "download list contains the MEMCARD entry",
                           "filter file_type 11 / drive 2 from the list"),
    ("export", 0x1901): ("GX_EXPORT_WARNING",
                         "ExportProjectXml returned a MELSOFT application error "
                         "(error_message 0x1901: 'A MELSOFT application error has occurred. "
                         "Please restart.'); live 1.130/FX5U after a failed import state (E2c) "
                         "and after RenameObject (capability sweep 20261226T232659) the file was "
                         "not usable/absent",
                         "restart GX Works3 / reopen a fresh hidden host; do not reuse the "
                         "in-memory project state"),
    ("*", 0x1901): ("GX_APP_ERROR",
                    "MELSOFT application error (restart), code 0x1901",
                    "restart GX Works3 / reopen a fresh hidden host"),
    ("delete_object", 0x1902): ("GX_APP_ERROR",
                                 "DeleteProjectViewObject returned a MELSOFT application error "
                                 "(0x1902); live 1.130/FX5U sweep 20261226T232659: an imported "
                                 "ST FB could not be deleted (object types 1/8 gave 0x1902, others "
                                 "0x1001); object.delete is not usable on this build",
                                 "restart GX Works3; do not rely on delete-object on 1.130/FX5U"),
    ("*", 0x1902): ("GX_APP_ERROR", "MELSOFT application error (restart), code 0x1902",
                    "restart GX Works3 / reopen a fresh hidden host"),
    ("import", 0x1903): ("GX_IMPORT_FAILED", "import failed (hr=0x1903). On 1.130/FX5U the live "
                         "trigger was a malformed payload (comment inside a rung); E1 showed a fresh "
                         "project WITHOUT PRM imports a valid payload with 0 errors",
                         "validate the payload (`validate --xml`); do not assume missing PRM; verify readback"),
    ("build", 0x1AA4): ("GX_BUILD_FAILED", "BuildProject failed after XML import",
                        "prefer RebuildProject(2,1); read errors/warnings"),
    ("rebuild", 0x1AA0): ("GX_REBUILD_FAILED",
                          "RebuildProject returned 0x1AA0 with errors>0 — program conversion failed; "
                          "read errors/warnings (live 1.130/FX5U, U-19 probe: a label/pin named like a "
                          "ladder instruction mnemonic, SUM and SEL confirmed; renaming the label committed)",
                          "read the rebuild errors/warnings; rename labels/pins that match a ladder "
                          "instruction mnemonic (validators label check); retry on a fresh copy"),
    ("rebuild", 0x1AA6): ("GX_REBUILD_TYPE", "RebuildProject type 1 on an unconverted project",
                          "use RebuildProject(2,1)"),
    ("export_plc_format", 0x5202): ("GX_UNCONVERTED", "project is not converted",
                                    "rebuild before exporting PLC format data"),
    ("import", 0x6403): ("GX_IMPORT_CANCELED", "ImportCanceled (importErrors=136 possible)",
                         "check the import payload: FBCALL/comment rows/FB instance in ladder list"),
    ("*", 0x6403): ("GX_IMPORT_CANCELED", "ImportCanceled", "check the import payload"),
    ("import", 0x6405): ("GX_IMPORT_HEADER_MISSING", "missing fileHeader/contentHeader",
                         "use the exported template structure"),
    ("import", 0x8200): ("GX_DEVICE_COMMENT_REJECTED", "device comment rejected (e.g. Z0)",
                         "validate unsupported devices before import"),
    ("*", 0x01808201): ("GX_LINK_DOWN",
                        "Open Interface link is down (live G36: observed right after "
                        "a simulator RESET click; the link returns by itself)",
                        "wait for is_online to report true (about 1 s) and retry the "
                        "read; a read is idempotent and must not be treated as an "
                        "unknown outcome"),
    ("*", 0x2C039001): ("GX_RUN_STATUS_UNAVAILABLE", "GetPlcRunStatus failed on FX5U simulator",
                        "read SD203/SM403 instead"),
    ("import", 0xA00E): ("GX_PRM_CPU_MISMATCH", "PRM belongs to a different CPU",
                         "match CPU before importing PRM"),
    ("*", 0x1102103F): ("GX_RETAIN_NOT_LATCHED", "retentive device not latched",
                        "assign a latched device or remove retain"),
    ("*", 0x11021044): ("GX_FB_ARRAY_TIMER", "FB array contains a timer/edge FB",
                        "declare one instance per object"),
    ("*", 0x22012001): ("GX_DUPLICATE_COIL", "duplicated coil", "use one OUT per BOOL"),
    ("*", 0x2201201C): ("GX_DUPLICATE_COIL_2", "duplicated coil (check)", "use one OUT per BOOL"),
    ("*", 0x6820): ("GX_REBUILD_REQUIRED", "new project must be rebuilt", "rebuild before export"),
    ("*", 0x6821): ("GX_REBUILD_REQUIRED", "project must be rebuilt", "rebuild before further use"),
    ("*", 0x110E1A32): ("GX_INACCESSIBLE_LABEL", "inaccessible label",
                        "check label rules / scope"),
}


class Gx3Error(RuntimeError):
    """Structured tool error."""

    def __init__(self, code, message=None, *, stage="", remediation="", exit_code=None,
                 details=None, gx_code=None, retriable=False, op=None,
                 outcome=None, checks=None, steps=None, receipt=None):
        self.code = str(code)
        self.stage = stage
        self.remediation = remediation
        self.details = details or {}
        self.gx_code = gx_code
        self.retriable = bool(retriable)
        self.op = op
        self.outcome = outcome
        self.checks = checks or []
        self.steps = steps or []
        self.receipt = receipt
        info = INTERNAL.get(self.code)
        if info is not None:
            self.exit_code = exit_code if exit_code is not None else info[0]
            self.stage = stage or info[1]
            message = message or info[2]
            self.remediation = remediation or info[3]
        else:
            self.exit_code = exit_code if exit_code is not None else EXIT_FAILURE
            self.stage = stage or "host"
            message = message or self.code
            self.remediation = remediation or ""
        self.message = message
        super().__init__(self.format())

    def format(self):
        text = self.message or self.code
        if self.code not in text:
            text = "%s: %s" % (self.code, text)
        if self.gx_code is not None and "%s" % self.gx_code not in text:
            text += " [%s]" % format_hex_code(self.gx_code)
        if self.remediation:
            text += " — " + self.remediation
        return text

    def to_dict(self):
        data = {
            "code": self.code,
            "gx_code": format_hex_code(self.gx_code) if self.gx_code is not None else None,
            "stage": self.stage,
            "message": self.message,
            "remediation": self.remediation,
            "retriable": self.retriable,
            "details": self.details,
        }
        return data


def format_hex_code(code):
    try:
        return "0x%08X" % (int(code) & 0xFFFFFFFF)
    except (TypeError, ValueError):
        return str(code)


def lookup_gx(op, rc):
    """Return the catalog entry ``(code, name, meaning, fix)`` or None."""
    op_text = (op or "").lower()
    for (prefix, code), (name, meaning, fix) in GX_CATALOG.items():
        if int(code) != int(rc):
            continue
        if prefix != "*" and op_text.startswith(prefix):
            return (code, name, meaning, fix)
    for (prefix, code), (name, meaning, fix) in GX_CATALOG.items():
        if prefix == "*" and int(code) == int(rc):
            return (code, name, meaning, fix)
    return None


def error_for_gx(op, rc, hr=0, data=None):
    """Build a :class:`Gx3Error` for a GX Works3 return code."""
    entry = lookup_gx(op, rc)
    gx_hex = format_hex_code(rc)
    if entry is None:
        return Gx3Error("UNKNOWN_GX_CODE", "unrecognised GX code %s for %s" % (gx_hex, op),
                        stage="host", gx_code=rc, op=op,
                        details={"rc": rc, "hr": hr, "data": data},
                        remediation="record the code and operation; run error_message/doctor")
    _number, code, meaning, fix = entry
    exit_code = EXIT_VERIFY if code in ("GX_IMPORT_CANCELED", "GX_IMPORT_FAILED",
                                        "GX_BUILD_FAILED", "GX_REBUILD_FAILED") else EXIT_FAILURE
    if code in ("GX_ALREADY_SIMULATING", "GX_CPU_RUNNING", "GX_PRM_CPU_MISMATCH"):
        exit_code = EXIT_REFUSED
    return Gx3Error(code, "%s (%s): %s" % (op, gx_hex, meaning), stage="host",
                    remediation=fix, exit_code=exit_code, details={"rc": rc, "hr": hr,
                                                                   "data": data},
                    gx_code=rc, op=op)


def check_data_errors(op, data):
    """Return (errors, data) for a host response; raise on a non-zero count."""
    data = data or {}
    if "errors" in data:
        try:
            errors = int(data.get("errors") or 0)
        except (TypeError, ValueError):
            errors = 1
        return errors
    return 0


def exit_code_for(exc):
    if isinstance(exc, Gx3Error):
        return exc.exit_code
    return EXIT_FAILURE


def envelope(ok, command, data=None, checks=None, warnings=None, steps=None,
             receipt=None, error=None):
    """Build the single JSON envelope (proposal §4.2I)."""
    return {
        "ok": bool(ok),
        "command": command,
        "data": data if data is not None else {},
        "checks": list(checks or []),
        "warnings": list(warnings or []),
        "steps": list(steps or []),
        "receipt": receipt,
        "error": error,
    }


def dumps(value):
    return json.dumps(value, ensure_ascii=False, indent=1, default=str)
