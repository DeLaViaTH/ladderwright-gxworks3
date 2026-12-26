"""Live G31(b) closure: CLI direct commands with/without a daemon + close-in-finally.

Everything runs on fresh copies of the sample under
``tests/work/live_cli_modes/<stamp>/`` with an isolated ``GX3_STATE_DIR``
(daemon.json / locks stay inside the work dir).  The wrapper-started host env
(GXW3HOST_PORT/GXW3HOST_TOKEN) is removed for every CLI child so each direct
command exercises the CLI's own Host lifecycle: own hidden host -> open ->
command -> close in finally -> host closed.  After every command the new
GXW3/Gxw3Host processes must be gone and no project lock may be left.

Phase 1 (no daemon): ``info`` / ``verify`` / ``read-ladder`` succeed and a
command that opens the project then fails (``read-ladder`` on a missing POU)
still exits non-zero and closes the project/host (no process or lock left).

Phase 2 (daemon via the CLI): ``session start`` -> ``session open`` ->
``session list``/``status`` -> direct CLI commands on another copy still work
and do not disturb the daemon session -> re-reading the daemon-locked copy
read-only via the CLI is refused ``PROJECT_LOCKED_BY_USER`` -> ``session
close`` releases the lock -> ``session stop`` reaps the daemon host and removes
daemon.json.  No leftover processes or locks.

Run via ``gx3ctl.ps1`` with ``GX3CTL_ENTRY=tools\\live_cli_modes.py``.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import host as host_mod, session, state  # noqa: E402

SCRIPT_NAME = "live_cli_modes.py"
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_cli_modes", RUN)
RESULTS = os.path.join(WORK, "results.json")
SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
ENGINE = "GX Works3 1.130.0.1 / FX5U (hidden host; isolated GX3_STATE_DIR)"
WATCH_IMAGES = ("gxw3.exe", "gxw3host.exe", "simulator3.exe", "fsimrun3.exe",
                "fsim3dlg.exe")


def sha(path):
    return state.sha256_file(path) if os.path.isfile(path) else None


def alive(pid):
    return bool(pid) and host_mod._pid_running(pid)


def proc_snapshot():
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=20,
                             errors="replace").stdout
    except Exception:  # noqa: BLE001
        return None
    found = set()
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.strip().split('","')]
        if not parts:
            continue
        name = parts[0].strip('"').lower()
        if name in WATCH_IMAGES and len(parts) > 1:
            try:
                found.add((int(parts[1]), name))
            except ValueError:
                pass
    return found


def new_processes(baseline):
    snap = proc_snapshot()
    if snap is None or baseline is None:
        return None
    return sorted(snap - baseline)


def wait_new_processes_gone(baseline, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not new_processes(baseline):
            return True, []
        time.sleep(0.2)
    return not new_processes(baseline), new_processes(baseline)


def child_env():
    env = dict(os.environ)
    env.pop("GXW3HOST_PORT", None)
    env.pop("GXW3HOST_TOKEN", None)
    env["PYTHONPATH"] = ROOT + (os.pathsep + env["PYTHONPATH"]
                                if env.get("PYTHONPATH") else "")
    return env


def run_cli(args, timeout=180.0):
    try:
        proc = subprocess.run([sys.executable, "-m", "gxw3ctl", *args],
                              capture_output=True, text=True, env=child_env(),
                              cwd=ROOT, timeout=timeout)
        rc, out, err = proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        rc, out, err = -9, (exc.stdout or "") if isinstance(exc.stdout, str) else "", "timeout"
    envelope = None
    for line in reversed([l.strip() for l in out.splitlines() if l.strip()]):
        try:
            candidate = json.loads(line)
        except ValueError:
            continue
        if isinstance(candidate, dict) and "ok" in candidate:
            envelope = candidate
            break
    return {"args": list(args), "returncode": rc, "envelope": envelope,
            "error": ((envelope or {}).get("error") or {}),
            "stderr_tail": err[-300:]}


def locks_now():
    directory = session.locks_dir()
    try:
        return sorted(n for n in os.listdir(directory) if n.endswith(".lock"))
    except OSError:
        return []


def main():
    os.makedirs(WORK, exist_ok=True)
    state_dir = os.path.join(WORK, "state")
    os.makedirs(state_dir, exist_ok=True)
    os.environ["GX3_STATE_DIR"] = state_dir
    results = {"ts": state.now_iso(), "script": SCRIPT_NAME, "engine": ENGINE,
               "source": SAMPLE, "source_sha_before": sha(SAMPLE),
               "state_dir": state_dir, "steps": {}, "checks": {}}
    state.write_json(RESULTS, results)
    if not os.path.isfile(SAMPLE):
        results["blocked"] = "sample missing: %s" % SAMPLE
        state.write_json(RESULTS, results)
        print(json.dumps({"results": RESULTS, "blocked": True}))
        return 2
    steps = results["steps"]
    checks = results["checks"]
    copy_info = os.path.join(WORK, "cli_info.gx3")
    copy_verify_a = os.path.join(WORK, "cli_verify_a.gx3")
    copy_verify_b = os.path.join(WORK, "cli_verify_b.gx3")
    copy_read = os.path.join(WORK, "cli_read.gx3")
    copy_daemon = os.path.join(WORK, "cli_daemon.gx3")
    for target in (copy_info, copy_verify_a, copy_verify_b, copy_read, copy_daemon):
        shutil.copy2(SAMPLE, target)
    baseline = proc_snapshot()
    results["baseline_processes"] = sorted(baseline) if baseline is not None else None
    results["baseline_locks"] = locks_now()
    try:
        # ---------------- phase 1: no daemon -----------------------------
        results["phase1_daemon_before"] = session.read_daemon()
        results["phase1_locks_before"] = locks_now()
        for key, args, want_rc in (
                ("info", ["info", copy_info], 0),
                ("verify", ["verify", copy_verify_a, copy_verify_b], 0),
                ("read_ladder", ["read-ladder", copy_read, "ProgPou"], 0),
                ("fail_after_open", ["read-ladder", copy_read, "NoSuchPou"], "nonzero")):
            name = "p1_" + key
            run = run_cli(args)
            ok = (run["returncode"] == 0 if want_rc == 0
                  else run["returncode"] != 0)
            env_ok = bool(run["envelope"] and run["envelope"].get("ok") == (want_rc == 0))
            gone, leftovers = wait_new_processes_gone(baseline)
            run.update({"processes_gone": gone if gone is not None else None,
                        "leftover_processes": leftovers,
                        "locks_after": locks_now(),
                        "copy_sha": sha(copy_info),
                        "daemon_after": session.read_daemon()})
            steps[name] = run
            checks[name + "_exit"] = ok and env_ok
            checks[name + "_no_leftover_process"] = bool(gone) if gone is not None else True
            checks[name + "_no_lock"] = not run["locks_after"]
            checks[name + "_no_daemon_started"] = run["daemon_after"] is None
            if key == "fail_after_open":
                checks[name + "_structured_error"] = bool(run["error"].get("code"))
                results["fail_after_open_code"] = run["error"].get("code")
        results["phase1_locks_after"] = locks_now()
        results["phase1_daemon_after"] = session.read_daemon()
        checks["p1_clean_locks"] = not results["phase1_locks_after"]
        checks["p1_no_daemon_created"] = results["phase1_daemon_after"] is None

        # ---------------- phase 2: daemon via the CLI --------------------
        started = run_cli(["session", "start"], timeout=60.0)
        steps["p2_session_start"] = started
        started_ok = (started["returncode"] == 0 and bool(started["envelope"])
                      and (started["envelope"].get("data") or {}).get("started") is True)
        checks["p2_session_start_ok"] = started_ok
        info_daemon = session.read_daemon() or {}
        daemon_pid = info_daemon.get("pid")
        results["p2_daemon"] = {"pid": daemon_pid, "port": info_daemon.get("port")}
        opened = run_cli(["session", "open", "--project", copy_daemon], timeout=120.0)
        steps["p2_session_open"] = opened
        open_data = (opened["envelope"] or {}).get("data") or {}
        sid = open_data.get("session_id")
        host_pid = open_data.get("host_pid")
        checks["p2_session_open_ok"] = bool(
            opened["returncode"] == 0 and opened["envelope"]
            and opened["envelope"].get("ok") and sid and host_pid)
        lock_d = session._lock_path(copy_daemon)
        results["p2_open"] = {"session_id": sid, "host_pid": host_pid,
                              "lock_exists": os.path.isfile(lock_d),
                              "copy_sha": sha(copy_daemon)}
        checks["p2_lock_held"] = os.path.isfile(lock_d)
        # wait for the daemon-owned host's GX child, then snapshot the baseline
        gx_children = []
        deadline = time.time() + 10.0
        while time.time() < deadline and host_pid:
            gx_children = [int(p) for p, _n in host_mod._child_pids(host_pid)]
            if gx_children:
                break
            time.sleep(0.1)
        results["p2_host_children"] = gx_children
        baseline2 = proc_snapshot()
        listed = run_cli(["session", "list"], timeout=60.0)
        listed_data = (listed["envelope"] or {}).get("data") or {}
        steps["p2_session_list"] = listed
        checks["p2_session_list_ok"] = bool(
            listed["returncode"] == 0 and listed["envelope"]
            and listed["envelope"].get("ok")
            and any(s.get("session_id") == sid
                    for s in (listed_data.get("sessions") or [])))
        status_run = run_cli(["session", "status"], timeout=60.0)
        status_data = (status_run["envelope"] or {}).get("data") or {}
        steps["p2_session_status"] = status_run
        checks["p2_session_status_ok"] = bool(
            status_run["returncode"] == 0 and status_run["envelope"]
            and (status_data.get("ping") or {}).get("pong") is True)
        # direct CLI commands on another copy while the daemon runs
        for key, args in (("info", ["info", copy_info]),
                          ("read_ladder", ["read-ladder", copy_read, "ProgPou"]),
                          ("fail_after_open", ["read-ladder", copy_read, "NoSuchPou"])):
            name = "p2_direct_" + key
            run = run_cli(args)
            gone, leftovers = wait_new_processes_gone(baseline2)
            run.update({"processes_gone": gone, "leftover_processes": leftovers,
                        "locks_after": locks_now(),
                        "daemon_ping": (session.request({"op": "ping"}) or {})
                        .get("pong")})
            steps[name] = run
            want_ok = key != "fail_after_open"
            checks[name + "_exit"] = (run["returncode"] == 0) == want_ok
            checks[name + "_no_new_process"] = bool(gone) if gone is not None else True
            checks[name + "_daemon_untouched"] = run["daemon_ping"] is True
            checks[name + "_daemon_lock_kept"] = os.path.isfile(lock_d)
        # read-only CLI on the daemon-locked copy is refused before the host
        locked_read = run_cli(["info", copy_daemon])
        steps["p2_direct_locked_copy"] = locked_read
        results["p2_locked_copy_runs"] = locked_read
        checks["p2_locked_copy_refused"] = bool(
            locked_read["returncode"] != 0
            and locked_read["error"].get("code") == "PROJECT_LOCKED_BY_USER")
        stopped_session = run_cli(["session", "close", "--project", copy_daemon],
                                  timeout=60.0)
        steps["p2_session_close"] = stopped_session
        checks["p2_session_close_ok"] = bool(
            stopped_session["returncode"] == 0 and stopped_session["envelope"]
            and stopped_session["envelope"].get("ok"))
        checks["p2_lock_released"] = not os.path.isfile(lock_d)
        stopped = run_cli(["session", "stop"], timeout=60.0)
        steps["p2_session_stop"] = stopped
        checks["p2_session_stop_ok"] = bool(
            stopped["returncode"] == 0 and stopped["envelope"]
            and stopped["envelope"].get("ok"))
        daemon_gone = wait_new_processes_gone(baseline)
        # host pid and GX child must be gone too
        deadline = time.time() + 15.0
        while time.time() < deadline and (
                (host_pid and alive(host_pid))
                or any(alive(pid) for pid in gx_children)):
            time.sleep(0.2)
        results["p2_cleanup"] = {
            "daemon_pid": daemon_pid, "daemon_pid_alive": alive(daemon_pid),
            "daemon_after": session.read_daemon(),
            "host_pid": host_pid, "host_pid_alive": alive(host_pid),
            "gx_children": gx_children,
            "gx_children_alive": [p for p in gx_children if alive(p)],
            "locks": locks_now(),
            "processes_gone": daemon_gone[0] if daemon_gone[0] is not None else True,
            "leftover_processes": daemon_gone[1],
            "copy_sha": sha(copy_daemon)}
        checks["p2_daemon_stopped"] = (session.read_daemon() is None
                                       and not alive(daemon_pid))
        checks["p2_host_stopped"] = not (host_pid and alive(host_pid))
        checks["p2_gx_children_gone"] = not [p for p in gx_children if alive(p)]
        checks["p2_no_lock_left"] = not locks_now()
        checks["p2_no_process_left"] = bool(daemon_gone[0]) if daemon_gone[0] is not None else True
        checks["p2_file_unchanged"] = sha(copy_daemon) == sha(SAMPLE)
    except Exception as exc:  # noqa: BLE001
        steps["error"] = {"type": type(exc).__name__, "message": str(exc)[:600],
                          "trace": traceback.format_exc()[-1500:]}
    finally:
        try:
            if session.read_daemon():
                session.stop_daemon()
        except Exception:  # noqa: BLE001
            pass
    results["source_sha_after"] = sha(SAMPLE)
    results["daemon_after"] = session.read_daemon()
    results["locks_after"] = locks_now()
    results["processes_after"] = new_processes(baseline)
    checks["source_unchanged"] = results["source_sha_after"] == results["source_sha_before"]
    checks["clean_daemon"] = results["daemon_after"] is None
    checks["clean_locks"] = not results["locks_after"]
    checks["clean_processes"] = not results["processes_after"] if results["processes_after"] is not None else True
    failed = sorted(k for k, v in checks.items() if v is not True)
    results["verdict"] = {"ok": not failed, "failed": failed,
                          "passed": sorted(k for k, v in checks.items()
                                           if v is True)}
    results["finished"] = state.now_iso()
    state.write_json(RESULTS, results)
    state.write_json(os.path.join(ROOT, "tests", "work", "live_cli_modes",
                                  "results.json"), results)
    print(json.dumps({"results": RESULTS, "ok": results["verdict"]["ok"],
                      "failed": failed,
                      "passed": len(results["verdict"]["passed"]),
                      "keys": sorted(steps)}, ensure_ascii=False))
    return 0 if results["verdict"]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
