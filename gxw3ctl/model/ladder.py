"""Rung-aware ladder model over the bodyMLD instruction list (U-09).

``bodyMLD`` is a flat instruction list.  A ``LadderDocument`` keeps the
comments as their own statement records before the rung they describe and
groups the remaining instructions into rungs.  GX Works3 accepts a ``;*``
comment only at a rung boundary (immediately before the LD/LDI/LDF that starts
a rung); a comment row inside a rung fails the import (errors=136).  Those
rules live here so the caller can validate before importing.

This model is for authoring/validation; it does not replace the ``V1:`` readback
DSL of the offline reader.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .. import validators

MAX_COMMENT_UNITS = 180
_RUNG_START = {"LD", "LDI", "LDP", "LDF", "LDB", "LDNB", "AND", "ANI", "ANDP", "ANDF",
               "OR", "ORI", "ORP", "ORF", "LD=", "LD<>", "LD>", "LD<", "LD>=", "LD<="}
_OUTPUTS = {"OUT", "SET", "RST", "PLS", "PLF", "MOV", "DMOV", "EMOV", "BMOV", "FMOV",
            "CALL", "ECALL", "RET", "INC", "DEC", "ADD", "SUB", "MUL", "DIV", "TON",
            "TOF", "TP", "CTU", "CTD", "SP", "SV", "PLSY", "PWM", "DDRVI", "DDRVA",
            "FROM", "TO", "MOVP", "DMOVP", "EMOVP", "BMOVP", "OUTP"}


@dataclass
class Comment:
    text: str
    placement_ok: bool = True


@dataclass
class Rung:
    instructions: list = field(default_factory=list)
    step: int = 0

    @property
    def has_output(self):
        return any(_mnemonic(line) in _OUTPUTS for line in self.instructions)


def _mnemonic(line):
    parts = str(line).strip().split()
    return parts[0].upper() if parts else ""


@dataclass
class LadderDocument:
    statements: list = field(default_factory=list)
    kind: str = "program"

    @property
    def rungs(self):
        return [s for s in self.statements if isinstance(s, Rung)]

    @property
    def comments(self):
        return [s for s in self.statements if isinstance(s, Comment)]

    def instructions(self):
        out = []
        for statement in self.statements:
            if isinstance(statement, Comment):
                out.append(statement.text)
            else:
                out.extend(statement.instructions)
        return out

    def validate(self):
        findings = []
        pending_comment = False
        seen_rung = False
        for statement in self.statements:
            if isinstance(statement, Comment):
                content = statement.text
                if not content.startswith(";"):
                    findings.append({"severity": "error", "code": "comment_prefix",
                                     "object": "", "message": "comment row must start with ';'"})
                body = content.lstrip(";").strip()
                if not body:
                    findings.append({"severity": "error", "code": "empty_comment",
                                     "object": "", "message": "comment row is empty"})
                if "\n" in content or "\r" in content:
                    findings.append({"severity": "error", "code": "comment_newline",
                                     "object": "", "message": "comment row contains a newline"})
                if len(content) > MAX_COMMENT_UNITS:
                    findings.append({"severity": "warning", "code": "comment_too_long",
                                     "object": "", "message":
                                     "comment row is longer than %d characters" % MAX_COMMENT_UNITS,
                                     "source": "unverified limit; test on 1.130"})
                if not statement.placement_ok:
                    findings.append({"severity": "error", "code": "comment_inside_rung",
                                     "object": "", "message":
                                     "comment row is inside a rung; it must be immediately before "
                                     "the LD/LDI that starts a rung",
                                     "source": "local 1.130: import errors=136"})
                pending_comment = True
                continue
            if pending_comment:
                seen_rung = True
            pending_comment = False
            if not statement.instructions:
                findings.append({"severity": "error", "code": "empty_rung",
                                 "object": "", "message": "rung has no instructions"})
            for index, content in enumerate(statement.instructions):
                if not str(content).strip():
                    findings.append({"severity": "error", "code": "empty_instruction",
                                     "object": "", "message": "empty instruction in rung"})
        if pending_comment:
            findings.append({"severity": "warning", "code": "trailing_comment",
                             "object": "", "message":
                             "comment row is not followed by a rung"})
        findings.extend(validators.validate_instructions(self.instructions(), kind=self.kind))
        return findings

    def to_dict(self):
        return {
            "kind": self.kind,
            "statements": [
                {"type": "comment", "text": s.text}
                if isinstance(s, Comment) else
                {"type": "rung", "instructions": list(s.instructions)}
                for s in self.statements
            ],
            "rungs": len(self.rungs),
            "comments": len(self.comments),
        }


def parse(instructions, kind="program"):
    """Parse a bodyMLD instruction list into statements."""
    lines = [str(x).strip() for x in instructions if str(x).strip()]
    statements = []
    current = Rung()
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.startswith(";"):
            inside = bool(current.instructions)
            if inside:
                statements.append(current)
                current = Rung()
            statements.append(Comment(text=line, placement_ok=not inside))
            index += 1
            continue
        mnemonic = _mnemonic(line)
        if current.instructions and mnemonic in _RUNG_START and current.has_output:
            statements.append(current)
            current = Rung()
        elif current.instructions and mnemonic in _RUNG_START and \
                _mnemonic(current.instructions[0]) in ("LD", "LDI", "LDP", "LDF") and \
                _mnemonic(current.instructions[-1]) in _OUTPUTS:
            statements.append(current)
            current = Rung()
        current.instructions.append(line)
        index += 1
    if current.instructions:
        statements.append(current)
    return LadderDocument(statements=statements, kind=kind)


def render(document):
    """Return the instruction list for the document."""
    return document.instructions()


def comment_row(text):
    """Create a GX Works3 own-line comment record (``;*`` style kept if given)."""
    value = str(text)
    if not value.startswith(";"):
        value = ";* " + value
    return value
