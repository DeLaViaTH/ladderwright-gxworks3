"""Live MCP per-call timeout drive (U-17, round 5).

Exercises the per-call ``timeout`` (seconds) argument of project tools on the
MCP stdio server (``gxw3ctl/mcp_server.py``) against a real hidden GX host.
Everything happens on a COPY; the source project is only read for the copy.

What it does:

1. starts the session daemon (``gx3ctl.session --serve``) and a
   ``python -m gxw3ctl mcp`` stdio child that reaches the daemon through the
   registry (``GXW3HOST_PORT`` / ``GX3_SESSION_*`` are stripped so the daemon
   owns its own host);
2. MCP ``initialize`` / ``tools/list`` (``save`` exposes the numeric ``timeout``
   argument);
3. MCP ``project_open`` on the copy and an MCP ``project_info`` read;
4. MCP ``save`` without a token -> forced preview -> single-use token + run_id;
5. MCP ``save`` with token + run_dir (run_id) + ``timeout`` (default 0.02 s)
   -> the daemon answers ``HOST_TIMEOUT`` (exit-124 class, ``outcome_unknown``,
   ``leave_state {modified: unknown, compiled: unknown}``, session state
   unknown) while the real host save keeps running;
6. MCP ``ping`` + ``sessions_list`` while the save is in flight (the daemon's
   unlocked read ops) -> they answer; ``inflight`` is a per-call map
   (``call_id -> call``) and the timed-out save is listed there with
   ``timed_out: true`` while the row state is ``unknown``;
7. poll MCP ``sessions_list`` until the late completion clears the timed-out
   call from the per-call inflight map: the daemon writes
   ``recovered_after_timeout`` (method save, no error, same call_id) but the
   state STAYS ``unknown`` -- the caller only got exit 124 / outcome unknown.
   Only the next successful MCP call (``project_info``) moves the session state
   back to ``open`` (checked through ``sessions_list``);
8. the late save's receipt (``<preview_run_dir>/receipt.json``) is copied into
   the run dir and checked: ``committed``, ``cold_reopen`` ok/equal, token
   consumed, every check ok, ``after.file_sha256`` == sha256(copy).  The
   two-step apply opens its OWN run_id while writing into the preview run_dir,
   so ``receipt.run_id`` is compared to the apply token's run_id (not to the
   preview run_id); ``preview_receipt.json`` in the same dir is checked to
   carry the preview run_id;
9. cleanup: close all sessions, stop the daemon, poll (bounded) for the
   daemon-owned host process to exit, compare the source sha (must be
   unchanged), no daemon/lock/host left.

Exit codes: 0 every check passed, 1 a check failed or the run errored, 2
blocked before any daemon/MCP work (source missing, or source == copy target).

Usage (the live operator runs this; the GX host is single-instance):

    .venv\\Scripts\\python.exe tools\\live_mcp_timeout.py
    .venv\\Scripts\\python.exe tools\\live_mcp_timeout.py --help
    .venv\\Scripts\\python.exe tools\\live_mcp_timeout.py --project <copy.gx3> \\
        --run-dir <dir> --timeout 0.02

Default ``--project``: ``tests/work/live_e2/20261226T153824/two_stage_prm.gx3``
(the compiled FX5U copy used by the round-4 timeout/orphan runs; it is only
copied, never opened in GX Works3 and never modified).  ``--run-dir`` defaults
to ``tests/work/live_mcp_timeout/<timestamp>/``; results are written to
``<run-dir>/results.json`` (and copied to
``tests/work/live_mcp_timeout/results.json`` for the default location).

The module-level helpers below are pure/offline-testable (see
``tests/test_mcp_timeout_tool.py``): timeout validation, JSON-RPC
request/response handling, MCP envelope classifiers, session-row classifiers,
late-completion polling, receipt checks and the results-document shape.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import session, state  # noqa: E402
from gxw3ctl.errors import EXIT_TIMEOUT, INTERNAL  # noqa: E402

SCRIPT = "live_mcp_timeout.py"
ENGINE = "GX Works3 1.130.0.1 / FX5U"
SAVE_TOOL = "save"

MIN_TIMEOUT = 0.01
MAX_TIMEOUT = 3600.0
DEFAULT_TIMEOUT = 0.02
LATE_WAIT_S = 240.0
POLL_INTERVAL_S = 0.25
DAEMON_IDLE_TIMEOUT = 240.0

DEFAULT_PROJECT_REL = "tests/work/live_e2/20261226T153824/two_stage_prm.gx3"
DEFAULT_PROJECT = os.path.join(ROOT, *DEFAULT_PROJECT_REL.split("/"))
WORK_ROOT = os.path.join(ROOT, "tests", "work", "live_mcp_timeout")

HOST_TIMEOUT_EXIT_CODE = INTERNAL["HOST_TIMEOUT"][0]

# Checks the live run must produce; a missing one is reported as failed.
REQUIRED_CHECKS = (
    "tools_list_save_timeout",
    "project_open",
    "read_before_timeout",
    "save_preview_token",
    "timeout_envelope",
    "ping_while_inflight",
    "sessions_list_while_inflight",
    "late_completion_recovered",
    "call_after_recovery",
    "committed_receipt",
    "receipt_file_sha_matches_copy",
    "source_unchanged",
    "daemon_stopped",
    "no_locks_left",
    "host_stopped",
)

NOTES = (
    "MCP envelope carries code HOST_TIMEOUT + details (outcome_unknown, "
    "leave_state unknown, session_state unknown, timeout_s); exit 124 is the "
    "Gx3Error class for HOST_TIMEOUT (errors.INTERNAL) and is not repeated on "
    "the MCP wire, so the run records exit_code_class=124 from that mapping.",
    "The daemon serialises host calls under one global lock: ping and "
    "sessions_list are the unlocked read ops that answer while the save is in "
    "flight; project_info would queue behind the save and is intentionally not "
    "called until the late completion has cleared the timed-out call. "
    "row['inflight'] is a call_id-keyed per-call map (phase queued/running), so "
    "ping/list show the running and any queued call; the timed-out save is "
    "listed there with timed_out=true.",
    "Corrected session state machine (t24/F4): a timeout sets the row state "
    "unknown; the late completion of the timed-out save only clears its inflight "
    "entry and records recovered_after_timeout (method, at, error, call_id) -- "
    "the state STAYS unknown because the caller got exit 124/outcome_unknown. "
    "Only the next successful MCP call (project_info) moves the state back to "
    "open; the receipt commits with cold reopen equal. The source project is "
    "never opened in GX Works3.",
)


# ---------------------------------------------------------------------------
# Timeout validation / CLI
# ---------------------------------------------------------------------------
def validate_timeout(value):
    """Return the timeout as float seconds; reject outside 0.01..3600 or non-numeric.

    Mirrors ``mcp_server.call_tool``'s per-call timeout validation (booleans are
    not numbers here).
    """
    if isinstance(value, bool):
        raise ValueError("timeout must be a number of seconds")
    try:
        timeout = float(value)
    except (TypeError, ValueError):
        raise ValueError("timeout must be a number of seconds")
    if not (MIN_TIMEOUT <= timeout <= MAX_TIMEOUT):
        raise ValueError("timeout must be between 0.01 and 3600 seconds")
    return timeout


def _arg_timeout(text):
    try:
        return validate_timeout(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc))


def build_parser():
    parser = argparse.ArgumentParser(
        prog=SCRIPT,
        description="Live MCP per-call timeout drive (U-17): a real `save` on a "
                    "project copy with a tiny MCP `timeout` must answer "
                    "HOST_TIMEOUT/outcome_unknown while the host op keeps running, "
                    "then recover late and commit a cold-reopen-equal receipt.",
        epilog="Run only when you own the single-instance GX host; the script "
               "stops any existing session daemon, starts its own, and cleans up.",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--run-dir", default=None,
        help="directory for the project copy, results.json and receipt copies "
             "(default: tests/work/live_mcp_timeout/<timestamp>/)")
    parser.add_argument(
        "--project", default=None,
        help="source .gx3 copied into the run dir (default: %s)" % DEFAULT_PROJECT_REL)
    parser.add_argument(
        "--timeout", default=DEFAULT_TIMEOUT, type=_arg_timeout,
        help="per-call MCP timeout in seconds, 0.01-3600 (default: %s)" % DEFAULT_TIMEOUT)
    return parser


def default_run_dir(stamp=None):
    return os.path.join(WORK_ROOT, stamp or time.strftime("%Y%m%dT%H%M%S"))


def latest_results_path(run_dir):
    """tests/work/live_mcp_timeout/results.json for a stamped run dir, else None."""
    parent = os.path.dirname(os.path.abspath(run_dir))
    if state.canonical_path(parent) == state.canonical_path(WORK_ROOT):
        return os.path.join(WORK_ROOT, "results.json")
    return None


# ---------------------------------------------------------------------------
# Environment / child process
# ---------------------------------------------------------------------------
def clean_session_env(environ=None):
    """Strip host/session overrides so the daemon owns its host and the registry wins."""
    environ = os.environ if environ is None else environ
    for key in ("GXW3HOST_PORT", "GXW3HOST_TOKEN", "GX3_SESSION_PORT", "GX3_SESSION_TOKEN"):
        environ.pop(key, None)
    return environ


def child_env(root=ROOT, base=None):
    """Environment for the MCP stdio child: clean session vars + PYTHONPATH + UTF-8."""
    env = dict(os.environ if base is None else base)
    clean_session_env(env)
    env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"]
                                if env.get("PYTHONPATH") else "")
    env["PYTHONUTF8"] = "1"
    return env


def mcp_command(python=None):
    return [python or sys.executable, "-m", "gxw3ctl", "mcp"]


def launch_mcp_child(stderr=None, root=ROOT, python=None):
    """Start ``python -m gxw3ctl mcp`` over stdio (logs to ``stderr``)."""
    return subprocess.Popen(
        mcp_command(python), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL if stderr is None else stderr,
        cwd=root, env=child_env(root), text=True, encoding="utf-8", errors="replace")


def close_mcp(proc, timeout=10.0):
    """Close stdin, wait for the child, kill it after ``timeout``; return the exit code."""
    try:
        if proc.stdin is not None and not proc.stdin.closed:
            proc.stdin.close()
    except Exception:  # noqa: BLE001 - best effort
        pass
    try:
        return proc.wait(timeout=timeout)
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
        try:
            return proc.wait(timeout=timeout)
        except Exception:  # noqa: BLE001
            return getattr(proc, "returncode", None)


def error_info(exc):
    """Compact, JSON-safe description of an exception (code / exit_code kept)."""
    return {"type": type(exc).__name__, "message": str(exc)[:400],
            "code": getattr(exc, "code", None),
            "exit_code": getattr(exc, "exit_code", None)}


# ---------------------------------------------------------------------------
# MCP JSON-RPC client
# ---------------------------------------------------------------------------
class McpTransportError(RuntimeError):
    """The MCP child died / closed its pipes / wrote something unparsable."""

    def __init__(self, message, exit_code=None):
        super().__init__(message)
        self.exit_code = exit_code


class McpProtocolError(RuntimeError):
    """The MCP child answered with a JSON-RPC error or a mismatched id."""


def jsonrpc_request(req_id, method, params=None):
    message = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def jsonrpc_notification(method, params=None):
    message = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        message["params"] = params
    return message


def parse_rpc_response(line, expected_id=None):
    """Parse one MCP stdout line into the JSON-RPC ``result``.

    Raises :class:`McpTransportError` for an empty/non-JSON/non-object line and
    :class:`McpProtocolError` for a JSON-RPC error, a mismatched id, or a
    response with neither ``result`` nor ``error``.
    """
    text = (line or "").strip()
    if not text:
        raise McpTransportError("empty response line from the MCP child")
    try:
        response = json.loads(text)
    except ValueError as exc:
        raise McpTransportError("non-JSON line from the MCP child: %s" % text[:160]) from exc
    if not isinstance(response, dict):
        raise McpTransportError("MCP child response is not a JSON object: %s" % text[:160])
    if expected_id is not None and response.get("id") != expected_id:
        raise McpProtocolError("JSON-RPC id mismatch: expected %r, got %r"
                               % (expected_id, response.get("id")))
    if "error" in response:
        error = response.get("error") or {}
        raise McpProtocolError("JSON-RPC error %s: %s"
                               % (error.get("code"), error.get("message")))
    if "result" not in response:
        raise McpProtocolError("JSON-RPC response has neither result nor error")
    return response["result"]


class McpClient:
    """Line-delimited JSON-RPC 2.0 client over the MCP child's stdio pipes."""

    def __init__(self, proc):
        self.proc = proc
        self.next_id = 0
        self.transcript = []

    def _write(self, message):
        try:
            self.proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise McpTransportError("cannot write to MCP child stdin: %s" % exc) from exc
        self.transcript.append(dict(message, direction="send"))

    def notify(self, method, params=None):
        self._write(jsonrpc_notification(method, params))

    def request(self, method, params=None):
        self.next_id += 1
        req_id = self.next_id
        self._write(jsonrpc_request(req_id, method, params))
        return self._read(req_id)

    def _read(self, req_id):
        while True:
            try:
                line = self.proc.stdout.readline()
            except (OSError, ValueError) as exc:
                raise McpTransportError("cannot read MCP child stdout: %s" % exc) from exc
            if line == "":
                try:
                    code = self.proc.poll()
                except Exception:  # noqa: BLE001
                    code = None
                raise McpTransportError(
                    "MCP child closed stdout before answering JSON-RPC id %d "
                    "(exit code %r)" % (req_id, code), exit_code=code)
            if not line.strip():
                continue
            result = parse_rpc_response(line, expected_id=req_id)
            self.transcript.append({"direction": "recv", "id": req_id, "result": result})
            return result

    def call_tool(self, name, arguments=None):
        return self.request("tools/call", {"name": name,
                                           "arguments": dict(arguments or {})})


