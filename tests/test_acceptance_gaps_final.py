"""Offline tests closing the final-audit coverage gaps G29 / G30 / G31.

G29 (U-03, proposal P7 "never swallow an error into an ``ERROR: ...`` string"):
the tool layer never emits a legacy ``"ERROR: ..."`` text.  Asserted over the
package source, the internal/GX error catalogs, and representative failure
paths: CLI error envelopes (single JSON object on stdout, stable ``error.code``),
API ``Gx3Error`` objects, the session-daemon wire envelope (and the client
``request``), and the MCP ``isError`` payloads.

G30 (U-07 CLI/API parity): CLI dispatch tests for the commands the audit named
with no dedicated ``main([...])`` test: ``verify``, ``recover``, ``save-as``,
``rename-object``, ``delete-object``, ``change-plc-type`` and ``monitor``.
The audit row also names ``setup``; no parser or documented command with that
name exists (54 commands) - the test records that and checks the parser surface
instead.  Covered paths: success envelope (exit 0, ``ok=true``), C2 consent
refusals (``POLICY_REFUSED``, exit 2, audited, no host mutation), a gated
rebuild failure (``GX_BUILD_ERRORS``, exit 3, rejected receipt), ``recover``'s
before/after diff equality and non-read-only open, and ``monitor``'s counted
polls.

G31 (U-16 "close(discard) in finally" + "CLI works with/without daemon"):

* close-in-finally: ``Project.__exit__``/``GxWorks3.__exit__`` close on a
  raising body; ``cmd_create``'s ``try/finally: project.close()``; a failing
  CLI command closes its project via the context manager; ``open_session``
  releases the project lock when the host open fails; a failing daemon call
  pops its inflight entry and leaves the session usable; daemon ``_shutdown``
  closes sessions and removes the registry even when close raises; the client
  ``request`` closes its socket in ``finally`` on success, timeout, dropped
  connection and remote refusal.
* with/without daemon: direct CLI commands work with no daemon and never call
  ``session.request`` or create ``daemon.json``; ``session list`` without a
  daemon is ``HOST_UNAVAILABLE`` (exit 255); ``session status/start/list/open/
  close/stop`` work against a real in-process loopback ``SessionDaemon`` with a
  fake GX session (no live GX host); a direct command still works while a
  daemon runs.

No live GX Works3, no real PLC; only a loopback socket to the test's own
in-process daemon.  Fake host / injected GxWorks3 only.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import socket
import threading
import time
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

try:
    from .helpers import (ROOT, cold_reopen_fake, fixture_bytes, fixture_text,
                          make_gx, st_pou_payload, temp_project, temp_state,
                          write_payload)
    from .fakes.host import FakeHost, write_fake_gx3
except ImportError:  # discovery with -s tests
    from helpers import (ROOT, cold_reopen_fake, fixture_bytes, fixture_text,
                         make_gx, st_pou_payload, temp_project, temp_state,
                         write_payload)
    from fakes.host import FakeHost, write_fake_gx3

import gxw3ctl.__main__ as cli
import gxw3ctl.api as api_module
from gxw3ctl import errors, gate, mcp_server, session, state
from gxw3ctl.__main__ import build_parser, command_names, main
from gxw3ctl.api import GxWorks3
from gxw3ctl.errors import (EXIT_FAILURE, EXIT_HOST_UNREACHABLE, EXIT_OK,
                            EXIT_REFUSED, EXIT_TIMEOUT, EXIT_VERIFY, Gx3Error)
from gxw3ctl.host import GxError, HostError

ENV_KEYS = ("GX3_ATTACH", "GX3_SESSION_PORT", "GX3_SESSION_TOKEN")
ENVELOPE_KEYS = {"ok", "command", "data", "checks", "warnings", "steps",
                 "receipt", "error"}
ERROR_FIELDS = {"code", "gx_code", "stage", "message", "remediation",
                "retriable", "details"}

ET.register_namespace("", "http://www.plcopen.org/xml/tc6_0201")
ET.register_namespace("xhtml", "http://www.w3.org/1999/xhtml")
ET.register_namespace("xsi", "http://www.w3.org/2001/XMLSchema-instance")
ET.register_namespace("xsd", "http://www.w3.org/2001/XMLSchema")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _wire_request(port, payload, timeout=5.0):
    """Send one JSON request to the in-process daemon; return (raw, parsed)."""
    with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(json.dumps(payload).encode("utf-8") + b"\n")
        chunks = b""
        while not chunks.endswith(b"\n"):
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks += chunk
    raw = chunks.decode("utf-8").strip()
    return raw, json.loads(raw)


def _session_row(daemon, session_id, project, path):
    """Register one test session row directly (no host, no GX)."""
    row = {
        "session_id": session_id, "project": project, "project_path": path,
        "canonical_path": state.canonical_path(path), "sha256": None,
        "mode": "copy", "readonly": bool(getattr(project, "readonly", False)),
        "owner": {}, "host_pid": None, "target": "project",
        "started_at": state.now_iso(), "state": "open",
        "target_binding": {"mode": "project",
                           "path": state.canonical_path(path),
                           "real_plc": False},
    }
    daemon.sessions[session_id] = row
    return row


class _Daemon:
    """Run a real SessionDaemon on loopback in a thread (test process only)."""

    def __init__(self, gx=None, idle_timeout=120.0):
        self.daemon = session.SessionDaemon(idle_timeout=idle_timeout)
        self.gx = gx
        self._thread = None

    def __enter__(self):
        if self.gx is not None:
            self.daemon._gx = lambda: self.gx
        self._thread = threading.Thread(target=self.daemon.serve,
                                        name="gx3d-gap-final", daemon=True)
        self._thread.start()
        deadline = time.time() + 10.0
        while time.time() < deadline:
            info = session.read_daemon()
            if (info and self.daemon.port and self.daemon.token
                    and info.get("port") == self.daemon.port):
                return self.daemon
            time.sleep(0.02)
        raise RuntimeError("in-process daemon did not register")

    def __exit__(self, *exc):
        self.daemon._running = False
        try:
            if self.daemon.server is not None:
                self.daemon.server.close()
        except Exception:  # noqa: BLE001 - best effort close
            pass
        if self._thread is not None:
            self._thread.join(10.0)
        try:
            path = session.daemon_path()
            if os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass
        return False


class _BoomProject:
    """Duck-typed daemon project whose calls raise a plain RuntimeError."""

    def __init__(self, path):
        self.path = path
        self.readonly = False
        self.closed = False

    def info(self):
        raise RuntimeError("kaboom")

    def close(self):
        self.closed = True


class _ObjectFake(FakeHost):
    """FakeHost plus the remaining object ops the CLI tests dispatch.

    ``rename_object``/``delete_object`` mutate the export like the real host
    so ``run_action(require_diff=True)`` sees a content change; save_as writes
    a .gx3-shaped copy so the cold-reopen/offline-fingerprint gate passes;
    ``change_plc_type`` succeeds without changing the export (require_diff is
    False for that op).
    """

    def check(self, op, allow=(), timeout=None, **fields):
        if op == "change_plc_type":
            self.calls.append({"op": op, **fields})
            return {}
        if op == "save_as":
            self.calls.append({"op": op, **fields})
            write_fake_gx3(fields["path"], self.export_text)
            return {}
        if op == "rename_object":
            self.calls.append({"op": op, **fields})
            self.export_text = self.export_text.replace(
                'name="%s"' % fields.get("name"),
                'name="%s"' % fields.get("new_name"))
            return {}
        if op == "delete_object":
            self.calls.append({"op": op, **fields})
            root = ET.fromstring(self.export_text.lstrip("\ufeff"))
            for parent in list(root.iter()):
                for child in list(parent):
                    local = child.tag.rsplit("}", 1)[-1]
                    if local == "pou" and child.get("name") == fields.get("name"):
                        parent.remove(child)
            self.export_text = ET.tostring(root, encoding="unicode")
            return {}
        return super().check(op, allow=allow, timeout=timeout, **fields)


# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------
class Base(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(self._cleanup)
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.text = fixture_text()
        for name in ENV_KEYS:
            os.environ.pop(name, None)

    def _cleanup(self):
        shutil.rmtree(self.state_dir, ignore_errors=True)
        for name in ENV_KEYS:
            os.environ.pop(name, None)

    @contextlib.contextmanager
    def cli_gx(self, fake):
        """Patch the CLI's only GxWorks3 construction site to use ``fake``."""
        original = cli.GxWorks3

        def factory(**kwargs):
            gx = original(host=fake, **kwargs)
            gx.cold_reopen = cold_reopen_fake()
            return gx

        cli.GxWorks3 = factory
        with mock.patch.object(
                api_module, "Host",
                side_effect=AssertionError(
                    "an offline CLI test must not construct a real host")):
            try:
                yield fake
            finally:
                cli.GxWorks3 = original

    @contextlib.contextmanager
    def patch_gx(self, replacement):
        original = cli.GxWorks3
        cli.GxWorks3 = replacement
        try:
            yield
        finally:
            cli.GxWorks3 = original

    def run_cli(self, argv):
        """Run ``main`` capturing both streams; verify one JSON envelope."""
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(argv)
        out = stdout.getvalue()
        text = out.strip()
        if "--json" in argv:
            env, end = json.JSONDecoder().raw_decode(text)
            self.assertEqual(text[end:].strip(), "",
                             "stdout must contain exactly one JSON envelope: %r" % out)
        else:
            self.assertEqual(len(text.splitlines()), 1,
                             "stdout must be one compact JSON envelope: %r" % out)
            env = json.loads(text)
        self.assertEqual(set(env), ENVELOPE_KEYS)
        return code, env, out, stderr.getvalue()

    def assert_no_bare_ERROR(self, text):
        """No legacy ``ERROR: ...`` text: the string must not start with
        ``ERROR:`` and must not contain a standalone ``ERROR:`` token.  A
        stable code such as ``SESSION_ERROR:`` (underscore before ERROR) is
        not the banned form."""
        text = str(text)
        self.assertFalse(text.startswith("ERROR:"),
                         "must not start with the legacy ERROR: string: %r" % text)
        self.assertIsNone(re.search(r"(?<![A-Za-z0-9_])ERROR:", text),
                          "must not contain a bare ERROR: string: %r" % text)

    def assert_structured_error(self, env, code):
        self.assertFalse(env["ok"])
        error = env["error"]
        self.assertIsInstance(error, dict)
        self.assertEqual(set(error), ERROR_FIELDS)
        self.assertEqual(error["code"], code)
        for field in ("message", "remediation"):
            self.assertNotIn("ERROR:", error[field])
            self.assert_no_bare_ERROR(error[field])


