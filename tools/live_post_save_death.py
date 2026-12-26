"""Live post-save host-read failure (U-16/A5, M2).

The save pipeline must not leak a bare ``HostError`` (and must not claim
committed) when the host dies after the GX save succeeded but before the
post-save export/flags read.  This driver makes that failure real on a copy:

1. Open the copy with a real hidden host wrapped by :class:`DeathAfterSaveHost`.
2. Call ``Project.save(run_dir=...)``.  When the wrapper sees the successful
   ``save`` response, it terminates the daemon-owned host process **and** its
   GX child (the hidden GX child can inherit the host connection, so a
   host-only kill may leave the socket open).  The next pipeline call
   (``export_xml``) therefore hits a dead peer.
3. Require ``OUTCOME_UNKNOWN`` exit 1, one save attempt (no auto-retry), a
   valid ``outcome_unknown`` receipt, the host/children gone, the file saved
   (changed) and a fresh host able to reopen it, and the sample untouched.

Run via ``gx3ctl.ps1`` with ``GX3CTL_ENTRY=tools\\live_post_save_death.py``.
Results: ``tests/work/live_post_save_death/<stamp>/results.json``; exit 0 only
when every gating check passes.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import sys
import time
from contextlib import contextmanager
from ctypes import wintypes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import host as host_mod, receipts, state  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402
from gxw3ctl.host import Host  # noqa: E402

SCRIPT_NAME = "live_post_save_death.py"
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_post_save_death", RUN)
RESULTS = os.path.join(WORK, "results.json")
SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
ENGINE = "GX Works3 1.130.0.1 / FX5U (hidden host, ui=2; real GX save)"


def sha(path):
    return state.sha256_file(path) if os.path.isfile(path) else None


def pid_alive(pid):
    if not pid:
        return False
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return False
    try:
        code = wintypes.DWORD(0)
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == 259
    finally:
        kernel32.CloseHandle(handle)


def wait_gone(pids, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not any(pid_alive(p) for p in pids if p):
            return True
        time.sleep(0.2)
    return not any(pid_alive(p) for p in pids if p)


class DeathAfterSaveHost(Host):
    """A real Host whose peer is killed right after a successful save."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ops_seen = []
        self.ops_after_save = []
        self.kill_record = None
        self.killed = False

    def call(self, op, timeout=None, **fields):
        self.ops_seen.append(op)
        if self.killed:
            self.ops_after_save.append(op)
        response = super().call(op, timeout=timeout, **fields)
        if op == "save" and not self.killed:
            self.killed = True
            self.snapshot_children()
            host_pid = self.pid
            child_pids = [int(pid) for pid, _name in self.gx_children]
            host_mod._terminate_pid(host_pid)
            for pid in child_pids:
                host_mod._terminate_pid(pid)
            self.kill_record = {"host": host_pid, "children": child_pids,
                                "at": state.now_iso()}
        return response


@contextmanager
def own_gx(tag):
    host = Host(use_env_port=False, log=os.path.join(WORK, tag + ".log"))
    gx = GxWorks3(host=host)
    try:
        yield gx
    finally:
        try:
            gx.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            host.close()
        except Exception:  # noqa: BLE001
            pass


