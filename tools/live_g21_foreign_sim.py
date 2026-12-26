"""Live G21 residual: foreign pre-existing simulator + already-running start.

A. **Foreign simulator.**  A visible GX GUI project A (``ui=0``, our own host,
   writable copy) starts its owned GX Simulator3.  A second host B attaches
   read-only to A's already-open GUI project (the same project the simulator
   belongs to, but not owned by B's invocation) and:
   * ``write_devices`` must refuse ``SIMULATOR_FOREIGN`` before any host
     ``write_devices`` call;
   * ``sim_start`` must refuse before any host ``sim_start`` call (the attach
     guard refuses read-only ``READONLY_PROJECT``; recorded as observed).
   A stays simulating; B must not stop or take over A's simulator.
B. **Already-running host start.**  While A owns the simulator, call the raw
   host ``sim_start`` with A's project id and record the actual GX return
   code; require the catalog mapping ``GX_ALREADY_SIMULATING`` (live 1.130
   returned hr=1 rc=0x1015; 0x1026 is the older catalog alias and both are
   accepted by ``GxWorks3.sim_start``).  The owner-facing second
   ``sim_start`` takes the already path (``already=true`` receipt).
C. A stops its simulator (``sim_stop``), both projects close, no simulator
   window/host/GX process is left; the sample is untouched.

Run via ``gx3ctl.ps1`` with ``GX3CTL_ENTRY=tools\\live_g21_foreign_sim.py``.
Results: ``tests/work/live_g21_foreign_sim/<stamp>/results.json``; exit 0 only
when every gating check passes.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import errors, simui, state  # noqa: E402
from gxw3ctl.api import ALREADY_SIMULATING_CODES, GxWorks3  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402
from gxw3ctl.host import Host  # noqa: E402

SCRIPT_NAME = "live_g21_foreign_sim.py"
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_g21_foreign_sim", RUN)
RESULTS = os.path.join(WORK, "results.json")
SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
ENGINE = "GX Works3 1.130.0.1 / FX5U / GX Simulator3 (visible owner ui=0; hidden attach ui=2)"


def sha(path):
    return state.sha256_file(path) if os.path.isfile(path) else None


class CountingHost(Host):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ops_seen = []

    def call(self, op, timeout=None, **fields):
        self.ops_seen.append(op)
        return super().call(op, timeout=timeout, **fields)


def err_info(exc):
    return {"code": getattr(exc, "code", None),
            "exit_code": getattr(exc, "exit_code", None),
            "stage": getattr(exc, "stage", None),
            "message": str(exc)[:500],
            "details": getattr(exc, "details", None)}


def windows_now():
    try:
        return [simui.describe(hwnd) for hwnd in simui.simulator_windows()]
    except Exception as exc:  # noqa: BLE001
        return [{"error": str(exc)[:200]}]


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(), "script": SCRIPT_NAME, "engine": ENGINE,
               "source": SAMPLE, "source_sha_before": sha(SAMPLE),
               "steps": {}, "checks": {}}
    state.write_json(RESULTS, results)
    if not os.path.isfile(SAMPLE):
        results["blocked"] = "sample missing: %s" % SAMPLE
        state.write_json(RESULTS, results)
        print(json.dumps({"results": RESULTS, "blocked": True}))
        return 2
    copy_a = os.path.join(WORK, "sim_a.gx3")
    shutil.copy2(SAMPLE, copy_a)
    steps = results["steps"]
    checks = results["checks"]
    host_a = host_b = None
    gx_a = gx_b = None
    proj_a = proj_b = None
    try:
        # A: visible GUI project, writable, owns the simulator.
        host_a = Host(use_env_port=False, log=os.path.join(WORK, "host_a.log"))
        gx_a = GxWorks3(host=host_a)
        proj_a = gx_a.open(copy_a, readonly=False, timeout=120, ui=0)
        host_a.snapshot_children()
        steps["a_open"] = {"host_pid": host_a.pid,
                           "gx_children": [int(p) for p, _n in host_a.gx_children],
                           "readonly": bool(proj_a.readonly),
                           "attached": bool(proj_a.attached), "sha": sha(copy_a)}
        started = proj_a.sim_start(wait=60.0,
                                    run_dir=os.path.join(WORK, "run_a_start"))
        steps["a_start"] = {
            "ok": bool(started), "simulating": proj_a.is_simulating(),
            "receipt": getattr(proj_a, "_last_receipt", None),
            "windows": windows_now(),
        }
        checks["a_sim_started"] = bool(started) and bool(proj_a.is_simulating())
        checks["a_sim_windows_seen"] = bool(windows_now())
        # Owner-facing second start takes the already path and must return the
        # receipt of THIS call (regression: _last_receipt used to stay stale).
        second_run = os.path.join(WORK, "run_a_start2")
        second = proj_a.sim_start(wait=5.0, run_dir=second_run)
        second_receipt = getattr(proj_a, "_last_receipt", None)
        second_data = (state.read_json(second_receipt)
                       if second_receipt and os.path.isfile(second_receipt) else {})
        steps["a_second_start"] = {
            "ok": bool(second), "receipt": second_receipt,
            "receipt_in_requested_run": bool(
                second_receipt and os.path.dirname(os.path.abspath(second_receipt))
                == os.path.abspath(second_run)),
            "receipt_already": second_data.get("already_simulating"),
            "step_already": any(s.get("already") for s in
                                (second_data.get("steps") or [])),
        }
        checks["a_second_start_already"] = bool(second) and (
            second_data.get("already_simulating") is True or steps[
                "a_second_start"]["step_already"])
        checks["a_second_receipt_current"] = steps["a_second_start"][
            "receipt_in_requested_run"]

        # B: attach to A's already-open GUI project; the simulator belongs to
        # A's invocation, not B's.
        host_b = CountingHost(use_env_port=False,
                              log=os.path.join(WORK, "host_b.log"))
        gx_b = GxWorks3(host=host_b)
        proj_b = gx_b.attach(copy_a)
        host_b.snapshot_children()
        steps["b_attach"] = {
            "host_pid": host_b.pid,
            "gx_children": [int(p) for p, _n in host_b.gx_children],
            "attached": bool(proj_b.attached),
            "readonly": bool(proj_b.readonly),
            "is_simulating": bool(proj_b.is_simulating()),
        }
        checks["b_attached_readonly"] = bool(proj_b.attached) and bool(proj_b.readonly)
        checks["b_sees_foreign_simulation"] = bool(proj_b.is_simulating())

        before_ops = list(host_b.ops_seen)
        try:
            proj_b.sim_start(wait=5.0, run_dir=os.path.join(WORK, "run_b_start"))
            b_start = {"unexpected": "accepted"}
        except Gx3Error as exc:
            b_start = err_info(exc)
        added_start = host_b.ops_seen[len(before_ops):]
        steps["b_sim_start"] = {
            "error": b_start, "host_ops_added": added_start,
            "sim_start_sent_to_host": "sim_start" in added_start,
        }
        checks.update({
            "b_sim_start_refused": b_start.get("code") in
                ("READONLY_PROJECT", "SIMULATOR_FOREIGN"),
            "b_sim_start_refused_before_host": "sim_start" not in added_start,
        })

        before_ops = list(host_b.ops_seen)
        try:
            proj_b.write_devices(bits={"M10": 1}, words={"D100": 1234},
                                 run_dir=os.path.join(WORK, "run_b_write"))
            b_write = {"unexpected": "accepted"}
        except Gx3Error as exc:
            b_write = err_info(exc)
        added_write = host_b.ops_seen[len(before_ops):]
        steps["b_write"] = {
            "error": b_write, "host_ops_added": added_write,
            "write_devices_sent_to_host": "write_devices" in added_write,
        }
        checks.update({
            "foreign_write_refused": b_write.get("code") == "SIMULATOR_FOREIGN",
            "foreign_write_refused_before_host": "write_devices" not in added_write,
        })
        checks["a_still_simulating"] = bool(proj_a.is_simulating())

        # B. raw host sim_start while already simulating -> real GX rc
        raw = proj_a.host.call("sim_start", id=proj_a.id)
        rc = int(raw.get("rc", 0))
        hr = int(raw.get("hr", 0))
        mapped = errors.error_for_gx("sim_start", rc, hr, raw.get("data"))
        mapped_code = getattr(mapped, "code", None)
        steps["host_already_start"] = {
            "raw": {"ok": raw.get("ok"), "rc": rc, "hr": hr,
                    "rc_hex": "0x%08x" % rc, "data": raw.get("data")},
            "mapped_code": mapped_code,
            "accepted_codes": sorted(ALREADY_SIMULATING_CODES),
            "note": "live 1.130 returns 0x1015; 0x1026 is the older alias",
        }
        checks.update({
            "host_second_start_rc_is_already":
                rc in ALREADY_SIMULATING_CODES,
            "host_second_start_maps_already":
                mapped_code == "GX_ALREADY_SIMULATING",
        })

        # C. stop the owner's simulator and clean up
        stopped = proj_a.sim_stop(run_dir=os.path.join(WORK, "run_a_stop"))
        stop_receipt = getattr(proj_a, "_last_receipt", None)
        steps["a_stop"] = {
            "receipt": stop_receipt,
            "receipt_outcome": (state.read_json(stop_receipt).get("outcome")
                                if stop_receipt and os.path.isfile(stop_receipt)
                                else None),
            "simulating": proj_a.is_simulating(),
            "windows_after": windows_now(),
        }
        checks["a_sim_stopped"] = (
            steps["a_stop"]["receipt_outcome"] == "committed"
            and not proj_a.is_simulating())
        checks["no_simulator_windows_after_stop"] = not windows_now()
    except Exception as exc:  # noqa: BLE001
        steps["error"] = {"type": type(exc).__name__, "message": str(exc)[:500],
                          "code": getattr(exc, "code", None)}
    finally:
        for proj in (proj_b, proj_a):
            if proj is not None:
                try:
                    proj.close()
                except Exception:  # noqa: BLE001
                    pass
        for gx, host in ((gx_b, host_b), (gx_a, host_a)):
            if gx is not None:
                try:
                    gx.close()
                except Exception:  # noqa: BLE001
                    pass
            if host is not None:
                try:
                    host.close()
                except Exception:  # noqa: BLE001
                    pass
        time.sleep(1.0)
        results["windows_after"] = windows_now()
        results["source_sha_after"] = sha(SAMPLE)
        checks["source_unchanged"] = results["source_sha_after"] == results["source_sha_before"]
        checks["no_simulator_windows_left"] = not results["windows_after"]
        failed = sorted(k for k, v in checks.items() if v is not True)
        results["verdict"] = {"ok": not failed, "failed": failed,
                              "passed": sorted(k for k, v in checks.items()
                                               if v is True)}
        results["finished"] = state.now_iso()
        state.write_json(RESULTS, results)
        state.write_json(os.path.join(ROOT, "tests", "work",
                                      "live_g21_foreign_sim", "results.json"),
                         results)
    print(json.dumps({"results": RESULTS,
                      "ok": results.get("verdict", {}).get("ok"),
                      "failed": results.get("verdict", {}).get("failed"),
                      "keys": sorted(steps)}, ensure_ascii=False))
    return 0 if results.get("verdict", {}).get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
