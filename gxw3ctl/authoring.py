"""Edit GX Works3 PLCopen XML exports (authoring helpers).

GX Works3 exports (``Project.export_xml``) use the PLCopen TC6 schema with
Mitsubishi ``addData`` blocks:

* ST bodies live in ``<body><ST><html xml:space="preserve">CODE</html></ST></body>``;
* Ladder bodies live in ``<body><addData>...<bodyMLD><instruction step="N"
  content="LD X0" />...</bodyMLD>...</addData></body>`` — an instruction list.

These helpers change only the body of an existing POU, keeping the rest of the
document byte-for-byte intact so GX Works3 accepts the changed document in
``Project.import_xml``.  ``build_st_pou_import`` builds a minimal import
document that adds new ST POUs (e.g. an ST function block) to an existing
project.
"""
import html
import re
import xml.etree.ElementTree as ET

from . import validators
from .errors import Gx3Error

_POU_RE = re.compile(r'<pou\s+name="([^"]+)"([^>]*)>(.*?)</pou>', re.S)
_ST_HTML_RE = re.compile(r'(<ST>\s*<html[^>]*>)(.*?)(</html>\s*</ST>)', re.S)
_BODYMLD_RE = re.compile(r'(<bodyMLD>)(.*?)(</bodyMLD>)', re.S)
_INSTR_RE = re.compile(r'<instruction\b([^>]*)/>', re.S)
_ATTR_RE = re.compile(r'(\w+)\s*=\s*"([^"]*)"', re.S)

_PLCOPEN = "http://www.plcopen.org/xml/tc6_0201"
_MITSUBISHI = "http://www.mitsubishielectric.com/xml/"
_XHTML = "http://www.w3.org/1999/xhtml"
_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_CLASSES = {"VAR": "localVars", "VAR_INPUT": "inputVars",
            "VAR_OUTPUT": "outputVars", "VAR_IN_OUT": "inOutVars"}
_SECTION_ORDER = ("returnType", "localVars", "tempVars", "inputVars", "outputVars", "inOutVars")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PRIMITIVES = {"BOOL", "INT", "DINT", "REAL", "WORD", "DWORD", "LWORD", "LINT",
               "UINT", "UDINT", "ULINT", "SINT", "USINT", "TIME"}
_POU_TYPES = {"program": ("program", None, None),
              "function_block": ("functionBlock", "functionBlock", "FBFILE"),
              "function": ("function", "function", "FUNFILE")}
# Every GX export stamps a new fileHeader/@creationDateTime.  A generated
# import payload is built from a fresh export on the apply call, so keeping
# that volatile timestamp made the payload hash (and therefore every
# preview -> token apply for add-st/add-ladder/write-ladder) differ when the
# two calls crossed a second.  Normalize the generated header to the source
# project's modificationDateTime (or a fixed value when there is none).
_STABLE_HEADER_TIME = "2000-01-01T00:00:00+07:00"


_FILEHEADER_CREATED_RE = re.compile(
    r'(<fileHeader\b[^>]*\bcreationDateTime=")([^"]*)(")')
_CONTENT_MODIFIED_RE = re.compile(
    r'<contentHeader\b[^>]*\bmodificationDateTime="([^"]*)"')


def normalize_export_header(text):
    """Make a generated payload's volatile fileHeader timestamp deterministic."""
    match = _CONTENT_MODIFIED_RE.search(text)
    stable = match.group(1) if match else _STABLE_HEADER_TIME
    return _FILEHEADER_CREATED_RE.sub(
        lambda m: m.group(1) + stable + m.group(3), text, count=1)


def stable_header_copy(header, content):
    """Deep-copy a header with volatile creationDateTime normalized."""
    import copy as _copy
    if header is None:
        return None
    result = _copy.deepcopy(header)
    stable = content.get("modificationDateTime") if content is not None else None
    if result.tag.rsplit("}", 1)[-1] == "fileHeader":
        result.set("creationDateTime", stable or _STABLE_HEADER_TIME)
    return result


def read_xml(path):
    """Read a GX Works3 XML export; returns (text, encoding)."""
    with open(path, "rb") as handle:
        raw = handle.read()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16"), "utf-16"
    return raw.decode("utf-8-sig"), "utf-8"


def write_xml(path, text, encoding="utf-16"):
    with open(path, "w", encoding=encoding, newline="") as handle:
        handle.write(text)


def _pou_span(text, pou):
    for m in _POU_RE.finditer(text):
        if m.group(1) == pou:
            return m
    raise KeyError("POU not found in XML: " + str(pou))


def _language(block):
    if "<ST>" in block:
        return "ST"
    if "<bodyMLD>" in block:
        return "LD"
    if "<SFC" in block:
        return "SFC"
    if "<FBD" in block or "<LDFBD" in block:
        return "FBD"
    return "unknown"


def list_pous(text):
    """List POUs in a GX Works3 PLCopen XML export."""
    result = []
    for m in _POU_RE.finditer(text):
        pou_type = ""
        for name, value in _ATTR_RE.findall(m.group(2)):
            if name == "pouType":
                pou_type = value
        result.append({"name": m.group(1), "pou_type": pou_type, "language": _language(m.group(3))})
    return result


def get_st_code(text, pou):
    m = _pou_span(text, pou)
    block = m.group(3)
    sm = _ST_HTML_RE.search(block)
    if not sm:
        raise ValueError("POU %r has no ST body" % (pou,))
    return html.unescape(sm.group(2))


def set_st_code(text, pou, code):
    """Replace the ST body of ``pou`` with ``code``; returns the new XML text."""
    m = _pou_span(text, pou)
    block = m.group(3)
    sm = _ST_HTML_RE.search(block)
    if not sm:
        raise ValueError("POU %r has no ST body (is it a ladder POU?)" % (pou,))
    escaped = html.escape(code, quote=False)
    new_block = block[:sm.start(2)] + escaped + block[sm.end(2):]
    return normalize_export_header(text[:m.start(3)] + new_block + text[m.end(3):])


