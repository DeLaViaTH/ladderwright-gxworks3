"""Commit pipeline (U-01/U-02/U-04/U-06): preflight, gate, verify, cold reopen.

M0 keeps the existing ``Project`` method signatures and runs this pipeline
inside them.  Only a hidden project copy is mutated; the original stays
byte-identical until an explicit ``publish`` (M1).  The pipeline never trusts
``rc == 0``: every mutation is verified by re-exporting, checking the expected
readback, saving, and re-opening the saved file in a fresh hidden host
("cold reopen").
"""
from __future__ import annotations

import os
import tempfile
import time

from . import gate, policy, receipts, state, validators, xmldiff
from .errors import (EXIT_FAILURE, EXIT_REFUSED, EXIT_VERIFY, Gx3Error, HASH_ALGO,
                     PROTOCOL, VERSION)
from .host import GxError, Host, HostError


# ---------------------------------------------------------------------------
# Cold reopen (fresh hidden host + project, read-only)
# ---------------------------------------------------------------------------
def cold_reopen(path, warm_export=None, *, host_exe=None, log=None, timeout=90.0):
    """Open ``path`` in a brand-new hidden host, export, and compare to ``warm_export``."""
    result = {"ok": False, "export_sha256": None, "diff": None, "canonical_sha256": None,
              "diff_summary": None, "errors": [], "export_text": None}
    host = None
    project_id = None
    try:
        host = Host(exe=host_exe, log=log, startup_timeout=timeout,
                    use_env_port=False)
        opened = host.check("open", path=os.path.abspath(path), readonly=True,
                            timeout=int(timeout), ui=2)
        project_id = opened.get("id")
        with tempfile.TemporaryDirectory(prefix="gxw3_cold_") as td:
            out = os.path.join(td, "cold.xml")
            resp = host.check("export_xml", id=project_id, path=out, format=1)
            if int(resp.get("errors") or 0) != 0:
                result["errors"].append("cold export reported errors=%s" % resp.get("errors"))
            raw = open(out, "rb").read()
            import hashlib
            result["export_sha256"] = hashlib.sha256(raw).hexdigest()
            text = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8-sig")
            result["export_text"] = text
            result["canonical_sha256"] = xmldiff.canonical_hash(text)
        if warm_export is not None:
            diff = xmldiff.diff_exports(warm_export, result["export_text"])
            result["diff"] = "equal" if diff["equal"] else "different"
            result["diff_summary"] = gate.diff_summary(warm_export, result["export_text"])
            if not diff["equal"]:
                result["errors"].append("cold export differs from the warm export")
        result["ok"] = not result["errors"]
    except (GxError, HostError, Gx3Error, OSError, ValueError) as exc:
        result["errors"].append(str(exc))
        result["ok"] = False
    finally:
        try:
            if host is not None and project_id:
                host.check("close", id=project_id, timeout=30)
        except Exception:  # noqa: BLE001 - best effort close
            pass
        try:
            if host is not None:
                host.close()
        except Exception:  # noqa: BLE001
            pass
    return result


# ---------------------------------------------------------------------------
# Context helpers
# ---------------------------------------------------------------------------
def _canonical(path):
    try:
        return state.canonical_path(path) if path else None
    except Exception:  # noqa: BLE001
        return None


def target_info(project, mode="copy"):
    return {
        "project_path": project.path,
        "canonical_path": _canonical(project.path),
        "mode": mode,
        "kind": "project",
        "target_kind": "project_file",
        "attached": bool(getattr(project, "attached", False)),
        "readonly": bool(getattr(project, "readonly", False)),
    }


def tool_info(project):
    host = getattr(project, "host", None)
    info = {
        "gxw3ctl": VERSION,
        "hash_algo": HASH_ALGO,
        "protocol": PROTOCOL,
    }
    sha = getattr(host, "host_sha256", None)
    if sha:
        info["host_sha256"] = sha
    cached = getattr(getattr(project, "session", None), "_info", None)
    if cached:
        if cached.get("openif_version") is not None:
            info["openif"] = cached.get("openif_version")
        if cached.get("gx_works3"):
            info["gx_works3"] = cached.get("gx_works3")
    return info


def leave_state(project):
    try:
        flags = project.flags()
        return {"modified": bool(flags.get("modified")),
                "compiled": bool(flags.get("compiled"))}
    except Exception:  # noqa: BLE001 - host may be gone
        return {"modified": "unknown", "compiled": "unknown"}


def _file_before(project, backup=True):
    """backup -> sha -> flags (order matters: backup failure must abort first)."""
    path = project.path
    backup_meta = None
    before_sha = None
    if path and os.path.isfile(path):
        if backup:
            backup_meta = state.backup_project(path)
        before_sha = state.sha256_file(path)
    flags = project.flags()
    before = {
        "file_sha256": before_sha,
        "flags": {"compiled": bool(flags.get("compiled")),
                  "modified": bool(flags.get("modified"))},
        "state_hash": state.state_hash(before_sha or "", flags),
    }
    return before, backup_meta


def side_receipt_path(run_dir_path, role):
    """Non-colliding record path for a pre-mutation outcome on an apply call.

    ``<role>_receipt.json`` when free, then ``<role>_receipt_2.json``,
    ``<role>_receipt_3.json`` ... so an earlier record of the same role is never
    overwritten.  These paths are disjoint from ``preview.json``,
    ``preview_receipt.json`` and the immutable terminal ``receipt.json``.
    """
    base = os.path.join(run_dir_path, "%s_receipt.json" % role)
    if not os.path.exists(base):
        return base
    index = 2
    while True:
        candidate = os.path.join(run_dir_path, "%s_receipt_%d.json" % (role, index))
        if not os.path.exists(candidate):
            return candidate
        index += 1


