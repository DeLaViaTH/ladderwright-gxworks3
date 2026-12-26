"""CLI entry point: python -m gxw3ctl <command> ...

stdout is exactly one JSON envelope; human-readable text goes to stderr.
Exit codes: 0 ok, 1 software/host failure, 2 invalid input/policy refused,
3 verification failed, 124 timeout, 255 host unreachable.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import (authoring, commit, doctor, fingerprint, gate, model, policy, receipts,
               registry, simui, state, transaction, validators, xmldiff)
from .api import GxWorks3
from .errors import (EXIT_FAILURE, EXIT_OK, EXIT_REFUSED, EXIT_VERIFY, VERSION, Gx3Error,
                     dumps, envelope, error_for_gx)
from .host import GxError, HostError, HostUnreachable
from .slmp import Slmp, SlmpError


def _receipt_ref(exc):
    receipt = getattr(exc, "receipt", None)
    run_id = getattr(exc, "run_id", None)
    if isinstance(receipt, str):
        return {"run_id": run_id, "path": receipt}
    if isinstance(receipt, dict):
        return {"run_id": receipt.get("run_id") or run_id,
                "path": receipt.get("path")}
    return None


def _from_result(command, result, data=None):
    if data is None:
        data = {k: v for k, v in (result or {}).items()
                if k not in ("checks", "steps", "warnings", "receipt", "run_id",
                             "receipt_data", "preview", "run_dir")}
    else:
        data = dict(data)
        if isinstance(result, dict) and result.get("outcome"):
            data.setdefault("outcome", result["outcome"])
    return envelope(True, command, data=data,
                    checks=(result or {}).get("checks") or [],
                    warnings=(result or {}).get("warnings") or [],
                    steps=(result or {}).get("steps") or [],
                    receipt={"run_id": (result or {}).get("run_id"),
                             "path": (result or {}).get("receipt")})


def _ok(command, data, *, checks=None, warnings=None, steps=None, receipt=None):
    return envelope(True, command, data=data, checks=checks or [], warnings=warnings or [],
                    steps=steps or [], receipt=receipt)


def out_text(text):
    print(text, file=sys.stderr)


def parse_set(items):
    bits, words = {}, {}
    for item in items or []:
        key, _, val = item.partition("=")
        if not _:
            raise Gx3Error("INVALID_INPUT", "bad --set value (expected DEVICE=VALUE): " + item)
        key = key.strip()
        num = int(val.strip(), 0)
        if key[:1].upper() in "XMYBL":
            bits[key] = 1 if num else 0
        else:
            words[key] = num
    return bits, words


def _gx(a, **kwargs):
    """Build the GxWorks3 session for one CLI invocation.

    Every command constructs GxWorks3 through this helper so the per-invocation
    options are never silently dropped: ``run_dir`` locates this run's state
    directory, and ``allow_gui_fallback`` is the explicit C5 opt-in forwarded
    to the policy context (a new GUI/UIA path is refused with
    GUI_FALLBACK_REQUIRED unless this flag is set).
    """
    options = {
        "run_dir": getattr(a, "run_dir", None),
        "allow_gui_fallback": getattr(a, "allow_gui_fallback", None),
    }
    options.update(kwargs)
    return GxWorks3(**options)


# ---------------------------------------------------------------------------
# Commands (each returns an envelope dict)
# ---------------------------------------------------------------------------
def cmd_version(a):
    with _gx(a) as gx:
        info = dict(gx.info())
    info["version"] = VERSION
    return _ok("version", info)


def cmd_catalog(a):
    with _gx(a) as gx:
        data = gx.catalog()
    return _ok("catalog", data)


def cmd_create(a):
    with _gx(a) as gx:
        project = gx.create(a.path, cpu=a.cpu, language=a.language,
                            overwrite=bool(a.overwrite))
        try:
            result = {"outcome": "preview", "run_id": None, "receipt": getattr(project, "_last_receipt", None)}
            if a.rebuild:
                result["rebuild_result"] = project.rebuild()
            if a.save:
                result["save_result"] = project.save()
            result["flags"] = project.flags()
            result["pous"] = project.pous()
            data = dict(result)
            data.pop("checks", None)
            data.pop("steps", None)
            data.pop("warnings", None)
            return _ok("create", data)
        finally:
            project.close()


def cmd_attach_info(a):
    with _gx(a) as gx:
        project = gx.attach(a.project)
        try:
            data = {
                "attached": True,
                "readonly": project.readonly,
                "plc_type": project.plc_type(),
                "flags": project.flags(),
                "pous": project.pous(),
            }
            return _ok("attach-info", data)
        finally:
            project.close()


def cmd_info(a):
    with _gx(a) as gx:
        with gx.open(a.project, readonly=True) as project:
            data = {
                "plc_type": project.plc_type(),
                "flags": project.flags(),
                "pous": project.pous(),
                "global_labels": project.global_labels(),
                "sdts": project.sdts(),
            }
            return _ok("info", data)


def cmd_pous(a):
    with _gx(a) as gx:
        with gx.open(a.project, readonly=True) as project:
            return _ok("pous", project.pous())


def cmd_export_xml(a):
    with _gx(a) as gx:
        with gx.open(a.project, readonly=True) as project:
            return _ok("export-xml", project.export_xml(a.out))


def cmd_export_object(a):
    with _gx(a) as gx:
        with gx.open(a.project, readonly=True) as project:
            return _ok("export-object", project.export_object_xml(a.out, a.name, a.object_type))


def cmd_import_xml(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = project.import_xml(a.xml, dry_run=a.dry_run, run_dir=a.run_dir,
                                        token=a.token)
            return _from_result("import-xml", result)


def cmd_rebuild(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = project.rebuild(a.label_assignment, a.check_program,
                                     dry_run=a.dry_run, run_dir=a.run_dir)
            return _from_result("rebuild", result)


def cmd_build(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = project.build(allow=(0x1AA4,), dry_run=a.dry_run, run_dir=a.run_dir)
            return _from_result("build", result)


def _with_sim(project, action):
    started = False
    if not project.is_simulating():
        if not project.is_compiled():
            raise Gx3Error("SIMULATOR_NOT_RUNNING", "project is not compiled",
                           exit_code=EXIT_REFUSED)
        project.sim_start()
        time.sleep(2.0)
        started = True
    return action()


def cmd_read(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            values = _with_sim(project, lambda: project.read_devices(a.devices))
            return _ok("read", dict(zip(a.devices, values)))


def cmd_write(a):
    bits, words = parse_set(a.set)
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = _with_sim(project, lambda: project.write_devices(
                bits=bits, words=words, run_dir=a.run_dir))
            return _from_result("write", result)


def cmd_sim_test(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            info = project.plc_type()
            started = project.sim_start()
            data = {"plc_type": info.get("name"), "compiled": project.is_compiled(),
                    "simulating": project.is_simulating()}
            devices = a.devices or ["SD0", "SD203", "K4SM0", "K4SM400", "D0", "M0"]
            data["before"] = dict(zip(devices, project.read_devices(devices)))
            data["write"] = project.write_devices(bits={"M0": 1}, words={"D0": 1234})
            data["after"] = dict(zip(devices, project.read_devices(devices)))
            project.sim_stop()
            return _ok("sim-test", data)


def _host_port(text, default_port=5511):
    text = (text or "").strip()
    if ":" in text:
        host, _, port = text.rpartition(":")
        return host or "127.0.0.1", int(port)
    return text or "127.0.0.1", default_port


def _slmp(args):
    host, port = _host_port(args.slmp)
    return Slmp(host, port, frame=getattr(args, "frame", "auto"))


def cmd_download_files(a):
    with _gx(a) as gx:
        with gx.open(a.project, readonly=True) as project:
            files = project.download_files()
            if a.label == "plc":
                files = project.plc_files(a.drive)
            return _ok("download-files", {"files": files})


def cmd_download(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            if a.slmp:
                # real PLC / SLMP is C4-off
                policy.assert_allowed("slmp_remote", {"target": "real"},
                                      run_id=None)
            simulation = False
            try:
                simulation = bool(project.is_simulating())
            except Exception:  # noqa: BLE001
                simulation = False
            result = project.download(write_mode=a.write_mode, stop_sim=not a.no_stop,
                                      reset_after=a.reset, run_after=a.run,
                                      allow_real_plc=bool(getattr(a, "allow_real_plc", False)),
                                      run_dir=a.run_dir)
            return _from_result("download", result)


def cmd_upload(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = {"upload": project.upload(allow_real_plc=bool(
                getattr(a, "allow_real_plc", False)), run_dir=a.run_dir)}
            if a.rebuild:
                result["rebuild_result"] = project.rebuild()
            if a.save:
                result["save_result"] = project.save()
            return _ok("upload", result)


_REMOTE_BUTTONS = {
    "run": ("RUN", "plc_run"),
    "stop": ("STOP", "plc_stop"),
    "reset": ("RESET", "plc_reset"),
}


def _session_remote(a, label, method):
    """Route a simulator button click through a live session-daemon session.

    A one-shot CLI invocation opens a fresh ``Project`` that cannot own an
    already-running simulator (``_sim_owner`` is set only by ``sim_start()`` on
    the same instance).  The session daemon keeps one ``Project`` alive, so it
    can own the simulator across invocations.  This returns an envelope when a
    live daemon has an open session for the project, or ``None`` when there is
    no daemon/session (the direct path then refuses an unowned simulator as
    before).

    ``run``/``reset`` first ensure an owned simulator (start it when it is not
    running) exactly like the CLI ``read``/``write`` helpers; a foreign
    simulator makes ``sim_start`` refuse with ``SIMULATOR_FOREIGN``.  ``stop``
    never starts a simulator: it needs the session to own a running one.
    """
    from . import session as session_mod
    info = session_mod.read_daemon()
    if not info:
        return None
    try:
        rows = session_mod.request({"op": "list"}, info=info).get("sessions") or []
    except Gx3Error:
        return None
    canonical = state.canonical_path(a.project)
    matches = [row for row in rows
               if row.get("canonical_path") == canonical and not row.get("closed")]
    if not matches:
        return None
    writable = [row for row in matches if not row.get("readonly")]
    sid = (writable or matches)[0]["session_id"]

    def call(method_name, kwargs=None):
        return session_mod.request(
            {"op": "call", "session_id": sid, "method": method_name,
             "kwargs": kwargs or {}}, info=info, full=True)

    started = False
    if a.action in ("run", "reset"):
        if not call("is_simulating").get("data"):
            call("sim_start")
            started = True
    kwargs = {}
    if getattr(a, "run_dir", None):
        kwargs["run_dir"] = a.run_dir
    response = call(method, kwargs)
    hwnd = response.get("data")
    receipt_path = response.get("receipt")
    receipt = {}
    if receipt_path and os.path.isfile(receipt_path):
        try:
            receipt = state.read_json(receipt_path) or {}
        except Exception:  # noqa: BLE001 - receipt is still reported by path
            receipt = {}
    result = {
        "outcome": receipt.get("outcome"),
        "run_id": receipt.get("run_id"),
        "receipt": receipt_path,
        "checks": receipt.get("checks") or [],
        "steps": receipt.get("steps") or [],
        "warnings": receipt.get("warnings") or [],
    }
    data = {"action": a.action, "label": label, "sim": True, "window": hwnd,
            "op": method, "via": "session", "session_id": sid}
    if started:
        data["sim_started"] = True
    return _from_result("remote", result, data=data)


def cmd_remote(a):
    if a.slmp:
        # real PLC / SLMP is C4-off: refused before any host or simulator call
        policy.assert_allowed("slmp_remote", {"target": "real"})
    if a.action == "pause":
        raise Gx3Error("GUI_BUTTON_UNAVAILABLE",
                       "there is no PAUSE button on the GX Simulator3 window")
    if not getattr(a, "sim", False):
        raise Gx3Error("INVALID_INPUT",
                       "remote needs an explicit target: --sim (owned GX Simulator3) "
                       "or --slmp (real PLC, hard-disabled)")
    label, method = _REMOTE_BUTTONS[a.action]
    project_path = getattr(a, "project", None)
    if not project_path:
        raise Gx3Error("INVALID_INPUT",
                       "remote --sim requires PROJECT: the button click goes through "
                       "the project session that owns the simulator")
    routed = _session_remote(a, label, method)
    if routed is not None:
        return routed
    # No live daemon session: route through this invocation's own Project
    # exactly like plc_run/plc_stop/plc_reset:
    # policy.guard() refuses a foreign / not-running simulator before any
    # BM_CLICK, and the committed path writes an audit row + receipt with the
    # gui_actions list. Never click the simulator window directly here.
    with _gx(a) as gx:
        with gx.open(project_path) as project:
            hwnd = getattr(project, method)(run_dir=getattr(a, "run_dir", None))
            receipt_path = getattr(project, "_last_receipt", None)
            receipt = {}
            if receipt_path and os.path.isfile(receipt_path):
                try:
                    receipt = state.read_json(receipt_path) or {}
                except Exception:  # noqa: BLE001 - receipt is still reported by path
                    receipt = {}
            result = {
                "outcome": receipt.get("outcome"),
                "run_id": receipt.get("run_id"),
                "receipt": receipt_path,
                "checks": receipt.get("checks") or [],
                "steps": receipt.get("steps") or [],
                "warnings": receipt.get("warnings") or [],
            }
            data = {"action": a.action, "label": label, "sim": True,
                    "window": hwnd, "op": method}
            return _from_result("remote", result, data=data)


def cmd_status(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            return _ok("status", project.status())


def cmd_monitor(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            if a.sim and not project.is_simulating():
                project.sim_start()
            count = a.count or 0
            n = 0
            samples = []
            try:
                while True:
                    values = project.monitor_read(a.devices)
                    stamp = time.strftime("%H:%M:%S")
                    samples.append({"t": stamp, "values": values})
                    out_text("%s  %s" % (stamp, "  ".join(
                        "%s=%s" % (k, v) for k, v in values.items())))
                    n += 1
                    if count and n >= count:
                        break
                    time.sleep(a.interval)
            except KeyboardInterrupt:
                pass
            return _ok("monitor", {"samples": samples})


def cmd_hardware(a):
    with _gx(a) as gx:
        with gx.open(a.project, readonly=True) as project:
            return _ok("hardware", project.hardware())


def cmd_export_plc_format(a):
    with _gx(a) as gx:
        with gx.open(a.project, readonly=True) as project:
            return _ok("export-plc-format", project.export_plc_format(a.folder))


def cmd_import_plc_format(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = project.import_plc_format(a.folder, consent=a.apply,
                                               rebuild=a.rebuild, save=a.save)
            return _from_result("import-plc-format", result)


def cmd_pou_info(a):
    with _gx(a) as gx:
        with gx.open(a.project, readonly=True) as project:
            text = project.export_xml_text()
            return _ok("pou-info", {"pous": authoring.list_pous(text)})


def cmd_read_st(a):
    with _gx(a) as gx:
        with gx.open(a.project, readonly=True) as project:
            code = project.read_st(a.pou)
            out_text(code)
            return _ok("read-st", {"pou": a.pou, "code": code})


def cmd_write_st(a):
    if a.code_file:
        code = open(a.code_file, encoding="utf-8-sig").read()
    elif a.code is not None:
        code = a.code.replace("\\n", "\n")
    else:
        raise Gx3Error("INVALID_INPUT", "provide CODE_FILE or --code TEXT")
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = project.write_st(a.pou, code, rebuild=not a.no_rebuild,
                                      save=not a.no_save, dry_run=a.dry_run,
                                      run_dir=a.run_dir, token=a.token)
            return _from_result("write-st", result)


def _parse_vars(items):
    labels = []
    for item in items or []:
        parts = item.split(":", 2)
        if len(parts) != 3:
            raise Gx3Error("INVALID_INPUT", "bad --var (expected CLASS:NAME:TYPE): " + item)
        labels.append({"class": parts[0], "name": parts[1], "data_type": parts[2]})
    return labels


def cmd_add_st(a):
    if a.code_file:
        code = open(a.code_file, encoding="utf-8-sig").read()
    elif a.code is not None:
        code = a.code.replace("\\n", "\n")
    else:
        raise Gx3Error("INVALID_INPUT", "provide CODE_FILE or --code TEXT")
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = project.add_st_pou(
                a.name, code, pou_type=a.pou_type, local_labels=_parse_vars(a.var),
                rebuild=not a.no_rebuild, save=not a.no_save, dry_run=a.dry_run,
                run_dir=a.run_dir, token=a.token, return_type=a.return_type)
            return _from_result("add-st", result)


def _read_instructions(path):
    lines = []
    for raw in open(path, encoding="utf-8-sig").read().splitlines():
        text = raw.strip()
        if text:
            lines.append(text)
    return lines


def cmd_add_ladder(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = project.add_ladder_pou(
                a.name, _read_instructions(a.instructions), pou_type=a.pou_type,
                local_labels=_parse_vars(a.var), folder=a.folder,
                rebuild=not a.no_rebuild, save=not a.no_save, dry_run=a.dry_run,
                run_dir=a.run_dir, token=a.token)
            return _from_result("add-ladder", result)


def cmd_apply_model(a):
    with open(a.model, encoding="utf-8-sig") as fh:
        model_data = json.load(fh)
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = project.apply_model(model_data, rebuild=not a.no_rebuild,
                                         save=not a.no_save, dry_run=a.dry_run,
                                         run_dir=a.run_dir, token=a.token)
            return _from_result("apply-model", result)


def cmd_validate(a):
    if getattr(a, "xml", None):
        report = validators.validate_export(validators.read_xml_text(a.xml))
    else:
        with _gx(a) as gx:
            with gx.open(a.project, readonly=True) as project:
                report = project.validate()
    if not a.json:
        out_text(validators.describe(report["findings"]))
        out_text("ok=%s errors=%s warnings=%s" % (report["ok"], report["errors"],
                                                  report["warnings"]))
    env = envelope(report["ok"], "validate", data=report,
                   checks=[receipts.make_check("validator_errors", 0, report["errors"])])
    if not report["ok"]:
        env["error"] = {"code": "VALIDATION_FAILED", "gx_code": None, "stage": "validate",
                        "message": "%d validation error(s)" % report["errors"],
                        "remediation": "fix the findings", "retriable": False,
                        "details": {}}
    return env


def cmd_diff_xml(a):
    diff = xmldiff.diff_exports(a.before, a.after, area=a.area)
    summary = xmldiff.section_summary(diff)
    return _ok("diff-xml", {"diff": diff, "areas": summary})


def cmd_read_ladder(a):
    with _gx(a) as gx:
        with gx.open(a.project, readonly=True) as project:
            rows = project.read_ladder(a.pou)
    if a.flat:
        for row in rows:
            out_text(row["content"])
        return _ok("read-ladder", {"pou": a.pou, "rows": rows, "flat": True})
    instructions = [row["content"] for row in rows]
    pou_type = "program"
    try:
        with _gx(a) as gx2:
            with gx2.open(a.project, readonly=True) as p2:
                text = p2.export_xml_text()
                info = gate.pous(text).get(a.pou) or {}
                pou_type = "program" if info.get("pou_type") == "program" else "function_block"
    except Exception:  # noqa: BLE001
        pass
    doc = model.ladder.parse(instructions, kind=pou_type)
    data = doc.to_dict()
    data["pou"] = a.pou
    data["flat"] = False
    for statement in doc.statements:
        if isinstance(statement, model.ladder.Comment):
            out_text(statement.text)
        else:
            for line in statement.instructions:
                out_text("    " + line)
    return _ok("read-ladder", data)


def cmd_write_ladder(a):
    lines = [line.strip() for line in open(a.instructions, encoding="utf-8-sig").read().splitlines()
             if line.strip()]
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = project.write_ladder(a.pou, lines, rebuild=not a.no_rebuild,
                                          save=not a.no_save, dry_run=a.dry_run,
                                          run_dir=a.run_dir, token=a.token)
            return _from_result("write-ladder", result)


def cmd_apply_xml(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = project.apply_xml(a.xml, rebuild=not a.no_rebuild, save=not a.no_save,
                                       dry_run=a.dry_run, run_dir=a.run_dir, token=a.token)
            return _from_result("apply-xml", result)


def cmd_preview(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = project.apply_xml(a.xml, rebuild=not a.no_rebuild,
                                       save=not a.no_save, dry_run=True,
                                       run_dir=a.run_dir)
            return _from_result("preview", result)


def cmd_caps(a):
    if a.check:
        problems = registry.check_registry()
        summary = registry.summary()
        env = envelope(not problems, "caps", data={"problems": problems, "summary": summary})
        if problems:
            env["error"] = {"code": "CAPS_CHECK_FAILED", "gx_code": None, "stage": "registry",
                            "message": "%d registry problem(s)" % len(problems),
                            "remediation": "fix registry/capabilities.json or registry/evidence",
                            "retriable": False, "details": {"problems": problems}}
        return env
    rows = registry.list_capabilities(status=a.status, kind=a.kind)
    return _ok("caps", {"capabilities": rows, "summary": registry.summary()})


def cmd_doctor(a):
    if a.pin_host:
        pinned = doctor.pin_host(a.host_exe)
        return _ok("doctor", {"host_pin": pinned})
    report = doctor.doctor(a.project, spawn_host=not a.offline, host_exe=a.host_exe)
    if not a.json:
        for check in report["checks"]:
            out_text("%s %-22s %s" % ("OK " if check["ok"] else "!! ", check["name"],
                                      check["message"]))
    env = envelope(report["ok"], "doctor", data=report,
                   checks=[receipts.make_check(c["name"], True, c["ok"])
                           for c in report["checks"]])
    if not report["ok"]:
        env["error"] = {"code": "DOCTOR_FAILED", "gx_code": None, "stage": "doctor",
                        "message": "doctor found failing checks",
                        "remediation": "see data.checks[].fix", "retriable": False,
                        "details": {}}
    return env


def cmd_selftest(a):
    problems = registry.check_registry()
    caps = registry.list_capabilities()
    ids = [c.get("id") for c in caps]
    ops = registry.operations()
    selftest = {
        "registry_problems": problems,
        "ids_unique": len(ids) == len(set(ids)),
        "operation_checks_non_empty": all(bool(c.get("checks")) for c in ops),
        "operations": len(ops),
        "all": len(caps),
    }
    ok = not problems and selftest["ids_unique"] and selftest["operation_checks_non_empty"]
    env = envelope(ok, "selftest", data=selftest)
    if not ok:
        env["error"] = {"code": "SELFTEST_FAILED", "gx_code": None, "stage": "registry",
                        "message": "selftest failed", "remediation": "run caps --check",
                        "retriable": False, "details": {}}
    return env


def cmd_save(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = project.save(run_dir=a.run_dir, dry_run=a.dry_run,
                                  token=getattr(a, "token", None))
            return _from_result("save", result)


def cmd_save_as(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = project.save_as(a.path, title=a.title, consent=a.apply,
                                     run_dir=a.run_dir)
            return _from_result("save-as", result)


def cmd_comments(a):
    if a.action == "export":
        with _gx(a) as gx:
            with gx.open(a.project, readonly=True) as project:
                text = project.export_xml_text()
        comments = model.comments.flat_comments(text)
        if a.out:
            state.write_json(a.out, comments)
        return _ok("comments", {"action": "export", "comments": comments})
    if a.action == "diff":
        missing = [name for name in ("before", "after") if not getattr(a, name, None)]
        if missing:
            raise Gx3Error("INVALID_INPUT",
                           "comments diff needs --before FILE and --after FILE "
                           "(missing: %s)" % ", ".join("--" + n for n in missing))
        before = model.comments.parse_comments(validators.read_xml_text(a.before))
        after = model.comments.parse_comments(validators.read_xml_text(a.after))
        added = sorted(set(after) - set(before))
        removed = sorted(set(before) - set(after))
        changed = sorted(d for d in set(before) & set(after) if before[d] != after[d])
        return _ok("comments", {"action": "diff", "added": added, "removed": removed,
                                "changed": changed,
                                "equal": not (added or removed or changed)})
    if a.action == "apply":
        if a.changes:
            with open(a.changes, encoding="utf-8-sig") as fh:
                changes = json.load(fh)
        else:
            changes = {}
            for item in a.set or []:
                key, sep, value = item.partition("=")
                if not sep:
                    raise Gx3Error("INVALID_INPUT", "bad --set (expected DEVICE=TEXT)")
                changes[key.strip()] = value
        if not changes and not a.remove:
            raise Gx3Error("INVALID_INPUT", "comments apply needs a changes JSON/--set or --remove")
        with _gx(a) as gx:
            with gx.open(a.project) as project:
                result = project.apply_comments(changes, remove=a.remove or (),
                                                rebuild=not a.no_rebuild,
                                                save=not a.no_save, dry_run=a.dry_run,
                                                run_dir=a.run_dir, token=a.token)
                return _from_result("comments", result)
    raise Gx3Error("INVALID_INPUT", "unknown comments action")


def cmd_verify(a):
    with _gx(a) as gx:
        with gx.open(a.project, readonly=True) as project:
            data = project.verify(a.other)
            return _ok("verify", data)


def cmd_recover(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            before = project.export_xml_text()
            result = project.rebuild(dry_run=False, run_dir=a.run_dir)
            after = project.export_xml_text()
            data = {"rebuilt": True, "diff_equal": xmldiff.diff_exports(before, after)["equal"],
                    "flags": project.flags(), "outcome": result.get("outcome"),
                    "receipt": result.get("receipt"), "run_id": result.get("run_id")}
            return _ok("recover", data, checks=result.get("checks") or [],
                       steps=result.get("steps") or [],
                       receipt={"run_id": result.get("run_id"),
                                "path": result.get("receipt")})


def cmd_restore(a):
    result = transaction.restore(a.project, a.backup, a.backup_path, consent=a.apply,
                                 run_dir=a.run_dir)
    return _from_result("restore", result)


def cmd_publish(a):
    result = transaction.publish(a.from_run, a.to, consent=a.apply, run_dir=a.run_dir)
    return _from_result("publish", result)


def cmd_fingerprint(a):
    fp = fingerprint.fingerprint(a.gx3)
    summary = fingerprint.fingerprint_summary(fp)
    return _ok("fingerprint", {"fingerprint": fp, "summary": summary})


def cmd_evidence(a):
    result = transaction.evidence(a)
    return _from_result("evidence", result)


def cmd_gx3_read(a):
    from . import gx3file
    reader = gx3file.Gx3Reader(a.gx3)
    if a.section == "config":
        data = reader.config()
    elif a.section == "progress":
        data = reader.progress()
    elif a.section == "comments":
        data = reader.device_comments()
    elif a.section == "labels":
        data = reader.labels()
    elif a.section == "programs":
        data = reader.programs()
    else:
        data = reader.summary()
    return _ok("gx3-read", {"section": a.section, "data": data})


def cmd_session(a):
    from . import session as session_mod
    result = session_mod.cli_action(a.action, getattr(a, "extra", None), a)
    return _from_result("session", result)


def cmd_mcp(a):
    from . import mcp_server
    mcp_server.run_stdio()
    return _ok("mcp", {"server": "gx3ctl-mcp", "transport": "stdio"})


def cmd_rename_object(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = project.rename_object(a.name, a.new_name, consent=a.apply)
            return _from_result("rename-object", result)


def cmd_delete_object(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = project.delete_object(a.name, consent=a.apply)
            return _from_result("delete-object", result)


def cmd_change_plc_type(a):
    with _gx(a) as gx:
        with gx.open(a.project) as project:
            result = project.change_plc_type(a.cpu, consent=a.apply)
            return _from_result("change-plc-type", result)


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------
_GUI_FALLBACK_HELP = (
    "opt in to a new GUI/UIA fallback path (C5, policy op gui_fallback); "
    "without it such a path is refused with GUI_FALLBACK_REQUIRED")


def _add_common(p, *, json_flag=True, run_dir=False, dry_run=False, token=False,
                apply_flag=False):
    if json_flag:
        p.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p.add_argument("--allow-gui-fallback", action="store_true",
                   default=argparse.SUPPRESS, help=_GUI_FALLBACK_HELP)
    if run_dir:
        p.add_argument("--run-dir", default=None, help="override this run's state directory")
    if dry_run:
        p.add_argument("--dry-run", action="store_true", help="preview only; no host mutation")
    if token:
        p.add_argument("--token", default=None, help="preview token (two-step apply)")
    if apply_flag:
        p.add_argument("--apply", action="store_true",
                       help="explicit C2 consent for an original-project write")
    return p


def build_parser():
    parser = argparse.ArgumentParser(prog="gxw3ctl")
    parser.add_argument("--json", action="store_true", default=False,
                        help="print the JSON envelope (always printed on stdout)")
    parser.add_argument("--allow-gui-fallback", action="store_true", default=None,
                        help=_GUI_FALLBACK_HELP)
    sub = parser.add_subparsers(dest="command", required=True)

    p = _add_common(sub.add_parser("version"))
    p.set_defaults(func=cmd_version)
    p = _add_common(sub.add_parser("catalog"))
    p.set_defaults(func=cmd_catalog)

    p = _add_common(sub.add_parser("create"), run_dir=True)
    p.add_argument("path")
    p.add_argument("--cpu", default="FX5U")
    p.add_argument("--language", default="ladder")
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--rebuild", action="store_true")
    p.add_argument("--save", action="store_true")
    p.set_defaults(func=cmd_create)

    p = _add_common(sub.add_parser("attach-info"))
    p.add_argument("project")
    p.set_defaults(func=cmd_attach_info)

    p = _add_common(sub.add_parser("info"))
    p.add_argument("project")
    p.set_defaults(func=cmd_info)

    p = _add_common(sub.add_parser("pous"))
    p.add_argument("project")
    p.set_defaults(func=cmd_pous)

    p = _add_common(sub.add_parser("export-xml"))
    p.add_argument("project")
    p.add_argument("out")
    p.set_defaults(func=cmd_export_xml)

    p = _add_common(sub.add_parser("export-object"))
    p.add_argument("project")
    p.add_argument("name")
    p.add_argument("out")
    p.add_argument("--object-type", type=int, default=0)
    p.set_defaults(func=cmd_export_object)

    p = _add_common(sub.add_parser("import-xml"), run_dir=True, dry_run=True, token=True)
    p.add_argument("project")
    p.add_argument("xml")
    p.set_defaults(func=cmd_import_xml)

    p = _add_common(sub.add_parser("rebuild"), run_dir=True, dry_run=True)
    p.add_argument("project")
    p.add_argument("--label-assignment", type=int, default=2)
    p.add_argument("--check-program", type=int, default=1)
    p.set_defaults(func=cmd_rebuild)

    p = _add_common(sub.add_parser("build"), run_dir=True, dry_run=True)
    p.add_argument("project")
    p.set_defaults(func=cmd_build)

    p = _add_common(sub.add_parser("read"))
    p.add_argument("project")
    p.add_argument("devices", nargs="+")
    p.set_defaults(func=cmd_read)

    p = _add_common(sub.add_parser("write"), run_dir=True)
    p.add_argument("project")
    p.add_argument("--set", action="append", default=[])
    p.set_defaults(func=cmd_write)

    p = _add_common(sub.add_parser("sim-test"))
    p.add_argument("project")
    p.add_argument("--devices", nargs="*")
    p.set_defaults(func=cmd_sim_test)

    p = _add_common(sub.add_parser("download-files"))
    p.add_argument("project")
    p.set_defaults(func=cmd_download_files, label="download", drive=4)

    p = _add_common(sub.add_parser("plc-files"))
    p.add_argument("project")
    p.add_argument("--drive", type=int, default=4)
    p.set_defaults(func=cmd_download_files, label="plc")

    p = _add_common(sub.add_parser("download"), run_dir=True)
    p.add_argument("project")
    p.add_argument("--write-mode", type=int, default=0)
    p.add_argument("--slmp", default=None, help="HOST:PORT of SLMP (C4 hard-off)")
    p.add_argument("--frame", default="auto")
    p.add_argument("--no-stop", action="store_true")
    p.add_argument("--reset", action="store_true")
    p.add_argument("--run", action="store_true")
    p.add_argument("--clear-mode", type=int, default=0)
    p.add_argument("--allow-real-plc", action="store_true",
                   help="deprecated; real PLC is hard-disabled (REAL_PLC_DISABLED)")
    p.set_defaults(func=cmd_download)

    p = _add_common(sub.add_parser("upload"), run_dir=True)
    p.add_argument("project")
    p.add_argument("--rebuild", action="store_true")
    p.add_argument("--save", action="store_true")
    p.add_argument("--allow-real-plc", action="store_true",
                   help="deprecated; real PLC is hard-disabled (REAL_PLC_DISABLED)")
    p.set_defaults(func=cmd_upload)

    p = _add_common(sub.add_parser("remote"), run_dir=True)
    p.add_argument("action", choices=["run", "stop", "pause", "reset"])
    p.add_argument("project", nargs="?", default=None,
                   help="project file whose owned GX Simulator3 session is the target "
                        "(required with --sim; not needed with --slmp)")
    p.add_argument("--slmp", default=None, help="SLMP endpoint (C4 hard-off)")
    p.add_argument("--sim", action="store_true",
                   help="operate on the GX Simulator3 buttons of PROJECT's owned "
                        "simulator session")
    p.add_argument("--frame", default="auto")
    p.add_argument("--force", action="store_true")
    p.add_argument("--clear-mode", type=int, default=0)
    p.set_defaults(func=cmd_remote)

    p = _add_common(sub.add_parser("status"))
    p.add_argument("project")
    p.set_defaults(func=cmd_status)

    p = _add_common(sub.add_parser("monitor"))
    p.add_argument("project")
    p.add_argument("devices", nargs="+")
    p.add_argument("--interval", type=float, default=0.5)
    p.add_argument("--count", type=int, default=0)
    p.add_argument("--sim", action="store_true")
    p.set_defaults(func=cmd_monitor)

    p = _add_common(sub.add_parser("hardware"))
    p.add_argument("project")
    p.set_defaults(func=cmd_hardware)

    p = _add_common(sub.add_parser("export-plc-format"))
    p.add_argument("project")
    p.add_argument("folder")
    p.set_defaults(func=cmd_export_plc_format)

    p = _add_common(sub.add_parser("import-plc-format"), run_dir=True, apply_flag=True)
    p.add_argument("project")
    p.add_argument("folder")
    p.add_argument("--rebuild", action="store_true")
    p.add_argument("--save", action="store_true")
    p.set_defaults(func=cmd_import_plc_format)

    p = _add_common(sub.add_parser("pou-info"))
    p.add_argument("project")
    p.set_defaults(func=cmd_pou_info)

    p = _add_common(sub.add_parser("read-st"))
    p.add_argument("project")
    p.add_argument("pou")
    p.set_defaults(func=cmd_read_st)

    p = _add_common(sub.add_parser("write-st"), run_dir=True, dry_run=True, token=True)
    p.add_argument("project")
    p.add_argument("pou")
    p.add_argument("code_file", nargs="?")
    p.add_argument("--code")
    p.add_argument("--no-rebuild", action="store_true")
    p.add_argument("--no-save", action="store_true")
    p.set_defaults(func=cmd_write_st)

    p = _add_common(sub.add_parser("add-st"), run_dir=True, dry_run=True, token=True)
    p.add_argument("project")
    p.add_argument("name")
    p.add_argument("code_file", nargs="?")
    p.add_argument("--code")
    p.add_argument("--type", dest="pou_type", default="function_block",
                   choices=["function_block", "function", "program"])
    p.add_argument("--return-type", default=None,
                   help="primitive return type (required for --type function)")
    p.add_argument("--var", action="append", default=[])
    p.add_argument("--no-rebuild", action="store_true")
    p.add_argument("--no-save", action="store_true")
    p.set_defaults(func=cmd_add_st)

    p = _add_common(sub.add_parser("add-ladder"), run_dir=True, dry_run=True, token=True)
    p.add_argument("project")
    p.add_argument("name")
    p.add_argument("instructions")
    p.add_argument("--type", dest="pou_type", default="function_block",
                   choices=["function_block"])
    p.add_argument("--var", action="append", default=[])
    p.add_argument("--folder", default=None)
    p.add_argument("--no-rebuild", action="store_true")
    p.add_argument("--no-save", action="store_true")
    p.set_defaults(func=cmd_add_ladder)

    p = _add_common(sub.add_parser("apply-model"), run_dir=True, dry_run=True, token=True)
    p.add_argument("project")
    p.add_argument("model")
    p.add_argument("--no-rebuild", action="store_true")
    p.add_argument("--no-save", action="store_true")
    p.set_defaults(func=cmd_apply_model)

    p = _add_common(sub.add_parser("validate"))
    p.add_argument("project", nargs="?")
    p.add_argument("--xml", default=None)
    p.set_defaults(func=cmd_validate)

    p = _add_common(sub.add_parser("diff-xml"))
    p.add_argument("before")
    p.add_argument("after")
    p.add_argument("--area", default=None, choices=list(xmldiff.AREAS))
    p.set_defaults(func=cmd_diff_xml)

    p = _add_common(sub.add_parser("read-ladder"))
    p.add_argument("project")
    p.add_argument("pou")
    p.add_argument("--flat", action="store_true", help="flat instruction list (legacy)")
    p.set_defaults(func=cmd_read_ladder)

    p = _add_common(sub.add_parser("write-ladder"), run_dir=True, dry_run=True, token=True)
    p.add_argument("project")
    p.add_argument("pou")
    p.add_argument("instructions")
    p.add_argument("--no-rebuild", action="store_true")
    p.add_argument("--no-save", action="store_true")
    p.set_defaults(func=cmd_write_ladder)

    p = _add_common(sub.add_parser("apply-xml"), run_dir=True, dry_run=True, token=True)
    p.add_argument("project")
    p.add_argument("xml")
    p.add_argument("--no-rebuild", action="store_true")
    p.add_argument("--no-save", action="store_true")
    p.set_defaults(func=cmd_apply_xml)

    p = _add_common(sub.add_parser("preview"), run_dir=True)
    p.add_argument("project")
    p.add_argument("xml")
    p.add_argument("--no-rebuild", action="store_true")
    p.add_argument("--no-save", action="store_true")
    p.set_defaults(func=cmd_preview)

    p = _add_common(sub.add_parser("caps"))
    p.add_argument("--check", action="store_true")
    p.add_argument("--status", default=None)
    p.add_argument("--kind", default=None)
    p.set_defaults(func=cmd_caps)

    p = _add_common(sub.add_parser("doctor"))
    p.add_argument("project", nargs="?")
    p.add_argument("--offline", action="store_true", help="skip host spawn")
    p.add_argument("--host-exe", default=None)
    p.add_argument("--pin-host", action="store_true")
    p.set_defaults(func=cmd_doctor)

    p = _add_common(sub.add_parser("selftest"))
    p.set_defaults(func=cmd_selftest)

    p = _add_common(sub.add_parser("save"), run_dir=True, dry_run=True, token=True)
    p.add_argument("project")
    p.set_defaults(func=cmd_save)

    p = _add_common(sub.add_parser("save-as"), run_dir=True, apply_flag=True)
    p.add_argument("project")
    p.add_argument("path")
    p.add_argument("--title", default=None)
    p.set_defaults(func=cmd_save_as)

    p = _add_common(sub.add_parser("comments"), run_dir=True, dry_run=True, token=True)
    p.add_argument("action", choices=["export", "apply", "diff"])
    p.add_argument("project", nargs="?")
    p.add_argument("extra", nargs="?", default=None)
    p.add_argument("--changes", default=None)
    p.add_argument("--set", action="append", default=[])
    p.add_argument("--remove", action="append", default=[])
    p.add_argument("--out", default=None)
    p.add_argument("--before", default=None,
                   help="export XML file read as the before side of 'comments diff'")
    p.add_argument("--after", default=None,
                   help="export XML file read as the after side of 'comments diff'")
    p.add_argument("--no-rebuild", action="store_true")
    p.add_argument("--no-save", action="store_true")
    p.set_defaults(func=cmd_comments)

    p = _add_common(sub.add_parser("verify"))
    p.add_argument("project")
    p.add_argument("other")
    p.set_defaults(func=cmd_verify)

    p = _add_common(sub.add_parser("recover"), run_dir=True)
    p.add_argument("project")
    p.set_defaults(func=cmd_recover)

    p = _add_common(sub.add_parser("restore"), run_dir=True, apply_flag=True)
    p.add_argument("project")
    p.add_argument("backup", nargs="?")
    p.add_argument("--backup-path", dest="backup_path", default=None)
    p.set_defaults(func=cmd_restore, backup=None)

    p = _add_common(sub.add_parser("publish"), run_dir=True, apply_flag=True)
    p.add_argument("--from-run", dest="from_run", required=True)
    p.add_argument("--to", dest="to", required=True)
    p.set_defaults(func=cmd_publish)

    p = _add_common(sub.add_parser("fingerprint"))
    p.add_argument("gx3")
    p.set_defaults(func=cmd_fingerprint)

    p = _add_common(sub.add_parser("evidence"))
    p.add_argument("action", choices=["run", "verify", "promote"])
    p.add_argument("target", nargs="?", default=None)
    p.add_argument("--ids", nargs="*", default=None)
    p.add_argument("--receipt", default=None)
    p.add_argument("--engine", default=None)
    p.add_argument("--cpu", default=None)
    p.add_argument("--target-kind", default=None)
    p.add_argument("--level", default="L2")
    p.add_argument("--reviewer", default=None)
    p.add_argument("--artifact", default=None)
    p.set_defaults(func=cmd_evidence)

    p = _add_common(sub.add_parser("gx3-read"))
    p.add_argument("gx3")
    p.add_argument("--section", default="summary",
                   choices=["summary", "config", "progress", "comments", "labels",
                            "programs"])
    p.set_defaults(func=cmd_gx3_read)

    p = _add_common(sub.add_parser("session"))
    p.add_argument("action", choices=["list", "status", "start", "stop", "open", "close"])
    p.add_argument("--project", default=None)
    p.add_argument("--extra", default=None)
    p.set_defaults(func=cmd_session)

    p = _add_common(sub.add_parser("rename-object"), run_dir=True, apply_flag=True)
    p.add_argument("project")
    p.add_argument("name")
    p.add_argument("new_name")
    p.set_defaults(func=cmd_rename_object)

    p = _add_common(sub.add_parser("delete-object"), run_dir=True, apply_flag=True)
    p.add_argument("project")
    p.add_argument("name")
    p.set_defaults(func=cmd_delete_object)

    p = _add_common(sub.add_parser("change-plc-type"), run_dir=True, apply_flag=True)
    p.add_argument("project")
    p.add_argument("cpu")
    p.set_defaults(func=cmd_change_plc_type)

    p = _add_common(sub.add_parser("mcp"))
    p.set_defaults(func=cmd_mcp)

    return parser


def command_names():
    parser = build_parser()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return sorted(action.choices.keys())
    return []


_REMOTE_ACTIONS = ("run", "stop", "pause", "reset")


def _normalize_argv(argv):
    """Accept both ``remote <action> --sim PROJECT`` and ``remote <action> PROJECT --sim``.

    Older Python 3.12 patch releases mis-parse the option-before-positional form
    of the ``nargs='?'`` remote project.  Normalising the argv before argparse
    keeps the documented CLI order-independent without depending on that fix.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    for i, token in enumerate(args):
        if token != "remote" or i + 3 >= len(args):
            continue
        if args[i + 1] not in _REMOTE_ACTIONS or args[i + 2] != "--sim":
            continue
        project = args[i + 3]
        if project.startswith("-"):
            continue
        return args[:i + 2] + [project, "--sim"] + args[i + 4:]
    return args


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(_normalize_argv(argv))
    command = args.command
    try:
        env = args.func(args)
        code = EXIT_OK if env.get("ok") else EXIT_REFUSED
        if env.get("error"):
            exc_code = env["error"].get("code") or ""
            if exc_code in ("VALIDATION_FAILED",):
                code = EXIT_REFUSED
            elif exc_code in ("DOCTOR_FAILED", "CAPS_CHECK_FAILED", "SELFTEST_FAILED"):
                code = EXIT_FAILURE
        text = dumps(env) if getattr(args, "json", False) else json.dumps(
            env, ensure_ascii=False, separators=(",", ":"), default=str)
        print(text)
        return code
    except Gx3Error as exc:
        env = envelope(False, command, error=exc.to_dict(), checks=exc.checks,
                       steps=exc.steps, receipt=_receipt_ref(exc),
                       data=(exc.details or {}))
        print(json.dumps(env, ensure_ascii=False, separators=(",", ":"), default=str))
        return exc.exit_code
    except HostUnreachable as exc:
        err = Gx3Error("HOST_UNAVAILABLE", str(exc))
        print(json.dumps(envelope(False, command, error=err.to_dict()),
                         ensure_ascii=False, separators=(",", ":"), default=str))
        return err.exit_code
    except HostError as exc:
        err = Gx3Error("HOST_UNAVAILABLE", str(exc))
        print(json.dumps(envelope(False, command, error=err.to_dict()),
                         ensure_ascii=False, separators=(",", ":"), default=str))
        return err.exit_code
    except GxError as exc:
        err = error_for_gx(exc.op or command, exc.rc, exc.hr, exc.data)
        print(json.dumps(envelope(False, command, error=err.to_dict()),
                         ensure_ascii=False, separators=(",", ":"), default=str))
        return err.exit_code
    except SlmpError as exc:
        err = Gx3Error("POLICY_REFUSED", "SLMP is hard-disabled (C4): %s" % exc)
        print(json.dumps(envelope(False, command, error=err.to_dict()),
                         ensure_ascii=False, separators=(",", ":"), default=str))
        return err.exit_code
    except (ValueError, FileNotFoundError, KeyError, PermissionError) as exc:
        err = Gx3Error("INVALID_INPUT", "%s: %s" % (type(exc).__name__, exc))
        print(json.dumps(envelope(False, command, error=err.to_dict()),
                         ensure_ascii=False, separators=(",", ":"), default=str))
        return err.exit_code


if __name__ == "__main__":
    sys.exit(main())
