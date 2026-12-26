"""Generate docs/CAPABILITIES.md from registry/capabilities.json (deterministic).

The document is a snapshot of the registry: counts, status meanings and one row
per capability (id, family, status, kind, level, summary title, evidence
receipt).  It is generated so that numbers and ids cannot drift from the
registry by hand; ``tools/check_docs.py`` compares the checked-in file with
this generator's output.

Usage:
    python tools/gen_capabilities.py            write docs/CAPABILITIES.md
    python tools/gen_capabilities.py --check    exit 1 if the file is stale
"""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import registry  # noqa: E402

OUT_REL = "docs/CAPABILITIES.md"
SNAPSHOT_NOTE = "as of 2026-12-26"


def _clean(text):
    return str(text or "").replace("|", "\\|").replace("\n", " ").strip()


def render(root=None):
    """Return the full CAPABILITIES.md text from the registry under *root*."""
    root = os.path.abspath(root or ROOT)
    cap_path = os.path.join(root, "registry", "capabilities.json")
    data = registry.load_registry(cap_path)
    caps = data.get("capabilities") if isinstance(data, dict) else data
    caps = caps or []
    summary = registry.summary(cap_path)
    levels = {}
    for cap in caps:
        levels[cap.get("level", "?")] = levels.get(cap.get("level", "?"), 0) + 1
    by_level = ", ".join("%s %d" % (k, levels[k]) for k in sorted(levels))
    lines = [
        "# CAPABILITIES — capability registry snapshot",
        "",
        "Generated from `registry/capabilities.json` by `tools/gen_capabilities.py`"
        " — **do not edit by hand**; re-run the generator after a registry"
        " change and `tools/check_docs.py` will fail if the file drifts from the"
        " registry.  Counts and rows below are a snapshot %s." % SNAPSHOT_NOTE,
        "",
        "`verified` means a receipt exists under `registry/evidence/` and passes"
        " `gxw3ctl caps --check`; it is team-reviewed evidence under the same"
        " Windows account, not tamper-proof authorization (see"
        " [STATUS.md](STATUS.md) and [PITFALLS.md](PITFALLS.md)).",
        "",
        "## Summary (from the registry)",
        "",
        "| Status | Count | Meaning |",
        "|---|---|---|",
    ]
    meaning = {
        "verified": "receipt + evidence file under `registry/evidence/`, checked by `caps --check`",
        "partial": "implemented and/or exercised, not promoted (no complete receipt/review, or a sub-path is untested)",
        "unverified": "implemented or seeded, not exercised live on this machine",
        "blocked": "policy-hard-off or waiting on a bench/experiment that is not done",
        "planned": "stub/seed only",
    }
    for status in registry.STATUSES:
        lines.append("| %s | %d | %s |" % (
            status, summary["by_status"].get(status, 0), meaning.get(status, "")))
    lines += [
        "",
        "- **Total capabilities:** %d" % summary["total"],
        "- **By kind:** %s" % ", ".join(
            "%s %d" % (k, summary["by_kind"].get(k, 0)) for k in registry.KINDS),
        "- **By level:** %s" % by_level,
        "",
        "## Capabilities",
        "",
        "Rows are in registry order.  The last column is the evidence receipt"
        " recorded in the registry (`—` when none); every `verified` row also has"
        " its evidence file at `registry/evidence/<id>.json`.",
        "",
        "| ID | Family | Status | Kind | Level | Summary | Evidence / receipt |",
        "|---|---|---|---|---|---|---|",
    ]
    for cap in caps:
        ev = cap.get("evidence") or {}
        receipt = ev.get("receipt")
        receipt_cell = "`%s`" % _clean(receipt) if receipt else "—"
        lines.append("| `%s` | %s | %s | %s | %s | %s | %s |" % (
            _clean(cap.get("id")), _clean(cap.get("family")),
            _clean(cap.get("status")), _clean(cap.get("kind")),
            _clean(cap.get("level")), _clean(cap.get("title")), receipt_cell))
    lines += [
        "",
        "## Regenerate / check",
        "",
        "```powershell",
        "& '.venv\\Scripts\\python.exe' tools\\gen_capabilities.py --check",
        "& '.venv\\Scripts\\python.exe' tools\\gen_capabilities.py",
        "& '.venv\\Scripts\\python.exe' tools\\check_docs.py",
        "```",
        "",
        "The machine-readable source is `registry/capabilities.json`;"
        " `gxw3ctl caps --json` prints the same rows, and `gxw3ctl caps --check`"
        " validates the registry and its evidence files.",
        "",
    ]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="gen_capabilities.py")
    parser.add_argument("--check", action="store_true",
                        help="exit 1 when docs/CAPABILITIES.md differs from the generator")
    parser.add_argument("--root", default=None)
    args = parser.parse_args(argv)
    root = os.path.abspath(args.root or ROOT)
    out = os.path.join(root, *OUT_REL.split("/"))
    text = render(root)
    if args.check:
        try:
            with open(out, encoding="utf-8") as handle:
                current = handle.read()
        except OSError as exc:
            print({"ok": False, "problems": ["cannot read %s: %s" % (OUT_REL, exc)]})
            return 1
        if current.replace("\r\n", "\n") != text:
            print({"ok": False, "problems": [OUT_REL + " is stale; run tools/gen_capabilities.py"]})
            return 1
        print({"ok": True, "problems": []})
        return 0
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    print({"ok": True, "written": OUT_REL, "capabilities": len(registry.list_capabilities(
        os.path.join(root, "registry", "capabilities.json")))})
    return 0


if __name__ == "__main__":
    sys.exit(main())
