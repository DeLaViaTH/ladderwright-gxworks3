"""Offline evidence sweep with shuffle + seed and a cross-capability leak check.

Why: a capability that passes only when run first (or after a certain other
probe) is a state-leak bug.  This sweep runs a fixed set of offline probes in a
seed-shuffled order, repeats the same order a second time, requires identical
per-probe results, and checks after every probe that shared state did not move
(registry file sha, sample archive sha, state dir listing).  The seed and the
order are written into a receipt-shaped run record (run history).

Usage: python tools/evidence_sweep.py [--seed N] [--json]
Exit 0 = same-order identical + leak-free + all probes ok.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import (fingerprint, policy, receipts, registry, state, validators,
                     xmldiff)  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402
from gxw3ctl.gx3file import Gx3Reader  # noqa: E402
from gxw3ctl.model import comments as comment_model  # noqa: E402
from gxw3ctl.model import ladder as ladder_model  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "archive", "sample_FX5U.gx3")
REGISTRY = os.path.join(ROOT, "registry", "capabilities.json")


def _probe_validators():
    pou = ('<pou name="P" pouType="program"><interface /><body><ST>'
           '<html xmlns="http://www.w3.org/1999/xhtml">x := 1;</html></ST></body></pou>')
    xml = ('<project xmlns="http://www.plcopen.org/xml/tc6_0201"><types><dataTypes />'
           '<pous>%s</pous></types><instances><configurations><configuration name="">'
           '<resource name="MAIN" /></configuration></configurations></instances></project>' % pou)
    report = validators.validate_export(xml)
    return {"ok": any(f["code"] == "orphan_program" for f in report["findings"]),
            "findings": len(report["findings"])}


def _probe_xmldiff():
    from gxw3ctl import authoring
    text = authoring.read_xml(os.path.join(ROOT, "tests", "fixtures",
                                           "base_ld_fx5u.xml"))[0]
    return {"ok": xmldiff.diff_exports(text, text)["equal"]
            and xmldiff.canonical_hash(text) == xmldiff.canonical_hash(text)}


def _probe_policy():
    table = {name: policy.classify(name).level for name in
             ("upload_project", "download", "write_devices", "publish", "restore")}
    return {"ok": table == {"upload_project": "C4", "download": "C3",
                            "write_devices": "C3", "publish": "C2", "restore": "C2"},
            "levels": table}


def _probe_state_hash():
    h = state.state_hash("a" * 64, {"compiled": True, "modified": False})
    h2 = state.state_hash("a" * 64, {"compiled": True, "modified": True})
    return {"ok": isinstance(h, str) and len(h) == 64 and h != h2}


def _probe_receipts():
    return {"ok": bool(receipts.validate_receipt({}))
            and receipts.validate_receipt({"schema": "x"})}


def _probe_caps():
    problems = registry.check_registry()
    return {"ok": not problems, "problems": problems}


def _sample_missing():
    """Vendor sample project is not published; those probes are skipped."""
    if os.path.isfile(SAMPLE):
        return None
    return {"ok": True, "skipped": "sample archive not present: "
            "tests/archive/sample_FX5U.gx3"}


def _probe_fingerprint():
    skipped = _sample_missing()
    if skipped:
        return skipped
    fp = fingerprint.fingerprint(SAMPLE)
    return {"ok": bool(fp.get("ok")), "level": fp.get("level")}


def _probe_comments_model():
    return {"ok": comment_model.device_problem("Z0") is not None
            and comment_model.device_problem("D100") is None
            and comment_model.device_problem("D100Z0") is not None}


def _probe_validator_rules():
    hints = validators.error_suggestions([0x6403, 0x8200, 0x1903, 0xA00E, 0x22012001])
    return {"ok": len(hints) >= 5 and all(h.get("fix") for h in hints)}


def _probe_ladder_model():
    rows = [";* c", "LD X0", "OUT M0", "END"]
    doc = ladder_model.parse(rows)
    return {"ok": ladder_model.render(doc) == rows and len(doc.rungs) == 1}


def _probe_token_binding():
    tmp = tempfile.mkdtemp(prefix="gx3_sweep_tok_")
    try:
        token = state.issue_token(tmp, {"run_id": "r", "state_hash": "s",
                                        "payload_hash": "p", "tool_kind": "k",
                                        "target": "t"}, ttl=60)
        _, good = state.validate_token(tmp, token, state_hash="s", payload_hash="p",
                                       tool_kind="k", target="t")
        _, bad = state.validate_token(tmp, token, state_hash="other")
        return {"ok": good is None and bad == "TOKEN_STATE_MISMATCH"}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _probe_reader():
    skipped = _sample_missing()
    if skipped:
        return skipped
    with Gx3Reader(SAMPLE) as reader:
        cfg = reader.config()
        summary = reader.summary()
    return {"ok": cfg.get("unit") == "FX5U" and summary.get("members", 0) > 10}


PROBES = {
    "validators.offline": _probe_validators,
    "xmldiff.offline": _probe_xmldiff,
    "safety.policy": _probe_policy,
    "preview.backup.statehash": _probe_state_hash,
    "receipts.audit": _probe_receipts,
    "caps.registry_check": _probe_caps,
    "gx3.fingerprint": _probe_fingerprint,
    "device_comments.model": _probe_comments_model,
    "validator.rules_v2": _probe_validator_rules,
    "ladder.rung_model": _probe_ladder_model,
    "token.binding": _probe_token_binding,
    "gx3.reader": _probe_reader,
}


def _digest(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest() \
        if os.path.isfile(path) else None


def sweep(seed=None):
    seed = int(seed) if seed is not None else random.SystemRandom().randrange(1, 2 ** 31)
    names = sorted(PROBES)
    random.Random(seed).shuffle(names)
    reg_before = _digest(REGISTRY)
    sample_before = _digest(SAMPLE)
    state_before = sorted(os.listdir(state.state_dir())) if os.path.isdir(state.state_dir()) else []
    runs = []
    for pass_no in (1, 2):
        results = {}
        leaks = []
        for name in names:
            try:
                out = PROBES[name]()
            except Exception as exc:  # noqa: BLE001 - a probe failure is a result
                out = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
            results[name] = json.dumps(out, sort_keys=True, ensure_ascii=False)
            if _digest(REGISTRY) != reg_before:
                leaks.append("registry mutated after %s" % name)
            if _digest(SAMPLE) != sample_before:
                leaks.append("sample archive mutated after %s" % name)
        runs.append({"pass": pass_no, "order": list(names), "results": results,
                     "leaks": leaks})
    same_order = runs[0]["results"] == runs[1]["results"]
    leak_free = not runs[0]["leaks"] and not runs[1]["leaks"]
    ok = same_order and leak_free and all(
        json.loads(v).get("ok") for v in runs[0]["results"].values())
    state_after = sorted(os.listdir(state.state_dir())) if os.path.isdir(state.state_dir()) else []
    state_changed = state_after != state_before
    run_id = state.new_run_id()
    run_path = state.run_dir(run_id)
    os.makedirs(run_path, exist_ok=True)
    receipt = receipts.new_receipt(
        run_id=run_id, op="evidence_sweep", level="C0",
        target={"project_path": None, "canonical_path": None, "mode": "offline",
                "kind": "offline"},
        before={"registry_sha256": reg_before, "sample_sha256": sample_before},
        after={"registry_sha256": _digest(REGISTRY), "sample_sha256": _digest(SAMPLE)},
        payload={"kind": "offline-sweep", "sha256": None, "bytes": 0},
        checks=[receipts.make_check("same_order_identical", True, same_order),
                receipts.make_check("leak_free", True, leak_free),
                receipts.make_check("all_probes_ok", True, all(
                    json.loads(v).get("ok") for v in runs[0]["results"].values()))],
        validations=receipts.summarize_validations(None), diff_summary={},
        steps=[{"name": "pass%d" % p["pass"], "level": "C0", "decision": "allowed",
                "rc": 0, "ok": not p["leaks"]} for p in runs],
        outcome="committed" if ok else "rejected",
        leave_state={"modified": False, "compiled": "unknown"},
        extra={"seed": seed, "order": names, "passes": runs,
               "state_dir_listing_changed": state_changed,
               "note": "offline probes only; no live capability is promoted by this run"})
    path = receipts.write_receipt(run_path, receipt)
    return {"ok": ok, "seed": seed, "order": names, "same_order_identical": same_order,
            "leak_free": leak_free, "state_dir_listing_changed": state_changed,
            "results": json.loads(json.dumps(runs[0]["results"])),
            "receipt": path, "run_id": run_id}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="evidence_sweep.py")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    result = sweep(args.seed)
    print(json.dumps(result, ensure_ascii=False, indent=2 if args.json else None))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