# ---------------------------------------------------------------------------
# G29: no legacy "ERROR: ..." string from the tool layer (U-03 / P7)
# ---------------------------------------------------------------------------
class NoErrorStringTest(Base):
    def test_tool_source_and_catalogs_never_embed_ERROR_string(self):
        """No module of the gxw3ctl package embeds the case-sensitive
        ``ERROR:`` text; every internal/GX catalog message and remediation is
        free of it; ``Gx3Error`` always formats with the stable code first."""
        package = os.path.join(ROOT, "gxw3ctl")
        scanned = []
        for base, _dirs, files in os.walk(package):
            if "__pycache__" in base:
                continue
            for name in sorted(files):
                if not name.endswith(".py"):
                    continue
                path = os.path.join(base, name)
                with open(path, encoding="utf-8") as handle:
                    source = handle.read()
                self.assertNotIn("ERROR:", source,
                                 "%s must not embed an \"ERROR:\" string" % path)
                scanned.append(path)
        self.assertGreaterEqual(len(scanned), 20)
        self.assertIn(os.path.join(package, "errors.py"), scanned)
        self.assertIn(os.path.join(package, "mcp_server.py"), scanned)
        self.assertIn(os.path.join(package, "__main__.py"), scanned)

        for code, _info in errors.INTERNAL.items():
            with self.subTest(internal=code):
                err = Gx3Error(code)
                self.assertEqual(err.code, code)
                self.assertNotIn("ERROR:", err.message)
                self.assertNotIn("ERROR:", err.remediation)
                self.assertFalse(err.message.startswith("ERROR"))
                self.assertEqual(str(err).split(":", 1)[0], code)
                self.assertFalse(str(err).startswith("ERROR:"))
                payload = err.to_dict()
                self.assertEqual(set(payload), ERROR_FIELDS)
                self.assertEqual(payload["code"], code)
                self.assertNotIn("ERROR:", payload["message"])
                self.assertNotIn("ERROR:", payload["remediation"])

        for (prefix, rc), (name, meaning, fix) in errors.GX_CATALOG.items():
            with self.subTest(prefix=prefix, rc=hex(rc)):
                op = prefix if prefix != "*" else "import"
                err = errors.error_for_gx(op, rc, 0, {})
                self.assertEqual(err.code, name)
                self.assertEqual(err.gx_code, rc)
                self.assertTrue(err.remediation)
                self.assertIn(meaning, err.message)
                self.assertNotIn("ERROR:", err.message)
                self.assertNotIn("ERROR:", err.remediation)
                self.assertFalse(str(err).startswith("ERROR:"))
                self.assertNotIn("ERROR:", json.dumps(err.to_dict(), default=str))

        unknown = errors.error_for_gx("import", 0xDEADBEEF, 0, {})
        self.assertEqual(unknown.code, "UNKNOWN_GX_CODE")
        self.assertTrue(unknown.remediation)
        self.assertNotIn("ERROR:", unknown.message)
        self.assertFalse(str(unknown).startswith("ERROR:"))

    def test_cli_error_envelopes_are_structured_json_without_ERROR_prefix(self):
        """Representative CLI failure paths (invalid input, HostError,
        GxError) each print exactly one JSON envelope with a stable
        ``error.code`` and no legacy ``ERROR:`` message - with and without
        ``--json``."""
        missing = os.path.join(self.dir, "missing.xml")
        code, env, _out, _err = self.run_cli(["validate", "--xml", missing])
        self.assertEqual(code, EXIT_REFUSED)
        self.assertEqual(env["command"], "validate")
        self.assert_structured_error(env, "INVALID_INPUT")
        code_json, env_json, _out, _err = self.run_cli(
            ["validate", "--xml", missing, "--json"])
        self.assertEqual((code_json, env_json["command"]), (code, "validate"))
        self.assertEqual(env_json["error"], env["error"])

        class _HostBoom:
            def __init__(self, **kwargs):
                self.kwargs = dict(kwargs)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def info(self):
                raise HostError("host channel closed")

        with self.patch_gx(_HostBoom):
            code, env, _out, _err = self.run_cli(["version"])
        self.assertEqual(code, EXIT_HOST_UNREACHABLE)
        self.assertEqual(env["command"], "version")
        self.assert_structured_error(env, "HOST_UNAVAILABLE")
        self.assertIn("host channel closed", env["error"]["message"])

        class _GxRawBoom:
            def __init__(self, **kwargs):
                self.kwargs = dict(kwargs)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def catalog(self):
                raise GxError("import", 0x1903, 0, {})

        with self.patch_gx(_GxRawBoom):
            code, env, _out, _err = self.run_cli(["catalog"])
        self.assertEqual(code, EXIT_VERIFY)
        self.assertEqual(env["command"], "catalog")
        self.assert_structured_error(env, "GX_IMPORT_FAILED")
        self.assertEqual(env["error"]["gx_code"], "0x00001903")
        self.assertIn("0x1903", env["error"]["message"])

    def test_api_Gx3Error_is_structured_with_stable_code_not_ERROR_string(self):
        """API failures are ``Gx3Error`` objects: stable ``code``/``exit_code``,
        ``to_dict()`` fields, formatted ``<CODE>: ...`` - never ``ERROR: ...``."""
        fake = FakeHost(self.text, self.path)
        gx = make_gx(fake)
        with gx.open(self.path) as project:
            with self.assertRaises(Gx3Error) as ctx:
                project.rename_object("ProgPou", "RenamedPou")
            err = ctx.exception
            self.assertEqual(err.code, "POLICY_REFUSED")
            self.assertEqual(err.exit_code, EXIT_REFUSED)
            self.assertEqual(err.to_dict()["code"], "POLICY_REFUSED")
            self.assertEqual(set(err.to_dict()), ERROR_FIELDS)
            self.assertNotIn("ERROR:", err.message)
            self.assertNotIn("ERROR:", err.remediation)
            self.assertFalse(str(err).startswith("ERROR:"))
            self.assertTrue(str(err).startswith("POLICY_REFUSED:"))
            self.assertNotIn("rename_object", [c["op"] for c in fake.calls])

        payload = write_payload(self.dir, st_pou_payload())
        fake = FakeHost(self.text, self.path, import_errors=1)
        gx = make_gx(fake)
        with gx.open(self.path) as project:
            with self.assertRaises(Gx3Error) as ctx:
                project.apply_xml(payload)
        err = ctx.exception
        self.assertEqual(err.code, "GX_IMPORT_ERRORS")
        self.assertEqual(err.exit_code, EXIT_VERIFY)
        self.assertEqual(err.to_dict()["code"], "GX_IMPORT_ERRORS")
        self.assertTrue(err.receipt and os.path.isfile(err.receipt))
        self.assertNotIn("ERROR:", err.message)
        self.assertFalse(err.message.startswith("ERROR"))
        self.assertFalse(str(err).startswith("ERROR:"))
        self.assertNotIn("ERROR:", json.dumps(err.to_dict(), default=str))

    def test_session_wire_and_client_errors_are_structured(self):
        """Session-daemon failure paths: the wire answer is one JSON object
        with an ``error.code`` (no ``ERROR:`` text) and the documented
        ``exit_code``; the client raises a structured ``Gx3Error`` using that
        exit code; a failing project method becomes ``SESSION_ERROR`` with the
        documented exit 1 (t48) and the session stays open/clean."""
        with _Daemon() as daemon:
            raw, response = _wire_request(daemon.port, {
                "token": daemon.token, "op": "call",
                "session_id": "s-missing", "method": "info"})
            self.assertNotIn("\n", raw)
            self.assertFalse(response["ok"])
            self.assertEqual(response["error"]["code"], "NOT_FOUND")
            self.assertEqual(response["error"]["exit_code"], EXIT_REFUSED)
            self.assertNotIn("ERROR:", response["error"]["message"])
            self.assertFalse(response["error"]["message"].startswith("ERROR"))

            raw, response = _wire_request(daemon.port, {
                "token": "wrong-token", "op": "ping"})
            self.assertFalse(response["ok"])
            self.assertEqual(response["error"]["code"], "POLICY_REFUSED")
            self.assertEqual(response["error"]["exit_code"], EXIT_REFUSED)
            self.assertNotIn("ERROR:", response["error"]["message"])

            raw, response = _wire_request(daemon.port, {
                "token": daemon.token, "op": "nope"})
            self.assertFalse(response["ok"])
            self.assertEqual(response["error"]["code"], "UNKNOWN_COMMAND")
            self.assertEqual(response["error"]["exit_code"], EXIT_REFUSED)
            self.assertNotIn("ERROR:", response["error"]["message"])

            with self.assertRaises(Gx3Error) as ctx:
                session.request({"op": "call", "session_id": "s-missing",
                                 "method": "info"})
            err = ctx.exception
            self.assertEqual(err.code, "NOT_FOUND")
            self.assertEqual(err.exit_code, EXIT_REFUSED)
            self.assertNotIn("ERROR:", err.message)
            self.assertFalse(str(err).startswith("ERROR:"))
            self.assertTrue(str(err).startswith("NOT_FOUND:"))

            # the client takes the wire exit_code for the token refusal too
            with self.assertRaises(Gx3Error) as ctx:
                session.request({"op": "ping"}, port=daemon.port,
                                token="wrong-token")
            self.assertEqual(ctx.exception.code, "POLICY_REFUSED")
            self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)

        with _Daemon() as daemon:
            project = _BoomProject(self.path)
            row = _session_row(daemon, "s-boom", project, self.path)
            # a plain RuntimeError from a project method is an unexpected
            # host-method exception: the outcome is unknown (OUTCOME_UNKNOWN,
            # exit 1) and the session must not be reopened as if it were open
            raw, response = _wire_request(daemon.port, {
                "token": daemon.token, "op": "call", "session_id": "s-boom",
                "method": "info"})
            self.assertFalse(response["ok"])
            self.assertEqual(response["error"]["code"], "OUTCOME_UNKNOWN")
            self.assertEqual(response["error"]["exit_code"], EXIT_FAILURE,
                             "OUTCOME_UNKNOWN is documented as exit 1")
            self.assertEqual(response["error"]["stage"], "host")
            self.assertNotIn("ERROR:", response["error"]["message"])
            with self.assertRaises(Gx3Error) as ctx:
                session.request({"op": "call", "session_id": "s-boom",
                                 "method": "info"})
            err = ctx.exception
            self.assertEqual(err.code, "OUTCOME_UNKNOWN")
            self.assertEqual(err.exit_code, EXIT_FAILURE,
                             "OUTCOME_UNKNOWN over the wire must be exit 1")
            self.assertEqual(err.stage, "host")
            self.assertIn("kaboom", err.message)
            self.assertEqual(err.to_dict()["code"], "OUTCOME_UNKNOWN")
            self.assertEqual(err.details["outcome"], "outcome_unknown")
            self.assertEqual(err.details["leave_state"],
                             {"modified": "unknown", "compiled": "unknown"})
            self.assertNotIn("ERROR:", err.message)
            self.assertFalse(str(err).startswith("ERROR:"))
            self.assertEqual(row["state"], "unknown")
            self.assertFalse(row.get("inflight"))

    def test_session_wire_exit_codes_match_documented_catalog(self):
        """t48: exit codes over the loopback daemon + client.  The daemon's
        error envelope carries exit_code; the client uses it: HOST_TIMEOUT 124,
        PROJECT_LOCKED 2, INVALID_INPUT 2, NOT_FOUND 2, SESSION_ERROR 1 --
        all through real socket round trips (no live GX)."""
        events = []
        started = threading.Event()

        class _Slow:
            path = self.path
            readonly = False

            def save(self, **kwargs):
                event = threading.Event()
                events.append(event)
                started.set()
                event.wait(10)
                return {"done": True}

            def close(self):
                pass

        with _Daemon() as daemon:
            _session_row(daemon, "s-slow", _Slow(), self.path)
            try:
                # HOST_TIMEOUT: daemon-side 124 answer, raw wire + client
                raw, response = _wire_request(daemon.port, {
                    "token": daemon.token, "op": "call", "session_id": "s-slow",
                    "method": "save", "timeout": 0.05})
                self.assertTrue(started.wait(2))
                self.assertFalse(response["ok"])
                self.assertEqual(response["error"]["code"], "HOST_TIMEOUT")
                self.assertEqual(response["error"]["exit_code"], EXIT_TIMEOUT)
                events[0].set()
                with self.assertRaises(Gx3Error) as ctx:
                    session.request({"op": "call", "session_id": "s-slow",
                                     "method": "save", "timeout": 0.05},
                                    port=daemon.port, token=daemon.token)
                self.assertEqual(ctx.exception.code, "HOST_TIMEOUT")
                self.assertEqual(ctx.exception.exit_code, EXIT_TIMEOUT)
                self.assertEqual(ctx.exception.details["outcome"],
                                 "outcome_unknown")
                # let both late slow workers finish and release the global lock
                for event in list(events):
                    event.set()
                deadline = time.time() + 5
                while time.time() < deadline and \
                        daemon.sessions["s-slow"].get("inflight"):
                    time.sleep(0.01)

                # INVALID_INPUT (no session_id) and NOT_FOUND (unknown session)
                raw, response = _wire_request(daemon.port, {
                    "token": daemon.token, "op": "call", "method": "info"})
                self.assertEqual(response["error"]["code"], "INVALID_INPUT")
                self.assertEqual(response["error"]["exit_code"], EXIT_REFUSED)
                with self.assertRaises(Gx3Error) as ctx:
                    session.request({"op": "call", "method": "info"},
                                    port=daemon.port, token=daemon.token)
                self.assertEqual(ctx.exception.code, "INVALID_INPUT")
                self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
                raw, response = _wire_request(daemon.port, {
                    "token": daemon.token, "op": "call", "session_id": "nope",
                    "method": "info"})
                self.assertEqual(response["error"]["code"], "NOT_FOUND")
                self.assertEqual(response["error"]["exit_code"], EXIT_REFUSED)
                with self.assertRaises(Gx3Error) as ctx:
                    session.request({"op": "call", "session_id": "nope",
                                     "method": "info"},
                                    port=daemon.port, token=daemon.token)
                self.assertEqual(ctx.exception.code, "NOT_FOUND")
                self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)

                # PROJECT_LOCKED: the live write session row already holds the
                # project, so a second write open is refused with exit 2
                raw, response = _wire_request(daemon.port, {
                    "token": daemon.token, "op": "open", "path": self.path})
                self.assertEqual(response["error"]["code"], "PROJECT_LOCKED")
                self.assertEqual(response["error"]["exit_code"], EXIT_REFUSED)
                with self.assertRaises(Gx3Error) as ctx:
                    session.request({"op": "open", "path": self.path},
                                    port=daemon.port, token=daemon.token)
                self.assertEqual(ctx.exception.code, "PROJECT_LOCKED")
                self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
            finally:
                for event in list(events):
                    event.set()
            deadline = time.time() + 5
            while time.time() < deadline and daemon.sessions["s-slow"].get("inflight"):
                time.sleep(0.01)
            closed = session.request({"op": "close", "session_id": "s-slow"},
                                     port=daemon.port, token=daemon.token)
            self.assertEqual(closed["closed"], ["s-slow"])

    def test_mcp_error_results_are_iserror_payloads_with_code(self):
        """MCP failures return ``isError: true`` with a JSON payload carrying
        ``error.code`` (never a bare ``ERROR:`` string); JSON-RPC framing errors
        keep numeric codes and structured messages; a tool call over a running
        daemon returns SESSION_ERROR for a failing project method."""
        result = mcp_server.call_tool("no_such_tool", {})
        self.assertTrue(result["isError"])
        payload = json.loads(result["content"][0]["text"])
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "UNKNOWN_TOOL")
        self.assert_no_bare_ERROR(payload["error"]["message"])
        self.assertEqual(result["structuredContent"], payload)

        result = mcp_server.call_tool("project_info", {})
        self.assertTrue(result["isError"])
        payload = json.loads(result["content"][0]["text"])
        self.assertEqual(payload["error"]["code"], "INVALID_INPUT")
        self.assertTrue(payload["error"].get("remediation"))

        def _refuse(_payload):
            raise Gx3Error("TOKEN_REPLAYED", "replayed")

        result = mcp_server.call_tool("save", {"session_id": "s1"}, client=_refuse)
        self.assertTrue(result["isError"])
        payload = json.loads(result["content"][0]["text"])
        self.assertEqual(payload["error"]["code"], "TOKEN_REPLAYED")
        self.assert_no_bare_ERROR(payload["error"]["message"])

        def _crash(_payload):
            raise RuntimeError("kaboom")

        result = mcp_server.call_tool("project_info", {"session_id": "s1"},
                                      client=_crash)
        self.assertTrue(result["isError"])
        payload = json.loads(result["content"][0]["text"])
        self.assertEqual(payload["error"]["code"], "RuntimeError")
        self.assertEqual(payload["error"]["message"], "kaboom")
        self.assert_no_bare_ERROR(payload["error"]["message"])

        bad_method = mcp_server.handle({"jsonrpc": "2.0", "id": 7, "method": "nope"})
        self.assertEqual(bad_method["error"]["code"], -32601)
        self.assert_no_bare_ERROR(bad_method["error"]["message"])
        invalid = mcp_server.handle("not-a-request")
        self.assertEqual(invalid["error"]["code"], -32600)
        self.assert_no_bare_ERROR(invalid["error"]["message"])
        via_handle = mcp_server.handle({
            "jsonrpc": "2.0", "id": 8, "method": "tools/call",
            "params": {"name": "no_such_tool", "arguments": {}}})
        self.assertTrue(via_handle["result"]["isError"])
        payload = json.loads(via_handle["result"]["content"][0]["text"])
        self.assertEqual(payload["error"]["code"], "UNKNOWN_TOOL")

        with _Daemon() as daemon:
            project = _BoomProject(self.path)
            _session_row(daemon, "s-boom", project, self.path)
            result = mcp_server.call_tool("project_info", {"session_id": "s-boom"})
            self.assertTrue(result["isError"])
            payload = json.loads(result["content"][0]["text"])
            self.assertEqual(payload["error"]["code"], "OUTCOME_UNKNOWN")
            self.assert_no_bare_ERROR(payload["error"]["message"])
            self.assertTrue(payload["error"]["message"].startswith(
                "OUTCOME_UNKNOWN:"))
            self.assertEqual(payload["error"]["message"].count("ERROR:"), 0)
            self.assertIn("kaboom", payload["error"]["message"])
            self.assertEqual(result["structuredContent"], payload)

    def test_mcp_stdio_errors_stay_json_rpc_on_stdout(self):
        """The stdio MCP loop answers a parse error and an unknown-tool call
        with JSON-RPC error/result objects on stdout (one JSON object per
        line, no ``ERROR:`` text); only the log line goes to stderr."""
        stdin = io.StringIO(
            "not-json\n"
            '{"jsonrpc":"2.0","id":1,"method":"tools/call",'
            '"params":{"name":"no_such_tool","arguments":{}}}\n')
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = mcp_server.run_stdio(stdin=stdin, stdout=stdout)
        self.assertEqual(code, 0)
        lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["error"]["code"], -32700)
        self.assert_no_bare_ERROR(lines[0]["error"]["message"])
        self.assertTrue(lines[1]["result"]["isError"])
        payload = json.loads(lines[1]["result"]["content"][0]["text"])
        self.assertEqual(payload["error"]["code"], "UNKNOWN_TOOL")
        self.assertNotIn("ERROR:", stdout.getvalue())
        self.assertIn("[mcp] response", stderr.getvalue())


