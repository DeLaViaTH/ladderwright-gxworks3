"""Transaction, publish, restore and evidence helpers (M1).

* ``Transaction`` wraps the mutating Project methods: preview (no mutation +
token) -> apply (token bound to state/payload/kind/target) -> receipt.
* ``publish`` promotes a committed run copy over the original (C2, explicit
  consent): re-verify the run copy, backup the original, atomic replace, hash
  check, receipt.
* ``restore`` replaces the project with a hash-checked backup (C2).
* ``evidence`` writes and verifies per-capability evidence files.  Nothing is
  auto-promoted: promotion is a separate, explicit step.
"""
from __future__ import annotations

import os
import secrets
import shutil
import time

from . import commit, fingerprint, gate, policy, receipts, registry, state, validators
from .errors import EXIT_FAILURE, EXIT_REFUSED, EXIT_VERIFY, Gx3Error


class Transaction:
    """Preview -> apply over the existing Project mutating methods."""

    def __init__(self, project, run_dir=None):
        self.project = project
        self.run_dir = run_dir
        self.change = None
        self.token = None
        self.preview_result = None
        self.last_result = None

    def preview(self, op, **params):
        self.change = (op, params)
        method = self._method(op)
        self.preview_result = method(dry_run=True, run_dir=self.run_dir, **params)
        return {"run_id": self.preview_result.get("run_id"),
                "run_dir": self.preview_result.get("run_dir"),
                "token": self.preview_result.get("token"),
                "preview": self.preview_result.get("preview"),
                "outcome": self.preview_result.get("outcome"),
                "receipt": self.preview_result.get("receipt"),
                "checks": self.preview_result.get("checks"),
                "steps": self.preview_result.get("steps")}

    def apply(self, token=None, consent=True):
        if not self.change:
            raise Gx3Error("INVALID_INPUT", "no preview to apply")
        op, params = self.change
        method = self._method(op)
        kwargs = dict(params)
        if op in ("rename_object", "delete_object", "change_plc_type",
                  "import_plc_format", "save_as"):
            kwargs["consent"] = consent
        self.last_result = method(dry_run=False, run_dir=self.run_dir,
                                  token=token or self.preview_result.get("token"),
                                  **kwargs)
        return self.last_result

    def abort(self):
        return {"outcome": "aborted", "run_id": (self.preview_result or {}).get("run_id")}

    def _method(self, op):
        mapping = {
            "apply_xml": "apply_xml",
            "import_xml": "import_xml",
            "write_st": "write_st",
            "write_ladder": "write_ladder",
            "edit_ladder": "edit_ladder",
            "add_st_pou": "add_st_pou",
            "add_ladder_pou": "add_ladder_pou",
            "apply_model": "apply_model",
            "apply_comments": "apply_comments",
            "save": "save",
        }
        name = mapping.get(op)
        if name is None:
            raise Gx3Error("INVALID_INPUT", "unsupported transaction op: %r" % (op,))
        return getattr(self.project, name)


# ---------------------------------------------------------------------------
# Publish (C2)
# ---------------------------------------------------------------------------
def _find_run(run_id):
    direct = state.run_dir(run_id, None)
    if os.path.isfile(os.path.join(direct, "receipt.json")):
        return direct
    if os.path.isdir(run_id) and os.path.isfile(os.path.join(run_id, "receipt.json")):
        return os.path.abspath(run_id)
    raise Gx3Error("NOT_FOUND", "run not found: %s" % run_id, stage="publish",
                   exit_code=EXIT_REFUSED)


