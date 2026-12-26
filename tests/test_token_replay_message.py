"""TOKEN_REPLAYED wording: the token was already APPLIED (used to the end).

Follow-up to t43 (G32: consumed != applied).  ``TOKEN_REPLAYED`` is returned
only once ``applied_at`` is set, so the catalog message/remediation must say
"already applied" (used to the end) and that a new preview/token is needed --
not "already consumed".  Code, stage and exit code stay unchanged.

Offline only (fake host); no GX Works3 / Gxw3Host is started.
"""
from __future__ import annotations

import json
import os
import shutil
import unittest

try:
    from .helpers import (fixture_text, make_gx, st_pou_payload, temp_project,
                          temp_state, write_payload)
    from .fakes.host import FakeHost
except ImportError:  # discovery with -s tests
    from helpers import (fixture_text, make_gx, st_pou_payload, temp_project,
                         temp_state, write_payload)
    from fakes.host import FakeHost

from gxw3ctl import errors, mcp_server, state
from gxw3ctl.errors import EXIT_REFUSED, Gx3Error, INTERNAL


class TokenReplayedCatalogWordingTest(unittest.TestCase):
    """errors.INTERNAL["TOKEN_REPLAYED"] states APPLIED, not "consumed"."""

    def setUp(self):
        self.entry = INTERNAL["TOKEN_REPLAYED"]
        self.message = self.entry[2]
        self.remediation = self.entry[3]

    def test_code_stage_and_exit_code_unchanged(self):
        # code, stage, exit code are the same contract as before t49
        self.assertEqual(self.entry[0], 2, "TOKEN_REPLAYED exit code must stay 2")
        self.assertEqual(self.entry[0], EXIT_REFUSED)
        self.assertEqual(self.entry[1], "token")
        self.assertEqual(len(self.entry), 4)

    def test_message_and_remediation_state_applied_and_new_token(self):
        self.assertIn("already applied", self.message)
        self.assertIn("used to the end", self.message)
        self.assertNotIn("consumed", self.message.lower(),
                         "TOKEN_REPLAYED no longer means 'consumed' (t43: "
                         "consumed != applied)")
        # a new preview and token are needed; an APPLIED token cannot be reused
        self.assertIn("new preview", self.remediation)
        self.assertIn("token", self.remediation)
        self.assertIn("APPLIED", self.remediation)
        self.assertIn("cannot be reused", self.remediation)
        self.assertNotIn("consumed", self.remediation.lower())

    def test_no_bare_ERROR_prefix_in_the_wording(self):
        for text in (self.message, self.remediation):
            self.assertNotIn("ERROR:", text)


class TokenReplayedErrorTest(unittest.TestCase):
    """Default-constructed and surfaced errors use the new wording."""

    def test_default_error_uses_the_catalog_wording(self):
        entry = INTERNAL["TOKEN_REPLAYED"]
        err = Gx3Error("TOKEN_REPLAYED")
        self.assertEqual(err.code, "TOKEN_REPLAYED")
        self.assertEqual(err.exit_code, EXIT_REFUSED)
        self.assertEqual(err.stage, "token")
        self.assertEqual(err.message, entry[2])
        self.assertEqual(err.remediation, entry[3])
        self.assertIn("already applied", err.message)
        self.assertIn("used to the end", err.message)
        self.assertIn("create a new preview and token", err.remediation)
        self.assertNotIn("consumed", str(err).lower())
        # format(): code prefix + message + remediation
        self.assertEqual(str(err), "TOKEN_REPLAYED: %s — %s"
                         % (entry[2], entry[3]))
        self.assertTrue(str(err).startswith("TOKEN_REPLAYED:"))
        payload = err.to_dict()
        self.assertEqual(payload["code"], "TOKEN_REPLAYED")
        self.assertEqual(payload["stage"], "token")
        self.assertEqual(payload["message"], entry[2])
        self.assertEqual(payload["remediation"], entry[3])

    def test_mcp_error_payload_carries_the_applied_wording(self):
        def _refuse(_payload):
            raise Gx3Error("TOKEN_REPLAYED")

        result = mcp_server.call_tool("save", {"session_id": "s1"},
                                      client=_refuse)
        self.assertTrue(result["isError"])
        payload = json.loads(result["content"][0]["text"])
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "TOKEN_REPLAYED")
        message = payload["error"]["message"]
        self.assertIn("already applied", message)
        self.assertIn("used to the end", message)
        self.assertIn("create a new preview and token", message)
        self.assertNotIn("consumed", message.lower())

    def test_wire_style_error_dict_and_json_round_trip(self):
        # the daemon puts dict(exc.to_dict(), exit_code=...) on the wire
        err = Gx3Error("TOKEN_REPLAYED")
        wire = json.loads(json.dumps(dict(err.to_dict(),
                                          exit_code=err.exit_code)))
        self.assertEqual(wire["code"], "TOKEN_REPLAYED")
        self.assertEqual(wire["exit_code"], EXIT_REFUSED)
        self.assertEqual(wire["stage"], "token")
        self.assertIn("already applied", wire["message"])
        self.assertNotIn("consumed", wire["message"].lower())
        self.assertIn("create a new preview and token", wire["remediation"])


class ReplayAfterAppliedWordingTest(unittest.TestCase):
    """A real token apply that reached APPLIED; replaying it is TOKEN_REPLAYED."""

    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(self._cleanup)
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.text = fixture_text()

    def _cleanup(self):
        shutil.rmtree(self.state_dir, ignore_errors=True)
        os.environ.pop("GX3_ATTACH", None)

    def test_replay_refusal_uses_the_applied_wording_and_keeps_exit_code(self):
        fake = FakeHost(self.text, self.path)
        gx = make_gx(fake)
        project = gx.open(self.path)
        run = os.path.join(self.dir, "run_replay_wording")
        payload = write_payload(self.dir, st_pou_payload())
        prev = project.apply_xml(payload, rebuild=True, save=True,
                                 dry_run=True, run_dir=run)
        token = prev["token"]
        self.assertTrue(token)

        applied = project.apply_xml(payload, rebuild=True, save=True,
                                    run_dir=run, token=token)
        self.assertEqual(applied["outcome"], "committed")
        record = state.read_json(os.path.join(run, "token.json"))
        self.assertIsNotNone(record["applied_at"])

        imports, saves = len(fake.ops("import_xml")), len(fake.ops("save"))
        with self.assertRaises(Gx3Error) as ctx:
            project.apply_xml(payload, rebuild=True, save=True,
                              run_dir=run, token=token)
        exc = ctx.exception
        self.assertEqual(exc.code, "TOKEN_REPLAYED")
        self.assertEqual(exc.exit_code, EXIT_REFUSED)
        self.assertEqual(len(fake.ops("import_xml")), imports,
                         "a replay is refused before the host")
        self.assertEqual(len(fake.ops("save")), saves)
        text = str(exc)
        self.assertIn("TOKEN_REPLAYED", text)
        self.assertNotIn("consumed", text.lower())
        self.assertIn("create a new preview and token", text)
        self.assertIn("APPLIED", text)
        # the refusal record carries the same corrected wording
        self.assertTrue(exc.receipt)
        refusal = state.read_json(exc.receipt)
        self.assertEqual(refusal["outcome"], "rejected")
        note = refusal["recover_note"]
        self.assertIn("TOKEN_REPLAYED", note)
        self.assertNotIn("consumed", note.lower())
        self.assertIn("create a new preview and token", note)


if __name__ == "__main__":
    unittest.main()
