"""Environment diagnostics (U-12a minimal, extended in U-12b).

Checks are structured: ``{name, ok, severity, message, fix}``.  ``doctor`` exits
non-zero when an error-level check fails.

``spawn_host=False`` (``doctor --offline``) is a true local-only path: the host
is never constructed or spawned; the host-dependent probes (``host_spawn``,
``openif_version``, ``host_bits``) are reported as ``skipped (offline mode)``.
Only local prerequisites (python, host binary/sha/path, integrity, COM
registration, GX version, running images, simulator window enumeration, state
dir writability, project path/lock) are inspected.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tempfile

from . import policy, registry, simui, state
from .errors import VERSION

PRODUCT_CLSID = "8da501e2-a5c2-48f5-9e18-b396fe88c5dc"
EXPECTED_OPENIF = 35
EXPECTED_ENGINE_PREFIX = "1.130"


def _check(name, ok, message, fix="", severity=None):
    if severity is None:
        severity = "info" if ok else "error"
    return {"name": name, "ok": bool(ok), "severity": severity,
            "message": message, "fix": fix}


def _host_exe(exe=None):
    return exe or os.environ.get("GXW3HOST_EXE") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "Gxw3Host.exe")


def _com_dll():
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,
                             "CLSID\\{%s}\\InprocServer32" % PRODUCT_CLSID, 0,
                             winreg.KEY_READ | winreg.KEY_WOW64_32KEY)
        value, _ = winreg.QueryValueEx(key, "")
        winreg.CloseKey(key)
        return str(value).strip().strip('"')
    except OSError:
        return None


def _file_version(path):
    if not path or not os.path.isfile(path):
        return None
    try:
        from ctypes import wintypes
        version = ctypes.WinDLL("version")
        dummy = wintypes.DWORD(0)
        size = version.GetFileVersionInfoSizeW(path, ctypes.byref(dummy))
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not version.GetFileVersionInfoW(path, 0, size, buf):
            return None
        ptr = ctypes.c_void_p()
        length = wintypes.UINT(0)
        if not version.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return None
        class VS_FIXEDFILEINFO(ctypes.Structure):
            _fields_ = [("dwSignature", wintypes.DWORD),
                        ("dwStrucVersion", wintypes.DWORD),
                        ("dwFileVersionMS", wintypes.DWORD),
                        ("dwFileVersionLS", wintypes.DWORD),
                        ("dwProductVersionMS", wintypes.DWORD),
                        ("dwProductVersionLS", wintypes.DWORD),
                        ("dwFileFlagsMask", wintypes.DWORD),
                        ("dwFileFlags", wintypes.DWORD),
                        ("dwFileOS", wintypes.DWORD),
                        ("dwFileType", wintypes.DWORD),
                        ("dwFileSubtype", wintypes.DWORD),
                        ("dwFileDateMS", wintypes.DWORD),
                        ("dwFileDateLS", wintypes.DWORD)]
        info = ctypes.cast(ptr, ctypes.POINTER(VS_FIXEDFILEINFO)).contents
        return "%d.%d.%d.%d" % (info.dwFileVersionMS >> 16,
                                info.dwFileVersionMS & 0xFFFF,
                                info.dwFileVersionLS >> 16,
                                info.dwFileVersionLS & 0xFFFF)
    except Exception:  # noqa: BLE001
        return None


def _integrity():
    try:
        out = subprocess.run(["whoami", "/groups"], capture_output=True, text=True,
                             timeout=15, errors="replace").stdout
    except Exception as exc:  # noqa: BLE001
        return None, "whoami failed: %s" % exc
    for line in out.splitlines():
        low = line.lower()
        if "mandatory level" in low or "label" in low and "s-" in low:
            if "low mandatory" in low:
                return "low", line.strip()
            if "medium mandatory" in low:
                return "medium", line.strip()
            if "high mandatory" in low:
                return "high", line.strip()
    return "unknown", ""


def _running_images():
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
                             text=True, timeout=20, errors="replace").stdout
    except Exception:  # noqa: BLE001
        return set()
    names = set()
    for line in out.splitlines():
        parts = line.strip().strip('"').split('","')
        if parts:
            names.add(parts[0].lower())
    return names


def doctor(project_path=None, *, spawn_host=True, host_exe=None, check_openif=True):
    checks = []
    exe = _host_exe(host_exe)
    checks.append(_check("python_version", sys.version_info >= (3, 10),
                         "Python %s" % sys.version.split()[0],
                         "install Python 3.10+ (3.13 tested)"))
    if os.name == "nt":
        checks.append(_check("host_exe", os.path.isfile(exe),
                             "host exe: %s" % exe,
                             "run install.ps1 to build/copy bin/Gxw3Host.exe"))
        if os.path.isfile(exe):
            try:
                exe.encode("ascii")
                ascii_ok = True
            except UnicodeEncodeError:
                ascii_ok = False
            checks.append(_check("host_path_ascii", ascii_ok,
                                 "host exe path is %sASCII" % ("" if ascii_ok else "NOT "),
                                 "copy the host to an ASCII path (%LOCALAPPDATA%\\gx3host)"))
            sha = state.sha256_file(exe)
            pin = registry.load_host_pin()
            if pin and pin.get("sha256"):
                checks.append(_check("host_sha_pin", sha.lower() == str(pin["sha256"]).lower(),
                                     "host sha256 %s (pinned %s)" % (sha[:12], str(pin["sha256"])[:12]),
                                     "rebuild/install the host or re-pin with doctor --pin-host"))
            else:
                checks.append(_check("host_sha_pin", True,
                                     "host sha256 %s (no pin yet)" % sha[:12],
                                     "pin it with doctor --pin-host", severity="warning"))
        level, detail = _integrity()
        checks.append(_check("integrity", level != "low",
                             "process integrity: %s" % (level or "unknown"),
                             "run from a medium-integrity shell (gx3ctl.ps1), not a Low sandbox"))
        dll = _com_dll()
        checks.append(_check("gxw3call_dll", bool(dll and os.path.isfile(dll)),
                             "GXW3Call.dll: %s" % (dll or "not registered"),
                             "install GX Works3 (1.130) / register the COM server"))
        gx_version = _file_version(os.path.join(os.path.dirname(dll), "GXW3.exe")) if dll else None
        if gx_version:
            checks.append(_check("gx_works3_version",
                                 gx_version.startswith(EXPECTED_ENGINE_PREFIX),
                                 "GX Works3 %s (expected %s)" % (gx_version, EXPECTED_ENGINE_PREFIX),
                                 "only 1.130.0.1 is verified; other versions stay unverified",
                                 severity="info" if gx_version.startswith(EXPECTED_ENGINE_PREFIX)
                                 else "warning"))
        else:
            checks.append(_check("gx_works3_version", False,
                                 "GX Works3 version not detectable from %s" % dll,
                                 "check the GX Works3 installation", severity="warning"))
        images = _running_images()
        checks.append(_check("gx_running", "gxw3.exe" not in images,
                             "GXW3.exe running: %s" % ("gxw3.exe" in images),
                             "a running user GUI holds project locks; coexistence is E0-tested",
                             severity="warning"))
        checks.append(_check("simulator_window",
                             True,
                             "GX Simulator3 windows visible: %s" % len(simui.simulator_windows()),
                             "", severity="info"))
    else:
        checks.append(_check("platform", False,
                             "this build targets Windows (GX Works3 OpenIF)",
                             "run on Windows", severity="warning"))
    for path in (state.state_dir(), tempfile.gettempdir()):
        try:
            os.makedirs(path, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path, delete=True):
                pass
            ok = True
            message = "writable: %s" % path
        except OSError as exc:
            ok = False
            message = "not writable: %s (%s)" % (path, exc)
        checks.append(_check("state_dir_writable" if path == state.state_dir()
                             else "temp_writable", ok, message,
                             "set GX3_STATE_DIR to a writable local directory"))
    if project_path:
        path = os.path.abspath(project_path)
        checks.append(_check("project_exists", os.path.isfile(path),
                             "project exists: %s" % path, "check the path"))
        if os.path.isfile(path):
            checks.append(_check("project_not_locked", not state.is_file_locked(path),
                                 "project file %s" % ("is locked" if state.is_file_locked(path)
                                                      else "is not locked"),
                                 "close the other GX Works3 session or use a copy",
                                 severity="warning"))
        problems = state.path_problems(path)
        checks.append(_check("project_path_allowed", not problems,
                             "path policy: %s" % ("ok" if not problems else problems[0][1]),
                             "use a local non-OneDrive path"))
    # Host-dependent probes: only when a host is explicitly allowed.  Offline
    # mode (spawn_host=False) never imports/constructs Host or GxWorks3 and
    # never spawns or attaches to a GX process.
    if spawn_host and check_openif and os.name == "nt" and os.path.isfile(exe):
        try:
            from .host import Host
            from .api import GxWorks3
            host = Host(exe=exe, startup_timeout=20)
            try:
                gx = GxWorks3(host=host)
                info = gx.info()
            finally:
                host.close()
            checks.append(_check("host_spawn", True,
                                 "host started; OpenIF %s, %s-bit" % (
                                     info.get("openif_version"), info.get("bits")),
                                 "host spawns a hidden GX Works3 process"))
            checks.append(_check("openif_version",
                                 int(info.get("openif_version") or 0) == EXPECTED_OPENIF,
                                 "OpenIF version %s (expected %s)" % (
                                     info.get("openif_version"), EXPECTED_OPENIF),
                                 "use GX Works3 1.130.0.1", severity="warning"))
            checks.append(_check("host_bits", int(info.get("bits") or 0) == 32,
                                 "host bits: %s" % info.get("bits"),
                                 "host must be x86 (32-bit)"))
        except Exception as exc:  # noqa: BLE001
            checks.append(_check("host_spawn", False, "host failed: %s" % exc,
                                 "check integrity, ASCII path, GX Works3 installation"))
    elif not spawn_host:
        for _name in ("host_spawn", "openif_version", "host_bits"):
            checks.append(_check(_name, True, "skipped (offline mode)",
                                 "", severity="info"))
        # Offline mode also runs the local registry guard (same check as
        # `caps --check`): registry/capabilities.json plus the evidence files.
        # No host is involved.
        problems = registry.check_registry()
        checks.append(_check("registry_check", not problems,
                             "registry and evidence: %s" % (
                                 "ok" if not problems else problems[0]),
                             "fix registry/capabilities.json or registry/evidence; "
                             "run caps --check"))
    failures = [c for c in checks if not c["ok"] and c["severity"] == "error"]
    return {"ok": not failures, "version": VERSION, "checks": checks,
            "summary": {"total": len(checks), "failed": len(failures),
                        "warnings": sum(1 for c in checks
                                        if not c["ok"] and c["severity"] == "warning")}}


def pin_host(host_exe=None):
    exe = _host_exe(host_exe)
    from .errors import PROTOCOL
    return registry.write_host_pin(exe, PROTOCOL)