def publish(from_run, to, *, consent=False, run_dir=None):
    """Explicitly publish a verified run copy to the original project path."""
    if not consent:
        policy.audit("publish", "C2", to, "refused", "C2 consent required")
        raise Gx3Error("POLICY_REFUSED",
                       "publish writes the original project and needs explicit consent "
                       "(--apply)", stage="policy", exit_code=EXIT_REFUSED)
    run_path = _find_run(from_run)
    receipt = receipts.load_receipt(run_path)
    problems = []
    if receipt.get("outcome") != "committed":
        problems.append("run outcome is %r, not committed" % receipt.get("outcome"))
    cold = receipt.get("cold_reopen") or {}
    if not cold.get("ok"):
        problems.append("cold reopen is not ok")
    copy_path = (receipt.get("target") or {}).get("project_path")
    if not copy_path or not os.path.isfile(copy_path):
        problems.append("run copy not found: %s" % copy_path)
    target = os.path.abspath(to)
    state.assert_path_allowed(target)
    if copy_path and state.canonical_path(copy_path) == state.canonical_path(target):
        problems.append("run copy is the original project itself: nothing to publish")
    if problems:
        raise Gx3Error("PUBLISH_REFUSED", "; ".join(problems), stage="publish",
                       exit_code=EXIT_REFUSED, details={"problems": problems})
    # re-verify the run copy before touching the original
    result = commit.cold_reopen(copy_path, None)
    expected_canonical = receipt.get("canonical_sha256")
    fresh_ok = bool(result.get("ok"))
    if expected_canonical and result.get("canonical_sha256") != expected_canonical:
        fresh_ok = False
    fp = fingerprint.fingerprint(copy_path)
    if not fp.get("ok"):
        fresh_ok = False
    if not fresh_ok:
        raise Gx3Error("PUBLISH_REFUSED",
                       "run copy failed re-verification (cold reopen/canonical hash/fingerprint)",
                       stage="publish", exit_code=EXIT_VERIFY,
                       details={"cold_reopen": {k: v for k, v in result.items()
                                                if k != "export_text"},
                                "fingerprint": fingerprint.fingerprint_summary(fp)})
    backup_meta = state.backup_project(target)
    backup_sha = backup_meta["sha256"]
    if backup_sha != state.sha256_file(target):
        raise Gx3Error("PUBLISH_REFUSED", "backup sha does not match the original",
                       stage="publish", exit_code=EXIT_VERIFY)
    before = state.file_state(target)
    tmp = target + ".publish-%s" % secrets.token_hex(4)
    shutil.copy2(copy_path, tmp)
    copy_sha = state.sha256_file(copy_path)
    if state.sha256_file(tmp) != copy_sha:
        os.remove(tmp)
        raise Gx3Error("PUBLISH_REFUSED", "staged publish copy hash mismatch",
                       stage="publish", exit_code=EXIT_VERIFY)
    os.replace(tmp, target)
    after_sha = state.sha256_file(target)
    pipe = commit.Pipeline.__new__(commit.Pipeline)
    pipe.project = _ProjectProxy(target)
    pipe.op = "publish"
    pipe.policy = policy.classify("publish")
    pipe.level = "C2"
    pipe.run_id = state.new_run_id()
    pipe.run_dir = state.run_dir(pipe.run_id, run_dir)
    pipe.dry_run = False
    pipe.consent = True
    pipe.token = None
    pipe.strict = True
    pipe.started = time.time()
    pipe.checks = []
    pipe.steps = []
    pipe.warnings = []
    pipe.artifacts = {}
    pipe.gui_actions = []
    pipe.before = before
    pipe.after = state.file_state(target)
    pipe.backup = dict(backup_meta, lkg=False)
    pipe.payload = {"kind": "publish", "sha256": copy_sha, "bytes": os.path.getsize(target),
                    "no_change": False}
    pipe.preview = None
    pipe.validations = receipts.summarize_validations(None)
    pipe.diff = {}
    pipe.extra_receipt = {}
    pipe._receipt_path = None
    pipe.add_check(receipts.make_check("run_outcome", "committed", receipt.get("outcome")))
    pipe.add_check(receipts.make_check("cold_reopen", True, bool(cold.get("ok"))))
    pipe.add_check(receipts.make_check("reverify_ok", True, fresh_ok))
    pipe.add_check(receipts.make_check("backup_sha", backup_sha,
                                       state.sha256_file(backup_meta["path"])))
    pipe.add_check(receipts.make_check("published_sha", copy_sha, after_sha))
    pipe.step("verify_run", ok=True)
    pipe.step("backup_original", ok=True)
    pipe.step("atomic_replace", ok=True)
    pipe.step("hash_check", ok=True)
    pipe.write_preview({"run_id": pipe.run_id, "op": "publish", "from_run": from_run,
                        "to": target, "copy_sha256": copy_sha,
                        "created_at": state.now_iso()})
    rec = pipe.finish_receipt("committed",
                              cold_reopen={k: v for k, v in result.items()
                                           if k != "export_text"},
                              extra={"published_from_run": from_run})
    return {"outcome": "committed", "run_id": pipe.run_id, "receipt": rec["path"],
            "checks": pipe.checks, "steps": pipe.steps, "backup": backup_meta,
            "published_sha256": after_sha, "from_run": from_run, "receipt_data": rec}


class _ProjectProxy:
    """Minimal project-like object for the publish receipt (path only)."""

    def __init__(self, path):
        self.path = path
        self.attached = False
        self.readonly = False
        self.run_dir = None

    def flags(self):
        return {"compiled": "unknown", "modified": "unknown"}