# ---------------------------------------------------------------------------
# MCP tool-result helpers (envelope shape)
# ---------------------------------------------------------------------------
def tool_payload(result):
    """The structured payload of an MCP ``tools/call`` result.

    Prefers ``structuredContent``; falls back to parsing the first text content
    item. Returns ``{}`` for anything that is not a JSON object.
    """
    if not isinstance(result, dict):
        return {}
    data = result.get("structuredContent")
    if isinstance(data, dict):
        return data
    for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            try:
                parsed = json.loads(item.get("text") or "")
            except ValueError:
                continue
            if isinstance(parsed, dict):
                return parsed
    return {}


def is_tool_ok(result):
    """True for a project-tool result: not isError and the envelope says ``ok: true``."""
    if not isinstance(result, dict) or result.get("isError"):
        return False
    return tool_payload(result).get("ok") is True


def is_result_ok(result):
    """True when the MCP result is not isError and carries a non-empty payload.

    This is the success test for session tools (``ping``, ``sessions_list``,
    ``project_open``), whose payload is the raw daemon data rather than the
    project-tool ``{ok, data}`` envelope.
    """
    if not isinstance(result, dict) or result.get("isError"):
        return False
    return bool(tool_payload(result))


def daemon_data(result):
    """The daemon ``data`` object behind an MCP tools/call result.

    Project tools wrap it as ``{ok, data}``; session tools (``sessions_list``,
    ``ping``, ``project_open``, ``project_close``) return the daemon data
    directly.  An error result (``isError``) yields ``{}``.
    """
    payload = tool_payload(result)
    if "ok" in payload:
        data = payload.get("data")
        return data if isinstance(data, dict) else {}
    if isinstance(result, dict) and result.get("isError"):
        return {}
    return payload if isinstance(payload, dict) else {}


