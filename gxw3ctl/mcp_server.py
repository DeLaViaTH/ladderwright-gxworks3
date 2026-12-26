"""Stateless MCP stdio server over the session daemon (U-17, M2).

* JSON-RPC 2.0 on stdin/stdout (one JSON object per line); logs go to stderr.
* No COM here: project tools go through ``gx3ctl.session`` (daemon) with an
  explicit ``session_id``.
* Tools come from the capability registry: operation-only, no C4 tools, no
  ``kind != operation`` entries, no ``confirm`` bool.
* Two-step forced for file-mutating tools (``TOKEN_TOOLS``): the first call
  runs a preview (``dry_run=True`` is forced), returns the preview record +
  single-use ``token`` + ``run_id``; the second call passes ``token`` and
  ``run_dir`` (= the preview ``run_id``) and is bound to the preview state
  hash/tool kind/target by ``state.validate_token``.  Simulator/device tools
  have no project file to bind a preview to; they are policy-gated and still
  write receipts.
* Parameters: every schema parameter of a tool is forwarded verbatim in the
  daemon call ``kwargs`` and reaches the operation; only unknown argument keys
  are dropped and ``method``/``kwargs``/``confirm`` can never be overridden from
  the arguments.  Caller parameters therefore change the operation and the
  ``checks`` it reports (e.g. ``write_devices`` ``bits`` feeds the ``readback``
  check, ``comments_apply`` ``remove`` feeds the comment readback/count checks)
  - the G23 "param override changes >= 1 check" test is in
  ``tests/test_mcp_timeout.py``.
* Result = ``{content: [{type: "text", text}], structuredContent, isError}``.
"""
from __future__ import annotations

import json
import os
import sys

from . import registry, session as session_mod, state
from .errors import VERSION

PROTOCOL_VERSION = "2024-11-05"

# tool name -> (capability id, daemon method, parameter names, mutating, readOnly)
TOOL_MAP = {
    "project_info": ("project.info", "info", [], False, True),
    "export_xml": ("export.xml", "export_xml", ["path"], False, True),
    "validate": ("validators.offline", "validate", [], False, True),
    "read_ladder": ("ladder.authoring", "read_ladder", ["pou"], False, True),
    "read_st": ("st.authoring", "read_st", ["pou"], False, True),
    "apply_xml": ("import.xml", "apply_xml", ["path", "rebuild", "save", "dry_run"], True, False),
    "write_st": ("st.authoring", "write_st", ["pou", "code", "rebuild", "save", "dry_run"], True, False),
    "write_ladder": ("ladder.authoring", "write_ladder",
                     ["pou", "instructions", "rebuild", "save", "dry_run"], True, False),
    "add_st_pou": ("st.authoring", "add_st_pou",
                   ["name", "st_text", "pou_type", "local_labels", "rebuild", "save",
                    "dry_run", "return_type"], True, False),
    "add_ladder_pou": ("ladder.authoring", "add_ladder_pou",
                       ["name", "instructions", "pou_type", "local_labels", "folder",
                        "rebuild", "save", "dry_run"], True, False),
    "apply_model": ("model.apply", "apply_model", ["model", "rebuild", "save", "dry_run"],
                    True, False),
    "comments_apply": ("device_comments.write", "apply_comments",
                       ["changes", "remove", "rebuild", "save", "dry_run"], True, False),
    "save": ("project.save", "save", ["dry_run"], True, False),
    "read_devices": ("device.read", "read_devices", ["devices"], False, True),
    "write_devices": ("device.write", "write_devices", ["bits", "words", "dwords", "qwords"],
                      True, False),
    "sim_start": ("sim.lifecycle", "sim_start", [], True, False),
    "sim_stop": ("sim.lifecycle", "sim_stop", [], True, False),
    "plc_run": ("sim.run_stop_reset", "plc_run", [], True, False),
    "plc_stop": ("sim.run_stop_reset", "plc_stop", [], True, False),
    "plc_reset": ("sim.run_stop_reset", "plc_reset", [], True, False),
    "download": ("transfer.download_sim", "download",
                 ["write_mode", "files", "exclude_memory_card", "open_online", "stop_sim",
                  "reset_after", "run_after"], True, False),
}
SESSION_TOOLS = ("sessions_list", "project_open", "project_close", "ping")

