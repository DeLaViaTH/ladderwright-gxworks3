"""Offline checks for GX Works3 PLCopen XML exports and generated ladder code.

Rules are distilled from GX Works3 1.128/1.130 behaviour documented by CMsoft and
Arienax (see research/CMsoft-Ar81pUYCO30-and-GX-Works3-AI-Automation-Study.md):

* label names may not be reserved words / device names / device look-alikes
  (``D100``, ``T1``, ``bA`` ...) or ladder instruction mnemonics (live 1.130
  U-19: labels/pins named ``sum`` / ``sel`` failed the rebuild with 0x1AA0);
* a local label may not shadow a global label; labels are unique;
* retentive labels need a latched device (or none at all);
* one ``OUT`` and one ``SET`` per BOOL across the project (duplicated coil is a
  program-check warning, not a build error);
* ST assigns a BOOL in one place per scan;
* arrays of FB instances that contain timers / edge FBs are refused;
* ladder instruction lists must be well formed; native FB/FUN call blocks
  (``;*;FB BLK START`` ... ``;*;FB BLK END`` / ``;*;FUN BLK START`` ...
  ``;*;FUN BLK END``) are pre-checked in
  ``validate_instructions`` for balanced markers, FBCALL/FUNCALL header shape,
  one call per block, pin-row shape, pin type tokens, pin names that are
  instruction mnemonics and FBCALL instance labels against the supplied
  declared label set.  The authoring/API paths (``build_import``,
  ``build_pou_update_import``, ``write_ladder``, ``edit_ladder``,
  ``add_ladder_pou`` and the caller stage of ``add_st_pou_with_caller`` via
  ``edit_ladder``) run these pre-checks before importing that ladder list and
  refuse with ``VALIDATION_FAILED``; a FBCALL/FUNCALL block already in an
  exported ladder body is reported as information (``fb_call_in_ladder``).

Every finding is a dict::

    {"severity": "error" | "warning" | "info", "code": "...",
     "object": "POU or label list name", "message": "..."}
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from .mnemonics import MELSEC_LADDER_MNEMONICS

PLCOPEN_NS = "http://www.plcopen.org/xml/tc6_0201"
MIT_NS = "http://www.mitsubishielectric.com/xml/"

# Device mnemonics (and SFC step/transition devices).  A label with one of these
# names, or a device look-alike below, is rejected by GX Works3.
DEVICE_PREFIXES = {
    "X", "Y", "M", "L", "B", "F", "V", "S", "T", "TS", "TC", "TN",
    "ST", "STS", "STC", "STN", "C", "CS", "CC", "CN", "LT", "LST", "LC",
    "D", "RD", "W", "R", "ZR", "Z", "LZ", "SM", "SD", "SB", "SW",
    "J", "U", "K", "H", "E", "P", "I", "N", "TR",
}

RESERVED_WORDS = {
    # SFC / ST / IEC keywords
    "step", "action", "transition", "retain", "constant", "time", "date", "tod", "dt",
    "true", "false", "and", "or", "not", "xor", "mod",
    "if", "then", "else", "elsif", "end_if", "case", "of", "end_case",
    "for", "to", "by", "do", "end_for", "while", "end_while", "repeat", "until",
    "end_repeat", "exit", "return", "continue",
    "var", "var_input", "var_output", "var_in_out", "var_temp", "var_global",
    "end_var", "function", "end_function", "function_block",
    "end_function_block", "program", "end_program", "type", "end_type",
    "struct", "end_struct", "array", "string",
    "bool", "int", "dint", "real", "lreal", "word", "dword", "lword",
    "lint", "uint", "udint", "ulint", "sint", "usint", "byte", "sbyte",
    "en", "eno",
    # common MELSEC instructions / control words
    "ld", "ldi", "ldp", "ldf", "out", "set", "rst", "mov", "dmov", "emov",
    "bmov", "fmov", "call", "ecall", "ret", "fend", "end", "stop", "run",
    "inv", "pls", "plf", "nop", "ei", "di", "next", "break",
    "ton", "tof", "tp", "ctu", "ctd", "ctud", "ctd",
}

SYSTEM_LABELS = {"sm400", "sm401", "sm402", "sm412"}

# Mnemonics proven as label/pin conflicts on GX Works3 1.130 / FX5U by the
# live U-19 probes (SUM and SEL; see INSTRUCTION_MNEMONICS below).  Only SUM
# and SEL are matched case-insensitively; the seeded mnemonics are matched
# for all-lower or all-upper spellings only, so common camelCase labels such
# as ``bIn`` (casefold ``bin`` == BIN) are not rejected before evidence
# exists.  See _instruction_mnemonic_conflict().
VERIFIED_INSTRUCTION_LABEL_CONFLICTS = frozenset(("sum", "sel"))

# MELSEC ladder instruction mnemonics that cannot be used as label names.
# Live U-19 evidence on GX Works3 1.130 / FX5U (2026-12-26):
#   * FB declaration output label ``sum`` + caller pin row ``sum OUT:INT``:
#     the caller rebuild failed with 0x1AA0 (errors=1, warnings=0,
#     check_warnings=0); renaming the label and pin to ``vSum`` committed
#     (probe2_20261226T162352: fb_orig_inside_control vs fb_rename_sum_inside).
#   * caller label ``sel`` in a FUNCALL block (``OUT sel`` / ``sel IN:BOOL``):
#     the same 0x1AA0 rebuild failure; renaming to ``vSel`` committed
#     (20261226T161208 fun_bool_pin vs probe2 fsel_rename_sel_wired).
# The seed (984 names) is the refs-derived reference set (955 names: keys of
# the reference gx3_instruction_table.py plus the gxworks-agent common/fx5u
# instruction JSON) plus 29 carried-over extras from the earlier hand-curated
# list so the guard never loosens; see gxw3ctl/mnemonics.py for the sources
# and the regeneration command.  Only SUM/SEL have been probed on 1.130 so
# far (matched case-insensitively); every other seeded entry matches
# all-lower/all-upper spellings only, see _instruction_mnemonic_conflict().
INSTRUCTION_MNEMONICS = MELSEC_LADDER_MNEMONICS

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_DEVICE_LIKE_RE = re.compile(r"^([A-Za-z]{1,3})([0-9A-Fa-f]+)$")
_DEVICE_TOKEN_RE = re.compile(r"^(?:[A-Za-z]{1,2}[0-9A-Fa-f]+|[A-Za-z]{1,3}[0-9A-Fa-f]+)$")
_ASSIGN_RE = re.compile(r"(?<![A-Za-z0-9_.])([A-Za-z_][A-Za-z0-9_]*)\s*:=")

_STANDARD_COIL_FBS = {"TON", "TOF", "TP", "TONR", "R_TRIG", "F_TRIG",
                      "CTU", "CTD", "CTUD", "CTU_DINT", "CTD_DINT"}

# One OUT per BOOL; one SET per BOOL.  RST may repeat.
_COIL_MNEMONICS = {"OUT", "SET"}

# Rule registry (U-08): code -> metadata.  ``severity`` is the default used when
# a rule fires; rules whose GX-version behaviour is not yet verified on 1.130
# stay ``warning`` until the matching experiment passes (E2/E4).
RULES = {
    "invalid_name": {"severity": "error", "stage": "validate", "title": "label is not a valid identifier",
                     "fix": "use [A-Za-z_][A-Za-z0-9_]*", "source": "local GX Works3", "state": "verified"},
    "reserved_word": {"severity": "error", "stage": "validate",
                      "title": "reserved word, device mnemonic or ladder instruction mnemonic",
                      "fix": "rename the label",
                      "source": "local GX Works3; U-19 live 1.130/FX5U (2026-12-26): labels/pins named SUM "
                                "or SEL failed the caller rebuild with 0x1AA0 (errors=1) and renamed labels "
                                "committed; other instruction mnemonics seeded from MELSEC instruction tables "
                                "and matched for all-lower/all-upper spellings only (camelCase like bIn stays "
                                "allowed until probed)",
                      "state": "verified (reserved words; SUM/SEL live); seed (other instruction mnemonics)"},
    "device_like_name": {"severity": "error", "stage": "validate", "title": "label looks like a device",
                         "fix": "rename the label", "source": "local GX Works3", "state": "verified"},
    "duplicate_label": {"severity": "error", "stage": "validate", "title": "duplicate label",
                        "fix": "remove the duplicate declaration", "source": "local GX Works3", "state": "verified"},
    "label_shadows_global": {"severity": "error", "stage": "validate", "title": "local label shadows a global",
                             "fix": "rename the local or global label", "source": "local GX Works3", "state": "verified"},
    "retain_not_latched": {"severity": "error", "stage": "validate", "title": "retentive label on non-latched device",
                            "fix": "assign L/ZR/R/LZ or remove retain", "source": "author-reported 0x1102103F", "state": "seed"},
    "retain_device_check": {"severity": "warning", "stage": "validate", "title": "retentive label on D/W",
                             "fix": "confirm the CPU latches that range", "source": "author-reported", "state": "seed"},
    "fb_array_timer": {"severity": "error", "stage": "validate", "title": "FB array contains a timer/edge FB",
                       "fix": "declare one instance per object", "source": "author-reported 0x11021044", "state": "seed"},
    "duplicate_coil": {"severity": "warning", "stage": "validate", "title": "duplicated coil",
                       "fix": "use one OUT/SET per BOOL", "source": "local check warning 0x22012001", "state": "verified"},
    "duplicate_bool_assignment": {"severity": "warning", "stage": "validate", "title": "BOOL assigned more than once in ST",
                                   "fix": "write it once per scan", "source": "local check warning", "state": "verified"},
    "empty_body_mld": {"severity": "warning", "stage": "validate", "title": "ladder POU has an empty bodyMLD",
                        "fix": "build the POU before exporting over a program that has code",
                        "source": "local GX Works3", "state": "verified"},
    "fb_call_in_ladder": {"severity": "warning", "stage": "validate", "title": "FBCALL/FUNCALL in a ladder body",
                           "fix": "staged path: import the FB/function declaration first, then the caller ladder "
                                  "(edit_ladder(..., allow_fb_call=True)); same-import FBCALL or FUNCALL fails "
                                  "0x1903/6403/importErrors=136",
                           "source": "local 1.130 E2 (FBCALL): same-import 0x1903 + 6403 + importErrors=136; "
                                     "staged declaration->caller 0 errors, cold reopen equal, Simulator3 X0->M0; "
                                     "E2b (FUNCALL): same-import FUN declaration+caller 0x1903 + 6403 + "
                                     "importErrors=136; staged declaration->caller 0 errors, cold reopen equal, "
                                     "Simulator3 D0=7 (F_Add(3,4))",
                           "state": "verified (E2/E2b)"},
    "comment_row_placement": {"severity": "error", "stage": "validate", "title": "comment row inside a rung",
                               "fix": "place the ';' comment immediately before the LD/LDI that starts a rung",
                               "source": "local 1.130: import errors=136", "state": "verified"},
    "comment_too_long": {"severity": "warning", "stage": "validate", "title": "comment row is very long",
                          "fix": "shorten the comment", "source": "unverified limit", "state": "unverified"},
    "empty_comment": {"severity": "warning", "stage": "validate", "title": "empty comment row",
                       "fix": "remove or fill the comment", "source": "local GX Works3", "state": "verified"},
    "device_not_commentable": {"severity": "error", "stage": "validate", "title": "device cannot carry a comment",
                                "fix": "remove Z/index devices from the comment list",
                                "source": "local 1.130: Z0 rejected 0x8200", "state": "verified"},
    "duplicate_device_comment": {"severity": "warning", "stage": "validate", "title": "duplicated device comment entry",
                                  "fix": "keep one entry per device", "source": "local GX Works3", "state": "verified"},
    "orphan_program": {"severity": "warning", "stage": "validate", "title": "program is not in any task resource",
                        "fix": "register the program in the task (pouInstance)", "source": "local GX Works3", "state": "verified"},
    "operand_range": {"severity": "warning", "stage": "validate", "title": "device operand is outside the conservative FX5U range",
                       "fix": "check the device number against the FX5U device map", "source": "conservative", "state": "unverified"},
    "st_block_balance": {"severity": "warning", "stage": "validate", "title": "ST block keywords are unbalanced",
                          "fix": "close IF/CASE/FOR/WHILE/REPEAT blocks", "source": "heuristic", "state": "unverified"},
    "missing_body": {"severity": "error", "stage": "post_import", "title": "POU has no body",
                      "fix": "include a non-empty body in the import payload", "source": "local",
                      "state": "verified"},
    "reference_impact": {"severity": "warning", "stage": "post_import", "title": "FB interface changed; callers may need updates",
                          "fix": "check callers and pin wiring", "source": "derived", "state": "unverified"},
    "fb_call_in_ladder_list": {"severity": "error", "stage": "validate", "title": "FBCALL/FUNCALL in an imported ladder list",
                                "fix": "same-import FBCALL/FUNCALL with its FB/function declaration fails "
                                       "(E2/E2b); import the declaration first, then the caller with "
                                       "allow_fb_call=True, or use an ST caller",
                                "source": "local 1.130 E2 (FBCALL): same-import 0x1903 + 6403 + importErrors=136; "
                                          "staged caller import errors=0, Simulator3 X0->M0; "
                                          "E2b (FUNCALL): same-import FUN declaration+caller 0x1903 + 6403 + "
                                          "importErrors=136; staged declaration->caller import errors=0, "
                                          "Simulator3 D0=7 (F_Add(3,4))",
                                "state": "verified (E2/E2b)"},
    # --- native FB/FUN call-block pre-checks (instruction list; Part 2) ------
    "fb_block_marker_mismatch": {"severity": "error", "stage": "validate",
                                  "title": "native FB/FUN block markers are unbalanced or missing",
                                  "fix": "wrap each native call in ';*;FB BLK START' ... ';*;FB BLK END' "
                                         "(FBCALL) or ';*;FUN BLK START' ... ';*;FUN BLK END' (FUNCALL); "
                                         "close every block before the next one",
                                  "source": "GX-exported bodyMLD shape (E2/E2b payloads: ';*;FB BLK START' / "
                                            "';*;FUN BLK START' rows); syntax pre-check, not fault-injected on 1.130",
                                  "state": "seed"},
    "fb_call_header": {"severity": "error", "stage": "validate",
                        "title": "FBCALL/FUNCALL header is malformed or does not match its block",
                        "fix": "FBCALL: 'FBCALL <FB name> (<instance label>)' inside an FB block; "
                               "FUNCALL: 'FUNCALL <function name>' inside a FUN block; one call per block",
                        "source": "E2/E2b native block shapes ('FBCALL FB_E2 (FB_E2_1)', 'FUNCALL F_Add'); "
                                  "syntax pre-check, not fault-injected on 1.130",
                        "state": "seed"},
    "fb_call_pin_row": {"severity": "error", "stage": "validate",
                         "title": "FB/FUN pin row is malformed",
                         "fix": "write each pin row as '<name> IN:<TYPE>' or '<name> OUT:<TYPE>' "
                                "(e.g. 'EN IN:BOOL', 'ENO OUT:BOOL', 'inA IN:INT')",
                         "source": "E2/E2b pin rows (EN IN:BOOL, iVal IN:BOOL, ENO OUT:BOOL, inA IN:INT); "
                                   "syntax pre-check, not fault-injected on 1.130",
                         "state": "seed"},
    "fb_call_pin_type": {"severity": "warning", "stage": "validate",
                          "title": "FB/FUN pin type token is outside the conservative type list",
                          "fix": "check the pin type against the FB/function declaration "
                                 "(BOOL/INT/DINT/REAL/WORD/DWORD/...)",
                          "source": "conservative type list (BOOL/INT/DINT/REAL/WORD/DWORD/...); "
                                    "not verified for every GX pin type",
                          "state": "unverified"},
    "fb_call_pin_mnemonic": {"severity": "error", "stage": "validate",
                              "title": "FB/FUN pin name is a ladder instruction mnemonic",
                              "fix": "rename the FB/function pin label (e.g. sum -> vSum, sel -> vSel); "
                                     "the same label check rejects such declaration names",
                              "source": "U-19 live 1.130/FX5U (2026-12-26): pin row 'sum OUT:INT' and label "
                                        "'sel' in an FBCALL/FUNCALL block failed the rebuild with 0x1AA0 "
                                        "(errors=1, warnings=0, check_warnings=0); renamed vSum/vSel committed "
                                        "(SUM/SEL confirmed); other instruction mnemonics seeded and matched "
                                        "for all-lower/all-upper spellings only",
                              "state": "verified (SUM/SEL live); seed (other mnemonics)"},
    "fb_call_label_undeclared": {"severity": "warning", "stage": "validate",
                                  "title": "FBCALL instance label is not in the supplied local labels",
                                  "fix": "declare the FB instance label in the caller POU interface or in "
                                         "the local_labels the call adds; the API paths (write_ladder, "
                                         "edit_ladder) pass the complete declared set to "
                                         "validate_instructions(local_labels=...) automatically",
                                  "source": "checked only when validate_instructions(local_labels=...) is "
                                            "supplied: the FBCALL instance label is compared with that "
                                            "declared set (the FB/function type name is not checked). "
                                            "The authoring/API paths supply it: write_ladder passes the "
                                            "POU interface + project globals (authoring."
                                            "declared_label_names), edit_ladder/build_pou_update_import "
                                            "pass the POU interface + project globals + the local_labels "
                                            "the call adds (F5), build_import passes the new POU's own "
                                            "local labels (an empty list becomes None: check skipped); "
                                            "local_labels=None skips the check",
                                  "state": "seed"},
}
_EVIDENCE_TO_FIX = {
    0x6403: "ImportCanceled: check FBCALL/comment rows/FB instance in the ladder list",
    0x6405: "missing fileHeader/contentHeader: use the exported template",
    0x8200: "device comment rejected: remove Z/index devices",
    0x1903: "import failed: validate the payload (E1: no-PRM fresh project imported a good payload; "
            "E4a: bad comment placement returned 0x1903; E2: same-import FBCALL+FB declaration returned 0x1903 with 6403/importErrors=136)",
    0xA00E: "PRM belongs to another CPU: match the CPU before importing",
    0x1102103F: "retentive device not latched: use L/ZR/R/LZ or remove retain",
    0x11021044: "FB array with timer/edge FB: one instance per object",
    0x22012001: "duplicated coil: one OUT per BOOL",
    0x2201201C: "duplicated coil (check)",
    0x1AA4: "BuildProject failed: prefer RebuildProject(2,1)",
    0x1AA6: "RebuildProject type 1 on an unconverted project: use type 2",
    0x1AA0: "RebuildProject returned 0x1AA0 with errors>0: program conversion failed; read the rebuild "
            "errors/warnings and rename labels/pins that match a ladder instruction mnemonic "
            "(SUM/SEL confirmed live on 1.130; validators label check)",
    0x5202: "project not converted: rebuild before exporting PLC format",
}


def rule_info(code):
    return RULES.get(code, {})


def error_suggestions(codes):
    """Map native GX codes to fix hints (>=5 entries in the catalog)."""
    out = []
    for code in codes or ():
        try:
            numeric = int(code, 0) if isinstance(code, str) else int(code)
        except (TypeError, ValueError):
            numeric = None
        fix = _EVIDENCE_TO_FIX.get(numeric)
        out.append({"gx_code": ("0x%08X" % numeric) if numeric is not None else str(code),
                    "fix": fix or "inspect the GX Works3 error output; see the error catalog"})
    return out


def build_and_read_errors(build_fn, max_rounds=2, on_round=None):
    """Call ``build_fn()`` up to ``max_rounds`` (hard cap 3), collect hints.

    No automatic fix is applied: the caller may inspect the hints and change
    the payload between rounds via ``on_round(round_no, result, suggestions)``.
    A build that reports ``outcome == "outcome_unknown"`` stops immediately
    (never auto-retry after an unknown outcome).
    """
    hard_cap = 3
    rounds = 0
    suggestions = []
    result = {}
    while rounds < max(1, min(int(max_rounds), hard_cap)):
        rounds += 1
        result = build_fn() or {}
        if int(result.get("errors") or 0) == 0:
            return {"ok": True, "rounds": rounds, "suggestions": suggestions,
                    "result": result}
        codes = list(result.get("codes") or [])
        if result.get("rc") and not codes:
            codes = [result.get("rc")]
        suggestions = error_suggestions(codes)
        if result.get("outcome") == "outcome_unknown":
            break
        if on_round is not None:
            on_round(rounds, result, suggestions)
    return {"ok": False, "rounds": rounds, "suggestions": suggestions, "result": result}


def reference_impact(before_text, after_text):
    """Find callers of FBs whose interface changed between two exports."""
    before = _pou_interface_map(before_text)
    after = _pou_interface_map(after_text)
    findings = []
    for name in sorted(set(before) & set(after)):
        if before[name]["pou_type"] != "functionBlock":
            continue
        if before[name]["interface"] != after[name]["interface"]:
            callers = [p for p, info in after.items()
                       if info["pou_type"] != "functionBlock" and name.casefold() in info["tokens"]]
            findings.append({"severity": "warning", "code": "reference_impact", "object": name,
                             "message": "FB %r interface changed; callers: %s"
                                        % (name, ", ".join(sorted(callers)) or "(none found)"),
                             "fix": "check the callers and pin wiring",
                             "source": "derived", "help": "FB interface edit"})
    return findings


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def read_xml_text(path):
    with open(path, "rb") as handle:
        raw = handle.read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16").lstrip("\ufeff")
    return raw.decode("utf-8-sig")


def label_name_problems(name):
    """Return [(code, message)] for a label / POU / label-list name."""
    problems = []
    if not isinstance(name, str) or not _IDENT_RE.match(name or ""):
        return [("invalid_name", "label is not a valid identifier")]
    if _instruction_mnemonic_conflict(name):
        return [("reserved_word",
                 "'%s' is a MELSEC ladder instruction mnemonic and cannot be used as a label name; "
                 "rename it" % name)]
    low = name.casefold()
    if low in RESERVED_WORDS or low in SYSTEM_LABELS:
        return [("reserved_word", "'%s' is a reserved word or system device" % name)]
    if name.upper() in DEVICE_PREFIXES:
        return [("reserved_word", "'%s' is a device mnemonic" % name)]
    match = _DEVICE_LIKE_RE.match(name)
    if match and match.group(1).upper() in DEVICE_PREFIXES:
        return [("device_like_name",
                 "'%s' looks like a device (%s%s)" % (name, match.group(1).upper(), match.group(2).upper()))]
    return problems


def _instruction_mnemonic_conflict(name):
    """True when ``name`` collides with a ladder instruction mnemonic.

    SUM/SEL are live-verified conflicts (case-insensitive, e.g. label ``sum``
    vs mnemonic SUM).  The seeded mnemonics are only rejected for all-lower or
    all-upper spellings: camelCase labels like ``bIn`` (BIN) are common and
    their conflict is not evidenced yet.
    """
    low = name.casefold()
    if low not in INSTRUCTION_MNEMONICS:
        return False
    if low in VERIFIED_INSTRUCTION_LABEL_CONFLICTS:
        return True
    return name.islower() or name.isupper()


def _find(node, local_name):
    for child in node:
        if _local(child.tag) == local_name:
            return child
    return None


def _findall(node, local_name):
    return [child for child in node if _local(child.tag) == local_name]


def _interface_groups(pou):
    interface = _find(pou, "interface")
    if interface is None:
        return {}
    groups = {}
    for group in interface:
        tag = _local(group.tag)
        if tag in ("localVars", "inputVars", "outputVars", "inOutVars", "tempVars"):
            groups[tag] = group
    return groups


def _type_kind(variable):
    """Return ('BOOL' | 'INT' | ... | 'derived:Name' | 'array:base:...' | None)."""
    typ = _find(variable, "type")
    if typ is None or len(typ) == 0:
        return None
    first = typ[0]
    tag = _local(first.tag)
    if tag == "derived":
        return "derived:" + (first.get("name") or "")
    if tag == "array":
        base = _find(first, "baseType")
        if base is None or len(base) == 0:
            return "array:"
        inner = _local(base[0].tag)
        if inner == "derived":
            return "array:derived:" + (base[0].get("name") or "")
        return "array:" + inner.upper()
    if tag == "string":
        return "STRING"
    return tag.upper()


def _is_bool(variable):
    return _type_kind(variable) == "BOOL"


def _pou_language(pou):
    body = _find(pou, "body")
    if body is None:
        return None
    for child in body:
        tag = _local(child.tag)
        if tag == "ST":
            return "ST"
        if tag == "LD":
            return "LD"
        if tag == "SFC":
            return "SFC"
    # ladder export has <LD /> plus addData/bodyMLD siblings
    if any(_local(d.get("name", "")) == "bodyMLD" for d in _all_data(body)):
        return "LD"
    return None


def _all_data(node):
    """Yield every <data> element that names a Mitsubishi addData extension."""
    found = []
    for child in node:
        tag = _local(child.tag)
        if tag == "data" and (child.get("name") or "").startswith(MIT_NS):
            found.append(child)
        found.extend(_all_data(child))
    return found


def ladder_instructions(pou):
    """Return the bodyMLD instruction list of a POU (empty list if none)."""
    result = []
    for data in _all_data(pou):
        if (data.get("name") or "") == MIT_NS + "bodyMLD":
            mld = _find(data, "bodyMLD")
            if mld is not None:
                for instruction in _findall(mld, "instruction"):
                    result.append(instruction.get("content") or "")
    return result


def st_code(pou):
    body = _find(pou, "body")
    if body is None:
        return None
    st = _find(body, "ST")
    if st is None:
        return None
    html = _find(st, "html")
    if html is None:
        return st.text or ""
    return html.text or ""


_FB_BLOCK_MARKER_RE = re.compile(r"^;\*;\s*(FB|FUN)\s+BLK\s+(START|END)\s*$", re.I)
_FB_PIN_RE = re.compile(r"^(IN|OUT):([A-Za-z_][A-Za-z0-9_]*)$")
_FB_PIN_TYPES = frozenset({
    "BOOL", "INT", "DINT", "UINT", "UDINT", "REAL", "LREAL", "WORD", "DWORD",
    "LWORD", "SINT", "USINT", "LINT", "ULINT", "STRING", "TIME", "BYTE", "SBYTE",
})
_LADDER_MNEMONICS = frozenset(mnemonic.upper() for mnemonic in INSTRUCTION_MNEMONICS)


def _parse_call_header(content, mnemonic):
    """Return ``(name, instance_or_None, problem_or_None)`` for a call row."""
    parts = content.split()
    if mnemonic == "FBCALL":
        if len(parts) == 3 and parts[2].startswith("(") and parts[2].endswith(")"):
            fb_name, instance = parts[1], parts[2][1:-1]
            if _IDENT_RE.match(fb_name) and _IDENT_RE.match(instance):
                return fb_name, instance, None
        return None, None, "FBCALL header must be 'FBCALL <FB name> (<instance label>)'"
    if len(parts) == 2 and _IDENT_RE.match(parts[1]):
        return parts[1], None, None
    return None, None, "FUNCALL header must be 'FUNCALL <function name>'"


def _looks_like_pin_row(content):
    """True when a row right after a call header is meant as a pin row."""
    parts = content.split()
    if len(parts) < 2:
        return False
    if any(":" in part for part in parts[1:]):
        return True
    if parts[1].upper() in ("IN", "OUT", "INOUT"):
        return True
    if parts[0].upper() in _LADDER_MNEMONICS:
        return False
    return len(parts) in (2, 3) and all(_IDENT_RE.match(part) for part in parts)


def _check_pin_row(content, index, findings):
    """Validate one pin row after an FBCALL/FUNCALL header."""
    parts = content.split()
    if len(parts) != 2:
        findings.append({"severity": "error", "code": "fb_call_pin_row", "object": "",
                         "message": "instruction %d: pin row %r must be '<name> IN:<TYPE>' or "
                                    "'<name> OUT:<TYPE>'" % (index, content[:60])})
        return
    name, direction = parts
    if not _IDENT_RE.match(name):
        findings.append({"severity": "error", "code": "fb_call_pin_row", "object": "",
                         "message": "instruction %d: pin name %r is not an identifier" % (index, name)})
        return
    match = _FB_PIN_RE.match(direction.upper())
    if not match:
        findings.append({"severity": "error", "code": "fb_call_pin_row", "object": name,
                         "message": "instruction %d: pin row %r must be '<name> IN:<TYPE>' or "
                                    "'<name> OUT:<TYPE>'" % (index, content[:60])})
        return
    pin_type = match.group(2)
    if pin_type not in _FB_PIN_TYPES:
        findings.append({"severity": "warning", "code": "fb_call_pin_type", "object": name,
                         "message": "instruction %d: pin %r has type %r outside the conservative type "
                                    "list (%s)" % (index, name, pin_type,
                                                   "/".join(sorted(_FB_PIN_TYPES)))})
    if _instruction_mnemonic_conflict(name):
        findings.append({"severity": "error", "code": "fb_call_pin_mnemonic", "object": name,
                         "message": "instruction %d: pin %r is a MELSEC ladder instruction mnemonic; "
                                    "GX 1.130 failed the rebuild with 0x1AA0 on such a pin/label "
                                    "(SUM/SEL confirmed) — rename the pin label" % (index, name)})


def validate_instructions(instructions, kind="function_block", local_labels=None):
    """Problems with a ladder instruction list meant for an import.

    ``kind`` is ``function_block``/``function`` (no END) or ``program`` (END).

    Native FB/FUN call blocks (``;*;FB BLK START`` ... ``;*;FB BLK END`` with
    an ``FBCALL <FB name> (<instance label>)`` header; ``;*;FUN BLK START``
    ... ``;*;FUN BLK END`` with ``FUNCALL <function name>``) are pre-checked
    for balanced markers, header shape, one call per block, pin-row shape
    (``<name> IN:<TYPE>`` / ``<name> OUT:<TYPE>``), pin type tokens and pin
    names that are ladder instruction mnemonics (live 1.130: ``sum``/``sel``
    failed the rebuild with 0x1AA0).  A call with no block markers is left to
    ``fb_call_in_ladder_list`` (the E2/E2b rule).

    ``local_labels``: optional iterable of declared label names (strings or
    dicts with ``name``) visible to this POU -- the POU interface labels,
    project globals and any labels the call adds.  When given, the FBCALL
    instance label is checked against exactly this set
    (``fb_call_label_undeclared``); this function does not read the project,
    so it does not check the FB/function *type* name or any other dotted
    label.  The authoring/API paths supply the set (``authoring.
    declared_label_names`` for ``write_ladder``; ``build_pou_update_import``
    / ``edit_ladder`` add the POU interface, project globals and the call's
    ``local_labels``); callers without it leave ``local_labels`` as ``None``.
    """
    findings = []
    if not isinstance(instructions, (list, tuple)) or not instructions:
        row = {"severity": "error", "code": "empty_instructions",
               "object": "", "message": "instruction list is empty"}
        return [dict(row, fix="provide at least one instruction", source="local",
                     help="empty instruction list", evidence_state="verified")]
    termination = _COIL_MNEMONICS | {"PLF", "PLS", "MOV", "DMOV", "EMOV", "BMOV",
                                     "FMOV", "CALL", "ECALL", "RET", "INC", "DEC",
                                     "ADD", "SUB", "MUL", "DIV", "TON", "TOF", "TP",
                                     "CTU", "CTD", "FROM", "TO", "SP", "SV", "PLSY",
                                     "PWM", "DDRVI", "DDRVA"}
    declared = None
    if local_labels is not None:
        declared = set()
        for label in local_labels:
            name = label.get("name") if isinstance(label, dict) else label
            if name:
                declared.add(str(name).casefold())
    stripped = [str(x).strip() for x in instructions]
    block = None          # {"kind": "FB"|"FUN", "start": index, "calls": [(index, mnemonic)]}
    pin_open = False      # pin rows may follow an FBCALL/FUNCALL header
    for index, raw in enumerate(instructions):
        content = str(raw).strip()
        if not content:
            findings.append({"severity": "error", "code": "empty_instruction",
                             "object": "", "message": "instruction %d is empty" % index})
            continue
        if "\n" in content and not content.startswith(";"):
            findings.append({"severity": "error", "code": "instruction_newline",
                             "object": "", "message":
                             "instruction %d contains a newline: %r" % (index, content[:60])})
            continue
        if content.startswith(";*;"):
            # GX Works3 FB/FUN call block markers are exported inside bodyMLD
            # and are not user comment rows.
            marker = _FB_BLOCK_MARKER_RE.match(content)
            if marker:
                block_kind, edge = marker.group(1).upper(), marker.group(2).upper()
                if edge == "START":
                    if block is not None:
                        findings.append({"severity": "error", "code": "fb_block_marker_mismatch",
                                         "object": "", "message":
                                         "instruction %d: %s BLK START while the %s BLK block opened at "
                                         "instruction %d is still open"
                                         % (index, block_kind, block["kind"], block["start"])})
                    else:
                        block = {"kind": block_kind, "start": index, "calls": []}
                elif block is None:
                    findings.append({"severity": "error", "code": "fb_block_marker_mismatch",
                                     "object": "", "message":
                                     "instruction %d: %s BLK END has no matching %s BLK START"
                                     % (index, block_kind, block_kind)})
                elif block["kind"] != block_kind:
                    findings.append({"severity": "error", "code": "fb_block_marker_mismatch",
                                     "object": "", "message":
                                     "instruction %d: %s BLK END closes the %s BLK block opened at "
                                     "instruction %d"
                                     % (index, block_kind, block["kind"], block["start"])})
                    block = None
                else:
                    if not block["calls"]:
                        findings.append({"severity": "error", "code": "fb_call_header",
                                         "object": "", "message":
                                         "%s BLK block (instructions %d-%d) has no %s call"
                                         % (block_kind, block["start"], index,
                                            "FBCALL" if block_kind == "FB" else "FUNCALL")})
                    block = None
                pin_open = False
            continue
        if content.startswith(";"):
            if not content.lstrip(";").strip():
                findings.append({"severity": "warning", "code": "empty_comment",
                                 "object": "", "message":
                                 "comment row at instruction %d is empty" % index})
            if len(content) > 180:
                findings.append({"severity": "warning", "code": "comment_too_long",
                                 "object": "", "message":
                                 "comment row at instruction %d is %d characters"
                                 % (index, len(content))})
            later = next((x for x in stripped[index + 1:]
                          if x and not x.startswith(";")), None)
            earlier = next((x for x in reversed(stripped[:index])
                            if x and not x.startswith(";")), None)
            next_start = later is not None and later.split()[0].upper() in (
                "LD", "LDI", "LDP", "LDF")
            prev_closed = earlier is None or earlier.split()[0].upper() in termination
            if not (next_start and prev_closed):
                findings.append({"severity": "error", "code": "comment_row_placement",
                                 "object": "", "message":
                                 "comment row at instruction %d is not at a rung boundary; "
                                 "place it immediately before the LD/LDI that starts a rung"
                                 % index})
            continue
        mnemonic = content.split()[0].upper()
        if mnemonic in ("FBCALL", "FUNCALL"):
            if block is not None:
                pin_open = True
                expected = "FBCALL" if block["kind"] == "FB" else "FUNCALL"
                if mnemonic != expected:
                    findings.append({"severity": "error", "code": "fb_call_header",
                                     "object": "", "message":
                                     "instruction %d: %s inside a %s BLK block; expected %s"
                                     % (index, mnemonic, block["kind"], expected)})
                block["calls"].append((index, mnemonic))
                if len(block["calls"]) > 1:
                    findings.append({"severity": "error", "code": "fb_call_header",
                                     "object": "", "message":
                                     "instruction %d: %s BLK block has more than one call (first at "
                                     "instruction %d)"
                                     % (index, block["kind"], block["calls"][0][0])})
                _name, instance, problem = _parse_call_header(content, mnemonic)
                if problem:
                    findings.append({"severity": "error", "code": "fb_call_header",
                                     "object": "", "message": "instruction %d: %s" % (index, problem)})
                elif declared is not None and mnemonic == "FBCALL" and instance \
                        and instance.casefold() not in declared:
                    findings.append({"severity": "warning", "code": "fb_call_label_undeclared",
                                     "object": instance, "message":
                                     "instruction %d: FBCALL instance %r is not in the supplied local "
                                     "labels; declare it before the caller import" % (index, instance)})
            findings.append({"severity": "error", "code": "fb_call_in_ladder_list",
                             "object": "", "message":
                             "instruction %d uses %s: a same-import ladder list with an FB/function call "
                             "and its declaration fails (E2 on 1.130: 0x1903, ImportCanceled 6403, "
                             "importErrors=136); import the declaration first, then the caller with "
                             "allow_fb_call=True, or use an ST caller"
                             % (index, mnemonic)})
            continue
        if block is not None and pin_open:
            if _looks_like_pin_row(content):
                _check_pin_row(content, index, findings)
                continue
            if mnemonic in _LADDER_MNEMONICS:
                pin_open = False
    if block is not None:
        findings.append({"severity": "error", "code": "fb_block_marker_mismatch",
                         "object": "", "message":
                         "%s BLK block opened at instruction %d is never closed with %s BLK END"
                         % (block["kind"], block["start"], block["kind"])})
    words = [str(x).strip() for x in instructions if str(x).strip() and not str(x).strip().startswith(";")]
    last = words[-1].split()[0].upper() if words else ""
    if kind == "program":
        if last != "END" and "END" not in [w.split()[0].upper() for w in words]:
            findings.append({"severity": "error", "code": "missing_end",
                             "object": "", "message": "a ladder program must end with END"})
    else:
        for index, word in enumerate(words):
            mnemonic = word.split()[0].upper()
            if mnemonic in ("END", "FEND"):
                findings.append({"severity": "error", "code": "unexpected_end",
                                 "object": "", "message":
                                 "%s is not allowed in an FB/function body (instruction %d)"
                                 % (mnemonic, index)})
    for row in findings:
        rule = RULES.get(row["code"], {})
        row.setdefault("fix", rule.get("fix", ""))
        row.setdefault("source", rule.get("source", ""))
        row.setdefault("help", rule.get("title", row["code"]))
        row.setdefault("evidence_state", rule.get("state", "unverified"))
    return findings


def _strip_st_comments(code):
    code = re.sub(r"\(\*.*?\*\)", " ", code, flags=re.S)
    code = re.sub(r"//[^\n]*", " ", code)
    return code


def _pou_interface_map(text):
    """{POU name: {pou_type, interface, tokens}} for reference-impact checks."""
    root = text if not isinstance(text, str) else ET.fromstring(text.lstrip("\ufeff"))
    result = {}
    for pou in root.iter():
        if _local(pou.tag) != "pou":
            continue
        name = pou.get("name") or ""
        interface = {}
        for group in _interface_groups(pou).values():
            for variable in _findall(group, "variable"):
                interface[variable.get("name") or ""] = _type_kind(variable)
        tokens = set()
        for sub in pou.iter():
            if _local(sub.tag) in ("xml", "html"):
                for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*",
                                       sub.text or ""):
                    tokens.add(word.casefold())
            for attr in ("content", "name"):
                value = sub.get(attr)
                if value:
                    for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", value):
                        tokens.add(word.casefold())
        result[name] = {"pou_type": pou.get("pouType") or "",
                        "interface": dict(sorted(interface.items())),
                        "tokens": tokens}
    return result


def missing_or_empty_bodies(text):
    """Post-import check: POU names with no ST text and no ladder instructions."""
    root = text if not isinstance(text, str) else ET.fromstring(text.lstrip("\ufeff"))
    missing = []
    for pou in root.iter():
        if _local(pou.tag) != "pou":
            continue
        st = st_code(pou)
        ladder = ladder_instructions(pou)
        if (st is None or not (st or "").strip()) and not ladder:
            missing.append(pou.get("name") or "")
    return missing


def validate_export(text, cpu="FX5U"):
    """Validate a GX Works3 PLCopen XML export (or any project XML).

    Returns ``{"ok": bool, "findings": [...], "errors": int, "warnings": int}``.
    ``ok`` is False when at least one finding has severity ``error``.
    """
    if isinstance(text, str):
        text = text.lstrip("\ufeff")
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            return {"ok": False, "findings": [{
                "severity": "error", "code": "xml_parse", "object": "",
                "message": str(exc)}], "errors": 1, "warnings": 0}
    else:
        root = text
    findings = []

    def add(severity, code, obj, message, **extra):
        rule = RULES.get(code, {})
        row = {"severity": severity, "code": code, "object": obj, "message": message,
               "fix": extra.get("fix", rule.get("fix", "")),
               "source": extra.get("source", rule.get("source", "")),
               "help": extra.get("help", rule.get("title", code)),
               "evidence_state": rule.get("state", "unverified")}
        row.update({k: v for k, v in extra.items()
                    if k not in ("fix", "source", "help")})
        findings.append(row)

    # --- project object names ------------------------------------------------
    for data_type in root.iter():
        if _local(data_type.tag) != "dataType":
            continue
        name = data_type.get("name") or ""
        for code, message in label_name_problems(name):
            add("error", code, name, "SDT name: " + message)

    pous = []
    for node in root.iter():
        if _local(node.tag) == "pou":
            pous.append(node)
    for pou in pous:
        name = pou.get("name") or ""
        for code, message in label_name_problems(name):
            add("error", code, name, "POU name: " + message)

    # --- global labels ---------------------------------------------------------
    global_lists = {}
    global_names = {}
    for node in root.iter():
        if _local(node.tag) != "globalVars":
            continue
        list_name = node.get("name") or "Global"
        global_lists.setdefault(list_name, []).append(node)
        for code, message in label_name_problems(list_name):
            add("error", code, list_name, "label list name: " + message)
        retain = (node.get("retain") or "").casefold() == "true"
        for variable in _findall(node, "variable"):
            vname = variable.get("name") or ""
            for code, message in label_name_problems(vname):
                add("error", code, vname, "global label: " + message)
            key = vname.casefold()
            if key in global_names:
                add("error", "duplicate_label", vname,
                    "global label %r declared more than once (also in %s)"
                    % (vname, global_names[key]))
            else:
                global_names[key] = list_name
            if retain:
                address = (variable.get("address") or "").strip()
                if address:
                    base = re.match(r"^([A-Za-z]+)", address)
                    prefix = base.group(1).upper() if base else ""
                    if prefix in ("L", "ZR", "R", "LZ"):
                        pass
                    elif prefix in ("D", "W"):
                        add("warning", "retain_device_check", vname,
                            "retentive label %r is assigned %s: fine only if the CPU parameters "
                            "latch that range" % (vname, address))
                    else:
                        add("error", "retain_not_latched", vname,
                            "retentive label %r is assigned non-latched device %s"
                            % (vname, address))

    # --- POUs ------------------------------------------------------------------
    fb_names = {p.get("name", "").casefold() for p in pous
                if p.get("pouType") == "functionBlock"}
    # which FBs contain timers / edge FBs (directly or through another FB)
    has_timer = set()
    def contains_timer(fb_key, seen=None):
        seen = seen or set()
        if fb_key in has_timer:
            return True
        if fb_key in seen:
            return False
        seen.add(fb_key)
        for pou in pous:
            if pou.get("name", "").casefold() != fb_key:
                continue
            for group in _interface_groups(pou).values():
                for variable in _findall(group, "variable"):
                    kind = _type_kind(variable) or ""
                    if kind.startswith("derived:"):
                        target = kind.split(":", 1)[1].casefold()
                        if target.upper() in _STANDARD_COIL_FBS:
                            return True
                        if target in fb_names and contains_timer(target, seen):
                            return True
        return False

    for pou in pous:
        pname = pou.get("name") or ""
        local_names = {}
        bool_locals = set()
        for group_name, group in _interface_groups(pou).items():
            for variable in _findall(group, "variable"):
                vname = variable.get("name") or ""
                for code, message in label_name_problems(vname):
                    add("error", code, pname, "local label: " + message)
                key = vname.casefold()
                if key in local_names:
                    add("error", "duplicate_label", pname,
                        "local label %r declared more than once" % vname)
                else:
                    local_names[key] = group_name
                if vname.casefold() in global_names:
                    add("error", "label_shadows_global", pname,
                        "local label %r has the same name as a global label" % vname)
                if _is_bool(variable):
                    bool_locals.add(key)
                kind = _type_kind(variable) or ""
                if kind.startswith("array:derived:"):
                    target = kind.split(":", 2)[2]
                    if target.casefold() in fb_names and contains_timer(target.casefold()):
                        add("error", "fb_array_timer", pname,
                            "local label %r is an array of %r whose FB contains a timer/edge FB "
                            "(0x11021044); declare one instance per object" % (vname, target))
                    elif target.upper() in _STANDARD_COIL_FBS:
                        add("error", "fb_array_timer", pname,
                            "local label %r is an array of %s (0x11021044)" % (vname, target))

    # global BOOL assignments (ST) are project-wide
    bool_globals = set()
    for node in root.iter():
        if _local(node.tag) == "globalVars":
            for variable in _findall(node, "variable"):
                if _is_bool(variable):
                    bool_globals.add((variable.get("name") or "").casefold())

    global_st_assignments = {}
    coil_counts = {}
    for pou in pous:
        pname = pou.get("name") or ""
        lang = _pou_language(pou)
        if lang == "ST":
            code = st_code(pou) or ""
            code = _strip_st_comments(code)
            bool_locals = set()
            for group in _interface_groups(pou).values():
                for variable in _findall(group, "variable"):
                    if _is_bool(variable):
                        bool_locals.add((variable.get("name") or "").casefold())
            counts = {}
            for match in _ASSIGN_RE.finditer(code):
                ident = match.group(1).casefold()
                if ident in bool_globals:
                    global_st_assignments.setdefault(ident, []).append(pname)
                elif ident in bool_locals:
                    counts.setdefault(ident, []).append(pname)
            for ident, owners in counts.items():
                if len(owners) > 1:
                    add("warning", "duplicate_bool_assignment", pname,
                        "BOOL %r is assigned %d times in ST (write it once per scan; check warning 0x22012001)"
                        % (ident, len(owners)))
            # ladder-style name check for instructions of ST? none
        elif lang == "LD":
            instructions = ladder_instructions(pou)
            if not instructions:
                add("warning", "empty_body_mld", pname,
                    "ladder POU has an empty bodyMLD: it was not built/converted yet (do not "
                    "export this file over a program that has code)")
            for index, content in enumerate(instructions):
                line = content.strip()
                if not line:
                    add("error", "empty_instruction", pname,
                        "instruction %d is empty" % index)
                    continue
                if line.startswith(";"):
                    continue
                parts = line.split()
                mnemonic = parts[0].upper()
                if mnemonic in ("FBCALL", "FUNCALL"):
                    add("info", "fb_call_in_ladder", pname,
                        "ladder POU %r contains a %s block; GX Works3 1.130 refuses FB/function "
                        "calls imported in the same ladder list as their declaration "
                        "(E2: 0x1903, 6403, importErrors=136)" % (pname, mnemonic))
                if mnemonic not in _COIL_MNEMONICS or len(parts) < 2:
                    continue
                operand = parts[1]
                base = operand.split(".")[0].split("[")[0]
                if _DEVICE_TOKEN_RE.match(base):
                    scope_key = "device:" + base.upper()
                elif base.casefold() in local_names:
                    scope_key = "local:%s:%s" % (pname.casefold(), base.casefold())
                elif base.casefold() in global_names:
                    scope_key = "global:" + base.casefold()
                else:
                    scope_key = "expr:" + operand.upper()
                key = (mnemonic, scope_key)
                coil_counts.setdefault(key, []).append(pname)
    for (mnemonic, scope_key), owners in coil_counts.items():
        if len(owners) > 1:
            label = scope_key.split(":", 1)[1]
            add("warning", "duplicate_coil", owners[0],
                "%s of %r is used %d times (%s); use one %s per BOOL per project "
                "(check warning 0x22012001/0x2201201C)"
                % (mnemonic, label, len(owners), ", ".join(owners), mnemonic))

    for ident, owners in global_st_assignments.items():
        if len(owners) > 1:
            add("warning", "duplicate_bool_assignment", "",
                "global BOOL %r is assigned %d times in ST (%s); write it once per scan"
                % (ident, len(owners), ", ".join(owners)))

    # --- ladder comment rows, operand ranges ---------------------------------
    termination = _COIL_MNEMONICS | {"PLF", "PLS", "MOV", "DMOV", "EMOV", "BMOV",
                                     "FMOV", "CALL", "ECALL", "RET", "INC", "DEC",
                                     "ADD", "SUB", "MUL", "DIV", "TON", "TOF", "TP",
                                     "CTU", "CTD", "FROM", "TO", "SP", "SV", "PLSY",
                                     "PWM", "DDRVI", "DDRVA"}
    for pou in pous:
        pname = pou.get("name") or ""
        if _pou_language(pou) != "LD":
            continue
        instructions = ladder_instructions(pou)
        for index, content in enumerate(instructions):
            line = content.strip()
            if line.startswith(";*;"):
                # internal FB call block marker, not a user comment row
                continue
            if line.startswith(";"):
                if not line.lstrip(";").strip():
                    add("warning", "empty_comment", pname, "empty comment row at instruction %d" % index)
                if len(line) > 180:
                    add("warning", "comment_too_long", pname,
                        "comment row at instruction %d is %d characters" % (index, len(line)))
                later = next((x.strip() for x in instructions[index + 1:]
                              if x.strip() and not x.strip().startswith(";")), None)
                earlier = next((x.strip() for x in reversed(instructions[:index])
                                if x.strip() and not x.strip().startswith(";")), None)
                next_start = later is not None and later.split()[0].upper() in (
                    "LD", "LDI", "LDP", "LDF")
                prev_closed = earlier is None or earlier.split()[0].upper() in termination
                if not (next_start and prev_closed):
                    add("error", "comment_row_placement", pname,
                        "comment row at instruction %d is not at a rung boundary "
                        "(must be immediately before the LD/LDI that starts a rung)" % index)
                continue
            for token in line.split()[1:]:
                match = re.match(r"^([A-Za-z]{1,2})([0-9]+)$", token)
                if not match:
                    continue
                prefix, digits = match.group(1).upper(), match.group(2)
                try:
                    number = int(digits, 8) if prefix in ("X", "Y") else int(digits, 10)
                except ValueError:
                    continue
                limit = {"X": 0o7777, "Y": 0o7777, "B": 0xFFFF, "M": 32767, "L": 32767,
                         "SM": 32767, "D": 32767, "W": 32767, "R": 32767,
                         "SD": 32767}.get(prefix)
                if limit is not None and number > limit:
                    add("warning", "operand_range", pname,
                        "operand %s at instruction %d exceeds the conservative FX5U range"
                        % (token, index))

    # --- ST block balance (heuristic) ----------------------------------------
    for pou in pous:
        pname = pou.get("name") or ""
        if _pou_language(pou) != "ST":
            continue
        code = _strip_st_comments(st_code(pou) or "")
        pairs = (("IF", "END_IF"), ("CASE", "END_CASE"), ("FOR", "END_FOR"),
                 ("WHILE", "END_WHILE"), ("REPEAT", "END_REPEAT"))
        for opener, closer in pairs:
            opened = len(re.findall(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % opener, code))
            closed = len(re.findall(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % closer, code))
            if opener in ("IF", "CASE", "FOR", "WHILE", "REPEAT"):
                # single-line IF ... THEN ... ; END_IF still counts one pair
                if opened != closed:
                    add("warning", "st_block_balance", pname,
                        "%s blocks are unbalanced: %d %s vs %d %s"
                        % (opener, opened, opener, closed, closer))

    # --- device comment lists -------------------------------------------------
    commentable = re.compile(r"^(X|Y|M|L|B|F|S|SM|SB|D|W|R|SD|SW|T|C|ST|TS|TC|TN|CS|CC|CN)",
                             re.I)
    for node in root.iter():
        if _local(node.tag) != "deviceCommentList":
            continue
        seen_devices = set()
        for dev in node:
            if _local(dev.tag) != "device":
                continue
            name = (dev.get("name") or "").strip()
            upper = name.upper()
            if upper in seen_devices:
                add("warning", "duplicate_device_comment", name,
                    "device %r appears more than once in the comment list" % name)
            seen_devices.add(upper)
            if upper.startswith("Z") or upper.startswith("ZR") or not commentable.match(name):
                add("error", "device_not_commentable", name,
                    "device %r cannot carry a device comment (Z/index register)" % name)
            for comment in dev:
                if _local(comment.tag) != "comment":
                    continue
                html = next((c for c in comment.iter() if _local(c.tag) == "html"), None)
                text = "".join(html.itertext()) if html is not None else ""
                if not text.strip():
                    add("warning", "empty_comment", name,
                        "device comment for %r is empty" % name)

    # --- task membership ------------------------------------------------------
    instances = set()
    for node in root.iter():
        if _local(node.tag) == "pouInstance":
            instances.add((node.get("name") or "").casefold())
    for pou in pous:
        if (pou.get("pouType") or "") == "program" and \
                (pou.get("name") or "").casefold() not in instances:
            add("warning", "orphan_program", pou.get("name") or "",
                "program %r is not referenced by any task pouInstance" % (pou.get("name") or ""))

    errors = sum(1 for f in findings if f["severity"] == "error")
    warnings = sum(1 for f in findings if f["severity"] == "warning")
    return {"ok": errors == 0, "findings": findings, "errors": errors, "warnings": warnings}


def describe(findings):
    """Format findings as readable lines."""
    lines = []
    for f in findings:
        obj = (" [%s]" % f["object"]) if f.get("object") else ""
        lines.append("%s %s%s: %s" % (f["severity"].upper(), f["code"], obj, f["message"]))
    return "\n".join(lines)