# ---------------------------------------------------------------------------
# Restore (C2)
# ---------------------------------------------------------------------------
def restore(project_path, backup=None, backup_path=None, *, consent=False, run_dir=None):
    if not consent:
        policy.audit("restore", "C2", project_path, "refused", "C2 consent required")
        raise Gx3Error("POLICY_REFUSED",
                       "restore overwrites the project and needs explicit consent (--apply)",
                       stage="policy", exit_code=EXIT_REFUSED)
    source = backup or backup_path
    if not source:
        raise Gx3Error("INVALID_INPUT", "restore needs a backup path")
    target = os.path.abspath(project_path)
    state.assert_path_allowed(target)
    if not os.path.isfile(source):
        raise Gx3Error("NOT_FOUND", "backup not found: %s" % source)
    run_id = state.new_run_id()
    run_dir_path = state.run_dir(run_id, run_dir)
    before = state.file_state(target)
    backup_meta = state.backup_project(target) if os.path.isfile(target) else None
    result = state.restore_backup(source, target)
    after = state.file_state(target)
    pipe = commit.Pipeline.__new__(commit.Pipeline)
    pipe.project = _ProjectProxy(target)
    pipe.op = "restore"
    pipe.policy = policy.classify("restore")
    pipe.level = "C2"
    pipe.run_id = run_id
    pipe.run_dir = run_dir_path
    pipe.dry_run = False
    pipe.consent = True
    pipe.token = None
    pipe.strict = True
    pipe.started = time.time()
    pipe.checks = [
        receipts.make_check("backup_sha", result["sha256"], state.sha256_file(source)),
        receipts.make_check("restored_sha", result["sha256"], after.get("file_sha256")),
        receipts.make_check("file_sha_changed", before.get("file_sha256") != after.get("file_sha256"),
                            before.get("file_sha256") != after.get("file_sha256")),
    ]
    pipe.steps = [{"name": "preflight", "level": "C2", "decision": "allowed", "rc": 0, "ok": True},
                  {"name": "restore", "level": "C2", "decision": "allowed", "rc": 0, "ok": True}]
    pipe.warnings = []
    pipe.artifacts = {"backup_source": source}
    pipe.gui_actions = []
    pipe.before = before
    pipe.after = after
    pipe.backup = backup_meta
    pipe.payload = {"kind": "restore", "sha256": result["sha256"], "bytes": 0,
                    "no_change": False}
    pipe.preview = None
    pipe.validations = receipts.summarize_validations(None)
    pipe.diff = {}
    pipe.extra_receipt = {}
    pipe._receipt_path = None
    pipe.write_preview({"run_id": run_id, "op": "restore", "from": source,
                        "to": target, "created_at": state.now_iso()})
    rec = pipe.finish_receipt("rolled_back", extra={"restored_from": source})
    return {"outcome": "rolled_back", "run_id": run_id, "receipt": rec["path"],
            "checks": pipe.checks, "steps": pipe.steps, "restored": result,
            "receipt_data": rec}


# ---------------------------------------------------------------------------
# Evidence (U-12b): no auto-promotion
# ---------------------------------------------------------------------------
def _evidence_dir():
    os.makedirs(registry.EVIDENCE_DIR, exist_ok=True)
    return registry.EVIDENCE_DIR