class Pipeline:
    """One mutating call: policy, backup, preview, gate, verify, receipt."""

    def __init__(self, project, op, *, run_dir=None, dry_run=False, consent=False,
                 token=None, strict=True, level=None, run_id=None):
        self.project = project
        self.op = op
        self.policy = policy.classify(op)
        self.level = level or self.policy.level
        self.run_id = run_id or state.new_run_id()
        override = run_dir if run_dir is not None else getattr(project, "run_dir", None)
        self.run_dir = state.run_dir(self.run_id, override)
        self.dry_run = bool(dry_run)
        self.consent = bool(consent)
        self.token = token
        # A call that presents a preview token is an apply call, even with
        # dry_run=True (R4: verify-only).  It never owns the preview record: it
        # must never rewrite preview.json/preview_receipt.json, never re-issue or
        # reset the supplied token, and never overwrite the preview's artifacts
        # (payload.xml / export_before.xml) before the token binding is verified.
        self.apply_with_token = token is not None
        self.strict = strict
        self.started = time.time()
        self.checks = []
        self.steps = []
        self.warnings = []
        self.artifacts = {}
        self.gui_actions = []
        self.before = None
        self.after = None
        self.backup = None
        self.payload = None
        self.preview = None
        self.validations = receipts.summarize_validations(None)
        self.diff = None
        self.extra_receipt = {}
        self._receipt_path = None

    # -- policy -------------------------------------------------------------
    def guard(self):
        from . import registry
        problems = registry.check_host_pin(getattr(self.project, "host", None))
        if problems:
            policy.audit(self.op, self.level, "host", "refused",
                         "HOST_VERSION_MISMATCH", run_id=self.run_id)
            raise Gx3Error("HOST_VERSION_MISMATCH", "; ".join(problems),
                           stage="host", exit_code=EXIT_REFUSED,
                           details={"problems": problems})
        need_sim = self.policy.level in ("C3", "C5")
        ctx = self.project._security_context(need_sim=need_sim)
        policy.assert_allowed(self.op, ctx, consent=self.consent,
                              allow_gui_fallback=ctx.get("allow_gui_fallback"),
                              run_id=self.run_id)

    def step(self, name, *, ok=True, rc=0, decision="allowed", **fields):
        row = {"name": name, "level": self.level, "decision": decision, "rc": rc,
               "ok": bool(ok)}
        row.update(fields)
        self.steps.append(row)
        return row

    def add_check(self, check):
        self.checks.append(check)
        return check

    def write_preview(self, record):
        """Record the preview (``preview.json``).

        An apply call that presents a token (``apply_with_token``) never rewrites
        the preview record written by the earlier preview/dry-run: the preview
        belongs to that run and the apply gets its own receipt.
        """
        self.preview = record
        if getattr(self, "apply_with_token", False):
            return None
        return state.write_json(os.path.join(self.run_dir, "preview.json"), record)

    # -- payload / artifacts ------------------------------------------------
    def payload_meta(self, data, *, kind="xml"):
        """Record the payload (sha/bytes/kind) WITHOUT writing any artifact.

        The artifact write (``payload.xml``) is deferred until the call is
        cleared to proceed, so a refused token apply leaves the preview's
        payload.xml untouched (R5).
        """
        if data is None:
            self.payload = {"kind": kind, "sha256": None, "bytes": 0, "no_change": False}
            return self.payload
        if isinstance(data, str):
            data = data.encode("utf-8")
        sha = state.sha256_bytes(data)
        self.payload = {"kind": kind, "sha256": sha, "bytes": len(data),
                        "no_change": False}
        return self.payload

    def write_payload(self, data, *, kind="xml", name="payload.xml"):
        """Write the payload artifact into the run dir (cleared call only)."""
        if data is None:
            return None
        if isinstance(data, str):
            data = data.encode("utf-8")
        path = os.path.join(self.run_dir, name)
        state.write_bytes(path, data)
        self.artifacts["payload"] = path
        return path

    def store_payload(self, data, *, kind="xml", name="payload.xml"):
        """Record the payload metadata and write its artifact."""
        self.payload_meta(data, kind=kind)
        return self.write_payload(data, kind=kind, name=name)

    def save_export(self, name, text):
        path = os.path.join(self.run_dir, name)
        state.write_bytes(path, str(text).encode("utf-8"))
        self.artifacts[name.replace(".xml", "")] = path
        return path

    # -- receipt ------------------------------------------------------------
    def build_receipt(self, outcome, *, checks=None, diff_summary=None,
                      cold_reopen=None, offline_verify=None, recover_note=None,
                      after=None, extra=None):
        if checks is None:
            checks = list(self.checks)
        tool = tool_info(self.project)
        payload = dict(self.payload or {})
        if self.payload and self.payload.get("no_change"):
            payload["no_change"] = True
        receipt = receipts.new_receipt(
            run_id=self.run_id,
            op=self.op,
            level=self.level,
            target=target_info(self.project),
            before=self.before or {},
            after=after if after is not None else (self.after or {}),
            payload=payload,
            checks=checks,
            validations=self.validations,
            diff_summary=diff_summary if diff_summary is not None else (self.diff or {}),
            steps=self.steps,
            outcome=outcome,
            leave_state=leave_state(self.project),
            tool=tool,
            cold_reopen=cold_reopen,
            offline_verify=offline_verify,
            backup=self.backup,
            artifacts=dict(self.artifacts),
            recover_note=recover_note,
            duration_s=time.time() - self.started,
            warnings=self.warnings,
            gui_actions=self.gui_actions,
            extra=extra or self.extra_receipt,
        )
        return receipt

    def finish_receipt(self, outcome, **kwargs):
        if getattr(self, "apply_with_token", False) and outcome != "committed":
            # G32 (consumed != applied): a token-bearing apply that did not reach
            # APPLIED must not occupy the immutable terminal ``receipt.json`` --
            # the same token stays retryable while its bindings re-validate, and
            # the eventual committed apply writes ``receipt.json``.  The attempt
            # record lands on a non-colliding ``<outcome>_receipt(_N).json`` path
            # (e.g. rejected_receipt.json for a post-consume rejection,
            # outcome_unknown_receipt.json for a host-death attempt,
            # saved_unverified_receipt.json for a failed cold reopen).
            return self.finish_side_receipt(outcome, outcome, **kwargs)
        receipt = self.build_receipt(outcome, **kwargs)
        try:
            path = receipts.write_receipt(self.run_dir, receipt)
        except Gx3Error as exc:
            exc.details = dict(exc.details or {},
                               mutation_completed=outcome in (
                                   "committed", "saved_unverified", "outcome_unknown"),
                               outcome=outcome, run_id=self.run_id,
                               recover_note=kwargs.get("recover_note"))
            exc.receipt = receipt
            exc.run_id = self.run_id
            raise
        self._receipt_path = path
        receipt["path"] = path
        return receipt

    def finish_preview_receipt(self, outcome, **kwargs):
        """Preview/no-op record (``preview_receipt.json``), never ``receipt.json``.

        A preview and its later apply share one run dir; the terminal receipt
        (``receipt.json``) must stay free for the apply.  The preview record is
        still a full receipt-shaped document so it can be inspected the same way.
        Only the preview/no-change path itself calls this; a token apply or a
        pre-mutation refusal uses ``finish_side_receipt`` instead.
        """
        receipt = self.build_receipt(outcome, **kwargs)
        receipts.assert_valid_receipt(receipt)
        path = os.path.join(self.run_dir, "preview_receipt.json")
        state.write_json(path, receipt)
        self._receipt_path = path
        receipt["path"] = path
        return receipt

    def finish_side_receipt(self, outcome, role, **kwargs):
        """Apply-call record at a non-colliding path (``refusal`` / ``no_op`` ...).

        Used when the call presents a preview token and stops before any
        mutation (token refusal, validation failure, preflight refusal), ends
        as a no-change no-op, or did not reach APPLIED (post-consume rejection /
        outcome_unknown / saved_unverified -- G32: consumed != applied, so the
        token stays retryable and the terminal ``receipt.json`` stays free for
        the committed apply).  ``preview.json``/``preview_receipt.json`` keep the
        preview.  The record is written immutable at ``side_receipt_path``.
        """
        receipt = self.build_receipt(outcome, **kwargs)
        receipts.assert_valid_receipt(receipt)
        path = side_receipt_path(self.run_dir, role)
        state.write_json(path, receipt, immutable=True)
        self._receipt_path = path
        receipt["path"] = path
        return receipt

    def record_refusal(self, exc):
        """Best-effort receipt for a refusal (audit already written by policy)."""
        try:
            if not self.checks:
                self.checks.append(receipts.make_check("policy_allowed", True, False, False))
            try:
                self.write_preview({"run_id": self.run_id, "op": self.op,
                                    "refused": exc.code, "message": str(exc),
                                    "created_at": state.now_iso()})
            except Exception:  # noqa: BLE001
                pass
            self.steps.append({"name": "policy", "level": self.level,
                               "decision": "refused", "rc": 0, "ok": False,
                               "error": exc.code})
            try:
                if getattr(self, "apply_with_token", False):
                    # the refusal happens before any mutation: never occupy
                    # receipt.json nor rewrite the preview records
                    self.finish_side_receipt("rejected", "refusal",
                                             recover_note=str(exc))
                else:
                    self.finish_receipt("rejected", recover_note=str(exc))
            except Exception:  # noqa: BLE001 - refusal receipt is best-effort
                pass
        except Exception:  # noqa: BLE001
            pass


def _issue_preview_token(pipe):
    """Issue a fresh single-use apply token bound to this preview (M1).

    Only preview calls issue tokens.  A call that presented a token is an apply
    call: it never creates or re-issues a token (the supplied token stays
    single-use, unburned until a mutation is entered).
    """
    if pipe.token is not None:
        raise RuntimeError("a token-bearing call must not issue a preview token")
    return state.issue_token(pipe.run_dir, {
        "run_id": pipe.run_id,
        "state_hash": (pipe.before or {}).get("state_hash"),
        "payload_hash": (pipe.payload or {}).get("sha256"),
        "tool_kind": pipe.op,
        "target": _canonical(pipe.project.path),
    })


