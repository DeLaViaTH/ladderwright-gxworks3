"""High-level Python wrapper around Gxw3Host.exe (M0 gate + M1 transaction)."""
from __future__ import annotations

import json
import os
import re
import tempfile
import time

from . import (authoring, commit, gate, policy, receipts, sim_state, simui, state,
               validators, xmldiff)
from .errors import (EXIT_FAILURE, EXIT_REFUSED, EXIT_VERIFY, Gx3Error, error_for_gx,
                     format_hex_code)
from .host import GxError, Host, HostError, HostUnreachable

_DEVICE_RE = re.compile(r"^\s*([A-Za-z]+)\s*([0-9A-Fa-f]+)\s*$")
_BIT_PREFIXES = {"X", "Y", "M", "B", "L", "SM"}
_WORD_PREFIXES = {"D", "W", "R", "SD"}
_ALLOWED_WRITE_BITS = _BIT_PREFIXES
_ALLOWED_WRITE_WORDS = _WORD_PREFIXES
# Files GX Works3 marks as program data in GetFileListForDownload
PROGRAM_FILE_TYPES = {5, 16, 18, 34, 36}


def _device_parts(device):
    m = _DEVICE_RE.match(device)
    if not m:
        return None
    prefix = m.group(1).upper()
    text = m.group(2)
    try:
        if prefix in ("X", "Y"):
            number = int(text, 8)
        elif prefix == "B":
            number = int(text, 16)
        else:
            number = int(text, 10)
    except ValueError:
        return None
    base = (number // 16) * 16
    if prefix in ("X", "Y"):
        base_text = format(base, "o")
    elif prefix == "B":
        base_text = format(base, "X")
    else:
        base_text = str(base)
    return prefix, number, "K4" + prefix + base_text, number % 16


def _write_device_problems(bits=(), words=(), dwords=(), qwords=()):
    problems = []
    for group, allowed, family in ((bits, _ALLOWED_WRITE_BITS, "bits"),
                                   (words, _ALLOWED_WRITE_WORDS, "words"),
                                   (dwords, _ALLOWED_WRITE_WORDS, "dwords"),
                                   (qwords, _ALLOWED_WRITE_WORDS, "qwords")):
        for name in group or ():
            parts = _device_parts(str(name))
            if parts is None:
                problems.append((name, "not a device name"))
            elif parts[0] not in allowed:
                problems.append((name, "prefix %s is not allowed for %s" % (parts[0], family)))
    return problems


def _attach_instruction_warnings(result, findings):
    """Attach non-blocking instruction findings to a committed result (R3).

    The findings that did not block are reported as human-readable strings in
    ``result["warnings"]`` (the same list shape the pipeline uses, which the
    CLI envelope carries) and as the structured finding dicts in
    ``result["instruction_warnings"]``.  A result without warnings is returned
    unchanged.
    """
    warnings = authoring.instruction_warnings(findings)
    if not warnings or not isinstance(result, dict):
        return result
    messages = authoring.instruction_warning_messages(warnings)
    result["warnings"] = list(result.get("warnings") or []) + messages
    result["instruction_warnings"] = [dict(finding) for finding in warnings]
    return result


LANGUAGES = {
    "ladder": 1,
    "ld": 1,
    "st": 2,
    "sfc": 3,
    "fbd": 4,
    "fbd/ld": 4,
    "fld": 4,
}
ALREADY_SIMULATING = 0x1026
# Live 1.130 FX5U: a second View.StartSimulator on the same project returned
# hr=1, rc=0x1015 ("already" path); the catalog keeps 0x1026 for the older
# observed code, and both mean the simulator is already running.
ALREADY_SIMULATING_CODES = frozenset({0x1026, 0x1015})
# G36 (live, 2026-12-26): a simulator RESET click drops the Open Interface link
# for about 0.5-1.5 s.  While it re-establishes is_online reports false and a
# device read returns rc=0x01808201 (recorded in the error catalog).  A read is
# idempotent, so read_devices may wait for the link to come back; the RESET
# click itself also waits until is_online reports true before returning.
RESET_LINK_DOWN_RC = 0x01808201
LINK_RECOVERY_TIMEOUT = 5.0
LINK_RECOVERY_POLL = 0.2


class GxWorks3:
    """A GX Works3 Open Interface session (one host process)."""

    def __init__(self, host=None, run_dir=None, allow_gui_fallback=None, **host_kwargs):
        self.host = host or Host(**host_kwargs)
        self._owns_host = host is None
        self._catalog = None
        self._info = None
        self.run_dir = run_dir
        self.allow_gui_fallback = allow_gui_fallback
        self._projects = []

    def close(self):
        if self._owns_host:
            self.host.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def info(self):
        if self._info is None:
            self._info = self.host.check("info")
        return self._info

    def catalog(self):
        if self._catalog is None:
            self._catalog = self.host.check("catalog")
        return self._catalog

    def find_cpu(self, name):
        return self.host.check("find_cpu", name=name)

    def languages(self, cpu_id):
        return self.host.check("catalog_languages", cpu=int(cpu_id))

    # -- internal helpers ---------------------------------------------------
    def _security_context(self, project=None, need_sim=False):
        ctx = {
            "attached": bool(getattr(project, "attached", False)),
            "env_attach": policy.env_attach_enabled(),
            "readonly": bool(getattr(project, "readonly", False)),
            "target": "project",
            "owner": bool(getattr(project, "_sim_owner", False)),
            "sim_state": None,
            "allow_gui_fallback": self.allow_gui_fallback,
        }
        if need_sim and project is not None:
            if getattr(project, "_sim_owner", False):
                ctx["sim_state"] = "owned"
            else:
                try:
                    ctx["sim_state"] = "foreign" if project.is_simulating() else "not_running"
                except Exception:  # noqa: BLE001
                    ctx["sim_state"] = "unknown"
        return ctx

    def cold_reopen(self, path, warm_export=None):
        return commit.cold_reopen(
            path, warm_export,
            host_exe=getattr(self.host, "exe", None),
            log=getattr(self.host, "log_path", None))

    # -- open / attach / create ---------------------------------------------
    def open(self, path, readonly=False, timeout=60, ui=2, allow_locked=False):
        abs_path = os.path.abspath(path)
        if not readonly and not policy.env_attach_enabled():
            state.assert_path_allowed(abs_path)
        if policy.env_attach_enabled():
            # GX3_ATTACH: read-only attach for inspection; mutating calls are
            # refused later with ATTACH_NOT_ALLOWED before any host call.
            return self.attach(abs_path)
        if os.path.isfile(abs_path) and not allow_locked and state.is_file_locked(abs_path):
            raise Gx3Error("PROJECT_LOCKED_BY_USER",
                           "project is locked by another process: %s" % abs_path,
                           stage="preflight", exit_code=EXIT_REFUSED,
                           details={"path": abs_path})
        data = self.host.check(
            "open", path=abs_path, readonly=bool(readonly), timeout=int(timeout),
            ui=int(ui),
        )
        project = Project(self.host, data["id"], abs_path, attached=False,
                          readonly=bool(data.get("readonly", readonly)), session=self)
        return project

    def attach(self, path):
        """Attach to a project already opened in the GX Works3 GUI (read-only)."""
        abs_path = os.path.abspath(path)
        data = self.host.check("attach", path=abs_path)
        return Project(self.host, data["id"], abs_path, attached=True, readonly=True,
                       session=self)

    def create(self, path, cpu="FX5U", language="ladder", timeout=60, title=None,
               overwrite=False, run_dir=None):
        lang = LANGUAGES.get(language.lower(), None) if isinstance(language, str) else language
        if lang is None:
            raise ValueError("unknown language: %r" % (language,))
        abs_path = os.path.abspath(path)
        state.assert_path_allowed(abs_path)
        run_id = state.new_run_id()
        from . import registry as _registry
        pin_problems = _registry.check_host_pin(self.host)
        if pin_problems:
            raise Gx3Error("HOST_VERSION_MISMATCH", "; ".join(pin_problems),
                           stage="host", exit_code=EXIT_REFUSED,
                           details={"problems": pin_problems})
        ctx = self._security_context()
        ctx["target"] = "project_file_new"
        policy.assert_allowed("create", ctx, allow_gui_fallback=self.allow_gui_fallback,
                              run_id=run_id)
        backup = None
        if os.path.exists(abs_path):
            if not overwrite:
                raise Gx3Error("PROJECT_EXISTS",
                               "project already exists: %s" % abs_path,
                               stage="preflight", exit_code=EXIT_REFUSED)
            backup = state.backup_project(abs_path)
        fields = dict(path=abs_path, cpu_name=cpu, language=int(lang),
                      timeout=int(timeout))
        if title is not None:
            fields["title"] = title
        data = self.host.check("create", **fields)
        project = Project(self.host, data["id"], abs_path, attached=False,
                          readonly=False, session=self,
                          run_dir=run_dir if run_dir is not None else self.run_dir)
        pipe = commit.Pipeline(project, "create", run_dir=run_dir, run_id=run_id)
        pipe.before = {"file_sha256": None, "flags": None, "state_hash": None}
        pipe.backup = backup
        pipe.add_check(receipts.make_check("preflight_ok", True, True))
        pipe.step("preflight", ok=True)
        pipe.step("create", ok=True)
        exists = os.path.isfile(abs_path)
        pipe.add_check(receipts.make_check("project_created", True, exists))
        if exists:
            try:
                flags = project.flags()
                pipe.after = {
                    "file_sha256": state.sha256_file(abs_path),
                    "flags": {"compiled": bool(flags.get("compiled")),
                              "modified": bool(flags.get("modified"))},
                    "state_hash": state.state_hash(state.sha256_file(abs_path), flags),
                }
            except Exception:  # noqa: BLE001
                pass
        pipe.write_preview({"run_id": run_id, "op": "create",
                            "target_canonical_path": state.canonical_path(abs_path),
                            "created_at": state.now_iso(), "no_change": False})
        receipt = pipe.finish_receipt("committed" if exists else "preview",
                                      extra={"persisted": exists})
        project._last_receipt = receipt["path"]
        return project


class Project:
    """Handle to one project opened in a GX Works3 Open Interface session."""

    def __init__(self, host, call_id, path=None, attached=False, readonly=False,
                 session=None, run_dir=None):
        self.host = host
        self.id = call_id
        self.path = path
        self.attached = attached
        self.readonly = bool(readonly or attached)
        self.session = session
        self.run_dir = run_dir
        self._closed = False
        self._sim_owner = False
        self._sim_windows = []
        self._gui_actions = []
        self._last_receipt = None
        self._last_result = None

    # -- transport ----------------------------------------------------------
    def _call(self, op, allow=(), **fields):
        if self._closed:
            raise HostError("project is closed")
        fields["id"] = self.id
        return self.host.check(op, allow=allow, **fields)

    def _security_context(self, need_sim=False):
        session = getattr(self, "session", None)
        if session is not None:
            return session._security_context(self, need_sim=need_sim)
        ctx = {
            "attached": bool(getattr(self, "attached", False)),
            "env_attach": policy.env_attach_enabled(),
            "readonly": bool(getattr(self, "readonly", False)),
            "target": "project",
            "owner": bool(getattr(self, "_sim_owner", False)),
            "sim_state": None,
            "allow_gui_fallback": None,
        }
        if need_sim:
            if getattr(self, "_sim_owner", False):
                ctx["sim_state"] = "owned"
            else:
                try:
                    ctx["sim_state"] = "foreign" if self.is_simulating() else "not_running"
                except Exception:  # noqa: BLE001
                    ctx["sim_state"] = "unknown"
        return ctx

    def _raw_export_xml(self, path, format=1):
        data = self._call("export_xml", path=os.path.abspath(path), format=int(format))
        if int(data.get("errors") or 0) != 0 and not os.path.isfile(path):
            raise Gx3Error("GX_EXPORT_WARNING",
                           "export reported errors=%s and wrote no file" % data.get("errors"),
                           stage="export", details={"data": data})
        return data

    def export_xml_text(self):
        with tempfile.TemporaryDirectory(prefix="gxw3_") as td:
            path = os.path.join(td, "export.xml")
            self._raw_export_xml(path)
            text, _ = authoring.read_xml(path)
        return text

    def _import_xml_raw(self, path, flags=0, mode=1):
        return self._call("import_xml", path=os.path.abspath(path), flags=int(flags),
                          mode=int(mode), reserved="")

    def _rebuild_raw(self, label_assignment=2, check_program=1):
        return self._call("rebuild", label_assignment=int(label_assignment),
                          check_program=int(check_program))

    def _build_raw(self, allow=()):
        return self._call("build", allow=allow)

    def _save_raw(self):
        return self._call("save")

    def _precheck(self, op, consent=False):
        """Policy before any host read that precedes payload building."""
        ctx = self._security_context(need_sim=policy.classify(op).level in ("C3", "C5"))
        policy.assert_allowed(op, ctx, consent=consent,
                              allow_gui_fallback=ctx.get("allow_gui_fallback"))

    def _prepare_payload(self, op):
        """Policy + backup BEFORE exporting the project to build a payload."""
        self._precheck(op)
        self._pending_backup = None
        if self.path and os.path.isfile(self.path):
            self._pending_backup = state.backup_project(self.path)
        return self._pending_backup

    def _apply_import_pipeline(self, op, **kwargs):
        backup = getattr(self, "_pending_backup", None)
        self._pending_backup = None
        if backup is not None and "backup_meta" not in kwargs:
            kwargs["backup_meta"] = backup
            kwargs.setdefault("preflight_backup", False)
        result = commit.run_xml_change(self, op, **kwargs)
        self._last_result = result
        self._last_receipt = result.get("receipt")
        return result

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._sim_owner = False
        self.host.check("close", id=self.id)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        try:
            self.close()
        except Exception:
            pass

    # --- project info ---
    def plc_type(self):
        return self._call("plc_type")

    def info(self):
        """One-shot project summary (used by the session daemon / MCP)."""
        return {"plc_type": self.plc_type(), "flags": self.flags(),
                "pous": self.pous(), "global_labels": self.global_labels(),
                "sdts": self.sdts()}

    def flags(self):
        return self._call("flags")

    def is_compiled(self):
        return bool(self._call("flags")["compiled"])

    def is_modified(self):
        return bool(self._call("flags")["modified"])

    def pous(self, pou_type=0):
        return self._call("pous", pou_type=int(pou_type))

    def global_labels(self):
        return self._call("global_labels")

    def sdts(self):
        return self._call("sdts")

    # --- persistence -------------------------------------------------------
    def save(self, run_dir=None, dry_run=False, token=None):
        return commit.run_save(self, run_dir=run_dir, dry_run=dry_run, token=token)

    def save_as(self, path, title=None, save_type=0, consent=False, run_dir=None):
        target = os.path.abspath(path)
        state.assert_path_allowed(target)
        overwrite = os.path.exists(target)
        op = "save_as_overwrite" if overwrite else "save_as"
        pipe = commit.Pipeline(self, op, run_dir=run_dir, consent=consent)
        try:
            pipe.guard()
        except Gx3Error as exc:
            exc.run_id = pipe.run_id
            raise
        pipe.before, _ = commit._file_before(self, backup=False)
        if overwrite:
            pipe.backup = state.backup_project(target)
        pipe.add_check(receipts.make_check("preflight_ok", True, True))
        pipe.step("preflight", ok=True)
        pipe.write_preview({"run_id": pipe.run_id, "op": op,
                            "target": target, "created_at": state.now_iso()})
        fields = dict(path=target, save_type=int(save_type))
        if title is not None:
            fields["title"] = title
        try:
            data = self._call("save_as", **fields)
            pipe.step("save_as", ok=True)
        except GxError as exc:
            mapped = error_for_gx("save_as", exc.rc, exc.hr, exc.data)
            receipt = pipe.finish_receipt("rejected", recover_note=str(mapped))
            mapped.receipt = pipe._receipt_path
            raise mapped from exc
        self.path = target
        try:
            warm = self.export_xml_text()
        except (HostError, GxError, Gx3Error) as exc:
            # save_as already succeeded: a post-save host read failure must be
            # classified and recorded (outcome_unknown), never a bare HostError
            commit._host_death(pipe, exc, "export_after", None)
        pipe.save_export("export_after.xml", warm)
        self.path = target
        pipe.project = self
        receipt, cold, offline = commit._persist_verify(pipe, warm)
        result = {"outcome": "committed", "receipt": receipt["path"],
                  "run_id": pipe.run_id, "checks": pipe.checks, "steps": pipe.steps,
                  "save_as": data, "cold_reopen": cold, "offline_verify": offline,
                  "receipt_data": receipt}
        self._last_result = result
        self._last_receipt = receipt["path"]
        return result

    # --- import / export ---------------------------------------------------
    def export_xml(self, path, format=1):
        return self._raw_export_xml(path, format)

    def export_object_xml(self, path, name, object_type=0, format=1):
        return self._call(
            "export_object_xml",
            path=os.path.abspath(path),
            format=int(format),
            name=name,
            object_type=int(object_type),
        )

    def import_xml(self, path, flags=0, mode=1, dry_run=False, run_dir=None,
                   token=None, rebuild=True, save=True):
        # Non-dry-run import goes through the same strict gate as apply_xml:
        # rebuild + save + cold reopen are required before the token reaches
        # APPLIED and the outcome is committed.  ``dry_run`` stays a preview.
        return self._apply_import_pipeline(
            "import_xml", payload_path=path, payload_kind="xml", spec=None,
            rebuild=rebuild, save=save, dry_run=dry_run, run_dir=run_dir,
            token=token, import_flags=flags, import_mode=mode)

    # --- build -------------------------------------------------------------
    def build(self, allow=(), dry_run=False, run_dir=None):
        result = commit.run_action(
            self, "build", lambda p, _pipe: p._build_raw(allow),
            run_dir=run_dir, dry_run=dry_run, backup=True, snapshot=True,
            checks_fn=lambda p, data: [
                receipts.make_check("build_errors", 0, int(data.get("errors") or 0)),
                {"name": "build_warnings", "want": 0,
                 "got": int(data.get("warnings") or 0), "ok": True, "gating": False},
                {"name": "check_warnings", "want": 0,
                 "got": int(data.get("check_warnings") or 0), "ok": True,
                 "gating": False},
            ],
        )
        result["build"] = result.get("data")
        self._last_result = result
        self._last_receipt = result.get("receipt")
        return result

    def rebuild(self, label_assignment=2, check_program=1, dry_run=False, run_dir=None):
        result = commit.run_action(
            self, "rebuild",
            lambda p, _pipe: p._rebuild_raw(label_assignment, check_program),
            run_dir=run_dir, dry_run=dry_run, backup=True, snapshot=True,
            checks_fn=lambda p, data: [
                receipts.make_check("rebuild_errors", 0, int(data.get("errors") or 0)),
                {"name": "rebuild_warnings", "want": 0,
                 "got": int(data.get("warnings") or 0), "ok": True, "gating": False},
                {"name": "check_warnings", "want": 0,
                 "got": int(data.get("check_warnings") or 0), "ok": True,
                 "gating": False},
            ],
        )
        result["rebuild"] = result.get("data")
        self._last_result = result
        self._last_receipt = result.get("receipt")
        return result

    # --- objects -----------------------------------------------------------
    def comments(self, devices, context="", object_type=0x800, properties=-1):
        data = self._call(
            "comments",
            devices=list(devices),
            context=context,
            object_type=int(object_type),
            properties=int(properties),
        )
        return data["comments"]

    def rename_object(self, name, new_name, object_type=1, consent=False):
        result = commit.run_action(
            self, "rename_object",
            lambda p, _pipe: p._call("rename_object", name=name,
                                     new_name=new_name, object_type=int(object_type)),
            consent=consent, require_diff=True)
        self._last_result = result
        return result

    def delete_object(self, name, object_type=1, consent=False):
        result = commit.run_action(
            self, "delete_object",
            lambda p, _pipe: p._call("delete_object", name=name,
                                     object_type=int(object_type)),
            consent=consent, require_diff=True)
        self._last_result = result
        return result

    def change_plc_type(self, cpu, new_path="", overwrite=0, user="", password="",
                        consent=False):
        result = commit.run_action(
            self, "change_plc_type",
            lambda p, _pipe: p._call("change_plc_type", cpu_name=cpu, new_path=new_path,
                                     overwrite=int(overwrite), user=user,
                                     password=password),
            consent=consent, require_diff=False)
        self._last_result = result
        return result

    def verify(self, other_path, report_dir="", source_header="", destination_header=""):
        """Compare the project against another project file (read-only).

        GX Works3 1.130's ``SimpleVerifyProject`` returns rc 0x1001 when the
        report path is empty (live probe 20261226T233505: an empty report path
        fails, a temp file path succeeds with ``identical`` true).  The default
        empty ``report_dir`` therefore uses a temporary report file which is
        removed after the call; pass an explicit path to keep the report.
        """
        other = os.path.abspath(other_path)
        if report_dir:
            return self._call(
                "verify",
                other_path=other,
                report_dir=report_dir,
                source_header=source_header,
                destination_header=destination_header,
            )
        with tempfile.TemporaryDirectory(prefix="gxw3_verify_") as td:
            report = os.path.join(td, "verify_report.txt")
            return self._call(
                "verify",
                other_path=other,
                report_dir=report,
                source_header=source_header,
                destination_header=destination_header,
            )

    def error_message(self, code):
        return self._call("error_message", code=int(code)).get("message")

    # --- simulator / online ------------------------------------------------
    def is_online(self):
        return self._call("is_online")

    def is_simulating(self):
        return bool(self._call("sim_state")["status"])

    def _record_windows(self, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if simui.simulator_windows():
                    break
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.25)
        try:
            self._sim_windows = simui.simulator_windows()
        except Exception:  # noqa: BLE001
            self._sim_windows = []

    def _click_sim(self, label, *, timeout=10.0, collector=None, run_id=None):
        if not self._sim_owner:
            raise Gx3Error("SIMULATOR_FOREIGN",
                           "simulator is not owned by this invocation",
                           stage="policy", exit_code=EXIT_REFUSED)
        candidates = []
        backend = simui.get_backend()
        for hwnd in self._sim_windows:
            try:
                if backend.is_window(hwnd) and backend.title(hwnd) == simui.SIM_TITLE:
                    candidates.append(hwnd)
            except Exception:  # noqa: BLE001
                pass
        window = candidates[0] if len(candidates) == 1 else None
        if len(candidates) > 1:
            raise Gx3Error("GUI_TARGET_MISMATCH",
                           "ambiguous bound simulator windows: %s" % candidates,
                           stage="gui", exit_code=EXIT_REFUSED)
        win = simui.resolve_window(window, timeout=timeout)
        pid = simui.pid_of(win)
        button = simui.click(label, window=win, timeout=timeout)
        action = {"action": str(label).lower(), "window": win, "button": button,
                  "pid": pid, "title": simui.SIM_TITLE}
        self._gui_actions.append(action)
        if collector is not None:
            collector.append(action)
        policy.audit_gui_action("simui_click", hwnd=win, label=str(label), pid=pid,
                                run_id=run_id)
        return button

    def sim_start(self, wait=45.0, run_dir=None):
        ctx = self._security_context(need_sim=True)
        pipe = commit.Pipeline(self, "sim_start", run_dir=run_dir)
        try:
            pipe.guard()
        except Gx3Error:
            raise
        if ctx.get("sim_state") == "owned":
            pipe.add_check(receipts.make_check("simulation_started", True, True))
            pipe.step("sim_start", ok=True, already=True)
            receipt = pipe.finish_receipt("committed", extra={"already_simulating": True})
            self._last_receipt = receipt["path"]
            return True
        resp = self.host.call("sim_start", id=self.id)
        hr = int(resp.get("hr", 0))
        rc = int(resp.get("rc", 0))
        if hr < 0 or (rc != 0 and rc not in ALREADY_SIMULATING_CODES):
            mapped = error_for_gx("sim_start", rc, hr, resp.get("data"))
            receipt = pipe.finish_receipt("rejected", recover_note=str(mapped))
            mapped.receipt = pipe._receipt_path
            raise mapped
        deadline = time.time() + wait
        while time.time() < deadline:
            if self.is_simulating():
                self._sim_owner = True
                break
            time.sleep(0.5)
        started = bool(self._sim_owner)
        pipe.step("sim_start", ok=started, rc=rc)
        pipe.add_check(receipts.make_check("simulation_started", True, started))
        if not started:
            mapped = error_for_gx("sim_start", rc, hr, resp.get("data"))
            receipt = pipe.finish_receipt("rejected", recover_note=str(mapped))
            mapped.receipt = pipe._receipt_path
            raise mapped
        self._record_windows()
        extra = {"already_simulating": True} if rc in ALREADY_SIMULATING_CODES else None
        receipt = pipe.finish_receipt("committed", extra=extra)
        pipe.extra_receipt = None
        self._last_receipt = receipt["path"]
        return True

    def sim_stop(self, run_dir=None):
        ctx = self._security_context(need_sim=True)
        pipe = commit.Pipeline(self, "sim_stop", run_dir=run_dir)
        pipe.guard()
        data = self._call("sim_stop")
        self._sim_owner = False
        self._sim_windows = []
        pipe.step("sim_stop", ok=True)
        pipe.add_check(receipts.make_check("simulation_started", True, True))
        receipt = pipe.finish_receipt("committed")
        self._last_receipt = receipt["path"]
        return data

    # --- simulated PLC RUN / STOP / RESET (FX5U) --------------------------
    def _wait_online(self, timeout=LINK_RECOVERY_TIMEOUT):
        """Poll ``is_online`` until the link is back (True) or timeout (False).

        Used after a RESET click (G36): the link drops briefly while the
        simulator restarts and comes back on its own.  A read-style wait; it
        never raises (a probe error counts as "not online yet").
        """
        deadline = time.time() + max(0.0, float(timeout))
        while True:
            try:
                if self._call("is_online").get("online"):
                    return True
            except (GxError, HostError):
                pass
            if time.time() >= deadline:
                return False
            time.sleep(LINK_RECOVERY_POLL)

    def _plc_button(self, label, op, timeout=10.0, settle=0.5, run_dir=None):
        pipe = commit.Pipeline(self, op, run_dir=run_dir)
        pipe.guard()
        pipe.before, _ = commit._file_before(self, backup=False)
        pipe.add_check(receipts.make_check("preflight_ok", True, True))
        pipe.step("preflight", ok=True)
        pipe.write_preview({"run_id": pipe.run_id, "op": op, "created_at": state.now_iso()})
        try:
            hwnd = self._click_sim(label, timeout=timeout, collector=pipe.gui_actions,
                                   run_id=pipe.run_id)
        except Gx3Error as exc:
            receipt = pipe.finish_receipt("rejected", recover_note=str(exc))
            exc.receipt = pipe._receipt_path
            raise
        pipe.step("gui_" + label.lower(), ok=True, decision="allowed",
                  gui_action=str(label).lower())
        pipe.add_check(receipts.make_check("gui_action", str(label).lower(),
                                           str(label).lower()))
        if str(label).upper() == "RESET":
            if not self._wait_online(LINK_RECOVERY_TIMEOUT):
                pipe.warnings.append(
                    "simulator link was not observed online within %.1fs after RESET"
                    % LINK_RECOVERY_TIMEOUT)
        receipt = pipe.finish_receipt("committed", extra={
            "gui_actions": pipe.gui_actions})
        pipe.extra_receipt = None
        self._last_receipt = receipt["path"]
        return hwnd

    def plc_run(self, timeout=10.0, run_dir=None):
        return self._plc_button("RUN", "plc_run", timeout=timeout, settle=0.5,
                                run_dir=run_dir)

    def plc_stop(self, timeout=10.0, run_dir=None):
        return self._plc_button("STOP", "plc_stop", timeout=timeout, settle=0.5,
                                run_dir=run_dir)

    def plc_reset(self, timeout=10.0, run_dir=None):
        return self._plc_button("RESET", "plc_reset", timeout=timeout, settle=1.5,
                                run_dir=run_dir)

    def sim_buttons(self, timeout=10.0):
        window = None
        candidates = [w for w in self._sim_windows
                      if simui.get_backend().is_window(w)]
        if len(candidates) == 1:
            window = candidates[0]
        return simui.buttons(window=window, timeout=timeout)

    # --- devices -----------------------------------------------------------
    def read_devices(self, devices):
        """Read X/Y/M/B/L/SM bits and D/W/R/SD words from Simulator3 (or PLC).

        A read whose link is momentarily down (G36: rc=0x01808201 right after
        a RESET click) retries until the link comes back (bounded by
        ``LINK_RECOVERY_TIMEOUT``) because a read is idempotent; any other
        GxError is raised at once.  A session call that still fails surfaces
        the mapped Gx code (see the error catalog) without marking the session
        unknown -- reads never mutate the project.
        """
        requested = list(devices)
        plan = []
        for device in requested:
            parts = _device_parts(device)
            if parts is not None and parts[0] in _BIT_PREFIXES:
                plan.append((parts[2], parts[3]))
            else:
                plan.append((device, None))
        deadline = time.time() + LINK_RECOVERY_TIMEOUT
        while True:
            try:
                raw = self._call("read_devices",
                                 devices=[address for address, _ in plan])["values"]
                break
            except GxError as exc:
                if exc.rc != RESET_LINK_DOWN_RC or time.time() >= deadline:
                    raise
                time.sleep(LINK_RECOVERY_POLL)
        values = []
        for value, (address, bit) in zip(raw, plan):
            values.append(((int(value) >> bit) & 1) if bit is not None else int(value))
        return values

    def write_devices(self, bits=None, words=None, dwords=None, qwords=None,
                      run_dir=None):
        fields = {}
        if bits:
            fields["bits"] = {k: int(v) for k, v in bits.items()}
        if words:
            fields["words"] = {k: int(v) for k, v in words.items()}
        if dwords:
            fields["dwords"] = {k: int(v) for k, v in dwords.items()}
        if qwords:
            fields["qwords"] = {k: int(v) for k, v in qwords.items()}
        if not fields:
            raise ValueError("nothing to write")
        problems = _write_device_problems(bits or {}, words or {}, dwords or {},
                                          qwords or {})
        if problems:
            raise Gx3Error("DEVICE_NOT_ALLOWED",
                           "device write refused: %s" % ", ".join(
                               "%s (%s)" % p for p in problems),
                           stage="policy", exit_code=EXIT_REFUSED,
                           details={"problems": [list(p) for p in problems]})
        ctx = self._security_context(need_sim=True)
        if ctx.get("sim_state") != "owned":
            code = "SIMULATOR_FOREIGN" if ctx.get("sim_state") == "foreign" else "REAL_PLC_DISABLED"
            policy.audit("write_devices", "C3", "simulator", "refused", code)
            raise Gx3Error(code, "device write is allowed only on a simulator owned by this "
                           "invocation", stage="policy", exit_code=EXIT_REFUSED,
                           details={"sim_state": ctx.get("sim_state")})
        pipe = commit.Pipeline(self, "write_devices", run_dir=run_dir)
        pipe.guard()
        pipe.before, _ = commit._file_before(self, backup=False)
        pipe.add_check(receipts.make_check("preflight_ok", True, True))
        pipe.step("preflight", ok=True)
        pipe.write_preview({"run_id": pipe.run_id, "op": "write_devices",
                            "changes_summary": {"bits": list((bits or {}).keys()),
                                                "words": list((words or {}).keys()),
                                                "dwords": list((dwords or {}).keys()),
                                                "qwords": list((qwords or {}).keys())},
                            "created_at": state.now_iso()})
        try:
            data = self._call("write_devices", allow=(0x1026,), **fields)
            pipe.step("write_devices", ok=True)
        except GxError as exc:
            mapped = error_for_gx("write_devices", exc.rc, exc.hr, exc.data)
            receipt = pipe.finish_receipt("rejected", recover_note=str(mapped))
            mapped.receipt = pipe._receipt_path
            raise mapped from exc
        # readback
        readback = {}
        try:
            rdata = self._call("read_devices_run",
                               bits=list((bits or {}).keys()),
                               words=list((words or {}).keys()),
                               dwords=list((dwords or {}).keys()),
                               qwords=list((qwords or {}).keys()))
            for key in ("bits", "words", "dwords", "qwords"):
                vals = rdata.get(key) or []
                names = list(({"bits": bits, "words": words, "dwords": dwords,
                               "qwords": qwords}[key] or {}).keys())
                for name, value in zip(names, vals):
                    readback[name] = int(value)
        except Exception as exc:  # noqa: BLE001
            readback = {}
            pipe.warnings.append("readback failed: %s" % exc)
        want = {}
        want.update({k: int(v) for k, v in (bits or {}).items()})
        want.update({k: int(v) for k, v in (words or {}).items()})
        want.update({k: int(v) for k, v in (dwords or {}).items()})
        want.update({k: int(v) for k, v in (qwords or {}).items()})
        got = {k: readback.get(k) for k in want}
        ok = bool(readback) and all(got.get(k) == v for k, v in want.items())
        pipe.add_check(receipts.make_check("readback", want, got,
                                           ok if readback else True))
        if readback and not ok:
            exc = Gx3Error("READBACK_MISMATCH",
                           "device readback does not match the written values",
                           stage="verify", exit_code=EXIT_VERIFY,
                           details={"want": want, "got": got})
            receipt = pipe.finish_receipt("rejected", recover_note=str(exc))
            exc.receipt = pipe._receipt_path
            raise exc
        receipt = pipe.finish_receipt("committed", extra={"readback": readback})
        self._last_receipt = receipt["path"]
        result = dict(data or {})
        result.update({"readback": readback, "outcome": "committed",
                       "receipt": receipt["path"], "checks": pipe.checks,
                       "steps": pipe.steps, "run_id": pipe.run_id})
        return result

    def stimulate(self, bits=None, words=None, dwords=None, qwords=None,
                  run_dir=None):
        """Simulator stimulation helper: write input devices to the owned simulator.

        Thin wrapper over :meth:`write_devices` (same arguments, same C3 policy
        and receipt, same return shape).  Use bit names such as ``X0``/``M0``
        (block forms like ``K4X0`` are refused before the host); a readback
        check is recorded and a mismatch raises ``READBACK_MISMATCH``.  The
        devices are written only on a simulator started by this invocation: a
        foreign simulation raises ``SIMULATOR_FOREIGN`` and no owned simulation
        (the real-PLC path) raises ``REAL_PLC_DISABLED``.
        """
        return self.write_devices(bits=bits, words=words, dwords=dwords,
                                  qwords=qwords, run_dir=run_dir)

    def plc_state(self):
        """Read the simulator PLC state from ``SD203``/``SM403``/``SD0``.

        Uses :meth:`read_devices` (C0 read, same policy as any device read) and
        maps the values with :func:`gxw3ctl.sim_state.classify_plc_state` using
        the E5-verified FX5U simulator contract: ``SD203`` 0=RUN / 2=STOP,
        ``SM403`` 1=RUN / 0=STOP, ``SD0`` = latest error code (0 = none).
        Returns ``{"sd203", "sm403", "sd0", "mode", "run", "stop", "pause",
        "consistent", "error"}``; ``run``/``stop`` require SD203 and SM403 to
        agree (the first scan after start may still read ``SM403=0``).
        ``SD200``/``SD201`` are not included; call ``read_devices`` for them.
        """
        values = self.read_devices(list(sim_state.STATE_DEVICES))
        return sim_state.classify_plc_state(*values)

    # --- online connection / PLC transfer ---------------------------------
    def _c4(self, op):
        ctx = self._security_context()
        policy.assert_allowed(op, ctx)

    def online_open(self, operation=1):
        self._c4("online_open")

    def online_close(self, operation=1):
        self._c4("online_close")

    def logon(self):
        self._c4("logon")

    def plc_mode(self):
        return self._call("plc_mode")

    def plc_run_status(self):
        return self._call("plc_run_status")

    def status(self):
        """Online state, PLC mode and run status; unavailable fields are None."""
        data = {"online": None}
        try:
            data["online"] = self.is_online()
        except Exception as exc:
            data["online_error"] = str(exc)
        # host data keys: PlcMode -> {"mode": int}, PlcRunStatus -> {"status": int}
        for op, key, data_key in (("plc_mode", "mode", "mode"),
                                  ("plc_run_status", "run_status", "status")):
            resp = self.host.call(op, id=self.id)
            data[key + "_rc"] = resp.get("rc")
            data[key] = ((resp.get("data") or {}).get(data_key)
                         if resp.get("rc", 1) == 0 else None)
        try:
            if isinstance(data.get("online"), dict) and data["online"].get("simulation"):
                data["sim_buttons"] = {k: bool(v["enabled"]) for k, v in self.sim_buttons().items()}
        except Exception as exc:
            data["sim_buttons_error"] = str(exc)
        return data

    def set_run_status(self, target=0, status=0, net_no=0, group_no=0, clear_mode=0,
                       signal_mode=0):
        self._c4("set_run_status")

    def set_status_mode(self, status=0):
        self._c4("set_status_mode")

    def download_files(self):
        return self._call("download_files").get("files", [])

    def plc_files(self, drive_no=4):
        return self._call("plc_file_list", drive_no=int(drive_no)).get("files", [])

    # --- download / upload -------------------------------------------------
    def download(self, write_mode=0, files=None, exclude_memory_card=True,
                 open_online=True, stop_sim=True, reset_after=False, run_after=False,
                 allow_real_plc=False, run_dir=None):
        """Write the compiled project to the owned simulator.

        C4 (real PLC) is hard-disabled: without an owned simulation this raises
        ``REAL_PLC_DISABLED``; a pre-existing foreign simulation raises
        ``SIMULATOR_FOREIGN``.  ``stop_sim=True`` clicks STOP in GX Simulator3
        (allowed C5 path, BM_CLICK, no window-layout change) and records the
        actions in the receipt.
        """
        ctx = self._security_context(need_sim=True)
        if ctx.get("sim_state") != "owned":
            code = "SIMULATOR_FOREIGN" if ctx.get("sim_state") == "foreign" else "REAL_PLC_DISABLED"
            policy.audit("download", "C4" if code == "REAL_PLC_DISABLED" else "C3",
                         "real" if code == "REAL_PLC_DISABLED" else "simulator",
                         "disabled" if code == "REAL_PLC_DISABLED" else "refused",
                         code)
            raise Gx3Error(code,
                           "download allowed only to a simulator started by this invocation",
                           stage="policy", exit_code=EXIT_REFUSED,
                           details={"sim_state": ctx.get("sim_state"),
                                    "allow_real_plc_ignored": bool(allow_real_plc)})
        pipe = commit.Pipeline(self, "download", run_dir=run_dir)
        pipe.guard()
        pipe.before, _ = commit._file_before(self, backup=False)
        pipe.add_check(receipts.make_check("preflight_ok", True, True))
        pipe.step("preflight", ok=True)
        pipe.write_preview({"run_id": pipe.run_id, "op": "download",
                            "created_at": state.now_iso(),
                            "changes_summary": {"write_mode": write_mode}})
        result = {}
        if stop_sim:
            try:
                self._click_sim("STOP", collector=pipe.gui_actions, run_id=pipe.run_id)
                pipe.step("gui_stop", ok=True, gui_action="stop")
                pipe.add_check(receipts.make_check("gui_action_stop", True, True))
                result["stopped"] = True
            except Gx3Error as exc:
                pipe.warnings.append("simulator STOP failed: %s" % exc)
        if open_online:
            try:
                online = self.is_online()
                if not online.get("online"):
                    self._call("online_open", operation=1)
            except GxError:
                pass
        if files is None:
            files = self.download_files()
        if exclude_memory_card:
            files = [f for f in files
                     if int(f.get("file_type", 0)) != 11 and int(f.get("drive_no", 4)) == 4]
        try:
            data = self._call("download", write_mode=int(write_mode), files=files)
            pipe.step("download", ok=True)
            pipe.add_check(receipts.make_check("download_rc", 0, 0))
            result["download"] = data
        except GxError as exc:
            mapped = error_for_gx("download", exc.rc, exc.hr, exc.data)
            receipt = pipe.finish_receipt("rejected", recover_note=str(mapped),
                                          extra={"gui_actions": pipe.gui_actions})
            mapped.receipt = pipe._receipt_path
            mapped.run_id = pipe.run_id
            raise mapped from exc
        except (HostError, Gx3Error) as exc:
            mapped = Gx3Error("OUTCOME_UNKNOWN", "host failed during download: %s" % exc,
                              stage="download", exit_code=EXIT_FAILURE)
            receipt = pipe.finish_receipt("outcome_unknown", recover_note=str(mapped))
            mapped.receipt = pipe._receipt_path
            raise mapped from exc
        if reset_after or run_after:
            try:
                if reset_after:
                    self._click_sim("RESET", collector=pipe.gui_actions,
                                    run_id=pipe.run_id)
                    result["reset"] = True
                    pipe.step("gui_reset", ok=True, gui_action="reset")
                    pipe.add_check(receipts.make_check("gui_action_reset", True, True))
                if run_after:
                    self._click_sim("RUN", collector=pipe.gui_actions,
                                    run_id=pipe.run_id)
                    result["ran"] = True
                    pipe.step("gui_run", ok=True, gui_action="run")
                    pipe.add_check(receipts.make_check("gui_action_run", True, True))
            except Gx3Error as exc:
                pipe.steps.append({"name": "gui_after", "level": "C5",
                                   "decision": "error", "rc": 0, "ok": False,
                                   "error": str(exc)})
                pipe.warnings.append("post-download GUI action failed: %s" % exc)
        receipt = pipe.finish_receipt("committed",
                                      extra={"gui_actions": pipe.gui_actions})
        self._last_receipt = receipt["path"]
        result.update({"outcome": "committed", "receipt": receipt["path"],
                       "run_id": pipe.run_id, "checks": pipe.checks,
                       "steps": pipe.steps, "gui_actions": pipe.gui_actions})
        self._last_result = result
        return result

    def upload(self, files=None, allow_real_plc=False, run_dir=None):
        """Read program data from the owned simulator into the open project."""
        ctx = self._security_context(need_sim=True)
        if ctx.get("sim_state") != "owned":
            code = "SIMULATOR_FOREIGN" if ctx.get("sim_state") == "foreign" else "REAL_PLC_DISABLED"
            policy.audit("upload", "C4" if code == "REAL_PLC_DISABLED" else "C3",
                         "real" if code == "REAL_PLC_DISABLED" else "simulator",
                         "disabled" if code == "REAL_PLC_DISABLED" else "refused", code)
            raise Gx3Error(code, "upload allowed only from a simulator started by this "
                           "invocation", stage="policy", exit_code=EXIT_REFUSED,
                           details={"sim_state": ctx.get("sim_state"),
                                    "allow_real_plc_ignored": bool(allow_real_plc)})
        pipe = commit.Pipeline(self, "upload", run_dir=run_dir)
        pipe.guard()
        pipe.before, _ = commit._file_before(self, backup=False)
        pipe.add_check(receipts.make_check("preflight_ok", True, True))
        pipe.step("preflight", ok=True)
        pipe.write_preview({"run_id": pipe.run_id, "op": "upload",
                            "created_at": state.now_iso()})
        if files is None:
            files = self.download_files()
        files = [f for f in files if int(f.get("file_type", 0)) in PROGRAM_FILE_TYPES]
        try:
            data = self._call("upload", files=files)
            pipe.step("upload", ok=True)
        except GxError as exc:
            mapped = error_for_gx("upload", exc.rc, exc.hr, exc.data)
            receipt = pipe.finish_receipt("rejected", recover_note=str(mapped))
            mapped.receipt = pipe._receipt_path
            raise mapped from exc
        receipt = pipe.finish_receipt("committed")
        self._last_receipt = receipt["path"]
        return {"upload": data, "outcome": "committed", "receipt": receipt["path"],
                "checks": pipe.checks, "steps": pipe.steps}

    def upload_project(self, drive_no=0, file_types=0, password=""):
        self._c4("upload_project")

    # --- hardware configuration -------------------------------------------
    def hardware(self):
        """Read the CPU/module configuration (FX5U uses the FXV variant)."""
        fx = self.host.call("hardware_config_fxv", id=self.id)
        if fx.get("rc") == 0:
            slots = (fx.get("data") or {}).get("slots") or []
            if slots:
                return {"kind": "fx5", "slots": slots}
        base = self.host.call("hardware_config", id=self.id)
        if base.get("rc") == 0:
            bases = (base.get("data") or {}).get("bases") or []
            return {"kind": "base", "bases": bases}
        raise GxError("hardware_config", base.get("rc", 0), base.get("hr", 0),
                      base.get("data"))

    def export_plc_format(self, folder):
        """Export PLC-format files (PRM/PRG/...) into <folder>\\$MELPRJ$."""
        folder = os.path.abspath(folder)
        os.makedirs(folder, exist_ok=True)
        files = self.download_files()
        return self._call("export_plc_format", folder=folder, files=files)

    def import_plc_format(self, folder, consent=False, rebuild=False, save=False):
        """Import SYSTEM.PRM / CPU.PRM / UNIT.PRM (C2: explicit consent)."""
        folder = os.path.abspath(folder)
        if os.path.basename(folder).upper() == "$MELPRJ$":
            folder = os.path.dirname(folder)
        mel = os.path.join(folder, "$MELPRJ$")
        files = []
        for name, file_type in (("SYSTEM.PRM", 7), ("CPU.PRM", 8), ("UNIT.PRM", 9)):
            path = os.path.join(mel, name)
            if not os.path.exists(path):
                path = os.path.join(folder, name)
            if not os.path.exists(path):
                raise FileNotFoundError("%s not found under %s" % (name, folder))
            files.append({"name": name, "file_type": file_type, "drive_no": 4,
                          "size": os.path.getsize(path)})
        result = commit.run_action(
            self, "import_plc_format",
            lambda p, _pipe: p._call("import_plc_format", folder=folder, files=files),
            consent=consent, require_diff=False)
        if rebuild:
            result["rebuild_result"] = self.rebuild()
        if save:
            result["save_result"] = self.save()
        self._last_result = result
        return result

    # --- PLCopen XML authoring ---------------------------------------------
    def apply_xml(self, path, rebuild=True, save=True, dry_run=False, run_dir=None,
                  token=None):
        return self._apply_import_pipeline(
            "apply_xml", payload_path=path, payload_kind="xml", spec=None,
            rebuild=rebuild, save=save, dry_run=dry_run, run_dir=run_dir, token=token)

    def read_st(self, pou):
        text = self.export_xml_text()
        return authoring.get_st_code(text, pou)

    def write_st(self, pou, code, rebuild=True, save=True, dry_run=False,
                 run_dir=None, token=None):
        self._prepare_payload("write_st")
        text = self.export_xml_text()
        after = authoring.set_st_code(text, pou, code)
        payload = after.encode("utf-16")
        spec = {"pous": [{"name": pou, "language": "st", "st_text": code}]}
        return self._apply_import_pipeline(
            "write_st", payload_bytes=payload, payload_kind="xml", spec=spec,
            before_text=text, expected_after_text=after, rebuild=rebuild, save=save,
            dry_run=dry_run, run_dir=run_dir, token=token)

    def read_ladder(self, pou):
        text = self.export_xml_text()
        return authoring.get_ladder(text, pou)

    def write_ladder(self, pou, instructions, rebuild=True, save=True, dry_run=False,
                     run_dir=None, token=None, allow_fb_call=False):
        """Replace the ladder body of an existing POU (offline-checked first).

        ``instructions`` must be a list of instruction strings; a bare string
        or a list of ``read_ladder`` row dicts is refused with
        ``INVALID_INPUT`` before any payload is built (see
        :func:`authoring.instruction_rows`).

        The new body is validated with ``validators.validate_instructions``
        before the import pipeline starts: unclosed FB/FUN blocks, bad pin
        rows, pin names that are instruction mnemonics, the same-import
        FBCALL/FUNCALL guard and an FBCALL instance label that is not declared
        in the POU interface or in the project's global labels are refused as
        ``VALIDATION_FAILED`` (blockers under ``details["findings"]``,
        non-blocking warnings under ``details["warnings"]``) -- no import,
        rebuild or save is attempted.  ``allow_fb_call=True`` is the staged
        opt-in that drops only the same-import FBCALL/FUNCALL guard.

        Per R3 only error-severity findings (and the authoring-promoted
        ``fb_call_label_undeclared``) block; warning findings such as
        ``comment_too_long``, ``empty_comment`` or ``fb_call_pin_type`` are
        reported on the committed result under ``warnings`` (strings) and
        ``instruction_warnings`` (finding dicts) and never block.
        """
        rows = authoring.instruction_rows(instructions, "write_ladder instructions")
        self._prepare_payload("write_ladder")
        text = self.export_xml_text()
        after = authoring.set_ladder(text, pou, rows)
        info = gate.pous(after).get(pou) or {}
        ladder = info.get("ladder") or []
        findings = authoring.instruction_findings(
            ladder,
            kind="program" if info.get("pou_type") == "program" else "function_block",
            local_labels=authoring.declared_label_names(text, pou),
            allow_fb_call=allow_fb_call)
        authoring.refuse_instruction_findings("write_ladder", findings, pou=pou)
        spec = {"pous": [{"name": pou, "language": "ladder",
                          "instructions": ladder}]}
        result = self._apply_import_pipeline(
            "write_ladder", payload_bytes=after.encode("utf-16"), payload_kind="xml",
            spec=spec, before_text=text, expected_after_text=after, rebuild=rebuild,
            save=save, dry_run=dry_run, run_dir=run_dir, token=token)
        return _attach_instruction_warnings(result, findings)

    def edit_ladder(self, pou, instructions, local_labels=(), rebuild=True, save=True,
                    allow_fb_call=False, dry_run=False, run_dir=None, token=None):
        """Scoped rewrite of one existing ladder POU (bodyMLD + optional labels).

        ``instructions`` must be a list of instruction strings (a bare string
        or ``read_ladder`` row dicts is refused with ``INVALID_INPUT``).  The
        body is validated before any payload is imported: block markers, pin
        rows, the same-import FBCALL/FUNCALL guard (dropped only with
        ``allow_fb_call=True``) and FBCALL instance labels, checked against the
        POU's existing interface labels, the project's global labels and the
        ``local_labels`` this call adds.  An error finding (or the promoted
        ``fb_call_label_undeclared``) is refused as ``VALIDATION_FAILED``
        (blockers under ``details["findings"]``, non-blocking warnings under
        ``details["warnings"]``) and no import / rebuild / save is attempted;
        other warning findings (``comment_too_long``, ``empty_comment``,
        ``fb_call_pin_type``) are reported on the committed result under
        ``warnings`` / ``instruction_warnings`` and do not block (R3).
        """
        rows = authoring.instruction_rows(instructions, "edit_ladder instructions")
        labels = list(local_labels or ())
        self._prepare_payload("edit_ladder")
        text = self.export_xml_text()
        findings = []
        payload = authoring.build_pou_update_import(
            text, pou, rows, labels,
            allow_fb_call=allow_fb_call, warnings=findings)
        payload_text = payload.decode("utf-16")
        info = gate.pous(payload_text).get(pou) or {}
        spec_pou = {"name": pou, "language": "ladder",
                    "instructions": info.get("ladder") or []}
        if local_labels:
            spec_pou["local_labels"] = list(local_labels)
        result = self._apply_import_pipeline(
            "edit_ladder", payload_bytes=payload, payload_kind="xml",
            spec={"pous": [spec_pou]}, before_text=text, rebuild=rebuild, save=save,
            dry_run=dry_run, run_dir=run_dir, token=token)
        return _attach_instruction_warnings(result, findings)

    def add_st_pou(self, name, st_text, pou_type="function_block", local_labels=(),
                   rebuild=True, save=True, dry_run=False, run_dir=None, token=None,
                   return_type=None, register_scan=True):
        """Add a new ST POU (function block, function, program) via PLCopen XML.

        ``pou_type="function"`` requires ``return_type`` (primitive) and at
        least one VAR_INPUT label; the ST body assigns the function name
        (``F_Add := a + b;``).

        ``pou_type="program"`` registers the new program in the project's MAIN
        scan resource by default (the payload carries the original
        ``<resource name="MAIN">`` with the program appended as a
        ``pouInstance``); without that registration GX Works3 commits and
        compiles the program but never executes it.  ``register_scan=False``
        opts out and builds the payload without the resource (the old
        behaviour; also for exports without a verified MAIN scan resource).
        """
        self._prepare_payload("add_st_pou")
        text = self.export_xml_text()
        spec = {"name": name, "pou_type": pou_type, "language": "st",
                "local_labels": list(local_labels), "st_text": st_text}
        if return_type is not None:
            spec["return_type"] = return_type
        payload = authoring.build_import(text, {"pous": [spec]},
                                         register_scan=register_scan)
        return self._apply_import_pipeline(
            "add_st_pou", payload_bytes=payload, payload_kind="xml",
            spec={"pous": [spec]}, before_text=text, rebuild=rebuild, save=save,
            dry_run=dry_run, run_dir=run_dir, token=token)

    def add_st_pou_with_caller(self, name, st_text, instructions, *,
                               pou_type="function_block", local_labels=(),
                               caller_pou="ProgPou", caller_labels=(),
                               return_type=None, rebuild=True, save=True,
                               run_dir=None, token=None):
        """U-19 two-stage authoring in one call: ST declaration, then ladder caller.

        GX Works3 1.130 rejects one import that carries both an FB/function
        declaration and a ladder caller using FBCALL/FUNCALL (0x1903,
        ImportCanceled 6403, importErrors=136 -- E2/E2b).  The verified path is
        two separate imports; this helper runs them in order:

        1. **Declaration** -- calls :meth:`add_st_pou` with the same arguments
           and the same declaration-only payload (function block, or function
           when ``return_type`` is given).  It must return
           ``outcome == "committed"``; on any failure (exception or another
           outcome) the helper raises and stage 2 is not attempted.
        2. **Caller** -- calls :meth:`edit_ladder` on ``caller_pou`` with
           ``allow_fb_call=True`` and ``caller_labels`` (the FB instance
           labels, e.g. ``[{"name": "FB_E2_1", "data_type": "FB_E2",
           "class": "VAR"}]``).  ``edit_ladder`` re-exports the project
           internally, so the caller payload is built from the post-declaration
           export and never contains the declaration.

        The helper never builds a payload holding both the declaration and the
        FBCALL/FUNCALL caller, and it never publishes: publishing the copy over
        an original stays a separate explicit C2 step (:func:`transaction.publish`).

        ``instructions`` must be a list of instruction strings; a bare string
        or a list of ``read_ladder`` row dicts is refused with
        ``INVALID_INPUT`` before stage 1 runs (no declaration is committed).

        ``run_dir``: when given (or when the project has a default ``run_dir``)
        the stages write to distinct subdirectories ``<run_dir>/declaration``
        and ``<run_dir>/caller`` so both payloads and receipts survive.
        ``token``: forwarded to the stage-1 declaration transaction only -- a
        preview token binds one payload and state hash, so it cannot authorize
        both stages; stage 2 is always a fresh transaction with its own
        receipt.  Pass ``run_dir`` such that the declaration preview was issued
        for ``<run_dir>/declaration``.

        Returns a dict with both stage results: ``stage1`` / ``declaration``
        (the :meth:`add_st_pou` result), ``stage2`` / ``caller`` (the
        :meth:`edit_ladder` result), ``outcome``, ``receipts`` and
        ``run_dirs``.  If stage 2 fails, the raised error carries the
        committed stage-1 result as ``exc.stage1`` / ``exc.declaration``.
        Non-blocking instruction warnings of the caller stage are reported on
        ``stage2`` and combined at the top level under ``warnings`` (strings)
        and ``instruction_warnings`` (findings) -- per R3 they never block.
        """
        if pou_type not in ("function_block", "function"):
            raise ValueError("add_st_pou_with_caller declares a function block or "
                             "function, not %r" % (pou_type,))
        if str(caller_pou).casefold() == str(name).casefold():
            raise ValueError("caller_pou must differ from the declared POU: %r" % (caller_pou,))
        # Refuse a malformed instruction list BEFORE stage 1: a bare string or
        # a list of read_ladder row dicts used to pass straight through and
        # corrupt the caller ladder body (or commit stage 1 and then fail).
        caller_instructions = authoring.instruction_rows(
            instructions, "add_st_pou_with_caller caller instructions")
        if not caller_instructions:
            raise ValueError("caller instructions are empty")
        decl_labels = list(local_labels or ())
        inst_labels = [dict(label) for label in (caller_labels or ())]
        base_run_dir = run_dir if run_dir is not None else getattr(self, "run_dir", None)
        if base_run_dir:
            base_run_dir = os.path.abspath(base_run_dir)
            decl_run_dir = os.path.join(base_run_dir, "declaration")
            caller_run_dir = os.path.join(base_run_dir, "caller")
        else:
            decl_run_dir = None
            caller_run_dir = None

        # Stage 1 -- declaration only (same call and payload as add_st_pou).
        decl_result = self.add_st_pou(
            name, st_text, pou_type=pou_type, local_labels=decl_labels,
            rebuild=rebuild, save=save, run_dir=decl_run_dir, token=token,
            return_type=return_type)
        decl_outcome = (decl_result or {}).get("outcome")
        if decl_outcome != "committed":
            raise Gx3Error(
                "STAGE_NOT_COMMITTED",
                "stage 1 declaration %r did not commit (outcome=%r); stage 2 caller "
                "was not attempted" % (name, decl_outcome),
                stage="declaration", exit_code=EXIT_VERIFY,
                details={"stage": "declaration", "pou": name, "outcome": decl_outcome,
                         "receipt": (decl_result or {}).get("receipt"),
                         "run_dir": (decl_result or {}).get("run_dir")})

        # Stage 2 -- caller only; edit_ladder re-exports the post-declaration
        # project and allows the native FBCALL/FUNCALL block rows.
        try:
            caller_result = self.edit_ladder(
                caller_pou, caller_instructions, local_labels=inst_labels,
                rebuild=rebuild, save=save, allow_fb_call=True,
                run_dir=caller_run_dir, token=None)
        except Exception as exc:
            try:
                exc.stage1 = decl_result
                exc.declaration = decl_result
                details = getattr(exc, "details", None)
                if isinstance(details, dict):
                    details.setdefault("stage1_outcome", decl_result.get("outcome"))
                    details.setdefault("stage1_receipt", decl_result.get("receipt"))
            except Exception:  # noqa: BLE001 - best-effort context only
                pass
            raise
        caller_outcome = (caller_result or {}).get("outcome")
        if caller_outcome != "committed":
            raise Gx3Error(
                "STAGE_NOT_COMMITTED",
                "stage 2 caller %r did not commit (outcome=%r)" % (caller_pou, caller_outcome),
                stage="caller", exit_code=EXIT_VERIFY,
                details={"stage": "caller", "pou": caller_pou, "outcome": caller_outcome,
                         "receipt": (caller_result or {}).get("receipt"),
                         "run_dir": (caller_result or {}).get("run_dir"),
                         "stage1_receipt": decl_result.get("receipt")})

        combined = {
            "outcome": "committed",
            "stage1": decl_result,
            "stage2": caller_result,
            "declaration": decl_result,
            "caller": caller_result,
            "receipts": {"declaration": decl_result.get("receipt"),
                         "caller": caller_result.get("receipt")},
            "run_dirs": {"declaration": decl_result.get("run_dir"),
                         "caller": caller_result.get("run_dir")},
            "warnings": (list(decl_result.get("warnings") or [])
                         + list(caller_result.get("warnings") or [])),
        }
        instruction_warnings = (list(decl_result.get("instruction_warnings") or [])
                                + list(caller_result.get("instruction_warnings") or []))
        if instruction_warnings:
            combined["instruction_warnings"] = instruction_warnings
        return combined

    def add_ladder_pou(self, name, instructions, pou_type="function_block",
                       local_labels=(), folder=None, rebuild=True, save=True,
                       dry_run=False, run_dir=None, token=None):
        """Add a new ladder POU (function block only) via PLCopen XML import.

        ``instructions`` must be a list of instruction strings (a bare string
        or ``read_ladder`` row dicts is refused with ``INVALID_INPUT`` before
        the export is read).
        """
        rows = authoring.instruction_rows(instructions, "add_ladder_pou instructions")
        self._prepare_payload("add_ladder_pou")
        text = self.export_xml_text()
        spec = {"name": name, "pou_type": pou_type, "language": "ladder",
                "local_labels": list(local_labels), "instructions": list(rows)}
        if folder:
            spec["folder"] = folder
        findings = []
        payload = authoring.build_import(text, {"pous": [spec]}, warnings=findings)
        result = self._apply_import_pipeline(
            "add_ladder_pou", payload_bytes=payload, payload_kind="xml",
            spec={"pous": [spec]}, before_text=text, rebuild=rebuild, save=save,
            dry_run=dry_run, run_dir=run_dir, token=token)
        return _attach_instruction_warnings(result, findings)

    def apply_model(self, model, rebuild=True, save=True, dry_run=False,
                    run_dir=None, token=None):
        """Add SDTs, global labels and POUs described by a dict (one import)."""
        self._prepare_payload("apply_model")
        if isinstance(model, str):
            with open(model, encoding="utf-8-sig") as fh:
                model = json.load(fh)
        text = self.export_xml_text()
        findings = []
        payload = authoring.build_import(text, model, warnings=findings)
        result = self._apply_import_pipeline(
            "apply_model", payload_bytes=payload, payload_kind="xml", spec=model,
            before_text=text, rebuild=rebuild, save=save, dry_run=dry_run,
            run_dir=run_dir, token=token)
        return _attach_instruction_warnings(result, findings)

    def apply_comments(self, changes, *, remove=(), rebuild=True, save=True,
                       dry_run=False, run_dir=None, token=None):
        """Merge device comments (full-list) and import; see model/comments.py."""
        from .model import comments as comment_model
        self._prepare_payload("apply_comments")
        text = self.export_xml_text()
        merged = comment_model.merge_comments(text, changes or {}, remove=remove or ())
        payload = comment_model.comments_import_payload(text, merged["comments"])
        spec = {"pous": [], "sdts": [], "global_labels": []}
        result = self._apply_import_pipeline(
            "apply_comments", payload_bytes=payload, payload_kind="xml", spec=spec,
            before_text=text, rebuild=rebuild, save=save, dry_run=dry_run,
            run_dir=run_dir, token=token, validate_payload=False,
            extra_checks=lambda after, before: comment_model.verify_comments(
                before, after, merged))
        result["comments"] = {k: merged[k] for k in (
            "added", "removed", "changed", "count_before", "count_after")}
        return result

    # --- offline helpers ---------------------------------------------------
    def validate(self):
        """Validate the current project's XML export offline; returns findings."""
        text = self.export_xml_text()
        return validators.validate_export(text)

    def export_snapshot(self):
        """Return the current project XML text (for diffing with xmldiff)."""
        return self.export_xml_text()

    # --- online monitoring --------------------------------------------------
    def monitor_all(self, action=0):
        return self._call("monitor_all", action=int(action))

    def monitor_pou(self, pou, action=0, fb_instance="", location=""):
        return self._call(
            "monitor_pou", pou=pou, action=int(action),
            fb_instance=fb_instance, location=location,
        )

    def read_typed(self, bits=(), words=(), dwords=(), qwords=()):
        data = self._call(
            "read_devices_run", bits=list(bits), words=list(words),
            dwords=list(dwords), qwords=list(qwords),
        )
        return {k: data[k] for k in ("bits", "words", "dwords", "qwords")}

    def monitor_read(self, devices):
        """Read a mixed device list; suffix ':32' / ':64' reads dword / qword."""
        bits, words, dwords, qwords = [], [], [], []
        spec = []
        for raw in devices:
            name = str(raw).strip()
            width = 16
            if ":" in name:
                name, _, w = name.rpartition(":")
                width = int(w)
            m = re.match(r"^([A-Za-z]+)", name)
            prefix = (m.group(1) if m else "").upper()
            if prefix in _BIT_PREFIXES:
                kind = "bits"
                bits.append(name)
            elif width == 32:
                kind = "dwords"
                dwords.append(name)
            elif width == 64:
                kind = "qwords"
                qwords.append(name)
            else:
                kind = "words"
                words.append(name)
            spec.append((str(raw), kind))
        data = self.read_typed(bits=bits, words=words, dwords=dwords, qwords=qwords)
        counters = {"bits": 0, "words": 0, "dwords": 0, "qwords": 0}
        out = {}
        for raw, kind in spec:
            idx = counters[kind]
            counters[kind] += 1
            out[raw] = int(data[kind][idx])
        return out
