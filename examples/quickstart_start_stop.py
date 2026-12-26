r"""15-minute quickstart: add a start/stop self-hold ST program and drive the simulator.

Run through the wrapper so the host is launched at medium integrity (see docs/QUICKSTART.md):

    $env:GX3CTL_ENTRY = (Resolve-Path .\examples\quickstart_start_stop.py)
    powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 <seed-project.gx3>

The seed project is copied to ``work\quickstart_copy.gx3`` first; the original is never
opened by this script.  The timer line (T1 / TON) is a paper example for the pending
behaviour benchmark and is not live-verified in this release; the self-hold logic and
the simulator readback use verified primitives (see README / docs/QUICKSTART.md).
"""
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import GxWorks3  # noqa: E402

ST = """M100 := (X0 OR M100) AND NOT X1;
Y0 := M100;
T1(IN := M100, PT := T#2s);
Y1 := T1.Q;
"""


def main():
    if len(sys.argv) < 2:
        print("usage: .\\gx3ctl.ps1 <seed-project.gx3>", file=sys.stderr)
        return 2
    seed = os.path.abspath(sys.argv[1])
    if not os.path.isfile(seed):
        print("project not found: %s" % seed, file=sys.stderr)
        return 2
    work = os.path.join(os.path.dirname(os.path.abspath(__file__)), "work")
    os.makedirs(work, exist_ok=True)
    copy_path = os.path.join(work, "quickstart_copy.gx3")
    shutil.copyfile(seed, copy_path)

    with GxWorks3() as gx:
        with gx.open(copy_path) as project:
            result = project.add_st_pou(
                "ProgStartStop", ST, pou_type="program",
                local_labels=[{"class": "VAR", "name": "T1", "data_type": "TON"}],
                run_dir=os.path.join(work, "run_add_st"))
            print("add_st_pou:", result.get("outcome"), result.get("receipt"))
            if result.get("outcome") != "committed":
                return 1

            project.sim_start()
            try:
                project.plc_run()
                time.sleep(0.5)
                project.write_devices(bits={"X0": 1})
                time.sleep(0.5)
                project.write_devices(bits={"X0": 0})
                time.sleep(0.5)
                started = dict(zip(["M100", "Y0"], project.read_devices(["M100", "Y0"])))
                print("after start (expect M100=1 Y0=1):", started)
                time.sleep(2.5)
                timed = dict(zip(["M100", "Y0", "Y1"],
                                 project.read_devices(["M100", "Y0", "Y1"])))
                print("after 2.5 s (expect Y1=1):", timed)
                project.write_devices(bits={"X1": 1})
                time.sleep(0.5)
                stopped = dict(zip(["M100", "Y0"], project.read_devices(["M100", "Y0"])))
                print("after stop (expect M100=0 Y0=0):", stopped)
            finally:
                try:
                    project.plc_stop()
                finally:
                    project.sim_stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