def _write_before_export(pipe, before_text):
    """Write export_before.xml once the call is cleared to proceed.

    A token-bearing call is an apply: the preview's export_before.xml is the
    preview's artifact and must stay byte-identical (R5).  A real GX export
    embeds a fresh creationDateTime on every call, so rewriting the artifact on
    the apply would silently change the preview's bytes even though the token
    binding holds; the apply reuses the preview artifact instead.
    """
    if before_text is not None and "export_before" not in pipe.artifacts:
        existing = os.path.join(pipe.run_dir, "export_before.xml")
        if getattr(pipe, "apply_with_token", False) and os.path.isfile(existing):
            pipe.artifacts["export_before"] = existing
            return existing
        return pipe.save_export("export_before.xml", before_text)
    return pipe.artifacts.get("export_before")


def _write_or_preserve_payload(pipe, payload_bytes, payload_kind):
    """Write payload.xml/bin, preserving a token apply's preview artifact."""
    name = "payload.xml" if payload_kind == "xml" else "payload.bin"
    existing = os.path.join(pipe.run_dir, name)
    if getattr(pipe, "apply_with_token", False) and os.path.isfile(existing):
        pipe.artifacts["payload"] = existing
        return existing
    return pipe.write_payload(payload_bytes, kind=payload_kind, name=name)


def _run_receipt_path(run_dir_path):
    return os.path.join(run_dir_path, "receipt.json")


def _refuse_reused_run_dir(pipe):
    """Refuse a run dir that already holds the immutable terminal receipt.

    Enforced in preflight, before any backup/export/preview/import/save, so a
    second mutation can never run and only discover ``RECEIPT_IMMUTABLE`` when
    the terminal receipt is finally written.  ``RECEIPT_IMMUTABLE`` uses the
    same code/stage/exit semantics as :func:`receipts.write_receipt` (the
    immutable writer).  A token-bearing replay of an already-APPLIED token
    keeps its documented ``TOKEN_REPLAYED`` refusal; it is refused here too,
    before any host mutation, with its pre-mutation side receipt and without
    touching the existing ``receipt.json``.
    """
    path = _run_receipt_path(pipe.run_dir)
    if not os.path.exists(path):
        return
    if pipe.token is not None:
        _record, code = state.validate_token(pipe.run_dir, pipe.token)
        if code == "TOKEN_REPLAYED":
            exc = Gx3Error("TOKEN_REPLAYED", code.lower().replace("_", " "),
                           stage="token", exit_code=EXIT_REFUSED)
            if not pipe.checks:
                pipe.add_check(receipts.make_check("token_replayed", True, True))
            pipe.step("token", ok=False, decision="rejected", error=code)
            pipe.finish_side_receipt("rejected", "refusal", recover_note=str(exc))
            exc.receipt = pipe._receipt_path
            exc.run_id = pipe.run_id
            raise exc
    exc = Gx3Error("RECEIPT_IMMUTABLE", "refusing to overwrite %s" % path,
                   stage="receipt")
    exc.run_id = pipe.run_id
    raise exc


def pipeline_preflight(pipe, *, backup=True, export_snapshot=False, extra_preview=None):
    """Policy -> path check -> backup -> flags -> (optional) export snapshot."""
    pipe.guard()
    _refuse_reused_run_dir(pipe)
    if pipe.project.path:
        state.assert_path_allowed(pipe.project.path)
    pipe.before, pipe.backup = _file_before(pipe.project, backup=backup)
    pipe.add_check(receipts.make_check("preflight_ok", True, True))
    pipe.step("preflight", ok=True)
    text = None
    if export_snapshot:
        text = pipe.project.export_xml_text()
        # a token-bearing call is an apply: defer the artifact write until the
        # token binding is verified (see _write_before_export)
        if not pipe.apply_with_token:
            pipe.save_export("export_before.xml", text)
        pipe.diff = None
    preview = {
        "run_id": pipe.run_id,
        "op": pipe.op,
        "target_canonical_path": _canonical(pipe.project.path),
        "before_file_sha256": (pipe.before or {}).get("file_sha256"),
        "flags": (pipe.before or {}).get("flags"),
        "payload_sha256": (pipe.payload or {}).get("sha256"),
        "changes_summary": (extra_preview or {}).get("changes_summary", {}),
        "validations": pipe.validations,
        "created_at": state.now_iso(),
        "no_change": bool((extra_preview or {}).get("no_change", False)),
        "dry_run": pipe.dry_run,
    }
    if extra_preview:
        preview.update({k: v for k, v in extra_preview.items()
                        if k not in ("changes_summary", "no_change")})
    pipe.write_preview(preview)
    return text


def pipeline_dry_run_finish(pipe, *, snapshot_before=None, diff_summary=None,
                            outcome=None):
    """Finish a dry-run/preview: prove the file and flags did not move.

    A call that presented a token with ``dry_run=True`` is **verify-only**: the
    token binding is validated (without consuming it), nothing mutates, the
    preview records are not rewritten, no token is created or re-issued, and
    the record lands on the non-colliding ``verify_receipt(_N).json`` path.
    """
    flags_now = pipe.project.flags()
    pipe.add_check(receipts.make_check(
        "file_unchanged", (pipe.before or {}).get("file_sha256"),
        state.sha256_file(pipe.project.path)
        if pipe.project.path and os.path.isfile(pipe.project.path) else None))
    pipe.add_check(receipts.make_check(
        "flags_unchanged", (pipe.before or {}).get("flags"),
        {"compiled": bool(flags_now.get("compiled")),
         "modified": bool(flags_now.get("modified"))}))
    pipe.step("dry_run", ok=True)
    outcome = outcome or "preview"
    if pipe.token is not None:
        rec, code = state.validate_token(
            pipe.run_dir, pipe.token,
            state_hash=(pipe.before or {}).get("state_hash"),
            tool_kind=pipe.op, target=_canonical(pipe.project.path))
        if code:
            exc = Gx3Error(code, code.lower().replace("_", " "), stage="token",
                           exit_code=EXIT_REFUSED)
            # verify-only refusal: preview records, receipt.json and the token
            # all stay untouched (the refusal goes to refusal_receipt(_N).json)
            pipe.finish_side_receipt("rejected", "refusal", recover_note=str(exc))
            exc.receipt = pipe._receipt_path
            exc.run_id = pipe.run_id
            raise exc
        receipt = pipe.finish_side_receipt(outcome, "verify",
                                           diff_summary=diff_summary or {})
        return {"outcome": outcome, "run_id": pipe.run_id, "run_dir": pipe.run_dir,
                "receipt": receipt["path"], "checks": pipe.checks,
                "steps": pipe.steps, "warnings": pipe.warnings,
                "preview": pipe.preview, "diff_summary": diff_summary or {},
                "receipt_data": receipt, "token": None, "verify_only": True}
    token = _issue_preview_token(pipe) if outcome == "preview" else None
    receipt = pipe.finish_preview_receipt(outcome, diff_summary=diff_summary or {})
    return {"outcome": outcome, "run_id": pipe.run_id, "run_dir": pipe.run_dir,
            "receipt": receipt["path"], "checks": pipe.checks, "steps": pipe.steps,
            "warnings": pipe.warnings, "preview": pipe.preview,
            "diff_summary": diff_summary or {}, "receipt_data": receipt,
            "token": token}