def envelope_summary(result):
    """Bounded, JSON-safe summary of one MCP tools/call result for results.json."""
    out = {"isError": bool(result.get("isError")) if isinstance(result, dict) else None,
           "ok": None}
    data = tool_payload(result)
    out["ok"] = data.get("ok")
    error = data.get("error")
    if isinstance(error, dict):
        out["error"] = {"code": error.get("code"),
                        "message": str(error.get("message") or "")[:300],
                        "details": error.get("details")}
    inner = data.get("data")
    if isinstance(inner, dict):
        out["outcome"] = inner.get("outcome")
        out["keys"] = sorted(inner)[:24]
        if "receipt" in inner:
            out["receipt"] = inner.get("receipt")
        if inner.get("preview_required"):
            out["preview_required"] = True
        if "token" in inner:
            out["has_token"] = bool(inner.get("token"))
        if "run_id" in inner:
            out["run_id"] = inner.get("run_id")
    elif data and "ok" not in data:
        # session tools (ping / sessions_list / project_open): raw daemon data
        out["keys"] = sorted(data)[:24]
        if "session_id" in data:
            out["session_id"] = data.get("session_id")
        if "pong" in data:
            out["pong"] = data.get("pong")
        if "sessions" in data:
            sessions = data.get("sessions")
            # sessions_list -> list of rows; ping -> session count
            out["sessions"] = len(sessions) if isinstance(sessions, list) else sessions
    return out


def check_timeout_envelope(result, expected_method=SAVE_TOOL, expected_timeout=None):
    """Classify the timed-out MCP tools/call result.

    Required: isError true, payload ``ok: false``, ``error.code == HOST_TIMEOUT``,
    ``details.outcome == outcome_unknown``, ``leave_state`` modified/compiled
    both ``unknown``, ``session_state == unknown``, the method, and (when given)
    the echoed per-call ``timeout_s``. Records the exit-124 class from the
    HOST_TIMEOUT error mapping (the MCP wire does not repeat exit_code).
    """
    data = tool_payload(result)
    error = data.get("error") if isinstance(data.get("error"), dict) else {}
    details = error.get("details") if isinstance(error.get("details"), dict) else {}
    leave = details.get("leave_state") if isinstance(details.get("leave_state"), dict) else {}
    problems = []
    if not (isinstance(result, dict) and result.get("isError")):
        problems.append("MCP result isError is not true")
    if data.get("ok") is not False:
        problems.append("payload ok is not false")
    if error.get("code") != "HOST_TIMEOUT":
        problems.append("error.code is %r, expected HOST_TIMEOUT" % (error.get("code"),))
    if details.get("outcome") != "outcome_unknown":
        problems.append("details.outcome is %r, expected outcome_unknown"
                        % (details.get("outcome"),))
    if leave.get("modified") != "unknown" or leave.get("compiled") != "unknown":
        problems.append("details.leave_state is %r, expected modified/compiled unknown"
                        % (leave,))
    if details.get("session_state") != "unknown":
        problems.append("details.session_state is %r, expected unknown"
                        % (details.get("session_state"),))
    if expected_method is not None and details.get("method") != expected_method:
        problems.append("details.method is %r, expected %r"
                        % (details.get("method"), expected_method))
    if expected_timeout is not None:
        try:
            same = abs(float(details.get("timeout_s")) - float(expected_timeout)) < 1e-9
        except (TypeError, ValueError):
            same = False
        if not same:
            problems.append("details.timeout_s is %r, expected %r (per-call timeout "
                            "did not reach the daemon)" % (details.get("timeout_s"),
                                                           expected_timeout))
    if HOST_TIMEOUT_EXIT_CODE != EXIT_TIMEOUT:
        problems.append("HOST_TIMEOUT is no longer an exit-124 class error (mapping=%r)"
                        % (HOST_TIMEOUT_EXIT_CODE,))
    return {"ok": not problems, "problems": problems,
            "code": error.get("code"), "message": error.get("message"),
            "outcome": details.get("outcome"), "leave_state": leave,
            "session_state": details.get("session_state"),
            "method": details.get("method"), "timeout_s": details.get("timeout_s"),
            "call_id": details.get("call_id"),
            "remediation": details.get("remediation"),
            "exit_code_class": EXIT_TIMEOUT,
            "exit_code_in_envelope": error.get("exit_code"),
            "exit_code_note": "MCP envelope has no exit_code; HOST_TIMEOUT maps to "
                              "EXIT_TIMEOUT (124) in gxw3ctl.errors"}


def check_preview_envelope(result):
    """Classify the forced-preview ``save`` result: ok, outcome preview, token + run_id."""
    data = tool_payload(result) if isinstance(result, dict) else {}
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    nxt = inner.get("next") if isinstance(inner.get("next"), dict) else {}
    token = inner.get("token") or nxt.get("token")
    run_id = inner.get("run_id") or nxt.get("run_id")
    problems = []
    if not (isinstance(result, dict) and not result.get("isError")):
        problems.append("MCP result isError is true / not a result")
    if data.get("ok") is not True:
        problems.append("payload ok is not true")
    if inner.get("outcome") != "preview":
        problems.append("data.outcome is %r, expected preview" % (inner.get("outcome"),))
    if inner.get("preview_required") is not True:
        problems.append("data.preview_required is not true")
    if not token:
        problems.append("preview returned no token")
    if not run_id:
        problems.append("preview returned no run_id")
    return {"ok": not problems, "problems": problems, "token_issued": bool(token),
            "run_id": run_id, "run_dir": inner.get("run_dir"),
            "outcome": inner.get("outcome"),
            "preview_required": bool(inner.get("preview_required")),
            "next_tool": nxt.get("tool"), "receipt": inner.get("receipt")}


# ---------------------------------------------------------------------------
# Session-row / ping / receipt classifiers
# ---------------------------------------------------------------------------
def find_session_row(payload, session_id):
    for row in (payload or {}).get("sessions") or []:
        if isinstance(row, dict) and row.get("session_id") == session_id:
            return row
    return {}


