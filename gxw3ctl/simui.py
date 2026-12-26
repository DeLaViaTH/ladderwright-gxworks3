"""Click the GX Simulator3 window buttons — the *allowed* C5 path (v2.1).

GX Simulator3 exposes SLMP only for iQ-R / iQ-L.  An FX5U project is simulated
by a process with a ``GX Simulator3`` window whose real ``RUN`` / ``STOP`` /
``RESET`` buttons work even while GX Works3 itself runs hidden.  Clicking them
puts ``BM_CLICK`` into the button's message queue — it never minimizes, moves or
resizes any window (C-1 window-layout invariant), and the rect is checked
before/after every click.

Target binding: a click either names an explicit window handle or a process id;
when more than one simulator window matches and no pid was given the call is
refused as ambiguous.  The bound window's title and pid are re-checked before
the click, and the chosen button label must exist, be visible and be enabled.

The module imports on non-Windows hosts: the Win32 binding is created only when
``os.name == "nt"`` and its absence is reported as ``GUI_TARGET_MISMATCH``
rather than an import-time ``AttributeError`` (the offline suite imports this
module everywhere; tests install a fake backend with ``set_backend``).
"""
from __future__ import annotations

import ctypes
import os
import time

from .errors import EXIT_REFUSED, Gx3Error

# The Win32 API surface (``ctypes.WinDLL`` / ``WINFUNCTYPE`` / ``wintypes``) only
# exists on Windows.  The module still imports on other platforms (the test
# suite and the offline helpers import it everywhere); the Win32 backend then
# refuses with a structured GUI_TARGET_MISMATCH error instead of an
# AttributeError, and a fake backend can still be installed with ``set_backend``.
_WIN32 = os.name == "nt"
if _WIN32:
    try:
        import ctypes.wintypes as wt

        _user32 = ctypes.WinDLL("user32", use_last_error=True)
        _EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
        _EnumChildProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    except (ImportError, AttributeError, OSError):
        wt = None
        _user32 = None
        _EnumWindowsProc = None
        _EnumChildProc = None
else:  # pragma: no cover - exercised on Windows with a blocked ctypes
    wt = None
    _user32 = None
    _EnumWindowsProc = None
    _EnumChildProc = None

BM_CLICK = 0x00F5
SIM_TITLE = "GX Simulator3"
BUTTONS = {"run": "RUN", "stop": "STOP", "pause": "PAUSE", "reset": "RESET"}


class SimulatorWindowError(Gx3Error):
    """The GX Simulator3 window or one of its buttons could not be used."""

    def __init__(self, code, message, **kw):
        super().__init__(code, message, stage="gui", exit_code=EXIT_REFUSED, **kw)


def _require_win32():
    if _user32 is None:
        raise SimulatorWindowError(
            "GUI_TARGET_MISMATCH",
            "GX Simulator3 window control requires Windows (user32 is not "
            "available on this platform)")
    return _user32


def _text(hwnd):
    user32 = _require_win32()
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def _class(hwnd):
    user32 = _require_win32()
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _pid(hwnd):
    user32 = _require_win32()
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _rect(hwnd):
    user32 = _require_win32()
    rect = wt.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise SimulatorWindowError("GUI_TARGET_MISMATCH", "GetWindowRect failed")
    return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))


class _Win32Backend:
    name = "win32"

    def top_windows(self):
        user32 = _require_win32()
        found = []

        def callback(hwnd, _lparam):
            found.append(int(hwnd))
            return True

        user32.EnumWindows(_EnumWindowsProc(callback), 0)
        return found

    def title(self, hwnd):
        return _text(hwnd)

    def class_name(self, hwnd):
        return _class(hwnd)

    def pid(self, hwnd):
        return _pid(hwnd)

    def visible(self, hwnd):
        return bool(_require_win32().IsWindowVisible(hwnd))

    def is_window(self, hwnd):
        return bool(_require_win32().IsWindow(hwnd))

    def rect(self, hwnd):
        return _rect(hwnd)

    def children(self, window):
        user32 = _require_win32()
        rows = []

        def callback(hwnd, _lparam):
            rows.append(int(hwnd))
            return True

        user32.EnumChildWindows(window, _EnumChildProc(callback), 0)
        return rows

    def child_info(self, hwnd):
        user32 = _require_win32()
        return {
            "hwnd": int(hwnd),
            "class": _class(hwnd),
            "text": _text(hwnd),
            "enabled": bool(user32.IsWindowEnabled(hwnd)),
            "visible": bool(user32.IsWindowVisible(hwnd)),
        }

    def post_click(self, hwnd):
        return bool(_require_win32().PostMessageW(hwnd, BM_CLICK, 0, 0))


_backend = _Win32Backend()


def set_backend(backend):
    """Replace the Win32 backend (tests); returns the previous backend."""
    global _backend
    previous = _backend
    _backend = backend if backend is not None else _Win32Backend()
    return previous


def get_backend():
    return _backend


# ---------------------------------------------------------------------------
# Window discovery / target binding
# ---------------------------------------------------------------------------
def simulator_windows(expected_pid=None):
    """Visible windows titled ``GX Simulator3`` (optionally of one PID)."""
    found = []
    for hwnd in _backend.top_windows():
        try:
            if not _backend.visible(hwnd):
                continue
            if _backend.title(hwnd) != SIM_TITLE:
                continue
            if expected_pid is not None and _backend.pid(hwnd) != int(expected_pid):
                continue
            found.append(int(hwnd))
        except Exception:  # noqa: BLE001 - window vanished while enumerating
            continue
    return found


