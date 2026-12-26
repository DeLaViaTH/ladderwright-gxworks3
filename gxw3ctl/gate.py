"""Strict-gate helpers: export parsing, expected readback and diff summaries.

The gate never trusts ``rc == 0`` (proposal P1).  Every mutation proves what
changed by re-reading the project (export), comparing the payload's declared
changes with the actual POU/body/label/comment content and checking for no-ops.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from . import authoring, validators, xmldiff


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _parse(text):
    if isinstance(text, ET.Element):
        return text
    return ET.fromstring(str(text).lstrip("\ufeff"))


def pous(text):
    """Return ``{name: {pou_type, language, st, ladder, interface}}``."""
    root = _parse(text)
    result = {}
    for node in root.iter():
        if _local(node.tag) != "pou":
            continue
        name = node.get("name") or ""
        body = None
        for child in node:
            if _local(child.tag) == "body":
                body = child
                break
        st = validators.st_code(node)
        ladder = validators.ladder_instructions(node)
        language = None
        if st is not None:
            language = "st"
        elif ladder or (body is not None and any(
                _local(c.tag) == "LD" for c in body)):
            language = "ladder"
        interface = {}
        for group in node:
            if _local(group.tag) != "interface":
                continue
            for section in group:
                section_name = _local(section.tag)
                if section_name in ("localVars", "inputVars", "outputVars",
                                    "inOutVars", "tempVars"):
                    interface[section_name] = sorted(
                        (v.get("name") or "") for v in section
                        if _local(v.tag) == "variable")
        result[name] = {
            "pou_type": node.get("pouType") or "",
            "language": language,
            "st": st,
            "ladder": ladder,
            "interface": interface,
        }
    return result


def sdt_names(text):
    root = _parse(text)
    return sorted({n.get("name") for n in root.iter()
                   if _local(n.tag) == "dataType" and n.get("name")})


def global_labels(text):
    root = _parse(text)
    result = {}
    for node in root.iter():
        if _local(node.tag) != "globalVars":
            continue
        list_name = node.get("name") or "Global"
        result.setdefault(list_name, set())
        for var in node:
            if _local(var.tag) == "variable" and var.get("name"):
                result[list_name].add(var.get("name"))
    return result


def device_comments(text):
    """Parse ``projectDeviceCommentLists`` -> {device: {number: text}}."""
    root = _parse(text)
    result = {}
    for node in root.iter():
        if _local(node.tag) != "deviceCommentList":
            continue
        lst = node
        for dev in lst:
            if _local(dev.tag) != "device":
                continue
            name = (dev.get("name") or "").upper()
            if not name:
                continue
            comments = result.setdefault(name, {})
            for comment in dev:
                if _local(comment.tag) != "comment":
                    continue
                number = comment.get("number") or "0"
                text_node = None
                for child in comment.iter():
                    if _local(child.tag) == "html":
                        text_node = child
                        break
                comments[number] = "".join(text_node.itertext()) if text_node is not None else ""
    return result


def device_comment_count(text):
    return sum(len(v) for v in device_comments(text).values())


def st_normalize(code):
    if code is None:
        return None
    text = code.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    return "\n".join(lines).strip()


def ladder_normalize(instructions):
    return [xmldiff.normalize_instruction(str(x)) for x in instructions
            if str(x).strip()]


def check_name(name, want, got, ok=None, **extra):
    if ok is None:
        ok = got == want
    row = {"name": name, "want": want, "got": got, "ok": bool(ok), "gating": True}
    row.update(extra)
    return row


def body_check(pou_name, expected_language, expected_value, after_text):
    """One check for a POU's body (st text or ladder list)."""
    pou_map = pous(after_text)
    info = pou_map.get(pou_name)
    if info is None:
        return check_name("pou_%s_present" % pou_name, True, False, False)
    checks = []
    if expected_language == "st":
        got = st_normalize(info.get("st"))
        want = st_normalize(expected_value)
        checks.append(check_name("body_%s_st" % pou_name, want, got))
    elif expected_language == "ladder":
        got = ladder_normalize(info.get("ladder") or [])
        want = ladder_normalize(expected_value or [])
        checks.append(check_name("body_%s_ladder" % pou_name, want, got))
    if not info.get("st") and not (info.get("ladder") or []):
        checks.append(check_name("body_%s_nonempty" % pou_name, True, False, False))
    else:
        checks.append(check_name("body_%s_nonempty" % pou_name, True, True))
    return checks


