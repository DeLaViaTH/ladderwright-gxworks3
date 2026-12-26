"""Live token retry-until-APPLIED (G32, M1/M2) with a real host death.

1. On a sample copy, preview a real ``apply_xml`` payload (adds FB_Retry) and
   keep the token + payload file.
2. Apply with the token while a real hidden host is killed **during the
   import** (the host and its GX child are terminated after the import request
   starts).  The pipeline must report ``OUTCOME_UNKNOWN`` exit 1, write
   ``outcome_unknown_receipt.json`` (never ``receipt.json``), leave the file
   unchanged, and record ``consumed_at`` with ``applied_at`` null.
3. Retry the SAME token and SAME payload with a fresh host.  The retry must
   commit (APPLIED), write ``receipt.json``, cold-reopen equal, and leave the
   preview artifacts byte-identical.
4. Replay the same token again -> ``TOKEN_REPLAYED`` exit 2, file untouched.

Run via ``gx3ctl.ps1`` with ``GX3CTL_ENTRY=tools\\live_token_retry.py``.
Results: ``tests/work/live_token_retry/<stamp>/results.json``; exit 0 only when
every gating check passes.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import sys
import threading
import time
from contextlib import contextmanager
from ctypes import wintypes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import authoring, host as host_mod, receipts, state  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402
from gxw3ctl.host import Host  # noqa: E402

SCRIPT_NAME = "live_token_retry.py"
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_token_retry", RUN)
RESULTS = os.path.join(WORK, "results.json")
SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
ENGINE = "GX Works3 1.130.0.1 / FX5U (hidden host, ui=2; real GX import)"
LABELS = [
    {"name": "iVal", "data_type": "INT", "class": "VAR_INPUT"},
    {"name": "oVal", "data_type": "INT", "class": "VAR_OUTPUT"},
]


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


class KillDuringImportHost(Host):
    """Kill the real host tree shortly after an import request starts."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ops_seen = []
        self.killed = False
        self.kill_record = None

    def call(self, op, timeout=None, **fields):
        self.ops_seen.append(op)
        if op == "import_xml" and not self.killed:
            self.killed = True
            self.snapshot_children()
            host_pid = self.pid
            child_pids = [int(pid) for pid, _name in self.gx_children]

            def kill_later():
                time.sleep(0.05)
                host_mod._terminate_pid(host_pid)
                for pid in child_pids:
                    host_mod._terminate_pid(pid)

            threading.Thread(target=kill_later, daemon=True,
                             name="kill-during-import").start()
            self.kill_record = {"host": host_pid, "children": child_pids,
                                "state": state.now_iso()}
        return super().call(op, timeout=timeout, **fields)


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
            "receipt": getattr(exc, "receipt", None),
            "type": type(exc).__name__}


