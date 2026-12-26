"""MCP per-call timeout pass-through + parameter-override checks (U-17; F6/F7/G23).

``call_tool`` accepts an optional top-level ``timeout`` (seconds), validates it
and forwards it to the session daemon ``call`` request, where ``_handle_call``
turns an expiry into ``HOST_TIMEOUT`` exit 124 with an unknown session state.

What is covered offline (no GX Works3, no Gxw3Host, no live run):

* timeout validation: bounds, inclusive 0.01/3600, non-finite and out-of-range
  values, and huge JSON integers (``10**400``) that must map to INVALID_INPUT
  instead of raising OverflowError (F6); integer normalisation; the per-call
  timeout rides on the daemon request and never leaks into ``kwargs``;
* F7: an end-to-end timeout through the real MCP tool handler: ``call_tool`` ->
  the real ``gxw3ctl.session`` client (registry discovery) -> an in-process
  ``SessionDaemon`` over loopback -> a fake project whose method blocks -> the
  daemon answers HOST_TIMEOUT -> the MCP result is ``isError`` with the
  HOST_TIMEOUT / outcome_unknown / leave_state unknown / session_state unknown
  envelope.  The session state machine (t24) is driven too: the late completion
  of the timed-out call records ``recovered_after_timeout`` but leaves the
  state ``unknown``; only a subsequent successful call moves it back to
  ``open``;
* G23: a caller parameter override reaches the operation and changes at least
  one reported ``checks`` row (``write_devices`` ``bits`` -> the ``readback``
  check; ``comments_apply`` ``remove`` -> the comment readback/count checks),
  driven through the real MCP handler + in-process daemon + a real ``Project``
  on ``FakeHost``.  Unknown argument keys still cannot override
  ``method``/``kwargs`` (tests/test_m1_m2.py);
* R4 reachability: the real MCP handler accepts ``dry_run`` on the two-step
  tools, so ``token`` + ``run_dir`` + ``dry_run=true`` is reachable over MCP.
  It is verify-only (no preview rewrite, no token re-issue, no token burn) and
  a different payload with the old token is refused TOKEN_INVALID
  (``McpTokenDryRunTest``).
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import unittest

try:
    from .helpers import (fixture_text, make_gx, st_pou_payload, temp_project,
                          temp_state, write_payload)
    from .fakes.host import FakeHost, merge_export
except ImportError:  # discovery with -s tests
    from helpers import (fixture_text, make_gx, st_pou_payload, temp_project,
                         temp_state, write_payload)
    from fakes.host import FakeHost, merge_export

from gxw3ctl import mcp_server, session, state
from gxw3ctl.errors import EXIT_TIMEOUT, INTERNAL
from gxw3ctl.model import comments as comment_model


class _Client:
    def __init__(self):
        self.requests = []

    def __call__(self, payload):
        self.requests.append(payload)
        op = payload.get("op")
        if op == "list":
            return {"sessions": [], "host_pid": None}
        if op == "ping":
            return {"pong": True}
        if op == "call":
            return {"outcome": "committed", "method": payload.get("method"),
                    "receipt": "r.json"}
        raise AssertionError(payload)


def _payload(result):
    """The structured payload of an MCP tools/call result (text or structured)."""
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return structured
    return json.loads(result["content"][0]["text"])


def _error_code(result):
    return (_payload(result).get("error") or {}).get("code")


class McpTimeoutTest(unittest.TestCase):
    def test_tools_list_exposes_timeout_on_project_tools(self):
        tools = {t["name"]: t for t in mcp_server.tools_list()}
        for name in ("project_info", "apply_xml", "save", "read_devices"):
            schema = tools[name]["inputSchema"]
            self.assertIn("timeout", schema["properties"], name)
            self.assertEqual(schema["properties"]["timeout"]["type"], "number")
            self.assertNotIn("timeout", schema.get("required", []), name)
        # offline/utility tools do not carry a daemon timeout
        for name in ("ping", "sessions_list", "project_open"):
            self.assertNotIn("timeout",
                             tools[name]["inputSchema"].get("properties", {}), name)

    def test_timeout_is_forwarded_to_the_daemon_call(self):
        client = _Client()
        result = mcp_server.call_tool(
            "project_info", {"session_id": "s1", "timeout": 0.5}, client=client)
        self.assertFalse(result["isError"])
        request = client.requests[-1]
        self.assertEqual(request["op"], "call")
        self.assertEqual(request["timeout"], 0.5)
        # timeout must never leak into the method kwargs
        self.assertNotIn("timeout", request["kwargs"])
        self.assertEqual(request["kwargs"], {})

    def test_timeout_integer_is_accepted_and_normalised(self):
        client = _Client()
        result = mcp_server.call_tool(
            "save", {"session_id": "s1", "timeout": 30}, client=client)
        self.assertFalse(result["isError"])
        self.assertEqual(client.requests[-1]["timeout"], 30.0)

    def test_without_timeout_no_timeout_key_is_sent(self):
        client = _Client()
        result = mcp_server.call_tool(
            "project_info", {"session_id": "s1"}, client=client)
        self.assertFalse(result["isError"])
        self.assertNotIn("timeout", client.requests[-1])

    def test_invalid_timeout_is_refused_before_the_daemon(self):
        for bad in ("fast", True, 0, -1, 0.001, 3601, None):
            client = _Client()
            result = mcp_server.call_tool(
                "project_info",
                {"session_id": "s1", "timeout": bad} if bad is not None
                else {"session_id": "s1"}, client=client)
            if bad is None:
                self.assertFalse(result["isError"])
                self.assertNotIn("timeout", client.requests[-1])
                continue
            self.assertTrue(result["isError"], repr(bad))
            self.assertIn("INVALID_INPUT", result["content"][0]["text"])
            self.assertEqual(client.requests, [], "bad timeout must not reach the daemon")

    def test_timeout_unknown_arguments_still_rejected_by_schema(self):
        tools = {t["name"]: t for t in mcp_server.tools_list()}
        schema = tools["project_info"]["inputSchema"]
        self.assertFalse(schema["additionalProperties"])

    # -- F6: every out-of-range value maps to INVALID_INPUT -----------------
    def test_huge_timeout_integers_are_invalid_input_not_overflow(self):
        for label, huge in (("10**300", 10**300), ("10**400", 10**400),
                            ("10**10000", 10**10000)):
            client = _Client()
            result = mcp_server.call_tool(
                "project_info", {"session_id": "s1", "timeout": huge}, client=client)
            self.assertTrue(result["isError"], label)
            payload = _payload(result)
            self.assertIs(payload["ok"], False, label)
            self.assertEqual(payload["error"]["code"], "INVALID_INPUT", label)
            self.assertNotEqual(payload["error"]["code"], "OverflowError", label)
            self.assertEqual(client.requests, [],
                             "overflowing timeout must not reach the daemon")

    def test_non_finite_and_out_of_range_timeouts_are_refused(self):
        bad_values = (float("nan"), float("inf"), float("-inf"), -3600.0,
                      -0.01, 0.009, 3600.001, 10**9,
                      False, "0.5", [0.5], {"seconds": 1})
        for bad in bad_values:
            client = _Client()
            result = mcp_server.call_tool(
                "project_info", {"session_id": "s1", "timeout": bad}, client=client)
            self.assertTrue(result["isError"], repr(bad))
            self.assertEqual(_error_code(result), "INVALID_INPUT", repr(bad))
            self.assertEqual(client.requests, [], repr(bad))

    def test_inclusive_timeout_bounds_are_accepted(self):
        for value, want in ((0.01, 0.01), (3600, 3600.0), (3600.0, 3600.0),
                            (60, 60.0), (0.02, 0.02)):
            client = _Client()
            result = mcp_server.call_tool(
                "project_info", {"session_id": "s1", "timeout": value}, client=client)
            self.assertFalse(result["isError"], repr(value))
            self.assertEqual(client.requests[-1]["timeout"], want, repr(value))

    def test_parse_timeout_helper(self):
        self.assertEqual(mcp_server.parse_timeout(0.02), (0.02, None))
        self.assertEqual(mcp_server.parse_timeout(3600), (3600.0, None))
        self.assertEqual(mcp_server.parse_timeout(10**300)[0], None)
        self.assertEqual(mcp_server.parse_timeout(10**400)[0], None)
        self.assertEqual(mcp_server.parse_timeout(float("nan"))[0], None)
        self.assertEqual(mcp_server.parse_timeout(float("inf"))[0], None)
        self.assertEqual(mcp_server.parse_timeout(True),
                         (None, "timeout must be a number of seconds"))
        self.assertEqual(mcp_server.parse_timeout("0.5"),
                         (None, "timeout must be a number of seconds"))
        seconds, message = mcp_server.parse_timeout(0)
        self.assertIsNone(seconds)
        self.assertEqual(message, "timeout must be between 0.01 and 3600 seconds")


# ---------------------------------------------------------------------------
# In-process session daemon (real loopback socket) for end-to-end MCP tests
# ---------------------------------------------------------------------------
class _DaemonHarness:
    """Start a real ``SessionDaemon`` on loopback and register one test session.

    The daemon runs in a thread of the test process (no GX host, no
    subprocess); ``session.request``/``mcp_server.call_tool`` reach it through
    the normal registry (``daemon.json`` under the temporary state dir) and a
    real TCP socket, so the MCP handler, the session client and the daemon
    wire shapes are all exercised.
    """

    def __init__(self, project, path, session_id="s-mcp-test"):
        self.project = project
        self.path = os.path.abspath(path)
        self.session_id = session_id
        self.daemon = session.SessionDaemon(idle_timeout=120.0)
        self.row = None
        self._thread = None

    def __enter__(self):
        self._thread = threading.Thread(target=self.daemon.serve, name="gx3d-test",
                                        daemon=True)
        self._thread.start()
        deadline = time.time() + 10.0
        while time.time() < deadline:
            info = session.read_daemon()
            if info and self.daemon.port and self.daemon.token \
                    and info.get("port") == self.daemon.port:
                break
            time.sleep(0.02)
        else:
            raise RuntimeError("in-process test daemon did not register")
        self.row = {
            "session_id": self.session_id,
            "project": self.project,
            "project_path": self.path,
            "canonical_path": state.canonical_path(self.path),
            "sha256": None,
            "mode": "copy",
            "readonly": False,
            "owner": {},
            "host_pid": None,
            "target": "project",
            "started_at": state.now_iso(),
            "state": "open",
            "target_binding": {"mode": "project",
                               "path": state.canonical_path(self.path),
                               "real_plc": False},
        }
        self.daemon.sessions[self.session_id] = self.row
        return self

    def __exit__(self, *exc):
        self.daemon._running = False
        deadline = time.time() + 10.0
        while time.time() < deadline and self.row.get("inflight"):
            time.sleep(0.01)
        try:
            self.daemon.server.close()
        except Exception:  # noqa: BLE001 - best effort close
            pass
        if self._thread is not None:
            self._thread.join(10.0)
        return False


class _SlowProject:
    """Duck-typed daemon project: ``info`` blocks until the test releases it."""

    def __init__(self, path, release):
        self.path = path
        self.readonly = False
        self.release = release
        self.info_calls = 0

    def info(self):
        self.info_calls += 1
        self.release.wait(15.0)
        return {"plc_type": {"name": "FX5U"},
                "flags": {"compiled": True, "modified": False},
                "pous": ["ProgPou"], "global_labels": [], "sdts": []}

    def close(self):
        pass


class TimeoutEndToEndTest(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))

    def test_call_tool_timeout_through_real_daemon(self):
        self.assertEqual(EXIT_TIMEOUT, 124)
        self.assertEqual(INTERNAL["HOST_TIMEOUT"][0], EXIT_TIMEOUT)
        release = threading.Event()
        project = _SlowProject(self.path, release)
        with _DaemonHarness(project, self.path) as h:
            try:
                result = mcp_server.call_tool(
                    "project_info", {"session_id": h.session_id, "timeout": 0.05})
                # (F7) the real MCP tool handler turns the daemon timeout into the
                # isError envelope with the full HOST_TIMEOUT detail block
                self.assertTrue(result["isError"])
                self.assertEqual(len(result["content"]), 1)
                self.assertEqual(result["content"][0]["type"], "text")
                payload = json.loads(result["content"][0]["text"])
                self.assertEqual(result["structuredContent"], payload)
                self.assertIs(payload["ok"], False)
                self.assertIn("HOST_TIMEOUT", result["content"][0]["text"])
                error = payload["error"]
                self.assertEqual(error["code"], "HOST_TIMEOUT")
                details = error["details"]
                self.assertEqual(details["outcome"], "outcome_unknown")
                self.assertEqual(details["leave_state"],
                                 {"modified": "unknown", "compiled": "unknown"})
                self.assertEqual(details["session_state"], "unknown")
                self.assertEqual(details["method"], "info")
                self.assertEqual(details["session_id"], h.session_id)
                self.assertAlmostEqual(details["timeout_s"], 0.05)
                self.assertTrue(details.get("remediation"))
                # the daemon-side row right after the timeout: state unknown,
                # per-call inflight map keyed by call_id with timed_out true
                row = h.row
                self.assertEqual(row["state"], "unknown")
                self.assertIsInstance(row["inflight"], dict)
                call_id = details.get("call_id")
                self.assertTrue(call_id)
                self.assertIn(call_id, row["inflight"])
                call = row["inflight"][call_id]
                self.assertEqual(call["method"], "info")
                self.assertIs(call["timed_out"], True)
                self.assertTrue(call.get("timed_out_at"))
                self.assertFalse(row.get("recovered_after_timeout"))
            finally:
                release.set()
            # the harness exit stops the daemon; nothing is left registered
        self.assertIsNone(session.read_daemon())

    def test_late_completion_keeps_state_unknown_until_next_success(self):
        release = threading.Event()
        project = _SlowProject(self.path, release)
        with _DaemonHarness(project, self.path) as h:
            result = mcp_server.call_tool(
                "project_info", {"session_id": h.session_id, "timeout": 0.05})
            self.assertTrue(result["isError"])
            details = _payload(result)["error"]["details"]
            call_id = details["call_id"]
            row = h.row
            self.assertEqual(row["state"], "unknown")
            try:
                release.set()
                # wait for the late completion of the timed-out call
                deadline = time.time() + 10.0
                while time.time() < deadline and row.get("inflight"):
                    time.sleep(0.01)
                self.assertNotIn("inflight", row)
                # F4 (t24): the late completion records recovered_after_timeout but
                # the session state STAYS unknown -- the caller only got exit 124
                self.assertEqual(row["state"], "unknown")
                recovered = row.get("recovered_after_timeout") or {}
                self.assertEqual(recovered.get("method"), "info")
                self.assertEqual(recovered.get("call_id"), call_id)
                self.assertIsNone(recovered.get("error"))
                self.assertTrue(recovered.get("at"))
                # sessions_list (through the real MCP handler) shows the same row
                listed = mcp_server.call_tool("sessions_list", {})
                self.assertFalse(listed["isError"])
                listed_data = _payload(listed)
                listed_row = next(r for r in listed_data["sessions"]
                                  if r["session_id"] == h.session_id)
                self.assertEqual(listed_row["state"], "unknown")
                self.assertFalse(listed_row.get("inflight"))
                # only a subsequent successful call moves the session to "open"
                again = mcp_server.call_tool(
                    "project_info", {"session_id": h.session_id, "timeout": 5})
                self.assertFalse(again["isError"])
                data = _payload(again)["data"]
                self.assertEqual(data["plc_type"]["name"], "FX5U")
                self.assertEqual(row["state"], "open")
                self.assertEqual(project.info_calls, 2)
                listed2 = _payload(mcp_server.call_tool("sessions_list", {}))
                listed_row2 = next(r for r in listed2["sessions"]
                                   if r["session_id"] == h.session_id)
                self.assertEqual(listed_row2["state"], "open")
                self.assertFalse(listed_row2.get("inflight"))
            finally:
                release.set()
        self.assertIsNone(session.read_daemon())


# ---------------------------------------------------------------------------
# G23: a parameter override flows into the operation and changes >= 1 check
# ---------------------------------------------------------------------------
def _check_row(checks, name):
    for row in checks or []:
        if isinstance(row, dict) and row.get("name") == name:
            return row
    raise AssertionError("check %r not found in %r"
                         % (name, [c.get("name") for c in checks or []]))


class ParamOverrideChecksTest(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.text = fixture_text()

    def test_write_devices_override_changes_readback_check(self):
        fake = FakeHost(self.text, self.path)
        gx = make_gx(fake)
        project = gx.open(self.path)
        project._sim_owner = True  # owned simulator: the C3 write policy passes
        with _DaemonHarness(project, self.path) as h:
            first = mcp_server.call_tool(
                "write_devices", {"session_id": h.session_id, "bits": {"Y0": 1}})
            second = mcp_server.call_tool(
                "write_devices", {"session_id": h.session_id, "bits": {"Y0": 0}})
        self.assertFalse(first["isError"])
        self.assertFalse(second["isError"])
        data1 = _payload(first)["data"]
        data2 = _payload(second)["data"]
        self.assertEqual(data1["outcome"], "committed")
        self.assertEqual(data2["outcome"], "committed")
        # the override flowed into the host call, not just accepted and dropped
        writes = fake.ops("write_devices")
        self.assertEqual([call.get("bits") for call in writes],
                         [{"Y0": 1}, {"Y0": 0}])
        self.assertEqual(fake.written_values.get("Y0"), 0)
        # ... and changed the reported readback check
        check1 = _check_row(data1["checks"], "readback")
        check2 = _check_row(data2["checks"], "readback")
        self.assertNotEqual(check1, check2)
        self.assertEqual((check1["want"], check1["got"], check1["ok"]),
                         ({"Y0": 1}, {"Y0": 1}, True))
        self.assertEqual((check2["want"], check2["got"], check2["ok"]),
                         ({"Y0": 0}, {"Y0": 0}, True))
        self.assertEqual(data1["readback"], {"Y0": 1})
        self.assertEqual(data2["readback"], {"Y0": 0})

    def _comments_export(self, comments):
        payload = comment_model.comments_import_payload(self.text, comments)
        return merge_export(self.text, payload.decode("utf-16"))

    def _apply_comments(self, export_text, args):
        path, directory = temp_project()
        self.addCleanup(lambda: shutil.rmtree(directory, ignore_errors=True))
        fake = FakeHost(export_text, path)
        gx = make_gx(fake)
        project = gx.open(path)
        with _DaemonHarness(project, path) as h:
            args = dict(args, session_id=h.session_id)
            preview = mcp_server.call_tool("comments_apply", args)
            self.assertFalse(preview["isError"], _payload(preview))
            preview_data = _payload(preview)["data"]
            self.assertEqual(preview_data["outcome"], "preview")
            self.assertIs(preview_data["preview_required"], True)
            self.assertTrue(preview_data["token"])
            self.assertTrue(preview_data["run_id"])
            applied = mcp_server.call_tool(
                "comments_apply", dict(args, token=preview_data["token"],
                                       run_dir=preview_data["run_id"]))
            self.assertFalse(applied["isError"], _payload(applied))
            data = _payload(applied)["data"]
            self.assertEqual(data["outcome"], "committed")
            return data

    def test_comments_apply_remove_override_changes_comment_checks(self):
        export_text = self._comments_export({"D100": {"7": "Existing"},
                                             "SM0": {"7": "Sign"}})
        base = {"changes": {"D100": "ALPHA"}, "rebuild": False, "save": True}
        without_remove = self._apply_comments(export_text, dict(base))
        with_remove = self._apply_comments(export_text, dict(base, remove=["SM0"]))
        # the optional "remove" override reached the operation ...
        self.assertEqual(with_remove["comments"]["removed"], ["SM0"])
        self.assertEqual(without_remove["comments"]["removed"], [])
        self.assertEqual(with_remove["comments"]["count_after"], 1)
        self.assertEqual(without_remove["comments"]["count_after"], 2)
        self.assertTrue(all(c["ok"] for c in with_remove["checks"]))
        self.assertTrue(all(c["ok"] for c in without_remove["checks"]))
        # ... and changed >= 1 reported check result
        self.assertNotEqual(with_remove["checks"], without_remove["checks"])
        count_with = _check_row(with_remove["checks"], "comments_count")
        count_without = _check_row(without_remove["checks"], "comments_count")
        self.assertNotEqual(count_with, count_without)
        self.assertEqual((count_with["want"], count_with["got"], count_with["ok"]),
                         (1, 1, True))
        self.assertEqual((count_without["want"], count_without["got"],
                          count_without["ok"]), (2, 2, True))
        readback_with = _check_row(with_remove["checks"], "comments_readback")
        readback_without = _check_row(without_remove["checks"], "comments_readback")
        self.assertNotEqual(readback_with["want"], readback_without["want"])
        self.assertNotIn("SM0", readback_with["want"])
        self.assertIn("SM0", readback_without["want"])
        self.assertEqual(readback_with["want"], readback_with["got"])
        self.assertEqual(readback_without["want"], readback_without["got"])


class McpTokenDryRunTest(unittest.TestCase):
    """R4 through the real MCP handler + daemon + Project.

    MCP accepts ``dry_run`` on the two-step tools, so a caller can send
    ``token`` + ``run_dir`` + ``dry_run=true``.  After the fix that call is
    verify-only: the preview records/artifacts stay byte-identical, the token
    is neither re-issued nor burned, and the record lands on
    ``verify_receipt.json``.  MCP still answers NOT_COMMITTED because a
    two-step *apply* can only commit or no-op (a dry run never commits); the
    same token then still applies for real.
    """

    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.text = fixture_text()

    def _preview_files(self, run):
        names = ("preview.json", "preview_receipt.json", "payload.xml",
                 "export_before.xml")
        out = {}
        for name in names:
            path = os.path.join(run, name)
            if os.path.isfile(path):
                with open(path, "rb") as handle:
                    out[name] = handle.read()
        return out

    def assert_unchanged(self, run, snapshot):
        self.assertEqual(self._preview_files(run), snapshot,
                         "preview records/artifacts must be byte-identical")

    def test_mcp_save_token_dry_run_is_verify_only_then_applies(self):
        fake = FakeHost(self.text, self.path)
        gx = make_gx(fake)
        project = gx.open(self.path)
        with _DaemonHarness(project, self.path) as h:
            preview = mcp_server.call_tool("save", {"session_id": h.session_id})
            self.assertFalse(preview["isError"], _payload(preview))
            data = _payload(preview)["data"]
            self.assertEqual(data["outcome"], "preview")
            self.assertIs(data["preview_required"], True)
            token, run_id, run = data["token"], data["run_id"], data["run_dir"]
            self.assertTrue(token and run_id and os.path.isdir(run))
            snapshot = self._preview_files(run)
            self.assertEqual(set(snapshot),
                             {"preview.json", "preview_receipt.json",
                              "export_before.xml"})
            token_before = state.read_json(os.path.join(run, "token.json"))

            verify = mcp_server.call_tool("save", {
                "session_id": h.session_id, "token": token, "run_dir": run_id,
                "dry_run": True})
            self.assertTrue(verify["isError"])
            payload = _payload(verify)
            self.assertEqual(payload["error"]["code"], "NOT_COMMITTED")
            verify_data = payload["data"]
            self.assertEqual(verify_data["outcome"], "preview")
            self.assertIs(verify_data["verify_only"], True)
            self.assertIsNone(verify_data["token"])
            self.assertEqual(os.path.basename(verify_data["receipt"]),
                             "verify_receipt.json")
            self.assertEqual(state.read_json(verify_data["receipt"])["outcome"],
                             "preview")
            self.assertEqual(state.read_json(verify_data["receipt"])["op"], "save")
            self.assert_unchanged(run, snapshot)
            self.assertEqual(state.read_json(os.path.join(run, "token.json")),
                             token_before)
            self.assertEqual(fake.ops("save"), [])
            self.assertFalse(os.path.exists(os.path.join(run, "receipt.json")))

            applied = mcp_server.call_tool("save", {
                "session_id": h.session_id, "token": token, "run_dir": run_id})
            self.assertFalse(applied["isError"], _payload(applied))
            applied_data = _payload(applied)["data"]
            self.assertEqual(applied_data["outcome"], "committed")
            self.assertEqual(applied_data["receipt"],
                             os.path.join(run, "receipt.json"))
            self.assert_unchanged(run, snapshot)
            self.assertEqual(len(fake.ops("save")), 1)
            burned = state.read_json(os.path.join(run, "token.json"))
            self.assertIsNotNone(burned["consumed_at"])
            self.assertIsNotNone(burned["applied_at"])

    def test_mcp_apply_xml_token_dry_run_with_other_payload_is_refused(self):
        fake = FakeHost(self.text, self.path)
        gx = make_gx(fake)
        project = gx.open(self.path)
        payload = write_payload(self.dir, st_pou_payload())
        other = write_payload(self.dir, st_pou_payload(name="FB_Other"),
                              name="other_payload.xml")
        args = {"rebuild": True, "save": True}
        with _DaemonHarness(project, self.path) as h:
            preview = mcp_server.call_tool(
                "apply_xml", dict(args, session_id=h.session_id, path=payload))
            self.assertFalse(preview["isError"], _payload(preview))
            data = _payload(preview)["data"]
            self.assertEqual(data["outcome"], "preview")
            token, run_id, run = data["token"], data["run_id"], data["run_dir"]
            snapshot = self._preview_files(run)
            self.assertEqual(set(snapshot), {"preview.json", "preview_receipt.json",
                                             "payload.xml", "export_before.xml"})
            # R4 repro B over MCP: a DIFFERENT payload + the old token + dry_run
            refused = mcp_server.call_tool(
                "apply_xml", dict(args, session_id=h.session_id, path=other,
                                  token=token, run_dir=run_id, dry_run=True))
            self.assertTrue(refused["isError"])
            self.assertEqual(_error_code(refused), "TOKEN_INVALID")
            self.assert_unchanged(run, snapshot)
            self.assertFalse(os.path.exists(os.path.join(run, "verify_receipt.json")))
            refusal_path = os.path.join(run, "refusal_receipt.json")
            self.assertTrue(os.path.isfile(refusal_path))
            self.assertEqual(state.read_json(refusal_path)["outcome"], "rejected")
            self.assertEqual(fake.ops("import_xml"), [])
            self.assertEqual(fake.ops("save"), [])
            self.assertIsNone(
                state.read_json(os.path.join(run, "token.json"))["consumed_at"])

            # the previewed payload verifies (verify-only), then applies for real
            verify = mcp_server.call_tool(
                "apply_xml", dict(args, session_id=h.session_id, path=payload,
                                  token=token, run_dir=run_id, dry_run=True))
            self.assertTrue(verify["isError"])
            verify_payload = _payload(verify)
            self.assertEqual(verify_payload["error"]["code"], "NOT_COMMITTED")
            self.assertIs(verify_payload["data"]["verify_only"], True)
            self.assertIsNone(verify_payload["data"]["token"])
            self.assertEqual(os.path.basename(verify_payload["data"]["receipt"]),
                             "verify_receipt.json")
            self.assert_unchanged(run, snapshot)
            self.assertEqual(fake.ops("import_xml"), [])
            self.assertEqual(fake.ops("save"), [])

            applied = mcp_server.call_tool(
                "apply_xml", dict(args, session_id=h.session_id, path=payload,
                                  token=token, run_dir=run_id))
            self.assertFalse(applied["isError"], _payload(applied))
            applied_data = _payload(applied)["data"]
            self.assertEqual(applied_data["outcome"], "committed")
            self.assertEqual(applied_data["receipt"],
                             os.path.join(run, "receipt.json"))
            self.assert_unchanged(run, snapshot)
            self.assertIsNotNone(
                state.read_json(os.path.join(run, "token.json"))["consumed_at"])


if __name__ == "__main__":
    unittest.main()