def get_ladder(text, pou):
    """Return the ladder instruction list of ``pou`` as [{'step': int, 'content': str}]."""
    m = _pou_span(text, pou)
    block = m.group(3)
    bm = _BODYMLD_RE.search(block)
    if not bm:
        raise ValueError("POU %r has no bodyMLD (ladder) body" % (pou,))
    rows = []
    for attrs in _INSTR_RE.findall(bm.group(2)):
        values = dict(_ATTR_RE.findall(attrs))
        rows.append({
            "step": int(values.get("step", 0) or 0),
            "content": html.unescape(values.get("content", "")),
        })
    return rows


class InstructionRefused(ValueError, Gx3Error):
    """A ladder instruction list refused before any payload is built.

    Both a ``ValueError`` (the authoring helpers' historical contract, kept so
    existing callers/tests catch it) and a :class:`~gxw3ctl.errors.Gx3Error`
    carrying the structured ``code`` -- ``INVALID_INPUT`` for a malformed
    ``instructions`` argument, ``VALIDATION_FAILED`` for blocking instruction
    findings (blockers under ``details["findings"]``, any non-blocking warnings
    under ``details["warnings"]``; per R3 only error findings and the promoted
    ``fb_call_label_undeclared`` block) -- so the CLI, the session daemon and
    the MCP tool layer surface the real refusal code instead of reporting an
    internal session error.
    """

    def __init__(self, code, message=None, **kwargs):
        Gx3Error.__init__(self, code, message, **kwargs)


def instruction_rows(instructions, where="instructions"):
    """Validate and normalise a ladder instruction list.

    Only a list (or tuple) of instruction *strings* is accepted: a bare string
    would be iterated character by character (``"LD X0"`` -> ``"L"``, ``"D"``,
    ...) and a ``read_ladder`` row mapping (``{"step": 0, "content": "LD
    X0"}``) would be committed as its ``repr`` -- both silently corrupt the
    ladder body.  Blank rows are dropped; returned rows are stripped strings.

    Raises :class:`InstructionRefused` (``INVALID_INPUT``) for any other shape.
    """
    if isinstance(instructions, (str, bytes)):
        raise InstructionRefused(
            "INVALID_INPUT",
            "%s must be a list of instruction strings (e.g. ['LD X0', 'OUT M0']), "
            "not a single %s %r" % (where, type(instructions).__name__,
                                    str(instructions)[:60]),
            details={"where": where, "got_type": type(instructions).__name__})
    if not isinstance(instructions, (list, tuple)):
        raise InstructionRefused(
            "INVALID_INPUT",
            "%s must be a list of instruction strings, not %s"
            % (where, type(instructions).__name__),
            details={"where": where, "got_type": type(instructions).__name__})
    rows = []
    for index, item in enumerate(instructions):
        if not isinstance(item, str):
            hint = ""
            if isinstance(item, dict) and "content" in item:
                hint = ("; a read_ladder row is a dict -- pass the row contents, "
                        "e.g. [row['content'] for row in rows]")
            raise InstructionRefused(
                "INVALID_INPUT",
                "%s[%d] must be an instruction string (e.g. 'LD X0'), not %s %r%s"
                % (where, index, type(item).__name__, str(item)[:60], hint),
                details={"where": where, "index": index,
                         "got_type": type(item).__name__})
        content = item.strip()
        if content:
            rows.append(content)
    return rows


def instruction_findings(instructions, kind="function_block", local_labels=None,
                         allow_fb_call=False):
    """``validators.validate_instructions`` findings for a ladder import list.

    Only the same-import FBCALL/FUNCALL guard (``fb_call_in_ladder_list``) is
    dropped when the caller takes the staged opt-in ``allow_fb_call=True``;
    every other rule (block markers, pin rows, pin names, undeclared FBCALL
    instance, END placement, ...) stays.
    """
    findings = validators.validate_instructions(instructions, kind=kind,
                                                local_labels=local_labels)
    if allow_fb_call:
        findings = [f for f in findings if f["code"] != "fb_call_in_ladder_list"]
    return findings


def first_instruction_problem(findings):
    """The finding to report: the first error, else the first finding."""
    for finding in findings:
        if finding.get("severity") == "error":
            return finding
    return findings[0] if findings else None


#: Warning-severity findings that still refuse an authoring payload.  A warning
#: in whole-project ``validate_export`` is reported only (R3), but an FBCALL
#: instance label that is not declared in the POU interface, the project
#: globals or the labels the call adds cannot resolve, so the authoring paths
#: keep refusing it (F5, ``fb_call_label_undeclared``).  Every other warning
#: finding -- ``comment_too_long``, ``empty_comment``, ``fb_call_pin_type`` --
#: is reported (``details["warnings"]`` on a refusal, ``result["warnings"]`` /
#: ``result["instruction_warnings"]`` on a commit) and never blocks.
AUTHORING_BLOCKING_WARNING_CODES = frozenset({"fb_call_label_undeclared"})


def instruction_is_blocking(finding):
    """True when a finding refuses an authoring payload (R3 severity gating).

    Only ``severity == "error"`` findings block, plus the authoring-promoted
    warning codes in :data:`AUTHORING_BLOCKING_WARNING_CODES`.
    """
    return (str(finding.get("severity")) == "error"
            or finding.get("code") in AUTHORING_BLOCKING_WARNING_CODES)


def instruction_blockers(findings):
    """The findings that refuse an authoring payload (errors + promoted warnings)."""
    return [finding for finding in findings or () if instruction_is_blocking(finding)]


