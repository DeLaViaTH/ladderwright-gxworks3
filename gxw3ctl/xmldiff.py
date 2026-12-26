"""Noise-free comparison of GX Works3 PLCopen XML exports (U-11).

GX Works3 rewrites timestamps, editor line numbers and constants on every
import/export; a naive byte diff of two exports is full of noise.  This module
strips that noise (timestamps, ``variableLineNumber``, ``interfaceVarsProperties``,
``bodyProperties``, bodyMLD ``step`` numbers), normalizes constants the way GX
Works3 does (``E3600.0`` -> ``E3600``, ``H00E5`` -> ``H0E5``) and sorts labels
inside interface/label sections so that re-ordered labels do not show as a
change.  SDT member order and task/program order are kept: they are semantic.

v2 adds device-comment lists and project-level addData to the object diff, a
per-area summary, an ``--area`` filter and a canonical content hash that is
separate from the raw file sha256.
"""
from __future__ import annotations

import hashlib
import os
import re
import xml.etree.ElementTree as ET

from .validators import MIT_NS, PLCOPEN_NS, read_xml_text

_XHTML = "http://www.w3.org/1999/xhtml"
_NOISE_DATA = {"interfaceVarsProperties", "bodyProperties", "variableLineNumber"}
_NOISE_ATTRS = {"modificationDateTime", "creationDateTime"}
_E_RE = re.compile(r"(?<![A-Za-z0-9_])E([+-]?\d+(?:\.\d+)?)(?![A-Za-z0-9_])")
_H_RE = re.compile(r"(?<![A-Za-z0-9_])H([0-9A-Fa-f]+)(?![A-Za-z0-9_])")

AREAS = ("pous", "comments", "labels", "sdts", "tasks", "settings")


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def normalize_constant(text):
    """Normalize the constants GX Works3 rewrites (REAL ``E`` and hex ``H``)."""

    def _real(match):
        value = match.group(1)
        sign = ""
        if value[:1] in "+-":
            sign = "-" if value[0] == "-" else ""
            value = value[1:]
        if "." in value:
            whole, frac = value.split(".", 1)
            frac = frac.rstrip("0")
            if not frac:
                return "E" + sign + whole
            return "E" + sign + whole + "." + frac
        return "E" + sign + value

    def _hex(match):
        digits = match.group(1).upper()
        stripped = digits.lstrip("0")
        if len(stripped) < len(digits):
            digits = "0" + stripped
        return "H" + digits

    text = _E_RE.sub(_real, text)
    text = _H_RE.sub(_hex, text)
    return text


def normalize_instruction(content):
    """Normalize one bodyMLD instruction for comparison."""
    text = content or ""
    if text.lstrip().startswith(";"):
        return " ".join(text.split())
    text = " ".join(text.split())
    return normalize_constant(text)


def _strip_noise(node):
    for child in list(node):
        name = child.get("name") or ""
        if _local(child.tag) == "data" and name.startswith(MIT_NS) and \
                name[len(MIT_NS):] in _NOISE_DATA:
            node.remove(child)
            continue
        _strip_noise(child)
    for attr in list(node.attrib):
        if attr in _NOISE_ATTRS:
            del node.attrib[attr]
    if _local(node.tag) == "instruction":
        node.attrib.pop("step", None)
        if "content" in node.attrib:
            node.attrib["content"] = normalize_instruction(node.attrib["content"])
    if _local(node.tag) == "html" and node.text:
        node.text = node.text.replace("\r\n", "\n").replace("\r", "\n").rstrip()


def _sort_variables(parent):
    """Sort direct <variable> children by name; leave struct members untouched."""
    variables = [c for c in parent if _local(c.tag) == "variable"]
    if len(variables) < 2:
        return
    ordered = sorted(variables, key=lambda c: (c.get("name") or "").casefold())
    positions = [i for i, c in enumerate(list(parent)) if _local(c.tag) == "variable"]
    for position, variable in zip(positions, ordered):
        parent.remove(variable)
        parent.insert(position, variable)


def _sort_interface_sections(root):
    for node in root.iter():
        tag = _local(node.tag)
        if tag in ("localVars", "inputVars", "outputVars", "inOutVars", "tempVars"):
            _sort_variables(node)


def _parse(text):
    if isinstance(text, ET.Element):
        return text
    text = text.lstrip("\ufeff")
    return ET.fromstring(text)