def _call_map(inflight):
    """Normalize a per-call inflight map (``call_id -> call``) to a dict.

    The daemon's per-call map is what ``sessions_list`` rows and ``ping``'s
    inflight entries carry; a single call record (a dict with ``call_id`` and
    ``method``) is tolerated and wrapped.  Anything else yields ``{}``.
    """
    if not isinstance(inflight, dict):
        return {}
    if "call_id" in inflight and "method" in inflight:
        return {str(inflight.get("call_id")): inflight}
    return {str(call_id): call for call_id, call in inflight.items()
            if isinstance(call, dict)}


def find_inflight_call(calls, expected_method=SAVE_TOOL):
    """Return ``(call_id, call)`` for the call of ``expected_method`` in a map.

    Prefers a call already marked ``timed_out``; ``(None, {})`` when absent.
    """
    fallback = (None, {})
    for call_id, call in sorted(_call_map(calls).items()):
        if call.get("method") != expected_method:
            continue
        if call.get("timed_out") is True:
            return call_id, call
        if fallback[0] is None:
            fallback = (call_id, call)
    return fallback


def inflight_summary(calls):
    """JSON-safe list of the per-call inflight entries (for results.json)."""
    out = []
    for call_id, call in sorted(_call_map(calls).items()):
        out.append({"call_id": call_id, "method": call.get("method"),
                    "phase": call.get("phase"),
                    "timed_out": bool(call.get("timed_out")),
                    "timed_out_at": call.get("timed_out_at"),
                    "timeout_s": call.get("timeout_s")})
    return out


def check_inflight_row(row, expected_method=SAVE_TOOL):
    """The sessions_list row while the timed-out call is still in flight.

    Corrected session semantics (t24): ``row["inflight"]`` is a call_id-keyed
    per-call map; the timed-out call stays listed there with ``timed_out:
    true`` and the row state is ``unknown``.  The row must not carry
    ``recovered_after_timeout`` yet (that record is written only when the late
    completion clears the call from the map).
    """
    row = row if isinstance(row, dict) else {}
    calls = _call_map(row.get("inflight"))
    call_id, call = find_inflight_call(calls, expected_method)
    problems = []
    if row.get("state") != "unknown":
        problems.append("row.state is %r, expected unknown" % (row.get("state"),))
    if not calls:
        problems.append("row.inflight is not a per-call map (got %r)"
                        % (row.get("inflight"),))
    if not call:
        problems.append("no inflight call with method %r (calls=%s)"
                        % (expected_method, sorted(calls)))
    else:
        if call.get("timed_out") is not True:
            problems.append("inflight call timed_out is %r, expected true"
                            % (call.get("timed_out"),))
        if not call.get("timed_out_at"):
            problems.append("inflight call timed_out_at is missing")
        if call.get("call_id") != call_id:
            problems.append("inflight call_id %r does not match its map key %r"
                            % (call.get("call_id"), call_id))
        if call.get("timeout_s") is None:
            problems.append("inflight call timeout_s is missing")
    if row.get("recovered_after_timeout"):
        problems.append("row already carries recovered_after_timeout while the "
                        "timed-out call is still in flight")
    return {"ok": not problems, "problems": problems, "state": row.get("state"),
            "inflight": row.get("inflight"), "calls": inflight_summary(calls),
            "call_id": call_id, "call": call}


def check_ping_inflight(payload, session_id, expected_method=SAVE_TOOL):
    """The ping payload while the timed-out call is still in flight.

    ``ping.inflight`` lists one entry per session with active calls:
    ``{"session_id", "state", "inflight": {call_id: call}}``.
    """
    payload = payload if isinstance(payload, dict) else {}
    problems = []
    if payload.get("pong") is not True:
        problems.append("pong is not true")
    entries = [entry for entry in payload.get("inflight") or []
               if isinstance(entry, dict) and entry.get("session_id") == session_id]
    entry = entries[0] if entries else {}
    calls = _call_map(entry.get("inflight"))
    call_id, call = find_inflight_call(calls, expected_method)
    if not entry:
        problems.append("no inflight entry for session %r" % (session_id,))
    if entry and entry.get("state") != "unknown":
        problems.append("ping inflight state is %r, expected unknown"
                        % (entry.get("state"),))
    if entry and not calls:
        problems.append("ping inflight entry has no per-call map (got %r)"
                        % (entry.get("inflight"),))
    if entry and not call:
        problems.append("no ping inflight call with method %r (calls=%s)"
                        % (expected_method, sorted(calls)))
    if call:
        if call.get("timed_out") is not True:
            problems.append("ping inflight call timed_out is not true")
        if not call.get("timed_out_at"):
            problems.append("ping inflight call timed_out_at is missing")
    return {"ok": not problems, "problems": problems, "pong": payload.get("pong"),
            "inflight": entry.get("inflight"), "state": entry.get("state"),
            "calls": inflight_summary(calls), "call_id": call_id, "call": call,
            "session_entry": entry}


def check_recovered_row(row, expected_method=SAVE_TOOL):
    """The row after the late completion of the timed-out call.

    Corrected semantics (t24 / F4): the late completion clears the call from
    the per-call ``inflight`` map and records ``recovered_after_timeout``
    (method, at, error, call_id) but the session state STAYS ``unknown`` --
    the caller got exit 124 / outcome unknown, and only a subsequent successful
    call may move the state back to ``open``.  A call that was still queued
    when its caller timed out is not executed (``skipped``); that must fail
    here because the late save would never commit.
    """
    row = row if isinstance(row, dict) else {}
    rec = row.get("recovered_after_timeout") if isinstance(
        row.get("recovered_after_timeout"), dict) else {}
    calls = _call_map(row.get("inflight"))
    problems = []
    if not row:
        problems.append("session row is missing")
    if calls:
        problems.append("row still carries inflight calls %s"
                        % (sorted(calls),))
    if row and row.get("state") != "unknown":
        problems.append("row.state is %r, expected unknown after the late "
                        "completion (only a subsequent successful call moves it "
                        "to open)" % (row.get("state"),))
    if not rec:
        problems.append("recovered_after_timeout is missing")
    else:
        if rec.get("method") != expected_method:
            problems.append("recovered_after_timeout.method is %r, expected %r"
                            % (rec.get("method"), expected_method))
        if rec.get("error") is not None:
            problems.append("recovered_after_timeout.error is %r, expected null"
                            % (rec.get("error"),))
        if not rec.get("at"):
            problems.append("recovered_after_timeout.at is missing")
        if not rec.get("call_id"):
            problems.append("recovered_after_timeout.call_id is missing")
        if rec.get("skipped"):
            problems.append("the timed-out call was still queued and was NOT "
                            "executed (recovered_after_timeout.skipped=true); "
                            "raise --timeout so the call starts before it expires")
    return {"ok": not problems, "problems": problems, "state": row.get("state"),
            "recovered_after_timeout": row.get("recovered_after_timeout") or None,
            "inflight": row.get("inflight"), "call_id": rec.get("call_id")}


