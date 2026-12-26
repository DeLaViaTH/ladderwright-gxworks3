"""Live G36 verification: RESET through the session daemon, then reads.

Run through ``gx3ctl.ps1`` with ``GX3CTL_ENTRY`` set.  On a sample copy under
``tests/work/live_g36_verify/<stamp>/``:

1. start daemon + open a write session;
2. CLI ``remote run COPY --sim`` (auto sim_start + RUN click);
3. ``plc_state`` through the session (baseline);
4. CLI ``remote reset COPY --sim`` -> committed RESET click (plc_reset now
   waits for is_online after the click);
5. immediate ``plc_state`` through the SAME session: must succeed (G36 fix);
   also ``plc_mode`` / is_online;
6. a second reset + immediate plc_state (repeatability);
7. session state must stay ``open`` (no OUTCOME_UNKNOWN / host retire);
8. cleanup: sim_stop, close, stop daemon; shas unchanged.

Compact output only; raw data in results.json.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gxw3ctl import session, state  # noqa: E402
from gxw3ctl.__main__ import main as cli_main  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_g36_verify", RUN)
RESULTS = os.path.join(WORK, "results.json")


def sha(path):
    return state.sha256_file(path) if os.path.isfile(path) else None


def cli_json(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = cli_main(argv)
    raw = buf.getvalue().strip()
    try:
        env = json.loads(raw)
    except ValueError:
        env = {"parse_error": raw[:800]}
    return code, env, raw


def summarize(env):
    if not isinstance(env, dict):
        return {"raw": str(env)[:400]}
    data = env.get("data") or {}
    err = env.get("error") or {}
    return {
        "ok": env.get("ok"), "command": env.get("command"),
        "error": {k: err.get(k) for k in ("code", "exit_code", "stage", "message")}
        if err else None,
        "data": {k: data.get(k) for k in (
            "action", "label", "window", "op", "via", "session_id",
            "sim_started", "outcome")},
        "receipt": env.get("receipt"),
        "checks": [(c.get("name"), c.get("ok")) for c in (env.get("checks") or [])],
        "steps": [s.get("name") for s in (env.get("steps") or [])],
        "warnings": env.get("warnings") or [],
    }


SID = None


def call(method, kwargs=None):
    return session.request({"op": "call", "session_id": SID,
                            "method": method, "kwargs": kwargs or {}})


def main():
    global SID
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(),
               "engine": "GX Works3 1.130.0.1 / FX5U / GX Simulator3",
               "sample": SAMPLE, "steps": {}}
    results["sample_sha_before"] = sha(SAMPLE)
    state.write_json(RESULTS, results)
    if not os.path.isfile(SAMPLE):
        results["blocked"] = "sample missing"
        state.write_json(RESULTS, results)
        print(json.dumps({"results": RESULTS, "blocked": True}))
        return
    copy = os.path.join(WORK, "project.gx3")
    shutil.copy2(SAMPLE, copy)
    results["copy_sha_before"] = sha(copy)
    steps = results["steps"]
    if session.read_daemon():
        steps["pre_stop"] = session.stop_daemon()
    try:
        steps["start"] = {k: v for k, v in session.start_daemon(idle_timeout=300).items()
                          if k in ("started", "already_running", "pid", "port", "log")}
        steps["ping"] = session.request({"op": "ping"})
        opened = session.request({"op": "open", "path": copy, "readonly": False})
        SID = opened["session_id"]
        steps["open"] = {k: opened.get(k) for k in (
            "session_id", "mode", "state", "readonly", "target")}

        code, env, _ = cli_json(["remote", "run", "--sim", copy,
                                 "--run-dir", os.path.join(WORK, "run"), "--json"])
        steps["remote_run"] = {"exit": code, "envelope": summarize(env)}
        try:
            steps["plc_state_after_run"] = call("plc_state")
        except Exception as exc:  # noqa: BLE001
            steps["plc_state_after_run"] = {"error": str(exc)[:300],
                                            "code": getattr(exc, "code", None)}

        for i in (1, 2):
            code, env, _ = cli_json(["remote", "reset", "--sim", copy,
                                     "--run-dir", os.path.join(WORK, "reset%d" % i),
                                     "--json"])
            entry = {"exit": code, "envelope": summarize(env)}
            receipt_path = (env.get("receipt") or {}).get("path") if isinstance(env, dict) else None
            if receipt_path and os.path.isfile(receipt_path):
                receipt = state.read_json(receipt_path) or {}
                entry["receipt_check"] = {
                    "outcome": receipt.get("outcome"), "op": receipt.get("op"),
                    "steps": [s.get("name") for s in (receipt.get("steps") or [])],
                    "warnings": receipt.get("warnings") or [],
                    "gui_actions": receipt.get("gui_actions"),
                }
                shutil.copy2(receipt_path,
                             os.path.join(WORK, "receipt-reset%d.json" % i))
            steps["remote_reset_%d" % i] = entry
            for method in ("plc_state", "plc_mode", "is_online"):
                try:
                    steps["%s_after_reset_%d" % (method, i)] = call(method)
                except Exception as exc:  # noqa: BLE001
                    steps["%s_after_reset_%d" % (method, i)] = {
                        "error": str(exc)[:300], "code": getattr(exc, "code", None)}
        rows = session.request({"op": "list"})
        sid_row = next((r for r in rows.get("sessions", [])
                        if r.get("session_id") == SID), {})
        steps["session_state_after"] = sid_row.get("state")
        steps["daemon_after_resets"] = {
            k: v for k, v in (session.read_daemon() or {}).items()
            if k in ("pid", "host_pid", "sessions")}
    except Exception as exc:  # noqa: BLE001
        steps["error"] = {"code": getattr(exc, "code", type(exc).__name__),
                          "message": str(exc)[:400],
                          "receipt": getattr(exc, "receipt", None)}
    finally:
        if SID:
            try:
                steps["sim_stop"] = call("sim_stop",
                                         {"run_dir": os.path.join(WORK, "sim_stop")})
            except Exception as exc:  # noqa: BLE001
                steps["sim_stop_error"] = {"code": getattr(exc, "code", None),
                                           "message": str(exc)[:300]}
            try:
                steps["close"] = session.request({"op": "close", "session_id": SID})
            except Exception as exc:  # noqa: BLE001
                steps["close_error"] = str(exc)[:300]
        try:
            steps["stop"] = session.stop_daemon()
        except Exception as exc:  # noqa: BLE001
            steps["stop_error"] = str(exc)[:300]
        steps["daemon_after"] = session.read_daemon()
        try:
            steps["locks_after"] = os.listdir(session.locks_dir())
        except OSError as exc:
            steps["locks_after"] = "error: %s" % exc
        results["copy_sha_after"] = sha(copy)
        results["sample_sha_after"] = sha(SAMPLE)
        results["copy_untouched"] = results["copy_sha_before"] == results["copy_sha_after"]
        results["sample_untouched"] = results["sample_sha_before"] == results["sample_sha_after"]
        state.write_json(RESULTS, results)
        state.write_json(os.path.join(ROOT, "tests", "work", "live_g36_verify",
                                      "results.json"), results)
    print(json.dumps({"results": RESULTS, "summary": {
        k: (v if k in ("session_state_after", "daemon_after", "locks_after",
                       "remote_run", "remote_reset_1", "remote_reset_2")
            else v) for k, v in steps.items()}}, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
