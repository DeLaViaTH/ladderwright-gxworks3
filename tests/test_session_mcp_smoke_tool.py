"""Offline tests for tools/live_session_mcp_smoke.py (U-16/U-17 M2 smoke).

No GX Works3, no host and no MCP subprocess is started.  The script's
``second_write_open`` helper is exercised directly against fake request
callables for the classifier matrix (t24: a second write open of the same
project is refused with PROJECT_LOCKED; re-attach carries the session id), and
end to end against the real in-process ``SessionDaemon`` over a real loopback
socket so the refusal, the holder details and the idempotent re-attach are the
daemon's own behaviour, not a fake's.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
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

TOOL_PATH = os.path.join(ROOT, "tools", "live_session_mcp_smoke.py")


def _load_tool():
    spec = importlib.util.spec_from_file_location("live_session_mcp_smoke",
                                                  TOOL_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tool = _load_tool()

from gxw3ctl import mcp_server, session, state  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402


class _Recorder:
    """Fake request callable: records payloads, raises/returns in order."""

    def __init__(self, *responses):
        self.calls = []
        self.responses = list(responses)

    def __call__(self, payload):
        self.calls.append(dict(payload))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _locked(session_id="s-abc", details=True, code="PROJECT_LOCKED"):
    payload = {}
    if details:
        payload = {
            "holder": {"session_id": session_id, "pid": 4242,
                       "readonly": False, "path": "C:/p.gx3"},
            "lock": "C:/state/locks/abc.lock",
            "remediation": "project_close first or reuse the existing "
                           "session_id (pass session_id on open to re-attach)",
        }
    return Gx3Error(code, "project already has a live write session %s"
                    % session_id, stage="session", exit_code=2, details=payload)


# ---------------------------------------------------------------------------
# Pure classifier matrix
# ---------------------------------------------------------------------------
class SecondWriteOpenUnitTest(unittest.TestCase):
    def test_refusal_then_reattach_records_both_halves(self):
        rec = _Recorder(_locked("s-1"), {"session_id": "s-1", "host_pid": 4242})
        out = tool.second_write_open(rec, "C:/p.gx3", "s-1")
        self.assertTrue(out["refused_without_session_id"])
        self.assertEqual(out["refusal"], {"code": "PROJECT_LOCKED",
                                          "exit_code": 2,
                                          "holder_session_id": "s-1"})
        self.assertTrue(out["remediation"])
        self.assertTrue(out["same_id"])
        self.assertEqual(out["host_pid"], 4242)
        self.assertEqual(len(rec.calls), 2, rec.calls)

    def test_first_open_payload_has_no_session_id(self):
        rec = _Recorder(_locked("s-1"), {"session_id": "s-1"})
        tool.second_write_open(rec, "C:/p.gx3", "s-1")
        first = rec.calls[0]
        self.assertEqual(first, {"op": "open", "path": "C:/p.gx3",
                                 "readonly": False})
        self.assertNotIn("session_id", first)

    def test_reattach_payload_carries_the_session_id_and_stays_write(self):
        rec = _Recorder(_locked("s-1"), {"session_id": "s-1"})
        tool.second_write_open(rec, "C:/p.gx3", "s-1")
        self.assertEqual(rec.calls[1], {"op": "open", "path": "C:/p.gx3",
                                        "readonly": False,
                                        "session_id": "s-1"})

    def test_wrong_refusal_code_is_not_counted_as_project_locked(self):
        rec = _Recorder(Gx3Error("NOT_FOUND", "unknown session: s-9",
                                 details=None),
                        {"session_id": "s-1"})
        out = tool.second_write_open(rec, "C:/p.gx3", "s-1")
        self.assertFalse(out["refused_without_session_id"])
        self.assertEqual(out["refusal"]["code"], "NOT_FOUND")
        self.assertTrue(out["same_id"], "re-attach still attempted")

    def test_holder_must_name_the_same_session(self):
        rec = _Recorder(_locked("s-other"), {"session_id": "s-1"})
        out = tool.second_write_open(rec, "C:/p.gx3", "s-1")
        self.assertFalse(out["refused_without_session_id"])
        self.assertEqual(out["refusal"]["holder_session_id"], "s-other")

    def test_a_silent_success_is_recorded_as_not_refused(self):
        rec = _Recorder({"session_id": "s-1"}, {"session_id": "s-1"})
        out = tool.second_write_open(rec, "C:/p.gx3", "s-1")
        self.assertFalse(out["refused_without_session_id"])
        self.assertIsNone(out["refusal"])
        self.assertTrue(out["same_id"])

    def test_missing_details_does_not_crash_the_classifier(self):
        rec = _Recorder(Gx3Error("PROJECT_LOCKED", "project already opened",
                                 details=None),
                        {"session_id": "s-1"})
        out = tool.second_write_open(rec, "C:/p.gx3", "s-1")
        self.assertFalse(out["refused_without_session_id"])
        self.assertEqual(out["refusal"]["code"], "PROJECT_LOCKED")
        self.assertIsNone(out["refusal"]["holder_session_id"])
        self.assertFalse(out["remediation"])

    def test_remediation_is_reported_from_details(self):
        details = {"holder": {"session_id": "s-1"}}
        rec = _Recorder(Gx3Error("PROJECT_LOCKED", "locked", details=details),
                        {"session_id": "s-1"})
        out = tool.second_write_open(rec, "C:/p.gx3", "s-1")
        self.assertTrue(out["refused_without_session_id"])
        self.assertFalse(out["remediation"])

    def test_reattach_returning_another_id_is_not_same_id(self):
        rec = _Recorder(_locked("s-1"), {"session_id": "s-2", "host_pid": 999})
        out = tool.second_write_open(rec, "C:/p.gx3", "s-1")
        self.assertTrue(out["refused_without_session_id"])
        self.assertFalse(out["same_id"])
        self.assertEqual(out["host_pid"], 999)


# ---------------------------------------------------------------------------
# Real in-process daemon over the real loopback socket
# ---------------------------------------------------------------------------
class _RealDaemonCase(unittest.TestCase):
    """In-process ``SessionDaemon`` servicing real ``session.request`` calls."""

    def setUp(self):
        os.environ.pop("GX3_SESSION_PORT", None)
        os.environ.pop("GX3_SESSION_TOKEN", None)
        self.state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.opens = []
        opens = self.opens
        path = self.path

        class _Project:
            readonly = False

            def __init__(self):
                self.path = path

            def info(self):
                return {"plc_type": {"name": "FX5U"}, "flags": {},
                        "pous": ["ProgPou"], "global_labels": [], "sdts": []}

            def close(self):
                pass

        class _Gx:
            def open(self, path, readonly=False):
                opens.append({"path": path, "readonly": bool(readonly)})
                return _Project()

            def close(self):
                pass

        daemon = session.SessionDaemon(idle_timeout=120.0)
        daemon.gx = _Gx()
        daemon.host_pid = 4242
        thread = threading.Thread(target=daemon.serve, name="gx3d-smoke",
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
            daemon._running = False
            thread.join(5.0)
            raise RuntimeError("in-process daemon did not register")
        self.daemon, self.thread = daemon, thread

        def _stop():
            try:
                session.request({"op": "shutdown"}, timeout=2.0)
            except Exception:  # noqa: BLE001 - best effort stop
                pass
            daemon._running = False
            thread.join(10.0)
            try:
                if daemon.server is not None:
                    daemon.server.close()
            except Exception:  # noqa: BLE001 - best effort close
                pass
            try:
                if thread.is_alive():
                    thread.join(5.0)
            except Exception:  # noqa: BLE001
                pass
            os.environ.pop("GX3_SESSION_PORT", None)

        self.addCleanup(_stop)

    def _open(self):
        opened = session.request({"op": "open", "path": self.path,
                                  "readonly": False})
        return opened


class SmokeSecondOpenDaemonTest(_RealDaemonCase):
    def test_second_write_open_refused_then_reattach_same_session(self):
        opened = self._open()
        sid = opened["session_id"]
        out = tool.second_write_open(session.request, self.path, sid)
        self.assertTrue(out["refused_without_session_id"], out)
        self.assertEqual(out["refusal"]["code"], "PROJECT_LOCKED")
        self.assertEqual(out["refusal"]["exit_code"], 2)
        self.assertEqual(out["refusal"]["holder_session_id"], sid)
        self.assertTrue(out["remediation"])
        self.assertTrue(out["same_id"])
        self.assertEqual(out["host_pid"], opened["host_pid"])
        # one session, one host: the refused open + the re-attach never
        # reached the host (open_session returns before _gx()).
        self.assertEqual(self.opens, [{"path": self.path, "readonly": False}])
        listed = session.request({"op": "list"})
        self.assertEqual([s["session_id"] for s in listed["sessions"]], [sid])
        self.assertEqual(len(os.listdir(session.locks_dir())), 1)
        closed = session.request({"op": "close", "all": True})
        self.assertEqual(closed["closed"], [sid])

    def test_close_then_fresh_write_open_creates_a_new_session(self):
        sid = self._open()["session_id"]
        session.request({"op": "close", "session_id": sid})
        # after the close the plain write open is allowed again
        again = session.request({"op": "open", "path": self.path,
                                 "readonly": False})
        self.assertNotEqual(again["session_id"], sid)
        self.assertEqual(len(self.opens), 2)

    def test_reattach_keeps_state_open_and_host_pid(self):
        opened = self._open()
        sid = opened["session_id"]
        out = tool.second_write_open(session.request, self.path, sid)
        self.assertTrue(out["same_id"])
        rows = session.request({"op": "list"})["sessions"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["state"], "open")
        self.assertEqual(rows[0]["host_pid"], out["host_pid"])
        self.assertEqual(rows[0]["session_id"], sid)
        self.assertEqual(rows[0]["mode"], opened["mode"])


class McpProjectOpenNoReattachTest(_RealDaemonCase):
    """Fact for docs: MCP project_open does not forward session_id (t24)."""

    def test_schema_has_no_session_id(self):
        tools = {t["name"]: t for t in mcp_server.tools_list()}
        schema = tools["project_open"]["inputSchema"]
        self.assertEqual(sorted(schema["properties"]), ["path", "readonly"])
        self.assertFalse(schema["additionalProperties"])

    def test_payload_never_carries_session_id(self):
        seen = []

        def client(payload):
            seen.append(dict(payload))
            return {"session_id": "s-1"}

        res = mcp_server.call_tool("project_open",
                                   {"path": "C:/p.gx3", "session_id": "s-1"},
                                   client=client)
        self.assertFalse(res["isError"])
        self.assertEqual(seen[0]["op"], "open")
        self.assertNotIn("session_id", seen[0])

    def test_second_mcp_write_open_gets_project_locked(self):
        first = mcp_server.call_tool("project_open", {"path": self.path})
        self.assertFalse(first["isError"], first)
        sid = first["structuredContent"]["session_id"]
        second = mcp_server.call_tool("project_open", {"path": self.path})
        self.assertTrue(second["isError"])
        error = second["structuredContent"]["error"]
        self.assertEqual(error["code"], "PROJECT_LOCKED")
        self.assertEqual(error["details"]["holder"]["session_id"], sid)
        # the MCP path has no re-attach; only one host open ever happened
        self.assertEqual(len(self.opens), 1)


class BlockedSourceTest(unittest.TestCase):
    """main() must fail closed (blocked results, no daemon) if the copy is gone."""

    def test_main_without_source_writes_blocked_results_and_starts_nothing(self):
        directory = tempfile.mkdtemp(prefix="gxw3_smoke_")
        self.addCleanup(lambda: shutil.rmtree(directory, ignore_errors=True))
        saved = (tool.WORK, tool.RESULTS, tool.SOURCE)
        self.addCleanup(lambda: (setattr(tool, "WORK", saved[0]),
                                 setattr(tool, "RESULTS", saved[1]),
                                 setattr(tool, "SOURCE", saved[2])))
        tool.WORK = directory
        tool.RESULTS = os.path.join(directory, "results.json")
        tool.SOURCE = os.path.join(directory, "missing.gx3")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            tool.main()
        with open(tool.RESULTS, encoding="utf-8") as handle:
            results = json.load(handle)
        self.assertTrue(results["blocked"].startswith("source missing"))
        self.assertEqual(results["steps"], {})
        printed = json.loads(buf.getvalue())
        self.assertTrue(printed["blocked"])
        self.assertEqual(printed["results"], tool.RESULTS)


if __name__ == "__main__":
    unittest.main()
