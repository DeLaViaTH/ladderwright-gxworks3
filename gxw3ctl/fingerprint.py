"""Minimal read-only offline `.gx3` fingerprint (U-00 / U-01 / U-15 seed).

The `.gx3` is a ZIP archive.  This module reads only:

* the member listing;
* ``!!Config.xml`` (unit, unit id, title — regex/ElementTree attributes);
* ``ConvertData/Progress.txt`` (last convert summary: errors / warnings);
* ``*_STDB.db`` presence, count, per-file size and sha256.

It never writes to the archive and never needs GX Works3.  When the archive is
not a recognizable `.gx3` the caller gets ``ok=False`` and a structured reason;
if only Progress.txt parses the level is downgraded to ``progress_only``.
"""
from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
import zipfile

from .errors import Gx3Error

FINGERPRINT_SCHEMA = "gx3.fingerprint/1"
CONFIG_NAMES = ("!!Config.xml", "Config.xml")
PROGRESS_NAME = "ConvertData/Progress.txt"

_SUMMARY_RE = re.compile(
    r"Convert\s+End\s+Error:\s*(\d+)\s*,\s*Warning:\s*(\d+)", re.I)
_PAIR_RE = re.compile(r"Error:\s*(\d+)\s*,\s*Warning:\s*(\d+)", re.I)


def _read_config(zf):
    for name in CONFIG_NAMES:
        try:
            raw = zf.read(name)
        except KeyError:
            continue
        try:
            text = raw.decode("utf-8-sig", errors="replace")
            root = ET.fromstring(text)
            for node in root.iter():
                if node.tag.rsplit("}", 1)[-1] == "Config":
                    return {
                        "ok": True,
                        "member": name,
                        "unit": node.get("Unit"),
                        "unit_id": node.get("UnitId"),
                        "title": node.get("Title"),
                        "archive_type": node.get("ArchiveType"),
                    }
        except (ET.ParseError, ValueError):
            match = re.search(r"<Config\b([^>]*)>", raw.decode("utf-8-sig", errors="replace"))
            if match:
                attrs = dict(re.findall(r"(\w+)\s*=\s*\"([^\"]*)\"", match.group(1)))
                return {
                    "ok": True,
                    "member": name,
                    "unit": attrs.get("Unit"),
                    "unit_id": attrs.get("UnitId"),
                    "title": attrs.get("Title"),
                    "archive_type": attrs.get("ArchiveType"),
                }
        return {"ok": False, "member": name, "error": "Config.xml has no Config element"}
    return {"ok": False, "member": None, "error": "!!Config.xml missing"}


def _read_progress(zf):
    try:
        raw = zf.read(PROGRESS_NAME)
    except KeyError:
        return {"ok": False, "member": None, "error": "ConvertData/Progress.txt missing"}
    text = raw.decode("utf-8-sig", errors="replace")
    summary = None
    for match in _SUMMARY_RE.finditer(text):
        summary = match
    if summary:
        errors, warnings = int(summary.group(1)), int(summary.group(2))
    else:
        pair = None
        for match in _PAIR_RE.finditer(text):
            pair = match
        if pair:
            errors, warnings = int(pair.group(1)), int(pair.group(2))
        else:
            errors, warnings = None, None
    stages = [line.strip() for line in text.splitlines()
              if "Checking program" in line or "Converting program" in line]
    return {
        "ok": errors is not None,
        "member": PROGRESS_NAME,
        "errors": errors,
        "warnings": warnings,
        "stages": len(stages),
        "stage_names": stages[:20],
        "size": len(raw),
    }


def _stdb(zf, names):
    rows = []
    for name in sorted(names):
        if not name.endswith("_STDB.db"):
            continue
        data = zf.read(name)
        rows.append({"name": name, "size": len(data),
                     "sha256": hashlib.sha256(data).hexdigest()})
    return {"count": len(rows), "files": rows}


def fingerprint(path):
    """Return a deterministic fingerprint dict for a `.gx3` file."""
    path = str(path)
    result = {
        "schema": FINGERPRINT_SCHEMA,
        "path": path,
        "level": "none",
        "ok": False,
        "zip_ok": False,
        "config": None,
        "progress": None,
        "stdb": {"count": 0, "files": []},
        "members": 0,
        "problems": [],
    }
    try:
        with open(path, "rb") as handle:
            result["sha256"] = hashlib.sha256(handle.read()).hexdigest()
            result["size"] = os_size(path)
    except OSError as exc:
        result["problems"].append("cannot read file: %s" % exc)
        return result
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        result["problems"].append("not a ZIP archive: %s" % exc)
        return result
    with zf:
        try:
            names = zf.namelist()
        except Exception as exc:  # noqa: BLE001 - corrupt central directory
            result["problems"].append("cannot list archive: %s" % exc)
            return result
        result["zip_ok"] = True
        result["members"] = len(names)
        config = _read_config(zf)
        progress = _read_progress(zf)
        try:
            stdb = _stdb(zf, names)
        except Exception as exc:  # noqa: BLE001 - corrupt member
            result["problems"].append("cannot read *_STDB.db: %s" % exc)
            stdb = {"count": 0, "files": []}
        result["config"] = config
        result["progress"] = progress
        result["stdb"] = stdb
        if config.get("ok") and progress.get("ok"):
            result["level"] = "zip_config_progress_stdb"
            result["ok"] = True
        elif config.get("ok"):
            # Live 1.130 observation (E0): a project saved by GX Works3 may have
            # !!Config.xml and *_STDB.db but no ConvertData/Progress.txt.
            result["level"] = "zip_config_stdb"
            result["ok"] = True
            result["problems"].append("Progress.txt missing; fingerprint is config+STDB only")
        elif progress.get("ok"):
            result["level"] = "progress_only"
            result["ok"] = True
            result["problems"].append("Config.xml unreadable; fingerprint is progress-only")
        else:
            result["problems"].append("neither Config.xml nor Progress.txt could be parsed")
    return result


def os_size(path):
    import os
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def fingerprint_digest(fp):
    """Short stable digest of the fingerprint payload (without the file hash)."""
    import json
    subset = {k: fp.get(k) for k in ("schema", "level", "config", "progress", "stdb")}
    return hashlib.sha256(json.dumps(subset, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def fingerprint_summary(fp):
    progress = fp.get("progress") or {}
    config = fp.get("config") or {}
    return {
        "ok": bool(fp.get("ok")),
        "level": fp.get("level"),
        "sha256": fp.get("sha256"),
        "unit": config.get("unit"),
        "unit_id": config.get("unit_id"),
        "title": config.get("title"),
        "progress_errors": progress.get("errors"),
        "progress_warnings": progress.get("warnings"),
        "stdb_count": (fp.get("stdb") or {}).get("count"),
    }


def assert_fingerprint(fp, *, required=True):
    if not fp or not fp.get("ok"):
        if required:
            raise Gx3Error("OFFLINE_FINGERPRINT_FAILED",
                           "offline .gx3 fingerprint failed: %s"
                           % "; ".join((fp or {}).get("problems") or ["unknown"]),
                           details={"fingerprint": fp})
    return fp
