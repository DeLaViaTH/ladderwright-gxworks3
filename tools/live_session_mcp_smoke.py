"""Live session daemon + MCP stdio smoke (U-16/U-17, M2).

Starts `gx3ctl.session --serve` (spawned by start_daemon), opens a copy,
makes N=5 calls through one host, then drives an MCP stdio child
(`python -m gxw3ctl mcp`) over the running daemon: initialize, tools/list,
sessions_list, project_info, read_ladder, a missing-session_id refusal, an
unknown-tool refusal, and a mutating tool (`save`).  Everything on a copy under
tests/work/live_session/<stamp>/; the daemon and its host are stopped at the end.

Re-open semantics (U-16 / t24): a second write-mode `open` of the same project
WITHOUT a session id is refused with PROJECT_LOCKED (one writer per project per
daemon); re-attaching carries the existing session id.  The script records both
halves (`open_again_refused`, `open_again_same_id`) so the evidence still proves
one session and one host for the whole MCP smoke run.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gxw3ctl import session, state  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402

RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_session", RUN)
RESULTS = os.path.join(WORK, "results.json")
SOURCE = os.path.join(ROOT, "tests", "work", "live_e2", "20261226T153824",
                      "two_stage_prm.gx3")


def exc_info(exc):
    return {"code": getattr(exc, "code", None),
            "exit_code": getattr(exc, "exit_code", None),
            "message": str(exc)[:400],
            "receipt": getattr(exc, "receipt", None)}


def second_write_open(request_fn, path, session_id):
    """Second write open of the same project (t24 semantics).

    Two halves, both recorded so the evidence keeps its meaning (one session /
    one host for the MCP smoke):

    1. a write-mode ``open`` WITHOUT ``session_id`` must be refused with
       ``PROJECT_LOCKED`` naming the live holder session in
       ``details.holder.session_id`` (and offering a remediation);
    2. a write-mode ``open`` carrying the existing ``session_id`` must return
       that same session (idempotent re-attach, no new host, no lock churn).
    """
    out = {"refused_without_session_id": False, "refusal": None,
           "remediation": None, "same_id": False, "host_pid": None}
    try:
        request_fn({"op": "open", "path": path, "readonly": False})
    except Gx3Error as exc:
        details = getattr(exc, "details", None) or {}
        holder = details.get("holder") or {}
        out["refusal"] = {"code": getattr(exc, "code", None),
                          "exit_code": getattr(exc, "exit_code", None),
                          "holder_session_id": holder.get("session_id")}
        out["refused_without_session_id"] = (
            getattr(exc, "code", None) == "PROJECT_LOCKED"
            and holder.get("session_id") == session_id)
        out["remediation"] = bool(details.get("remediation"))
    again = request_fn({"op": "open", "path": path, "readonly": False,
                        "session_id": session_id})
    out["same_id"] = again.get("session_id") == session_id
    out["host_pid"] = again.get("host_pid")
    return out


def rpc(proc, request):
    proc.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
    proc.stdin.flush()
    line = proc.stdout.readline()
    if not line.strip():
        return {"error": {"code": "NO_RESPONSE"}}
    return json.loads(line)


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(),
               "engine": "GX Works3 1.130.0.1 / FX5U",
               "source": SOURCE, "steps": {}}
    state.write_json(RESULTS, results)
    if not os.path.isfile(SOURCE):
        results["blocked"] = "source missing: %s" % SOURCE
        state.write_json(RESULTS, results)
        print(json.dumps({"results": RESULTS, "blocked": True}))
        return
    # The daemon must own its host; never reuse this script's wrapper host port.
    os.environ.pop("GXW3HOST_PORT", None)
    os.environ.pop("GXW3HOST_TOKEN", None)
    copy = os.path.join(WORK, "project.gx3")
    shutil.copy2(SOURCE, copy)
    results["copy_sha_before"] = state.sha256_file(copy)
    results["daemon_before"] = session.read_daemon()
    if results["daemon_before"]:
        results["pre_stop"] = session.stop_daemon()
    steps = results["steps"]
    steps["start"] = {k: v for k, v in session.start_daemon(idle_timeout=240).items()
                      if k in ("started", "already_running", "pid", "port", "log")}
    steps["ping"] = session.request({"op": "ping"})
    try:
        opened = session.request({"op": "open", "path": copy, "readonly": False})
        sid = opened["session_id"]
        steps["open"] = {k: opened.get(k) for k in (
            "session_id", "project_path", "sha256", "mode", "owner", "host_pid",
            "target", "state", "readonly", "started_at")}
        calls = []
        steps["calls"] = calls
        for method in ("info", "flags", "pous", "info", "read_ladder"):
            kwargs = {"pou": "ProgPou"} if method == "read_ladder" else {}
            try:
                data = session.request({"op": "call", "session_id": sid,
                                        "method": method, "kwargs": kwargs})
                calls.append({"method": method, "ok": True,
                              "type": type(data).__name__,
                              "keys": sorted(data) if isinstance(data, dict) else None,
                              "rows": len(data) if isinstance(data, list) else None})
            except Exception as exc:  # noqa: BLE001
                calls.append({"method": method, "ok": False,
                              "code": getattr(exc, "code", type(exc).__name__),
                              "message": str(exc)[:300]})
            state.write_json(RESULTS, results)
        ping_after = session.request({"op": "ping"})
        steps["ping_after_calls"] = ping_after
        lst = session.request({"op": "list"})
        steps["list"] = {"sessions": len(lst.get("sessions") or []),
                         "host_pid": lst.get("host_pid")}
        steps["host_pid_stable"] = (
            steps["open"]["owner"]["host_pid"] == ping_after.get("host_pid")
            == lst.get("host_pid") is not None)
        again = second_write_open(session.request, copy, sid)
        steps["open_again"] = again
        steps["open_again_refused"] = again["refused_without_session_id"]
        steps["open_again_same_id"] = again["same_id"]
        steps["open_again_host_pid_stable"] = (
            again["host_pid"] == ping_after.get("host_pid")
            == steps["open"]["owner"]["host_pid"])
        # cross-target refusals: a session id is bound to this project copy
        target_checks = {}
        steps["target_checks"] = target_checks
        for label, target, kwargs in (
            ("real", "real", {}),
            ("simulator_mode", {"mode": "simulator"}, {}),
            ("other_path", {"path": copy + ".other"}, {}),
            ("allow_real_plc", None, {"allow_real_plc": True}),
        ):
            payload = {"op": "call", "session_id": sid, "method": "info",
                       "kwargs": kwargs}
            if target is not None:
                payload["target"] = target
            try:
                session.request(payload)
                target_checks[label] = {"refused": False}
            except Gx3Error as exc:
                target_checks[label] = {"refused": True, "code": exc.code,
                                        "exit_code": exc.exit_code}
        try:
            matched = session.request({
                "op": "call", "session_id": sid, "method": "info",
                "target": {"path": copy, "mode": "project"}})
            target_checks["matching_target_ok"] = bool(matched)
        except Gx3Error as exc:
            target_checks["matching_target_ok"] = {"code": exc.code}

        # --- MCP stdio child over the running daemon -------------------------
        env = dict(os.environ)
        env["PYTHONPATH"] = ROOT + (os.pathsep + env["PYTHONPATH"]
                                    if env.get("PYTHONPATH") else "")
        env["PYTHONUTF8"] = "1"
        proc = subprocess.Popen([sys.executable, "-m", "gxw3ctl", "mcp"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, cwd=ROOT, env=env,
                                text=True, encoding="utf-8")
        mcp = {}
        steps["mcp"] = mcp
        try:
            init = rpc(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                              "params": {}})
            mcp["initialize"] = {"serverInfo": (init.get("result") or {}).get("serverInfo"),
                                 "protocolVersion": (init.get("result") or {}).get("protocolVersion")}
            tlist = rpc(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            tools = (tlist.get("result") or {}).get("tools") or []
            mcp["tools_count"] = len(tools)
            mcp["tools"] = [t.get("name") for t in tools]
            mcp["real_plc_tools_present"] = [n for n in mcp["tools"]
                                             if "real" in (n or "") or "upload" in (n or "")]
            token = None
            run_id = None
            for rid, name, arguments in (
                (3, "sessions_list", {}),
                (4, "project_info", {"session_id": sid}),
                (5, "read_ladder", {"session_id": sid, "pou": "ProgPou"}),
                (6, "project_info", {}),
                (7, "no_such_tool", {}),
                (8, "save", {"session_id": sid}),
            ):
                resp = rpc(proc, {"jsonrpc": "2.0", "id": rid, "method": "tools/call",
                                  "params": {"name": name, "arguments": arguments}})
                res = resp.get("result") or {}
                data = res.get("structuredContent")
                item = {"name": name, "isError": res.get("isError")}
                if isinstance(data, dict):
                    item["ok"] = data.get("ok")
                    if data.get("error"):
                        item["error"] = data.get("error")
                    if isinstance(data.get("data"), dict):
                        item["data_keys"] = sorted(data["data"])[:12]
                        if "outcome" in data["data"]:
                            item["outcome"] = data["data"]["outcome"]
                        if "receipt" in data["data"]:
                            item["receipt"] = data["data"]["receipt"]
                        if data["data"].get("preview_required"):
                            item["preview_required"] = True
                            token = data["data"].get("token")
                            run_id = data["data"].get("run_id")
                    elif isinstance(data.get("value"), list):
                        item["value_len"] = len(data["value"])
                mcp["call_%s_%s" % (rid, name)] = item
            # two-step: the token without run_dir is refused, token+run_dir commits
            for rid, name, arguments in (
                (81, "save", {"session_id": sid, "token": token}),
                (82, "save", {"session_id": sid, "token": token,
                              "run_dir": run_id}),
            ):
                resp = rpc(proc, {"jsonrpc": "2.0", "id": rid, "method": "tools/call",
                                  "params": {"name": name, "arguments": arguments}})
                res = resp.get("result") or {}
                data = res.get("structuredContent")
                item = {"name": name, "isError": res.get("isError"),
                        "has_token": bool(token), "run_id": run_id}
                if isinstance(data, dict):
                    item["ok"] = data.get("ok")
                    if data.get("error"):
                        item["error"] = data.get("error")
                    inner = data.get("data")
                    if isinstance(inner, dict):
                        item["outcome"] = inner.get("outcome")
                        item["receipt"] = inner.get("receipt")
                        if "token" in (inner.get("receipt_data") or {}):
                            item["receipt_token_consumed"] = (
                                inner["receipt_data"]["token"].get("consumed"))
                mcp["call_%s_%s" % (rid, name)] = item
            resp = rpc(proc, {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                              "params": {"name": "project_close",
                                         "arguments": {"session_id": sid}}})
            res = resp.get("result") or {}
            mcp["project_close"] = {"isError": res.get("isError"),
                                    "data": (res.get("structuredContent") or {}).get("data")}
            mcp["sessions_after_close"] = rpc(
                proc, {"jsonrpc": "2.0", "id": 10, "method": "tools/call",
                       "params": {"name": "sessions_list", "arguments": {}}}
            ).get("result", {}).get("structuredContent")
            proc.stdin.close()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            mcp["child_exit"] = proc.returncode
        finally:
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        steps["error"] = {"code": getattr(exc, "code", type(exc).__name__),
                          "message": str(exc)[:400]}
    finally:
        try:
            steps["close_all"] = session.request({"op": "close", "all": True})
        except Exception as exc:  # noqa: BLE001
            steps["close_all_error"] = str(exc)[:200]
        steps["stop"] = session.stop_daemon()
        steps["daemon_after"] = session.read_daemon()
        steps["locks_after"] = os.listdir(session.locks_dir())
        results["copy_sha_after"] = state.sha256_file(copy)
        state.write_json(RESULTS, results)
        state.write_json(os.path.join(ROOT, "tests", "work", "live_session", "results.json"),
                         results)
    print(json.dumps({"results": RESULTS,
                      "keys": sorted(results["steps"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
