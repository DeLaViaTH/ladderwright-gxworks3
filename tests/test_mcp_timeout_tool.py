"""Offline tests for tools/live_mcp_timeout.py (U-17 MCP per-call timeout driver).

No GX Works3, no host and no MCP subprocess is started: the live script's pure
helpers are exercised directly (timeout validation, JSON-RPC framing,
subprocess-death handling, envelope/row/receipt classifiers, late-completion
polling, results-document shape), plus the classifiers are fed envelopes made
by the real ``gxw3ctl.mcp_server.call_tool`` (with injected fake clients) so
the script checks exactly what the MCP server puts on the wire.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

try:
    from .helpers import temp_project, temp_state
except ImportError:  # discovery with -s tests
    from helpers import temp_project, temp_state

TOOL_PATH = os.path.join(ROOT, "tools", "live_mcp_timeout.py")


def _load_tool():
    spec = importlib.util.spec_from_file_location("live_mcp_timeout", TOOL_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tool = _load_tool()

from gxw3ctl import mcp_server, session, state  # noqa: E402
from gxw3ctl.errors import EXIT_TIMEOUT, INTERNAL, Gx3Error  # noqa: E402


# ---------------------------------------------------------------------------
# Fakes / builders
# ---------------------------------------------------------------------------
class _Lines:
    """Minimal readline source that can also simulate a broken pipe."""

    def __init__(self, lines=(), error=None):
        self.lines = list(lines)
        self.error = error

    def readline(self):
        if self.error is not None:
            raise self.error
        return self.lines.pop(0) if self.lines else ""


class _FakeProc:
    def __init__(self, lines=(), returncode=None, read_error=None, stdin=None):
        self.stdin = stdin if stdin is not None else io.StringIO()
        self.stdout = _Lines(lines, read_error)
        self.returncode = returncode
        self.killed = False

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        if self.returncode is None:
            raise subprocess.TimeoutExpired("fake-mcp", timeout)
        return self.returncode


class _KilledProc:
    """wait() times out until kill() is called, then returns the killed code."""

    def __init__(self):
        self.stdin = io.StringIO()
        self.returncode = None
        self.killed = False

    def wait(self, timeout=None):
        if self.killed:
            self.returncode = -9
            return -9
        raise subprocess.TimeoutExpired("fake-mcp", timeout)

    def kill(self):
        self.killed = True


class _Clock:
    def __init__(self, start=100.0):
        self.now = float(start)

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def _rpc_line(req_id, result):
    return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result},
                      ensure_ascii=False) + "\n"


def _rpc_error(req_id, code, message):
    return json.dumps({"jsonrpc": "2.0", "id": req_id,
                       "error": {"code": code, "message": message}}) + "\n"


def _tool_result(payload, is_error=False):
    return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "structuredContent": payload, "isError": bool(is_error)}


def _list_result(sessions, host_pid=1, error=None):
    # mcp_server.call_tool returns session tools as raw daemon data (no {ok, data});
    # a raised daemon error becomes the {ok: false, error} isError envelope.
    if error is not None:
        return _tool_result({"ok": False, "error": error}, is_error=True)
    return _tool_result({"sessions": sessions, "host_pid": host_pid})


def _ping_result(sessions, host_pid=1, is_error=False, error=None):
    if error is not None:
        return _tool_result({"ok": False, "error": error}, is_error=True)
    return _tool_result({"pong": True, "pid": 1, "sessions": 1, "host_pid": host_pid,
                         "idle_timeout": 240, "inflight": sessions}, is_error)


CALL_ID = "c-0123456789"
TIMEOUT_DETAILS = {
    "outcome": "outcome_unknown",
    "leave_state": {"modified": "unknown", "compiled": "unknown"},
    "method": "save",
    "session_id": "s-test",
    "call_id": CALL_ID,
    "timeout_s": 0.02,
    "session_state": "unknown",
    "remediation": "do not retry blindly; re-read the file, compare its sha256 with the "
                   "last known value and inspect the run receipt before another mutation",
}

# Corrected session semantics (t24): row["inflight"] is a call_id-keyed per-call
# map; the timed-out save is listed there with timed_out=true while the state is
# unknown.  The late completion clears the call and records
# recovered_after_timeout but the state STAYS unknown; only a subsequent
# successful call moves it to "open".
SAVE_CALL = {"call_id": CALL_ID, "method": "save", "phase": "running",
             "queued_at": "2026-12-26T17:00:00+07:00",
             "started_at": None, "running_at": "2026-12-26T17:00:00+07:00",
             "timeout_s": 0.02, "timed_out": True,
             "timed_out_at": "2026-12-26T17:00:00+07:00"}

INFLIGHT_ROW = {
    "session_id": "s-test", "state": "unknown", "mode": "copy", "readonly": False,
    "inflight": {CALL_ID: dict(SAVE_CALL)},
}

RECOVERED_ROW = {
    "session_id": "s-test", "state": "unknown", "mode": "copy", "readonly": False,
    "recovered_after_timeout": {"method": "save", "at": "2026-12-26T17:00:13+07:00",
                                "error": None, "call_id": CALL_ID},
}

OPEN_ROW = {
    "session_id": "s-test", "state": "open", "mode": "copy", "readonly": False,
    "recovered_after_timeout": {"method": "save", "at": "2026-12-26T17:00:13+07:00",
                                "error": None, "call_id": CALL_ID},
}

RUN_ID = "20261226T100000Z-abc123"


def _receipt(**overrides):
    receipt = {
        "run_id": RUN_ID, "op": "save", "outcome": "committed",
        "token": {"run_id": RUN_ID, "consumed": True, "tool_kind": "save"},
        "cold_reopen": {"ok": True, "diff": "equal",
                        "diff_summary": {"equal": True}, "errors": []},
        "offline_verify": {"ok": True, "level": "L4"},
        "checks": [{"name": "preflight_ok", "ok": True},
                   {"name": "cold_reopen", "ok": True}],
        "after": {"file_sha256": "a" * 64},
        "duration_s": 12.5,
    }
    receipt.update(overrides)
    return receipt


# t33: two-step apply run_ids (the apply opens its OWN run_id inside the
# preview run_dir; values mirror the live evidence: preview
# 20261226T085407Z-61ae1d / apply 20261226T085407Z-80675c).
PREVIEW_RUN_ID = "20261226T085407Z-61ae1d"
APPLY_RUN_ID = "20261226T085407Z-80675c"


def _preview_receipt(**overrides):
    record = {"run_id": PREVIEW_RUN_ID, "op": "save", "outcome": "preview",
              "checks": [{"name": "preflight_ok", "ok": True}]}
    record.update(overrides)
    return record


def _apply_receipt(**overrides):
    """Committed apply receipt: receipt.run_id == receipt.token.run_id."""
    base = {"run_id": APPLY_RUN_ID,
            "token": {"run_id": APPLY_RUN_ID, "consumed": True,
                      "tool_kind": "save"}}
    base.update(overrides)
    return _receipt(**base)


# ---------------------------------------------------------------------------
# Timeout validation + CLI
# ---------------------------------------------------------------------------
class TimeoutValidationTest(unittest.TestCase):
    def test_bounds_accept(self):
        self.assertEqual(tool.MIN_TIMEOUT, 0.01)
        self.assertEqual(tool.MAX_TIMEOUT, 3600.0)
        self.assertEqual(tool.DEFAULT_TIMEOUT, 0.02)
        for raw, want in ((0.01, 0.01), (0.02, 0.02), (3600, 3600.0), ("0.5", 0.5),
                          ("30", 30.0), (1, 1.0)):
            self.assertEqual(tool.validate_timeout(raw), want, repr(raw))

    def test_bounds_reject(self):
        for bad in (0.009, 0, 0, -1, -0.02, 3600.01, 99999, "fast", "", None, True,
                    False, float("nan"), float("inf"), float("-inf"), [0.5], {}):
            with self.assertRaises(ValueError, msg=repr(bad)):
                tool.validate_timeout(bad)

    def _parse(self, argv):
        with contextlib.redirect_stderr(io.StringIO()):
            return tool.build_parser().parse_args(argv)

    def test_cli_defaults(self):
        args = self._parse([])
        self.assertIsNone(args.run_dir)
        self.assertIsNone(args.project)
        self.assertEqual(args.timeout, 0.02)

    def test_cli_timeout_argument(self):
        self.assertEqual(self._parse(["--timeout", "0.05"]).timeout, 0.05)
        self.assertEqual(self._parse(["--timeout", "3600"]).timeout, 3600.0)
        self.assertEqual(self._parse(["--timeout", "0.01"]).timeout, 0.01)
        for bad in ("0.001", "0", "3601", "-1", "fast", "nan", "inf"):
            with self.assertRaises(SystemExit) as ctx:
                self._parse(["--timeout", bad])
            self.assertEqual(ctx.exception.code, 2, bad)

    def test_cli_run_dir_and_project_arguments(self):
        args = self._parse(["--run-dir", "C:/tmp/run-1", "--project", "C:/tmp/src.gx3",
                            "--timeout", "0.03"])
        self.assertEqual(args.run_dir, "C:/tmp/run-1")
        self.assertEqual(args.project, "C:/tmp/src.gx3")
        self.assertEqual(args.timeout, 0.03)

    def test_help_exits_zero_and_documents_cli(self):
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        proc = subprocess.run([sys.executable, TOOL_PATH, "--help"], cwd=ROOT,
                              capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for needle in ("--run-dir", "--project", "--timeout", "tests/work/live_mcp_timeout",
                       tool.DEFAULT_PROJECT_REL, "0.01-3600"):
            self.assertIn(needle, proc.stdout, needle)

    def test_default_project_is_the_documented_small_copy(self):
        self.assertEqual(tool.DEFAULT_PROJECT_REL,
                         "tests/work/live_e2/20261226T153824/two_stage_prm.gx3")
        if not os.path.isfile(tool.DEFAULT_PROJECT):
            self.skipTest("documented default copy project is not present in this tree")
        self.assertEqual(os.path.basename(tool.DEFAULT_PROJECT), "two_stage_prm.gx3")
        self.assertLess(os.path.getsize(tool.DEFAULT_PROJECT), 1024 * 1024)


# ---------------------------------------------------------------------------
# JSON-RPC framing
# ---------------------------------------------------------------------------
class JsonRpcTest(unittest.TestCase):
    def test_request_and_notification_shape(self):
        self.assertEqual(tool.jsonrpc_request(1, "initialize", {}),
                         {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                          "params": {}})
        self.assertEqual(tool.jsonrpc_request(7, "tools/list"),
                         {"jsonrpc": "2.0", "id": 7, "method": "tools/list"})
        notify = tool.jsonrpc_notification("notifications/initialized")
        self.assertEqual(notify, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertNotIn("id", notify)
        self.assertNotIn("params", notify)

    def test_parse_result(self):
        line = json.dumps({"jsonrpc": "2.0", "id": 3, "result": {"tools": []}})
        self.assertEqual(tool.parse_rpc_response(line, 3), {"tools": []})
        self.assertEqual(tool.parse_rpc_response(line + "\n", 3), {"tools": []})

    def test_parse_transport_failures(self):
        for text in ("", "   ", "not json", "[1, 2, 3]", '"text"', "null"):
            with self.assertRaises(tool.McpTransportError, msg=repr(text)):
                tool.parse_rpc_response(text, 1)

    def test_parse_protocol_failures(self):
        with self.assertRaises(tool.McpProtocolError) as ctx:
            tool.parse_rpc_response(_rpc_error(1, -32601, "method not found: nope"), 1)
        self.assertIn("-32601", str(ctx.exception))
        self.assertIn("method not found", str(ctx.exception))
        with self.assertRaises(tool.McpProtocolError):
            tool.parse_rpc_response(_rpc_line(99, {}), expected_id=1)
        with self.assertRaises(tool.McpProtocolError):
            tool.parse_rpc_response(json.dumps({"jsonrpc": "2.0", "id": 1}), 1)

    def test_no_expected_id_accepts_any_id(self):
        self.assertEqual(tool.parse_rpc_response(_rpc_line(42, {"ok": True})), {"ok": True})


class McpClientTest(unittest.TestCase):
    def test_request_roundtrip_writes_requests_and_reads_results(self):
        proc = _FakeProc(lines=[
            _rpc_line(1, {"protocolVersion": "2024-11-05",
                          "serverInfo": {"name": "gx3ctl-mcp", "version": "0.2.0"}}),
            _rpc_line(2, {"tools": [{"name": "save"}]}),
            _rpc_line(3, _tool_result({"ok": True, "data": {"pong": True}})),
        ])
        client = tool.McpClient(proc)
        init = client.request("initialize", {})
        self.assertEqual(init["serverInfo"]["name"], "gx3ctl-mcp")
        listed = client.request("tools/list", {})
        self.assertEqual(listed["tools"], [{"name": "save"}])
        ping = client.call_tool("ping", {})
        self.assertTrue(tool.is_tool_ok(ping))
        sent = [json.loads(line) for line in proc.stdin.getvalue().splitlines()]
        self.assertEqual(sent[0], {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                   "params": {}})
        self.assertEqual(sent[1], {"jsonrpc": "2.0", "id": 2, "method": "tools/list",
                                   "params": {}})
        self.assertEqual(sent[2]["method"], "tools/call")
        self.assertEqual(sent[2]["params"], {"name": "ping", "arguments": {}})
        self.assertEqual(client.next_id, 3)
        self.assertEqual([item["direction"] for item in client.transcript],
                         ["send", "recv", "send", "recv", "send", "recv"])

    def test_call_tool_passes_arguments(self):
        proc = _FakeProc(lines=[_rpc_line(1, _tool_result({"ok": True, "data": {}}))])
        client = tool.McpClient(proc)
        client.call_tool("save", {"session_id": "s1", "timeout": 0.02,
                                  "token": "tok", "run_dir": RUN_ID})
        sent = json.loads(proc.stdin.getvalue().splitlines()[0])
        self.assertEqual(sent["params"]["name"], "save")
        self.assertEqual(sent["params"]["arguments"],
                         {"session_id": "s1", "timeout": 0.02, "token": "tok",
                          "run_dir": RUN_ID})

    def test_notify_writes_without_reading_a_response(self):
        proc = _FakeProc(lines=[])
        client = tool.McpClient(proc)
        client.notify("notifications/initialized")
        sent = [json.loads(line) for line in proc.stdin.getvalue().splitlines()]
        self.assertEqual(sent, [{"jsonrpc": "2.0",
                                 "method": "notifications/initialized"}])
        self.assertEqual(client.next_id, 0)

    def test_blank_lines_are_skipped(self):
        proc = _FakeProc(lines=["\n", "  \n", _rpc_line(1, {"ok": True})])
        client = tool.McpClient(proc)
        self.assertEqual(client.request("ping", {}), {"ok": True})

    def test_child_death_on_eof_carries_exit_code(self):
        proc = _FakeProc(lines=[], returncode=1)
        client = tool.McpClient(proc)
        with self.assertRaises(tool.McpTransportError) as ctx:
            client.request("initialize", {})
        self.assertEqual(ctx.exception.exit_code, 1)
        self.assertIn("closed stdout", str(ctx.exception))
        self.assertIn("id 1", str(ctx.exception))
        self.assertIn("1", str(ctx.exception))
        info = tool.error_info(ctx.exception)
        self.assertEqual(info["type"], "McpTransportError")
        self.assertEqual(info["exit_code"], 1)
        self.assertIsNone(info["code"])
        self.assertEqual(set(info), {"type", "message", "code", "exit_code"})

    def test_child_death_on_eof_without_exit_code(self):
        proc = _FakeProc(lines=[], returncode=None)
        client = tool.McpClient(proc)
        with self.assertRaises(tool.McpTransportError) as ctx:
            client.call_tool("ping", {})
        self.assertIsNone(ctx.exception.exit_code)
        self.assertIn("None", str(ctx.exception))

    def test_child_death_on_read_error(self):
        proc = _FakeProc(read_error=OSError("pipe closed"))
        client = tool.McpClient(proc)
        with self.assertRaises(tool.McpTransportError) as ctx:
            client.request("ping", {})
        self.assertIn("cannot read MCP child stdout", str(ctx.exception))

    def test_child_death_on_closed_stdin(self):
        proc = _FakeProc()
        proc.stdin.close()
        client = tool.McpClient(proc)
        with self.assertRaises(tool.McpTransportError) as ctx:
            client.request("ping", {})
        self.assertIn("cannot write to MCP child stdin", str(ctx.exception))
        self.assertIsNone(ctx.exception.exit_code)

    def test_non_json_output_is_transport_error(self):
        proc = _FakeProc(lines=["Traceback (most recent call last):\n"])
        client = tool.McpClient(proc)
        with self.assertRaises(tool.McpTransportError):
            client.request("tools/list", {})

    def test_mismatched_id_is_protocol_error(self):
        proc = _FakeProc(lines=[_rpc_line(99, {"tools": []})])
        client = tool.McpClient(proc)
        with self.assertRaises(tool.McpProtocolError) as ctx:
            client.request("tools/list", {})
        self.assertIn("id mismatch", str(ctx.exception))

    def test_jsonrpc_error_is_protocol_error(self):
        proc = _FakeProc(lines=[_rpc_error(1, -32601, "method not found: nope")])
        client = tool.McpClient(proc)
        with self.assertRaises(tool.McpProtocolError):
            client.request("nope", {})

    def test_close_mcp_waits_for_exit(self):
        proc = _FakeProc(returncode=0)
        self.assertFalse(proc.stdin.closed)
        self.assertEqual(tool.close_mcp(proc), 0)
        self.assertTrue(proc.stdin.closed)
        self.assertFalse(proc.killed)

    def test_close_mcp_kills_after_timeout(self):
        proc = _KilledProc()
        self.assertEqual(tool.close_mcp(proc, timeout=0.01), -9)
        self.assertTrue(proc.killed)
        self.assertTrue(proc.stdin.closed)
        self.assertEqual(proc.returncode, -9)


# ---------------------------------------------------------------------------
# Envelope shape (fed by the real mcp_server.call_tool with fake clients)
# ---------------------------------------------------------------------------
class _TimeoutClient:
    def __init__(self, details=None):
        self.requests = []
        self.details = details if details is not None else dict(TIMEOUT_DETAILS)

    def __call__(self, payload):
        self.requests.append(payload)
        raise Gx3Error("HOST_TIMEOUT",
                       "host call save did not finish within 0.0s; the session "
                       "state is unknown", stage="session", exit_code=EXIT_TIMEOUT,
                       details=self.details)


class _PreviewClient:
    def __init__(self):
        self.requests = []

    def __call__(self, payload):
        self.requests.append(payload)
        if payload.get("op") == "call":
            return {"outcome": "preview", "run_id": RUN_ID,
                    "run_dir": "C:/state/runs/%s" % RUN_ID,
                    "receipt": "C:/state/runs/%s/preview_receipt.json" % RUN_ID,
                    "checks": [], "steps": [], "warnings": [], "preview": {},
                    "diff_summary": {}, "token": "tok-preview-1"}
        raise AssertionError(payload)


class EnvelopeShapeTest(unittest.TestCase):
    def test_timeout_envelope_from_real_mcp_call_tool(self):
        self.assertEqual(EXIT_TIMEOUT, 124)
        self.assertEqual(INTERNAL["HOST_TIMEOUT"][0], EXIT_TIMEOUT)
        client = _TimeoutClient()
        dummy_run = os.path.join(tempfile.gettempdir(), "gxw3_mcp_timeout_no_such_run")
        result = mcp_server.call_tool(
            "save", {"session_id": "s-test", "token": "tok-1", "run_dir": dummy_run,
                     "timeout": 0.02}, client=client)
        self.assertTrue(result["isError"])
        self.assertIn("HOST_TIMEOUT", result["content"][0]["text"])
        request = client.requests[-1]
        self.assertEqual(request["op"], "call")
        self.assertEqual(request["method"], "save")
        self.assertEqual(request["timeout"], 0.02)
        self.assertEqual(request["kwargs"]["token"], "tok-1")
        self.assertNotIn("timeout", request["kwargs"])
        payload = tool.tool_payload(result)
        self.assertEqual(payload["ok"], False)
        self.assertEqual(payload["error"]["code"], "HOST_TIMEOUT")
        self.assertEqual(set(payload["error"]), {"code", "message", "details"})
        check = tool.check_timeout_envelope(result, expected_timeout=0.02)
        self.assertTrue(check["ok"], check["problems"])
        self.assertEqual(check["code"], "HOST_TIMEOUT")
        self.assertEqual(check["outcome"], "outcome_unknown")
        self.assertEqual(check["leave_state"], {"modified": "unknown",
                                                "compiled": "unknown"})
        self.assertEqual(check["session_state"], "unknown")
        self.assertEqual(check["method"], "save")
        self.assertEqual(check["timeout_s"], 0.02)
        self.assertEqual(check["call_id"], CALL_ID)
        self.assertEqual(check["exit_code_class"], 124)
        self.assertIsNone(check["exit_code_in_envelope"])
        self.assertIn("exit_code", check["exit_code_note"])
        # call_id is recorded when present but is not part of the shape contract
        legacy_details = dict(TIMEOUT_DETAILS)
        legacy_details.pop("call_id")
        legacy = _tool_result({"ok": False, "error": {
            "code": "HOST_TIMEOUT", "message": "m", "details": legacy_details}},
            is_error=True)
        self.assertTrue(tool.check_timeout_envelope(legacy)["ok"])
        self.assertIsNone(tool.check_timeout_envelope(legacy)["call_id"])

    def test_timeout_envelope_summary(self):
        client = _TimeoutClient()
        dummy_run = os.path.join(tempfile.gettempdir(), "gxw3_mcp_timeout_no_such_run")
        result = mcp_server.call_tool(
            "save", {"session_id": "s-test", "token": "tok-1", "run_dir": dummy_run,
                     "timeout": 0.02}, client=client)
        summary = tool.envelope_summary(result)
        self.assertTrue(summary["isError"])
        self.assertIs(summary["ok"], False)
        self.assertEqual(summary["error"]["code"], "HOST_TIMEOUT")
        self.assertEqual(summary["error"]["details"]["outcome"], "outcome_unknown")
        self.assertEqual(summary["error"]["details"]["leave_state"],
                         {"modified": "unknown", "compiled": "unknown"})
        self.assertIn("HOST_TIMEOUT", summary["error"]["message"])
        self.assertNotIn("data", summary)

    def test_timeout_classifier_rejects_other_envelopes(self):
        good = _tool_result({"ok": False, "error": {
            "code": "HOST_TIMEOUT", "message": "m", "details": dict(TIMEOUT_DETAILS)}},
            is_error=True)
        self.assertTrue(tool.check_timeout_envelope(good)["ok"])

        committed = _tool_result({"ok": True, "data": {"outcome": "committed"}})
        self.assertFalse(tool.check_timeout_envelope(committed)["ok"])

        bad_variants = []
        details = dict(TIMEOUT_DETAILS, leave_state={"modified": True, "compiled": False})
        bad_variants.append(("leave_state", _tool_result({
            "ok": False, "error": {"code": "HOST_TIMEOUT", "message": "m",
                                   "details": details}}, is_error=True)))
        details = dict(TIMEOUT_DETAILS, outcome="committed")
        bad_variants.append(("outcome", _tool_result({
            "ok": False, "error": {"code": "HOST_TIMEOUT", "message": "m",
                                   "details": details}}, is_error=True)))
        bad_variants.append(("code", _tool_result({
            "ok": False, "error": {"code": "OUTCOME_UNKNOWN", "message": "m",
                                   "details": dict(TIMEOUT_DETAILS)}}, is_error=True)))
        bad_variants.append(("no_details", _tool_result({
            "ok": False, "error": {"code": "HOST_TIMEOUT", "message": "m"}},
            is_error=True)))
        bad_variants.append(("not_iserror", _tool_result({
            "ok": False, "error": {"code": "HOST_TIMEOUT", "message": "m",
                                   "details": dict(TIMEOUT_DETAILS)}})))
        details = dict(TIMEOUT_DETAILS)
        details.pop("session_state")
        bad_variants.append(("session_state", _tool_result({
            "ok": False, "error": {"code": "HOST_TIMEOUT", "message": "m",
                                   "details": details}}, is_error=True)))
        for label, envelope in bad_variants:
            check = tool.check_timeout_envelope(envelope)
            self.assertFalse(check["ok"], label)
            self.assertTrue(check["problems"], label)

    def test_timeout_classifier_checks_timeout_and_method(self):
        envelope = _tool_result({"ok": False, "error": {
            "code": "HOST_TIMEOUT", "message": "m", "details": dict(TIMEOUT_DETAILS)}},
            is_error=True)
        wrong_timeout = tool.check_timeout_envelope(envelope, expected_timeout=0.5)
        self.assertFalse(wrong_timeout["ok"])
        self.assertTrue(any("timeout_s" in problem for problem in wrong_timeout["problems"]))
        wrong_method = tool.check_timeout_envelope(envelope, expected_method="apply_xml")
        self.assertFalse(wrong_method["ok"])
        self.assertTrue(any("method" in problem for problem in wrong_method["problems"]))
        ok_int = tool.check_timeout_envelope(envelope, expected_timeout=0.020)
        self.assertTrue(ok_int["ok"], ok_int["problems"])

    def test_preview_envelope_from_real_mcp_call_tool(self):
        client = _PreviewClient()
        result = mcp_server.call_tool("save", {"session_id": "s1",
                                               "timeout": 0.02}, client=client)
        self.assertFalse(result["isError"])
        request = client.requests[-1]
        self.assertEqual(request["kwargs"], {"dry_run": True})
        self.assertEqual(request["timeout"], 0.02, "timeout must ride on the preview call too")
        check = tool.check_preview_envelope(result)
        self.assertTrue(check["ok"], check["problems"])
        self.assertEqual(check["run_id"], RUN_ID)
        self.assertTrue(check["token_issued"])
        self.assertEqual(check["next_tool"], "save")
        summary = tool.envelope_summary(result)
        self.assertFalse(summary["isError"])
        self.assertEqual(summary["outcome"], "preview")
        self.assertTrue(summary["preview_required"])
        self.assertTrue(summary["has_token"])
        self.assertEqual(summary["run_id"], RUN_ID)
        self.assertIn("receipt", summary)

    def test_preview_classifier_rejects_bad_results(self):
        missing_token = _tool_result({"ok": True, "data": {
            "outcome": "preview", "preview_required": True, "run_id": RUN_ID}})
        self.assertFalse(tool.check_preview_envelope(missing_token)["ok"])
        missing_run = _tool_result({"ok": True, "data": {
            "outcome": "preview", "preview_required": True, "token": "t"}})
        self.assertFalse(tool.check_preview_envelope(missing_run)["ok"])
        wrong_outcome = _tool_result({"ok": True, "data": {
            "outcome": "committed", "preview_required": True, "token": "t",
            "run_id": RUN_ID}})
        self.assertFalse(tool.check_preview_envelope(wrong_outcome)["ok"])
        as_error = _tool_result({"ok": False, "error": {"code": "TOKEN_REPLAYED"}},
                                is_error=True)
        self.assertFalse(tool.check_preview_envelope(as_error)["ok"])

    def test_preview_classifier_reads_next_block(self):
        result = _tool_result({"ok": True, "data": {
            "outcome": "preview", "preview_required": True,
            "next": {"tool": "save", "token": "tok-next", "run_id": RUN_ID}}})
        check = tool.check_preview_envelope(result)
        self.assertTrue(check["ok"], check["problems"])
        self.assertTrue(check["token_issued"])
        self.assertEqual(check["run_id"], RUN_ID)
        self.assertEqual(check["next_tool"], "save")

    def test_tool_payload_prefers_structured_content_then_text(self):
        result = {"content": [{"type": "text", "text": '{"ok": false, "from": "text"}'}],
                  "structuredContent": {"ok": True, "from": "structured"},
                  "isError": False}
        self.assertEqual(tool.tool_payload(result)["from"], "structured")
        result = {"content": [{"type": "text", "text": '{"ok": true, "from": "text"}'}],
                  "structuredContent": ["not", "a", "dict"], "isError": False}
        self.assertEqual(tool.tool_payload(result)["from"], "text")
        self.assertEqual(tool.tool_payload({"content": [{"type": "text",
                                                         "text": "not json"}]}), {})
        self.assertEqual(tool.tool_payload({"content": [{"type": "image", "data": "x"}]}), {})
        self.assertEqual(tool.tool_payload({}), {})
        self.assertEqual(tool.tool_payload(None), {})

    def test_is_tool_ok(self):
        self.assertTrue(tool.is_tool_ok(_tool_result({"ok": True, "data": {}})))
        self.assertFalse(tool.is_tool_ok(_tool_result({"ok": True}, is_error=True)))
        self.assertFalse(tool.is_tool_ok(_tool_result({"ok": False})))
        self.assertFalse(tool.is_tool_ok(_tool_result({"data": {}})))
        self.assertFalse(tool.is_tool_ok(None))
        self.assertFalse(tool.is_tool_ok({}))

    def test_is_result_ok_for_session_tools(self):
        self.assertTrue(tool.is_result_ok(_list_result([INFLIGHT_ROW])))
        self.assertTrue(tool.is_result_ok(_ping_result([])))
        self.assertTrue(tool.is_result_ok(_tool_result({"ok": True, "data": {"x": 1}})))
        self.assertFalse(tool.is_result_ok(_list_result([], error={"code": "X"})))
        self.assertFalse(tool.is_result_ok(_tool_result({"ok": False, "error": {}},
                                                       is_error=True)))
        self.assertFalse(tool.is_result_ok(_tool_result({})))
        self.assertFalse(tool.is_result_ok(None))

    def test_daemon_data_extracts_both_envelope_shapes(self):
        # project tools wrap {ok, data}
        wrapped = _tool_result({"ok": True, "data": {"plc_type": "FX5U"}})
        self.assertEqual(tool.daemon_data(wrapped), {"plc_type": "FX5U"})
        self.assertTrue(tool.is_tool_ok(wrapped))
        # session tools return the daemon data directly
        raw = _list_result([INFLIGHT_ROW])
        self.assertNotIn("ok", tool.tool_payload(raw))
        self.assertNotIn("data", tool.tool_payload(raw))
        self.assertEqual(tool.daemon_data(raw)["sessions"][0]["session_id"], "s-test")
        self.assertEqual(tool.daemon_data(_ping_result([]))["pong"], True)
        # errors / empty shapes
        self.assertEqual(tool.daemon_data(_tool_result({"ok": True})), {})
        self.assertEqual(tool.daemon_data(_tool_result({"ok": True, "data": [1]})), {})
        self.assertEqual(tool.daemon_data(_tool_result({"ok": False, "error": {}},
                                                       is_error=True)), {})
        self.assertEqual(tool.daemon_data(_tool_result({"ok": False, "error": {}})),
                         {})
        self.assertEqual(tool.daemon_data(None), {})

    def test_envelope_summary_committed_success(self):
        summary = tool.envelope_summary(_tool_result({
            "ok": True, "data": {"outcome": "committed", "receipt": "r.json",
                                 "run_id": RUN_ID}}))
        self.assertFalse(summary["isError"])
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["outcome"], "committed")
        self.assertEqual(summary["receipt"], "r.json")
        self.assertEqual(summary["run_id"], RUN_ID)
        self.assertEqual(summary["keys"], ["outcome", "receipt", "run_id"])
        self.assertNotIn("error", summary)

    def test_envelope_summary_truncates_message(self):
        summary = tool.envelope_summary(_tool_result({
            "ok": False, "error": {"code": "X", "message": "m" * 600,
                                   "details": {"a": 1}}}, is_error=True))
        self.assertEqual(len(summary["error"]["message"]), 300)
        self.assertEqual(summary["error"]["details"], {"a": 1})

    def test_envelope_summary_raw_session_tools(self):
        summary = tool.envelope_summary(_list_result([INFLIGHT_ROW]))
        self.assertFalse(summary["isError"])
        self.assertIsNone(summary["ok"])
        self.assertEqual(summary["sessions"], 1)
        self.assertEqual(summary["keys"], ["host_pid", "sessions"])
        summary = tool.envelope_summary(_ping_result([], host_pid=9))
        self.assertTrue(summary["pong"])
        self.assertIn("inflight", summary["keys"])
        summary = tool.envelope_summary(_tool_result({
            "session_id": "s-test", "project_path": "C:/copy/project.gx3",
            "mode": "copy", "state": "open"}))
        self.assertEqual(summary["session_id"], "s-test")
        self.assertIn("project_path", summary["keys"])

    def test_session_tool_results_from_real_mcp_call_tool_are_raw(self):
        class _SessionClient:
            def __init__(self):
                self.requests = []

            def __call__(self, payload):
                self.requests.append(payload)
                op = payload.get("op")
                if op == "ping":
                    return {"pong": True, "pid": 1, "sessions": 1, "host_pid": 9,
                            "idle_timeout": 240, "inflight": [{
                                "session_id": "s-test", "state": "unknown",
                                "inflight": INFLIGHT_ROW["inflight"]}]}
                if op == "list":
                    return {"sessions": [INFLIGHT_ROW], "host_pid": 9}
                if op == "open":
                    return {"session_id": "s-test",
                            "project_path": "C:/copy/project.gx3",
                            "sha256": "a" * 64, "mode": "copy",
                            "owner": {"host_pid": 9, "daemon_pid": 1,
                                      "created_by": "gx3d"},
                            "host_pid": 9, "target": "project", "state": "open",
                            "readonly": False}
                raise AssertionError(payload)

        client = _SessionClient()
        ping = mcp_server.call_tool("ping", {}, client=client)
        self.assertFalse(ping["isError"])
        self.assertNotIn("ok", tool.tool_payload(ping))
        self.assertNotIn("data", tool.tool_payload(ping))
        self.assertTrue(tool.is_result_ok(ping))
        ping_check = tool.check_ping_inflight(tool.daemon_data(ping), "s-test")
        self.assertTrue(ping_check["ok"], ping_check["problems"])

        listed = mcp_server.call_tool("sessions_list", {}, client=client)
        self.assertFalse(listed["isError"])
        row = tool.find_session_row(tool.daemon_data(listed), "s-test")
        row_check = tool.check_inflight_row(row)
        self.assertTrue(row_check["ok"], row_check["problems"])
        self.assertTrue(tool.is_result_ok(listed))

        opened = mcp_server.call_tool("project_open", {"path": "C:/copy/project.gx3"},
                                      client=client)
        self.assertFalse(opened["isError"])
        opened_data = tool.daemon_data(opened)
        self.assertEqual(opened_data["session_id"], "s-test")
        self.assertEqual(opened_data["owner"]["host_pid"], 9)
        self.assertTrue(tool.is_result_ok(opened) and opened_data.get("session_id"))
        self.assertEqual(client.requests[-1]["op"], "open")


# ---------------------------------------------------------------------------
# Session-row / ping classifiers
# ---------------------------------------------------------------------------
class RowClassificationTest(unittest.TestCase):
    def test_find_session_row(self):
        payload = {"sessions": [{"session_id": "s-1", "state": "open"},
                                {"session_id": "s-2", "state": "unknown"}],
                   "host_pid": 5}
        self.assertEqual(tool.find_session_row(payload, "s-2")["state"], "unknown")
        self.assertEqual(tool.find_session_row(payload, "s-missing"), {})
        self.assertEqual(tool.find_session_row(None, "s-1"), {})

    def test_call_map_and_find_inflight_call(self):
        # per-call map (call_id -> call) — the daemon shape
        calls = tool._call_map(INFLIGHT_ROW["inflight"])
        self.assertEqual(list(calls), [CALL_ID])
        self.assertEqual(calls[CALL_ID]["method"], "save")
        # a single call record is tolerated; a flat {method, timed_out} dict is not
        self.assertEqual(tool._call_map({"call_id": CALL_ID, "method": "save"}),
                         {CALL_ID: {"call_id": CALL_ID, "method": "save"}})
        self.assertEqual(tool._call_map({"method": "save", "timed_out": True}), {})
        for empty in (None, [], "x", 3, {}):
            self.assertEqual(tool._call_map(empty), {})
        self.assertEqual(tool.find_inflight_call(INFLIGHT_ROW["inflight"]),
                         (CALL_ID, SAVE_CALL))
        other = {"call_id": "c-other", "method": "save", "timed_out": False}
        queued = {"c-queued": other, CALL_ID: dict(SAVE_CALL)}
        call_id, call = tool.find_inflight_call(queued)
        self.assertEqual(call_id, CALL_ID, "the timed-out call is preferred")
        self.assertTrue(call["timed_out"])
        self.assertEqual(tool.find_inflight_call({"c-queued": other}),
                         ("c-queued", other))
        self.assertEqual(tool.find_inflight_call(
            {"c-x": {"call_id": "c-x", "method": "info"}}), (None, {}))
        self.assertEqual(tool.find_inflight_call(None), (None, {}))
        summary = tool.inflight_summary(queued)
        self.assertEqual([row["call_id"] for row in summary],
                         sorted(["c-queued", CALL_ID]))
        self.assertEqual(set(summary[0]), {"call_id", "method", "phase", "timed_out",
                                          "timed_out_at", "timeout_s"})

    def test_inflight_row(self):
        check = tool.check_inflight_row(INFLIGHT_ROW)
        self.assertTrue(check["ok"], check["problems"])
        self.assertEqual(check["state"], "unknown")
        self.assertEqual(check["call_id"], CALL_ID)
        self.assertEqual(check["call"]["method"], "save")
        self.assertTrue(check["call"]["timed_out"])
        self.assertEqual([row["call_id"] for row in check["calls"]], [CALL_ID])
        self.assertEqual(check["calls"][0]["phase"], "running")

        # a queued second call is listed too; the timed-out save stays selected
        queued_row = dict(INFLIGHT_ROW, inflight=dict(
            INFLIGHT_ROW["inflight"],
            **{"c-queued": {"call_id": "c-queued", "method": "save",
                            "phase": "queued", "timed_out": False}}))
        queued_check = tool.check_inflight_row(queued_row)
        self.assertTrue(queued_check["ok"], queued_check["problems"])
        self.assertEqual(queued_check["call_id"], CALL_ID)
        self.assertEqual(sorted(row["call_id"] for row in queued_check["calls"]),
                         sorted(["c-queued", CALL_ID]))

        # the old flat {method, timed_out} slot is NOT a per-call map any more
        flat = dict(INFLIGHT_ROW, inflight={"method": "save", "timed_out": True,
                                            "timed_out_at": "x"})
        self.assertFalse(tool.check_inflight_row(flat)["ok"])
        no_timed_out = dict(INFLIGHT_ROW, inflight={
            CALL_ID: dict(SAVE_CALL, timed_out=False)})
        self.assertFalse(tool.check_inflight_row(no_timed_out)["ok"])
        wrong_method = dict(INFLIGHT_ROW, inflight={
            CALL_ID: dict(SAVE_CALL, method="apply_xml")})
        self.assertFalse(tool.check_inflight_row(wrong_method)["ok"])
        key_mismatch = dict(INFLIGHT_ROW, inflight={
            "c-wrong-key": dict(SAVE_CALL)})
        key_check = tool.check_inflight_row(key_mismatch)
        self.assertFalse(key_check["ok"])
        self.assertTrue(any("map key" in p for p in key_check["problems"]))
        open_row = dict(INFLIGHT_ROW, state="open")
        self.assertFalse(tool.check_inflight_row(open_row)["ok"])
        self.assertFalse(tool.check_inflight_row({})["ok"])
        self.assertFalse(tool.check_inflight_row(RECOVERED_ROW)["ok"])
        self.assertFalse(tool.check_inflight_row(OPEN_ROW)["ok"])
        no_at = dict(INFLIGHT_ROW, inflight={
            CALL_ID: {"call_id": CALL_ID, "method": "save", "timed_out": True,
                      "timeout_s": 0.02}})
        self.assertFalse(tool.check_inflight_row(no_at)["ok"])
        recovered_while_inflight = dict(INFLIGHT_ROW,
                                        recovered_after_timeout={"method": "save"})
        self.assertFalse(tool.check_inflight_row(recovered_while_inflight)["ok"])

    def test_ping_payload_while_inflight(self):
        payload = {"pong": True, "pid": 1, "sessions": 1, "host_pid": 9,
                   "idle_timeout": 240, "inflight": [
                       {"session_id": "s-test", "state": "unknown",
                        "inflight": INFLIGHT_ROW["inflight"]}]}
        check = tool.check_ping_inflight(payload, "s-test")
        self.assertTrue(check["ok"], check["problems"])
        self.assertTrue(check["pong"])
        self.assertEqual(check["state"], "unknown")
        self.assertEqual(check["call_id"], CALL_ID)
        self.assertEqual(check["call"]["method"], "save")
        self.assertTrue(check["call"]["timed_out"])
        self.assertEqual([row["call_id"] for row in check["calls"]], [CALL_ID])
        self.assertEqual(check["session_entry"]["session_id"], "s-test")

        self.assertFalse(tool.check_ping_inflight(
            {"pong": True, "inflight": []}, "s-test")["ok"])
        self.assertFalse(tool.check_ping_inflight(
            {"pong": True, "inflight": [{"session_id": "s-test",
                                         "state": "unknown",
                                         "inflight": []}]}, "s-test")["ok"])
        self.assertFalse(tool.check_ping_inflight(
            {"pong": False, "inflight": payload["inflight"]}, "s-test")["ok"])
        self.assertFalse(tool.check_ping_inflight(
            {"pong": True, "inflight": [{"session_id": "other", "state": "unknown",
                                         "inflight": INFLIGHT_ROW["inflight"]}]},
            "s-test")["ok"])
        self.assertFalse(tool.check_ping_inflight(
            {"pong": True, "inflight": [{"session_id": "s-test", "state": "open",
                                         "inflight": INFLIGHT_ROW["inflight"]}]},
            "s-test")["ok"])
        self.assertFalse(tool.check_ping_inflight(
            {"pong": True, "inflight": [{"session_id": "s-test",
                                         "state": "unknown",
                                         "inflight": {"method": "save",
                                                      "timed_out": True}}]},
            "s-test")["ok"], "the old flat inflight slot must fail")
        recovered_ping = {"pong": True, "inflight": []}
        self.assertFalse(tool.check_ping_inflight(recovered_ping, "s-test")["ok"])

    def test_recovered_row(self):
        check = tool.check_recovered_row(RECOVERED_ROW)
        self.assertTrue(check["ok"], check["problems"])
        # corrected (F4/t24): the late completion leaves the state unknown
        self.assertEqual(check["state"], "unknown")
        self.assertEqual(check["call_id"], CALL_ID)
        self.assertEqual(check["recovered_after_timeout"]["method"], "save")
        self.assertIsNone(check["recovered_after_timeout"]["error"])
        self.assertIsNone(check["inflight"])

        # the old F4 behaviour (late completion => state open) must fail now
        old_open = dict(RECOVERED_ROW, state="open")
        old_check = tool.check_recovered_row(old_open)
        self.assertFalse(old_check["ok"])
        self.assertTrue(any("row.state" in p for p in old_check["problems"]))
        still_inflight = dict(RECOVERED_ROW, inflight=INFLIGHT_ROW["inflight"])
        self.assertFalse(tool.check_recovered_row(still_inflight)["ok"])
        errored = dict(RECOVERED_ROW, recovered_after_timeout={
            "method": "save", "at": "x", "error": "HostError", "call_id": CALL_ID})
        self.assertFalse(tool.check_recovered_row(errored)["ok"])
        no_marker = {"session_id": "s-test", "state": "unknown", "inflight": None}
        self.assertFalse(tool.check_recovered_row(no_marker)["ok"])
        wrong_method = dict(RECOVERED_ROW, recovered_after_timeout={
            "method": "apply_xml", "at": "x", "error": None, "call_id": CALL_ID})
        self.assertFalse(tool.check_recovered_row(wrong_method)["ok"])
        no_call_id = dict(RECOVERED_ROW, recovered_after_timeout={
            "method": "save", "at": "x", "error": None})
        self.assertFalse(tool.check_recovered_row(no_call_id)["ok"])
        skipped = dict(RECOVERED_ROW, recovered_after_timeout={
            "method": "save", "at": "x", "error": None, "call_id": CALL_ID,
            "skipped": True, "note": "still queued when the caller timed out"})
        skipped_check = tool.check_recovered_row(skipped)
        self.assertFalse(skipped_check["ok"])
        self.assertTrue(any("NOT executed" in p for p in skipped_check["problems"]))
        late = dict(RECOVERED_ROW, recovered_after_timeout={
            "method": "save", "at": "x", "error": None, "call_id": CALL_ID,
            "late": True})
        self.assertTrue(tool.check_recovered_row(late)["ok"])
        self.assertFalse(tool.check_recovered_row({})["ok"])
        self.assertFalse(tool.check_recovered_row(None)["ok"])

    def test_open_row(self):
        check = tool.check_open_row(OPEN_ROW)
        self.assertTrue(check["ok"], check["problems"])
        self.assertEqual(check["state"], "open")
        self.assertEqual(check["recovered_after_timeout"]["method"], "save")
        self.assertEqual(check["recovered_after_timeout"]["call_id"], CALL_ID)
        self.assertIsNone(check["inflight"])

        # still unknown (late completion only) is not open yet
        unknown = dict(OPEN_ROW, state="unknown")
        unknown_check = tool.check_open_row(unknown)
        self.assertFalse(unknown_check["ok"])
        self.assertTrue(any("row.state" in p for p in unknown_check["problems"]))
        still_inflight = dict(OPEN_ROW, inflight=INFLIGHT_ROW["inflight"])
        self.assertFalse(tool.check_open_row(still_inflight)["ok"])
        no_record = {"session_id": "s-test", "state": "open"}
        self.assertFalse(tool.check_open_row(no_record)["ok"])
        wrong_method = dict(OPEN_ROW, recovered_after_timeout={
            "method": "apply_xml", "at": "x", "error": None, "call_id": CALL_ID})
        self.assertFalse(tool.check_open_row(wrong_method)["ok"])
        self.assertFalse(tool.check_open_row({})["ok"])
        self.assertFalse(tool.check_open_row(None)["ok"])


# ---------------------------------------------------------------------------
# Late-completion polling
# ---------------------------------------------------------------------------
class PollRecoveredTest(unittest.TestCase):
    def test_poll_breaks_when_inflight_clears(self):
        responses = iter([
            _list_result([INFLIGHT_ROW]),
            _list_result([INFLIGHT_ROW]),
            _list_result([RECOVERED_ROW]),
        ])
        calls = []

        def list_call():
            calls.append(1)
            return next(responses)

        clock = _Clock()
        late = tool.poll_until_recovered(list_call, "s-test", wait_s=5.0,
                                         interval_s=0.5, clock=clock, sleep=clock.sleep)
        self.assertTrue(late["ok"], late)
        self.assertEqual(late["polls"], 3)
        self.assertEqual(len(calls), 3)
        self.assertEqual(late["waited_s"], 1.0)
        # corrected semantics: the late completion clears inflight and records
        # recovered_after_timeout, but the state stays unknown
        self.assertEqual(late["state"], "unknown")
        self.assertIsNone(late["inflight"])
        self.assertEqual(late["recovered_after_timeout"]["method"], "save")
        self.assertEqual(late["call_id"], CALL_ID)
        self.assertEqual(late["poll_errors"], [])
        self.assertTrue(late["recovered"]["ok"])

    def test_poll_times_out_if_never_recovered(self):
        calls = []

        def list_call():
            calls.append(1)
            return _list_result([INFLIGHT_ROW])

        clock = _Clock()
        late = tool.poll_until_recovered(list_call, "s-test", wait_s=1.0,
                                         interval_s=0.5, clock=clock, sleep=clock.sleep)
        self.assertFalse(late["ok"])
        self.assertEqual(late["polls"], 3)
        self.assertEqual(len(calls), 3)
        self.assertEqual(late["waited_s"], 1.0)
        self.assertEqual(late["state"], "unknown")
        self.assertIn(CALL_ID, late["inflight"])
        self.assertFalse(late["recovered"]["ok"])
        problems = " ".join(late["recovered"]["problems"])
        self.assertIn("inflight", problems)
        self.assertIn("recovered_after_timeout", problems)

    def test_poll_stops_early_when_session_row_disappears(self):
        clock = _Clock()
        late = tool.poll_until_recovered(lambda: _list_result([]), "s-test",
                                         wait_s=10.0, interval_s=0.5,
                                         clock=clock, sleep=clock.sleep)
        self.assertFalse(late["ok"])
        self.assertEqual(late["polls"], 1)
        self.assertEqual(late["poll_errors"], [{"poll": 1, "code": "session_row_missing"}])
        self.assertEqual(late["waited_s"], 0.0)

    def test_poll_retries_tool_error_until_recovered(self):
        responses = iter([
            _list_result(None, error={"code": "SESSION_ERROR", "message": "boom"}),
            _list_result([INFLIGHT_ROW]),
            _list_result([RECOVERED_ROW]),
        ])
        clock = _Clock()
        late = tool.poll_until_recovered(lambda: next(responses), "s-test", wait_s=5.0,
                                         interval_s=0.5, clock=clock, sleep=clock.sleep)
        self.assertTrue(late["ok"], late)
        self.assertEqual(late["polls"], 3)
        self.assertEqual(late["poll_errors"], [{"poll": 1, "code": "SESSION_ERROR"}])

    def test_poll_propagates_mcp_transport_death(self):
        calls = []

        def dead():
            calls.append(1)
            raise tool.McpTransportError("MCP child closed stdout before answering "
                                         "JSON-RPC id 2 (exit code 1)", exit_code=1)

        clock = _Clock()
        with self.assertRaises(tool.McpTransportError) as ctx:
            tool.poll_until_recovered(dead, "s-test", wait_s=10.0, interval_s=0.5,
                                      clock=clock, sleep=clock.sleep)
        self.assertEqual(ctx.exception.exit_code, 1)
        self.assertEqual(len(calls), 1, "a dead MCP child must not be polled until the deadline")

    def test_poll_propagates_protocol_error(self):
        def bad():
            raise tool.McpProtocolError("JSON-RPC error -32601: method not found")

        clock = _Clock()
        with self.assertRaises(tool.McpProtocolError):
            tool.poll_until_recovered(bad, "s-test", wait_s=10.0,
                                      clock=clock, sleep=clock.sleep)

    def test_poll_row_without_recovery_record_fails(self):
        # inflight cleared but no recovered_after_timeout was recorded: not recovered
        row = {"session_id": "s-test", "state": "unknown", "inflight": None}
        clock = _Clock()
        late = tool.poll_until_recovered(lambda: _list_result([row]), "s-test",
                                         wait_s=5.0, interval_s=0.5,
                                         clock=clock, sleep=clock.sleep)
        self.assertFalse(late["ok"])
        self.assertEqual(late["polls"], 1)
        self.assertEqual(late["state"], "unknown")
        self.assertFalse(late["recovered"]["ok"])
        self.assertTrue(any("recovered_after_timeout" in p
                            for p in late["recovered"]["problems"]))


class PollOpenTest(unittest.TestCase):
    def test_poll_until_open_waits_for_state_open(self):
        responses = iter([_list_result([RECOVERED_ROW]),
                          _list_result([RECOVERED_ROW]),
                          _list_result([OPEN_ROW])])
        calls = []

        def list_call():
            calls.append(1)
            return next(responses)

        clock = _Clock()
        opened = tool.poll_until_open(list_call, "s-test", wait_s=5.0,
                                      interval_s=0.5, clock=clock, sleep=clock.sleep)
        self.assertTrue(opened["ok"], opened)
        self.assertEqual(opened["polls"], 3)
        self.assertEqual(len(calls), 3)
        self.assertEqual(opened["waited_s"], 1.0)
        self.assertEqual(opened["state"], "open")
        self.assertIsNone(opened["inflight"])
        self.assertEqual(opened["recovered_after_timeout"]["call_id"], CALL_ID)
        self.assertTrue(opened["open"]["ok"])
        self.assertEqual(opened["poll_errors"], [])

    def test_poll_until_open_times_out_while_still_unknown(self):
        clock = _Clock()
        opened = tool.poll_until_open(lambda: _list_result([RECOVERED_ROW]), "s-test",
                                      wait_s=1.0, interval_s=0.5, clock=clock,
                                      sleep=clock.sleep)
        self.assertFalse(opened["ok"])
        self.assertEqual(opened["polls"], 3)
        self.assertEqual(opened["state"], "unknown")
        self.assertTrue(any("row.state" in p for p in opened["open"]["problems"]))

    def test_poll_until_open_retries_tool_error(self):
        responses = iter([
            _list_result(None, error={"code": "SESSION_ERROR", "message": "boom"}),
            _list_result([OPEN_ROW]),
        ])
        clock = _Clock()
        opened = tool.poll_until_open(lambda: next(responses), "s-test", wait_s=5.0,
                                      interval_s=0.5, clock=clock, sleep=clock.sleep)
        self.assertTrue(opened["ok"], opened)
        self.assertEqual(opened["polls"], 2)
        self.assertEqual(opened["poll_errors"], [{"poll": 1, "code": "SESSION_ERROR"}])

    def test_poll_until_open_missing_row_fails(self):
        clock = _Clock()
        opened = tool.poll_until_open(lambda: _list_result([]), "s-test", wait_s=5.0,
                                      interval_s=0.5, clock=clock, sleep=clock.sleep)
        self.assertFalse(opened["ok"])
        self.assertEqual(opened["polls"], 1)
        self.assertEqual(opened["poll_errors"], [{"poll": 1, "code": "session_row_missing"}])


class HostExitWaitTest(unittest.TestCase):
    """t34: host_stopped must judge the settled state after stop_daemon()."""

    def test_no_pid_returns_not_alive(self):
        called = []
        out = tool.wait_host_exit(None, alive=lambda pid: called.append(pid) or True)
        self.assertEqual(out, {"waited_s": 0.0, "samples": 0, "alive": False})
        self.assertEqual(called, [])

    def test_returns_immediately_when_host_already_gone(self):
        clock = _Clock()
        pids = []
        out = tool.wait_host_exit(4321, alive=lambda pid: pids.append(pid) or False,
                                  clock=clock, sleep=clock.sleep)
        self.assertEqual(out, {"waited_s": 0.0, "samples": 1, "alive": False})
        self.assertEqual(pids, [4321])

    def test_polls_until_the_host_exits(self):
        clock = _Clock()
        probes = iter([True, True, False])
        out = tool.wait_host_exit(77, timeout=15.0, interval=0.2,
                                  alive=lambda pid: next(probes), clock=clock,
                                  sleep=clock.sleep)
        self.assertEqual(out, {"waited_s": 0.4, "samples": 3, "alive": False})

    def test_times_out_while_the_host_is_still_alive(self):
        clock = _Clock()
        out = tool.wait_host_exit(77, timeout=1.0, interval=0.2,
                                  alive=lambda pid: True, clock=clock,
                                  sleep=clock.sleep)
        self.assertEqual(out["alive"], True)
        self.assertEqual(out["samples"], 6)
        self.assertEqual(out["waited_s"], 1.0)

    def test_first_probe_after_stop_is_not_immediately_final(self):
        # the old immediate _alive() check failed t34 runs: 2 alive samples then gone
        clock = _Clock()
        probes = iter([True, False])
        out = tool.wait_host_exit(9, timeout=15.0, interval=0.2,
                                  alive=lambda pid: next(probes), clock=clock,
                                  sleep=clock.sleep)
        self.assertEqual(out["alive"], False)
        self.assertEqual(out["waited_s"], 0.2)


# ---------------------------------------------------------------------------
# Receipt classification
# ---------------------------------------------------------------------------
class ReceiptShapeTest(unittest.TestCase):
    def test_committed_receipt_passes(self):
        check = tool.check_committed_receipt(_receipt(), expected_run_id=RUN_ID)
        self.assertTrue(check["ok"], check["problems"])
        self.assertEqual(check["op"], "save")
        self.assertEqual(check["outcome"], "committed")
        self.assertEqual(check["run_id"], RUN_ID)
        self.assertTrue(check["cold_reopen"]["ok"])
        self.assertTrue(check["cold_reopen"]["equal"])
        self.assertEqual(check["cold_reopen"]["diff"], "equal")
        self.assertTrue(check["token_consumed"])
        self.assertEqual(check["failed_checks"], [])
        self.assertEqual(check["checks_total"], 2)
        self.assertEqual(check["duration_s"], 12.5)

    def test_cold_reopen_equal_via_diff_summary_only(self):
        receipt = _receipt(cold_reopen={"ok": True, "diff_summary": {"equal": True},
                                        "errors": []})
        check = tool.check_committed_receipt(receipt)
        self.assertTrue(check["ok"], check["problems"])
        self.assertTrue(check["cold_reopen"]["equal"])

    def test_non_committed_receipt_fails(self):
        for outcome in ("outcome_unknown", "rejected", "saved_unverified", "no_op",
                        "rolled_back", None):
            check = tool.check_committed_receipt(_receipt(outcome=outcome))
            self.assertFalse(check["ok"], outcome)
            self.assertTrue(any("outcome" in p for p in check["problems"]), outcome)

    def test_receipt_op_and_run_id_must_match(self):
        self.assertFalse(tool.check_committed_receipt(_receipt(op="apply_xml"))["ok"])
        self.assertFalse(tool.check_committed_receipt(
            _receipt(), expected_run_id="other-run")["ok"])
        self.assertTrue(tool.check_committed_receipt(_receipt())["ok"])

    def test_bad_cold_reopen_fails(self):
        not_ok = _receipt(cold_reopen={"ok": False, "diff": "equal",
                                       "diff_summary": {"equal": True}})
        check = tool.check_committed_receipt(not_ok)
        self.assertFalse(check["ok"])
        self.assertTrue(any("cold_reopen.ok" in p for p in check["problems"]))
        different = _receipt(cold_reopen={"ok": True, "diff": "different",
                                          "diff_summary": {"equal": False}})
        check = tool.check_committed_receipt(different)
        self.assertFalse(check["ok"])
        self.assertFalse(check["cold_reopen"]["equal"])
        missing = _receipt(cold_reopen=None)
        self.assertFalse(tool.check_committed_receipt(missing)["ok"])

    def test_failed_receipt_check_fails(self):
        receipt = _receipt(checks=[{"name": "preflight_ok", "ok": True},
                                   {"name": "cold_reopen", "ok": True},
                                   {"name": "readback", "ok": False}])
        check = tool.check_committed_receipt(receipt)
        self.assertFalse(check["ok"])
        self.assertEqual(check["failed_checks"], ["readback"])
        self.assertTrue(any("readback" in p for p in check["problems"]))
        no_cold_check = _receipt(checks=[{"name": "preflight_ok", "ok": True}])
        self.assertFalse(tool.check_committed_receipt(no_cold_check)["ok"])

    def test_token_must_be_consumed(self):
        self.assertFalse(tool.check_committed_receipt(_receipt(token=None))["ok"])
        self.assertFalse(tool.check_committed_receipt(
            _receipt(token={"run_id": RUN_ID, "consumed": False}))["ok"])
        check = tool.check_committed_receipt(_receipt(token=None))
        self.assertTrue(any("token" in p for p in check["problems"]))

    def test_receipt_not_an_object(self):
        for bad in (None, [], "x", 3):
            check = tool.check_committed_receipt(bad)
            self.assertFalse(check["ok"])
            self.assertEqual(check["problems"], ["receipt is not a JSON object"])

    def test_receipt_file_sha_matches_copy(self):
        receipt = _receipt(after={"file_sha256": "b" * 64})
        ok = tool.check_receipt_file_sha(receipt, "b" * 64)
        self.assertTrue(ok["ok"], ok["problems"])
        self.assertEqual(ok["receipt_sha"], "b" * 64)
        self.assertEqual(ok["copy_sha"], "b" * 64)

        mismatch = tool.check_receipt_file_sha(receipt, "c" * 64)
        self.assertFalse(mismatch["ok"])
        self.assertTrue(mismatch["problems"])

        missing = tool.check_receipt_file_sha({}, "b" * 64)
        self.assertFalse(missing["ok"])
        self.assertIn("missing", missing["problems"][0])

        no_copy_sha = tool.check_receipt_file_sha(receipt, None)
        self.assertFalse(no_copy_sha["ok"])


class ReceiptIdentityTest(unittest.TestCase):
    """t33: the apply receipt carries the APPLY run_id, the preview record the
    PREVIEW run_id, and both live in the preview run_dir.

    ``run_live`` used to pass ``expected_run_id=preview_run_id`` to
    ``check_committed_receipt``; a two-step MCP apply legitimately gets its own
    run_id (``receipt.token.run_id``), so that expectation failed on live
    evidence (receipt ...ed5374 vs preview ...bec345; ...80675c vs ...61ae1d).
    """

    def test_apply_run_id_is_the_token_run_id(self):
        receipt = _apply_receipt()
        check = tool.check_receipt_identity(receipt, _preview_receipt(),
                                             PREVIEW_RUN_ID)
        self.assertTrue(check["ok"], check["problems"])
        self.assertEqual(check["receipt_run_id"], APPLY_RUN_ID)
        self.assertEqual(check["apply_token_run_id"], APPLY_RUN_ID)
        self.assertEqual(check["preview_run_id"], PREVIEW_RUN_ID)
        self.assertEqual(check["preview_receipt_run_id"], PREVIEW_RUN_ID)
        self.assertTrue(check["apply_run_id_differs_from_preview"])
        pinned = tool.check_committed_receipt(
            receipt, expected_run_id=(receipt.get("token") or {}).get("run_id"))
        self.assertTrue(pinned["ok"], pinned["problems"])

    def test_old_preview_run_id_expectation_would_fail(self):
        receipt = _apply_receipt()
        old = tool.check_committed_receipt(receipt, expected_run_id=PREVIEW_RUN_ID)
        self.assertFalse(old["ok"])
        self.assertEqual(old["problems"],
                         ["receipt.run_id is %r, expected %r"
                          % (APPLY_RUN_ID, PREVIEW_RUN_ID)])
        # the corrected expectation (the apply token's run_id) passes on the
        # very same receipt
        new = tool.check_committed_receipt(
            receipt, expected_run_id=(receipt.get("token") or {}).get("run_id"))
        self.assertTrue(new["ok"], new["problems"])

    def test_receipt_run_id_must_equal_the_apply_token_run_id(self):
        receipt = _apply_receipt(run_id="20261226T085407Z-deadbe")
        check = tool.check_receipt_identity(receipt, _preview_receipt(),
                                             PREVIEW_RUN_ID)
        self.assertFalse(check["ok"])
        self.assertTrue(any("apply token run_id" in p for p in check["problems"]),
                        check["problems"])

    def test_apply_token_block_with_run_id_is_required(self):
        for token in (None, {"consumed": True}, "not-a-dict"):
            receipt = _apply_receipt(token=token)
            check = tool.check_receipt_identity(receipt, _preview_receipt(),
                                                 PREVIEW_RUN_ID)
            self.assertFalse(check["ok"], token)
            self.assertTrue(any("token" in p for p in check["problems"]), token)
            self.assertIsNone(check["apply_token_run_id"])

    def test_preview_record_run_id_and_shape_pinned(self):
        receipt = _apply_receipt()
        wrong_id = tool.check_receipt_identity(
            receipt, _preview_receipt(run_id=APPLY_RUN_ID), PREVIEW_RUN_ID)
        self.assertFalse(wrong_id["ok"])
        self.assertTrue(any("preview_receipt.run_id" in p
                            for p in wrong_id["problems"]), wrong_id["problems"])
        missing = tool.check_receipt_identity(receipt, None, PREVIEW_RUN_ID)
        self.assertFalse(missing["ok"])
        self.assertIn("preview_receipt.json is missing or not a JSON object",
                      missing["problems"])
        wrong_outcome = tool.check_receipt_identity(
            receipt, _preview_receipt(outcome="committed"), PREVIEW_RUN_ID)
        self.assertFalse(wrong_outcome["ok"])
        self.assertTrue(any("preview_receipt.outcome" in p
                            for p in wrong_outcome["problems"]))
        wrong_op = tool.check_receipt_identity(
            receipt, _preview_receipt(op="apply_xml"), PREVIEW_RUN_ID)
        self.assertFalse(wrong_op["ok"])
        self.assertTrue(any("preview_receipt.op" in p
                            for p in wrong_op["problems"]))
        no_preview_id = tool.check_receipt_identity(
            receipt, _preview_receipt(), None)
        self.assertFalse(no_preview_id["ok"])
        self.assertTrue(any("preview run_id is missing" in p
                            for p in no_preview_id["problems"]))

    def _collect_fixture(self, *, preview_receipt=True, receipt=True,
                         receipt_sha=True):
        work = tempfile.mkdtemp(prefix="gxw3_t33_receipt_")
        self.addCleanup(lambda: shutil.rmtree(work, ignore_errors=True))
        preview_dir = os.path.join(work, "runs", PREVIEW_RUN_ID)
        run_dir = os.path.join(work, "run")
        os.makedirs(preview_dir)
        os.makedirs(run_dir)
        copy_path = os.path.join(work, "copy.gx3")
        with open(copy_path, "wb") as handle:
            handle.write(b"project-bytes")
        copy_sha = state.sha256_file(copy_path)
        if receipt:
            state.write_json(os.path.join(preview_dir, "receipt.json"),
                             _apply_receipt(
                                 after={"file_sha256": copy_sha if receipt_sha
                                        else "0" * 64}))
        if preview_receipt:
            state.write_json(os.path.join(preview_dir, "preview_receipt.json"),
                             _preview_receipt())
        return preview_dir, run_dir, copy_path

    def test_collect_committed_receipt_copies_and_passes(self):
        preview_dir, run_dir, copy_path = self._collect_fixture()
        step, checks = tool.collect_committed_receipt(
            preview_dir, run_dir, copy_path, PREVIEW_RUN_ID)
        self.assertTrue(checks["committed_receipt"],
                        step["check"]["problems"] + step["identity"]["problems"])
        self.assertTrue(checks["receipt_file_sha_matches_copy"],
                        step["file_sha"]["problems"])
        self.assertTrue(step["found"])
        self.assertTrue(step["in_preview_run_dir"])
        self.assertEqual(step["expected_path"],
                         os.path.join(preview_dir, "receipt.json"))
        self.assertEqual(step["copied_to"], os.path.join(run_dir, "receipt.json"))
        self.assertEqual(step["check"]["run_id"], APPLY_RUN_ID)
        self.assertEqual(step["check"]["run_id"],
                         step["identity"]["apply_token_run_id"])
        self.assertTrue(step["preview_receipt_found"])
        self.assertEqual(step["identity"]["preview_receipt_run_id"],
                         PREVIEW_RUN_ID)
        self.assertEqual(step["preview_receipt_copied_to"],
                         os.path.join(run_dir, "preview_receipt.json"))
        for name in ("receipt.json", "preview_receipt.json"):
            self.assertEqual(state.read_json(os.path.join(preview_dir, name)),
                             state.read_json(os.path.join(run_dir, name)))
        # the whole step is JSON-safe for results.json
        json.dumps(step, default=str)

    def test_collect_requires_the_preview_record_and_its_run_id(self):
        preview_dir, run_dir, copy_path = self._collect_fixture(
            preview_receipt=False)
        step, checks = tool.collect_committed_receipt(
            preview_dir, run_dir, copy_path, PREVIEW_RUN_ID)
        self.assertFalse(checks["committed_receipt"])
        self.assertTrue(step["check"]["ok"], step["check"]["problems"])
        self.assertFalse(step["preview_receipt_found"])
        self.assertIsNone(step["preview_receipt_copied_to"])
        self.assertIn("preview_receipt.json is missing or not a JSON object",
                      step["identity"]["problems"])
        # the file-sha check is independent of the identity check
        self.assertTrue(checks["receipt_file_sha_matches_copy"])

        preview_dir, run_dir, copy_path = self._collect_fixture()
        step, checks = tool.collect_committed_receipt(
            preview_dir, run_dir, copy_path, "another-preview-run")
        self.assertFalse(checks["committed_receipt"])
        self.assertTrue(any("preview_receipt.run_id" in p
                            for p in step["identity"]["problems"]))

    def test_collect_fails_when_receipt_is_missing_or_sha_differs(self):
        preview_dir, run_dir, copy_path = self._collect_fixture(receipt=False)
        step, checks = tool.collect_committed_receipt(
            preview_dir, run_dir, copy_path, PREVIEW_RUN_ID)
        self.assertFalse(checks["committed_receipt"])
        self.assertFalse(checks["receipt_file_sha_matches_copy"])
        self.assertFalse(step["found"])
        self.assertIsNone(step["copied_to"])

        preview_dir, run_dir, copy_path = self._collect_fixture(receipt_sha=False)
        step, checks = tool.collect_committed_receipt(
            preview_dir, run_dir, copy_path, PREVIEW_RUN_ID)
        # committed_receipt keeps its meaning (receipt + identity); the copy-sha
        # match is its own separate check
        self.assertTrue(checks["committed_receipt"], step["check"]["problems"])
        self.assertFalse(checks["receipt_file_sha_matches_copy"])
        self.assertFalse(step["file_sha"]["ok"])


# ---------------------------------------------------------------------------
# Results document + exit codes
# ---------------------------------------------------------------------------
class ResultsJsonShapeTest(unittest.TestCase):
    def test_new_results_shape(self):
        results = tool.new_results(run_dir="C:/run", project="C:/src.gx3", timeout=0.02)
        self.assertEqual(set(results), {"ts", "script", "engine", "timeout_s",
                                        "source", "run_dir", "steps", "checks",
                                        "notes", "summary"})
        self.assertEqual(results["script"], "live_mcp_timeout.py")
        self.assertEqual(results["engine"], "GX Works3 1.130.0.1 / FX5U")
        self.assertEqual(results["timeout_s"], 0.02)
        self.assertEqual(results["source"], "C:/src.gx3")
        self.assertEqual(results["run_dir"], "C:/run")
        self.assertEqual(results["steps"], {})
        self.assertEqual(results["checks"], {})
        self.assertEqual(results["notes"], list(tool.NOTES))
        self.assertEqual(results["summary"], {"ok": None, "passed": [], "failed": [],
                                              "missing": [], "blocked": None})
        # the whole document is JSON-serializable
        json.loads(json.dumps(results))
        self.assertEqual(set(tool.REQUIRED_CHECKS), {
            "tools_list_save_timeout", "project_open", "read_before_timeout",
            "save_preview_token", "timeout_envelope", "ping_while_inflight",
            "sessions_list_while_inflight", "late_completion_recovered",
            "call_after_recovery", "committed_receipt",
            "receipt_file_sha_matches_copy", "source_unchanged",
            "daemon_stopped", "no_locks_left", "host_stopped"})
        # the corrected state machine is recorded in the notes; the extra
        # (non-required) checks pin the post-timeout reopen and the call_id link
        self.assertTrue(any("unknown" in note and "recovered_after_timeout" in note
                            for note in tool.NOTES), tool.NOTES)
        self.assertTrue(any("call_id" in note for note in tool.NOTES), tool.NOTES)
        self.assertNotIn("session_open_after_call", tool.REQUIRED_CHECKS)
        self.assertNotIn("call_id_linked", tool.REQUIRED_CHECKS)

    def test_summary_ok_when_all_checks_pass(self):
        results = tool.new_results()
        results["checks"] = {"b": True, "a": True}
        summary = tool.summarize(results, required=("a", "b"))
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["passed"], ["a", "b"])
        self.assertEqual(summary["failed"], [])
        self.assertEqual(summary["missing"], [])
        self.assertEqual(summary["checks_total"], 2)
        self.assertIsNone(summary["error"])
        self.assertIsNone(summary["blocked"])

    def test_summary_missing_required_check_fails(self):
        results = tool.new_results()
        results["checks"] = {"a": True}
        summary = tool.summarize(results, required=("a", "b"))
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["missing"], ["b"])
        self.assertEqual(summary["failed"], ["missing:b"])
        self.assertEqual(summary["passed"], ["a"])

    def test_summary_failed_check(self):
        results = tool.new_results()
        results["checks"] = {"a": True, "b": False, "c": None}
        summary = tool.summarize(results, required=("a", "b", "c"))
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["failed"], ["b", "c"])
        self.assertEqual(summary["passed"], ["a"])

    def test_summary_blocked_and_error(self):
        results = tool.new_results()
        results["checks"] = {"a": True}
        results["blocked"] = "project source missing: C:/x.gx3"
        summary = tool.summarize(results, required=("a",))
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["blocked"], "project source missing: C:/x.gx3")

        results = tool.new_results()
        results["checks"] = {"a": True}
        results["error"] = tool.error_info(
            tool.McpTransportError("MCP child closed stdout (exit code 1)", exit_code=1))
        summary = tool.summarize(results, required=("a",))
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["error"], "McpTransportError")

        results = tool.new_results()
        results["checks"] = {"a": True}
        results["error"] = {"type": "RuntimeError", "message": "x", "code": None,
                            "exit_code": None}
        summary = tool.summarize(results, required=("a",))
        self.assertEqual(summary["error"], "RuntimeError")

    def test_summary_without_checks_is_not_ok(self):
        summary = tool.summarize(tool.new_results())
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["checks_total"], 0)

    def test_finish_results_writes_file_and_exit_codes(self):
        work = tempfile.mkdtemp(prefix="gxw3_mcp_timeout_tool_")
        self.addCleanup(lambda: shutil.rmtree(work, ignore_errors=True))
        path = os.path.join(work, "run", "results.json")
        results = tool.new_results(run_dir=os.path.join(work, "run"),
                                   project="C:/src.gx3", timeout=0.02)
        results["checks"] = {name: True for name in tool.REQUIRED_CHECKS}
        results["steps"]["timeout_call"] = {"checks": {"exit_code_class": 124}}
        code = tool.finish_results(results, path)
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(path))
        self.assertFalse(os.path.exists(os.path.join(tool.WORK_ROOT, "results.json.tmp")))
        with open(path, encoding="utf-8") as handle:
            written = json.load(handle)
        self.assertEqual(written, results)
        self.assertTrue(written["summary"]["ok"])
        self.assertEqual(written["summary"]["passed"],
                         sorted(tool.REQUIRED_CHECKS))

        failed = tool.new_results(run_dir=os.path.join(work, "run2"))
        failed["checks"] = {name: True for name in tool.REQUIRED_CHECKS}
        failed["checks"]["timeout_envelope"] = False
        self.assertEqual(tool.finish_results(failed, os.path.join(work, "run2",
                                                                  "results.json")), 1)
        self.assertFalse(failed["summary"]["ok"])
        self.assertEqual(failed["summary"]["failed"], ["timeout_envelope"])

        blocked = tool.new_results(run_dir=os.path.join(work, "run3"))
        blocked["blocked"] = "project source missing"
        self.assertEqual(tool.finish_results(blocked, os.path.join(work, "run3",
                                                                   "results.json")), 2)

    def test_finish_results_records_error_exit_1(self):
        work = tempfile.mkdtemp(prefix="gxw3_mcp_timeout_tool_")
        self.addCleanup(lambda: shutil.rmtree(work, ignore_errors=True))
        results = tool.new_results(run_dir=work)
        results["error"] = tool.error_info(
            tool.McpTransportError("MCP child closed stdout", exit_code=1))
        code = tool.finish_results(results, os.path.join(work, "results.json"))
        self.assertEqual(code, 1)
        self.assertFalse(results["summary"]["ok"])
        self.assertEqual(results["summary"]["error"], "McpTransportError")

    def test_latest_results_path_only_for_stamped_run_dirs(self):
        inside = os.path.join(tool.WORK_ROOT, "20990101T000000")
        self.assertEqual(tool.latest_results_path(inside),
                         os.path.join(tool.WORK_ROOT, "results.json"))
        work = tempfile.mkdtemp(prefix="gxw3_mcp_timeout_tool_")
        self.addCleanup(lambda: shutil.rmtree(work, ignore_errors=True))
        self.assertIsNone(tool.latest_results_path(work))
        self.assertIsNone(tool.latest_results_path(tool.WORK_ROOT))

    def test_default_run_dir(self):
        stamped = tool.default_run_dir("20261226T170000")
        self.assertEqual(stamped, os.path.join(tool.WORK_ROOT, "20261226T170000"))
        auto = tool.default_run_dir()
        self.assertEqual(os.path.dirname(auto), tool.WORK_ROOT)
        self.assertRegex(os.path.basename(auto), r"^\d{8}T\d{6}$")


# ---------------------------------------------------------------------------
# Child environment / launch helpers
# ---------------------------------------------------------------------------
class ChildEnvTest(unittest.TestCase):
    def test_child_env_strips_session_vars_and_sets_pythonpath(self):
        base = {"GXW3HOST_PORT": "1234", "GXW3HOST_TOKEN": "host-secret",
                "GX3_SESSION_PORT": "5678",
                "GX3_SESSION_TOKEN": "secret", "PYTHONPATH": "C:/other",
                "KEEP": "yes"}
        env = tool.child_env(root="C:/repo", base=base)
        for key in ("GXW3HOST_PORT", "GXW3HOST_TOKEN", "GX3_SESSION_PORT",
                    "GX3_SESSION_TOKEN"):
            self.assertNotIn(key, env)
        self.assertEqual(env["KEEP"], "yes")
        self.assertEqual(env["PYTHONPATH"], "C:/repo" + os.pathsep + "C:/other")
        self.assertEqual(env["PYTHONUTF8"], "1")
        # the caller's dict was not mutated
        self.assertEqual(base["GXW3HOST_PORT"], "1234")
        self.assertEqual(base["PYTHONPATH"], "C:/other")

    def test_child_env_without_existing_pythonpath(self):
        env = tool.child_env(root="C:/repo", base={"A": "1"})
        self.assertEqual(env["PYTHONPATH"], "C:/repo")
        self.assertEqual(env["PYTHONUTF8"], "1")

    def test_clean_session_env(self):
        env = {"GXW3HOST_PORT": "1", "GXW3HOST_TOKEN": "h", "GX3_SESSION_PORT": "2",
               "GX3_SESSION_TOKEN": "3",
               "GX3_STATE_DIR": "C:/state", "PATH": "x"}
        same = tool.clean_session_env(env)
        self.assertIs(same, env)
        self.assertEqual(env, {"GX3_STATE_DIR": "C:/state", "PATH": "x"})

    def test_mcp_command(self):
        self.assertEqual(tool.mcp_command("C:/py/python.exe"),
                         ["C:/py/python.exe", "-m", "gxw3ctl", "mcp"])
        cmd = tool.mcp_command()
        self.assertEqual(cmd[0], sys.executable)
        self.assertEqual(cmd[1:], ["-m", "gxw3ctl", "mcp"])
        self.assertEqual(tool.SAVE_TOOL, "save")
        self.assertEqual(tool.HOST_TIMEOUT_EXIT_CODE, 124)
        self.assertEqual(tool.REQUIRED_CHECKS[0], "tools_list_save_timeout")


# ---------------------------------------------------------------------------
# The live driver's helper chain against the real in-process session daemon
# ---------------------------------------------------------------------------
class LiveDriverChainTest(unittest.TestCase):
    """Drive the driver's classifiers through the real MCP handler + daemon.

    No live GX: an in-process ``SessionDaemon`` (real loopback socket, registry
    discovery) with a fake project whose ``save`` blocks.  The MCP server
    produces the envelopes and the live script's classifiers (timeout envelope,
    per-call inflight row + ping, late-completion poll, reopen poll) consume
    them, so the corrected t24 state machine is verified end to end offline.
    """

    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))

    def _start(self):
        release = threading.Event()
        calls = {"save": 0, "info": 0}
        path = self.path

        class _Project:
            readonly = False

            def __init__(self):
                self.path = path

            def save(self, **kwargs):
                calls["save"] += 1
                release.wait(15.0)
                return {"saved": True}

            def info(self):
                calls["info"] += 1
                return {"plc_type": {"name": "FX5U"},
                        "flags": {"compiled": True, "modified": False},
                        "pous": ["ProgPou"], "global_labels": [], "sdts": []}

            def close(self):
                pass

        daemon = session.SessionDaemon(idle_timeout=120.0)
        thread = threading.Thread(target=daemon.serve, name="gx3d-live-chain",
                                  daemon=True)
        thread.start()
        deadline = time.time() + 10.0
        while time.time() < deadline:
            info = session.read_daemon()
            if info and daemon.port and daemon.token \
                    and info.get("port") == daemon.port:
                break
            time.sleep(0.02)
        else:
            raise RuntimeError("in-process daemon did not register")
        sid = "s-live-chain"
        row = {"session_id": sid, "project": _Project(),
               "project_path": os.path.abspath(path),
               "canonical_path": state.canonical_path(path),
               "sha256": None, "mode": "copy", "readonly": False, "owner": {},
               "host_pid": None, "target": "project",
               "started_at": state.now_iso(), "state": "open",
               "target_binding": {"mode": "project",
                                  "path": state.canonical_path(path),
                                  "real_plc": False}}
        daemon.sessions[sid] = row
        return daemon, thread, row, sid, release, calls

    def test_timeout_chain_through_real_daemon_and_mcp(self):
        daemon, thread, row, sid, release, calls = self._start()
        try:
            applied = mcp_server.call_tool(
                "save", {"session_id": sid, "token": "tok", "run_dir": self.dir,
                         "timeout": 0.05})
            timeout_check = tool.check_timeout_envelope(
                applied, expected_method=tool.SAVE_TOOL, expected_timeout=0.05)
            self.assertTrue(timeout_check["ok"], timeout_check["problems"])
            self.assertEqual(timeout_check["outcome"], "outcome_unknown")
            self.assertEqual(timeout_check["leave_state"],
                             {"modified": "unknown", "compiled": "unknown"})
            self.assertEqual(timeout_check["session_state"], "unknown")
            call_id = timeout_check["call_id"]
            self.assertTrue(call_id)

            ping = mcp_server.call_tool("ping", {})
            ping_check = tool.check_ping_inflight(tool.daemon_data(ping), sid)
            self.assertTrue(ping_check["ok"], ping_check["problems"])
            self.assertEqual(ping_check["call_id"], call_id)
            self.assertEqual(ping_check["state"], "unknown")

            listed = mcp_server.call_tool("sessions_list", {})
            row_check = tool.check_inflight_row(
                tool.find_session_row(tool.daemon_data(listed), sid))
            self.assertTrue(row_check["ok"], row_check["problems"])
            self.assertEqual(row_check["call_id"], call_id)

            release.set()
            late = tool.poll_until_recovered(
                lambda: mcp_server.call_tool("sessions_list", {}), sid,
                wait_s=10.0, interval_s=0.05)
            self.assertTrue(late["ok"], late)
            self.assertEqual(late["state"], "unknown",
                             "the late completion must not move the state to open")
            self.assertEqual(late["call_id"], call_id)

            again = mcp_server.call_tool("project_info", {"session_id": sid,
                                                          "timeout": 5})
            self.assertFalse(again["isError"])
            opened = tool.poll_until_open(
                lambda: mcp_server.call_tool("sessions_list", {}), sid,
                wait_s=10.0, interval_s=0.05)
            self.assertTrue(opened["ok"], opened)
            self.assertEqual(opened["state"], "open")
            self.assertIsNone(opened["inflight"])
            self.assertEqual(calls, {"save": 1, "info": 1})
        finally:
            release.set()
            daemon._running = False
            deadline = time.time() + 10.0
            while time.time() < deadline and row.get("inflight"):
                time.sleep(0.01)
            try:
                daemon.server.close()
            except Exception:  # noqa: BLE001 - best effort close
                pass
            thread.join(10.0)
        self.assertIsNone(session.read_daemon())


if __name__ == "__main__":
    unittest.main()