# Tools that mutate the project file: two-step preview -> token is forced.
# ``token``/``run_dir`` are optional schema params on these tools only.
TOKEN_TOOLS = frozenset({
    "apply_xml", "write_st", "write_ladder", "add_st_pou", "add_ladder_pou",
    "apply_model", "comments_apply", "save",
})

OFFLINE_TOOLS = {
    "caps": ("caps.registry_check", lambda args: {
        "capabilities": registry.list_capabilities(),
        "summary": registry.summary()}),
    "fingerprint": ("gx3.fingerprint", lambda args: __import__(
        "gxw3ctl.fingerprint", fromlist=["fingerprint"]).fingerprint(args.get("path"))),
}

# timeout bounds (seconds) accepted by every project tool
MIN_TIMEOUT = 0.01
MAX_TIMEOUT = 3600.0


def parse_timeout(value):
    """Validate a per-call ``timeout`` argument; returns ``(seconds, message)``.

    Valid: an int/float (not bool) that converts to a finite number in
    0.01..3600 seconds.  Everything else - non-numbers, NaN/Infinity, values out
    of range and huge integers whose float conversion overflows (``10**400``) -
    returns ``(None, message)`` so the handler answers INVALID_INPUT instead of
    letting OverflowError escape to the generic exception handler.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, "timeout must be a number of seconds"
    try:
        timeout = float(value)
    except (OverflowError, ValueError):
        return None, "timeout must be between 0.01 and 3600 seconds"
    if not (MIN_TIMEOUT <= timeout <= MAX_TIMEOUT):
        return None, "timeout must be between 0.01 and 3600 seconds"
    return timeout, None


def _schema(params, mutating, read_only=False, two_step=False):
    props = {"session_id": {"type": "string",
                            "description": "session id from project_open (required)"}}
    required = ["session_id"]
    for name in params:
        if name in ("rebuild", "save", "dry_run", "exclude_memory_card", "open_online",
                    "stop_sim", "reset_after", "run_after"):
            props[name] = {"type": "boolean"}
        elif name in ("instructions", "local_labels", "devices", "files", "remove"):
            props[name] = {"type": "array"}
        elif name in ("bits", "words", "dwords", "qwords", "changes", "model"):
            props[name] = {"type": "object"}
        elif name in ("write_mode", "pou_type"):
            props[name] = {"type": "string" if name == "pou_type" else "integer"}
        else:
            props[name] = {"type": "string"}
        if name in ("path", "pou", "code", "name", "st_text", "instructions", "changes",
                    "devices", "model"):
            required.append(name)
    if two_step:
        props["token"] = {"type": "string",
                          "description": "preview token from the first (preview) call; "
                                         "pass together with run_dir to apply"}
        props["run_dir"] = {"type": "string",
                            "description": "the preview's run_dir path (or its bare "
                                           "run_id); required with token"}
    props["timeout"] = {
        "type": "number",
        "description": "optional per-op timeout in seconds forwarded to the session "
                       "daemon (default 120 s; 300 s for build/import style calls); "
                       "on expiry the call returns HOST_TIMEOUT with an unknown "
                       "session state"}
    return {"type": "object", "properties": props, "required": required,
            "additionalProperties": False}


def tools_list():
    caps = {c["id"]: c for c in registry.list_capabilities()}
    tools = []
    for name, (cap_id, _method, params, mutating, read_only) in TOOL_MAP.items():
        cap = caps.get(cap_id)
        if cap is None or cap.get("kind") != "operation":
            continue
        if cap.get("family") == "transfer" and cap.get("conditions", {}).get("real"):
            continue
        tools.append({
            "name": name,
            "description": (cap.get("title") or name) +
                           (" (mutating; two-step: call without token to preview and "
                            "receive token + run_id, then repeat with token and "
                            "run_dir=run_id to apply)" if name in TOKEN_TOOLS else
                            (" (mutating; writes the simulator)" if mutating
                             else " (read-only)")),
            "inputSchema": _schema(params, mutating, read_only,
                                   two_step=name in TOKEN_TOOLS),
            "annotations": {"readOnlyHint": bool(read_only),
                            "destructiveHint": False},
        })
    for name in SESSION_TOOLS:
        params = []
        if name == "project_open":
            params = ["path"]
        elif name == "project_close":
            params = ["session_id"]
        schema = {"type": "object", "properties": {}, "additionalProperties": False}
        if name == "project_open":
            schema["properties"] = {"path": {"type": "string"},
                                    "readonly": {"type": "boolean"}}
            schema["required"] = ["path"]
        elif name == "project_close":
            schema["properties"] = {"session_id": {"type": "string"}}
            schema["required"] = ["session_id"]
        tools.append({"name": name, "description": "session daemon: " + name,
                      "inputSchema": schema,
                      "annotations": {"readOnlyHint": name != "project_open",
                                      "destructiveHint": False}})
    for name, (cap_id, _fn) in OFFLINE_TOOLS.items():
        cap = caps.get(cap_id)
        if cap is None or cap.get("kind") != "operation":
            continue
        schema = {"type": "object", "properties": {}, "additionalProperties": False}
        if name == "fingerprint":
            schema["properties"] = {"path": {"type": "string"}}
            schema["required"] = ["path"]
        tools.append({"name": name, "description": cap.get("title") or name,
                      "inputSchema": schema,
                      "annotations": {"readOnlyHint": True, "destructiveHint": False}})
    return tools


def _text_result(data, is_error=False):
    text = json.dumps(data, ensure_ascii=False, default=str)
    return {"content": [{"type": "text", "text": text}],
            "structuredContent": data if isinstance(data, dict) else {"value": data},
            "isError": bool(is_error)}


def call_tool(name, arguments, client=None):
    """Execute one tool; returns the MCP result dict. ``client`` is injectable."""
    arguments = arguments or {}
    request = client or session_mod.request
    try:
        if name == "sessions_list":
            data = request({"op": "list"})
            return _text_result(data)
        if name == "ping":
            return _text_result(request({"op": "ping"}))
        if name == "project_open":
            data = request({"op": "open", "path": arguments.get("path"),
                            "readonly": bool(arguments.get("readonly", False))})
            return _text_result(data)
        if name == "project_close":
            data = request({"op": "close", "session_id": arguments.get("session_id")})
            return _text_result(data)
        if name in OFFLINE_TOOLS:
            _cap, fn = OFFLINE_TOOLS[name]
            return _text_result(fn(arguments))
        if name not in TOOL_MAP:
            return _text_result({"ok": False, "error": {"code": "UNKNOWN_TOOL",
                                                        "message": name}}, True)
        cap_id, method, params, mutating, read_only = TOOL_MAP[name]
        caps = {c["id"] for c in registry.operations()}
        if cap_id not in caps:
            return _text_result({"ok": False, "error": {
                "code": "CAPABILITY_NOT_OPERATION", "message": cap_id}}, True)
        session_id = arguments.get("session_id")
        if not session_id:
            return _text_result({"ok": False, "error": {
                "code": "INVALID_INPUT", "message": "session_id is required",
                "remediation": "call project_open first"}}, True)
        allowed = set(params)
        if name in TOKEN_TOOLS:
            allowed.update(("token", "run_dir"))
        timeout = arguments.get("timeout")
        if timeout is not None:
            timeout, message = parse_timeout(timeout)
            if message:
                return _text_result({"ok": False, "error": {
                    "code": "INVALID_INPUT", "message": message}}, True)
        kwargs = {k: v for k, v in arguments.items()
                  if k in allowed and v is not None}
        two_step = None
        if name in TOKEN_TOOLS:
            token = kwargs.pop("token", None)
            run_dir = kwargs.pop("run_dir", None)
            if token:
                if not run_dir:
                    return _text_result({
                        "ok": False, "error": {
                            "code": "INVALID_INPUT",
                            "message": "token requires run_dir (the preview run_id)",
                            "remediation": "pass the run_id returned by the preview as "
                                           "run_dir together with token"}}, True)
                kwargs["token"] = token
                # run_dir is a directory override in the API; accept the bare
                # preview run_id as returned in ``run_id`` and resolve it.
                if not os.path.isabs(run_dir) and not os.path.isdir(run_dir):
                    run_dir = state.run_dir(run_dir)
                kwargs["run_dir"] = run_dir
                two_step = "apply"
            else:
                if run_dir:
                    return _text_result({
                        "ok": False, "error": {
                            "code": "INVALID_INPUT",
                            "message": "run_dir requires token",
                            "remediation": "call again without token/run_dir to get a "
                                           "fresh preview and token"}}, True)
                # no token: never mutate from a single MCP call; force the preview
                kwargs["dry_run"] = True
                two_step = "preview"
        payload = {"op": "call", "session_id": session_id,
                   "method": method, "kwargs": kwargs}
        if timeout is not None:
            payload["timeout"] = timeout
        data = request(payload)
        result = data if isinstance(data, dict) else {"value": data}
        if isinstance(result, dict) and "receipt" in result:
            result.setdefault("receipts", [])
        if isinstance(result, dict) and two_step == "preview":
            result["preview_required"] = True
            result["next"] = {
                "tool": name, "token": result.get("token"),
                "run_id": result.get("run_id"),
                "run_dir": result.get("run_dir"),
                "note": "repeat the same call with token and run_dir to apply; the "
                        "token is single-use, state-bound and expires"}
        if two_step == "apply":
            outcome = result.get("outcome") if isinstance(result, dict) else None
            if outcome not in ("committed", "no_op"):
                return _text_result({
                    "ok": False, "data": result,
                    "error": {"code": "NOT_COMMITTED",
                              "message": "two-step apply did not commit (outcome=%r)"
                                         % (outcome,)}}, True)
        return _text_result({"ok": True, "data": result})
    except Exception as exc:  # noqa: BLE001 - MCP must return isError, not crash
        code = getattr(exc, "code", type(exc).__name__)
        payload = {"ok": False, "error": {"code": code, "message": str(exc),
                                          "details": getattr(exc, "details", None)}}
        return _text_result(payload, True)


def handle(request):
    """Handle one JSON-RPC object; returns a response dict or None for notifications."""
    if not isinstance(request, dict):
        return {"jsonrpc": "2.0", "id": None,
                "error": {"code": -32600, "message": "invalid request"}}
    method = request.get("method")
    req_id = request.get("id")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "gx3ctl-mcp", "version": VERSION}}}
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id,
                "result": {"tools": tools_list()}}
    if method == "tools/call":
        params = request.get("params") or {}
        result = call_tool(params.get("name"), params.get("arguments") or {})
        return {"jsonrpc": "2.0", "id": req_id, "result": result}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    return {"jsonrpc": "2.0", "id": req_id,
            "error": {"code": -32601, "message": "method not found: %s" % method}}


def run_stdio(stdin=None, stdout=None):
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        text = line.strip()
        if not text:
            continue
        try:
            request = json.loads(text)
        except ValueError as exc:
            response = {"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32700, "message": str(exc)}}
        else:
            response = handle(request)
        if response is not None:
            stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            stdout.flush()
            print("[mcp] response %s" % response.get("id"), file=sys.stderr)
    return 0
