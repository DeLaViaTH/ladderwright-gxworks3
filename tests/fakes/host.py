"""In-memory fake host for offline gate/policy tests.

The fake keeps a project XML text, records every host op, and applies import
payloads by merging their POUs/SDTs/global labels/device comments into that
text.  ``export_xml`` writes the current text to the requested path and
``save`` writes it to the project file, so file sha/backup/cold-reopen logic in
the pipeline can be exercised without GX Works3.
"""
from __future__ import annotations

import copy
import os
import xml.etree.ElementTree as ET

from gxw3ctl.host import HostError

PLCOPEN = "http://www.plcopen.org/xml/tc6_0201"
MIT = "http://www.mitsubishielectric.com/xml/"
XHTML = "http://www.w3.org/1999/xhtml"


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _decode(raw):
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16"), "utf-16"
    return raw.decode("utf-8-sig"), "utf-8"


def write_fake_gx3(path, export_text):
    """Write a minimal .gx3-shaped ZIP carrying Config/Progress/export.xml."""
    import zipfile
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "!!Config.xml",
            '<?xml version="1.0" encoding="utf-8"?><Project>'
            '<Config Unit="FX5U" UnitId="528" Title="fake" /></Project>')
        archive.writestr("ConvertData/Progress.txt",
                         "Convert End  Error: 0, Warning: 0, End Time: 2026/01/01")
        archive.writestr("export.xml", export_text.encode("utf-16"))


def merge_export(export_text, payload_text):
    """Merge the objects of an import payload into a project export."""
    ET.register_namespace("", PLCOPEN)
    ET.register_namespace("xhtml", XHTML)
    root = ET.fromstring(export_text.lstrip("\ufeff"))
    payload = ET.fromstring(payload_text.lstrip("\ufeff"))
    types = next((c for c in root if _local(c.tag) == "types"), None)
    if types is None:
        types = ET.SubElement(root, "{%s}types" % PLCOPEN)
    pous_node = next((c for c in types if _local(c.tag) == "pous"), None)
    if pous_node is None:
        pous_node = ET.SubElement(types, "{%s}pous" % PLCOPEN)
    for pou in payload.iter():
        if _local(pou.tag) == "pou" and pou.get("name"):
            for old in list(pous_node):
                if _local(old.tag) == "pou" and old.get("name") == pou.get("name"):
                    pous_node.remove(old)
            pous_node.append(copy.deepcopy(pou))
    sdt_parent = next((c for c in types if _local(c.tag) == "dataTypes"), None)
    if sdt_parent is None:
        sdt_parent = ET.SubElement(types, "{%s}dataTypes" % PLCOPEN)
    for sdt in payload.iter():
        if _local(sdt.tag) == "dataType" and sdt.get("name"):
            for old in list(sdt_parent):
                if _local(old.tag) == "dataType" and old.get("name") == sdt.get("name"):
                    sdt_parent.remove(old)
            sdt_parent.append(copy.deepcopy(sdt))
    # global labels
    instances = next((c for c in root if _local(c.tag) == "instances"), None)
    if instances is not None:
        config = None
        for node in instances.iter():
            if _local(node.tag) == "configuration":
                config = node
                break
        if config is not None:
            for gv in payload.iter():
                if _local(gv.tag) != "globalVars":
                    continue
                name = gv.get("name") or "Global"
                target = None
                for node in config:
                    if _local(node.tag) == "globalVars" and (node.get("name") or "Global") == name:
                        target = node
                        break
                if target is None:
                    target = ET.SubElement(config, "{%s}globalVars" % PLCOPEN,
                                           {"name": name})
                for var in gv:
                    if _local(var.tag) != "variable":
                        continue
                    for old in list(target):
                        if _local(old.tag) == "variable" and old.get("name") == var.get("name"):
                            target.remove(old)
                    target.append(copy.deepcopy(var))
    # device comment lists (whole-list replacement like GX Works3)
    payload_comments = None
    for data in payload.iter():
        if _local(data.tag) == "data" and (data.get("name") or "").endswith(
                "projectDeviceCommentLists"):
            payload_comments = copy.deepcopy(data)
    if payload_comments is not None:
        root_add = next((c for c in root if _local(c.tag) == "addData"), None)
        if root_add is None:
            root_add = ET.SubElement(root, "{%s}addData" % PLCOPEN)
        for old in list(root_add):
            if _local(old.tag) == "data" and (old.get("name") or "").endswith(
                    "projectDeviceCommentLists"):
                root_add.remove(old)
        root_add.append(payload_comments)
    # folder declarations
    for data in payload.iter():
        if _local(data.tag) == "data" and (data.get("name") or "").endswith("projectFolders"):
            root_add = next((c for c in root if _local(c.tag) == "addData"), None)
            if root_add is None:
                root_add = ET.SubElement(root, "{%s}addData" % PLCOPEN)
            found = None
            for old in list(root_add):
                if _local(old.tag) == "data" and (old.get("name") or "").endswith("projectFolders"):
                    found = old
                    break
            if found is None:
                root_add.append(copy.deepcopy(data))
            else:
                folders = next((c for c in data if _local(c.tag) == "projectFolders"), None)
                target = next((c for c in found if _local(c.tag) == "projectFolders"), None)
                if folders is not None and target is not None:
                    for folder in folders:
                        if _local(folder.tag) == "folder":
                            if not any(_local(x.tag) == "folder" and x.get("name") == folder.get("name")
                                       for x in target):
                                target.append(copy.deepcopy(folder))
    return ET.tostring(root, encoding="unicode")