def instruction_warnings(findings):
    """The findings that are reported but never block (R3)."""
    return [finding for finding in findings or () if not instruction_is_blocking(finding)]


def instruction_warning_messages(findings):
    """``result["warnings"]`` strings for the non-blocking findings."""
    return ["%s: %s" % (finding.get("code"), finding.get("message"))
            for finding in instruction_warnings(findings)]


def refuse_instruction_findings(where, findings, **details):
    """Raise :class:`InstructionRefused` (``VALIDATION_FAILED``) for blocking findings.

    Only error-severity findings and :data:`AUTHORING_BLOCKING_WARNING_CODES`
    block: non-blocking warnings are reported in ``details["warnings"]`` of the
    raised error and never raise on their own (``None`` is returned when
    nothing blocks).
    """
    findings = list(findings or ())
    blockers = instruction_blockers(findings)
    if not blockers:
        return None
    warning_rows = instruction_warnings(findings)
    problem = first_instruction_problem(blockers)
    info = {"where": where}
    info.update(details)
    info["findings"] = [dict(finding) for finding in blockers]
    if warning_rows:
        info["warnings"] = [dict(finding) for finding in warning_rows]
    raise InstructionRefused("VALIDATION_FAILED", problem["message"], details=info)


def declared_label_names(export_text, pou_name, extra_labels=()):
    """Declared label names visible for one POU in an export.

    The POU's interface labels + the project's global labels + ``extra_labels``
    (labels an update adds).  Used as the complete declaration set for the
    FBCALL instance check (``validators.fb_call_label_undeclared``) in the
    authoring path.
    """
    context = _project_context(export_text)
    target = None
    for node in context["root"].iter():
        if node.tag.rsplit("}", 1)[-1] == "pou" and node.get("name") == pou_name:
            target = node
            break
    return _declared_label_names(context, target, extra_labels)


def _declared_label_names(context, pou_node, extra_labels=()):
    names = set()
    if pou_node is not None:
        for variable in pou_node.iter():
            if variable.tag.rsplit("}", 1)[-1] == "variable" and variable.get("name"):
                names.add(variable.get("name"))
    for node in context["root"].iter():
        if node.tag.rsplit("}", 1)[-1] != "globalVars":
            continue
        for child in node:
            if child.tag.rsplit("}", 1)[-1] == "variable" and child.get("name"):
                names.add(child.get("name"))
    for label in extra_labels or ():
        name = label.get("name") if isinstance(label, dict) else label
        if name:
            names.add(str(name))
    return sorted(names)


def set_ladder(text, pou, instructions, program=None):
    """Replace the ladder bodyMLD of ``pou`` with an instruction list.

    ``instructions`` must be a list of instruction strings ("LD M0"); a bare
    string or a list of ``read_ladder`` row dicts is refused with
    ``INVALID_INPUT`` (see :func:`instruction_rows`).  GX Works3 recomputes the
    ``step`` numbers itself, so a plain content list is enough.  A program body
    gets an ``END`` appended when missing; an FB or function body must not end
    with ``END`` (``program=None`` detects it from the POU's ``pouType``).
    """
    items = instruction_rows(instructions, "ladder instructions")
    if program is None:
        program = 'pouType="program"' in _pou_span(text, pou).group(2)
    if not items:
        if not program:
            raise ValueError("instruction list is empty")
        items = ["END"]
    if program and not any(s.split()[0].upper() == "END" for s in items if s.split()):
        items.append("END")
    inner = "\n" + "\n".join(
        '                <instruction content="%s" />' % html.escape(s, quote=True) for s in items
    ) + "\n              "
    m = _pou_span(text, pou)
    block = m.group(3)
    bm = _BODYMLD_RE.search(block)
    if not bm:
        raise ValueError("POU %r has no bodyMLD (ladder) body" % (pou,))
    new_block = block[:bm.start(2)] + inner + block[bm.end(2):]
    return normalize_export_header(text[:m.start(3)] + new_block + text[m.end(3):])


# --------------------------------------------------------------------------
# Adding new ST POUs (e.g. ST function blocks) through ImportProjectXml
# --------------------------------------------------------------------------

def _q(name):
    return "{%s}%s" % (_PLCOPEN, name)


def _add(parent, tag, **attrs):
    return ET.SubElement(parent, _q(tag), attrs)


def _data(parent, tag, **attrs):
    add = parent.find(_q("addData"))
    if add is None:
        add = _add(parent, "addData")
    wrapper = _add(add, "data", name=_MITSUBISHI + tag, handleUnknown="implementation")
    return _add(wrapper, tag, **attrs)


_ARRAY_TYPE_RE = re.compile(r"^ARRAY\s*\[(.+)\]\s+OF\s+(.+)$", re.I | re.S)


def _decl_xml_type(parent, data_type, known_types):
    raw = str(data_type or "").strip()
    node = _add(parent, "type")
    array = _ARRAY_TYPE_RE.match(raw)
    base = node
    if array:
        bounds = []
        for part in array.group(1).split(","):
            bound = re.match(r"^\s*(-?\d+)\s*\.\.\s*(-?\d+)\s*$", part)
            if not bound or int(bound.group(1)) > int(bound.group(2)):
                raise ValueError("invalid array bounds: %r" % (data_type,))
            bounds.append((int(bound.group(1)), int(bound.group(2))))
        if len(bounds) > 3:
            raise ValueError("at most 3 array dimensions: %r" % (data_type,))
        array_node = _add(node, "array")
        for lower, upper in bounds:
            if not (-32768 <= lower <= 32767 and -32768 <= upper <= 32767):
                raise ValueError("array bounds out of range: %r" % (data_type,))
            _add(array_node, "dimension", lower=str(lower), upper=str(upper))
        base = _add(array_node, "baseType")
        raw = array.group(2).strip()
    m = re.match(r"^STRING\s*\[\s*(\d+)\s*\]$", raw, re.I)
    if m:
        _add(base, "string", length=str(int(m.group(1))))
        return node
    upper = raw.upper()
    if upper in _PRIMITIVES:
        _add(base, upper)
        return node
    for known in known_types:
        if known.casefold() == raw.casefold():
            _add(base, "derived", name=known)
            return node
    raise ValueError("unsupported data type: %r" % (data_type,))


