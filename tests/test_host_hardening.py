"""Offline tests for the P0b host hardening.

Covers the per-launch hello token of the listening host (against a dummy
loopback server, no GX Works3) and the compile-out of real-PLC-only host
operations in ``host/Gxw3Host.cs``.  The host binary itself is not started
here; ``bin/Gxw3Host.exe`` is rebuilt from the source by ``install.ps1``.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import threading
import unittest

from gxw3ctl.host import Host, HostUnreachable

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_PLC_ONLY_OPS = (
    "online_close", "logon", "set_status_mode", "set_run_status",
    "upload_project", "slmp", "slmp_open", "slmp_close",
)


def _serve(hello_reply, requests):
    """Start a one-client loopback server that records requests."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]

    def reply(req):
        if req.get("op") == "hello":
            return hello_reply
        return {"ok": True, "rc": 0, "hr": 0, "data": {"pid": 1, "pong": True}}

    def serve():
        try:
            conn, _addr = listener.accept()
        except OSError:
            return
        reader = conn.makefile("rb")
        writer = conn.makefile("wb")
        try:
            while True:
                line = reader.readline()
                if not line:
                    break
                req = json.loads(line.decode("utf-8"))
                requests.append(req)
                writer.write(json.dumps(reply(req)).encode("utf-8") + b"\n")
                writer.flush()
        except OSError:
            pass
        finally:
            for obj in (reader, writer, conn):
                try:
                    obj.close()
                except OSError:
                    pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return port, thread, listener


class HostTokenHandshakeTest(unittest.TestCase):
    def setUp(self):
        self._saved = os.environ.pop("GXW3HOST_TOKEN", None)

    def tearDown(self):
        os.environ.pop("GXW3HOST_TOKEN", None)
        if self._saved is not None:
            os.environ["GXW3HOST_TOKEN"] = self._saved

    def test_hello_is_sent_before_the_first_request(self):
        requests = []
        port, thread, listener = _serve(
            {"ok": True, "rc": 0, "hr": 0, "data": {"hello": True}}, requests)
        os.environ["GXW3HOST_TOKEN"] = "tok-123"
        host = Host(port=port)
        try:
            self.assertTrue(host.ping(timeout=2.0).get("pong"))
        finally:
            host.close()
            listener.close()
            thread.join(2.0)
        self.assertEqual(requests[0], {"op": "hello", "token": "tok-123"})
        self.assertEqual(requests[1]["op"], "ping")

    def test_rejected_token_raises_host_unreachable(self):
        requests = []
        port, thread, listener = _serve(
            {"ok": False, "error": "host authentication required"}, requests)
        os.environ["GXW3HOST_TOKEN"] = "wrong-token"
        try:
            with self.assertRaises(HostUnreachable) as ctx:
                Host(port=port)
            self.assertIn("token", str(ctx.exception).lower())
        finally:
            listener.close()
            thread.join(2.0)
        self.assertEqual(requests[0]["op"], "hello")
        self.assertEqual(requests[0]["token"], "wrong-token")

    def test_without_token_env_external_clients_are_unchanged(self):
        requests = []
        port, thread, listener = _serve(
            {"ok": True, "rc": 0, "hr": 0, "data": {"hello": True}}, requests)
        host = Host(port=port)
        try:
            self.assertTrue(host.ping(timeout=2.0).get("pong"))
        finally:
            host.close()
            listener.close()
            thread.join(2.0)
        self.assertEqual(requests[0]["op"], "ping")


class HostSourceHardeningTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "host", "Gxw3Host.cs"), encoding="utf-8") as fh:
            cls.source = fh.read().replace("\r\n", "\n")
        with open(os.path.join(ROOT, "gx3ctl.ps1"), encoding="utf-8") as fh:
            cls.wrapper = fh.read().replace("\r\n", "\n")

    def test_real_plc_only_ops_are_compiled_out_by_default(self):
        for op in REAL_PLC_ONLY_OPS:
            pattern = (
                r'case "%s":\s*\n#if GXW3HOST_ALLOW_REAL_PLC\s*\n\s*return [A-Za-z]+\(req[^)]*\);'
                r'\s*\n#else\s*\n\s*return Json\(Err\("REAL_PLC_DISABLED: " \+ op \+ '
                r'" is compiled out of this host build"\)\);\s*\n#endif' % re.escape(op)
            )
            self.assertRegex(self.source, pattern, op)

    def test_shared_simulator_ops_remain_callable(self):
        self.assertIn('case "online_open": return OnlineOpen(req);', self.source)
        self.assertIn('case "download": return Download(req);', self.source)
        self.assertIn('case "upload": return Upload(req);', self.source)

    def test_listen_requires_a_token_and_hello_handshake(self):
        self.assertIn("--listen requires --token", self.source)
        self.assertIn('--listen PORTFILE --token TOKEN', self.source)
        self.assertIn("host authentication required", self.source)
        self.assertIn('hop == "hello"', self.source)

    def test_reaccept_listen_loop_is_present_for_orphan_reattach(self):
        self.assertIn("--reaccept", self.source)
        self.assertIn("--reaccept requires --listen", self.source)
        self.assertIn("ServeClient", self.source)
        self.assertIn('while (true)', self.source)

    def test_reaccept_tolerates_an_abrupt_client_disconnect(self):
        # a killed daemon can surface as IOException/reset instead of EOF; the
        # orphan host must keep listening instead of exiting (live 20261226T234046)
        self.assertIn("if (!reaccept) throw;", self.source)
        self.assertIn("A client that disconnects abruptly", self.source)

    def test_wrapper_passes_a_per_launch_token_and_hellos_on_shutdown(self):
        self.assertIn("--listen', $portFile, '--token', $token", self.wrapper)
        self.assertIn("$env:GXW3HOST_TOKEN = $token", self.wrapper)
        self.assertIn('{"op":"hello","token":"\' + $token + \'"}', self.wrapper)
        self.assertIn('{"op":"shutdown"}', self.wrapper)


class HostBinaryPinTest(unittest.TestCase):
    """The committed host binary must match the pinned sha256.

    ``registry/host.json`` is what ``doctor``/``commit`` check against; if the
    binary is rebuilt (``install.ps1``) without re-pinning
    (``gxw3ctl doctor --pin-host``) this guard fails.  Runs offline on every
    platform because both files are tracked in the repository.
    """

    def test_committed_host_binary_matches_registry_pin(self):
        with open(os.path.join(ROOT, "registry", "host.json"), encoding="utf-8") as fh:
            pin = json.load(fh)
        self.assertEqual(pin.get("schema"), "gxw3.hostpin/1")
        self.assertEqual(pin.get("protocol"), 1)
        self.assertEqual(pin.get("path"), "bin/Gxw3Host.exe")
        exe = os.path.join(ROOT, *str(pin["path"]).split("/"))
        self.assertTrue(os.path.isfile(exe), "pinned host binary is missing: %s" % exe)
        digest = hashlib.sha256()
        with open(exe, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        self.assertEqual(digest.hexdigest().lower(),
                         str(pin.get("sha256", "")).lower(),
                         "bin/Gxw3Host.exe does not match registry/host.json; "
                         "rebuild/install the host or re-pin with doctor --pin-host")

    def test_install_script_builds_the_pinned_binary_from_the_host_source(self):
        with open(os.path.join(ROOT, "install.ps1"), encoding="utf-8") as fh:
            script = fh.read()
        self.assertIn("$csc", script)
        self.assertIn("/platform:x86", script)
        self.assertIn("host\\Gxw3Host.cs", script)
        self.assertIn("bin\\Gxw3Host.exe", script)


if __name__ == "__main__":
    unittest.main()
