"""Live E0d visible-GUI coexistence (G1): visible GX GUI project A + hidden copy B.

Run through ``gx3ctl.ps1`` with ``GX3CTL_ENTRY`` set (medium integrity).  Uses
copies under ``tests/work/live_e0_visible/<stamp>/`` only; never touches the
original, never resizes/moves/minimises a window, never clicks anything.

Flow:
1. copy the sample to ``visible_A.gx3``; open it in host A with ``ui=0``
   (a visible GX Works3 GUI process owned by our own host -- the user's GUI
   project A equivalent);
2. record host/GX PIDs, visible windows + rects, foreground window, and A's
   flags / POUs / export;
3. copy-first while A is open: copy A -> ``hidden_B.gx3``;
4. open B in host B with the default ``ui=2`` (hidden);
5. checks: separate host PIDs, separate GX PIDs, no visible window for B, no
   foreground change, A window rects/titles unchanged, B does not attach,
   A still usable (flags/POUs/export after B open), both copies sha unchanged;
6. cleanup: close B and A, close both hosts, verify no GX/host child left.

Compact summary on stdout; raw JSON in results.json.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import sys
import time
from ctypes import wintypes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gxw3ctl import state, xmldiff  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.host import Host, _terminate_pid  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_e0_visible", RUN)
RESULTS = os.path.join(WORK, "results.json")

user32 = ctypes.windll.user32
EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)


def sha(path):
    return state.sha256_file(path) if os.path.isfile(path) else None


def pid_running(pid):
    """True only for a running process (a terminated process handle still
    open in Popen makes OpenProcess alone a false positive)."""
    if not pid:
        return False
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return False
    try:
        code = ctypes.c_ulong(0)
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _title(hwnd):
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def _pid(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _rect(hwnd):
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return [int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)]


def window_rows(pids=None, visible_only=False):
    """Read-only top-level window enumeration (EnumWindows/GetWindowRect)."""
    rows = []

    def callback(hwnd, _lparam):
        pid = _pid(hwnd)
        if pids is not None and pid not in pids:
            return True
        visible = bool(user32.IsWindowVisible(hwnd))
        if visible_only and not visible:
            return True
        rows.append({
            "hwnd": int(hwnd), "pid": pid, "visible": visible,
            "hung": bool(user32.IsHungAppWindow(hwnd)),
            "title": _title(hwnd), "rect": _rect(hwnd),
        })
        return True

    user32.EnumWindows(EnumWindowsProc(callback), 0)
    return rows


def foreground_row():
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    return {"hwnd": int(hwnd), "pid": _pid(hwnd), "title": _title(hwnd),
            "visible": bool(user32.IsWindowVisible(hwnd))}


def gx_pids(host):
    """(pid, name) children of this host that are GX Works3 processes."""
    return [[int(pid), name] for pid, name in host.gx_children]


def snapshot(pids_a, pids_b):
    return {
        "ts": state.now_iso(),
        "foreground": foreground_row(),
        "gx_a_windows": window_rows(pids=set(pids_a)),
        "gx_b_windows": window_rows(pids=set(pids_b)),
        "visible_all": [[int(w["hwnd"]), int(w["pid"]), w["title"]]
                        for w in window_rows(visible_only=True)],
    }


def visible_signature(rows):
    return sorted([[w["hwnd"], w["pid"], w["title"], w["rect"]] for w in rows
                   if w["visible"]], key=lambda row: row[0])


def wait_for_visible_window(pids, timeout=20.0):
    deadline = time.time() + timeout
    last = []
    while time.time() < deadline:
        rows = [w for w in window_rows(pids=set(pids)) if w["visible"]]
        if rows:
            # require two identical consecutive samples (~0.6 s apart)
            time.sleep(0.6)
            rows2 = [w for w in window_rows(pids=set(pids)) if w["visible"]]
            if visible_signature(rows) == visible_signature(rows2):
                return rows2
            last = rows2
            continue
        time.sleep(0.3)
    return last


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {
        "ts": state.now_iso(),
        "engine": "GX Works3 1.130.0.1 / FX5U",
        "sample": SAMPLE,
        "sample_sha_before": sha(SAMPLE),
        "gx3_attach_env": os.environ.get("GX3_ATTACH"),
        "steps": {},
        "checks": {},
    }
    state.write_json(RESULTS, results)
    if not os.path.isfile(SAMPLE):
        results["blocked"] = "sample missing: %s" % SAMPLE
        state.write_json(RESULTS, results)
        print(json.dumps({"results": RESULTS, "blocked": True}))
        return

    path_a = os.path.join(WORK, "visible_A.gx3")
    path_b = os.path.join(WORK, "hidden_B.gx3")
    shutil.copy2(SAMPLE, path_a)
    results["paths"] = {"a": path_a, "b": path_b}
    results["sha_a_before"] = sha(path_a)

    steps = results["steps"]
    checks = results["checks"]
    host_a = host_b = None
    gx_a = gx_b = None
    proj_a = proj_b = None
    pids_a = []
    pids_b = []
    try:
        # --- A: visible GX GUI project (ui=0) ---------------------------
        host_a = Host(use_env_port=False, log=os.path.join(WORK, "host_a.log"))
        gx_a = GxWorks3(host=host_a)
        t0 = time.time()
        proj_a = gx_a.open(path_a, readonly=True, timeout=120, ui=0)
        steps["a_open"] = {
            "open_s": round(time.time() - t0, 2), "ui": 0, "readonly": proj_a.readonly,
            "attached": bool(proj_a.attached),
        }
        host_a.snapshot_children()
        pids_a = gx_pids(host_a)
        steps["a_pids"] = {"host": host_a.pid, "gx_children": pids_a}
        results["a"] = {
            "path": path_a, "host_pid": host_a.pid, "gx_children": pids_a,
            "ui": 0, "readonly": bool(proj_a.readonly), "attached": bool(proj_a.attached),
        }
        a_pid_l = [pid for pid, _name in pids_a]
        visible_a = wait_for_visible_window(a_pid_l)
        steps["a_visible_window"] = visible_a

        # A baseline reads (still before B exists)
        t0 = time.time()
        a_before_pous = proj_a.pous()
        a_before_flags = proj_a.flags()
        a_before_plc_type = proj_a.plc_type()
        a_before_export = proj_a.export_xml_text()
        steps["a_baseline"] = {
            "read_s": round(time.time() - t0, 2), "pous": a_before_pous,
            "flags": a_before_flags, "plc_type": a_before_plc_type,
            "export_chars": len(a_before_export),
        }
        a_window_hung_before = any(w["hung"] for w in visible_a)

        # --- copy-first while A is open ----------------------------------
        try:
            shutil.copy2(path_a, path_b)
            steps["copy_first"] = {
                "ok": True, "source": path_a, "target": path_b,
                "source_sha": sha(path_a), "copy_sha": sha(path_b),
            }
        except Exception as exc:  # noqa: BLE001
            steps["copy_first"] = {"ok": False, "error": "%s: %s"
                                   % (type(exc).__name__, exc)}
            raise

        before = snapshot(a_pid_l, [])
        steps["before"] = before

        # --- B: hidden host opens the copy (default ui=2) ----------------
        host_b = Host(use_env_port=False, log=os.path.join(WORK, "host_b.log"))
        gx_b = GxWorks3(host=host_b)
        t0 = time.time()
        proj_b = gx_b.open(path_b, readonly=False, timeout=120)
        steps["b_open"] = {
            "open_s": round(time.time() - t0, 2), "ui": 2,
            "readonly_host_result": bool(proj_b.readonly),
            "attached": bool(proj_b.attached),
        }
        host_b.snapshot_children()
        pids_b = gx_pids(host_b)
        steps["b_pids"] = {"host": host_b.pid, "gx_children": pids_b}
        results["b"] = {
            "path": path_b, "host_pid": host_b.pid, "gx_children": pids_b,
            "ui": 2, "readonly": bool(proj_b.readonly), "attached": bool(proj_b.attached),
        }
        time.sleep(1.0)
        after = snapshot(a_pid_l, [pid for pid, _name in pids_b])
        steps["after"] = after

        # B is usable on its own hidden process
        b_pous = proj_b.pous()
        b_export_chars = len(proj_b.export_xml_text())
        steps["b_usable"] = {"pous": b_pous, "export_chars": b_export_chars}

        # A still usable after B opened
        a_after_pous = proj_a.pous()
        a_after_flags = proj_a.flags()
        a_after_export = proj_a.export_xml_text()
        a_after_visible = [w for w in window_rows(pids=set(a_pid_l)) if w["visible"]]
        steps["a_after"] = {
            "pous_equal": a_after_pous == a_before_pous,
            "flags_equal": a_after_flags == a_before_flags,
            "export_equal": xmldiff.diff_exports(a_before_export, a_after_export)["equal"],
            "export_chars": len(a_after_export),
            "visible_window_hung": any(w["hung"] for w in a_after_visible),
        }

        b_pid_l = [pid for pid, _name in pids_b]
        b_vis_after = [w for w in window_rows(pids=set(b_pid_l)) if w["visible"]]
        steps["b_visible_windows_after"] = b_vis_after

        # --- checks --------------------------------------------------------
        a_vis_before = [w for w in before["gx_a_windows"] if w["visible"]]
        a_vis_after = [w for w in after["gx_a_windows"] if w["visible"]]
        before_visible_all = {row[0] for row in before["visible_all"]}
        after_visible_all = {row[0] for row in after["visible_all"]}
        new_visible = [row for row in after["visible_all"] if row[0] not in before_visible_all]
        checks.update({
            "separate_host_pids": host_a.pid != host_b.pid,
            "separate_gx_processes": bool(pids_a) and bool(pids_b)
            and {p for p, _ in pids_a}.isdisjoint({p for p, _ in pids_b}),
            "a_visible_gui_window": bool(a_vis_before),
            "b_hidden_no_visible_window": not b_vis_after,
            "foreground_unchanged": before["foreground"] == after["foreground"],
            "a_window_rects_unchanged": visible_signature(a_vis_before)
            == visible_signature(a_vis_after),
            "a_window_not_hung": not a_window_hung_before
            and not any(w["hung"] for w in a_vis_after),
            "b_no_new_visible_window": not [r for r in new_visible
                                            if r[1] in b_pid_l],
            "b_not_attached": not proj_b.attached,
            "a_not_attached": not proj_a.attached,
            "a_usable_after_b": (a_after_pous == a_before_pous
                                 and a_after_flags == a_before_flags
                                 and xmldiff.diff_exports(a_before_export,
                                                          a_after_export)["equal"]),
            "b_usable": bool(b_pous) and b_export_chars > 1000,
            "a_sha_unchanged_when_open": sha(path_a) == results["sha_a_before"],
            "b_copy_equals_a": sha(path_b) == results["sha_a_before"],
        })
        steps["new_visible_windows"] = new_visible
        steps["checks_snapshot"] = dict(checks)
    except Exception as exc:  # noqa: BLE001
        steps["error"] = {"code": getattr(exc, "code", type(exc).__name__),
                          "message": str(exc)[:500]}
        checks["flow_completed"] = False
        checks["flow_completed_error"] = steps["error"]
    finally:
        close_timing = {}
        for name, proj in (("b", proj_b), ("a", proj_a)):
            if proj is not None:
                try:
                    proj.close()
                    steps["%s_close" % name] = {"ok": True}
                except Exception as exc:  # noqa: BLE001
                    steps["%s_close" % name] = {"ok": False, "error": str(exc)[:300]}
        for name, gx, host in (("b", gx_b, host_b), ("a", gx_a, host_a)):
            if gx is not None:
                try:
                    gx.close()
                except Exception:  # noqa: BLE001
                    pass
            if host is not None:
                t0 = time.time()
                try:
                    host.close()
                    steps["host_%s_close" % name] = {"ok": True}
                except Exception as exc:  # noqa: BLE001
                    steps["host_%s_close" % name] = {"ok": False,
                                                     "error": str(exc)[:300]}
                close_timing["host_%s_close_s" % name] = round(time.time() - t0, 2)
        # Let the GX/host children finish exiting, then terminate any leftover
        # process strictly by recorded PID (never by image name).
        wait_log = []
        deadline = time.time() + 10.0
        while time.time() < deadline:
            alive = ([p for p, _ in pids_a if pid_running(p)]
                     + [p for p, _ in pids_b if pid_running(p)]
                     + [h.pid for h in (host_a, host_b)
                        if h is not None and h._proc is not None
                        and h._proc.poll() is None])
            wait_log.append(alive)
            if not alive:
                break
            time.sleep(0.25)
        for host in (host_a, host_b):
            if host is not None:
                try:
                    host.cleanup_children()
                except Exception:  # noqa: BLE001
                    pass
        for p, _name in list(pids_a) + list(pids_b):
            if pid_running(p):
                _terminate_pid(p)
        for host in (host_a, host_b):
            if host is not None and host._proc is not None \
                    and host._proc.poll() is None:
                _terminate_pid(host.pid)
        time.sleep(1.0)
        deadline2 = time.time() + 10.0
        while time.time() < deadline2:
            alive2 = ([p for p, _ in pids_a if pid_running(p)]
                      + [p for p, _ in pids_b if pid_running(p)]
                      + [h.pid for h in (host_a, host_b)
                         if h is not None and h._proc is not None
                         and h._proc.poll() is None])
            if not alive2:
                break
            time.sleep(0.25)
        steps["close_timing"] = close_timing
        steps["cleanup_wait_samples"] = len(wait_log)
        steps["cleanup_wait_first"] = wait_log[:3]
        time.sleep(0.5)
        a_alive = [pid_running(p) for p, _ in pids_a]
        b_alive = [pid_running(p) for p, _ in pids_b]
        host_a_alive = bool(host_a and host_a._proc is not None
                            and host_a._proc.poll() is None)
        host_b_alive = bool(host_b and host_b._proc is not None
                            and host_b._proc.poll() is None)
        steps["cleanup"] = {
            "gx_a_pids_alive_after": a_alive,
            "gx_b_pids_alive_after": b_alive,
            "host_a_alive": host_a_alive,
            "host_b_alive": host_b_alive,
            "host_a_poll": host_a._proc.poll() if host_a and host_a._proc else None,
            "host_b_poll": host_b._proc.poll() if host_b and host_b._proc else None,
            "gx_a_windows_after": window_rows(pids=set(
                [p for p, _ in pids_a])) if pids_a else [],
        }
        checks["no_gx_a_child_left"] = not any(a_alive)
        checks["no_gx_b_child_left"] = not any(b_alive)
        checks["no_host_left"] = not (host_a_alive or host_b_alive)
        results["sha_a_after"] = sha(path_a)
        results["sha_b_after"] = sha(path_b)
        results["sample_sha_after"] = sha(SAMPLE)
        results["sample_untouched"] = results["sample_sha_before"] == results["sample_sha_after"]
        results["copies_untouched"] = (
            results.get("sha_a_before") == results["sha_a_after"]
            and results.get("sha_a_before") == results["sha_b_after"])
        checks["sample_untouched"] = results["sample_untouched"]
        checks["copies_untouched"] = results["copies_untouched"]
        checks["flow_completed"] = checks.get("flow_completed", True)
        results["ok"] = all(bool(v) for v in checks.values() if isinstance(v, bool))
        results["failed_checks"] = sorted(k for k, v in checks.items()
                                          if isinstance(v, bool) and not v)
        state.write_json(RESULTS, results)
        state.write_json(os.path.join(ROOT, "tests", "work", "live_e0_visible",
                                      "results.json"), results)

    print(json.dumps({"results": RESULTS, "summary": {
        "ok": results.get("ok"), "failed_checks": results.get("failed_checks"),
        "checks": checks, "a": results.get("a"), "b": results.get("b"),
        "foreground_before": before.get("foreground") if "before" in steps else None,
        "foreground_after": after.get("foreground") if "after" in steps else None,
        "a_visible_window": steps.get("a_visible_window"),
    }}, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