def pipeline_action(pipe, action, *, require_diff=False, allow_no_change=True,
                    spec=None, checks_fn=None, snapshot_after=True):
    """Run a generic host action and verify by export/diff; returns result dict.

    Used for build/rebuild/object operations that do not import a payload.
    Raises Gx3Error; receipts are written for outcomes.
    """
    result = {"outcome": None, "run_id": pipe.run_id, "run_dir": pipe.run_dir,
              "checks": pipe.checks, "steps": pipe.steps, "warnings": pipe.warnings}
    before_text = None
    if "export_before" in pipe.artifacts:
        before_text = open(pipe.artifacts["export_before"], encoding="utf-8").read()
    try:
        data = action(pipe)
        pipe.step(pipe.op, ok=True)
    except GxError as exc:
        mapped = _gx_error(exc, pipe.op)
        pipe.step(pipe.op, ok=False, decision="error", error=str(mapped))
        receipt = pipe.finish_receipt("rejected", recover_note=str(mapped))
        mapped.receipt = pipe._receipt_path
        mapped.run_id = pipe.run_id
        raise mapped from exc
    except (HostError, Gx3Error) as exc:
        return _host_death(pipe, exc, pipe.op, result)
    result["data"] = data
    if isinstance(data, dict) and "errors" in data:
        errs = int(data.get("errors") or 0)
        pipe.add_check(receipts.make_check("errors", 0, errs))
        if errs != 0:
            code = "GX_BUILD_ERRORS" if pipe.op in ("build", "rebuild") else "VERIFY_FAILED"
            exc = Gx3Error(code, "%s reported %d error(s)" % (pipe.op, errs),
                           stage=pipe.op, exit_code=EXIT_VERIFY, details={"errors": errs})
            receipt = pipe.finish_receipt("rejected", recover_note=str(exc))
            exc.receipt = pipe._receipt_path
            exc.run_id = pipe.run_id
            raise exc
    if checks_fn:
        rows = checks_fn(pipe, data)
        if rows:
            pipe.checks.extend(rows)
            failed = gate.first_failed(rows)
            if failed:
                exc = Gx3Error(_readback_error_code(failed),
                               "verification failed: %s" % failed["name"],
                               stage="verify", exit_code=EXIT_VERIFY,
                               details={"check": failed})
                receipt = pipe.finish_receipt("rejected",
                                              recover_note=str(exc))
                exc.receipt = pipe._receipt_path
                exc.run_id = pipe.run_id
                raise exc
    if spec is not None:
        rows = gate.presence_checks(spec, pipe.project.export_xml_text())
        pipe.checks.extend(rows)
        failed = gate.first_failed(rows)
        if failed:
            exc = Gx3Error(_readback_error_code(failed),
                           "expected readback failed: %s" % failed["name"],
                           stage="verify", exit_code=EXIT_VERIFY,
                           details={"check": failed})
            receipt = pipe.finish_receipt("rejected", recover_note=str(exc))
            exc.receipt = pipe._receipt_path
            exc.run_id = pipe.run_id
            raise exc
    if snapshot_after and before_text is not None:
        after_text = pipe.project.export_xml_text()
        pipe.save_export("export_after.xml", after_text)
        pipe.diff = gate.diff_summary(before_text, after_text)
        result["diff_summary"] = pipe.diff
        if require_diff:
            pipe.add_check(receipts.make_check("content_changed", True,
                                               not pipe.diff.get("equal")))
            if pipe.diff.get("equal") and not allow_no_change:
                exc = Gx3Error("NO_CHANGE", "operation produced no change", stage="verify",
                               exit_code=EXIT_VERIFY)
                receipt = pipe.finish_receipt("no_op", recover_note=str(exc))
                exc.receipt = pipe._receipt_path
                exc.run_id = pipe.run_id
                raise exc
        try:
            after_flags = pipe.project.flags()
            pipe.after = {
                "file_sha256": state.sha256_file(pipe.project.path)
                if pipe.project.path and os.path.isfile(pipe.project.path) else None,
                "flags": {"compiled": bool(after_flags.get("compiled")),
                          "modified": bool(after_flags.get("modified"))},
                "state_hash": state.state_hash(
                    state.sha256_file(pipe.project.path)
                    if pipe.project.path and os.path.isfile(pipe.project.path) else "",
                    after_flags),
            }
        except Exception:  # noqa: BLE001
            pass
    receipt = pipe.finish_receipt("committed", diff_summary=pipe.diff or {})
    result.update(outcome="committed", receipt=receipt["path"], checks=pipe.checks,
                  steps=pipe.steps, diff_summary=pipe.diff or {},
                  receipt_data=receipt)
    return result


def _persist_verify(pipe, warm_text, *, outcome_prefix=""):
    """After a successful save: sha/flags, cold reopen, fingerprint, receipt."""
    after_sha = state.sha256_file(pipe.project.path) \
        if pipe.project.path and os.path.isfile(pipe.project.path) else None
    try:
        flags_after = pipe.project.flags()
    except (HostError, GxError, Gx3Error) as exc:
        # the file was already saved: a dead/timed-out host here must be
        # classified and recorded, never escape as a bare HostError
        _host_death(pipe, exc, "flags", None)
    pipe.after = {
        "file_sha256": after_sha,
        "flags": {"compiled": bool(flags_after.get("compiled")),
                  "modified": bool(flags_after.get("modified"))},
        "state_hash": state.state_hash(after_sha or "", flags_after),
    }
    pipe.add_check(receipts.make_check("saved_file_exists", True, bool(after_sha)))
    try:
        cold = pipe.project.session.cold_reopen(pipe.project.path, warm_text)
    except Exception as exc:  # noqa: BLE001
        cold = {"ok": False, "errors": [str(exc)], "diff": None}
    if cold is None:
        cold = {"ok": False, "errors": ["cold reopen returned nothing"]}
    cold_public = {k: v for k, v in cold.items() if k != "export_text"}
    try:
        from . import fingerprint as _fp
        fp = _fp.fingerprint(pipe.project.path)
        offline_verify = {"level": fp.get("level"), "ok": bool(fp.get("ok")),
                          "sha256": fp.get("sha256"),
                          "fingerprint": _fp.fingerprint_summary(fp)}
    except Exception as exc:  # noqa: BLE001
        offline_verify = {"level": None, "ok": False, "sha256": None,
                          "error": str(exc)}
    pipe.steps.append({"name": "cold_reopen", "level": "C0", "decision": "allowed",
                       "rc": 0, "ok": bool(cold.get("ok"))})
    pipe.add_check(receipts.make_check("cold_reopen", True, bool(cold.get("ok"))))
    pipe.add_check(receipts.make_check("offline_fingerprint", True,
                                       bool(offline_verify.get("ok"))))
    if not (cold.get("ok") and offline_verify.get("ok")):
        exc = Gx3Error("COLD_REOPEN_FAILED",
                       "saved project failed cold reopen/offline verification: %s"
                       % "; ".join(cold.get("errors") or []),
                       stage="cold_reopen", exit_code=EXIT_VERIFY,
                       details={"cold_reopen": cold_public})
        receipt = pipe.finish_receipt("saved_unverified", checks=pipe.checks,
                                      cold_reopen=cold_public,
                                      offline_verify=offline_verify,
                                      extra=dict(pipe.extra_receipt,
                                                 canonical_sha256=cold.get("canonical_sha256")),
                                      recover_note="restore the backup and rerun; the "
                                                   "original stays intact in copy mode")
        exc.receipt = pipe._receipt_path
        exc.run_id = pipe.run_id
        raise exc
    try:
        lkg = state.update_lkg(pipe.project.path)
        pipe.backup = dict(pipe.backup or {}, lkg=True, lkg_path=lkg.get("path"))
    except Gx3Error:
        pass
    receipt = pipe.finish_receipt("committed", cold_reopen=cold_public,
                                  offline_verify=offline_verify,
                                  extra=dict(pipe.extra_receipt,
                                             canonical_sha256=cold.get("canonical_sha256")))
    return receipt, cold_public, offline_verify


