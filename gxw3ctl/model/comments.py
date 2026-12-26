"""Device comments as a first-class model (U-10, D-06 full-list merge).

The GX Works3 XML import of ``projectDeviceCommentLists`` replaces the *whole*
comment list, so the default is: read the existing list, merge
``keep_existing + override + explicit remove``, and send the full list back.
Readback verifies every expected entry; an existing entry that disappears is a
failure (``COMMENT_ENTRY_LOST``).  Z / index-register devices are rejected
before any host call (``DEVICE_NOT_COMMENTABLE``).
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from .. import gate
from ..authoring import stable_header_copy
from ..errors import EXIT_REFUSED, Gx3Error
from ..validators import MIT_NS, PLCOPEN_NS

_XHTML = "http://www.w3.org/1999/xhtml"
_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_DEVICE_RE = re.compile(r"^[A-Za-z]{1,3}[0-9A-Fa-f]+(?:[.][0-9A-Fa-f]+)?$")
_INDEX_RE = re.compile(r"[A-Za-z]{1,3}[0-9A-Fa-f]+Z[0-9A-Fa-f]+$", re.I)
_COMMENT_DEVICE_RE = re.compile(r"^(X|Y|M|L|B|F|S|SM|SB|D|W|R|SD|SW|T|C|ST|TS|TC|TN|CS|CC|CN)", re.I)
DEFAULT_COMMENT_NUMBER = "7"


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def parse_comments(text):
    """Return ``{device: {number: text}}`` from an export."""
    return gate.device_comments(text)


def flat_comments(text):
    """Return ``{device: text}`` using the default comment number (7)."""
    parsed = gate.device_comments(text)
    out = {}
    for device, numbers in parsed.items():
        if DEFAULT_COMMENT_NUMBER in numbers:
            out[device] = numbers[DEFAULT_COMMENT_NUMBER]
        elif numbers:
            out[device] = next(iter(numbers.values()))
    return out


def device_problem(device):
    name = str(device).strip().upper()
    if not name or not _DEVICE_RE.match(name):
        return "not a device name"
    if name.startswith("Z") or name.startswith("ZR"):
        return "Z / index registers cannot carry a device comment"
    if _INDEX_RE.match(name):
        return "indexed device (Z modifier) cannot carry a device comment"
    if not _COMMENT_DEVICE_RE.match(name):
        return "device family does not support comments"
    return None


def check_devices(devices):
    problems = []
    for device in devices:
        why = device_problem(device)
        if why:
            problems.append({"device": str(device), "reason": why})
    if problems:
        raise Gx3Error("DEVICE_NOT_COMMENTABLE",
                       "device comment refused for: %s" % ", ".join(
                           "%s (%s)" % (p["device"], p["reason"]) for p in problems),
                       stage="validate", exit_code=EXIT_REFUSED,
                       details={"problems": problems})


def merge_comments(text, changes, remove=(), keep_existing=True):
    """Merge device comments and return the ledger + merged dict.

    ``changes`` maps device -> text (number 7) or device -> {number: text}.
    ``remove`` lists devices to delete explicitly (only listed devices go).
    """
    before = parse_comments(text)
    changes = changes or {}
    remove = {str(d).strip().upper() for d in (remove or ())}
    check_devices(list(changes.keys()) + list(remove))
    merged = {}
    if keep_existing:
        for device, numbers in before.items():
            merged[device.upper()] = dict(numbers)
    added, changed, removed = [], [], []
    for device, value in changes.items():
        key = str(device).strip().upper()
        numbers = value if isinstance(value, dict) else {DEFAULT_COMMENT_NUMBER: str(value)}
        numbers = {str(k): str(v) for k, v in numbers.items()}
        if key not in merged:
            added.append(key)
        elif merged[key] != numbers:
            changed.append(key)
        merged[key] = numbers
    for device in sorted(remove):
        if device in merged:
            removed.append(device)
            del merged[device]
    return {
        "comments": {k: v for k, v in sorted(merged.items())},
        "before": before,
        "added": sorted(added),
        "removed": sorted(removed),
        "changed": sorted(changed),
        "count_before": sum(len(v) for v in before.values()),
        "count_after": sum(len(v) for v in merged.values()),
        "keep_existing": bool(keep_existing),
    }


def comments_import_payload(text, comments):
    """Build the UTF-16 import payload carrying the FULL comment list."""
    original = ET.fromstring(str(text).lstrip("\ufeff"))
    ET.register_namespace("", PLCOPEN_NS)
    ET.register_namespace("xhtml", _XHTML)
    root = ET.Element("{%s}project" % PLCOPEN_NS)
    header = original.find("{%s}fileHeader" % PLCOPEN_NS)
    content = original.find("{%s}contentHeader" % PLCOPEN_NS)
    if header is not None:
        root.append(stable_header_copy(header, content))
    if content is not None:
        root.append(content)
    types = ET.SubElement(root, "{%s}types" % PLCOPEN_NS)
    ET.SubElement(types, "{%s}dataTypes" % PLCOPEN_NS)
    ET.SubElement(types, "{%s}pous" % PLCOPEN_NS)
    instances = ET.SubElement(root, "{%s}instances" % PLCOPEN_NS)
    configs = ET.SubElement(instances, "{%s}configurations" % PLCOPEN_NS)
    ET.SubElement(configs, "{%s}configuration" % PLCOPEN_NS, {"name": ""})
    add_data = ET.SubElement(root, "{%s}addData" % PLCOPEN_NS)
    wrapper = ET.SubElement(add_data, "{%s}data" % PLCOPEN_NS, {
        "name": MIT_NS + "projectDeviceCommentLists",
        "handleUnknown": "implementation"})
    lists = ET.SubElement(wrapper, "{%s}projectDeviceCommentLists" % PLCOPEN_NS)
    comment_list = ET.SubElement(lists, "{%s}deviceCommentList" % PLCOPEN_NS, {
        "name": "COMMENT", "isCommon": "true"})
    for device in sorted(comments):
        numbers = comments[device]
        dev_node = ET.SubElement(comment_list, "{%s}device" % PLCOPEN_NS,
                                 {"name": device})
        for number in sorted(numbers, key=lambda x: int(x) if str(x).isdigit() else 99):
            comment = ET.SubElement(dev_node, "{%s}comment" % PLCOPEN_NS,
                                    {"number": str(number)})
            html = ET.SubElement(comment, "{%s}html" % _XHTML, {_SPACE: "preserve"})
            html.text = str(numbers[number])
    return ET.tostring(root, encoding="utf-16", xml_declaration=True)


def verify_comments(before_text, after_text, merged):
    """Checks: exact readback of the merged list + no lost existing entry."""
    after = parse_comments(after_text)
    expected = {k.upper(): {str(n): str(v) for n, v in nums.items()}
                for k, nums in merged["comments"].items()}
    checks = [gate.check_name("comments_readback", expected, after)]
    lost = []
    for device in merged["before"]:
        if device.upper() in merged["removed"]:
            continue
        expected_entry = merged["comments"].get(device.upper())
        now = after.get(device.upper())
        if expected_entry is None or now is None:
            lost.append(device)
            continue
        if any(str(now.get(str(n))) != str(v)
               for n, v in expected_entry.items()):
            lost.append(device)
    checks.append(gate.check_name("comments_no_entry_lost", [], sorted(lost)))
    checks.append(gate.check_name("comments_count", merged["count_after"],
                                  sum(len(v) for v in after.values())))
    return checks
