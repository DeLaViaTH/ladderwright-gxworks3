"""Live orphan-restart smoke (U-16, M2): kill the daemon with a session open.

1. Start the daemon, open a copy, confirm daemon.json now carries the session
   row (the round-4 ``_write_registry`` change).
2. Terminate the daemon process by PID (not the host) so the daemon.json entry
   and the per-project lock are left stale and the host/GX child stay alive.
3. Start the daemon again: the new registry must report the dead daemon, the
   stale lock and the orphan session; the lock must be cleaned; a fresh ping
   and open must work.
4. Clean up the orphan host + its GX child strictly by the recorded PIDs, stop
   the new daemon, and check nothing is left behind.

Run via ``gx3ctl.ps1`` with ``GX3CTL_ENTRY`` set to this file.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gxw3ctl import host as host_mod, session, state  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402

RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_orphan", RUN)
RESULTS = os.path.join(WORK, "results.json")
SOURCE = os.path.join(ROOT, "tests", "work", "live_e2", "20261226T153824",
                      "two_stage_prm.gx3")


def _alive(pid):
    if not pid:
        return False
    try:
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    except Exception:  # noqa: BLE001
        return False


def _raw_daemon():
    path = session.daemon_path()
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(),
               "engine": "GX Works3 1.130.0.1 / FX5U",
               "script": "live_orphan_restart.py", "steps": {}}
    state.write_json(RESULTS, results)
    if not os.path.isfile(SOURCE):
        results["blocked"] = "source missing: %s" % SOURCE
        state.write_json(RESULTS, results)
        print(json.dumps({"results": RESULTS, "blocked": True}))
        return
    os.environ.pop("GXW3HOST_PORT", None)
    os.environ.pop("GXW3HOST_TOKEN", None)
    copy = os.path.join(WORK, "orphan.gx3")
    shutil.copy2(SOURCE, copy)
    results["source_sha"] = state.sha256_file(SOURCE)
    results["copy_sha_before"] = state.sha256_file(copy)
    results["daemon_before"] = session.read_daemon()
    if results["daemon_before"]:
        results["pre_stop"] = session.stop_daemon()
    steps = results["steps"]
    old_daemon_pid = None
    old_host_pid = None
    orphan_children = []
    try:
        # --- 1: daemon + open session --------------------------------------
        steps["start_1"] = {k: v for k, v in
                            session.start_daemon(idle_timeout=240).items()
                            if k in ("started", "pid", "port")}
        opened = session.request({"op": "open", "path": copy, "readonly": False})
        sid = opened["session_id"]
        old_host_pid = opened["owner"]["host_pid"]
        old_daemon_pid = opened["owner"]["daemon_pid"]
        steps["open"] = {"session_id": sid, "owner": opened["owner"],
                         "host_pid": old_host_pid, "target": opened.get("target")}
        raw = _raw_daemon()
        steps["registry_while_open"] = {
            "file_exists": raw is not None,
            "pid": (raw or {}).get("pid"),
            "sessions": [(s.get("session_id"), s.get("state"))
                         for s in ((raw or {}).get("sessions") or [])],
            "has_project_object": any("project" in s for s in
                                      ((raw or {}).get("sessions") or [])),
            "locks": os.listdir(session.locks_dir())}

        # --- 2: kill the daemon abruptly (host survives) -------------------
        results["daemon_pid_before_kill"] = old_daemon_pid
        results["host_pid_before_kill"] = old_host_pid
        killed = host_mod._terminate_pid(old_daemon_pid)
        # wait until the daemon pid is really gone
        deadline = time.time() + 10
        while time.time() < deadline and _alive(old_daemon_pid):
            time.sleep(0.1)
        raw_after = _raw_daemon()
        steps["daemon_killed"] = {
            "terminate_returned": killed,
            "daemon_pid_alive": _alive(old_daemon_pid),
            "read_daemon": session.read_daemon(),
            "daemon_json_still_exists": raw_after is not None,
            "daemon_json_pid": (raw_after or {}).get("pid"),
            "lock_files_left": os.listdir(session.locks_dir()),
            "host_pid_alive": _alive(old_host_pid)}

        # --- 3: restart; orphan reporting + stale-lock cleanup -------------
        steps["start_2"] = {k: v for k, v in
                            session.start_daemon(idle_timeout=240).items()
                            if k in ("started", "pid", "port")}
        new_daemon = session.read_daemon() or {}
        recovered = new_daemon.get("recovered") or {}
        steps["restart_registry"] = {
            "new_pid": new_daemon.get("pid"),
            "new_pid_differs": new_daemon.get("pid") != old_daemon_pid,
            "recovered_present": bool(recovered),
            "stale_daemon_pid": (recovered.get("stale_daemon") or {}).get("pid"),
            "orphan_sessions": recovered.get("orphan_sessions"),
            "stale_locks": recovered.get("stale_locks"),
            "sessions_now": new_daemon.get("sessions"),
            "locks_now": os.listdir(session.locks_dir()),
            "host_pid_now": new_daemon.get("host_pid")}
        ping = session.request({"op": "ping"})
        steps["ping_after_restart"] = {"pong": ping.get("pong"),
                                       "sessions": ping.get("sessions"),
                                       "pid": ping.get("pid")}
        # a fresh open on a second copy must work after the stale lock cleanup
        copy2 = os.path.join(WORK, "after_restart.gx3")
        shutil.copy2(SOURCE, copy2)
        opened2 = session.request({"op": "open", "path": copy2, "readonly": False})
        steps["open_after_restart"] = {
            "session_id": opened2["session_id"],
            "new_session_id": opened2["session_id"] != sid,
            "target": opened2.get("target"),
            "host_pid": opened2["owner"]["host_pid"]}
        info = session.request({"op": "call", "session_id": opened2["session_id"],
                                "method": "info"})
        steps["call_after_restart"] = {"ok": bool(info),
                                       "keys": sorted(info) if isinstance(info, dict) else None}
        steps["close_after_restart"] = session.request(
            {"op": "close", "session_id": opened2["session_id"]})
    except Exception as exc:  # noqa: BLE001
        steps["error"] = {"code": getattr(exc, "code", None),
                          "message": str(exc)[:400]}
    finally:
        # --- 4: stop the new daemon, clean up the orphan host and GX child --
        try:
            steps["stop_new"] = session.stop_daemon()
        except Exception as exc:  # noqa: BLE001
            steps["stop_new_error"] = str(exc)[:200]
        cleanup = {"host_pid": old_host_pid,
                   "host_alive_before": _alive(old_host_pid)}
        try:
            orphan_children = host_mod._child_pids(old_host_pid) if old_host_pid else []
        except Exception:  # noqa: BLE001
            orphan_children = []
        cleanup["children"] = [{"pid": pid, "name": name}
                               for pid, name in orphan_children]
        killed_host = host_mod._terminate_pid(old_host_pid) if old_host_pid else False
        killed_children = []
        for pid, name in orphan_children:
            if _alive(pid) and host_mod._terminate_pid(pid):
                killed_children.append({"pid": pid, "name": name})
        cleanup["killed_host"] = killed_host
        cleanup["killed_children"] = killed_children
        cleanup["host_alive_after"] = _alive(old_host_pid)
        cleanup["children_alive_after"] = [
            {"pid": pid, "name": name} for pid, name in orphan_children
            if _alive(pid)]
        steps["orphan_cleanup"] = cleanup
        results["daemon_after"] = session.read_daemon()
        results["raw_daemon_after"] = _raw_daemon()
        try:
            results["locks_after"] = os.listdir(session.locks_dir())
        except Exception:  # noqa: BLE001
            results["locks_after"] = []
        results["copy_sha_after"] = state.sha256_file(copy)
        results["source_sha_after"] = state.sha256_file(SOURCE)
        state.write_json(RESULTS, results)
        state.write_json(os.path.join(ROOT, "tests", "work", "live_orphan",
                                      "results.json"), results)
    print(json.dumps({"results": RESULTS, "keys": sorted(results["steps"])},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