def run_save(project, *, run_dir=None, dry_run=False, token=None):
    """Gate a bare ``save()`` call: backup, save, cold reopen, receipt.

    ``token`` binds the save to a previous preview (two-step/MCP): the token
    must match the preview's state hash, tool kind ``save`` and target and is
    validated before the host is asked to save (it stays unburned on refusal,
    the preview records/artifacts are never rewritten).  ``token`` with
    ``dry_run=True`` is verify-only: the binding is checked without consuming
    the token, nothing mutates, no token is re-issued and the record lands on
    ``verify_receipt(_N).json``.  Consumed != applied (G32): after an attempt
    that did not reach APPLIED (e.g. host death -> ``outcome_unknown``) the same
    token may be retried while every binding (state hash included) still
    validates; the terminal ``receipt.json`` is written only by the committed
    apply, the failed attempt lands on ``<outcome>_receipt(_N).json``.
    """
    pipe = Pipeline(project, "save", run_dir=run_dir, dry_run=dry_run, token=token)
    result = {"outcome": None, "run_id": pipe.run_id, "run_dir": pipe.run_dir,
              "checks": pipe.checks, "steps": pipe.steps, "warnings": pipe.warnings}
    before_text = pipeline_preflight(pipe, backup=True, export_snapshot=True)
    if dry_run:
        return pipeline_dry_run_finish(pipe)
    if token is not None:
        rec, code = state.validate_token(
            pipe.run_dir, token,
            state_hash=(pipe.before or {}).get("state_hash"), tool_kind="save",
            target=_canonical(project.path))
        if code:
            exc = Gx3Error(code, code.lower().replace("_", " "), stage="token",
                           exit_code=EXIT_REFUSED)
            # pre-mutation refusal: keep the preview records, its artifacts
            # (export_before.xml) and receipt.json untouched; token unburned
            pipe.finish_side_receipt("rejected", "refusal", recover_note=str(exc))
            exc.receipt = pipe._receipt_path
            exc.run_id = pipe.run_id
            raise exc
    # cleared to proceed: the deferred export artifact, then burn the token
    _write_before_export(pipe, before_text)
    if token is not None:
        state.consume_token(pipe.run_dir)
        pipe.extra_receipt["token"] = {"run_id": pipe.run_id, "consumed": True,
                                       "tool_kind": "save"}
    try:
        save_data = project._save_raw()
        pipe.step("save", ok=True, rc=0)
    except GxError as exc:
        mapped = _gx_error(exc, "save")
        pipe.step("save", ok=False, decision="error", error=exc.op)
        receipt = pipe.finish_receipt("outcome_unknown", recover_note=str(mapped))
        mapped.receipt = pipe._receipt_path
        mapped.run_id = pipe.run_id
        raise mapped from exc
    except (HostError, Gx3Error) as exc:
        return _host_death(pipe, exc, "save", result)
    try:
        warm = project.export_xml_text()
    except (HostError, GxError, Gx3Error) as exc:
        # save already succeeded: a post-save host read failure is an
        # outcome_unknown attempt, never a bare HostError and never committed
        return _host_death(pipe, exc, "export_after", result)
    pipe.save_export("export_after.xml", warm)
    pipe.diff = gate.diff_summary(before_text, warm)
    receipt, cold, offline = _persist_verify(pipe, warm)
    if token is not None:
        try:
            state.mark_token_applied(pipe.run_dir)
        except Exception:  # noqa: BLE001
            pass
    result.update(outcome="committed", receipt=receipt["path"], checks=pipe.checks,
                  steps=pipe.steps, diff_summary=pipe.diff, save=save_data,
                  cold_reopen=cold, offline_verify=offline, backup=pipe.backup,
                  receipt_data=receipt)
    return result


def run_action(project, op, action, *, run_dir=None, dry_run=False, consent=False,
               backup=True, snapshot=True, require_diff=False, checks_fn=None,
               spec=None, token=None, export_after=True):
    """Generic verified host action (build, rebuild, object ops, import-plc-format).

    ``token`` behave like :func:`run_save`: validated before the deferred
    ``export_before.xml`` is written and before the token is consumed; ``token``
    with ``dry_run=True`` is verify-only (``verify_receipt(_N).json``).  A
    consumed-but-not-APPLIED token may be retried while its bindings still
    validate (G32); non-committed token attempts never occupy ``receipt.json``.
    """
    pipe = Pipeline(project, op, run_dir=run_dir, dry_run=dry_run, consent=consent,
                    token=token)
    result = {"outcome": None, "run_id": pipe.run_id, "run_dir": pipe.run_dir,
              "checks": pipe.checks, "steps": pipe.steps, "warnings": pipe.warnings}
    before_text = pipeline_preflight(pipe, backup=backup, export_snapshot=snapshot)
    if dry_run:
        return pipeline_dry_run_finish(pipe)
    if token is not None:
        rec, code = state.validate_token(
            pipe.run_dir, token,
            state_hash=(pipe.before or {}).get("state_hash"), tool_kind=op,
            target=_canonical(project.path))
        if code:
            exc = Gx3Error(code, code.lower().replace("_", " "), stage="token",
                           exit_code=EXIT_REFUSED)
            # a pre-mutation token refusal must not occupy receipt.json, rewrite
            # the preview records or overwrite the preview's export_before.xml:
            # the token stays unburned and a retry after fixing the drift succeeds
            pipe.finish_side_receipt("rejected", "refusal", recover_note=str(exc))
            exc.receipt = pipe._receipt_path
            exc.run_id = pipe.run_id
            raise exc
    # cleared to proceed: the deferred export artifact, then burn the token
    _write_before_export(pipe, before_text)
    if token is not None:
        state.consume_token(pipe.run_dir)
    try:
        data = action(project, pipe)
        pipe.step(op, ok=True, rc=0)
    except GxError as exc:
        mapped = _gx_error(exc, op)
        pipe.step(op, ok=False, decision="error", error=exc.op)
        receipt = pipe.finish_receipt("rejected", recover_note=str(mapped))
        mapped.receipt = pipe._receipt_path
        mapped.run_id = pipe.run_id
        raise mapped from exc
    except (HostError, Gx3Error) as exc:
        return _host_death(pipe, exc, op, result)
    result["data"] = data
    if isinstance(data, dict) and "errors" in data:
        errs = int(data.get("errors") or 0)
        pipe.add_check(receipts.make_check("errors", 0, errs))
        if errs != 0:
            code = "GX_BUILD_ERRORS" if op in ("build", "rebuild") else "VERIFY_FAILED"
            exc = Gx3Error(code, "%s reported %d error(s)" % (op, errs), stage=op,
                           exit_code=EXIT_VERIFY, details={"errors": errs})
            receipt = pipe.finish_receipt("rejected", recover_note=str(exc))
            exc.receipt = pipe._receipt_path
            exc.run_id = pipe.run_id
            raise exc
    if checks_fn:
        rows = checks_fn(pipe, data)
        if rows:
            pipe.checks.extend(rows)
            failed = gate.first_failed(rows)
            if failed:
                exc = Gx3Error(_readback_error_code(failed),
                               "verification failed: %s" % failed["name"],
                               stage="verify", exit_code=EXIT_VERIFY,
                               details={"check": failed})
                receipt = pipe.finish_receipt("rejected", recover_note=str(exc))
                exc.receipt = pipe._receipt_path
                exc.run_id = pipe.run_id
                raise exc
    if spec is not None:
        rows = gate.presence_checks(spec, project.export_xml_text())
        pipe.checks.extend(rows)
        failed = gate.first_failed(rows)
        if failed:
            exc = Gx3Error(_readback_error_code(failed),
                           "expected readback failed: %s" % failed["name"],
                           stage="verify", exit_code=EXIT_VERIFY,
                           details={"check": failed})
            receipt = pipe.finish_receipt("rejected", recover_note=str(exc))
            exc.receipt = pipe._receipt_path
            exc.run_id = pipe.run_id
            raise exc
    if snapshot and before_text is not None and export_after:
        try:
            after_text = project.export_xml_text()
        except (HostError, GxError, Gx3Error) as exc:
            return _host_death(pipe, exc, "export_after", result)
        pipe.save_export("export_after.xml", after_text)
        pipe.diff = gate.diff_summary(before_text, after_text)
        result["diff_summary"] = pipe.diff
        if require_diff:
            pipe.add_check(receipts.make_check("content_changed", True,
                                               not pipe.diff.get("equal")))
            if pipe.diff.get("equal"):
                exc = Gx3Error("NO_CHANGE", "operation produced no change",
                               stage="verify", exit_code=EXIT_VERIFY)
                receipt = pipe.finish_receipt("no_op", recover_note=str(exc))
                exc.receipt = pipe._receipt_path
                exc.run_id = pipe.run_id
                raise exc

    # Persist the action through the same gate as run_save: it is committed
    # only once the host save succeeded and the saved file passed warm-export
    # diff, cold reopen and offline fingerprint verification.  A post-save
    # host failure is outcome_unknown; a failed cold reopen is
    # saved_unverified; the token is marked APPLIED only after verification.
    try:
        save_data = project._save_raw()
        pipe.step("save", ok=True, rc=0)
    except GxError as exc:
        mapped = _gx_error(exc, "save")
        pipe.step("save", ok=False, decision="error", error=exc.op)
        pipe.after = {
            "file_sha256": state.sha256_file(project.path)
            if project.path and os.path.isfile(project.path) else None,
        }
        receipt = pipe.finish_receipt("outcome_unknown", recover_note=str(mapped))
        mapped.receipt = pipe._receipt_path
        mapped.run_id = pipe.run_id
        raise mapped from exc
    except (HostError, Gx3Error) as exc:
        return _host_death(pipe, exc, "save", result)
    result["save"] = save_data
    try:
        warm = project.export_xml_text()
    except (HostError, GxError, Gx3Error) as exc:
        return _host_death(pipe, exc, "export_after", result)
    pipe.save_export("export_after.xml", warm)
    if before_text is not None:
        pipe.diff = gate.diff_summary(before_text, warm)
        result["diff_summary"] = pipe.diff
    receipt, cold, offline = _persist_verify(pipe, warm)
    if token is not None:
        try:
            state.mark_token_applied(pipe.run_dir)
        except Exception:  # noqa: BLE001
            pass
    result.update(outcome="committed", receipt=receipt["path"], checks=pipe.checks,
                  steps=pipe.steps, diff_summary=pipe.diff or {},
                  cold_reopen=cold, offline_verify=offline, backup=pipe.backup,
                  receipt_data=receipt)
    return result