_GLOBAL_CLASSES = {
    "VAR_GLOBAL": {},
    "VAR_GLOBAL_RETAIN": {"retain": "true"},
    "VAR_GLOBAL_CONSTANT": {"constant": "true"},
}


def _project_context(original_text):
    """Parse an export once: plc type, names, known types, folders and headers."""
    import copy as _copy
    root = ET.fromstring(original_text.lstrip("\ufeff") if isinstance(original_text, str) else original_text)
    plc = root.find("./{%s}addData/{%s}data[@name='%sprojectPlcType']/{%s}projectPlcType"
                    % (_PLCOPEN, _PLCOPEN, _MITSUBISHI, _PLCOPEN))
    plc_name = plc.get("name") if plc is not None else None
    pous = root.findall("./{%s}types/{%s}pous/{%s}pou" % (_PLCOPEN, _PLCOPEN, _PLCOPEN))
    structs = root.findall("./{%s}types/{%s}dataTypes/{%s}dataType" % (_PLCOPEN, _PLCOPEN, _PLCOPEN))
    existing = {p.get("name", "").casefold() for p in pous}
    existing_all = existing | {d.get("name", "").casefold() for d in structs}
    known = [p.get("name") for p in pous if p.get("name")] + [d.get("name") for d in structs if d.get("name")]
    header = root.find("{%s}fileHeader" % _PLCOPEN)
    content = root.find("{%s}contentHeader" % _PLCOPEN)
    folders = {}
    folder_names = set()
    for folder in root.findall("./{%s}addData/{%s}data[@name='%sprojectFolders']/{%s}projectFolders/{%s}folder"
                               % (_PLCOPEN, _PLCOPEN, _MITSUBISHI, _PLCOPEN, _PLCOPEN)):
        if folder.get("name") and folder.get("type"):
            folders.setdefault(folder.get("type"), folder.get("name"))
            folder_names.add(folder.get("name"))
    return {
        "root": root, "plc_name": plc_name, "existing": existing, "existing_all": existing_all,
        "known": known, "folders": folders, "folder_names": folder_names,
        "file_header": stable_header_copy(header, content),
        "content_header": _copy.deepcopy(content) if content is not None else None,
    }


def _validate_new_pou_name(name, context, seen):
    if not _IDENT_RE.match(name):
        raise ValueError("invalid POU name: %r" % (name,))
    for code, message in validators.label_name_problems(name):
        raise ValueError("POU name rejected: %s" % message)
    if name.casefold() in context["existing"] or name.casefold() in seen:
        raise ValueError("POU already exists: " + name)
    seen.add(name.casefold())


def _new_sdt(data_types_node, spec, available, seen):
    name = str(spec.get("name", ""))
    if not _IDENT_RE.match(name):
        raise ValueError("invalid SDT name: %r" % (name,))
    for code, message in validators.label_name_problems(name):
        raise ValueError("SDT name rejected: %s" % message)
    if name.casefold() in seen:
        raise ValueError("SDT or POU already exists: " + name)
    seen.add(name.casefold())
    node = _add(data_types_node, "dataType", name=name)
    struct = _add(_add(node, "baseType"), "struct")
    members = set()
    for field in spec.get("fields", ()):
        field_name = str(field.get("name", ""))
        if not _IDENT_RE.match(field_name):
            raise ValueError("invalid SDT member name: %r" % (field_name,))
        if field_name.casefold() in validators.RESERVED_WORDS:
            raise ValueError("SDT member name rejected (reserved word): %s" % field_name)
        if field_name.casefold() in members:
            raise ValueError("duplicate SDT member: " + field_name)
        members.add(field_name.casefold())
        var = _add(struct, "variable", name=field_name)
        _decl_xml_type(var, field.get("type"), available)
    available.append(name)


def _new_global_labels(config, old_root, specs, available, global_names):
    """Append new global labels to the named label list(s), keeping old labels."""
    by_list = {}
    for spec in specs:
        list_name = str(spec.get("list", "Global"))
        by_list.setdefault(list_name, []).append(spec)
    for list_name, rows in by_list.items():
        for code, message in validators.label_name_problems(list_name):
            if code in ("reserved_word", "invalid_name"):
                raise ValueError("label list name rejected: %s" % message)
        for cls_name in _GLOBAL_CLASSES:
            existing_node = None
            for node in old_root.iter():
                if node.tag.rsplit("}", 1)[-1] != "globalVars" or (node.get("name") or "") != list_name:
                    continue
                retain = (node.get("retain") or "").casefold() == "true"
                constant = (node.get("constant") or "").casefold() == "true"
                if cls_name == "VAR_GLOBAL" and not retain and not constant:
                    existing_node = node
                elif cls_name == "VAR_GLOBAL_RETAIN" and retain and not constant:
                    existing_node = node
                elif cls_name == "VAR_GLOBAL_CONSTANT" and constant and not retain:
                    existing_node = node
            rows_here = [r for r in rows if str(r.get("class", "VAR_GLOBAL")) == cls_name]
            if not rows_here and existing_node is None:
                continue
            if existing_node is not None:
                import copy as _copy
                group = _copy.deepcopy(existing_node)
            else:
                group = _add(config, "globalVars", name=list_name, **dict(_GLOBAL_CLASSES[cls_name]))
            for spec in rows_here:
                name = str(spec.get("name", ""))
                if not _IDENT_RE.match(name):
                    raise ValueError("invalid global label name: %r" % (name,))
                for code, message in validators.label_name_problems(name):
                    raise ValueError("global label rejected: %s" % message)
                if name.casefold() in global_names:
                    raise ValueError("global label already exists: " + name)
                global_names.add(name.casefold())
                attrs = {"name": name}
                if spec.get("address"):
                    attrs["address"] = str(spec["address"])
                var = ET.Element(_q("variable"), attrs)
                _decl_xml_type(var, spec.get("type"), available)
                if spec.get("initial") is not None:
                    initial = ET.Element(_q("initialValue"))
                    _add(initial, "simpleValue", value=str(spec["initial"]))
                    var.append(initial)
                elif cls_name == "VAR_GLOBAL_CONSTANT":
                    raise ValueError("constant global label %r needs an initial value" % name)
                group.append(var)
            if existing_node is not None:
                config.append(group)