def check_open_row(row, expected_method=SAVE_TOOL):
    """The row after the follow-up successful call moved the session to open.

    Corrected semantics (t24): a successful call is the only way out of
    ``unknown``; the ``recovered_after_timeout`` record stays on the row.
    """
    row = row if isinstance(row, dict) else {}
    rec = row.get("recovered_after_timeout") if isinstance(
        row.get("recovered_after_timeout"), dict) else {}
    calls = _call_map(row.get("inflight"))
    problems = []
    if not row:
        problems.append("session row is missing")
    if row.get("state") != "open":
        problems.append("row.state is %r, expected open after the follow-up "
                        "successful call" % (row.get("state"),))
    if calls:
        problems.append("row still carries inflight calls %s" % (sorted(calls),))
    if not rec:
        problems.append("recovered_after_timeout record is missing")
    elif rec.get("method") != expected_method:
        problems.append("recovered_after_timeout.method is %r, expected %r"
                        % (rec.get("method"), expected_method))
    return {"ok": not problems, "problems": problems, "state": row.get("state"),
            "recovered_after_timeout": row.get("recovered_after_timeout") or None,
            "inflight": row.get("inflight")}


def _poll_list(list_call, session_id, done_fn, *, wait_s, interval_s, clock, sleep):
    """Shared sessions_list poll loop: poll until ``done_fn(row)`` or the deadline.

    Tool-level errors are recorded and retried until the deadline;
    transport/protocol errors (the MCP child died) propagate to the caller.
    Returns ``(row, polls, waited_s, errors)`` (``row`` is ``{}`` when the
    session row never appeared).
    """
    started = clock()
    deadline = started + wait_s
    polls = 0
    errors = []
    row = {}
    while True:
        polls += 1
        result = list_call()
        payload = tool_payload(result)
        if not is_result_ok(result):
            error = payload.get("error") if isinstance(payload.get("error"), dict) else {}
            errors.append({"poll": polls, "code": error.get("code") or "not_ok"})
        else:
            row = find_session_row(daemon_data(result), session_id)
            if not row:
                errors.append({"poll": polls, "code": "session_row_missing"})
                break
            if done_fn(row):
                break
        if clock() >= deadline:
            break
        sleep(interval_s)
    waited = round(clock() - started, 3)
    return row, polls, waited, errors[:8]


def poll_until_recovered(list_call, session_id, expected_method=SAVE_TOOL, *,
                         wait_s=LATE_WAIT_S, interval_s=POLL_INTERVAL_S,
                         clock=time.time, sleep=time.sleep):
    """Poll MCP ``sessions_list`` until the late completion of the timed-out call.

    Done when the per-call inflight map no longer holds a call for
    ``expected_method``; the row is then classified by
    :func:`check_recovered_row` (state still ``unknown``,
    ``recovered_after_timeout`` recorded, no inflight left).
    """
    def done(row):
        return not find_inflight_call(row.get("inflight"), expected_method)[1]

    row, polls, waited, errors = _poll_list(
        list_call, session_id, done, wait_s=wait_s, interval_s=interval_s,
        clock=clock, sleep=sleep)
    recovered = (check_recovered_row(row, expected_method)
                 if row else {"ok": False, "problems": ["session row is missing"],
                              "state": None, "recovered_after_timeout": None,
                              "inflight": None, "call_id": None})
    return {"ok": recovered["ok"], "polls": polls, "waited_s": waited,
            "state": row.get("state"), "inflight": row.get("inflight"),
            "recovered_after_timeout": row.get("recovered_after_timeout") or None,
            "call_id": recovered.get("call_id"),
            "recovered": recovered, "poll_errors": errors}


def poll_until_open(list_call, session_id, expected_method=SAVE_TOOL, *,
                    wait_s=LATE_WAIT_S, interval_s=POLL_INTERVAL_S,
                    clock=time.time, sleep=time.sleep):
    """Poll MCP ``sessions_list`` until a successful call moved the row to ``open``.

    Corrected semantics (t24): the late completion leaves the state ``unknown``;
    the follow-up successful call is what moves it back to ``open``.
    """
    def done(row):
        return row.get("state") == "open" and not _call_map(row.get("inflight"))

    row, polls, waited, errors = _poll_list(
        list_call, session_id, done, wait_s=wait_s, interval_s=interval_s,
        clock=clock, sleep=sleep)
    opened = (check_open_row(row, expected_method)
              if row else {"ok": False, "problems": ["session row is missing"],
                           "state": None, "recovered_after_timeout": None,
                           "inflight": None})
    return {"ok": opened["ok"], "polls": polls, "waited_s": waited,
            "state": row.get("state"), "inflight": row.get("inflight"),
            "recovered_after_timeout": row.get("recovered_after_timeout") or None,
            "open": opened, "poll_errors": errors}


def check_committed_receipt(receipt, expected_run_id=None):
    """Classify the late save's receipt: committed, cold reopen equal, token consumed."""
    if not isinstance(receipt, dict):
        return {"ok": False, "problems": ["receipt is not a JSON object"]}
    problems = []
    if receipt.get("op") != "save":
        problems.append("receipt.op is %r, expected save" % (receipt.get("op"),))
    if receipt.get("outcome") != "committed":
        problems.append("receipt.outcome is %r, expected committed"
                        % (receipt.get("outcome"),))
    if expected_run_id is not None and receipt.get("run_id") != expected_run_id:
        problems.append("receipt.run_id is %r, expected %r"
                        % (receipt.get("run_id"), expected_run_id))
    token = receipt.get("token") if isinstance(receipt.get("token"), dict) else {}
    if token.get("consumed") is not True:
        problems.append("receipt.token.consumed is not true (two-step token)")
    cold = receipt.get("cold_reopen") if isinstance(receipt.get("cold_reopen"), dict) else {}
    diff_summary = cold.get("diff_summary") if isinstance(cold.get("diff_summary"), dict) else {}
    equal = cold.get("diff") == "equal" or diff_summary.get("equal") is True
    if cold.get("ok") is not True:
        problems.append("receipt.cold_reopen.ok is not true")
    if not equal:
        problems.append("receipt.cold_reopen diff is not equal (%r / summary equal=%r)"
                        % (cold.get("diff"), diff_summary.get("equal")))
    checks = receipt.get("checks") or []
    failed = [c.get("name") for c in checks
              if isinstance(c, dict) and c.get("ok") is not True]
    if failed:
        problems.append("failed receipt checks: %s" % ", ".join(str(n) for n in failed))
    check_names = {c.get("name") for c in checks if isinstance(c, dict)}
    if "cold_reopen" not in check_names:
        problems.append("receipt has no cold_reopen check")
    return {"ok": not problems, "problems": problems,
            "run_id": receipt.get("run_id"), "op": receipt.get("op"),
            "outcome": receipt.get("outcome"), "checks_total": len(checks),
            "failed_checks": failed,
            "cold_reopen": {"ok": cold.get("ok"), "diff": cold.get("diff"),
                            "equal": equal},
            "token_consumed": token.get("consumed"),
            "duration_s": receipt.get("duration_s")}


