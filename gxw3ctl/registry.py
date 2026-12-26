"""Capability registry, evidence checks and host pinning (U-12a / U-12b).

The registry is JSON (no PyYAML) at ``registry/capabilities.json`` with
per-capability evidence files under ``registry/evidence/<id>.json``.  A
``verified`` capability must have a real evidence file whose receipt exists and
matches the recorded sha256/run_id/engine/cpu/target/date, an evidence level of
at least L2 (L4 + cold_reopen for write capabilities), and the evidence must
match the capability itself.  Nothing here is tamper-proof: the same account
can edit both files (proposal §3.7).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess

from . import state

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REGISTRY_DIR = os.path.join(ROOT, "registry")
CAPABILITIES_PATH = os.path.join(REGISTRY_DIR, "capabilities.json")
EVIDENCE_DIR = os.path.join(REGISTRY_DIR, "evidence")
HOST_PIN_PATH = os.path.join(REGISTRY_DIR, "host.json")
DECISIONS_PATH = os.path.join(REGISTRY_DIR, "decisions.json")
DECISION_IDS = ("E0b", "E0d")

STATUSES = ("verified", "partial", "unverified", "blocked", "planned")
KINDS = ("operation", "probe", "negative", "scenario")
LEVELS = ("L1", "L2", "L3", "L4")
WRITE_FAMILIES = {"project", "authoring", "ladder", "st", "comments", "devices",
                  "sim", "transfer", "object"}
READ_ONLY_FAMILIES = {"host", "read", "analysis", "offline", "session"}


def capabilities_path(path=None):
    return path or os.environ.get("GX3_REGISTRY") or CAPABILITIES_PATH


def load_registry(path=None):
    with open(capabilities_path(path), encoding="utf-8") as handle:
        return json.load(handle)


def _sha256(path):
    return state.sha256_file(path)


def current_commit():
    """Return the checkout's HEAD commit, or None when this is not a git tree."""
    try:
        out = subprocess.run(["git", "-C", ROOT, "rev-parse", "HEAD"],
                             capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    sha = (out.stdout or "").strip()
    return sha if re.fullmatch(r"[0-9a-f]{40}", sha) else None


def _commit_exists(sha):
    """True/False when git can answer; None when history is unavailable (no git or shallow)."""
    if not os.path.isdir(os.path.join(ROOT, ".git")):
        return None
    try:
        out = subprocess.run(["git", "-C", ROOT, "cat-file", "-e", sha + "^{commit}"],
                             capture_output=True, text=True, timeout=10, check=False)
        if out.returncode == 0:
            return True
        shallow = subprocess.run(
            ["git", "-C", ROOT, "rev-parse", "--is-shallow-repository"],
            capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if (shallow.stdout or "").strip() == "true":
        return None
    return False


def _is_write_cap(cap):
    family = str(cap.get("family", "")).lower()
    if family in WRITE_FAMILIES:
        return True
    if family in READ_ONLY_FAMILIES:
        return False
    return bool(cap.get("write"))


def check_registry(path=None, evidence_dir=None):
    """Validate the registry and open every evidence file. Returns problems."""
    cap_path = capabilities_path(path)
    evidence_dir = evidence_dir or EVIDENCE_DIR
    problems = []
    try:
        data = load_registry(cap_path)
    except (OSError, ValueError) as exc:
        return ["cannot load registry: %s" % exc]
    caps = data.get("capabilities") if isinstance(data, dict) else data
    if not isinstance(caps, list) or not caps:
        return ["registry has no capabilities list"]
    ids = set()
    for index, cap in enumerate(caps):
        where = "capabilities[%d]" % index
        if not isinstance(cap, dict):
            problems.append("%s is not an object" % where)
            continue
        cap_id = str(cap.get("id") or "")
        if not cap_id:
            problems.append("%s missing id" % where)
            continue
        if cap_id in ids:
            problems.append("duplicate id: %s" % cap_id)
        ids.add(cap_id)
        status = cap.get("status")
        if status not in STATUSES:
            problems.append("%s: unknown status %r" % (cap_id, status))
            continue
        kind = cap.get("kind")
        if kind not in KINDS:
            problems.append("%s: unknown kind %r" % (cap_id, kind))
        if kind != "operation" and status == "verified":
            problems.append("%s: kind %s cannot be verified as an operation"
                            % (cap_id, kind))
        if not cap.get("checks"):
            problems.append("%s: checks must be a non-empty list" % cap_id)
        level = cap.get("level")
        if level not in LEVELS:
            problems.append("%s: unknown level %r" % (cap_id, level))
        if status == "verified":
            if level == "L1":
                problems.append("%s: verified with L1 evidence is not allowed" % cap_id)
            if _is_write_cap(cap) and level != "L4":
                problems.append("%s: write capability verified without L4 (cold reopen)"
                                % cap_id)
            evidence_file = os.path.join(evidence_dir, cap_id + ".json")
            if not os.path.isfile(evidence_file):
                problems.append("%s: verified without registry/evidence/%s.json"
                                % (cap_id, cap_id))
                continue
            problems.extend(check_evidence_file(cap_id, evidence_file, cap))
    return problems


def check_evidence_file(cap_id, evidence_file, cap=None, project_root=None):
    problems = []
    try:
        with open(evidence_file, encoding="utf-8") as handle:
            ev = json.load(handle)
    except (OSError, ValueError) as exc:
        return ["%s: evidence file unreadable: %s" % (cap_id, exc)]
    for field in ("cap_id", "run_id", "engine", "cpu", "target", "date",
                  "receipt_path", "receipt_sha256", "artifact_sha256", "level",
                  "reviewer", "outcome"):
        if field not in ev or ev.get(field) in (None, ""):
            problems.append("%s: evidence missing %s" % (cap_id, field))
    if "commit_sha" not in ev:
        problems.append("%s: evidence missing commit_sha (null is allowed only for "
                        "pre-git evidence)" % cap_id)
    elif ev.get("commit_sha"):
        sha = str(ev.get("commit_sha"))
        if not re.fullmatch(r"[0-9a-f]{7,40}", sha):
            problems.append("%s: evidence commit_sha is not a git SHA: %r" % (cap_id, sha))
        elif _commit_exists(sha) is False:
            problems.append("%s: evidence commit_sha %s is not in this repository's history"
                            % (cap_id, sha))
    if ev.get("cap_id") != cap_id:
        problems.append("%s: evidence cap_id is %r" % (cap_id, ev.get("cap_id")))
    receipt_path = ev.get("receipt_path")
    if receipt_path:
        root = project_root or os.path.dirname(os.path.dirname(evidence_file))
        candidates = [receipt_path]
        if not os.path.isabs(receipt_path):
            candidates = [os.path.join(ROOT, receipt_path), os.path.join(root, receipt_path)]
        found = next((p for p in candidates if os.path.isfile(p)), None)
        if not found:
            problems.append("%s: evidence receipt not found: %s" % (cap_id, receipt_path))
        else:
            try:
                actual = _sha256(found)
            except OSError as exc:
                actual = None
                problems.append("%s: receipt unreadable: %s" % (cap_id, exc))
            if actual and ev.get("receipt_sha256") and actual != ev.get("receipt_sha256"):
                problems.append("%s: evidence receipt sha256 mismatch" % cap_id)
    artifact = ev.get("artifact_path")
    if ev.get("artifact_sha256") and artifact:
        candidates = [artifact] if os.path.isabs(artifact) else [
            os.path.join(ROOT, artifact), os.path.join(os.path.dirname(evidence_file), artifact)]
        found = next((p for p in candidates if os.path.isfile(p)), None)
        if not found:
            problems.append("%s: evidence artifact not found: %s" % (cap_id, artifact))
        elif _sha256(found) != ev.get("artifact_sha256"):
            problems.append("%s: evidence artifact sha256 mismatch" % cap_id)
    if cap is not None:
        for field in ("engine", "cpu", "target"):
            want = (cap.get("conditions") or {}).get(field)
            have = ev.get(field)
            if want and have and str(want).lower() not in str(have).lower() and \
                    str(have).lower() not in str(want).lower():
                problems.append("%s: evidence %s=%r does not match capability %r"
                                % (cap_id, field, have, want))
        if cap.get("status") == "verified" and ev.get("outcome") != "committed":
            problems.append("%s: evidence outcome is %r, not committed"
                            % (cap_id, ev.get("outcome")))
        receipt_rel = ev.get("receipt_path")
        if receipt_rel:
            root = project_root or os.path.dirname(os.path.dirname(evidence_file))
            candidates = [receipt_rel] if os.path.isabs(receipt_rel) else [
                os.path.join(ROOT, receipt_rel), os.path.join(root, receipt_rel)]
            found = next((p for p in candidates if os.path.isfile(p)), None)
            if found:
                try:
                    with open(found, encoding="utf-8") as handle:
                        receipt = json.load(handle)
                    if receipt.get("run_id") != ev.get("run_id"):
                        problems.append("%s: evidence run_id does not match the receipt"
                                        % cap_id)
                    if receipt.get("outcome") != ev.get("outcome"):
                        problems.append("%s: evidence outcome does not match the receipt"
                                        % cap_id)
                    if receipt.get("cold_reopen") is not None and \
                            not (receipt.get("cold_reopen") or {}).get("ok"):
                        problems.append("%s: receipt cold_reopen is not ok" % cap_id)
                except (OSError, ValueError) as exc:
                    problems.append("%s: receipt unreadable as JSON: %s" % (cap_id, exc))
    return problems


def list_capabilities(path=None, status=None, kind=None):
    data = load_registry(path)
    caps = data.get("capabilities") if isinstance(data, dict) else data
    rows = []
    for cap in caps or []:
        if status and cap.get("status") != status:
            continue
        if kind and cap.get("kind") != kind:
            continue
        rows.append(cap)
    return rows


def summary(path=None):
    caps = list_capabilities(path)
    counts = {status: 0 for status in STATUSES}
    kinds = {kind: 0 for kind in KINDS}
    for cap in caps:
        counts[cap.get("status", "unverified")] = counts.get(cap.get("status"), 0) + 1
        kinds[cap.get("kind", "operation")] = kinds.get(cap.get("kind"), 0) + 1
    return {"total": len(caps), "by_status": counts, "by_kind": kinds}


def operations(path=None):
    """Operation-only capabilities (what an MCP surface may expose)."""
    return [cap for cap in list_capabilities(path) if cap.get("kind") == "operation"]


# ---------------------------------------------------------------------------
# Decisions (U-00 acceptance: E0b/E0d decisions live in registry/policy)
# ---------------------------------------------------------------------------
def load_decisions(path=None):
    """Return the recorded decision rows (E0b/E0d) from registry/decisions.json."""
    with open(path or DECISIONS_PATH, encoding="utf-8") as handle:
        data = json.load(handle)
    rows = data.get("decisions") if isinstance(data, dict) else data
    return rows if isinstance(rows, list) else []


def check_decisions(path=None):
    """Validate the E0 decision record; returns a list of problems."""
    problems = []
    try:
        with open(path or DECISIONS_PATH, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        return ["cannot load decisions: %s" % exc]
    if not isinstance(data, dict) or data.get("schema") != "gxw3.decisions/1":
        return ["decisions schema must be gxw3.decisions/1"]
    rows = data.get("decisions")
    if not isinstance(rows, list):
        return ["decisions must be a list"]
    seen = {}
    for index, row in enumerate(rows):
        where = "decisions[%d]" % index
        if not isinstance(row, dict):
            problems.append("%s is not an object" % where)
            continue
        decision_id = row.get("id")
        if not decision_id:
            problems.append("%s missing id" % where)
            continue
        if decision_id in seen:
            problems.append("duplicate decision id: %s" % decision_id)
        seen[decision_id] = row
        for field in ("title", "decision", "scope", "date"):
            if not str(row.get(field) or "").strip():
                problems.append("%s missing %s" % (decision_id, field))
        evidence = row.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            problems.append("%s: evidence must be a non-empty list" % decision_id)
            continue
        for rel in evidence:
            if not isinstance(rel, str) or not os.path.isfile(os.path.join(ROOT, rel)):
                problems.append("%s: evidence path not found: %r" % (decision_id, rel))
    for wanted in DECISION_IDS:
        if wanted not in seen:
            problems.append("missing required decision: %s" % wanted)
    return problems


# ---------------------------------------------------------------------------
# Host pin (protocol / exe sha256)
# ---------------------------------------------------------------------------
def load_host_pin():
    if not os.path.isfile(HOST_PIN_PATH):
        return None
    try:
        with open(HOST_PIN_PATH, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def check_host_pin(host):
    """Return problems when the host exe sha/protocol differs from the pin."""
    from .errors import PROTOCOL
    pin = load_host_pin()
    if not pin:
        return []
    problems = []
    sha = getattr(host, "host_sha256", None)
    if pin.get("sha256") and sha and sha.lower() != str(pin["sha256"]).lower():
        problems.append("host exe sha256 %s does not match pinned %s"
                        % (sha, pin["sha256"]))
    if pin.get("protocol") is not None and int(pin["protocol"]) != PROTOCOL:
        problems.append("host protocol %s does not match client protocol %s"
                        % (pin["protocol"], PROTOCOL))
    return problems


def write_host_pin(host_exe, protocol=1):
    digest = _sha256(host_exe)
    os.makedirs(os.path.dirname(HOST_PIN_PATH), exist_ok=True)
    data = {"schema": "gxw3.hostpin/1", "sha256": digest, "protocol": int(protocol),
            "path": "bin/Gxw3Host.exe", "note": "regenerate after rebuilding the host: "
            "gxw3ctl doctor --pin-host"}
    with open(HOST_PIN_PATH, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return data