def snapshot(run_dir):
    out = {}
    for name in ("preview.json", "preview_receipt.json", "payload.xml",
                 "export_before.xml"):
        path = os.path.join(run_dir, name)
        if os.path.isfile(path):
            with open(path, "rb") as handle:
                out[name] = handle.read()
    return out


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
    run_dir = os.path.join(WORK, "run_apply")
    payload_path = os.path.join(WORK, "payload.xml")
    results["copy"] = copy
    results["copy_sha_before"] = sha(copy)
    results["run_dir"] = run_dir
    results["payload"] = payload_path
    steps = results["steps"]
    checks = results["checks"]
    host = gx = project = None
    try:
        # 1) preview + token on the real project
        with own_gx("preview") as gx0:
            p0 = gx0.open(copy, readonly=False)
            try:
                text = p0.export_xml_text()
                payload = authoring.build_import(text, {"pous": [{
                    "name": "FB_Retry", "pou_type": "function_block",
                    "language": "st", "local_labels": LABELS,
                    "st_text": "oVal := iVal + 1;"}]})
                with open(payload_path, "wb") as handle:
                    handle.write(payload)
                prev = p0.apply_xml(payload_path, dry_run=True, run_dir=run_dir)
                token = prev.get("token")
                before_preview = snapshot(run_dir)
            finally:
                p0.close()
        steps["preview"] = {
            "outcome": prev.get("outcome"), "token_present": bool(token),
            "receipt": prev.get("receipt"),
            "sha_unchanged": sha(copy) == results["copy_sha_before"],
            "preview_files": sorted(before_preview),
        }
        checks.update({
            "preview_ok": prev.get("outcome") == "preview" and bool(token),
            "preview_file_unchanged": sha(copy) == results["copy_sha_before"],
        })

        # 2) token apply with a real host death during import
        kill_record = None
        error = None
        host = KillDuringImportHost(use_env_port=False,
                                    log=os.path.join(WORK, "fault_host.log"))
        gx = GxWorks3(host=host)
        project = gx.open(copy, readonly=False)
        host.snapshot_children()
        pids = [host.pid] + [int(p) for p, _n in host.gx_children]
        try:
            applied_fail = project.apply_xml(payload_path, run_dir=run_dir,
                                             token=token)
            error = {"unexpected": "accepted", "outcome": applied_fail.get("outcome")}
        except Gx3Error as exc:
            error = err_info(exc)
        except Exception as exc:  # noqa: BLE001
            error = {"type": type(exc).__name__, "message": str(exc)[:500]}
        kill_record = host.kill_record
        ops_seen = list(host.ops_seen)
        await_gone = wait_gone(pids, timeout=10.0)
        try:
            project.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            gx.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            host.close()
        except Exception:  # noqa: BLE001
            pass
        project = gx = host = None
        token_after_fail = state.read_json(os.path.join(run_dir, "token.json"))
        fail_receipt_path = os.path.join(run_dir, "outcome_unknown_receipt.json")
        fail_receipt = (state.read_json(fail_receipt_path)
                        if os.path.isfile(fail_receipt_path) else None)
        fail_problems = receipts.validate_receipt(fail_receipt) if fail_receipt else ["missing"]
        steps["failed_attempt"] = {
            "error": error, "kill": kill_record, "pids_gone": await_gone,
            "ops_seen": ops_seen,
            "token": {k: token_after_fail.get(k) for k in
                      ("consumed_at", "applied_at")},
            "receipt_json_exists": os.path.exists(os.path.join(run_dir, "receipt.json")),
            "outcome_unknown_receipt_exists": os.path.isfile(fail_receipt_path),
            "outcome_unknown_receipt": None if fail_receipt is None else {
                k: fail_receipt.get(k) for k in ("op", "outcome", "run_id",
                                                "recover_note")},
            "outcome_unknown_receipt_problems": fail_problems,
            "file_sha": sha(copy),
        }
        checks.update({
            "fail_outcome_unknown": error.get("code") == "OUTCOME_UNKNOWN",
            "fail_exit1": error.get("exit_code") == 1,
            "fail_not_bare_host_error": error.get("type") != "HostError",
            "fail_killed_during_import": bool(
                kill_record and kill_record.get("host")),
            "fail_pids_gone": bool(await_gone),
            "fail_token_consumed": token_after_fail.get("consumed_at") is not None,
            "fail_applied_at_null": token_after_fail.get("applied_at") is None,
            "fail_no_receipt_json": not os.path.exists(
                os.path.join(run_dir, "receipt.json")),
            "fail_side_receipt_valid": bool(
                fail_receipt is not None and not fail_problems
                and fail_receipt.get("outcome") == "outcome_unknown"),
            "fail_file_unchanged": sha(copy) == results["copy_sha_before"],
        })

        # 3) retry the SAME token with a fresh host -> committed / APPLIED
        retry_error = None
        with own_gx("retry") as gx2:
            p2 = gx2.open(copy, readonly=False)
            try:
                applied = p2.apply_xml(payload_path, run_dir=run_dir, token=token)
                after_text = p2.export_xml_text()
            except Gx3Error as exc:
                applied = None
                retry_error = err_info(exc)
            finally:
                p2.close()
        token_after_apply = state.read_json(os.path.join(run_dir, "token.json"))
        after_snapshot = snapshot(run_dir)
        commit_receipt_path = os.path.join(run_dir, "receipt.json")
        commit_receipt = (state.read_json(commit_receipt_path)
                          if os.path.isfile(commit_receipt_path) else None)
        commit_problems = (receipts.validate_receipt(commit_receipt)
                           if commit_receipt else ["missing"])
        steps["retry_apply"] = {
            "error": retry_error,
            "outcome": (applied or {}).get("outcome") if applied else None,
            "receipt": (applied or {}).get("receipt") if applied else None,
            "cold_reopen": (applied or {}).get("cold_reopen") if applied else None,
            "token": {k: token_after_apply.get(k) for k in
                      ("consumed_at", "applied_at")},
            "receipt_exists": bool(commit_receipt),
            "receipt": None if commit_receipt is None else {
                k: commit_receipt.get(k) for k in ("op", "outcome", "run_id",
                                                  "cold_reopen", "after")},
            "receipt_problems": commit_problems,
            "preview_files_unchanged": before_preview == after_snapshot,
            "file_sha": sha(copy),
            "pou_present": "FB_Retry" in after_text if applied else False,
        }
        checks.update({
            "retry_committed": bool(applied and applied.get("outcome") == "committed"),
            "retry_cold_reopen_ok": bool(
                applied and (applied.get("cold_reopen") or {}).get("ok")),
            "retry_token_applied": token_after_apply.get("applied_at") is not None,
            "retry_receipt_valid": bool(
                commit_receipt is not None and not commit_problems
                and commit_receipt.get("outcome") == "committed"),
            "retry_preview_files_unchanged": before_preview == after_snapshot,
            "retry_file_changed": sha(copy) != results["copy_sha_before"],
            "retry_pou_present": bool(applied and "FB_Retry" in after_text),
        })

        # 4) replay after APPLIED -> TOKEN_REPLAYED, file unchanged
        replay_error = None
        sha_before_replay = sha(copy)
        with own_gx("replay") as gx3:
            p3 = gx3.open(copy, readonly=False)
            try:
                try:
                    p3.apply_xml(payload_path, run_dir=run_dir, token=token)
                    replay_error = {"unexpected": "accepted"}
                except Gx3Error as exc:
                    replay_error = err_info(exc)
            finally:
                p3.close()
        steps["replay"] = {"error": replay_error,
                           "file_unchanged": sha(copy) == sha_before_replay}
        checks.update({
            "replay_token_replayed": replay_error.get("code") == "TOKEN_REPLAYED",
            "replay_exit2": replay_error.get("exit_code") == 2,
            "replay_file_unchanged": sha(copy) == sha_before_replay,
        })
    except Exception as exc:  # noqa: BLE001
        steps["error"] = {"type": type(exc).__name__, "message": str(exc)[:500],
                          "code": getattr(exc, "code", None)}
    finally:
        for obj in (project,):
            if obj is not None:
                try:
                    obj.close()
                except Exception:  # noqa: BLE001
                    pass
        for obj in (gx, host):
            if obj is not None:
                try:
                    obj.close()
                except Exception:  # noqa: BLE001
                    pass
        results["source_sha_after"] = sha(SAMPLE)
        checks["source_unchanged"] = results["source_sha_after"] == results["source_sha_before"]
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
                                      "live_token_retry", "results.json"), results)
    print(json.dumps({"results": RESULTS,
                      "ok": results.get("verdict", {}).get("ok"),
                      "failed": results.get("verdict", {}).get("failed"),
                      "keys": sorted(steps)}, ensure_ascii=False))
    return 0 if results.get("verdict", {}).get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