def _new_pou(pous_node, spec, context, seen, new_folders, known, global_names,
             warnings=None):
    """Build one new POU node (ST or a ladder FB). Returns True if a POU was built.

    ``warnings``: optional list that receives the non-blocking instruction
    findings of a ladder body (R3); error findings still raise.
    """
    name = str(spec.get("name", ""))
    _validate_new_pou_name(name, context, seen)
    kind = spec.get("pou_type", "function_block")
    if kind not in _POU_TYPES:
        raise ValueError("unsupported POU type: %r" % (kind,))
    language = str(spec.get("language", "st")).lower()
    if language in ("ld", "ladder"):
        language = "ladder"
    elif language != "st":
        raise ValueError("unsupported language: %r" % (language,))
    if language == "ladder" and kind != "function_block":
        raise ValueError("ladder import currently supports function blocks only")
    pou_type, folder_type, default_folder = _POU_TYPES[kind]
    return_type = spec.get("return_type")
    if kind == "function":
        if not isinstance(return_type, str) or return_type.upper() not in _PRIMITIVES:
            raise ValueError("a function POU needs a primitive return_type")
        if not any(str(label.get("class", "VAR")) == "VAR_INPUT"
                   for label in spec.get("local_labels", ())):
            raise ValueError("a function POU needs at least one VAR_INPUT")
    node = _add(pous_node, "pou", name=name, pouType=pou_type)
    interface = _add(node, "interface")
    if kind == "function":
        # GX Works3 writes <returnType><INT/></returnType> (child element,
        # not text); the text form is rejected by ImportProjectXml 0x1903.
        _add(_add(interface, "returnType"), return_type.upper())
    groups = {}
    line = 0
    names = set()
    # GX Works3 labels are numbered from 1 in exported XML.
    for label in spec.get("local_labels", ()):
        var_name = str(label.get("name", ""))
        if not _IDENT_RE.match(var_name):
            raise ValueError("invalid label name: %r" % (var_name,))
        for code, message in validators.label_name_problems(var_name):
            if code in ("reserved_word", "invalid_name", "device_like_name"):
                raise ValueError("label rejected: %s" % message)
        if var_name.casefold() in names:
            raise ValueError("duplicate label: " + var_name)
        if var_name.casefold() in global_names:
            raise ValueError("label %r shadows a global label" % var_name)
        names.add(var_name.casefold())
        cls = str(label.get("class", "VAR"))
        if cls not in _CLASSES:
            raise ValueError("unsupported label class: %r" % (cls,))
        if kind == "function" and cls in ("VAR_OUTPUT", "VAR_IN_OUT"):
            raise ValueError("%s does not support %s" % (kind, cls))
        if kind == "program" and cls != "VAR":
            raise ValueError("program POU supports VAR labels only")
        section = _CLASSES[cls]
        group = groups.get(section)
        if group is None:
            group = ET.Element(_q(section))
            order = _SECTION_ORDER.index(section)
            position = next(
                (i for i, child in enumerate(interface)
                 if (_SECTION_ORDER.index(child.tag.rsplit("}", 1)[-1])
                     if child.tag.rsplit("}", 1)[-1] in _SECTION_ORDER
                     else len(_SECTION_ORDER)) > order),
                len(list(interface)),
            )
            interface.insert(position, group)
            groups[section] = group
        var = ET.Element(_q("variable"), {"name": var_name})
        _decl_xml_type(var, label.get("data_type"), known)
        if "initial" in label:
            initial = ET.Element(_q("initialValue"))
            _add(initial, "simpleValue", value=str(label["initial"]))
            var.append(initial)
        line += 1
        _data(var, "variableLineNumber", number=str(line))
        group.append(var)
    body = _add(node, "body")
    if language == "ladder":
        instructions = instruction_rows(spec.get("instructions"),
                                        "ladder POU instructions")
        label_names = [str(label.get("name", "")) for label in spec.get("local_labels", ())
                       if str(label.get("name", "")).strip()]
        findings = instruction_findings(instructions, kind="function_block",
                                        local_labels=label_names or None)
        refuse_instruction_findings("build_import", findings, pou=name)
        if warnings is not None:
            warnings.extend(instruction_warnings(findings))
        _add(body, "LD")
        mld = _data(body, "bodyMLD")
        for index, content in enumerate(instructions):
            _add(mld, "instruction", step=str(index), content=str(content).strip())
    else:
        st = _add(body, "ST")
        html_node = ET.SubElement(st, "{%s}html" % _XHTML, {_SPACE: "preserve"})
        html_node.text = str(spec.get("st_text", ""))
    if kind == "function_block":
        known.append(name)
    if folder_type:
        folder_name = spec.get("folder")
        if folder_name:
            folder_name = str(folder_name)
        elif context["folders"].get(folder_type):
            folder_name = context["folders"][folder_type]
        else:
            folder_name = default_folder
        if kind == "function":
            _data(node, "pouProperties", isEnEno="false")
        else:
            _data(node, "pouProperties", isEnEno="true", isMcMcr="false")
        _data(node, "pouFolder", name=folder_name)
        context["folders"].setdefault(folder_type, folder_name)
        if folder_name not in context["folder_names"]:
            new_folders[folder_name] = folder_type
            context["folder_names"].add(folder_name)
    return True


