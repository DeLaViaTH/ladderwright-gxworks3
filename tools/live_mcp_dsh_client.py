"""Live G24: gx3ctl MCP server through DSH's bundled MCP client.

The Python orchestrator starts the real session daemon / hidden host on a
sample copy, then runs ``tools/live_mcp_dsh_client.mjs`` with the DeepSeek
Harness executable as Node (``ELECTRON_RUN_AS_NODE=1``).  The Node script
imports the ``@modelcontextprotocol/client`` SDK bundled inside DSH's
``app.asar`` (the dependency of ``@deepseek-ai/dsh-mcp-client``) and speaks
real MCP stdio to ``python -m gxw3ctl mcp``:

* initialize + tools/list (24 tools);
* ping, sessions_list, project_info, read_ladder;
* save without token -> forced preview (token + run_id);
* save with token + run_dir + dry_run -> verify-only (token unburned);
* save with token + run_dir -> committed, cold reopen equal;
* project_info after save -> session still usable;
* replay the applied token -> isError TOKEN_REPLAYED.

The copy is mutated by the save; the source sample is untouched.  Run via
``gx3ctl.ps1`` with ``GX3CTL_ENTRY=tools\\live_mcp_dsh_client.py``.  Optional
``GX3_DSH_ELECTRON`` / ``GX3_DSH_ASAR`` override the local DSH install.
Results: ``tests/work/live_mcp_dsh_client/<stamp>/results.json``; exit 0 only
when every gating check passes.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import host as host_mod, receipts, session, state  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402

SCRIPT_NAME = "live_mcp_dsh_client.py"
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_mcp_dsh_client", RUN)
RESULTS = os.path.join(WORK, "results.json")
NODE_SCRIPT = os.path.join(ROOT, "tools", "live_mcp_dsh_client.mjs")
SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
DEFAULT_ELECTRON = r"D:\Program\DeepSeek Harness\DeepSeek Harness.exe"
DEFAULT_ASAR = r"D:\Program\DeepSeek Harness\resources\app.asar"


def sha(path):
    return state.sha256_file(path) if os.path.isfile(path) else None


def pid_alive(pid):
    return bool(pid and host_mod._pid_alive(pid))


def redact(value):
    """Never copy a live preview token into results/docs."""
    if isinstance(value, dict):
        return {k: ("<preview token>" if k == "token" and isinstance(v, str)
                    else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(), "script": SCRIPT_NAME,
               "engine": "GX Works3 1.130.0.1 / FX5U via DSH-bundled MCP client",
               "source": SAMPLE, "source_sha_before": sha(SAMPLE),
               "steps": {}, "checks": {}}
    state.write_json(RESULTS, results)
    if not os.path.isfile(SAMPLE):
        results["blocked"] = "sample missing: %s" % SAMPLE
        state.write_json(RESULTS, results)
        print(json.dumps({"results": RESULTS, "blocked": True}))
        return 2
    electron = os.environ.get("GX3_DSH_ELECTRON") or DEFAULT_ELECTRON
    asar = os.environ.get("GX3_DSH_ASAR") or DEFAULT_ASAR
    if not os.path.isfile(electron) or not os.path.exists(asar):
        results["blocked"] = "DSH electron/asar not found: %s / %s" % (electron, asar)
        state.write_json(RESULTS, results)
        print(json.dumps({"results": RESULTS, "blocked": True}))
        return 2
    # Make the daemon and the MCP server child use the same state directory.
    os.environ["GX3_STATE_DIR"] = state.state_dir()
    copy = os.path.join(WORK, "project.gx3")
    shutil.copy2(SAMPLE, copy)
    node_out = os.path.join(WORK, "node_result.json")
    results["copy"] = copy
    results["copy_sha_before"] = sha(copy)
    steps = results["steps"]
    checks = results["checks"]
    sid = host_pid = None
    gx_pids = []
    try:
        if session.read_daemon():
            steps["pre_stop"] = session.stop_daemon()
        started = session.start_daemon(idle_timeout=300)
        steps["start"] = {k: started.get(k) for k in
                          ("started", "pid", "port", "recovered")}
        opened = session.request({"op": "open", "path": copy, "readonly": False})
        sid = opened["session_id"]
        host_pid = opened.get("host_pid")
        deadline = time.time() + 10
        while time.time() < deadline:
            gx_pids = [int(p) for p, _n in host_mod._child_pids(host_pid)]
            if gx_pids:
                break
            time.sleep(0.1)
        steps["open"] = {"session_id": sid, "host_pid": host_pid,
                         "gx_children": gx_pids, "mode": opened.get("mode")}

        env = dict(os.environ)
        env["ELECTRON_RUN_AS_NODE"] = "1"
        env["GX3_MCP_PYTHON"] = sys.executable
        env["GX3_MCP_CWD"] = ROOT
        env["GX3_MCP_SESSION_ID"] = sid
        env["GX3_MCP_OUT"] = node_out
        env["GX3_STATE_DIR"] = state.state_dir()
        env["GX3_DSH_ASAR"] = asar
        env.pop("GX3CTL_ENTRY", None)
        t0 = time.time()
        proc = subprocess.run(
            [electron, NODE_SCRIPT], cwd=ROOT, env=env, capture_output=True,
            text=True, timeout=240, encoding="utf-8", errors="replace")
        elapsed = round(time.time() - t0, 2)
        steps["node"] = {
            "exit_code": proc.returncode, "elapsed_s": elapsed,
            "stdout": (proc.stdout or "")[-1000:],
            "stderr": (proc.stderr or "")[-2000:],
            "out": node_out, "out_exists": os.path.isfile(node_out),
        }
        node = state.read_json(node_out) if os.path.isfile(node_out) else {}
        results["node"] = redact(node)
        calls = node.get("calls") or {}

        def payload(name):
            return (calls.get(name) or {}).get("payload") or {}

        def data(name):
            return payload(name).get("data") or {}

        def is_error(name):
            return bool((calls.get(name) or {}).get("isError"))

        tools = node.get("tools") or []
        steps["mcp"] = {
            "tool_count": node.get("tool_count"),
            "tools": tools,
            "client": node.get("client"),
            "node": node.get("node"),
            "electron": node.get("electron"),
        }
        preview = data("save_preview")
        verify = data("save_verify_only")
        applied = data("save_apply")
        replay = payload("save_replay")
        final_receipt_path = applied.get("receipt")
        final_receipt = None
        final_problems = []
        if final_receipt_path and os.path.isfile(final_receipt_path):
            final_receipt = state.read_json(final_receipt_path)
            final_problems = receipts.validate_receipt(final_receipt)
        # copy the immutable final receipt into the work dir for evidence
        copied_receipt = None
        if final_receipt_path and os.path.isfile(final_receipt_path):
            copied_receipt = os.path.join(WORK, "receipt-final.json")
            shutil.copy2(final_receipt_path, copied_receipt)
        preview_receipt_path = (preview.get("receipt") or "")
        if preview_receipt_path and os.path.isfile(preview_receipt_path):
            shutil.copy2(preview_receipt_path, os.path.join(WORK, "preview_receipt.json"))
        steps["save"] = {
            "preview": {k: preview.get(k) for k in
                        ("outcome", "preview_required", "run_id", "run_dir",
                         "receipt")},
            "preview_token_present": bool(preview.get("token")),
            "verify_only": verify,
            "token_after_verify": node.get("token_after_verify"),
            "apply": {k: applied.get(k) for k in
                      ("outcome", "receipt", "cold_reopen", "diff_summary")},
            "token_after_apply": node.get("token_after_apply"),
            "replay": replay,
            "final_receipt_copied": copied_receipt,
            "final_receipt_outcome": (final_receipt or {}).get("outcome"),
            "final_receipt_problems": final_problems,
            "final_receipt_cold_reopen": (final_receipt or {}).get("cold_reopen"),
        }
        steps["reads"] = {
            "ping": payload("ping"),
            "sessions": payload("sessions_list"),
            "project_info": payload("project_info"),
            "read_ladder_keys": sorted(data("read_ladder")) if isinstance(
                data("read_ladder"), dict) else type(data("read_ladder")).__name__,
            "project_info_after": payload("project_info_after"),
        }
        sessions = (payload("sessions_list") or {}).get("sessions") or []
        info = payload("project_info")
        read_ladder = data("read_ladder")
        rows = (read_ladder.get("value") if isinstance(read_ladder, dict)
                else read_ladder) or []
        checks.update({
            "node_exit0": proc.returncode == 0,
            "node_ok": node.get("ok") is True,
            "dsh_bundled_client": "dsh-mcp-client" in (node.get("client") or ""),
            "tool_count_24": node.get("tool_count") == 24,
            "tools_include_core": {"save", "project_info", "sessions_list",
                                   "ping"} <= set(tools),
            "ping_ok": not is_error("ping") and bool(payload("ping").get("pong")),
            "sessions_list_ok": not is_error("sessions_list")
            and any(r.get("session_id") == sid for r in sessions),
            "project_info_ok": not is_error("project_info")
            and bool(info.get("ok")) and isinstance(info.get("data"), dict)
            and "plc_type" in info.get("data", {}),
            "read_ladder_ok": not is_error("read_ladder")
            and bool(payload("read_ladder").get("ok"))
            and len(rows) > 0,
            "preview_required": bool(preview.get("preview_required"))
            and bool(preview.get("token")) and bool(preview.get("run_id")),
            "verify_only": bool(verify.get("verify_only")) is True
            and verify.get("outcome") == "preview",
            "token_unburned_after_verify": bool(
                node.get("token_after_verify")
                and node["token_after_verify"].get("consumed_at") is None
                and node["token_after_verify"].get("applied_at") is None),
            "save_apply_committed": not is_error("save_apply")
            and applied.get("outcome") == "committed"
            and bool((applied.get("cold_reopen") or {}).get("ok")),
            "token_applied": bool(
                node.get("token_after_apply")
                and node["token_after_apply"].get("applied_at") is not None),
            "receipt_valid": bool(final_receipt is not None
                                  and not final_problems
                                  and final_receipt.get("outcome") == "committed"),
            "project_info_after_ok": not is_error("project_info_after")
            and bool(payload("project_info_after").get("ok")),
            "replay_token_replayed": is_error("save_replay")
            and (replay.get("error") or {}).get("code") == "TOKEN_REPLAYED",
            "copy_changed": sha(copy) != results["copy_sha_before"],
        })
    except Exception as exc:  # noqa: BLE001
        steps["error"] = {"type": type(exc).__name__, "message": str(exc)[:600],
                          "code": getattr(exc, "code", None)}
    finally:
        try:
            steps["close_all"] = session.request({"op": "close", "all": True})
        except Exception as exc:  # noqa: BLE001
            steps["close_error"] = str(exc)[:200]
        try:
            steps["stop"] = session.stop_daemon()
        except Exception as exc:  # noqa: BLE001
            steps["stop_error"] = str(exc)[:200]
        time.sleep(0.5)
        results["daemon_after"] = session.read_daemon()
        try:
            results["locks_after"] = os.listdir(session.locks_dir())
        except Exception:  # noqa: BLE001
            results["locks_after"] = []
        results["host_alive_after"] = pid_alive(host_pid)
        results["gx_alive_after"] = [p for p in gx_pids if pid_alive(p)]
        results["source_sha_after"] = sha(SAMPLE)
        results["copy_sha_after"] = sha(copy)
        checks["source_unchanged"] = results["source_sha_after"] == results["source_sha_before"]
        checks["daemon_stopped"] = results["daemon_after"] is None
        checks["no_locks_left"] = not results["locks_after"]
        checks["host_stopped"] = not results["host_alive_after"]
        checks["gx_stopped"] = not results["gx_alive_after"]
        failed = sorted(k for k, v in checks.items() if v is not True)
        results["verdict"] = {"ok": not failed, "failed": failed,
                              "passed": sorted(k for k, v in checks.items()
                                               if v is True)}
        results["finished"] = state.now_iso()
        state.write_json(RESULTS, results)
        state.write_json(os.path.join(ROOT, "tests", "work",
                                      "live_mcp_dsh_client", "results.json"),
                         results)
    print(json.dumps({"results": RESULTS,
                      "ok": results.get("verdict", {}).get("ok"),
                      "failed": results.get("verdict", {}).get("failed"),
                      "keys": sorted(steps)}, ensure_ascii=False))
    return 0 if results.get("verdict", {}).get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
