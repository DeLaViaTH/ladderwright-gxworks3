"""Platform guards for a non-Windows (Linux) offline run.

The project itself only supports Windows x64, but a Linux checkout/CI run of
the offline suite must not *error on import*: ``gxw3ctl.simui`` is imported by
``api``/``__main__``/``doctor`` (and ``tests/helpers.py``), so its Win32 API
surface is loaded lazily.  This test emulates a non-Windows ``ctypes`` in a
fresh interpreter (no ``WinDLL``/``WINFUNCTYPE``, no ``ctypes.wintypes``) and
checks that the package still imports and the default backend refuses with a
structured error instead of an AttributeError.
"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_SCRIPT = r"""
import ctypes
import sys

# Emulate a non-Windows ctypes surface without touching os.name (which would
# break stdlib imports on Windows).  simui must import without its Win32 init
# and refuse the default backend with a structured error.
for name in ("WinDLL", "WINFUNCTYPE"):
    if hasattr(ctypes, name):
        delattr(ctypes, name)
sys.path.insert(0, sys.argv[1])

import gxw3ctl.api  # noqa: F401 - imports gxw3ctl.simui
import gxw3ctl.doctor  # noqa: F401
import gxw3ctl.__main__  # noqa: F401
from gxw3ctl import simui

assert simui.get_backend().name == "win32"
try:
    simui.click("STOP", timeout=0.1)
except simui.SimulatorWindowError as exc:
    assert exc.code == "GUI_TARGET_MISMATCH", exc.code
else:
    raise SystemExit("expected SimulatorWindowError without Win32")
print("OK")
"""


class NonWindowsImportTest(unittest.TestCase):
    def test_package_imports_without_win32_ctypes(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = ROOT + (os.pathsep + env["PYTHONPATH"]
                                    if env.get("PYTHONPATH") else "")
        proc = subprocess.run([sys.executable, "-c", _SCRIPT, ROOT],
                              cwd=ROOT, env=env, capture_output=True,
                              text=True, timeout=120)
        self.assertEqual(proc.returncode, 0,
                         "non-Windows import failed:\n%s\n%s"
                         % (proc.stdout, proc.stderr))
        self.assertIn("OK", proc.stdout)

    def test_windows_only_test_classes_carry_a_skip_guard(self):
        """Doctor tests need the Windows COM/host probes; they are the classes
        that must be skipped (not failed) on a non-Windows host."""
        with open(os.path.join(ROOT, "tests", "test_doctor.py"), encoding="utf-8") as fh:
            source = fh.read()
        self.assertIn('@unittest.skipUnless(os.name == "nt"', source)
        self.assertGreaterEqual(source.count('@unittest.skipUnless(os.name == "nt"'), 2)


if __name__ == "__main__":
    unittest.main()