def check_receipt_identity(receipt, preview_receipt, preview_run_id):
    """Pin the apply receipt's run_id and the preview record's run_id.

    A two-step MCP save gives the apply its OWN run_id while it writes into the
    preview run_dir (a run_dir override): ``<preview_run_dir>/receipt.json``
    carries the APPLY run_id (equal to ``receipt.token.run_id``), while
    ``preview_receipt.json`` carries the PREVIEW run_id (the one the preview
    returned and stored in token.json).  Comparing ``receipt.run_id`` to the
    preview run_id is therefore wrong (t27 live failure: receipt ...ed5374 vs
    preview ...bec345, documented evidence ...80675c vs ...61ae1d).
    """
    problems = []
    token = receipt.get("token") if isinstance(receipt, dict) else None
    apply_run_id = token.get("run_id") if isinstance(token, dict) else None
    if not apply_run_id:
        problems.append("receipt.token.run_id is missing (apply token record)")
    receipt_run_id = receipt.get("run_id") if isinstance(receipt, dict) else None
    if apply_run_id and receipt_run_id != apply_run_id:
        problems.append("receipt.run_id is %r, expected the apply token run_id %r"
                        % (receipt_run_id, apply_run_id))
    if not preview_run_id:
        problems.append("preview run_id is missing")
    preview_got = (preview_receipt.get("run_id")
                   if isinstance(preview_receipt, dict) else None)
    if not isinstance(preview_receipt, dict):
        problems.append("preview_receipt.json is missing or not a JSON object")
    else:
        if preview_run_id and preview_got != preview_run_id:
            problems.append("preview_receipt.run_id is %r, expected the preview "
                            "run_id %r" % (preview_got, preview_run_id))
        if preview_receipt.get("op") != "save":
            problems.append("preview_receipt.op is %r, expected save"
                            % (preview_receipt.get("op"),))
        if preview_receipt.get("outcome") != "preview":
            problems.append("preview_receipt.outcome is %r, expected preview"
                            % (preview_receipt.get("outcome"),))
    return {"ok": not problems, "problems": problems,
            "receipt_run_id": receipt_run_id, "apply_token_run_id": apply_run_id,
            "preview_run_id": preview_run_id,
            "preview_receipt_run_id": preview_got,
            "apply_run_id_differs_from_preview": bool(
                apply_run_id and preview_run_id and apply_run_id != preview_run_id)}


def check_receipt_file_sha(receipt, copy_sha):
    """receipt.after.file_sha256 must equal the sha256 of the copy after the op."""
    after = receipt.get("after") if isinstance(receipt, dict) else None
    got = (after or {}).get("file_sha256") if isinstance(after, dict) else None
    ok = bool(got) and bool(copy_sha) and got == copy_sha
    problems = []
    if not got:
        problems.append("receipt.after.file_sha256 is missing")
    elif got != copy_sha:
        problems.append("receipt.after.file_sha256 (%s) != sha256(copy) (%s)"
                        % (got, copy_sha))
    return {"ok": ok, "problems": problems, "receipt_sha": got, "copy_sha": copy_sha}


def _read_json_or_none(path):
    if not path or not os.path.isfile(path):
        return None
    try:
        return state.read_json(path)
    except (OSError, ValueError):
        return None


def collect_committed_receipt(preview_run_dir, run_dir, copy_path, preview_run_id):
    """Read, copy and classify the apply receipt + preview record.

    Both files live in the preview run_dir (the apply writes into it through a
    run_dir override but keeps its own run_id): ``receipt.json`` carries the
    APPLY run_id (== ``receipt.token.run_id``), ``preview_receipt.json`` the
    PREVIEW run_id.  The copies in ``run_dir`` are the evidence archive.
    Returns ``(step, checks)`` with ``committed_receipt`` and
    ``receipt_file_sha_matches_copy``.
    """
    receipt_path = os.path.join(preview_run_dir, "receipt.json") \
        if preview_run_dir else None
    preview_receipt_path = os.path.join(preview_run_dir, "preview_receipt.json") \
        if preview_run_dir else None
    receipt = _read_json_or_none(receipt_path)
    preview_record = _read_json_or_none(preview_receipt_path)
    copied = None
    if receipt is not None:
        copied = os.path.join(run_dir, "receipt.json")
        shutil.copy2(receipt_path, copied)
    preview_copied = None
    if preview_record is not None:
        preview_copied = os.path.join(run_dir, "preview_receipt.json")
        shutil.copy2(preview_receipt_path, preview_copied)
    token_block = receipt.get("token") if isinstance(receipt, dict) else None
    apply_run_id = token_block.get("run_id") \
        if isinstance(token_block, dict) else None
    receipt_check = check_committed_receipt(
        receipt, expected_run_id=apply_run_id or None)
    identity_check = check_receipt_identity(receipt, preview_record,
                                            preview_run_id)
    sha_check = check_receipt_file_sha(
        receipt, state.sha256_file(copy_path) if os.path.isfile(copy_path) else None)
    in_preview_run_dir = bool(
        receipt_path and os.path.isfile(receipt_path)
        and os.path.abspath(os.path.dirname(os.path.abspath(receipt_path)))
        == os.path.abspath(preview_run_dir))
    step = {"expected_path": receipt_path, "found": receipt is not None,
            "in_preview_run_dir": in_preview_run_dir,
            "copied_to": copied,
            "preview_receipt_path": preview_receipt_path,
            "preview_receipt_found": preview_record is not None,
            "preview_receipt_copied_to": preview_copied,
            "check": receipt_check, "identity": identity_check,
            "file_sha": sha_check}
    checks = {
        "committed_receipt": bool(
            receipt_check["ok"] and identity_check["ok"] and in_preview_run_dir),
        "receipt_file_sha_matches_copy": sha_check["ok"]}
    return step, checks


# ---------------------------------------------------------------------------
# Results document
# ---------------------------------------------------------------------------
def new_results(run_dir=None, project=None, timeout=None):
    return {"ts": state.now_iso(), "script": SCRIPT, "engine": ENGINE,
            "timeout_s": timeout, "source": project, "run_dir": run_dir,
            "steps": {}, "checks": {}, "notes": list(NOTES),
            "summary": {"ok": None, "passed": [], "failed": [], "missing": [],
                        "blocked": None}}


def summarize(results, required=None):
    """Fill ``results['summary']``; missing required checks count as failed."""
    checks = results.get("checks") or {}
    failed = sorted(name for name, value in checks.items() if value is not True)
    missing = sorted(name for name in (required or ()) if name not in checks)
    if missing:
        failed = sorted(set(failed) | {"missing:" + name for name in missing})
    passed = sorted(name for name, value in checks.items()
                    if value is True and name not in missing)
    blocked = results.get("blocked")
    error = results.get("error")
    summary = {"ok": bool(checks) and not failed and not blocked and not error,
               "checks_total": len(checks), "passed": passed, "failed": failed,
               "missing": missing, "blocked": blocked, "error": None}
    if isinstance(error, dict):
        summary["error"] = error.get("code") or error.get("type")
    elif error:
        summary["error"] = str(error)[:120]
    results["summary"] = summary
    return summary


def finish_results(results, results_path):
    """Summarize + write the results JSON (and the latest copy); return the exit code."""
    summarize(results, required=REQUIRED_CHECKS)
    state.write_json(results_path, results)
    latest = latest_results_path(os.path.dirname(os.path.abspath(results_path)))
    if latest:
        state.write_json(latest, results)
    if results["summary"]["ok"]:
        return 0
    return 2 if results.get("blocked") else 1


# ---------------------------------------------------------------------------
# Live run
# ---------------------------------------------------------------------------
def _alive(pid):
    if not pid:
        return False
    try:
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    except Exception:  # noqa: BLE001
        try:
            os.kill(int(pid), 0)
            return True
        except OSError:
            return False


