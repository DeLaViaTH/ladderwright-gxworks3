"""Receipts, checks and the immutable run record (U-06, Appendix B.1).

A receipt is written for every mutating call (including refusals recorded in the
audit log).  It is *evidence under the same Windows account* — the agent can
forge it — so it is an accident/misuse guard, not tamper-proof authorization.
"""
from __future__ import annotations

import os
import time

from .errors import (APPROVAL_VALUES, EXIT_FAILURE, Gx3Error, LEAVE_VALUES, OUTCOMES,
                     VERSION, HASH_ALGO)
from . import state

RECEIPT_SCHEMA = "gxw3.receipt/2"

REQUIRED_TOP = (
    "schema", "run_id", "ts", "tool", "op", "level", "target", "before", "after",
    "payload", "checks", "validations", "diff_summary", "steps", "approval",
    "outcome", "leave_state", "recover_note", "duration_s",
)
REQUIRED_TOOL = ("gxw3ctl", "hash_algo")
REQUIRED_TARGET = ("project_path", "canonical_path", "mode", "kind")
REQUIRED_CHECK = ("name", "want", "got", "ok")


def make_check(name, want, got, ok=None, *, gating=True):
    if ok is None:
        ok = bool(got == want)
    return {"name": name, "want": want, "got": got, "ok": bool(ok),
            "gating": bool(gating)}


def checks_ok(checks):
    """``ok = all(checks)`` with a non-empty list requirement."""
    return bool(checks) and all(bool(c.get("ok")) for c in checks)


def summarize_validations(report):
    if not report:
        return {"ok": True, "counts": {"error": 0, "warning": 0, "info": 0}}
    counts = {"error": 0, "warning": 0, "info": 0}
    for finding in report.get("findings", []):
        sev = finding.get("severity", "info")
        counts[sev] = counts.get(sev, 0) + 1
    return {"ok": bool(report.get("ok", True)), "counts": counts}


def validate_receipt(receipt):
    """Return a list of human-readable schema problems (empty = valid)."""
    problems = []
    if not isinstance(receipt, dict):
        return ["receipt is not an object"]
    for key in REQUIRED_TOP:
        if key not in receipt:
            problems.append("missing field: %s" % key)
    if receipt.get("schema") != RECEIPT_SCHEMA:
        problems.append("schema must be %s" % RECEIPT_SCHEMA)
    if not str(receipt.get("run_id") or "").strip():
        problems.append("run_id is empty")
    if not str(receipt.get("op") or "").strip():
        problems.append("op is empty")
    if receipt.get("outcome") not in OUTCOMES:
        problems.append("unknown outcome: %r" % (receipt.get("outcome"),))
    if receipt.get("approval") not in APPROVAL_VALUES:
        problems.append("unknown approval: %r" % (receipt.get("approval"),))
    level = receipt.get("level")
    if level not in ("C0", "C1", "C2", "C3", "C4", "C5"):
        problems.append("unknown level: %r" % (level,))
    tool = receipt.get("tool")
    if not isinstance(tool, dict):
        problems.append("tool must be an object")
    else:
        for key in REQUIRED_TOOL:
            if key not in tool:
                problems.append("tool missing: %s" % key)
    target = receipt.get("target")
    if not isinstance(target, dict):
        problems.append("target must be an object")
    else:
        for key in REQUIRED_TARGET:
            if key not in target:
                problems.append("target missing: %s" % key)
    checks = receipt.get("checks")
    if not isinstance(checks, list) or not checks:
        problems.append("checks must be a non-empty list")
    else:
        for index, check in enumerate(checks):
            if not isinstance(check, dict):
                problems.append("checks[%d] is not an object" % index)
                continue
            for key in REQUIRED_CHECK:
                if key not in check:
                    problems.append("checks[%d] missing %s" % (index, key))
            if "ok" in check and not isinstance(check["ok"], bool):
                problems.append("checks[%d].ok must be boolean" % index)
            if "gating" in check and not isinstance(check["gating"], bool):
                problems.append("checks[%d].gating must be boolean" % index)
    steps = receipt.get("steps")
    if not isinstance(steps, list):
        problems.append("steps must be a list")
    else:
        for index, step in enumerate(steps):
            if not isinstance(step, dict) or "name" not in step:
                problems.append("steps[%d] missing name" % index)
    leave = receipt.get("leave_state")
    if not isinstance(leave, dict):
        problems.append("leave_state must be an object")
    else:
        for key in ("modified", "compiled"):
            if key not in leave:
                problems.append("leave_state missing %s" % key)
            elif not (isinstance(leave[key], bool) or leave[key] == "unknown"):
                problems.append("leave_state.%s invalid: %r" % (key, leave[key]))
    validations = receipt.get("validations")
    if not isinstance(validations, dict) or "ok" not in validations:
        problems.append("validations must carry ok")
    for key in ("before", "after"):
        if not isinstance(receipt.get(key), dict):
            problems.append("%s must be an object" % key)
    if not isinstance(receipt.get("payload"), dict):
        problems.append("payload must be an object")
    if not isinstance(receipt.get("diff_summary"), dict):
        problems.append("diff_summary must be an object")
    return problems


