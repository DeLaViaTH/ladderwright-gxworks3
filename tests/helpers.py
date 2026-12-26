"""Shared helpers for the offline tests."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import authoring, fingerprint, state, xmldiff  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402

FIXTURE_DIR = os.path.join(ROOT, "tests", "fixtures")
FIXTURE = os.path.join(FIXTURE_DIR, "base_ld_fx5u.xml")


def fixture_text():
    return authoring.read_xml(FIXTURE)[0]


def fixture_bytes():
    with open(FIXTURE, "rb") as handle:
        return handle.read()


def temp_state():
    directory = tempfile.mkdtemp(prefix="gxw3_state_")
    os.environ["GX3_STATE_DIR"] = directory
    os.environ.pop("GX3_ATTACH", None)
    return directory


def temp_project(prefix="gxw3_proj_", data=None):
    directory = tempfile.mkdtemp(prefix=prefix)
    path = os.path.join(directory, "project.gx3")
    with open(path, "wb") as handle:
        handle.write(data if data is not None else fixture_bytes())
    return path, directory


def cold_reopen_fake(expected_ok=True):
    """Return a cold_reopen callable compatible with GxWorks3.cold_reopen."""

    def _cold(path, warm_export=None):
        try:
            import zipfile
            if zipfile.is_zipfile(path):
                with zipfile.ZipFile(path) as archive:
                    raw = archive.read("export.xml")
            else:
                raw = open(path, "rb").read()
            text = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8-sig")
            diff = xmldiff.diff_exports(warm_export, text) if warm_export is not None else {"equal": True}
            fp = fingerprint.fingerprint(path)
            _ = fp
            ok = bool(diff["equal"]) and bool(fp.get("ok")) and bool(expected_ok)
            return {"ok": ok, "export_sha256": hashlib.sha256(raw).hexdigest(),
                    "diff": "equal" if diff["equal"] else "different",
                    "canonical_sha256": xmldiff.canonical_hash(text),
                    "diff_summary": {}, "errors": [] if ok else ["fake cold reopen failure"],
                    "fingerprint": fp, "export_text": text}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "errors": [str(exc)], "diff": None}

    return _cold


def make_gx(fake, *, cold_ok=True):
    gx = GxWorks3(host=fake)
    gx.cold_reopen = cold_reopen_fake(cold_ok)
    return gx


def st_pou_payload(name="FB_New", code="LampOut := LampIn;", text=None):
    payload = authoring.build_st_pou_import(text or fixture_text(), [{
        "name": name, "pou_type": "function_block",
        "local_labels": [{"name": "LampIn", "data_type": "BOOL", "class": "VAR_INPUT"},
                         {"name": "LampOut", "data_type": "BOOL", "class": "VAR_OUTPUT"}],
        "st_text": code}])
    return payload


def write_payload(directory, payload, name="payload.xml"):
    path = os.path.join(directory, name)
    with open(path, "wb") as handle:
        handle.write(payload)
    return path


class FakeSimBackend:
    """Fake Win32 backend for simui target-binding/layout tests."""

    def __init__(self, windows=None, *, fail_click=False, rect=None):
        # windows: {hwnd: {"title":..., "pid":..., "rect":..., "children": {hwnd: label}}}
        self.windows = windows or {}
        self.fail_click = fail_click
        self.rects = rect or {}
        self.clicks = []
        self.visible = {h: True for h in self.windows}

    def top_windows(self):
        return list(self.windows)

    def title(self, hwnd):
        hwnd = int(hwnd)
        win = self.windows.get(hwnd)
        if win is not None:
            return win.get("title", "")
        for win in self.windows.values():
            if hwnd in win.get("children", {}):
                return win["children"][hwnd]
        return ""

    def class_name(self, hwnd):
        hwnd = int(hwnd)
        if hwnd in self.windows:
            return "WindowsForms10.Window.8.app"
        return "WindowsForms10.BUTTON.app"

    def pid(self, hwnd):
        hwnd = int(hwnd)
        win = self.windows.get(hwnd)
        if win is not None:
            return win.get("pid", 1000)
        for win in self.windows.values():
            if hwnd in win.get("children", {}):
                return win.get("pid", 1000)
        return 0

    def visible(self, hwnd):
        return self.visible.get(int(hwnd), bool(self.windows.get(int(hwnd))))

    def is_window(self, hwnd):
        hwnd = int(hwnd)
        return hwnd in self.windows or any(hwnd in w.get("children", {})
                                           for w in self.windows.values())

    def rect(self, hwnd):
        return self.rects.get(int(hwnd), (0, 0, 400, 300))

    def children(self, window):
        return list(self.windows.get(int(window), {}).get("children", {}))

    def child_info(self, hwnd):
        label = self.title(hwnd)
        return {"hwnd": int(hwnd), "class": self.class_name(hwnd), "text": label,
                "enabled": True, "visible": True}

    def post_click(self, hwnd):
        if self.fail_click:
            return False
        self.clicks.append(int(hwnd))
        return True


def sim_window(children=None, pid=4242, title="GX Simulator3"):
    return {1: {"title": title, "pid": pid, "rect": (0, 0, 400, 300),
                "children": children if children is not None else
                {10: "STOP", 11: "RUN", 12: "RESET"}}}