# ---------------------------------------------------------------------------
# G30: CLI dispatch for the remaining commands
# ---------------------------------------------------------------------------
class CliDispatchGapTest(Base):
    def test_parser_accepts_g30_commands_and_setup_is_not_a_command(self):
        """The seven real G30 commands parse; the audit row's ``setup`` is not
        a parser command and is not documented in docs/COMMANDS.md (the
        setup-like ``doctor`` and ``session`` commands have their own tests)."""
        names = set(command_names())
        for name in ("verify", "recover", "save-as", "rename-object",
                     "delete-object", "change-plc-type", "monitor"):
            self.assertIn(name, names)
        self.assertNotIn("setup", names,
                         "the audit row's 'setup' is not a parser command; no "
                         "setup command exists in this build")
        parser = build_parser()
        verify = parser.parse_args(["verify", "p.gx3", "other.gx3"])
        self.assertEqual((verify.project, verify.other), ("p.gx3", "other.gx3"))
        recover = parser.parse_args(["recover", "p.gx3", "--run-dir", "rd"])
        self.assertEqual((recover.project, recover.run_dir), ("p.gx3", "rd"))
        save_as = parser.parse_args(["save-as", "p.gx3", "copy.gx3",
                                     "--title", "T", "--apply"])
        self.assertEqual((save_as.path, save_as.title, save_as.apply),
                         ("copy.gx3", "T", True))
        rename = parser.parse_args(["rename-object", "p.gx3", "A", "B"])
        self.assertEqual((rename.name, rename.new_name, rename.apply),
                         ("A", "B", False))
        delete = parser.parse_args(["delete-object", "p.gx3", "A", "--apply"])
        self.assertEqual((delete.name, delete.apply), ("A", True))
        change = parser.parse_args(["change-plc-type", "p.gx3", "FX5U"])
        self.assertEqual((change.cpu, change.apply), ("FX5U", False))
        monitor = parser.parse_args(["monitor", "p.gx3", "D0", "--count", "1"])
        self.assertEqual((monitor.devices, monitor.count, monitor.sim),
                         (["D0"], 1, False))
        with open(os.path.join(ROOT, "docs", "COMMANDS.md"), encoding="utf-8") as fh:
            docs = fh.read()
        self.assertNotIn("- `setup`", docs)

    def test_verify_dispatch_readonly_and_envelope(self):
        """``verify`` opens the project read-only, calls the host verify with
        the absolute comparison path, prints one envelope and closes."""
        fake = FakeHost(self.text, self.path)
        other = os.path.join(self.dir, "other.gx3")
        with open(other, "wb") as handle:
            handle.write(fixture_bytes())
        with self.cli_gx(fake):
            code, env, _out, _err = self.run_cli(["verify", self.path, other])
        self.assertEqual(code, EXIT_OK)
        self.assertTrue(env["ok"])
        self.assertEqual(env["command"], "verify")
        self.assertEqual(env["data"], {})
        self.assertIsNone(env["error"])
        opens = fake.ops("open")
        self.assertEqual(len(opens), 1)
        self.assertIs(opens[0]["readonly"], True)
        calls = fake.ops("verify")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["other_path"], os.path.abspath(other))
        self.assertEqual(len(fake.ops("close")), 1)
        with self.cli_gx(fake):
            code_json, env_json, _out, _err = self.run_cli(
                ["verify", self.path, other, "--json"])
        self.assertEqual(code_json, EXIT_OK)
        self.assertEqual(env_json["data"], {})

    def test_recover_runs_gated_rebuild_and_reports_diff_equal(self):
        """``recover`` opens a writable project (documented: not a read-only
        report), runs the gated rebuild, compares the export before/after
        (``diff_equal``) and returns the committed flags/outcome/receipt."""
        fake = FakeHost(self.text, self.path)
        run_dir = os.path.join(self.dir, "run_recover")
        with self.cli_gx(fake):
            code, env, _out, _err = self.run_cli(
                ["recover", self.path, "--run-dir", run_dir])
        self.assertEqual(code, EXIT_OK)
        self.assertTrue(env["ok"])
        self.assertEqual(env["command"], "recover")
        data = env["data"]
        self.assertIs(data["rebuilt"], True)
        self.assertIs(data["diff_equal"], True)
        self.assertEqual(data["outcome"], "committed")
        self.assertEqual(data["flags"], {"compiled": True, "modified": False})
        self.assertTrue(os.path.isfile(data["receipt"]))
        receipt = state.read_json(data["receipt"])
        self.assertEqual(receipt["outcome"], "committed")
        self.assertEqual(data["run_id"], receipt["run_id"])
        self.assertEqual(env["receipt"]["path"], data["receipt"])
        self.assertTrue(data["run_id"])
        opens = fake.ops("open")
        self.assertEqual(len(opens), 1)
        self.assertIs(opens[0]["readonly"], False)
        self.assertEqual(len(fake.ops("rebuild")), 1)
        self.assertEqual(len(fake.ops("save")), 1)
        self.assertTrue(receipt["cold_reopen"]["ok"])
        self.assertGreaterEqual(len(fake.ops("export_xml")), 2)

    def test_recover_rebuild_failure_is_gated_exit_3(self):
        """A rebuild error during ``recover`` is rejected: GX_BUILD_ERRORS,
        exit 3, a rejected receipt, and no save."""
        fake = FakeHost(self.text, self.path, rebuild_errors=1)
        run_dir = os.path.join(self.dir, "run_recover_bad")
        with self.cli_gx(fake):
            code, env, _out, _err = self.run_cli(
                ["recover", self.path, "--run-dir", run_dir])
        self.assertEqual(code, EXIT_VERIFY)
        self.assertEqual(env["command"], "recover")
        self.assert_structured_error(env, "GX_BUILD_ERRORS")
        self.assertNotIn("rebuilt", env["data"])
        self.assertTrue(env["receipt"]["path"])
        receipt = state.read_json(env["receipt"]["path"])
        self.assertEqual(receipt["outcome"], "rejected")
        self.assertIn("GX_BUILD_ERRORS", receipt.get("recover_note") or "")
        self.assertEqual(len(fake.ops("save")), 0)

    def test_save_as_new_path_and_overwrite_consent(self):
        """A save-as to a new path is C1 and commits; overwriting an existing
        target is C2 - refused POLICY_REFUSED without --apply (audited, no host
        save_as, target bytes unchanged) and committed with --apply."""
        fake = _ObjectFake(self.text, self.path)
        new_target = os.path.join(self.dir, "copy_new.gx3")
        run_new = os.path.join(self.dir, "run_saveas_new")
        with self.cli_gx(fake):
            code, env, _out, _err = self.run_cli(
                ["save-as", self.path, new_target, "--run-dir", run_new])
        self.assertEqual(code, EXIT_OK)
        self.assertTrue(env["ok"])
        self.assertEqual(env["command"], "save-as")
        self.assertEqual(env["data"]["outcome"], "committed")
        self.assertTrue(env["data"]["cold_reopen"]["ok"])
        self.assertTrue(os.path.isfile(new_target))
        saves = fake.ops("save_as")
        self.assertEqual(len(saves), 1)
        self.assertEqual(saves[0]["path"], os.path.abspath(new_target))
        audit = state.read_audit(200)
        self.assertTrue(any(row["op"] == "save_as" and row["decision"] == "allowed"
                            for row in audit))

        existing = os.path.join(self.dir, "copy_existing.gx3")
        write_fake_gx3(existing, self.text)
        before_sha = state.sha256_file(existing)
        saves_before = len(fake.ops("save_as"))
        run_over = os.path.join(self.dir, "run_saveas_over")
        with self.cli_gx(fake):
            code, env, _out, _err = self.run_cli(
                ["save-as", self.path, existing, "--run-dir", run_over])
        self.assertEqual(code, EXIT_REFUSED)
        self.assert_structured_error(env, "POLICY_REFUSED")
        self.assertEqual(len(fake.ops("save_as")), saves_before)
        self.assertEqual(state.sha256_file(existing), before_sha)
        audit = state.read_audit(200)
        self.assertTrue(any(row["op"] == "save_as_overwrite"
                            and row["decision"] == "refused" for row in audit))

        run_over_ok = os.path.join(self.dir, "run_saveas_over_ok")
        with self.cli_gx(fake):
            code, env, _out, _err = self.run_cli(
                ["save-as", self.path, existing, "--apply",
                 "--run-dir", run_over_ok])
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(env["data"]["outcome"], "committed")
        self.assertTrue(env["data"]["cold_reopen"]["ok"])
        self.assertEqual(len(fake.ops("save_as")), saves_before + 1)
        audit = state.read_audit(200)
        self.assertTrue(any(row["op"] == "save_as_overwrite"
                            and row["decision"] == "allowed" for row in audit))

    def test_rename_object_requires_apply_then_commits(self):
        """rename-object is C2: refused without --apply (audited, no host op,
        file unchanged) and committed with --apply (diff non-equal, renamed
        POU, committed receipt, allowed audit row)."""
        fake = _ObjectFake(self.text, self.path)
        before_sha = state.sha256_file(self.path)
        with self.cli_gx(fake):
            code, env, _out, _err = self.run_cli(
                ["rename-object", self.path, "ProgPou", "ProgRenamed"])
        self.assertEqual(code, EXIT_REFUSED)
        self.assertEqual(env["command"], "rename-object")
        self.assert_structured_error(env, "POLICY_REFUSED")
        self.assertEqual(len(fake.ops("rename_object")), 0)
        self.assertEqual(state.sha256_file(self.path), before_sha)
        audit = state.read_audit(200)
        self.assertTrue(any(row["op"] == "rename_object"
                            and row["decision"] == "refused" for row in audit))

        run_dir = os.path.join(self.dir, "run_rename")
        with self.cli_gx(fake):
            code, env, _out, _err = self.run_cli(
                ["rename-object", self.path, "ProgPou", "ProgRenamed",
                 "--apply", "--run-dir", run_dir])
        self.assertEqual(code, EXIT_OK)
        self.assertTrue(env["ok"])
        self.assertEqual(env["command"], "rename-object")
        self.assertEqual(env["data"]["outcome"], "committed")
        self.assertIs(env["data"]["diff_summary"]["equal"], False)
        calls = fake.ops("rename_object")
        self.assertEqual([(c["name"], c["new_name"]) for c in calls],
                         [("ProgPou", "ProgRenamed")])
        pous = gate.pous(fake.export_text)
        self.assertIn("ProgRenamed", pous)
        self.assertNotIn("ProgPou", pous)
        self.assertTrue(os.path.isfile(env["receipt"]["path"]))
        self.assertEqual(state.read_json(env["receipt"]["path"])["outcome"],
                         "committed")
        audit = state.read_audit(200)
        self.assertTrue(any(row["op"] == "rename_object"
                            and row["decision"] == "allowed" for row in audit))

    def test_delete_object_requires_apply_then_commits(self):
        """delete-object is C2: refused without --apply (no host op) and
        committed with --apply (POU gone from the export, committed receipt)."""
        fake = _ObjectFake(self.text, self.path)
        with self.cli_gx(fake):
            code, env, _out, _err = self.run_cli(
                ["delete-object", self.path, "ProgPou"])
        self.assertEqual(code, EXIT_REFUSED)
        self.assertEqual(env["command"], "delete-object")
        self.assert_structured_error(env, "POLICY_REFUSED")
        self.assertEqual(len(fake.ops("delete_object")), 0)
        audit = state.read_audit(200)
        self.assertTrue(any(row["op"] == "delete_object"
                            and row["decision"] == "refused" for row in audit))

        run_dir = os.path.join(self.dir, "run_delete")
        with self.cli_gx(fake):
            code, env, _out, _err = self.run_cli(
                ["delete-object", self.path, "ProgPou", "--apply",
                 "--run-dir", run_dir])
        self.assertEqual(code, EXIT_OK)
        self.assertTrue(env["ok"])
        self.assertEqual(env["command"], "delete-object")
        self.assertEqual(env["data"]["outcome"], "committed")
        self.assertIs(env["data"]["diff_summary"]["equal"], False)
        self.assertEqual([c["name"] for c in fake.ops("delete_object")],
                         ["ProgPou"])
        self.assertNotIn("ProgPou", gate.pous(fake.export_text))
        self.assertTrue(os.path.isfile(env["receipt"]["path"]))
        audit = state.read_audit(200)
        self.assertTrue(any(row["op"] == "delete_object"
                            and row["decision"] == "allowed" for row in audit))

    def test_change_plc_type_requires_apply_then_commits(self):
        """change-plc-type is C2: refused without --apply (no host op) and
        committed with --apply (host op carries cpu_name, committed receipt)."""
        fake = _ObjectFake(self.text, self.path)
        with self.cli_gx(fake):
            code, env, _out, _err = self.run_cli(
                ["change-plc-type", self.path, "FX5U"])
        self.assertEqual(code, EXIT_REFUSED)
        self.assertEqual(env["command"], "change-plc-type")
        self.assert_structured_error(env, "POLICY_REFUSED")
        self.assertEqual(len(fake.ops("change_plc_type")), 0)
        audit = state.read_audit(200)
        self.assertTrue(any(row["op"] == "change_plc_type"
                            and row["decision"] == "refused" for row in audit))

        run_dir = os.path.join(self.dir, "run_plctype")
        with self.cli_gx(fake):
            code, env, _out, _err = self.run_cli(
                ["change-plc-type", self.path, "FX5U", "--apply",
                 "--run-dir", run_dir])
        self.assertEqual(code, EXIT_OK)
        self.assertTrue(env["ok"])
        self.assertEqual(env["command"], "change-plc-type")
        self.assertEqual(env["data"]["outcome"], "committed")
        calls = fake.ops("change_plc_type")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["cpu_name"], "FX5U")
        self.assertTrue(os.path.isfile(env["receipt"]["path"]))
        self.assertEqual(state.read_json(env["receipt"]["path"])["outcome"],
                         "committed")
        audit = state.read_audit(200)
        self.assertTrue(any(row["op"] == "change_plc_type"
                            and row["decision"] == "allowed" for row in audit))

    def test_monitor_polls_devices_with_count_and_single_envelope(self):
        """``monitor`` polls the device list (two counted reads), prints one
        JSON envelope with the samples on stdout, one human line per sample on
        stderr, opens the project writable and closes it."""
        fake = FakeHost(self.text, self.path)
        with self.cli_gx(fake):
            code, env, _out, err = self.run_cli(
                ["monitor", self.path, "D0", "D1", "--count", "2",
                 "--interval", "0"])
        self.assertEqual(code, EXIT_OK)
        self.assertTrue(env["ok"])
        self.assertEqual(env["command"], "monitor")
        samples = env["data"]["samples"]
        self.assertEqual(len(samples), 2)
        self.assertEqual(samples[0]["values"], {"D0": 0, "D1": 0})
        self.assertEqual(len(fake.ops("read_devices_run")), 2)
        opens = fake.ops("open")
        self.assertEqual(len(opens), 1)
        self.assertIs(opens[0]["readonly"], False)
        self.assertEqual(len(fake.ops("close")), 1)
        self.assertEqual(len(err.strip().splitlines()), 2)
        self.assertIn("D0=0", err)