class FakeHost:
    def __init__(self, export_text, project_path=None, *, import_errors=0,
                 rebuild_errors=0, rebuild_warnings=0, check_warnings=0, build_errors=0,
                 import_transform=merge_export, simulate=False, save_fails=False,
                 start_simulating=False):
        self.export_text = export_text
        self.project_path = project_path
        self.import_errors = int(import_errors)
        self.rebuild_errors = int(rebuild_errors)
        self.rebuild_warnings = int(rebuild_warnings)
        self.check_warnings = int(check_warnings)
        self.build_errors = int(build_errors)
        self.import_transform = import_transform
        self.simulate = simulate
        self.save_fails = save_fails
        self.sim = bool(start_simulating)
        self.calls = []
        self.modified = False
        self.compiled = True
        self.save_count = 0
        self.run_status = 0
        self.mode = 0
        self.written_values = {}
        self.host_sha256 = None
        self.pid = None
        self.exe = None

    # -- helpers -----------------------------------------------------------
    def ops(self, name=None):
        if name is None:
            return [c["op"] for c in self.calls]
        return [c for c in self.calls if c["op"] == name]

    def _apply_payload(self, path):
        raw = open(path, "rb").read()
        payload_text, _ = _decode(raw)
        before = self.export_text
        if self.import_transform is not None:
            self.export_text = self.import_transform(before, payload_text)
        self.modified = self.export_text != before

    def _write_export(self, path):
        with open(path, "w", encoding="utf-16", newline="") as handle:
            handle.write(self.export_text)

    # -- host API ----------------------------------------------------------
    def call(self, op, timeout=None, **fields):
        response = self._respond(op, fields)
        return {"ok": True, "rc": 0, "hr": 0, "data": response}

    def check(self, op, allow=(), timeout=None, **fields):
        self.calls.append({"op": op, **{k: v for k, v in fields.items()
                                        if k != "path"}})
        if op == "info":
            return {"openif_version": 35, "dll": "fake", "bits": 32}
        if op == "open":
            self.calls[-1]["path"] = fields.get("path")
            return {"id": "p1", "readonly": bool(fields.get("readonly", False))}
        if op == "attach":
            self.calls[-1]["path"] = fields.get("path")
            return {"id": "p1", "readonly": 0}
        if op == "create":
            return {"id": "p1", "readonly": 0}
        if op == "close":
            return {"attached": False, "detached": False}
        if op == "flags":
            return {"compiled": self.compiled, "modified": self.modified}
        if op == "plc_type":
            return {"name": "FX5U"}
        if op == "pous":
            return [p.get("name") for p in ET.fromstring(
                self.export_text.lstrip("\ufeff")).iter()
                if _local(p.tag) == "pou"]
        if op == "global_labels":
            return []
        if op == "sdts":
            return []
        if op == "export_xml":
            self._write_export(fields["path"])
            return {"errors": 0}
        if op == "import_xml":
            path = fields["path"]
            self.calls[-1]["path"] = path
            if self.import_errors:
                return {"errors": self.import_errors}
            self._apply_payload(path)
            return {"errors": 0}
        if op == "rebuild":
            return {"errors": self.rebuild_errors, "warnings": self.rebuild_warnings,
                    "check_warnings": self.check_warnings}
        if op == "build":
            return {"errors": self.build_errors, "warnings": 0, "check_warnings": 0}
        if op == "save":
            self.save_count += 1
            if self.save_fails:
                raise HostError("host exited during save")
            self.modified = False
            if self.project_path:
                write_fake_gx3(self.project_path, self.export_text)
            return {}
        if op == "sim_state":
            return {"status": 1 if self.sim else 0}
        if op == "is_online":
            return {"online": self.sim, "simulation": self.sim, "plc_type": "FX5U"}
        if op == "online_open":
            return {}
        if op == "download_files":
            return {"files": [{"name": "prog", "file_type": 5, "drive_no": 4, "size": 10},
                              {"name": "memcard", "file_type": 11, "drive_no": 2, "size": 1}]}
        if op == "download":
            return {}
        if op == "upload":
            return {"files": 1}
        if op == "write_devices":
            self.written = dict(fields)
            for key in ("bits", "words", "dwords", "qwords"):
                self.written_values.update(fields.get(key) or {})
            return {"open": 0, "run": 0, "close": 0}
        if op == "read_devices_run":
            bits = fields.get("bits") or []
            words = fields.get("words") or []
            dwords = fields.get("dwords") or []
            qwords = fields.get("qwords") or []
            data = {
                "bits": [int(self.written_values.get(name, 1)) for name in bits],
                "words": [int(self.written_values.get(name, 0)) for name in words],
                "dwords": [int(self.written_values.get(name, 0)) for name in dwords],
                "qwords": [int(self.written_values.get(name, 0)) for name in qwords],
                "open": 0, "run": 0, "close": 0}
            return data
        if op == "read_devices":
            return {"values": [0 for _ in fields.get("devices", [])]}
        if op == "sim_start":
            return {"session_status": 1, "session_checked": True}
        if op == "sim_stop":
            self.sim = False
            return {}
        if op == "rename_object":
            return {}
        if op == "delete_object":
            return {}
        if op == "save_as":
            return {}
        if op == "error_message":
            return {"message": "fake"}
        if op == "verify":
            return {}
        if op == "hardware_config_fxv":
            return {"slots": [{"slot": 0}]}
        if op == "hardware_config":
            return {"bases": []}
        if op == "export_plc_format":
            return {}
        if op == "import_plc_format":
            return {}
        if op == "monitor_read":
            return {}
        if op == "plc_mode":
            return {"mode": self.mode}
        if op == "plc_run_status":
            # matches host/Gxw3Host.cs PlcRunStatus: data {"status": <int>}
            return {"status": self.run_status}
        if op == "online_close":
            return {}
        if op == "logon":
            return {}
        if op == "set_run_status":
            return {}
        if op == "set_status_mode":
            return {}
        if op == "upload_project":
            return {}
        raise AssertionError("fake host has no handler for op %r" % op)

    def _respond(self, op, fields):
        # raw call path (status(), sim_start on Project uses host.call)
        if op == "sim_start":
            self.calls.append({"op": "sim_start"})
            self.sim = True
            return {"session_status": 1, "session_checked": True}
        if op == "ping":
            return {"pid": 1}
        return self.check(op, **fields)

    def close(self):
        pass