# --------------------------------------------------------------------------
# MAIN scan (task) registration for new program POUs
# --------------------------------------------------------------------------

def _main_scan_resource(context):
    """Deep copy of the ORIGINAL export's verified MAIN scan resource.

    GX Works3 executes a program only when it has a ``<pouInstance>`` in the
    MAIN task resource (``<resource name="MAIN">`` carrying
    ``<resourceExecutionType type="scan">``).  A program POU added without that
    registration commits and compiles but never runs (U-19 E2c live run
    20261226T162800: ``fun_st_caller_plain`` scan=[ProgPou], sim D0=0; with
    the registration scan=[ProgPou, ProgST], sim D0=7).  Returns ``None`` when
    the export does not carry exactly one verified MAIN scan resource.
    """
    import copy as _copy

    resources = []
    for node in context["root"].iter():
        if node.tag.rsplit("}", 1)[-1] != "resource" or node.get("name") != "MAIN":
            continue
        if any(sub.tag.rsplit("}", 1)[-1] == "resourceExecutionType"
               and sub.get("type") == "scan" for sub in node.iter()):
            resources.append(node)
    if len(resources) != 1:
        return None
    return _copy.deepcopy(resources[0])


def _register_program_in_scan(resource, prog_name, registered):
    """Append ``<pouInstance name=prog_name>`` to a cloned MAIN scan resource.

    The new instance is inserted right after the last existing ``pouInstance``
    and carries ``pouInstancePosition`` / ``pouInstanceExecuteOrder`` addData
    entries at ``max(existing) + 1`` — the shape verified live through the
    U-19 workaround (``tools/live_u19_variants.py::_register_program_in_scan``,
    case ``fun_st_caller``) and mirrored from the reference
    ``project_xml._append_scan_pous``.  ``registered`` is the set of
    casefolded names already listed in the resource: a program that is already
    registered is never duplicated (returns False).  Returns True when an
    instance was appended.
    """
    instances = [c for c in resource if c.tag.rsplit("}", 1)[-1] == "pouInstance"]
    if prog_name.casefold() in registered:
        return False
    if not instances:
        raise ValueError(
            "cannot register program POU %r in the MAIN scan resource: the existing "
            "scan registration has no pouInstance to infer the order from" % (prog_name,))
    positions, orders = [], []
    for instance in instances:
        for sub in instance.iter():
            tag = sub.tag.rsplit("}", 1)[-1]
            if tag not in ("pouInstancePosition", "pouInstanceExecuteOrder"):
                continue
            try:
                value = int(sub.get("order"))
            except (TypeError, ValueError):
                raise ValueError(
                    "cannot register program POU %r in the MAIN scan resource: "
                    "pouInstance %r has no usable %s order"
                    % (prog_name, instance.get("name"), tag))
            (positions if tag == "pouInstancePosition" else orders).append(value)
    if not positions or not orders:
        raise ValueError(
            "cannot register program POU %r in the MAIN scan resource: the existing "
            "pouInstance entries carry no pouInstancePosition/pouInstanceExecuteOrder "
            "order" % (prog_name,))
    new_instance = ET.Element(_q("pouInstance"), {"name": prog_name, "typeName": ""})
    _data(new_instance, "pouInstancePosition", order=str(max(positions) + 1))
    _data(new_instance, "pouInstanceExecuteOrder", order=str(max(orders) + 1))
    resource.insert(list(resource).index(instances[-1]) + 1, new_instance)
    registered.add(prog_name.casefold())
    return True


