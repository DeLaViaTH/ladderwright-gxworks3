"""P0 trust/docs regressions (0.3.1): CLI order, evidence commit binding, docs count guard."""
import glob
import importlib.util
import json
import os
import tempfile
import types
import unittest
from unittest import mock

from gxw3ctl import registry
from gxw3ctl.__main__ import _normalize_argv, build_parser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class RemoteOrderTest(unittest.TestCase):
    def _parse(self, argv):
        return build_parser().parse_args(_normalize_argv(argv))

    def test_sim_before_project_is_normalised(self):
        args = self._parse(["remote", "stop", "--sim", r"C:\work\a.gx3", "--json"])
        self.assertEqual(args.action, "stop")
        self.assertEqual(args.project, r"C:\work\a.gx3")
        self.assertTrue(args.sim)
        self.assertTrue(args.json)

    def test_project_before_sim_unchanged(self):
        args = self._parse(["remote", "run", r"C:\work\a.gx3", "--sim"])
        self.assertEqual(args.action, "run")
        self.assertEqual(args.project, r"C:\work\a.gx3")
        self.assertTrue(args.sim)

    def test_global_flag_before_remote_still_normalised(self):
        args = self._parse(["--json", "remote", "reset", "--sim", "P.gx3"])
        self.assertEqual(args.project, "P.gx3")
        self.assertTrue(args.sim)
        self.assertTrue(args.json)


class EvidenceCommitTest(unittest.TestCase):
    def _write(self, ev):
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        with handle:
            json.dump(ev, handle)
        self.addCleanup(lambda: os.path.exists(handle.name) and os.remove(handle.name))
        return handle.name

    def _evidence(self, **kw):
        ev = {"cap_id": "x", "run_id": "r1", "engine": "1.130.0.1", "cpu": "FX5U",
              "target": "project_file", "date": "2026-12-27",
              "receipt_path": "missing.json", "receipt_sha256": "0" * 64,
              "artifact_sha256": "0" * 64, "level": "L2", "reviewer": "t",
              "outcome": "committed"}
        ev.update(kw)
        return ev

    def test_missing_commit_sha_is_reported(self):
        problems = registry.check_evidence_file("x", self._write(self._evidence()))
        self.assertTrue(any("missing commit_sha" in p for p in problems), problems)

    def test_bad_commit_sha_is_reported(self):
        problems = registry.check_evidence_file(
            "x", self._write(self._evidence(commit_sha="not-a-sha")))
        self.assertTrue(any("not a git SHA" in p for p in problems), problems)

    def test_null_commit_sha_is_allowed_for_pregit_evidence(self):
        problems = registry.check_evidence_file(
            "x", self._write(self._evidence(commit_sha=None)))
        self.assertFalse(any("commit_sha" in p for p in problems), problems)

    def test_repository_evidence_files_are_commit_bound(self):
        files = sorted(glob.glob(os.path.join(ROOT, "registry", "evidence", "*.json")))
        self.assertEqual(len(files), 8)
        for path in files:
            with open(path, encoding="utf-8") as handle:
                ev = json.load(handle)
            self.assertIn("commit_sha", ev, path)
            self.assertRegex(str(ev["commit_sha"]), r"^[0-9a-f]{40}$", path)


def _load_check_docs():
    path = os.path.join(ROOT, "tools", "check_docs.py")
    spec = importlib.util.spec_from_file_location("gxw3_check_docs_p0", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestCountGuardTest(unittest.TestCase):
    def test_marker_matches_discovery(self):
        docs = _load_check_docs()
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "tests"))
            open(os.path.join(tmp, "tests", "__init__.py"), "w", encoding="utf-8").close()
            with open(os.path.join(tmp, "tests", "test_dummy.py"), "w", encoding="utf-8") as handle:
                handle.write("import unittest\n\nclass T(unittest.TestCase):\n"
                             "    def test_a(self):\n        pass\n")
            self.assertIsNone(docs.test_count_problem(tmp, "<!-- test-count: 1 -->"))
            self.assertIn("unittest discovery found 1",
                          docs.test_count_problem(tmp, "<!-- test-count: 2 -->"))
            self.assertIn("missing the <!-- test-count",
                          docs.test_count_problem(tmp, "no marker"))

    def test_shallow_clone_missing_commit_is_unknown_not_false(self):
        missing = types.SimpleNamespace(returncode=1, stdout="", stderr="")
        shallow = types.SimpleNamespace(returncode=0, stdout="true\n", stderr="")
        with mock.patch.object(registry.os.path, "isdir", return_value=True), \
                mock.patch.object(registry.subprocess, "run", side_effect=[missing, shallow]):
            self.assertIsNone(registry._commit_exists("a" * 40))


if __name__ == "__main__":
    unittest.main()
