"""Full MELSEC ladder instruction mnemonic seed for label / pin name checks.

Generated data: the plain-identifier instruction mnemonics of the MELSEC
instruction registry, extracted deterministically from the reference checkouts
under ``refs/`` in this repository.  ``gxw3ctl/validators.py`` imports
``MELSEC_LADDER_MNEMONICS`` as ``INSTRUCTION_MNEMONICS``; nothing here reads
``refs/`` at import or validation time (the literal below is the runtime
source of truth, the extractor only regenerates / checks it).

Sources (repo-relative; every plain identifier of the union is listed in
``REFERENCE_MNEMONICS``):

* ``refs/eco/gx-trace/gx3cli/gx3_instruction_table.py`` (byte-identical copy
  at ``refs/gx3-cli-mcp/gx3cli/gx3_instruction_table.py``): keys of the
  ``MANUAL_*`` instruction tables (iQ-R manual data, superset of FX5U), upper-
  cased, with the scope prefix removed (``D.``/``DP.``/``S.``/``G.``) and the
  trailing ``P``/``F`` pulse/variant suffix stripped.
* ``refs/gxworks-agent/resources/instructions/mitsubishi/common.json``:
  ``instructions[].mnemonic|opcode`` and ``source_forms[].symbols|mnemonic``.
* ``refs/gxworks-agent/resources/instructions/mitsubishi/fx5u.json``: the
  FX5U-specific mnemonics (``DRVTBL``, ``DRVMUL``, ...).

Only plain identifiers (``[A-Z][A-Z0-9]{1,11}``, 2..12 characters) are kept:
those are the spellings a label or pin name can actually collide with.
``EXTRA_MNEMONICS`` adds the few names of the previous hand-curated seed that
the reference registry does not list as plain identifiers (IEC timer/counter
FBs and pulse variants), so the guard never loosens.

Regenerate the literal from refs (rewrites the generated block):
    .venv\\Scripts\\python.exe -W ignore -m gxw3ctl.mnemonics --write

Check for drift (exit 1 when the embedded set differs from refs):
    .venv\\Scripts\\python.exe -W ignore -m gxw3ctl.mnemonics --check

Report counts only:
    .venv\\Scripts\\python.exe -W ignore -m gxw3ctl.mnemonics

(``-W ignore`` hides runpy's benign warning that ``gxw3ctl.mnemonics`` is
already imported while ``gxw3ctl/__init__.py`` loads ``validators``.)
"""
from __future__ import annotations

import ast
import json
import pathlib
import re
import sys

# Instruction table copies used as the extraction source (union of those that
# exist; both are byte-identical in this checkout, see
# ``python -m gxw3ctl.mnemonics``).
TABLE_SOURCES = (
    "refs/eco/gx-trace/gx3cli/gx3_instruction_table.py",
    "refs/gx3-cli-mcp/gx3cli/gx3_instruction_table.py",
)
JSON_SOURCES = (
    "refs/gxworks-agent/resources/instructions/mitsubishi/common.json",
    "refs/gxworks-agent/resources/instructions/mitsubishi/fx5u.json",
)

# Top-level instruction tables of gx3_instruction_table.py.  Keys of the other
# top-level dicts (_TYPE_WORDS, _TYPE_RANGE) are not instruction mnemonics.
_TABLE_DICTS = frozenset((
    "MANUAL_WRITE_ARGS",
    "MANUAL_OPERAND_TYPES",
    "MANUAL_ALLOWED_DEVICES",
    "MANUAL_OPERAND_NAMES",
    "MANUAL_EXEC_CONDITION",
))
_PLAIN_IDENTIFIER = re.compile(r"^[A-Z][A-Z0-9]{1,11}$")
_SUFFIXES = ("P", "F")

