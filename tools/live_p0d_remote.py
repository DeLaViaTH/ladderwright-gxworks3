"""Live G35 fix check (P0d): ``remote --sim`` through the session daemon.

Run via ``gx3ctl.ps1`` with ``GX3CTL_ENTRY`` set (medium integrity).  The
script poisons ``GXW3HOST_PORT``/``GXW3HOST_TOKEN`` in its own environment
before starting the daemon: the daemon must strip them and spawn its own host
(``start_daemon`` fix), so a working session open proves the strip.

Then, on a sample copy under ``tests/work/live_p0d_remote/<stamp>/``:

1. start daemon + open a session on the copy;
2. CLI ``remote run COPY --sim --run-dir ...`` -> auto ``sim_start`` + owned RUN
   click (committed receipt with ``gui_actions``, ``via=session``);
3. ``plc_state`` through the session shows the RUN state;
4. CLI ``remote stop COPY --sim --run-dir ...`` -> committed STOP click;
   ``plc_state`` shows STOP;
5. CLI ``remote reset COPY --sim --run-dir ...`` -> committed RESET click;
6. cleanup: ``sim_stop`` through the session, close session, stop daemon;
   copy sha unchanged, sample untouched.

Everything lands in ``tests/work/live_p0d_remote/<stamp>/results.json``.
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
from gxw3ctl.errors import Gx3Error  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_p0d_remote", RUN)
RESULTS = os.path.join(WORK, "results.json")


def sha(path):
    return state.sha256_file(path) if os.path.isfile(path) else None


def cli_json(argv):
    """Run the CLI in-process and return (exit_code, envelope, stdout)."""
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
    """Trim the envelope down to the facts this experiment checks."""
    if not isinstance(env, dict):
        return {"raw": str(env)[:400]}
    data = env.get("data") or {}
    receipt = env.get("receipt") or {}
    err = env.get("error") or {}
    return {
        "ok": env.get("ok"),
        "command": env.get("command"),
        "error": {k: err.get(k) for k in ("code", "exit_code", "stage", "message")}
        if err else None,
        "data": {k: data.get(k) for k in (
            "action", "label", "window", "op", "via", "session_id",
            "sim_started", "outcome")},
        "receipt": receipt,
        "checks": [(c.get("name"), c.get("ok")) for c in (env.get("checks") or [])],
        "steps": [s.get("name") for s in (env.get("steps") or [])],
        "warnings": env.get("warnings") or [],
    }


def call(method, kwargs=None):
    return session.request({"op": "call", "session_id": SID,
                            "method": method, "kwargs": kwargs or {}})


SID = None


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
    # Own host ownership: the daemon must strip these (wrapper env is poisoned
    # on purpose; port 1 is not reachable).
    os.environ["GXW3HOST_PORT"] = "1"
    os.environ["GXW3HOST_TOKEN"] = "poison"
    results["env_poisoned_before_daemon"] = {
        "GXW3HOST_PORT": os.environ["GXW3HOST_PORT"],
        "GXW3HOST_TOKEN_set": bool(os.environ.get("GXW3HOST_TOKEN"))}
    if session.read_daemon():
        steps["pre_stop"] = session.stop_daemon()
    try:
        steps["start"] = {k: v for k, v in session.start_daemon(idle_timeout=300).items()
                          if k in ("started", "already_running", "pid", "port", "log")}
        steps["ping"] = session.request({"op": "ping"})
        opened = session.request({"op": "open", "path": copy, "readonly": False})
        SID = opened["session_id"]
        steps["open"] = {k: opened.get(k) for k in (
            "session_id", "canonical_path", "mode", "state", "readonly", "target")}
        steps["session_call_is_simulating"] = call("is_simulating")

        for action in ("run", "stop", "reset"):
            run_dir = os.path.join(WORK, action)
            code, env, raw = cli_json(["remote", action, "--sim", copy,
                                       "--run-dir", run_dir, "--json"])
            entry = {"exit": code, "envelope": summarize(env)}
            receipt_path = (env.get("receipt") or {}).get("path") if isinstance(env, dict) else None
            if receipt_path and os.path.isfile(receipt_path):
                receipt = state.read_json(receipt_path) or {}
                entry["receipt_check"] = {
                    "outcome": receipt.get("outcome"),
                    "op": receipt.get("op"),
                    "level": receipt.get("level"),
                    "steps": [s.get("name") for s in (receipt.get("steps") or [])],
                    "checks": [(c.get("name"), c.get("ok"))
                               for c in (receipt.get("checks") or [])],
                    "gui_actions": receipt.get("gui_actions"),
                }
                shutil.copy2(receipt_path,
                             os.path.join(WORK, "receipt-%s.json" % action))
            steps["remote_" + action] = entry
            try:
                steps["plc_state_after_" + action] = call("plc_state")
            except Exception as exc:  # noqa: BLE001
                steps["plc_state_after_" + action] = {
                    "error": str(exc)[:300],
                    "code": getattr(exc, "code", None)}
            state.write_json(RESULTS, results)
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
        state.write_json(os.path.join(ROOT, "tests", "work", "live_p0d_remote",
                                      "results.json"), results)
    print(json.dumps({"results": RESULTS, "keys": sorted(steps)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