def find_simulator_window(timeout=10.0, index=0, expected_pid=None):
    """Wait for a GX Simulator3 window; return its hwnd or None."""
    deadline = time.time() + timeout
    while True:
        windows = simulator_windows(expected_pid=expected_pid)
        if len(windows) > index:
            return windows[index]
        if time.time() > deadline:
            return None
        time.sleep(0.2)


def describe(window):
    return {
        "hwnd": int(window),
        "title": _backend.title(window),
        "class": _backend.class_name(window),
        "pid": _backend.pid(window),
        "rect": list(_backend.rect(window)),
    }


def window_rect(window):
    return _backend.rect(window)


def buttons(window=None, timeout=10.0, expected_pid=None):
    """Current state of the simulator buttons: ``{"RUN": {"enabled": ...}, ...}``."""
    if window is None:
        window = _resolve_window(None, timeout=timeout, expected_pid=expected_pid)
    out = {}
    for child in _backend.children(window):
        row = _backend.child_info(child)
        label = row["text"].replace("&", "").strip().upper()
        if label in ("RUN", "STOP", "PAUSE", "RESET") and \
                row["class"].upper().find("BUTTON") >= 0:
            out[label] = {"hwnd": row["hwnd"], "enabled": row["enabled"],
                          "visible": row["visible"]}
    return out


def _resolve_window(window, *, timeout, expected_pid=None):
    """Bind to exactly one simulator window or refuse."""
    if window is not None:
        hwnd = int(window)
        if not _backend.is_window(hwnd):
            raise SimulatorWindowError("GUI_TARGET_MISMATCH",
                                       "bound simulator window %s no longer exists" % hwnd)
        title = _backend.title(hwnd)
        if title != SIM_TITLE:
            raise SimulatorWindowError("GUI_TARGET_MISMATCH",
                                       "bound window title is %r, not %r" % (title, SIM_TITLE))
        if expected_pid is not None and _backend.pid(hwnd) != int(expected_pid):
            raise SimulatorWindowError("GUI_TARGET_MISMATCH",
                                       "bound window pid %s != expected %s"
                                       % (_backend.pid(hwnd), expected_pid))
        return hwnd
    deadline = time.time() + float(timeout)
    while True:
        windows = simulator_windows(expected_pid=expected_pid)
        if len(windows) == 1:
            return windows[0]
        if len(windows) > 1:
            raise SimulatorWindowError(
                "GUI_TARGET_MISMATCH",
                "ambiguous target: %d GX Simulator3 windows visible; bind one by pid/hwnd"
                % len(windows), details={"windows": windows, "expected_pid": expected_pid})
        if time.time() > deadline:
            raise SimulatorWindowError("GUI_TARGET_MISMATCH",
                                       "GX Simulator3 window not found")
        time.sleep(0.15)


def resolve_window(window=None, timeout=10.0, expected_pid=None):
    """Public wrapper: bind to exactly one simulator window or raise."""
    return _resolve_window(window, timeout=timeout, expected_pid=expected_pid)


def pid_of(window):
    return _backend.pid(int(window))


def click(label, window=None, timeout=10.0, settle=0.3, expected_pid=None):
    """Click a simulator button (RUN / STOP / PAUSE / RESET).

    Binds the target, checks title/pid/button, records the window rect, posts
    ``BM_CLICK`` and verifies that the rect did not change.
    """
    wanted = BUTTONS.get(str(label).strip().lower(), str(label).strip().upper())
    if wanted not in ("RUN", "STOP", "PAUSE", "RESET"):
        raise SimulatorWindowError("GUI_TARGET_MISMATCH", "unknown simulator button: %r" % label)
    win = _resolve_window(window, timeout=timeout, expected_pid=expected_pid)
    before = _backend.rect(win)
    deadline = time.time() + float(timeout)
    last_state = None
    while True:
        state = buttons(win, timeout=0.1)
        last_state = state.get(wanted)
        if last_state is not None and last_state["enabled"] and last_state["visible"]:
            break
        if time.time() > deadline:
            detail = "disabled" if last_state is not None else "not found"
            raise SimulatorWindowError("GUI_BUTTON_UNAVAILABLE",
                                       "simulator button %s %s" % (wanted, detail))
        time.sleep(0.1)
    # re-bind right before posting: the window must still be the same target
    if not _backend.is_window(win) or _backend.title(win) != SIM_TITLE:
        raise SimulatorWindowError("GUI_TARGET_MISMATCH",
                                   "simulator window changed before click")
    if expected_pid is not None and _backend.pid(win) != int(expected_pid):
        raise SimulatorWindowError("GUI_TARGET_MISMATCH", "simulator window pid changed")
    if not _backend.post_click(last_state["hwnd"]):
        raise SimulatorWindowError("GUI_TARGET_MISMATCH",
                                   "PostMessage(BM_CLICK) failed for %s" % wanted)
    time.sleep(settle)
    if _backend.is_window(win):
        after = _backend.rect(win)
        if after != before:
            raise SimulatorWindowError(
                "WINDOW_LAYOUT_VIOLATION",
                "simulator window rect changed after BM_CLICK (%s -> %s); C-1 forbids "
                "resize/move/minimize" % (list(before), list(after)),
                details={"before": list(before), "after": list(after), "action": wanted})
    return last_state["hwnd"]


def run(window=None, timeout=10.0, settle=0.5, expected_pid=None):
    return click("RUN", window=window, timeout=timeout, settle=settle,
                 expected_pid=expected_pid)


def stop(window=None, timeout=10.0, settle=0.5, expected_pid=None):
    return click("STOP", window=window, timeout=timeout, settle=settle,
                 expected_pid=expected_pid)


def reset(window=None, timeout=10.0, settle=1.5, expected_pid=None):
    return click("RESET", window=window, timeout=timeout, settle=settle,
                 expected_pid=expected_pid)