# Names carried over from the previous hand-curated seed that refs does not
# list as plain identifiers: IEC timer/counter FBs, the SEL family and a few
# pulse/FX5U write variants.  Keeping them means no previously rejected name
# becomes accepted again.
EXTRA_MNEMONICS = frozenset((
    "addp", "ctd", "ctu", "ctud", "daddp", "ddivp", "dfltp", "dint", "dintp",
    "divp", "dmulp", "dsel", "dselp", "dsubp", "fltp", "intp", "mulp", "run",
    "selp", "sfrd", "sfrdp", "sfwr", "sfwrp", "sp", "subp", "sv", "tof",
    "ton", "tp",
))

# BEGIN GENERATED: REFERENCE_MNEMONICS
REFERENCE_MNEMONICS = frozenset((
    "abrst1", "abrst2", "abrst3", "abrst4", "abs", "acos", "acosd", "acosdp",
    "acosp", "add", "adprw", "adrset", "adrsetp", "amr", "anb", "and",
    "andf", "andfi", "andp", "andpi", "ani", "asc2int", "asc2intp", "asin",
    "asind", "asindp", "asinp", "at1", "atan", "atand", "atandp", "atanp",
    "ave", "bacos", "bacosp", "band", "bandp", "basin", "basinp", "batan",
    "batanp", "bc", "bcd", "bcdda", "bcddap", "bcdp", "bcos", "bcosp",
    "bdsqrt", "bdsqrtp", "bidin", "bidout", "bin", "binda", "bindap", "binha",
    "binhap", "binp", "bkand", "bkandp", "bkbcd", "bkbcdp", "bkbin", "bkbinp",
    "bkor", "bkorp", "bkrst", "bkrstp", "bkxnr", "bkxnrp", "bkxor", "bkxorp",
    "blkmovb", "blkmovbp", "bmov", "bmovl", "bmovlp", "bmovp", "bon", "bonp",
    "bpi", "break", "breakp", "brset", "brst", "brstp", "bset", "bsetp",
    "bsfl", "bsflp", "bsfr", "bsfrp", "bsin", "bsinp", "bsqr", "bsqrt",
    "bsqrtp", "btan", "btanp", "btow", "btowp", "bufrcv", "bufrcvs", "bufsnd",
    "bum", "bump", "bxch", "bxchp", "call", "callp", "ccd", "ccdp",
    "ccpaset", "ccpasetr", "ccpasetx", "cexecute", "cj", "close", "cm", "cml",
    "cmlb", "cmlbp", "cmlp", "cmp", "cmpp", "com", "comp", "conclose",
    "conopen", "contsw", "contwr", "contwrp", "cos", "cosd", "cosdp", "cosp",
    "cprtcl", "crc", "crcp", "cset", "dabcd", "dabcdp", "dabin", "dabinp",
    "dadd", "dand", "dandp", "datatrg", "date2sec", "date2secp", "daterd", "daterdp",
    "datewr", "datewrp", "dband", "dbandp", "dbcd", "dbcdda", "dbcddap", "dbcdp",
    "dbclose", "dbclosep", "dbcommit", "dbcommitp", "dbdelete", "dbdeletep", "dbexport", "dbexportp",
    "dbimport", "dbimportp", "dbin", "dbinda", "dbindap", "dbinha", "dbinhap", "dbinp",
    "dbinsert", "dbinsertp", "dbl2dint", "dbl2dintp", "dbl2flt", "dbl2fltp", "dbl2int", "dbl2intp",
    "dbl2udint", "dbl2udintp", "dbl2uint", "dbl2uintp", "dbnd", "dbon", "dbonp", "dbopen",
    "dbopenp", "dbrolbak", "dbrolbakp", "dbselect", "dbselectp", "dbtrans", "dbtransp", "dbupdate",
    "dbupdatep", "dcm", "dcml", "dcmlp", "dcmp", "dcmpp", "dcontsw", "ddabcd",
    "ddabcdp", "ddabin", "ddabinp", "ddec", "ddecp", "ddiv", "ddrd", "ddrva",
    "ddrvi", "ddsfl", "ddsflp", "ddsfr", "ddsfrp", "ddwr", "deadd", "dec",
    "decmp", "deco", "decop", "decp", "ded", "dediv", "deg", "degd",
    "degdp", "degp", "delta", "deltap", "demul", "desub", "devld", "devst",
    "dezcp", "dflt", "dfmov", "dfmovl", "dfmovlp", "dfmovp", "dfrom", "dfromd",
    "dfromdp", "dfromp", "dgbin", "dgbinp", "dgry", "dgryp", "dhabin", "dhabinp",
    "dhourm", "dhsz", "di", "digifltr", "dinc", "dincp", "dint2dbl", "dint2dblp",
    "dint2flt", "dint2fltp", "dint2int", "dint2intp", "dint2udint", "dint2udintp", "dint2uint", "dint2uintp",
    "dis", "disp", "div", "dlimit", "dlimitp", "dmax", "dmaxp", "dmean",
    "dmeanp", "dmin", "dminp", "dmov", "dmovp", "dmul", "dneg", "dnegp",
    "dntmrd", "dntmwr", "dntsrd", "dntswr", "dor", "dorp", "dplsr", "dplsy",
    "dramp", "drcl", "drclp", "drcr", "drcrp", "drol", "drolp", "dror",
    "drorp", "drva", "drvi", "drvmul", "drvtbl", "dscl", "dscl2", "dscl2p",
    "dsclp", "dserdata", "dserdatap", "dsermm", "dsermmp", "dsfl", "dsflp", "dsfr",
    "dsfrp", "dsort", "dsortd", "dsorttbl2", "dsqrt", "dsqrtp", "dstr", "dstrp",
    "dsub", "dsum", "dsump", "dswa", "dswap", "dswapp", "dszr", "dtest",
    "dtestp", "dto", "dtod", "dtodp", "dtop", "duty", "dval", "dvalp",
    "dvit", "dwsftl", "dwsftlp", "dwsftr", "dwsftrp", "dwsum", "dwsump", "dxch",
    "dxchp", "dxnr", "dxnrp", "dxor", "dxorp", "dzc", "dzcp", "dzcpp",
    "dzone", "dzonep", "eadd", "ecall", "ecallp", "ecm", "ecmp", "ecmpp",
    "econtsw", "ecprtcl", "edcm", "edcmp", "edcmpp", "ediv", "edmax", "edmaxp",
    "edmin", "edminp", "edmov", "edmovp", "edneg", "ednegp", "edsfl", "edsflp",
    "edsfr", "edsfrp", "edsftl", "edsftlp", "edsftr", "edsftrp", "edsqrt", "edsqrtp",
    "edzc", "edzcp", "edzcpp", "efcall", "efcallp", "eg", "egf", "egp",
    "ei", "emax", "emaxp", "emin", "eminp", "emod", "emodp", "emov",
    "emovp", "emul", "enco", "encop", "end", "eneg", "enegp", "eng",
    "envcalc", "erex", "erexp", "erexpp", "errclear", "errrd", "esfl", "esflp",
    "esfr", "esfrp", "esftl", "esftlp", "esftr", "esftrp", "esqrt", "esqrtp",
    "estr", "estrp", "esub", "eval", "evalp", "ex", "exp", "expd",
    "expdp", "expp", "ezc", "ezcp", "ezcpp", "fcall", "fcallp", "fcopy",
    "fdel", "fdelete", "fdelp", "fend", "ff", "fftspect", "fg", "fifr",
    "fifrp", "fifw", "fifwp", "fins", "finsp", "flt", "flt2dbl", "flt2dblp",
    "flt2dint", "flt2dintp", "flt2int", "flt2intp", "flt2udint", "flt2udintp", "flt2uint", "flt2uintp",
    "fltd", "fmov", "fmove", "fmovl", "fmovlp", "fmovp", "for", "fpo",
    "fpop", "fpopp", "fread", "frename", "from", "fromd", "fromdp", "fromp",
    "fstatus", "ftpget", "ftpput", "fwrite", "gbin", "gbinp", "gete", "goend",
    "gry", "gryp", "habin", "habinp", "hourm", "hs", "hscr", "hscs",
    "hsct", "hsz", "ieng", "ifg", "imask", "in", "inc", "incp",
    "input", "instr", "instrp", "int", "int2asc", "int2ascp", "int2dbl", "int2dblp",
    "int2dint", "int2dintp", "int2flt", "int2fltp", "int2udint", "int2udintp", "int2uint", "int2uintp",
    "intd", "inv", "ipd", "iret", "jm", "jmp", "ld", "ldf",
    "ldfi", "ldi", "ldp", "ldpi", "leastsq", "ledr", "left", "leftp",
    "len", "lenp", "limit", "limitp", "limt", "llag", "log", "log10",
    "log10d", "log10dp", "log10p", "logd", "logdp", "logp", "logtrg", "logtrgr",
    "ls", "max", "maxp", "mc", "mcr", "me", "mean", "meanp",
    "mef", "mep", "mid", "midr", "midrp", "midw", "midwp", "min",
    "minp", "modrw", "mout", "mov", "movb", "movbp", "movp", "mp",
    "mpp", "mps", "mrd", "mtmd", "mtr", "mtunit", "mul", "multirg",
    "ndis", "ndisp", "neg", "negp", "next", "no", "nop", "nopl",
    "noplf", "nuni", "nunip", "offgan", "ogload", "ogstor", "ondemand", "onf2",
    "onf3", "open", "or", "orb", "orf", "orfi", "ori", "orp",
    "orpi", "out", "out1", "out2", "outc", "outf", "outh", "outhst",
    "outht", "outlc", "outlst", "outlt", "output", "outst", "outt", "pabort",
    "palert", "palertp", "pause", "pfwrt", "pgs", "phase", "phasechg", "phaseend",
    "phpl", "phpl2", "pid", "pidcont", "pidcontp", "pidinit", "pidinitp", "pidp",
    "pidprmw", "pidprmwp", "pidrun", "pidrunp", "pidsto", "pidstop", "pidstopp", "pinit",
    "pl", "plf", "pls", "plsr", "plsv", "plsy", "pof", "poff",
    "poffp", "pow", "powd", "powdp", "powp", "prr", "pscan", "pscanp",
    "psto", "pstop", "pstopp", "pstrt1", "pstrt2", "pstrt3", "pstrt4", "psum",
    "pute", "pwm", "qdrset", "qdrsetp", "rad", "radd", "raddp", "radp",
    "ramp", "rampq", "rbmov", "rcl", "rclp", "rcpread", "rcpwrite", "rcr",
    "rcrp", "rd3a", "rd3ap", "rdmsg", "read", "recv", "recvs", "remfr",
    "remfrd", "remfrdi", "remfrdip", "remfri", "remfrip", "remto", "remtod", "remtodi",
    "remtodip", "remtoi", "remtoip", "req", "ret", "rfs", "rfsp", "rifr",
    "right", "rightp", "rircv", "rird", "risend", "rito", "riwt", "rlpaset",
    "rnd", "rndp", "rol", "rolp", "ror", "rorp", "rotc", "rrun",
    "rs", "rs2", "rset", "rsetp", "rst", "rstart", "rstf", "rsto",
    "rstop", "rtmrd", "rtmwr", "rtread", "rtwrite", "scj", "scl", "scl2",
    "scl2p", "sclp", "sec2date", "sec2datep", "sec2time", "sec2timep", "seg", "segp",
    "sel", "send", "serdata", "serdatap", "sermm", "sermmp", "set", "setf",
    "sfl", "sflp", "sfr", "sfrp", "sft", "sftbl", "sftblp", "sftbr",
    "sftbrp", "sftdwl", "sftdwlp", "sftdwr", "sftdwrp", "sftedl", "sftedlp", "sftedr",
    "sftedrp", "sftel", "sftelp", "sfter", "sfterp", "sftl", "sftlp", "sftp",
    "sftr", "sftrp", "sftwl", "sftwlp", "sftwr", "sftwrp", "sidrd", "simask",
    "sin", "sind", "sindp", "sinfstrd", "sinftyrd", "sinp", "sjis2ws", "sjis2wsb",
    "sjis2wsbp", "sjis2wsp", "slmpreq", "slmpsnd", "smov", "smovp", "soccin", "soccinf",
    "socclose", "soccset", "socopen", "socrcv", "socrcvs", "socrdata", "socrmode", "socsnd",
    "sort", "sortd", "sorttbl", "sorttbl2", "spbusy", "spd", "spi", "sqr",
    "sqrt", "sqrtp", "sread", "sret", "srnd", "srndp", "stmr", "sto",
    "stop", "str", "strdel", "strdelp", "strins", "strinsp", "strp", "sub",
    "sum", "sump", "swa", "swap", "swapp", "swrite", "tan", "tand",
    "tandp", "tanp", "tcm", "tcmp", "tcmpp", "teach1", "teach2", "teach3",
    "teach4", "test", "testp", "timchk", "time2sec", "time2secp", "to", "tod",
    "todp", "top", "tpc", "ttmr", "typerd", "typerdp", "tzc", "tzcp",
    "tzcpp", "udcnt1", "udcnt2", "udint2dbl", "udint2dblp", "udint2dint", "udint2dintp", "udint2flt",
    "udint2fltp", "udint2int", "udint2intp", "udint2uint", "udint2uintp", "uini", "uint2dbl", "uint2dblp",
    "uint2dint", "uint2dintp", "uint2flt", "uint2fltp", "uint2int", "uint2intp", "uint2udint", "uint2udintp",
    "uni", "uniinfrd", "uniinfrdp", "unip", "val", "valp", "vlmt1", "vlmt2",
    "wand", "wandp", "wdt", "wdtp", "wor", "worp", "wr3a", "wr3ap",
    "write", "ws2sjis", "ws2sjisp", "wsfl", "wsflp", "wsfr", "wsfrp", "wsum",
    "wsump", "wtob", "wtobp", "wxnr", "wxnrp", "wxor", "wxorp", "xcall",
    "xch", "xchp", "zc", "zcom", "zcp", "zcpp", "znrd", "znwr",
    "zone", "zonep", "zpo", "zpop", "zpopp", "zpush", "zpushp", "zrrdb",
    "zrrdbp", "zrwrb", "zrwrbp",
))
# END GENERATED: REFERENCE_MNEMONICS