def canonical_export(text):
    """Return a canonical XML string with GX Works3 noise removed."""
    root = _parse(text)
    root = ET.fromstring(ET.tostring(root, encoding="unicode"))
    _strip_noise(root)
    _sort_interface_sections(root)
    ET.register_namespace("", PLCOPEN_NS)
    ET.register_namespace("xhtml", _XHTML)
    return ET.tostring(root, encoding="unicode")


def canonical_hash(text):
    """Stable content hash (``gxw3.canon/1``) — separate from the file sha256."""
    canonical = canonical_export(text)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _comment_lists(root):
    """Return {list-name: [device-comment canonical strings]}."""
    result = {}
    for node in root.iter():
        if _local(node.tag) != "deviceCommentList":
            continue
        name = node.get("name") or "COMMENT"
        rows = []
        for dev in node:
            if _local(dev.tag) != "device":
                continue
            device = dev.get("name") or ""
            for comment in dev:
                if _local(comment.tag) != "comment":
                    continue
                number = comment.get("number") or "0"
                html = None
                for child in comment.iter():
                    if _local(child.tag) == "html":
                        html = child
                        break
                text = "".join(html.itertext()) if html is not None else ""
                rows.append("%s/%s=%s" % (device, number, text))
        result[name] = rows
    return result


def _objects(text):
    canonical = ET.fromstring(canonical_export(text))
    root = canonical
    result = {}
    for node in root.iter():
        tag = _local(node.tag)
        name = node.get("name")
        if tag == "pou" and name:
            result["pou:" + name] = ET.tostring(node, encoding="unicode")
        elif tag == "dataType" and name:
            result["sdt:" + name] = ET.tostring(node, encoding="unicode")
        elif tag == "resource" and name:
            result["task:" + name] = ET.tostring(node, encoding="unicode")
    global_lists = {}
    for node in root.iter():
        if _local(node.tag) == "globalVars":
            key = "globalVars:" + (node.get("name") or "Global")
            global_lists.setdefault(key, []).append(ET.tostring(node, encoding="unicode"))
    for key, items in global_lists.items():
        result[key] = "".join(items)
    for list_name, rows in _comment_lists(root).items():
        result["commentlist:" + list_name] = "\n".join(rows)
    # project-level addData (plc type, folders, ...): anything under the root
    # <project>/<addData> not already covered.  Device comments are covered by
    # the commentlist entries above.
    for node in root:
        if _local(node.tag) != "addData":
            continue
        for data in node:
            if _local(data.tag) != "data":
                continue
            data_name = data.get("name") or ""
            if not data_name.startswith(MIT_NS):
                continue
            short = data_name[len(MIT_NS):]
            if short in _NOISE_DATA or short == "projectDeviceCommentLists":
                continue
            result["project:" + short] = ET.tostring(data, encoding="unicode")
    return result


def area_of_key(key):
    kind = key.split(":", 1)[0]
    return {"pou": "pous", "commentlist": "comments", "comments": "comments",
            "globalVars": "labels", "label": "labels", "sdt": "sdts",
            "task": "tasks"}.get(kind, "settings")


def diff_exports(before, after, area=None):
    """Compare two exports ignoring noise; returns a summary dict.

    ``before`` / ``after`` are XML text (or paths accepted by ``read_xml_text``).
    Keys of the result: ``equal`` plus sorted ``added`` / ``removed`` /
    ``changed`` lists of ``kind:name`` strings.  ``area`` restricts the
    comparison to ``pous|comments|labels|sdts|tasks|settings``.
    """
    if isinstance(before, str) and os.path.isfile(before):
        before = read_xml_text(before)
    if isinstance(after, str) and os.path.isfile(after):
        after = read_xml_text(after)
    old = _objects(before)
    new = _objects(after)
    if area:
        if area not in AREAS:
            raise ValueError("unknown area: %r" % (area,))
        old = {k: v for k, v in old.items() if area_of_key(k) == area}
        new = {k: v for k, v in new.items() if area_of_key(k) == area}
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    changed = sorted(k for k in set(old) & set(new) if old[k] != new[k])
    return {"equal": not (added or removed or changed),
            "added": added, "removed": removed, "changed": changed}


def section_summary(diff):
    """Count added/removed/changed per area from a diff result."""
    summary = {area: {"added": 0, "removed": 0, "changed": 0} for area in AREAS}
    for action in ("added", "removed", "changed"):
        for key in diff.get(action, []):
            summary[area_of_key(key)][action] += 1
    return summary