def presence_checks(spec, after_text):
    """Checks for a change spec ``{pous: [...], sdts: [...], global_labels: [...]}``."""
    checks = []
    pou_map = pous(after_text)
    for spec_pou in spec.get("pous", []) or []:
        name = spec_pou.get("name")
        info = pou_map.get(name)
        checks.append(check_name("pou_%s_present" % name, True, info is not None))
        if info is None:
            continue
        language = spec_pou.get("language")
        if language == "ladder" or spec_pou.get("instructions") is not None:
            checks.extend(body_check(name, "ladder",
                                     spec_pou.get("instructions") or [], after_text))
        elif spec_pou.get("st_text") is not None:
            checks.extend(body_check(name, "st", spec_pou.get("st_text") or "", after_text))
        else:
            nonempty = bool(info.get("st")) or bool(info.get("ladder"))
            checks.append(check_name("body_%s_nonempty" % name, True, nonempty))
        wanted_labels = spec_pou.get("local_labels") or []
        if wanted_labels:
            names = set()
            for section in (info.get("interface") or {}).values():
                names.update(n.casefold() for n in section)
            missing = [l.get("name") for l in wanted_labels
                       if str(l.get("name", "")).casefold() not in names]
            checks.append(check_name("labels_%s_present" % name, [], missing))
    for sdt in spec.get("sdts", []) or []:
        name = sdt.get("name")
        checks.append(check_name("sdt_%s_present" % name, True, name in sdt_names(after_text)))
    globals_now = global_labels(after_text)
    for label in spec.get("global_labels", []) or []:
        list_name = label.get("list", "Global")
        name = label.get("name")
        checks.append(check_name("label_%s_present" % name, True,
                                 name in globals_now.get(list_name, set())))
    return checks


def diff_summary(before_text, after_text):
    """Compact per-area counts plus the raw object-level diff."""
    raw = xmldiff.diff_exports(before_text, after_text)
    summary = {"equal": raw.get("equal"), "added": raw.get("added", []),
               "removed": raw.get("removed", []), "changed": raw.get("changed", [])}
    areas = {"pous": {"added": [], "removed": [], "changed": []},
             "comments": {"added": [], "removed": [], "changed": []},
             "labels": {"added": [], "removed": [], "changed": []},
             "sdts": {"added": [], "removed": [], "changed": []},
             "tasks": {"added": [], "removed": [], "changed": []},
             "settings": {"added": [], "removed": [], "changed": []}}
    for action in ("added", "removed", "changed"):
        for key in raw.get(action, []):
            kind, _, name = key.partition(":")
            area = {"pou": "pous", "comment": "comments", "comments": "comments",
                    "commentlist": "comments", "globalVars": "labels", "label": "labels",
                    "sdt": "sdts", "task": "tasks", "instance": "labels"}.get(kind, "settings")
            areas[area][action].append(name)
    summary["areas"] = {k: {a: len(v) for a, v in area.items()}
                        for k, area in areas.items()}
    summary["changed_areas"] = sorted(k for k, area in areas.items()
                                      if any(area[a] for a in ("added", "removed", "changed")))
    return summary


def first_failed(checks):
    for row in checks:
        if row.get("gating", True) and not row.get("ok"):
            return row
    return None


def checks_ok(checks):
    return bool(checks) and all(c.get("ok", False) for c in checks
                                if c.get("gating", True))


__all__ = ["pous", "sdt_names", "global_labels", "device_comments",
           "device_comment_count", "st_normalize", "ladder_normalize", "body_check",
           "presence_checks", "diff_summary", "first_failed", "checks_ok",
           "check_name", "authoring"]