def build_import(original_text, model, register_scan=True, warnings=None):
    """Build UTF-16 PLCopen XML bytes that adds objects to an existing project.

    ``warnings``: optional list that receives the non-blocking instruction
    findings of ladder POUs (R3: ``comment_too_long``, ``empty_comment``,
    ``fb_call_pin_type``) as dicts -- reported, never raised.  Error findings
    (and ``fb_call_label_undeclared``) still raise
    :class:`InstructionRefused` (``VALIDATION_FAILED``).

    ``model`` keys (all optional):
      * ``sdts``: [{"name": "stPump", "fields": [{"name": "Run", "type": "BOOL"}]}]
      * ``global_labels``: [{"list": "Global", "class": "VAR_GLOBAL",
                             "name": "iStart", "type": "BOOL", "address": "X0",
                             "initial": "..."}]
      * ``pous``: [{"name", "pou_type", "language": "st"|"ladder",
                    "local_labels": [{"name", "data_type", "class", "initial"}],
                    "st_text" | "instructions", "folder"}]
    Order inside the payload: SDTs -> global labels -> POUs.

    New **program** POUs (``pou_type="program"``) are registered in the MAIN
    scan resource by default: the payload carries the original export's
    ``<resource name="MAIN">`` cloned with the existing ``pouInstance`` entries
    plus the new program appended with the next position / execute order.
    GX Works3 commits and compiles a program without that registration, but it
    never executes.  FB / function POUs are not scanned and add no resource.
    ``register_scan=False`` opts out and builds the old payload (no resource),
    for an export without a verified MAIN scan resource.  When
    ``register_scan`` is left on and a new program is requested but the
    original export has no single verified MAIN scan resource, a
    ``ValueError`` is raised rather than silently producing an unexecuted
    program.  A program name already listed in the scan resource is not
    duplicated.
    """
    context = _project_context(original_text)
    ET.register_namespace("", _PLCOPEN)
    ET.register_namespace("html", _XHTML)
    root = ET.Element(_q("project"))
    if context["file_header"] is not None:
        root.append(context["file_header"])
    else:
        ET.SubElement(root, _q("fileHeader"), {
            "companyName": "MITSUBISHI ELECTRIC CORPORATION",
            "companyURL": "http://www.mitsubishielectric.com",
            "productName": "GX Works3", "productVersion": "1.130L",
        })
    if context["content_header"] is not None:
        root.append(context["content_header"])
    else:
        content = ET.SubElement(root, _q("contentHeader"), {"name": "GX Works3"})
        _add(content, "comment")
    types = _add(root, "types")
    data_types = _add(types, "dataTypes")
    pous_node = _add(types, "pous")
    instances = _add(root, "instances")
    configurations = _add(instances, "configurations")
    config = _add(configurations, "configuration", name="")
    seen = set()
    known = list(context["known"])
    available = list(known)

    for spec in model.get("sdts", ()):
        _new_sdt(data_types, spec, available, seen)
        known = available
    # existing global label names are reserved against new global labels
    global_names = set()
    for node in context["root"].iter():
        if node.tag.rsplit("}", 1)[-1] == "globalVars":
            for variable in node:
                if variable.tag.rsplit("}", 1)[-1] == "variable":
                    global_names.add((variable.get("name") or "").casefold())
    _new_global_labels(config, context["root"], model.get("global_labels", ()), available, global_names)
    known = available

    new_folders = {}
    new_programs = []
    for spec in model.get("pous", ()):
        _new_pou(pous_node, spec, context, seen, new_folders, known, global_names,
                 warnings=warnings)
        if str(spec.get("pou_type", "function_block")) == "program":
            new_programs.append(str(spec.get("name", "")))

    if new_programs and register_scan:
        resource = _main_scan_resource(context)
        if resource is None:
            raise ValueError(
                "cannot register new program POU(s) %s in the MAIN scan resource: "
                "the export has no verified MAIN scan resource (single <resource "
                'name="MAIN"> with <resourceExecutionType type="scan">); pass '
                "register_scan=False to add the program without a scan registration"
                % ", ".join(repr(name) for name in new_programs))
        registered = {(c.get("name") or "").casefold() for c in resource
                      if c.tag.rsplit("}", 1)[-1] == "pouInstance"}
        added = False
        for name in new_programs:
            added = _register_program_in_scan(resource, name, registered) or added
        if added:
            # the configuration schema puts the resource before globalVars
            config.insert(0, resource)

    if context["plc_name"]:
        _data(root, "projectPlcType", name=context["plc_name"])
    if new_folders:
        meta = _data(root, "projectFolders")
        for folder_name, folder_type in new_folders.items():
            attrs = {"name": folder_name, "type": folder_type}
            if folder_type == "functionBlock":
                attrs["functionBlockType"] = "subroutine"
            _add(meta, "folder", **attrs)
    return ET.tostring(root, encoding="utf-16", xml_declaration=True)


def build_pou_import(original_text, pous, register_scan=True, warnings=None):
    """Build an import payload that adds new POUs (ST or ladder FB)."""
    return build_import(original_text, {"pous": list(pous)}, register_scan=register_scan,
                        warnings=warnings)


def build_st_pou_import(original_text, pous, register_scan=True, warnings=None):
    """Backwards-compatible wrapper for adding new ST POUs."""
    return build_import(original_text, {"pous": list(pous)}, register_scan=register_scan,
                        warnings=warnings)


def build_ladder_fb_import(original_text, name, instructions, local_labels=(),
                           folder=None, warnings=None):
    """Build an import payload that adds one ladder function block."""
    spec = {"name": name, "pou_type": "function_block", "language": "ladder",
            "local_labels": list(local_labels),
            "instructions": instruction_rows(instructions, "ladder FB instructions")}
    if folder:
        spec["folder"] = folder
    return build_import(original_text, {"pous": [spec]}, warnings=warnings)