# Full label/pin conflict seed: refs-derived mnemonics plus the carried-over
# extras.  Values are lower-case; validators applies the conservative
# all-lower / all-upper spelling rule (SUM/SEL are the case-insensitive,
# live-verified exceptions).
MELSEC_LADDER_MNEMONICS = frozenset(REFERENCE_MNEMONICS | EXTRA_MNEMONICS)


def _table_mnemonics(path):
    """Plain-identifier candidates from one gx3_instruction_table.py copy."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    keys = set()
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name, value = node.target.id, node.value
        elif (isinstance(node, ast.Assign) and len(node.targets) == 1
              and isinstance(node.targets[0], ast.Name)):
            name, value = node.targets[0].id, node.value
        else:
            continue
        if name in _TABLE_DICTS and isinstance(value, ast.Dict):
            for key in value.keys:
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    keys.add(key.value)
    expanded = set()
    for key in keys:
        token = key.upper()
        expanded.add(token)
        base = token.split(".", 1)[-1]
        expanded.add(base)
        for suffix in _SUFFIXES:
            if base.endswith(suffix) and len(base) > len(suffix) + 1:
                expanded.add(base[:-len(suffix)])
    return {name for name in expanded if _PLAIN_IDENTIFIER.match(name)}


def _json_mnemonics(path):
    """Plain-identifier candidates from one common.json / fx5u.json file."""
    data = json.loads(path.read_text(encoding="utf-8"))
    names = set()
    for item in data.get("instructions", []):
        name = item.get("mnemonic") or item.get("opcode")
        if name:
            names.add(str(name).upper())
    for form in data.get("source_forms", []) or []:
        for symbol in form.get("symbols", []) or []:
            names.add(str(symbol).upper())
        if form.get("mnemonic"):
            names.add(str(form["mnemonic"]).upper())
    return {name for name in names if _PLAIN_IDENTIFIER.match(name)}


def enumerate_ref_mnemonics(repo_root=None):
    """Return the lower-case plain-identifier mnemonic set derived from refs.

    ``repo_root`` defaults to the repository containing this module.  The
    extraction is deterministic: sorted frozenset of the uppercase candidates
    from every existing ``TABLE_SOURCES`` file plus every ``JSON_SOURCES``
    file, lower-cased.  Raises ``FileNotFoundError`` when no source exists.
    """
    root = pathlib.Path(repo_root) if repo_root is not None \
        else pathlib.Path(__file__).resolve().parents[1]
    candidates = set()
    tables = [root / rel for rel in TABLE_SOURCES if (root / rel).is_file()]
    if not tables:
        raise FileNotFoundError("no gx3_instruction_table.py under %s" % root)
    for path in tables:
        candidates |= _table_mnemonics(path)
    for rel in JSON_SOURCES:
        path = root / rel
        if not path.is_file():
            raise FileNotFoundError("missing instruction source: %s" % path)
        candidates |= _json_mnemonics(path)
    return frozenset(name.lower() for name in candidates)


_BEGIN = "# BEGIN GENERATED: REFERENCE_MNEMONICS"
_END = "# END GENERATED: REFERENCE_MNEMONICS"
_BLOCK_RE = re.compile(
    r"(?ms)^" + re.escape(_BEGIN) + r"\n.*?^" + re.escape(_END) + r"$")


def _render_block(names, per_line=8):
    rows = []
    ordered = sorted(names)
    for start in range(0, len(ordered), per_line):
        chunk = ordered[start:start + per_line]
        rows.append("    " + ", ".join('"%s"' % name for name in chunk) + ",")
    return "\n".join((_BEGIN, "REFERENCE_MNEMONICS = frozenset((", *rows, "))", _END))


def _expected_reference(repo_root=None):
    return enumerate_ref_mnemonics(repo_root)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    here = pathlib.Path(__file__).resolve()
    repo_root = here.parents[1]
    fresh = _expected_reference(repo_root)
    embedded = {name.lower() for name in REFERENCE_MNEMONICS}
    print("refs-derived reference mnemonics: %d" % len(fresh))
    print("embedded REFERENCE_MNEMONICS: %d" % len(embedded))
    print("extras (not in refs): %d" % len(EXTRA_MNEMONICS))
    print("full MELSEC_LADDER_MNEMONICS: %d" % len(MELSEC_LADDER_MNEMONICS))
    if "--write" in argv:
        text = here.read_text(encoding="utf-8")
        if not _BLOCK_RE.search(text):
            print("generated block markers not found in %s" % here, file=sys.stderr)
            return 2
        text = _BLOCK_RE.sub(lambda _m: _render_block(fresh), text, count=1)
        here.write_text(text, encoding="utf-8")
        print("rewrote %s" % here)
        return 0
    drift = fresh.symmetric_difference(embedded)
    if drift:
        print("DRIFT: %d names differ (refs-only %d, embedded-only %d)" % (
            len(drift), len(fresh - embedded), len(embedded - fresh)))
        print("refs-only sample:", ", ".join(sorted(fresh - embedded)[:20]))
        print("embedded-only sample:", ", ".join(sorted(embedded - fresh)[:20]))
    else:
        print("OK: embedded set matches refs")
    if "--check" in argv:
        return 1 if drift else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