def wait_host_exit(host_pid, timeout=15.0, interval=0.2, alive=None,
                   clock=time.time, sleep=time.sleep):
    """Poll until the GX host process owned by the daemon exits (or timeout).

    ``session.stop_daemon`` returns as soon as the daemon registry file is
    gone, while the host process it owned can take a few seconds to exit on
    Windows (t34 live runs: the host pid was still alive at the immediate
    check and gone within seconds; no daemon/host/lock remained).  The check
    must measure the settled state, not the instant the registry disappeared.
    Returns ``{"waited_s", "samples", "alive"}``; ``alive=True`` means the pid
    was still alive when ``timeout`` elapsed.
    """
    if not host_pid:
        return {"waited_s": 0.0, "samples": 0, "alive": False}
    probe = alive or _alive
    started = clock()
    samples = 0
    while True:
        samples += 1
        if not probe(host_pid):
            return {"waited_s": round(clock() - started, 3), "samples": samples,
                    "alive": False}
        if clock() - started >= timeout:
            return {"waited_s": round(clock() - started, 3), "samples": samples,
                    "alive": True}
        sleep(interval)


def run_live(source, run_dir, timeout, results, results_path):
    steps = results["steps"]
    checks = results["checks"]
    copy_path = os.path.join(run_dir, "project.gx3")
    if not os.path.isfile(source):
        results["blocked"] = "project source missing: %s" % source
        return finish_results(results, results_path)
    if state.canonical_path(source) == state.canonical_path(copy_path):
        results["blocked"] = ("project source is the copy target (%s); pass a different "
                              "--project" % source)
        return finish_results(results, results_path)
    clean_session_env()
    results["source_sha_before"] = state.sha256_file(source)
    results["copy_path"] = copy_path
    shutil.copy2(source, copy_path)
    results["copy_sha_before"] = state.sha256_file(copy_path)
    results["daemon_before"] = session.read_daemon()
    if results["daemon_before"]:
        results["pre_stop"] = session.stop_daemon()

    proc = None
    stderr_handle = None
    sid = None
    host_pid = None
    preview_run_dir = None
    try:
        steps["start"] = {k: v for k, v in session.start_daemon(
            idle_timeout=DAEMON_IDLE_TIMEOUT).items()
            if k in ("started", "already_running", "pid", "port", "log")}
        stderr_path = os.path.join(run_dir, "mcp_stderr.log")
        stderr_handle = open(stderr_path, "w", encoding="utf-8", errors="replace")
        results["mcp_stderr_log"] = stderr_path
        proc = launch_mcp_child(stderr=stderr_handle)
        results["mcp_pid"] = getattr(proc, "pid", None)
        client = McpClient(proc)

        init = client.request("initialize", {}) or {}
        steps["initialize"] = {"protocolVersion": init.get("protocolVersion"),
                               "serverInfo": init.get("serverInfo")}
        client.notify("notifications/initialized")

        listed = client.request("tools/list", {}) or {}
        tools = listed.get("tools") or []
        names = [t.get("name") for t in tools if isinstance(t, dict)]
        save_schema = next((t.get("inputSchema") for t in tools
                            if isinstance(t, dict) and t.get("name") == SAVE_TOOL), {}) or {}
        timeout_prop = (save_schema.get("properties") or {}).get("timeout") or {}
        steps["tools"] = {"count": len(names), "names": names,
                          "save_has_timeout": "timeout" in (save_schema.get("properties") or {}),
                          "save_timeout_type": timeout_prop.get("type"),
                          "read_tools_present": [n for n in ("project_info", "ping", "sessions_list")
                                                 if n in names]}
        checks["tools_list_save_timeout"] = bool(
            "timeout" in (save_schema.get("properties") or {})
            and timeout_prop.get("type") == "number")
        state.write_json(results_path, results)

        opened = client.call_tool("project_open", {"path": copy_path})
        opened_data = daemon_data(opened)
        sid = opened_data.get("session_id")
        host_pid = (opened_data.get("owner") or {}).get("host_pid") \
            if isinstance(opened_data.get("owner"), dict) else None
        results["session_id"] = sid
        results["host_pid"] = host_pid
        steps["open"] = {"isError": bool(opened.get("isError")),
                         "ok": is_result_ok(opened),
                         "session_id": sid,
                         "project_path": opened_data.get("project_path"),
                         "mode": opened_data.get("mode"),
                         "sha256": opened_data.get("sha256"),
                         "state": opened_data.get("state"),
                         "host_pid": host_pid,
                         "summary": envelope_summary(opened)}
        checks["project_open"] = bool(is_result_ok(opened) and sid)
        state.write_json(results_path, results)
        if not checks["project_open"]:
            raise RuntimeError("MCP project_open failed: %s"
                               % json.dumps(envelope_summary(opened), default=str)[:300])

        info_before = client.call_tool("project_info", {"session_id": sid})
        info_before_data = daemon_data(info_before)
        steps["read_before_timeout"] = {"tool": "project_info", "arguments": {"session_id": sid},
                                        "isError": bool(info_before.get("isError")),
                                        "ok": is_tool_ok(info_before),
                                        "data_keys": sorted(info_before_data)[:24],
                                        "summary": envelope_summary(info_before)}
        checks["read_before_timeout"] = bool(
            is_tool_ok(info_before) and info_before_data)
        state.write_json(results_path, results)

        # --- two-step save: preview (default timeout) -> apply with tiny timeout
        preview = client.call_tool(SAVE_TOOL, {"session_id": sid})
        preview_check = check_preview_envelope(preview)
        preview_data = daemon_data(preview)
        token = preview_data.get("token") or ((preview_data.get("next") or {}).get("token")
                                              if isinstance(preview_data.get("next"), dict)
                                              else None)
        preview_run_id = preview_data.get("run_id") or (
            (preview_data.get("next") or {}).get("run_id")
            if isinstance(preview_data.get("next"), dict) else None)
        preview_run_dir = preview_data.get("run_dir") or (
            state.run_dir(preview_run_id) if preview_run_id else None)
        steps["save_preview"] = {"isError": bool(preview.get("isError")),
                                 "check": preview_check, "outcome": preview_data.get("outcome"),
                                 "run_id": preview_run_id, "run_dir": preview_run_dir,
                                 "token_issued": bool(token),
                                 "preview_required": bool(preview_data.get("preview_required")),
                                 "summary": envelope_summary(preview)}
        checks["save_preview_token"] = preview_check["ok"]
        state.write_json(results_path, results)
        if not (checks["save_preview_token"] and token and preview_run_id):
            raise RuntimeError("MCP save preview did not issue a token/run_id: %s"
                               % json.dumps(preview_check, default=str)[:300])

        apply_args = {"session_id": sid, "token": token, "run_dir": preview_run_id,
                      "timeout": timeout}
        t0 = time.time()
        applied = client.call_tool(SAVE_TOOL, apply_args)
        elapsed = round(time.time() - t0, 3)
        timeout_check = check_timeout_envelope(applied, expected_method=SAVE_TOOL,
                                               expected_timeout=timeout)
        steps["timeout_call"] = {"tool": SAVE_TOOL,
                                 "arguments": {"session_id": sid,
                                               "token": "<preview token>",
                                               "run_dir": preview_run_id,
                                               "timeout": timeout},
                                 "elapsed_s": elapsed,
                                 "isError": bool(applied.get("isError")),
                                 "check": timeout_check,
                                 "summary": envelope_summary(applied)}
        checks["timeout_envelope"] = timeout_check["ok"]
        state.write_json(results_path, results)

        # --- unlocked read tools while the save is still running on the host
        # inflight is a per-call map (call_id -> call); the timed-out save is
        # listed there with timed_out=true and the row state is unknown.
        p0 = time.time()
        ping = client.call_tool("ping", {})
        ping_ms = round((time.time() - p0) * 1000, 1)
        ping_data = daemon_data(ping)
        ping_check = check_ping_inflight(ping_data, sid, expected_method=SAVE_TOOL)
        steps["ping_while_inflight"] = {"isError": bool(ping.get("isError")),
                                        "ms": ping_ms, "check": ping_check,
                                        "pong": ping_data.get("pong")}
        checks["ping_while_inflight"] = bool(is_result_ok(ping) and ping_check["ok"])

        l0 = time.time()
        listed_inflight = client.call_tool("sessions_list", {})
        list_ms = round((time.time() - l0) * 1000, 1)
        list_data = daemon_data(listed_inflight)
        row = find_session_row(list_data, sid)
        row_check = check_inflight_row(row, expected_method=SAVE_TOOL)
        steps["sessions_list_while_inflight"] = {
            "isError": bool(listed_inflight.get("isError")), "ms": list_ms,
            "check": row_check, "row_state": row.get("state"),
            "inflight": row.get("inflight"), "calls": row_check.get("calls"),
            "has_recovered_marker": bool(row.get("recovered_after_timeout"))}
        checks["sessions_list_while_inflight"] = bool(
            is_result_ok(listed_inflight) and row_check["ok"])
        state.write_json(results_path, results)

        # --- late completion via MCP sessions_list polling: the timed-out call
        # leaves the per-call inflight map and recovered_after_timeout is
        # recorded, but the row state STAYS unknown (exit 124 / outcome unknown)
        late = poll_until_recovered(lambda: client.call_tool("sessions_list", {}),
                                    sid, expected_method=SAVE_TOOL)
        steps["late_completion"] = late
        checks["late_completion_recovered"] = bool(late.get("ok"))
        results["copy_sha_after_timeout_save"] = state.sha256_file(copy_path)
        state.write_json(results_path, results)

        # --- a subsequent successful call is the only way back to "open"
        info_after = client.call_tool("project_info", {"session_id": sid})
        info_after_data = daemon_data(info_after)
        steps["call_after_recovery"] = {"tool": "project_info",
                                        "arguments": {"session_id": sid},
                                        "isError": bool(info_after.get("isError")),
                                        "ok": is_tool_ok(info_after),
                                        "data_keys": sorted(info_after_data)[:24],
                                        "summary": envelope_summary(info_after)}
        checks["call_after_recovery"] = bool(
            is_tool_ok(info_after) and info_after_data)
        reopened = poll_until_open(lambda: client.call_tool("sessions_list", {}),
                                   sid, expected_method=SAVE_TOOL)
        steps["reopen"] = reopened
        checks["session_open_after_call"] = bool(reopened.get("ok"))
        # the timeout envelope, the per-call inflight entry and the recovery
        # record must all name the same call_id
        call_ids = {"timeout": timeout_check.get("call_id"),
                    "inflight_row": row_check.get("call_id"),
                    "ping_inflight": ping_check.get("call_id"),
                    "recovered": late.get("call_id")}
        steps["call_ids"] = call_ids
        checks["call_id_linked"] = bool(
            call_ids["timeout"]
            and all(value == call_ids["timeout"] for value in call_ids.values()))
        state.write_json(results_path, results)

        # --- committed save receipt in the preview run dir -> copy + classify
        # The apply writes into preview_run_dir under its OWN run_id, so
        # receipt.json carries the apply run_id (== receipt.token.run_id) and
        # preview_receipt.json the preview run_id (t33 / t27 driver fix).
        receipt_step, receipt_checks = collect_committed_receipt(
            preview_run_dir, run_dir, copy_path, preview_run_id)
        steps["receipt"] = receipt_step
        checks.update(receipt_checks)
        state.write_json(results_path, results)
    except Exception as exc:  # noqa: BLE001 - record, clean up, report failure
        results["error"] = error_info(exc)
        steps["error"] = results["error"]
    finally:
        if proc is not None:
            try:
                steps["child_exit"] = close_mcp(proc)
            except Exception as exc:  # noqa: BLE001
                steps["child_close_error"] = error_info(exc)
        if stderr_handle is not None:
            try:
                stderr_handle.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                with open(stderr_path, encoding="utf-8", errors="replace") as handle:
                    lines = handle.read().splitlines()
                results["mcp_stderr_tail"] = lines[-6:]
            except Exception:  # noqa: BLE001
                pass
        try:
            if session.read_daemon():
                steps["close_all"] = session.request({"op": "close", "all": True})
            else:
                steps["close_all"] = {"skipped": "no daemon running"}
        except Exception as exc:  # noqa: BLE001
            steps["close_all_error"] = error_info(exc)
        try:
            steps["stop"] = session.stop_daemon()
        except Exception as exc:  # noqa: BLE001
            steps["stop_error"] = error_info(exc)
        results["daemon_after"] = session.read_daemon()
        try:
            results["locks_after"] = os.listdir(session.locks_dir())
        except Exception:  # noqa: BLE001
            results["locks_after"] = []
        # stop_daemon returns when daemon.json is gone; the daemon-owned host
        # process can take a few seconds to exit, so poll before judging
        # host_stopped (t34 live: immediate check was racy, settled state clean).
        host_wait = wait_host_exit(host_pid) if host_pid else {
            "waited_s": 0.0, "samples": 0, "alive": False}
        steps["host_exit_wait"] = host_wait
        results["host_pid_alive_after"] = host_wait["alive"] if host_pid else None
        results["copy_sha_after"] = state.sha256_file(copy_path) \
            if os.path.isfile(copy_path) else None
        results["source_sha_after"] = state.sha256_file(source) \
            if os.path.isfile(source) else None
        results["source_unchanged"] = bool(
            results.get("source_sha_before")
            and results.get("source_sha_before") == results.get("source_sha_after"))
        checks["source_unchanged"] = results["source_unchanged"]
        checks["daemon_stopped"] = results["daemon_after"] is None
        checks["no_locks_left"] = not results.get("locks_after")
        checks["host_stopped"] = bool(host_pid) and results["host_pid_alive_after"] is False
    return finish_results(results, results_path)


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    run_dir = os.path.abspath(args.run_dir) if args.run_dir else default_run_dir()
    source = os.path.abspath(args.project) if args.project else DEFAULT_PROJECT
    os.makedirs(run_dir, exist_ok=True)
    results = new_results(run_dir=run_dir, project=source, timeout=args.timeout)
    results_path = os.path.join(run_dir, "results.json")
    state.write_json(results_path, results)
    code = run_live(source, run_dir, args.timeout, results, results_path)
    print(json.dumps({"results": results_path, "ok": results["summary"]["ok"],
                      "failed": results["summary"]["failed"],
                      "blocked": results.get("blocked"), "exit_code": code},
                     ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