def build_pou_update_import(original_text, pou_name, instructions, local_labels=None,
                            allow_fb_call=False, warnings=None):
    """Build a scoped import payload that rewrites one existing ladder POU.

    The POU (declarations, folders, addData) is copied from the export; its
    bodyMLD is replaced and optional new local labels are appended.  Other
    objects are not in the payload, so they stay untouched.  A program keeps
    its task (no ``resource`` is exported).

    ``instructions`` must be a list of instruction strings; a bare string or a
    list of ``read_ladder`` row dicts is refused with ``INVALID_INPUT``.

    ``allow_fb_call=True`` skips the CMsoft FBCALL/FUNCALL guard: native
    FBCALL blocks written in the GX Works3 ``;*;FB BLK START`` ... ``END``
    encoding are accepted (Arienax authoring path; tested on 1.130 FX5U).

    ``local_labels``: labels this update adds.  When a list is supplied --
    including an empty one -- the FBCALL instance labels are checked against
    the complete declared set visible in the export (the POU's interface
    labels, the project's global labels and the added ``local_labels``) and an
    undeclared instance is refused (``fb_call_label_undeclared``).
    ``local_labels=None`` (the default) skips that check, for callers that do
    not know the declaration set.

    Blocking findings are raised as :class:`InstructionRefused`
    (``VALIDATION_FAILED``, blockers under ``details["findings"]``, any
    non-blocking warnings under ``details["warnings"]``).  Per R3 only
    error-severity findings and the authoring-promoted
    ``fb_call_label_undeclared`` block; other warnings
    (``comment_too_long``, ``empty_comment``, ``fb_call_pin_type``) are
    reported through ``warnings`` when the caller supplies a list and never
    block the payload.
    """
    import copy as _copy

    context = _project_context(original_text)
    original_root = context["root"]
    target = None
    for node in original_root.findall("./{%s}types/{%s}pous/{%s}pou"
                                     % (_PLCOPEN, _PLCOPEN, _PLCOPEN)):
        if node.get("name") == pou_name:
            target = node
            break
    if target is None:
        raise KeyError("POU not found: " + pou_name)
    is_program = target.get("pouType") == "program"
    kind = "program" if is_program else "function_block"
    if not is_program and target.get("pouType") != "functionBlock":
        raise ValueError("only ladder programs and function blocks can be updated")
    lines = instruction_rows(instructions, "ladder update instructions")
    if is_program and not any(line.split()[0].upper() == "END" for line in lines):
        lines.append("END")
    declared = None
    if local_labels is not None:
        declared = _declared_label_names(context, target, local_labels)
    problems = instruction_findings(lines, kind=kind, local_labels=declared,
                                    allow_fb_call=allow_fb_call)
    refuse_instruction_findings("build_pou_update_import", problems, pou=pou_name)
    if warnings is not None:
        warnings.extend(instruction_warnings(problems))

    pou = _copy.deepcopy(target)
    interface = None
    for child in pou:
        if child.tag.rsplit("}", 1)[-1] == "interface":
            interface = child
            break
    if interface is None:
        interface = ET.Element(_q("interface"))
        pou.insert(0, interface)
    names = set()
    line_no = 0
    for group in interface:
        for variable in group:
            if variable.tag.rsplit("}", 1)[-1] != "variable":
                continue
            names.add((variable.get("name") or "").casefold())
            for sub in variable.iter():
                if sub.tag.rsplit("}", 1)[-1] == "variableLineNumber":
                    try:
                        line_no = max(line_no, int(sub.get("number") or 0))
                    except ValueError:
                        pass
    groups = {}
    for child in interface:
        tag = child.tag.rsplit("}", 1)[-1]
        if tag in _SECTION_ORDER:
            groups[tag] = child
    known = list(context["known"])
    for label in (local_labels or ()):
        var_name = str(label.get("name", ""))
        if not _IDENT_RE.match(var_name):
            raise ValueError("invalid label name: %r" % (var_name,))
        for code, message in validators.label_name_problems(var_name):
            raise ValueError("label rejected: %s" % message)
        if var_name.casefold() in names:
            raise ValueError("duplicate label: " + var_name)
        names.add(var_name.casefold())
        cls = str(label.get("class", "VAR"))
        if cls not in _CLASSES:
            raise ValueError("unsupported label class: %r" % (cls,))
        if is_program and cls != "VAR":
            raise ValueError("program POU supports VAR labels only")
        section = _CLASSES[cls]
        group = groups.get(section)
        if group is None:
            group = ET.Element(_q(section))
            order = _SECTION_ORDER.index(section)
            position = next(
                (i for i, child in enumerate(interface)
                 if (_SECTION_ORDER.index(child.tag.rsplit("}", 1)[-1])
                     if child.tag.rsplit("}", 1)[-1] in _SECTION_ORDER
                     else len(_SECTION_ORDER)) > order),
                len(list(interface)),
            )
            interface.insert(position, group)
            groups[section] = group
        var = ET.Element(_q("variable"), {"name": var_name})
        _decl_xml_type(var, label.get("data_type"), known)
        if "initial" in label:
            initial = ET.Element(_q("initialValue"))
            _add(initial, "simpleValue", value=str(label["initial"]))
            var.append(initial)
        line_no += 1
        _data(var, "variableLineNumber", number=str(line_no))
        group.append(var)

    body = None
    for child in pou:
        if child.tag.rsplit("}", 1)[-1] == "body":
            body = child
            break
    if body is None:
        body = _add(pou, "body")
        _add(body, "LD")
    mld = None
    for node in body.iter():
        if node.tag.rsplit("}", 1)[-1] == "bodyMLD":
            mld = node
            break
    if mld is None:
        mld = _data(body, "bodyMLD")
    for child in list(mld):
        mld.remove(child)
    for index, content in enumerate(lines):
        _add(mld, "instruction", step=str(index), content=content)

    ET.register_namespace("", _PLCOPEN)
    ET.register_namespace("html", _XHTML)
    root = ET.Element(_q("project"))
    content_header = original_root.find("{%s}contentHeader" % _PLCOPEN)
    for header_name in ("fileHeader", "contentHeader"):
        header = original_root.find("{%s}%s" % (_PLCOPEN, header_name))
        if header is None:
            raise ValueError("missing PLCopen " + header_name)
        root.append(stable_header_copy(header, content_header))
    types = _add(root, "types")
    _add(types, "dataTypes")
    _add(types, "pous").append(pou)
    instances = _add(root, "instances")
    configurations = _add(instances, "configurations")
    _add(configurations, "configuration", name="")
    if context["plc_name"]:
        _data(root, "projectPlcType", name=context["plc_name"])
    pou_folder = None
    for node in pou.iter():
        if node.tag.rsplit("}", 1)[-1] == "pouFolder":
            pou_folder = node.get("name")
            break
    if pou_folder:
        folder_el = None
        for f in original_root.iter():
            if f.tag.rsplit("}", 1)[-1] == "folder" and f.get("name") == pou_folder:
                folder_el = f
                break
        if folder_el is not None:
            meta = _data(root, "projectFolders")
            meta.append(_copy.deepcopy(folder_el))
    return ET.tostring(root, encoding="utf-16", xml_declaration=True)