# ---------------------------------------------------------------------------
# XML/import mutation pipeline
# ---------------------------------------------------------------------------
def run_xml_change(project, op, *, payload_bytes=None, payload_path=None,
                   payload_kind="xml", spec=None, rebuild=True, save=True,
                   dry_run=False, run_dir=None, consent=False, token=None,
                   expected_after_text=None, validate_payload=True,
                   no_op_rejected=True, extra_checks=None, before_text=None,
                   build_mode=None, strict=True, preflight_backup=True,
                   allow_no_change=False, import_flags=0, import_mode=1,
                   backup_meta=None):
    """Run one import/rebuild/save mutation through the strict gate.

    Returns a dict with the outcome, receipt, checks, steps, diff summary plus
    the raw ``import`` / ``rebuild`` / ``save`` host data when those steps ran.
    Raises :class:`Gx3Error` on refusal/rejection/verification failure/
    outcome-unknown; the receipt path is carried in ``exc.details``/
    ``exc.receipt`` when one was written.

    Two-step token apply (M1): a call that presents ``token`` never owns the
    preview records (``preview.json`` / ``preview_receipt.json``), never
    re-issues the supplied token and never overwrites the preview's
    ``payload.xml`` / ``export_before.xml`` before the binding is verified
    (pre-mutation refusals land on ``refusal_receipt(_N).json`` with the token
    unburned).  With ``dry_run=True`` such a call is verify-only: the token
    binding (state hash, payload hash, tool kind, target) is checked without
    consuming it, nothing mutates, no token is created or returned, and the
    record lands on ``verify_receipt(_N).json``.  Consumed != applied (G32): a
    token consumed by an attempt that did not reach APPLIED (post-consume
    rejection, ``outcome_unknown``, ``saved_unverified``) may be retried with
    the same token while every binding -- state hash included -- still
    validates; TOKEN_REPLAYED only once APPLIED.  A non-committed token attempt
    writes ``<outcome>_receipt(_N).json`` and never occupies ``receipt.json``,
    which stays reserved for the committed (APPLIED) apply.
    """
    pipe = Pipeline(project, op, run_dir=run_dir, dry_run=dry_run, consent=consent,
                    token=token, strict=strict)
    result = {"outcome": None, "run_id": pipe.run_id, "run_dir": pipe.run_dir,
              "checks": pipe.checks, "steps": pipe.steps, "warnings": pipe.warnings,
              "gui_actions": pipe.gui_actions}

    # 1) policy before any host call
    try:
        pipe.guard()
    except Gx3Error as exc:
        exc.run_id = pipe.run_id
        raise

    if project.path:
        state.assert_path_allowed(project.path)
    _refuse_reused_run_dir(pipe)

    steps_before = len(pipe.steps)

    # 2) preflight: backup, sha, flags, export snapshot
    try:
        pipe.before, pipe.backup = _file_before(project, backup=preflight_backup)
        if pipe.backup is None and backup_meta is not None:
            pipe.backup = backup_meta
        pipe.step("preflight", ok=True)
        pipe.add_check(receipts.make_check("preflight_ok", True, True))
    except Gx3Error as exc:
        exc.run_id = pipe.run_id
        pipe.record_refusal(exc)
        raise

    # payload: path or bytes; record the metadata only for now (R5: the
    # payload.xml artifact is written after the token binding is verified, so a
    # refused token apply never overwrites the preview's payload.xml)
    if payload_bytes is None and payload_path is not None:
        with open(payload_path, "rb") as handle:
            payload_bytes = handle.read()
    if payload_bytes is not None:
        pipe.payload_meta(payload_bytes, kind=payload_kind)

    # export snapshot (host read only; the export_before.xml artifact is
    # written once the call is cleared to proceed)
    if before_text is None:
        try:
            before_text = project.export_xml_text()
        except Exception as exc:  # noqa: BLE001
            pipe.before = pipe.before or {}
            raise Gx3Error("HOST_UNAVAILABLE", "could not export the project before the change: %s" % exc,
                           stage="preflight", details={"op": op})

    # 3) validation + no-change preview
    payload_text = None
    if payload_kind == "xml" and payload_bytes is not None:
        try:
            payload_text = payload_bytes.decode("utf-16") if payload_bytes[:2] in (
                b"\xff\xfe", b"\xfe\xff") else payload_bytes.decode("utf-8-sig")
        except (UnicodeDecodeError, ValueError) as exc:
            raise Gx3Error("INVALID_INPUT", "payload is not valid XML text: %s" % exc,
                           stage="validate", exit_code=EXIT_REFUSED)
        if validate_payload:
            report = validators.validate_export(payload_text)
            pipe.validations = receipts.summarize_validations(report)
            pipe.add_check(receipts.make_check("payload_validator_errors", 0, report["errors"]))
            if report["errors"] > 0:
                exc = Gx3Error("VALIDATION_FAILED",
                               "payload validation reported %d error(s)" % report["errors"],
                               stage="validate", exit_code=EXIT_REFUSED,
                               details={"findings": report["findings"][:50]})
                exc.run_id = pipe.run_id
                pipe.write_preview({"run_id": pipe.run_id, "op": op,
                                    "before_file_sha256": pipe.before.get("file_sha256"),
                                    "payload_sha256": pipe.payload.get("sha256"),
                                    "validations": pipe.validations,
                                    "no_change": False, "created_at": state.now_iso()})
                if pipe.apply_with_token:
                    # a validation failure on an apply call must not rewrite the
                    # preview record/receipt nor occupy receipt.json
                    pipe.finish_side_receipt("rejected", "refusal",
                                             recover_note=str(exc))
                else:
                    pipe.finish_receipt("rejected", recover_note=str(exc))
                exc.receipt = pipe._receipt_path
                raise exc

    no_change = False
    local_diff = None
    if expected_after_text is not None:
        local_diff = gate.diff_summary(before_text, expected_after_text)
        no_change = bool(local_diff.get("equal"))
        if pipe.payload is not None:
            pipe.payload["no_change"] = no_change

    preview = {
        "run_id": pipe.run_id,
        "op": op,
        "target_canonical_path": _canonical(project.path),
        "before_file_sha256": pipe.before.get("file_sha256"),
        "flags": pipe.before.get("flags"),
        "payload_sha256": (pipe.payload or {}).get("sha256"),
        "changes_summary": {"spec": spec or {}, "diff": local_diff},
        "validations": pipe.validations,
        "created_at": state.now_iso(),
        "no_change": no_change,
        "dry_run": pipe.dry_run,
    }
    pipe.write_preview(preview)
    result["preview"] = preview

    # 4) token binding: validate before ANY run-dir artifact the preview also
    # owns (payload.xml / export_before.xml) is written; the token is consumed
    # only once the call actually enters the mutation (step 6).  A token-bearing
    # dry_run is verify-only: the binding is checked, nothing is consumed.
    if token is not None:
        rec, code = state.validate_token(
            pipe.run_dir, token,
            state_hash=pipe.before.get("state_hash"),
            payload_hash=(pipe.payload or {}).get("sha256"),
            tool_kind=op, target=_canonical(project.path))
        if code:
            exc = Gx3Error(code, code.lower().replace("_", " "), stage="token",
                           exit_code=EXIT_REFUSED)
            # pre-mutation refusal: keep the preview records, the preview's
            # payload.xml/export_before.xml and receipt.json untouched and the
            # token unburned (the refusal lands on its own path)
            pipe.finish_side_receipt("rejected", "refusal", recover_note=str(exc))
            exc.receipt = pipe._receipt_path
            exc.run_id = pipe.run_id
            raise exc

    # 5) dry-run / no-change: no import, no host mutation
    if pipe.dry_run or no_change:
        outcome = "no_op" if no_change else "preview"
        if no_change:
            pipe.add_check(receipts.make_check("no_change", True, True))
        else:
            pipe.add_check(receipts.make_check("dry_run_no_import", 0, 0))
        # verify the file and flags did not move
        flags_now = project.flags()
        pipe.add_check(receipts.make_check(
            "file_unchanged",
            pipe.before.get("file_sha256"),
            state.sha256_file(project.path) if project.path and os.path.isfile(project.path) else None))
        pipe.add_check(receipts.make_check(
            "flags_unchanged", pipe.before.get("flags"),
            {"compiled": bool(flags_now.get("compiled")),
             "modified": bool(flags_now.get("modified"))}))
        pipe.step("preview" if not pipe.dry_run else "dry_run", ok=True)
        if local_diff is not None:
            pipe.diff = local_diff
        if pipe.apply_with_token:
            # verify-only (token + dry_run) or no-change token apply: never
            # rewrite the preview records or occupy receipt.json, never write
            # the preview's payload.xml/export_before.xml, and never re-issue the
            # supplied token (single-use, still unburned)
            role = "verify" if pipe.dry_run else "no_op"
            receipt = pipe.finish_side_receipt(outcome, role,
                                               diff_summary=pipe.diff or {})
            result.update(outcome=outcome, receipt=receipt["path"],
                          checks=pipe.checks, steps=pipe.steps,
                          diff_summary=pipe.diff or {}, preview=preview,
                          receipt_data=receipt, token=None,
                          verify_only=bool(pipe.dry_run))
            return result
        # a preview / no-change call owns the preview records, its artifacts
        # and (for outcome=preview) a fresh token
        pipe.save_export("export_before.xml", before_text)
        if payload_bytes is not None:
            pipe.write_payload(payload_bytes, kind=payload_kind,
                               name="payload.xml" if payload_kind == "xml"
                               else "payload.bin")
        token = _issue_preview_token(pipe) if outcome == "preview" else None
        receipt = pipe.finish_preview_receipt(outcome, diff_summary=pipe.diff or {})
        result.update(outcome=outcome, receipt=receipt["path"], checks=pipe.checks,
                      steps=pipe.steps, diff_summary=pipe.diff or {},
                      preview=preview, receipt_data=receipt, token=token)
        return result

    # 6) cleared to proceed: write the run-dir artifacts the preview also owns
    # (byte-identical by the token binding: payload hash and state hash match),
    # then consume the token and mutate
    _write_before_export(pipe, before_text)
    if payload_bytes is not None:
        _write_or_preserve_payload(pipe, payload_bytes, payload_kind)
    if token is not None:
        state.consume_token(pipe.run_dir)
        pipe.extra_receipt["token"] = {"run_id": pipe.run_id,
                                       "consumed": True, "tool_kind": op}

    # 7) import
    payload_on_disk = pipe.artifacts.get("payload")
    if payload_on_disk is None and payload_path is not None:
        payload_on_disk = payload_path
    import_data = None
    try:
        import_data = project._import_xml_raw(payload_on_disk, flags=import_flags,
                                              mode=import_mode)
        pipe.step("import", ok=True, rc=0, errors=int(import_data.get("errors") or 0))
    except GxError as exc:
        pipe.step("import", ok=False, decision="error", error=exc.op)
        pipe.after = {"file_sha256": state.sha256_file(project.path)
                      if project.path and os.path.isfile(project.path) else None}
        mapped = _gx_error(exc, "import")
        pipe.add_check(receipts.make_check("import_errors", 0, None, False))
        receipt = pipe.finish_receipt("rejected", recover_note=str(mapped))
        mapped.receipt = pipe._receipt_path
        mapped.run_id = pipe.run_id
        raise mapped from exc
    except (HostError, Gx3Error) as exc:
        return _host_death(pipe, exc, "import", result)

    errors = int(import_data.get("errors") or 0)
    result["import"] = import_data
    pipe.add_check(receipts.make_check("import_errors", 0, errors))
    if errors != 0:
        pipe.after = {"file_sha256": state.sha256_file(project.path)
                      if project.path and os.path.isfile(project.path) else None}
        exc = Gx3Error("GX_IMPORT_ERRORS",
                       "import reported %d error(s); refusing to rebuild/save" % errors,
                       stage="import", gx_code=0x6403, exit_code=EXIT_VERIFY,
                       details={"errors": errors, "gx_code": "0x00006403"})
        receipt = pipe.finish_receipt("rejected", recover_note=str(exc))
        exc.receipt = pipe._receipt_path
        exc.run_id = pipe.run_id
        raise exc

    # 8) rebuild
    if rebuild:
        try:
            rebuild_data = project._rebuild_raw()
            result["rebuild"] = rebuild_data
        except GxError as exc:
            mapped = _gx_error(exc, "rebuild")
            receipt = pipe.finish_receipt("rejected", recover_note=str(mapped))
            mapped.receipt = pipe._receipt_path
            mapped.run_id = pipe.run_id
            raise mapped from exc
        except (HostError, Gx3Error) as exc:
            return _host_death(pipe, exc, "rebuild", result)
        r_errors = int(rebuild_data.get("errors") or 0)
        pipe.step("rebuild", ok=r_errors == 0, errors=r_errors,
                  warnings=int(rebuild_data.get("warnings") or 0),
                  check_warnings=int(rebuild_data.get("check_warnings") or 0))
        pipe.add_check(receipts.make_check("rebuild_errors", 0, r_errors))
        pipe.add_check({"name": "rebuild_warnings", "want": 0,
                        "got": int(rebuild_data.get("warnings") or 0),
                        "ok": True, "gating": False})
        pipe.add_check({"name": "check_warnings", "want": 0,
                        "got": int(rebuild_data.get("check_warnings") or 0),
                        "ok": True, "gating": False})
        if r_errors != 0:
            pipe.after = {"file_sha256": state.sha256_file(project.path)
                          if project.path and os.path.isfile(project.path) else None}
            exc = Gx3Error("GX_BUILD_ERRORS",
                           "rebuild reported %d error(s); refusing to save" % r_errors,
                           stage="rebuild", exit_code=EXIT_VERIFY,
                           details={"errors": r_errors})
            receipt = pipe.finish_receipt("rejected", recover_note=str(exc))
            exc.receipt = pipe._receipt_path
            exc.run_id = pipe.run_id
            raise exc

    # 9) verify: export, validate, diff, expected readback
    try:
        after_text = project.export_xml_text()
    except Exception as exc:  # noqa: BLE001
        mapped = Gx3Error("HOST_UNAVAILABLE", "could not export after the change: %s" % exc,
                          stage="verify")
        receipt = pipe.finish_receipt("rejected", recover_note=str(mapped))
        mapped.receipt = pipe._receipt_path
        mapped.run_id = pipe.run_id
        raise mapped from exc
    pipe.save_export("export_after.xml", after_text)
    pipe.diff = gate.diff_summary(before_text, after_text)
    result["diff_summary"] = pipe.diff
    after_report = validators.validate_export(after_text)
    pipe.steps.append({"name": "verify", "level": "C0", "decision": "allowed", "rc": 0,
                       "ok": bool(after_report["ok"])})
    pipe.add_check(receipts.make_check("content_changed", True,
                                       not bool(pipe.diff.get("equal"))))
    if no_op_rejected and pipe.diff.get("equal"):
        exc = Gx3Error("NO_OP_IMPORT",
                       "import reported success but the project content did not change",
                       stage="verify", exit_code=EXIT_VERIFY)
        receipt = pipe.finish_receipt("rejected", recover_note=str(exc))
        exc.receipt = pipe._receipt_path
        exc.run_id = pipe.run_id
        raise exc
    # expected readback
    readback = []
    if spec:
        readback.extend(gate.presence_checks(spec, after_text))
    if extra_checks:
        readback.extend(extra_checks(after_text, before_text))
    pipe.checks.extend(readback)
    failed = gate.first_failed(readback)
    if failed:
        code = _readback_error_code(failed)
        exc = Gx3Error(code, "expected readback failed: %s" % failed["name"],
                       stage="verify", exit_code=EXIT_VERIFY,
                       details={"check": failed})
        receipt = pipe.finish_receipt("rejected", recover_note=str(exc))
        exc.receipt = pipe._receipt_path
        exc.run_id = pipe.run_id
        raise exc

    # 10) save + cold reopen
    cold = None
    offline_verify = None
    after_sha_before_save = state.sha256_file(project.path) \
        if project.path and os.path.isfile(project.path) else None
    if save:
        try:
            save_data = project._save_raw()
            result["save"] = save_data
            pipe.step("save", ok=True, rc=0)
        except GxError as exc:
            mapped = _gx_error(exc, "save")
            pipe.step("save", ok=False, decision="error", error=exc.op)
            receipt = pipe.finish_receipt("outcome_unknown", recover_note=str(mapped))
            mapped.receipt = pipe._receipt_path
            mapped.run_id = pipe.run_id
            raise mapped from exc
        except (HostError, Gx3Error) as exc:
            return _host_death(pipe, exc, "save", result)

        after_sha = state.sha256_file(project.path) if os.path.isfile(project.path) else None
        try:
            flags_after = project.flags()
        except (HostError, GxError, Gx3Error) as exc:
            # post-save host read: classify and record (never a bare HostError)
            return _host_death(pipe, exc, "flags", result)
        pipe.after = {
            "file_sha256": after_sha,
            "flags": {"compiled": bool(flags_after.get("compiled")),
                      "modified": bool(flags_after.get("modified"))},
            "state_hash": state.state_hash(after_sha or "", flags_after),
        }
        pipe.add_check(receipts.make_check("saved_file_exists", True,
                                           bool(after_sha)))
        pipe.add_check({"name": "saved_file_changed", "want": True,
                        "got": after_sha_before_save != after_sha,
                        "ok": True, "gating": False})
        # cold reopen: fresh host, read-only, compare exported content
        warm_text = after_text
        try:
            cold = project.session.cold_reopen(project.path, warm_text)
        except Exception as exc:  # noqa: BLE001
            cold = {"ok": False, "errors": [str(exc)], "diff": None}
        if cold is None:
            cold = {"ok": False, "errors": ["cold reopen returned nothing"]}
        try:
            from . import fingerprint as _fp
            fp = _fp.fingerprint(project.path)
            offline_verify = {"level": fp.get("level"), "ok": bool(fp.get("ok")),
                              "sha256": fp.get("sha256"),
                              "fingerprint": _fp.fingerprint_summary(fp)}
        except Exception as exc:  # noqa: BLE001
            fp = None
            offline_verify = {"level": None, "ok": False, "sha256": None,
                              "error": str(exc)}
        pipe.steps.append({"name": "cold_reopen", "level": "C0", "decision": "allowed",
                           "rc": 0, "ok": bool(cold.get("ok"))})
        pipe.add_check(receipts.make_check("cold_reopen", True, bool(cold.get("ok"))))
        pipe.add_check(receipts.make_check("offline_fingerprint", True,
                                           bool(offline_verify.get("ok"))))
        cold_ok = bool(cold.get("ok")) and bool(offline_verify.get("ok"))
        if not cold_ok:
            exc = Gx3Error("COLD_REOPEN_FAILED",
                           "saved project failed cold reopen/offline verification: %s"
                           % "; ".join(cold.get("errors") or []),
                           stage="cold_reopen", exit_code=EXIT_VERIFY,
                           details={"cold_reopen": {k: v for k, v in cold.items()
                                                    if k != "export_text"}})
            receipt = pipe.finish_receipt(
                "saved_unverified", checks=pipe.checks,
                cold_reopen={k: v for k, v in cold.items() if k != "export_text"},
                offline_verify=offline_verify,
                recover_note="restore the backup and rerun; copy mode keeps the original intact")
            exc.receipt = pipe._receipt_path
            exc.run_id = pipe.run_id
            raise exc
        try:
            lkg = state.update_lkg(project.path)
            pipe.backup = dict(pipe.backup or {}, lkg=True, lkg_path=lkg.get("path"))
        except Gx3Error:
            pass
        if token is not None:
            state.mark_token_applied(pipe.run_dir)
        outcome = "committed"
    else:
        after_sha = state.sha256_file(project.path) \
            if project.path and os.path.isfile(project.path) else None
        try:
            flags_after = project.flags()
        except (HostError, GxError, Gx3Error) as exc:
            return _host_death(pipe, exc, "flags", result)
        pipe.after = {
            "file_sha256": after_sha,
            "flags": {"compiled": bool(flags_after.get("compiled")),
                      "modified": bool(flags_after.get("modified"))},
            "state_hash": state.state_hash(after_sha or "", flags_after),
        }
        if token is not None:
            state.mark_token_applied(pipe.run_dir)
        outcome = "committed"

    receipt = pipe.finish_receipt(
        outcome,
        cold_reopen=({k: v for k, v in cold.items() if k != "export_text"}
                     if cold is not None else None),
        offline_verify=offline_verify,
        extra=dict(pipe.extra_receipt, persisted=bool(save),
                   canonical_sha256=(xmldiff.canonical_hash(after_text)
                                     if after_text else None)))
    result.update(outcome=outcome, receipt=receipt["path"], checks=pipe.checks,
                  steps=pipe.steps, diff_summary=pipe.diff,
                  cold_reopen=({k: v for k, v in cold.items() if k != "export_text"}
                               if cold is not None else None),
                  offline_verify=offline_verify, backup=pipe.backup,
                  payload=pipe.payload, preview=preview, receipt_data=receipt,
                  run_dir=pipe.run_dir)
    return result