# ---------------------------------------------------------------------------
# G31(a): close(discard) in finally
# ---------------------------------------------------------------------------
class CloseInFinallyTest(Base):
    def test_project_context_closes_on_body_exception(self):
        fake = FakeHost(self.text, self.path)
        gx = make_gx(fake)
        with self.assertRaises(RuntimeError):
            with gx.open(self.path) as project:
                raise RuntimeError("body failed after open")
        self.assertTrue(project._closed)
        self.assertEqual(len(fake.ops("close")), 1,
                         "Project.__exit__ must close the project on a raising body")

    def test_gxworks3_context_closes_owned_host_on_body_exception(self):
        host = FakeHost(self.text, self.path)
        closed = []
        host.close = lambda: closed.append(True)
        with mock.patch.object(api_module, "Host", lambda **kw: host):
            with self.assertRaises(RuntimeError):
                with GxWorks3() as gx:
                    self.assertTrue(gx._owns_host)
                    raise RuntimeError("body failed after host start")
        self.assertEqual(closed, [True],
                         "GxWorks3.__exit__ must close an owned host on a raising body")

    def test_cli_create_closes_project_in_finally_when_body_raises(self):
        """cmd_create's explicit try/finally still closes the project when a
        later read raises (flags() -> HostError): one close op, no leak."""
        class _FlagsBoom(FakeHost):
            def check(self, op, allow=(), timeout=None, **fields):
                if op == "flags":
                    self.calls.append({"op": op})
                    raise HostError("flags channel closed")
                return super().check(op, allow=allow, timeout=timeout, **fields)

        fake = _FlagsBoom(self.text, self.path)
        created = os.path.join(self.dir, "created.gx3")
        with self.cli_gx(fake):
            code, env, _out, _err = self.run_cli(["create", created])
        self.assertEqual(code, EXIT_HOST_UNREACHABLE)
        self.assertEqual(env["command"], "create")
        self.assert_structured_error(env, "HOST_UNAVAILABLE")
        self.assertEqual(len(fake.ops("create")), 1)
        self.assertGreaterEqual(len(fake.ops("flags")), 1)
        self.assertEqual(len(fake.ops("close")), 1,
                         "cmd_create's finally must close the project when flags() raised")

    def test_cli_failing_command_closes_project_via_context(self):
        """A CLI command whose host call fails after open still closes the
        project (the with-context exit) and prints a structured envelope."""
        class _VerifyBoom(FakeHost):
            def check(self, op, allow=(), timeout=None, **fields):
                if op == "verify":
                    self.calls.append({"op": op})
                    raise HostError("verify channel closed")
                return super().check(op, allow=allow, timeout=timeout, **fields)

        fake = _VerifyBoom(self.text, self.path)
        other = os.path.join(self.dir, "other.gx3")
        with self.cli_gx(fake):
            code, env, _out, _err = self.run_cli(["verify", self.path, other])
        self.assertEqual(code, EXIT_HOST_UNREACHABLE)
        self.assertEqual(env["command"], "verify")
        self.assert_structured_error(env, "HOST_UNAVAILABLE")
        self.assertEqual(len(fake.ops("verify")), 1)
        self.assertEqual(len(fake.ops("close")), 1)

    def test_daemon_open_failure_releases_lock_and_leaves_no_session(self):
        """open_session acquires the project lock before calling the host; a
        failing open must release it and register no session."""
        daemon = session.SessionDaemon()
        lock = session._lock_path(self.path)

        class _Gx:
            def open(self, path, readonly=False):
                raise RuntimeError("open blew up")

        daemon._gx = lambda: _Gx()
        with self.assertRaises(RuntimeError):
            daemon.open_session(self.path, readonly=False)
        self.assertFalse(os.path.exists(lock),
                         "open failure must release the project lock")
        self.assertEqual(daemon.sessions, {})

    def test_daemon_failing_call_settles_session_and_releases_lock_on_close(self):
        """A failing daemon call pops its inflight entry and returns the
        session to 'open' (lock still held, a later call succeeds); closing
        the session then closes the project and releases the lock."""
        daemon = session.SessionDaemon()
        lock = session._lock_path(self.path)
        session.acquire_lock(self.path, "s-fail")

        class _Project:
            path = self.path
            readonly = False

            def __init__(self):
                self.closed = False

            def info(self):
                return {"plc_type": {"name": "FX5U"}}

            def flags(self):
                raise ValueError("kaboom")

            def close(self):
                self.closed = True

        project = _Project()
        row = _session_row(daemon, "s-fail", project, self.path)
        with self.assertRaises(ValueError):
            daemon._handle_call({"session_id": "s-fail", "method": "flags"})
        self.assertEqual(row["state"], "open")
        self.assertFalse(row.get("inflight"))
        self.assertTrue(os.path.exists(lock),
                        "the session lock stays held while the session is open")
        data = daemon._handle_call({"session_id": "s-fail", "method": "info"})
        self.assertTrue(data["ok"])
        self.assertEqual(row["state"], "open")
        result = daemon.close_session("s-fail")
        self.assertEqual(result, {"closed": ["s-fail"]})
        self.assertTrue(project.closed)
        self.assertFalse(os.path.exists(lock),
                         "closing the session releases the lock")
        self.assertNotIn("s-fail", daemon.sessions)

    def test_daemon_shutdown_closes_sessions_and_cleans_registry_in_finally(self):
        """_shutdown closes every session, releases the lock and removes the
        registry even when project.close()/gx.close() raise."""
        daemon = session.SessionDaemon()
        lock = session._lock_path(self.path)
        session.acquire_lock(self.path, "s-shut")

        class _Project:
            path = self.path
            readonly = False

            def __init__(self):
                self.close_calls = 0

            def close(self):
                self.close_calls += 1
                raise RuntimeError("close blew up")

        project = _Project()
        row = _session_row(daemon, "s-shut", project, self.path)
        gx_closed = []

        class _Gx:
            def close(self):
                gx_closed.append(True)
                raise RuntimeError("gx close blew up")

        daemon.gx = _Gx()
        state.write_json(session.daemon_path(),
                         {"pid": os.getpid(), "port": 1, "token": "t", "sessions": []})
        daemon._shutdown()
        self.assertTrue(row["closed"])
        self.assertEqual(row["state"], "closed")
        self.assertEqual(project.close_calls, 1)
        self.assertFalse(os.path.exists(lock),
                         "shutdown must release the lock when project.close raises")
        self.assertEqual(daemon.sessions, {})
        self.assertEqual(gx_closed, [True])
        self.assertFalse(os.path.exists(session.daemon_path()),
                         "shutdown removes the daemon registry even after close errors")

    def test_session_request_closes_socket_in_finally(self):
        """session.request closes its socket on success, timeout, dropped
        connection and a remote refusal (the finally around the recv loop)."""
        class _Sock:
            def __init__(self, recv):
                self._recv = recv
                self.closed = False
                self.sent = b""

            def settimeout(self, timeout):
                pass

            def sendall(self, data):
                self.sent += data

            def recv(self, size):
                return self._recv()

            def close(self):
                self.closed = True

        sock = _Sock(lambda: b'{"ok": true, "data": {"pong": true}}\n')
        with mock.patch.object(session.socket, "create_connection", return_value=sock):
            data = session.request({"op": "ping"}, port=5555, token="t")
        self.assertEqual(data, {"pong": True})
        self.assertTrue(sock.closed)

        def _timed_out():
            raise socket.timeout("timed out")

        sock = _Sock(_timed_out)
        with mock.patch.object(session.socket, "create_connection", return_value=sock):
            with self.assertRaises(Gx3Error) as ctx:
                session.request({"op": "ping"}, port=5555, token="t")
        self.assertEqual(ctx.exception.code, "HOST_TIMEOUT")
        self.assertEqual(ctx.exception.exit_code, EXIT_TIMEOUT)
        self.assertEqual(ctx.exception.details["outcome"], "outcome_unknown")
        self.assertTrue(sock.closed)

        sock = _Sock(lambda: b"")
        with mock.patch.object(session.socket, "create_connection", return_value=sock):
            with self.assertRaises(Gx3Error) as ctx:
                session.request({"op": "ping"}, port=5555, token="t")
        self.assertEqual(ctx.exception.code, "HOST_UNAVAILABLE")
        self.assertEqual(ctx.exception.exit_code, EXIT_HOST_UNREACHABLE)
        self.assertTrue(sock.closed)

        sock = _Sock(lambda: b'{"ok": false, "error": {"code": "SESSION_ERROR", '
                             b'"message": "boom"}}\n')
        with mock.patch.object(session.socket, "create_connection", return_value=sock):
            with self.assertRaises(Gx3Error) as ctx:
                session.request({"op": "ping"}, port=5555, token="t")
        self.assertEqual(ctx.exception.code, "SESSION_ERROR")
        self.assertEqual(ctx.exception.exit_code, EXIT_FAILURE,
                         "no wire exit_code: map by code (SESSION_ERROR = 1)")
        self.assertEqual(ctx.exception.message, "boom")
        self.assertFalse(ctx.exception.message.startswith("ERROR"))
        self.assertTrue(sock.closed)
        self.assertIn(b'"op": "ping"', sock.sent)

        # fallback mapping by code when an old daemon omits exit_code
        sock = _Sock(lambda: b'{"ok": false, "error": {"code": "NOT_FOUND", '
                             b'"message": "gone"}}\n')
        with mock.patch.object(session.socket, "create_connection", return_value=sock):
            with self.assertRaises(Gx3Error) as ctx:
                session.request({"op": "ping"}, port=5555, token="t")
        self.assertEqual(ctx.exception.code, "NOT_FOUND")
        self.assertEqual(ctx.exception.exit_code, EXIT_REFUSED)
        sock = _Sock(lambda: b'{"ok": false, "error": {"code": "SOMETHING_ODD", '
                             b'"message": "odd"}}\n')
        with mock.patch.object(session.socket, "create_connection", return_value=sock):
            with self.assertRaises(Gx3Error) as ctx:
                session.request({"op": "ping"}, port=5555, token="t")
        self.assertEqual(ctx.exception.code, "SOMETHING_ODD")
        self.assertEqual(ctx.exception.exit_code, EXIT_FAILURE,
                         "unknown code falls back to EXIT_FAILURE, not EXIT_REFUSED")
        # a wire exit_code wins over the code mapping
        sock = _Sock(lambda: b'{"ok": false, "error": {"code": "NOT_FOUND", '
                             b'"message": "gone", "exit_code": 3}}\n')
        with mock.patch.object(session.socket, "create_connection", return_value=sock):
            with self.assertRaises(Gx3Error) as ctx:
                session.request({"op": "ping"}, port=5555, token="t")
        self.assertEqual(ctx.exception.code, "NOT_FOUND")
        self.assertEqual(ctx.exception.exit_code, 3,
                         "the daemon's envelope exit_code is used when present")


