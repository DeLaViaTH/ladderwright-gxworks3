"""Live read-only evidence sweep (U-12b): seed-shuffled probes, two passes.

Goal: a capability that passes only when it runs first (or after another probe)
is a state-leak bug.  This is the live counterpart of ``tools/evidence_sweep.py``:
a fixed set of READ-ONLY probes runs in a seed-shuffled order through ONE real
hidden GX Works3 host on a work copy under ``tests/work/live_sweep/<stamp>/``,
the same order is repeated a second time, per-probe results must be identical,
and after every probe the registry, the sample archive and the work copy must
have the same sha256 as before the sweep.

Probes (no mutation, no simulator, no download, no real PLC):

  * ``project.open_readonly``  - open the work copy read-only (one project handle)
  * ``project.info``           - plc_type/flags/pous/global_labels/sdts
  * ``project.pous``           - POU names (contains ProgPou)
  * ``project.read_ladder``    - ladder rows of ProgPou + row digest
  * ``project.export_xml``     - export -> canonical hash + validator counts
  * ``validators.export``      - validators.validate_export on the live export
  * ``xmldiff.export``         - canonical hash + self diff of the live export
  * ``comments.model``         - device-comment model on the live export
  * ``gx3file.reader``         - offline .gx3 reader summary of the work copy
  * ``gx3.fingerprint``        - offline fingerprint of the work copy
  * ``policy.classify``        - C-level table (read-only classification)
  * ``caps.registry_check``    - registry/capabilities.json consistency
  * ``receipts.validation``    - receipt schema check (constructed + a real one)

The run record is receipt-shaped (``receipts.new_receipt``) and carries the
seed, the shuffled order and both passes; its outcome is ``committed`` only
when ``same_order_identical``, ``leak_free`` and ``all_probes_ok`` are all true,
otherwise ``rejected``.  Nothing is promoted: the registry is never edited.

Run live via ``gx3ctl.ps1`` with ``GX3CTL_ENTRY=tools\\live_evidence_sweep.py``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import (fingerprint, policy, receipts, registry, state, validators,
                     xmldiff)  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.host import Host  # noqa: E402
from gxw3ctl import host as host_module  # noqa: E402
from gxw3ctl.gx3file import Gx3Reader  # noqa: E402
from gxw3ctl.model import comments as comment_model  # noqa: E402

RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_sweep", RUN)
COPY = os.path.join(WORK, "project.gx3")
RESULTS = os.path.join(WORK, "results.json")
SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
REGISTRY = os.path.join(ROOT, "registry", "capabilities.json")
REAL_RECEIPT = os.path.join(ROOT, "docs", "experiments", "receipts",
                            "E0-save-20261226T080011Z-a332bc.json")
POU = "ProgPou"
ENGINE = "GX Works3 1.130.0.1 / FX5U (hidden host, read-only copy)"


def _digest(path):
    return state.sha256_file(path) if os.path.isfile(path) else None


def _json_sha(value):
    payload = json.dumps(value, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class LiveContext:
    """One host / one read-only project handle; export cached per pass."""

    def __init__(self, gx, copy, copy_sha_before):
        self.gx = gx
        self.copy = copy
        self.copy_sha_before = copy_sha_before
        self.opened = False
        self._project = None
        self._export = None
        self._validation_report = None
        self._diff = None
        self._canonical = None
        self.last_flags = None
        self.open_error = None

    def project(self):
        if self._project is None:
            try:
                project = self.gx.open(self.copy, readonly=True)
            except Exception as exc:  # noqa: BLE001
                self.open_error = "%s: %s" % (type(exc).__name__, str(exc)[:400])
                raise
            self._project = project
            self.opened = True
        return self._project

    def flags(self):
        flags = self.project().flags()
        self.last_flags = flags
        return flags

    def export(self):
        if self._export is None:
            text = self.project().export_xml_text()
            if not isinstance(text, str) or not text.strip():
                raise ValueError("export produced no XML text")
            self._export = text
        return self._export

    def validation_report(self):
        if self._validation_report is None:
            self._validation_report = validators.validate_export(self.export())
        return self._validation_report

    def export_meta(self):
        """Raw export stats kept OUT of the compared probe results (noise)."""
        return {"chars": len(self._export or "")}

    def reset_pass(self):
        self._export = None
        self._validation_report = None
        self._diff = None
        self._canonical = None

    def close(self):
        if self._project is not None:
            try:
                self._project.close()
            except Exception:  # noqa: BLE001
                pass
            self._project = None


# ---------------------------------------------------------------------------
# Probes.  Every probe returns a JSON-serialisable dict with ``ok``; results
# must be identical across the two same-order passes (so no timestamps, no raw
# export bytes, no absolute temp paths).
# ---------------------------------------------------------------------------
def _probe_open_readonly(ctx):
    project = ctx.project()
    flags = ctx.flags()
    sha = _digest(ctx.copy)
    return {
        "ok": bool(ctx.opened) and bool(getattr(project, "readonly", False))
              and isinstance(flags, dict)
              and {"compiled", "modified"} <= set(flags)
              and sha == ctx.copy_sha_before,
        "readonly": bool(getattr(project, "readonly", False)),
        "flags": {"compiled": bool(flags.get("compiled")),
                  "modified": bool(flags.get("modified"))},
        "flags_keys": sorted(flags),
        "project_id_type": type(getattr(project, "id", None)).__name__,
        "copy_sha256": sha,
    }


def _probe_info(ctx):
    info = ctx.project().info()
    pous = info.get("pous") if isinstance(info, dict) else None
    return {
        "ok": isinstance(info, dict) and {"plc_type", "flags", "pous",
                                          "global_labels", "sdts"} <= set(info)
              and isinstance(pous, list) and bool(pous),
        "keys": sorted(info) if isinstance(info, dict) else [],
        "plc_type": info.get("plc_type") if isinstance(info, dict) else None,
        "pou_names": sorted(str(name) for name in (pous or [])),
        "global_label_count": len((info or {}).get("global_labels") or []),
        "sdt_count": len((info or {}).get("sdts") or []),
    }


def _probe_pous(ctx):
    names = ctx.project().pous()
    names = [str(name) for name in (names or [])]
    return {"ok": isinstance(names, list) and bool(names) and POU in names,
            "pous": sorted(names)}


def _probe_read_ladder(ctx):
    rows = list(ctx.project().read_ladder(POU) or [])
    return {"ok": len(rows) > 0, "pou": POU, "rows": len(rows),
            "rows_sha256": _json_sha(rows),
            "first": rows[:3], "last": rows[-2:]}


def _probe_export_xml(ctx):
    text = ctx.export()
    report = ctx.validation_report()
    canonical = xmldiff.canonical_export(text)
    return {"ok": bool(text) and bool(report.get("ok"))
                  and int(report.get("errors") or 0) == 0,
            "canonical_sha256": hash_text(canonical),
            "canonical_chars": len(canonical),
            "validators": {"ok": bool(report.get("ok")),
                           "errors": int(report.get("errors") or 0),
                           "warnings": int(report.get("warnings") or 0),
                           "findings": len(report.get("findings") or [])}}


def hash_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _probe_validators(ctx):
    report = ctx.validation_report()
    findings = report.get("findings") or []
    return {"ok": bool(report.get("ok")) and int(report.get("errors") or 0) == 0,
            "errors": int(report.get("errors") or 0),
            "warnings": int(report.get("warnings") or 0),
            "findings": len(findings),
            "codes": sorted(set(str(f.get("code")) for f in findings)),
            "severities": {sev: sum(1 for f in findings
                                    if f.get("severity") == sev)
                           for sev in ("error", "warning", "info")}}


def _probe_xmldiff(ctx):
    text = ctx.export()
    first = xmldiff.canonical_hash(text)
    second = xmldiff.canonical_hash(text)
    diff = xmldiff.diff_exports(text, text)
    return {"ok": first == second and len(first) == 64 and bool(diff.get("equal"))
                  and not diff.get("added") and not diff.get("removed")
                  and not diff.get("changed"),
            "canonical_sha256": first,
            "self_diff_equal": bool(diff.get("equal")),
            "added": len(diff.get("added") or []),
            "removed": len(diff.get("removed") or []),
            "changed": len(diff.get("changed") or []),
            "section_summary": xmldiff.section_summary(diff)}


def _probe_comments(ctx):
    text = ctx.export()
    flat = comment_model.flat_comments(text)
    parsed = comment_model.parse_comments(text)
    devices = sorted(flat)
    return {"ok": len(flat) > 0
                  and comment_model.device_problem("Z0") is not None
                  and comment_model.device_problem("D100") is None
                  and comment_model.device_problem("D100Z0") is not None,
            "devices": len(flat),
            "comment_numbers": sum(len(numbers) for numbers in parsed.values()),
            "sample": [{"device": device, "text": flat[device]}
                       for device in devices[:5]]}


def _probe_reader(ctx):
    with Gx3Reader(ctx.copy) as reader:
        summary = reader.summary()
        programs = reader.programs()
        labels = reader.labels()
        comments = reader.device_comments()
    config = summary.get("config") or {}
    return {"ok": config.get("unit") == "FX5U"
                  and int(summary.get("members") or 0) > 50
                  and summary.get("sha256") == ctx.copy_sha_before
                  and len(programs.get("blocks") or []) > 0
                  and len(labels.get("rows") or []) > 0
                  and int(comments.get("comments") or 0) > 0,
            "schema": summary.get("schema"),
            "unit": config.get("unit"), "unit_id": config.get("unit_id"),
            "title": config.get("title"),
            "members": summary.get("members"),
            "sha256": summary.get("sha256"),
            "db_counts": {key: summary.get(key) for key in
                          ("_DC.db", "LabelData.db", "_LDDB.db", "_STDB.db")},
            "program_blocks": len(programs.get("blocks") or []),
            "label_rows": len(labels.get("rows") or []),
            "device_comments": int(comments.get("comments") or 0)}


def _probe_fingerprint(ctx):
    summary = fingerprint.fingerprint_summary(fingerprint.fingerprint(ctx.copy))
    return {"ok": bool(summary.get("ok"))
                  and summary.get("sha256") == ctx.copy_sha_before,
            "level": summary.get("level"),
            "sha256": summary.get("sha256"),
            "unit": summary.get("unit"),
            "title": summary.get("title"),
            "progress_errors": summary.get("progress_errors"),
            "progress_warnings": summary.get("progress_warnings")}


def _probe_policy(_ctx):
    expected = {"upload_project": "C4", "download": "C3", "write_devices": "C3",
                "publish": "C2", "restore": "C2", "save": "C1",
                "export_xml": "C0", "read_ladder": "C0"}
    levels = {name: policy.classify(name).level for name in sorted(expected)}
    return {"ok": levels == expected, "levels": levels}


def _probe_registry(_ctx):
    problems = registry.check_registry()
    return {"ok": not problems, "problems": len(problems),
            "summary": registry.summary()}


def _probe_receipts(_ctx):
    dummy = receipts.new_receipt(
        run_id="probe", op="evidence_sweep", level="C0",
        target={"project_path": None, "canonical_path": None,
                "mode": "readonly", "kind": "probe"},
        before={}, after={}, payload={"kind": "probe"},
        checks=[receipts.make_check("probe", True, True)],
        validations=receipts.summarize_validations(None), diff_summary={},
        steps=[{"name": "probe", "level": "C0", "decision": "allowed",
                "rc": 0, "ok": True}],
        outcome="committed", leave_state={"modified": False, "compiled": "unknown"})
    constructed = receipts.validate_receipt(dummy)
    empty = receipts.validate_receipt({})
    real = []
    if os.path.isfile(REAL_RECEIPT):
        real = receipts.validate_receipt(state.read_json(REAL_RECEIPT))
    return {"ok": constructed == [] and len(empty) >= 5 and real == [],
            "constructed_problems": constructed,
            "empty_problem_count": len(empty),
            "real_receipt": os.path.basename(REAL_RECEIPT),
            "real_problems": real}


PROBES = {
    "project.open_readonly": _probe_open_readonly,
    "project.info": _probe_info,
    "project.pous": _probe_pous,
    "project.read_ladder": _probe_read_ladder,
    "project.export_xml": _probe_export_xml,
    "validators.export": _probe_validators,
    "xmldiff.export": _probe_xmldiff,
    "comments.model": _probe_comments,
    "gx3file.reader": _probe_reader,
    "gx3.fingerprint": _probe_fingerprint,
    "policy.classify": _probe_policy,
    "caps.registry_check": _probe_registry,
    "receipts.validation": _probe_receipts,
}


def _alive_images():
    """Image names currently running (informational cleanup sweep)."""
    import subprocess
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=20,
                             errors="replace").stdout
    except Exception:  # noqa: BLE001
        return []
    names = []
    for line in out.splitlines():
        parts = line.strip().strip('"').split('","')
        if parts and parts[0].lower() in ("gxw3.exe", "gxw3host.exe"):
            names.append(parts[0])
    return names


def sweep(seed=None):
    os.makedirs(WORK, exist_ok=True)
    if not os.path.isfile(SAMPLE):
        raise SystemExit("sample archive missing: %s" % SAMPLE)
    seed = int(seed) if seed is not None else random.SystemRandom().randrange(1, 2 ** 31)
    shutil.copy2(SAMPLE, COPY)
    before = {"registry_sha256": _digest(REGISTRY),
              "sample_sha256": _digest(SAMPLE),
              "work_copy_sha256": _digest(COPY)}
    names = sorted(PROBES)
    random.Random(seed).shuffle(names)
    results = {"ts": state.now_iso(), "engine": ENGINE,
               "script": "live_evidence_sweep.py", "run": RUN, "work": WORK,
               "source": SAMPLE, "copy": COPY, "seed": seed,
               "sorted_order": sorted(PROBES), "order": list(names),
               "before": dict(before), "passes": [], "receipt": None,
               "limits": "read-only probes through one hidden host on a work copy; "
                         "no mutation, no simulator, no download, no real PLC; "
                         "no capability status is changed (no auto-promotion)"}
    state.write_json(RESULTS, results)
    host = Host(use_env_port=False, log=os.path.join(WORK, "host.log"))
    gx = GxWorks3(host=host)
    host_pid = getattr(host, "pid", None)
    ctx = LiveContext(gx, COPY, before["work_copy_sha256"])
    runs = []
    try:
        for pass_no in (1, 2):
            ctx.reset_pass()
            pass_results = {}
            leaks = []
            pass_start = state.now_iso()
            for name in names:
                try:
                    out = PROBES[name](ctx)
                except Exception as exc:  # noqa: BLE001 - a probe failure is a result
                    out = {"ok": False, "error": "%s: %s" % (type(exc).__name__,
                                                             str(exc)[:400])}
                pass_results[name] = out
                current = {"registry_sha256": _digest(REGISTRY),
                           "sample_sha256": _digest(SAMPLE),
                           "work_copy_sha256": _digest(COPY)}
                for key in ("registry_sha256", "sample_sha256", "work_copy_sha256"):
                    if current[key] != before[key]:
                        leaks.append("%s changed after %s" % (key, name))
                state.write_json(RESULTS, results)
            runs.append({"pass": pass_no, "order": list(names),
                         "started_at": pass_start, "finished_at": state.now_iso(),
                         "results": pass_results, "leaks": leaks,
                         "export_chars": ctx.export_meta()["chars"]})
    finally:
        ctx.close()
        try:
            host.close()
        except Exception:  # noqa: BLE001
            pass
    children = list(getattr(host, "gx_children", []) or [])
    exited = host._proc.poll() is not None if getattr(host, "_proc", None) else True
    alive_children = [{"pid": pid, "name": name} for pid, name in children
                      if host_module._pid_alive(pid)]
    after = {"registry_sha256": _digest(REGISTRY),
             "sample_sha256": _digest(SAMPLE),
             "work_copy_sha256": _digest(COPY)}
    post_leaks = ["%s changed after cleanup" % key for key in before
                  if after[key] != before[key]]
    cleanup = {"host_pid": host_pid, "host_exited": bool(exited),
               "gx_children": [{"pid": pid, "name": name} for pid, name in children],
               "gx_children_alive": alive_children,
               "copy_locked": state.is_file_locked(COPY),
               "invoked_via_gx3ctl": bool(os.environ.get("GXW3HOST_PORT")),
               "running_images": sorted(set(_alive_images())),
               "post_cleanup_leaks": post_leaks}
    cleanup_ok = (bool(exited) and not alive_children
                  and not cleanup["copy_locked"] and not post_leaks)
    first_results = runs[0]["results"]
    second_results = runs[1]["results"] if len(runs) > 1 else {}
    same_order = (json.dumps(first_results, sort_keys=True, ensure_ascii=False)
                  == json.dumps(second_results, sort_keys=True, ensure_ascii=False))
    all_runs_leaks = [leak for run in runs for leak in run["leaks"]]
    leak_free = not all_runs_leaks and not post_leaks
    all_ok = all(bool(out.get("ok")) for out in first_results.values())
    outcome = "committed" if (same_order and leak_free and all_ok) else "rejected"
    report = ctx._validation_report
    validations = receipts.summarize_validations(report)
    diff_summary = {}
    xmldiff_out = first_results.get("xmldiff.export") or {}
    if xmldiff_out.get("ok"):
        diff_summary = {"canonical_sha256": xmldiff_out.get("canonical_sha256"),
                        "self_diff_equal": xmldiff_out.get("self_diff_equal"),
                        "added": xmldiff_out.get("added"),
                        "removed": xmldiff_out.get("removed"),
                        "changed": xmldiff_out.get("changed")}
    flags = ctx.last_flags or {}
    leave_state = {"modified": bool(flags.get("modified")) if flags else False,
                   "compiled": bool(flags.get("compiled")) if flags
                               else "unknown"}
    run_id = state.new_run_id()
    run_path = state.run_dir(run_id)
    os.makedirs(run_path, exist_ok=True)
    checks = [
        receipts.make_check("same_order_identical", True, same_order),
        receipts.make_check("leak_free", True, leak_free),
        receipts.make_check("all_probes_ok", True, all_ok),
        receipts.make_check("cleanup_ok", True, bool(cleanup_ok), gating=False),
    ]
    steps = [{"name": "pass%d" % run["pass"], "level": "C0",
              "decision": "allowed", "rc": 0,
              "ok": not run["leaks"] and all(
                  bool(out.get("ok")) for out in run["results"].values())}
             for run in runs]
    steps.append({"name": "host_stop_cleanup", "level": "C0",
                  "decision": "allowed", "rc": 0, "ok": bool(cleanup_ok)})
    receipt = receipts.new_receipt(
        run_id=run_id, op="evidence_sweep", level="C0",
        target={"project_path": COPY, "canonical_path": state.canonical_path(COPY),
                "mode": "readonly", "kind": "live-readonly"},
        before=before, after=after,
        payload={"kind": "live-readonly-sweep", "sha256": None, "bytes": 0},
        checks=checks, validations=validations, diff_summary=diff_summary,
        steps=steps, outcome=outcome, leave_state=leave_state,
        extra={"seed": seed, "order": list(names), "passes": runs,
               "source": SAMPLE, "work_copy": COPY,
               "cleanup": cleanup,
               "validation_report": {"ok": bool((report or {}).get("ok")),
                                     "errors": int((report or {}).get("errors") or 0),
                                     "warnings": int((report or {}).get("warnings") or 0),
                                     "findings": len((report or {}).get("findings") or [])},
               "promotion": "none: no registry/capabilities.json change, no auto-promotion",
               "note": "read-only live probes through one hidden host on a work copy; "
                       "no capability is promoted by this run"})
    receipt_path = receipts.write_receipt(run_path, receipt)
    results.update({
        "finished": state.now_iso(), "order": list(names), "seed": seed,
        "passes": runs, "after": after,
        "same_order_identical": same_order, "all_probes_ok": all_ok,
        "leak_free": leak_free, "leaks": all_runs_leaks,
        "cleanup": cleanup, "cleanup_ok": bool(cleanup_ok),
        "outcome": outcome, "receipt": receipt_path, "run_id": run_id,
        "validations": validations, "diff_summary": diff_summary,
        "leave_state": leave_state,
        "probe_summary": {name: bool(out.get("ok"))
                          for name, out in first_results.items()},
    })
    state.write_json(RESULTS, results)
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(prog="live_evidence_sweep.py")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    result = sweep(args.seed)
    summary = {key: result.get(key) for key in
               ("run", "seed", "order", "same_order_identical", "leak_free",
                "all_probes_ok", "cleanup_ok", "outcome", "receipt", "run_id",
                "probe_summary")}
    summary["results"] = RESULTS
    print(json.dumps(summary, ensure_ascii=False,
                     indent=2 if args.json else None))
    return 0 if result["outcome"] == "committed" else 1


if __name__ == "__main__":
    sys.exit(main())