def _gx_error(exc, op):
    from .errors import error_for_gx
    return error_for_gx(op, exc.rc, exc.hr, exc.data)


def _host_death(pipe, exc, stage, result):
    code = "OUTCOME_UNKNOWN"
    message = "host failed during %s: %s" % (stage, exc)
    exit_code = EXIT_FAILURE
    if isinstance(exc, Gx3Error) and exc.code == "HOST_TIMEOUT":
        code = "HOST_TIMEOUT"
        exit_code = exc.exit_code
    pipe.step(stage, ok=False, decision="error", error=str(exc))
    mapped = Gx3Error(code, message, stage=stage, exit_code=exit_code,
                      retriable=False, details={"cause": str(exc)})
    try:
        receipt = pipe.finish_receipt("outcome_unknown", recover_note=str(mapped))
        mapped.receipt = pipe._receipt_path
    except Gx3Error:
        pass
    mapped.run_id = pipe.run_id
    raise mapped from exc


def _readback_error_code(failed):
    name = failed.get("name", "")
    if name.startswith("pou_") and name.endswith("_present"):
        return "PROGRAM_NOT_CREATED"
    if name.startswith("body_") or name.endswith("_nonempty"):
        return "BODY_NOT_FOUND"
    if name.startswith("comment"):
        return "COMMENT_COUNT_UNCHANGED"
    return "VERIFY_FAILED"