# ---------------------------------------------------------------------------
# G31(b): CLI with / without daemon
# ---------------------------------------------------------------------------
class CliDaemonModesTest(Base):
    def test_daemon_interface_is_the_session_subcommand_not_a_global_switch(self):
        """This build has no ``--session``/``--auto`` flag on direct commands
        (docs/COMMANDS.md): the daemon interface is the ``session`` subcommand
        (list/status/start/stop/open/close) and ``mcp``, while every other
        command runs directly.  Direct-command namespaces carry no session
        option, so the with/without-daemon behaviour below is the documented
        one."""
        names = command_names()
        self.assertIn("session", names)
        self.assertIn("mcp", names)
        parser = build_parser()
        parsed = parser.parse_args(["verify", "p.gx3", "o.gx3"])
        self.assertFalse(hasattr(parsed, "session"))
        self.assertFalse(hasattr(parsed, "auto"))
        help_text = parser.format_help()
        self.assertNotIn("--session", help_text)
        self.assertNotIn("--auto", help_text)
        with open(os.path.join(ROOT, "docs", "COMMANDS.md"), encoding="utf-8") as fh:
            docs = fh.read()
        self.assertIn("- `session` \u2014 session daemon client", docs)
        self.assertIn("- `mcp` \u2014 run the stateless MCP stdio server", docs)

    def test_direct_cli_works_without_daemon_and_never_contacts_one(self):
        """A direct command (``verify``) needs no daemon: it never calls
        session.request, never creates daemon.json, and still succeeds."""
        self.assertIsNone(session.read_daemon())
        self.assertFalse(os.path.isfile(session.daemon_path()))
        fake = FakeHost(self.text, self.path)
        other = os.path.join(self.dir, "other.gx3")
        with mock.patch.object(session, "request", side_effect=AssertionError(
                "a direct CLI command must not call the session daemon")):
            with self.cli_gx(fake):
                code, env, _out, _err = self.run_cli(["verify", self.path, other])
        self.assertEqual(code, EXIT_OK)
        self.assertTrue(env["ok"])
        self.assertEqual(env["command"], "verify")
        self.assertIsNone(session.read_daemon(),
                          "direct commands must not start a daemon")
        self.assertFalse(os.path.isfile(session.daemon_path()))

    def test_session_command_without_daemon_reports_host_unavailable(self):
        """The ``session`` client command without a daemon is the documented
        HOST_UNAVAILABLE path: exit 255, structured error envelope."""
        self.assertIsNone(session.read_daemon())
        code, env, _out, _err = self.run_cli(["session", "list"])
        self.assertEqual(code, EXIT_HOST_UNREACHABLE)
        self.assertEqual(env["command"], "session")
        self.assert_structured_error(env, "HOST_UNAVAILABLE")

    def test_session_commands_work_against_a_running_daemon(self):
        """With a real in-process daemon: ``session status`` answers ping,
        ``session start`` is idempotent (already_running), ``session list``
        lists zero sessions."""
        with _Daemon() as daemon:
            code, env, _out, _err = self.run_cli(["session", "status"])
            self.assertEqual(code, EXIT_OK)
            self.assertTrue(env["ok"])
            self.assertEqual(env["command"], "session")
            self.assertTrue(env["data"]["ping"]["pong"])
            self.assertEqual(env["data"]["daemon"]["port"], daemon.port)
            code, env, _out, _err = self.run_cli(["session", "start"])
            self.assertEqual(code, EXIT_OK)
            self.assertIs(env["data"]["already_running"], True)
            self.assertIs(env["data"]["started"], False)
            code, env, _out, _err = self.run_cli(["session", "list"])
            self.assertEqual(code, EXIT_OK)
            self.assertEqual(env["data"]["sessions"], [])
            self.assertEqual(daemon.sessions, {})

    def test_session_open_list_close_with_daemon_and_fake_gx(self):
        """With a daemon + injected fake GX: ``session open`` registers a
        session and holds the lock, ``session list`` shows it, ``session
        close --extra`` closes the project and releases the lock, and
        ``session stop`` stops the daemon and removes daemon.json."""
        closed = []

        class _Project:
            def __init__(self, path, readonly):
                self.path = path
                self.readonly = readonly

            def close(self):
                closed.append(self.path)

        class _Gx:
            def __init__(self):
                self.opened = None

            def open(self, path, readonly=False):
                self.opened = (path, readonly)
                return _Project(path, readonly)

        gx = _Gx()
        with _Daemon(gx=gx) as daemon:
            code, env, _out, _err = self.run_cli(
                ["session", "open", "--project", self.path])
            self.assertEqual(code, EXIT_OK, env)
            self.assertTrue(env["ok"])
            sid = env["data"]["session_id"]
            self.assertTrue(sid.startswith("s-"))
            self.assertEqual(gx.opened, (self.path, False))
            lock = session._lock_path(self.path)
            self.assertTrue(os.path.isfile(lock))
            self.assertEqual(daemon.sessions[sid]["state"], "open")
            code, env, _out, _err = self.run_cli(["session", "list"])
            self.assertEqual(code, EXIT_OK)
            self.assertEqual([s["session_id"] for s in env["data"]["sessions"]],
                             [sid])
            code, env, _out, _err = self.run_cli(
                ["session", "close", "--extra", sid])
            self.assertEqual(code, EXIT_OK, env)
            self.assertEqual(env["data"]["closed"], [sid])
            self.assertFalse(os.path.exists(lock))
            self.assertEqual(closed, [self.path])
            self.assertEqual(daemon.sessions, {})
            code, env, _out, _err = self.run_cli(["session", "stop"])
            self.assertEqual(code, EXIT_OK, env)
            self.assertIs(env["data"]["stopped"], True)
            self.assertIsNone(session.read_daemon())

    def test_direct_command_still_works_while_a_daemon_runs(self):
        """A direct command does not depend on (or disturb) a running daemon:
        verify succeeds via its own fake host and the daemon still answers
        ping with zero sessions."""
        fake = FakeHost(self.text, self.path)
        other = os.path.join(self.dir, "other.gx3")
        with _Daemon() as daemon:
            with self.cli_gx(fake):
                code, env, _out, _err = self.run_cli(["verify", self.path, other])
            self.assertEqual(code, EXIT_OK)
            self.assertTrue(env["ok"])
            ping = session.request({"op": "ping"})
            self.assertTrue(ping["pong"])
            self.assertEqual(ping["sessions"], 0)
            self.assertEqual(daemon.sessions, {})


if __name__ == "__main__":
    unittest.main()