def err_info(exc):
    return {"code": getattr(exc, "code", None),
            "exit_code": getattr(exc, "exit_code", None),
            "stage": getattr(exc, "stage", None),
            "message": str(exc)[:500],
            "details": getattr(exc, "details", None),
            "receipt": getattr(exc, "receipt", None)}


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
    copy = os.path.join(WORK, "copy.gx3")
    shutil.copy2(SAMPLE, copy)
    results["copy"] = copy
    results["copy_sha_before"] = sha(copy)
    run_dir = os.path.join(WORK, "run_save")
    steps = results["steps"]
    checks = results["checks"]
    host = gx = project = None
    kill_record = None
    try:
        host = DeathAfterSaveHost(use_env_port=False,
                                  log=os.path.join(WORK, "host.log"))
        gx = GxWorks3(host=host)
        project = gx.open(copy, readonly=False)
        host.snapshot_children()
        results["pids"] = {"host": host.pid,
                           "gx_children": [int(p) for p, _n in host.gx_children]}
        error = None
        try:
            save_result = project.save(run_dir=run_dir)
            error = {"unexpected": "save returned", "result": str(save_result)[:400]}
        except Gx3Error as exc:
            error = err_info(exc)
        except Exception as exc:  # noqa: BLE001 - classification bug if reached
            error = {"code": None, "type": type(exc).__name__,
                     "message": str(exc)[:500]}
        kill_record = host.kill_record
        pids = [host.pid] + [int(p) for p, _n in host.gx_children]
        time.sleep(1.0)
        gone = wait_gone(pids, timeout=10.0)
        receipt = None
        receipt_problems = []
        if error.get("receipt") and os.path.isfile(error["receipt"]):
            receipt = state.read_json(error["receipt"])
            receipt_problems = receipts.validate_receipt(receipt)
        save_calls = host.ops_seen.count("save")
        export_calls = host.ops_after_save.count("export_xml")
        steps["save"] = {
            "error": error, "kill": kill_record,
            "ops_seen": host.ops_seen, "ops_after_save": host.ops_after_save,
            "save_calls": save_calls, "export_calls_after_save": export_calls,
            "pids_gone": gone,
            "receipt_path": error.get("receipt"),
            "receipt": None if receipt is None else {
                k: receipt.get(k) for k in ("op", "outcome", "run_id",
                                           "recover_note", "cold_reopen")},
            "receipt_problems": receipt_problems,
            "copy_sha_after": sha(copy),
        }
        checks.update({
            "save_response_seen": bool(kill_record),
            "host_killed_after_save": bool(kill_record and kill_record.get("host")),
            "gx_child_killed_after_save": bool(
                kill_record and kill_record.get("children")),
            "error_outcome_unknown": error.get("code") == "OUTCOME_UNKNOWN",
            "error_exit1": error.get("exit_code") == 1,
            "error_not_bare_host_error": error.get("type") != "HostError",
            "save_calls_once": save_calls == 1,
            "post_save_export_once": export_calls == 1,
            "no_retry_after": not any(
                op in ("save", "import_xml", "rebuild", "build")
                for op in host.ops_after_save),
            "receipt_outcome_unknown": bool(
                receipt and receipt.get("outcome") == "outcome_unknown"),
            "receipt_valid": receipt is not None and not receipt_problems,
            "receipt_run_dir": bool(
                error.get("receipt") and os.path.dirname(
                    os.path.abspath(error["receipt"])) == os.path.abspath(run_dir)),
            "file_changed_by_save": sha(copy) != results["copy_sha_before"],
            "pids_gone": bool(gone),
        })
        # fresh host must reopen the saved file
        with own_gx("reopen") as gx2:
            project2 = gx2.open(copy, readonly=True)
            try:
                pous2 = list(project2.pous() or [])
                flags2 = project2.flags()
            finally:
                project2.close()
        steps["reopen"] = {"pous": pous2, "flags": flags2}
        checks["fresh_reopen_ok"] = "ProgPou" in pous2
    except Exception as exc:  # noqa: BLE001
        steps["error"] = {"type": type(exc).__name__, "message": str(exc)[:500],
                          "code": getattr(exc, "code", None)}
    finally:
        try:
            if project is not None:
                project.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if gx is not None:
                gx.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if host is not None:
                host.close()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.5)
        results["source_sha_after"] = sha(SAMPLE)
        checks["source_unchanged"] = results["source_sha_after"] == results["source_sha_before"]
        checks["daemon_absent"] = session_daemon_absent()
        try:
            results["locks_after"] = os.listdir(
                os.path.join(state.state_dir(), "locks"))
        except Exception:  # noqa: BLE001
            results["locks_after"] = []
        checks["no_locks_left"] = not results["locks_after"]
        failed = sorted(k for k, v in checks.items() if v is not True)
        results["verdict"] = {"ok": not failed, "failed": failed,
                              "passed": sorted(k for k, v in checks.items()
                                               if v is True)}
        results["finished"] = state.now_iso()
        state.write_json(RESULTS, results)
        state.write_json(os.path.join(ROOT, "tests", "work",
                                      "live_post_save_death", "results.json"),
                         results)
    print(json.dumps({"results": RESULTS,
                      "ok": results.get("verdict", {}).get("ok"),
                      "failed": results.get("verdict", {}).get("failed"),
                      "keys": sorted(steps)}, ensure_ascii=False))
    return 0 if results.get("verdict", {}).get("ok") else 1


def session_daemon_absent():
    try:
        from gxw3ctl import session
        return session.read_daemon() is None
    except Exception:  # noqa: BLE001
        return True


if __name__ == "__main__":
    sys.exit(main())
