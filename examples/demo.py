"""End-to-end demo of gxw3ctl (run through gx3ctl.ps1 so the host is medium integrity).

    $env:GX3CTL_ENTRY = (Resolve-Path .\examples\demo.py)
    powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 <path-to-a-FX5U.gx3>

The demo copies the project to `examples/work/` first, so the original is never modified.
Pass any FX5U project you own (a vendor sample project is not bundled in this repository).
"""
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from gxw3ctl import GxWorks3  # noqa: E402

if len(sys.argv) > 1:
    sample = os.path.abspath(sys.argv[1])
elif os.environ.get("GX3_SAMPLE"):
    sample = os.path.abspath(os.environ["GX3_SAMPLE"])
else:
    print("usage: set GX3CTL_ENTRY to this file and run gx3ctl.ps1 <path-to-a-FX5U.gx3>",
          file=sys.stderr)
    sys.exit(2)
if not os.path.isfile(sample):
    print("project not found: %s" % sample, file=sys.stderr)
    sys.exit(2)

work = os.path.join(HERE, "work")
os.makedirs(work, exist_ok=True)
copy = os.path.join(work, "demo_copy.gx3")
shutil.copyfile(sample, copy)

with GxWorks3() as gx:
    print("openif version:", gx.info()["openif_version"])
    with gx.open(copy) as project:
        print("plc:", project.plc_type(), "pous:", project.pous())
        xml = os.path.join(work, "demo_export.xml")
        print("export:", project.export_xml(xml), "bytes:", os.path.getsize(xml))
        project.sim_start()
        try:
            time.sleep(2)
            print("online:", project.is_online())
            print("before:", dict(zip(["M0", "X0", "D0", "D100"],
                                      project.read_devices(["M0", "X0", "D0", "D100"]))))
            print("write:", project.write_devices(bits={"M0": 1}, words={"D100": 4321}))
            time.sleep(0.5)
            print("after :", dict(zip(["M0", "X0", "D0", "D100"],
                                      project.read_devices(["M0", "X0", "D0", "D100"]))))
        finally:
            project.sim_stop()