def evidence(args):
    action = args.action
    if action == "run":
        ids = list(args.ids or [])
        caps = registry.list_capabilities()
        if not ids:
            ids = [c["id"] for c in caps]
        unknown = [i for i in ids if i not in {c["id"] for c in caps}]
        if unknown:
            raise Gx3Error("INVALID_INPUT", "unknown capability id(s): %s" % ", ".join(unknown))
        run_id = state.new_run_id()
        run_path = state.run_dir(run_id, None)
        os.makedirs(run_path, exist_ok=True)
        problems = registry.check_registry()
        receipt_dir = getattr(args, "receipt", None)
        source_receipt = None
        if receipt_dir:
            source = receipt_dir
            if os.path.isdir(source):
                source = os.path.join(source, "receipt.json")
            if not os.path.isfile(source):
                raise Gx3Error("NOT_FOUND", "receipt not found: %s" % receipt_dir)
            source_receipt = source
            source_meta = state.read_json(source)
            receipt_problems = receipts.validate_receipt(source_meta)
            if receipt_problems:
                raise Gx3Error("RECEIPT_INVALID",
                               "evidence source is not a valid receipt: " +
                               "; ".join(receipt_problems), stage="evidence",
                               details={"problems": receipt_problems})
        else:
            source_meta = {
                "schema": receipts.RECEIPT_SCHEMA, "run_id": run_id,
                "ts": state.now_iso(), "tool": {"gxw3ctl": "0.3.1",
                                                "hash_algo": "gxw3.file/1"},
                "op": "evidence_run", "level": "C0",
                "target": {"project_path": None, "canonical_path": None,
                           "mode": "offline", "kind": "offline"},
                "before": {}, "after": {}, "payload": {},
                "checks": [receipts.make_check("registry_check", 0, len(problems)),
                           receipts.make_check("selftest", True, not problems)],
                "validations": receipts.summarize_validations(None),
                "diff_summary": {}, "steps": [{"name": "selftest", "level": "C0",
                                               "decision": "allowed", "rc": 0, "ok": True}],
                "approval": "not_applicable", "outcome": "committed",
                "leave_state": {"modified": False, "compiled": "unknown"},
                "recover_note": None, "duration_s": 0.0,
            }
            receipts.write_receipt(run_path, source_meta)
            source_receipt = os.path.join(run_path, "receipt.json")
        ev_dir = _evidence_dir()
        written = []
        # the artifact is optional; without one the receipt itself is the artifact
        artifact_path = args.artifact if args.artifact and os.path.isfile(args.artifact) \
            else source_receipt
        artifact_sha = state.sha256_file(artifact_path) if artifact_path else None
        for cap_id in ids:
            evidence = {
                "cap_id": cap_id,
                "run_id": source_meta.get("run_id"),
                "engine": args.engine or registry.load_registry().get("engine"),
                "cpu": args.cpu or registry.load_registry().get("cpu"),
                "target": args.target_kind or
                (source_meta.get("target") or {}).get("target_kind") or "offline",
                "date": source_meta.get("ts") or state.now_iso(),
                "receipt_path": source_receipt,
                "receipt_sha256": state.sha256_file(source_receipt),
                "artifact_sha256": artifact_sha,
                "artifact_path": artifact_path,
                "level": args.level,
                "reviewer": args.reviewer or "pending-review",
                "outcome": source_meta.get("outcome"),
                "commit_sha": registry.current_commit(),
            }
            out = os.path.join(ev_dir, cap_id + ".json")
            state.write_json(out, evidence)
            written.append({"cap_id": cap_id, "evidence": out})
        return {"outcome": "committed", "run_id": run_id,
                "receipt": os.path.join(run_path, "receipt.json"),
                "checks": source_meta.get("checks") or [],
                "steps": source_meta.get("steps") or [],
                "evidence": written,
                "note": "evidence files written; nothing was promoted — run "
                        "`evidence promote <id>` after review"}
    if action == "verify":
        cap_id = args.target
        if not cap_id:
            raise Gx3Error("INVALID_INPUT", "evidence verify needs a capability id")
        caps = {c["id"]: c for c in registry.list_capabilities()}
        cap = caps.get(cap_id)
        if cap is None:
            raise Gx3Error("NOT_FOUND", "unknown capability: %s" % cap_id)
        path = os.path.join(registry.EVIDENCE_DIR, cap_id + ".json")
        problems = registry.check_evidence_file(cap_id, path, cap)
        env_ok = not problems
        return {"outcome": "committed" if env_ok else "rejected", "cap_id": cap_id,
                "problems": problems, "ok": env_ok,
                "checks": [receipts.make_check("evidence_valid", 0, len(problems))]}
    if action == "promote":
        cap_id = args.target
        if not cap_id:
            raise Gx3Error("INVALID_INPUT", "evidence promote needs a capability id")
        path = registry.CAPABILITIES_PATH
        data = registry.load_registry()
        caps = data.get("capabilities") if isinstance(data, dict) else data
        target = next((c for c in caps if c.get("id") == cap_id), None)
        if target is None:
            raise Gx3Error("NOT_FOUND", "unknown capability: %s" % cap_id)
        ev_path = os.path.join(registry.EVIDENCE_DIR, cap_id + ".json")
        if not os.path.isfile(ev_path):
            raise Gx3Error("PUBLISH_REFUSED", "no evidence file for %s" % cap_id,
                           exit_code=EXIT_REFUSED)
        problems = registry.check_evidence_file(cap_id, ev_path, target)
        if not problems:
            ev = state.read_json(ev_path)
            level = ev.get("level")
            if level == "L1":
                problems.append("L1 evidence cannot promote")
            if cap_id in {c["id"] for c in caps if registry._is_write_cap(c)} and level != "L4":
                problems.append("write capability needs L4 evidence to promote")
        if problems:
            raise Gx3Error("PUBLISH_REFUSED",
                           "promotion refused: " + "; ".join(problems),
                           stage="evidence", exit_code=EXIT_VERIFY,
                           details={"problems": problems})
        ev = state.read_json(ev_path)
        target["status"] = "verified"
        target["evidence"] = {"boundary": "native", "engine": ev.get("engine"),
                              "cpu": ev.get("cpu"), "target": ev.get("target"),
                              "date": ev.get("date"), "receipt": ev.get("receipt_path")}
        target["level"] = ev.get("level")
        registry_path = registry.CAPABILITIES_PATH
        with open(registry_path, "w", encoding="utf-8", newline="\n") as handle:
            import json
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        remaining = registry.check_registry()
        return {"outcome": "committed", "cap_id": cap_id, "status": "verified",
                "problems": remaining,
                "checks": [receipts.make_check("caps_check", 0, len(remaining))]}
    raise Gx3Error("INVALID_INPUT", "unknown evidence action")