def assert_valid_receipt(receipt):
    problems = validate_receipt(receipt)
    if problems:
        raise Gx3Error("RECEIPT_INVALID", "receipt failed schema validation: " + "; ".join(problems),
                       stage="receipt", exit_code=EXIT_FAILURE,
                       details={"problems": problems})
    return True


def receipt_path(run_dir_path):
    return os.path.join(run_dir_path, "receipt.json")


def write_receipt(run_dir_path, receipt):
    """Validate and write the receipt atomically; refuses to overwrite."""
    assert_valid_receipt(receipt)
    path = receipt_path(run_dir_path)
    try:
        state.write_json(path, receipt, immutable=True)
    except Gx3Error:
        raise
    except Exception as exc:  # noqa: BLE001
        raise Gx3Error("RECEIPT_WRITE_FAILED", "receipt write failed: %s" % exc,
                       stage="receipt", exit_code=EXIT_FAILURE,
                       details={"mutation_completed": receipt.get("outcome") in (
                           "committed", "saved_unverified", "outcome_unknown"),
                           "outcome": receipt.get("outcome"),
                           "recover_note": receipt.get("recover_note")})
    return path


def load_receipt(run_dir_path):
    return state.read_json(receipt_path(run_dir_path))


def new_receipt(*, run_id, op, level, target, before, after, payload, checks, validations,
                diff_summary, steps, outcome, leave_state, tool=None, cold_reopen=None,
                offline_verify=None, backup=None, artifacts=None, recover_note=None,
                duration_s=0.0, warnings=None, gui_actions=None, extra=None):
    receipt = {
        "schema": RECEIPT_SCHEMA,
        "run_id": run_id,
        "ts": state.now_iso(),
        "tool": tool or {"gxw3ctl": VERSION, "hash_algo": HASH_ALGO},
        "op": op,
        "level": level,
        "target": target,
        "before": before or {},
        "after": after or {},
        "payload": payload or {},
        "checks": checks or [],
        "validations": validations or summarize_validations(None),
        "diff_summary": diff_summary or {},
        "steps": steps or [],
        "cold_reopen": cold_reopen,
        "offline_verify": offline_verify,
        "backup": backup,
        "artifacts": artifacts or {},
        "approval": "not_applicable",
        "outcome": outcome,
        "leave_state": leave_state or {"modified": "unknown", "compiled": "unknown"},
        "recover_note": recover_note,
        "duration_s": round(float(duration_s), 3),
    }
    if warnings:
        receipt["warnings"] = list(warnings)
    if gui_actions:
        receipt["gui_actions"] = list(gui_actions)
    if extra:
        receipt.update(extra)
    return receipt


def timestamp_tool(tool, *, host_sha256=None, openif=None, gx_works3=None, protocol=None):
    tool = dict(tool or {"gxw3ctl": VERSION, "hash_algo": HASH_ALGO})
    if host_sha256 is not None:
        tool["host_sha256"] = host_sha256
    if openif is not None:
        tool["openif"] = openif
    if gx_works3 is not None:
        tool["gx_works3"] = gx_works3
    if protocol is not None:
        tool["protocol"] = protocol
    return tool


class Timer:
    def __init__(self):
        self.started = time.time()

    def seconds(self):
        return time.time() - self.started
