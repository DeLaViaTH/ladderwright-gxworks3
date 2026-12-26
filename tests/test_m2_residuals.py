"""Offline tests for the M2 residual fixes and the capability-sweep contract.

* ``Project.verify`` default report path (live 1.130 requires a non-empty
  report path; the API now uses a temporary file when report_dir is empty).
* error catalog entries for the MELSOFT application-error codes hit by the
  live capability sweep (0x1901 export-after-rename, 0x1902 delete-object).
* the live capability sweep declares exactly the registry's capability ids
  (every registry capability maps to a live scenario).
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import unittest

try:
    from .helpers import fixture_text, make_gx, temp_project, temp_state
    from .fakes.host import FakeHost
except ImportError:  # discovery with -s tests
    from helpers import fixture_text, make_gx, temp_project, temp_state
    from fakes.host import FakeHost

from gxw3ctl import registry
from gxw3ctl.errors import error_for_gx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class VerifyReportPathTest(unittest.TestCase):
    def setUp(self):
        self.state_dir = temp_state()
        self.addCleanup(lambda: shutil.rmtree(self.state_dir, ignore_errors=True))
        self.path, self.dir = temp_project()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))

    def test_default_verify_sends_a_non_empty_report_path(self):
        fake = FakeHost(fixture_text(), self.path)
        gx = make_gx(fake)
        project = gx.open(self.path, readonly=True)
        try:
            other = os.path.join(self.dir, "other.gx3")
            with open(other, "wb") as handle:
                handle.write(b"x")
            project.verify(other)
            calls = fake.ops("verify")
            self.assertEqual(len(calls), 1)
            self.assertTrue(calls[0].get("report_dir"),
                            "GX 1.130 returns 0x1001 for an empty verify report path")
            self.assertFalse(os.path.exists(calls[0]["report_dir"]),
                             "the temporary report file is removed after the call")
            project.verify(other, report_dir="reports/keep.txt")
            self.assertEqual(fake.ops("verify")[-1]["report_dir"],
                             "reports/keep.txt",
                             "an explicit report path is passed through unchanged")
        finally:
            project.close()


class AppErrorCatalogTest(unittest.TestCase):
    def test_melsoft_application_error_codes_are_mapped(self):
        delete = error_for_gx("delete_object", 0x1902)
        self.assertEqual(delete.code, "GX_APP_ERROR")
        self.assertIn("DeleteProjectViewObject", delete.message)
        self.assertIn("restart", (delete.remediation or "").lower())
        renamed = error_for_gx("rename_object", 0x1901)
        self.assertEqual(renamed.code, "GX_APP_ERROR")
        export = error_for_gx("export_xml", 0x1901)
        self.assertEqual(export.code, "GX_EXPORT_WARNING")
        self.assertIn("0x1901", export.message)
        self.assertIn("restart", (export.remediation or "").lower())


class CapabilitySweepContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = os.path.join(ROOT, "tools", "live_capability_sweep.py")
        spec = importlib.util.spec_from_file_location("live_capability_sweep", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls.module = module

    def test_scenarios_declare_every_registry_capability(self):
        declared = set()
        for name, (caps, fn) in self.module.SCENARIOS.items():
            self.assertTrue(caps, name)
            self.assertTrue(callable(fn), name)
            self.assertFalse(declared & set(caps) - set(self.module.MULTI_CAP_SCENARIOS),
                             "capability declared by two scenarios unexpectedly: %s" % name)
            declared |= set(caps)
        expected = {c["id"] for c in
                    json.load(open(os.path.join(ROOT, "registry", "capabilities.json"),
                                  encoding="utf-8"))["capabilities"]}
        self.assertEqual(sorted(expected - declared), [],
                         "every registry capability must have a live scenario")
        self.assertEqual(sorted(declared - expected), [],
                         "scenario declares a capability not in the registry")

    def test_known_unsupported_caps_are_real_registry_capabilities(self):
        expected = {c["id"] for c in registry.list_capabilities()}
        self.assertTrue(self.module.KNOWN_UNSUPPORTED <= expected)
        self.assertIn("object.rename", self.module.KNOWN_UNSUPPORTED)
        self.assertIn("object.delete", self.module.KNOWN_UNSUPPORTED)


if __name__ == "__main__":
    unittest.main()
