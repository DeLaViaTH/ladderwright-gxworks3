"""Documentation drift guard (U-12a / U-18).

Checks, offline and deterministically:

* README carries the status banner and a claims marker that exactly matches
  ``registry/capabilities.json`` (counts per status);
* README's ``<!-- test-count: N -->`` marker equals the number of tests found
  by ``unittest`` discovery (so the headline count cannot drift by hand);
* every CLI command in ``gxw3ctl.__main__.command_names()`` is documented in
  ``docs/COMMANDS.md`` and nothing else is listed there;
* required docs exist (the U-18 doc set: CAPABILITIES, UNSUPPORTED, RECIPES,
  RECOVERY, VERIFY, provenance, AGENTS, SKILL, CHANGELOG, plus STATUS, PITFALLS,
  MIGRATION, SIMULATOR, COMMANDS and the experiment docs) and each has a
  top-level heading (SKILL.md instead needs YAML frontmatter with name and
  description and stays under the size budget);
* each experiment doc has Result/Conclusion/Confidence/Decision headings;
* docs/CAPABILITIES.md equals the output of ``tools/gen_capabilities.py``
  (numbers/ids match the registry and cannot drift by hand-editing);
* every command invoked in docs/RECIPES.md (``$W <cmd>``, ``gx3ctl.ps1 <cmd>``
  or ``python -m gxw3ctl <cmd>``) exists in the parser;
* the old "mutate through GX3_ATTACH" claim is gone from the README (attach is
  read-only; mutations are refused before any host call).

Usage: ``python tools/check_docs.py [--root DIR]`` (exit 1 on any problem).
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import registry  # noqa: E402

REQUIRED_DOCS = (
    "docs/COMMANDS.md",
    "docs/STATUS.md",
    "docs/PITFALLS.md",
    "docs/MIGRATION.md",
    "docs/SIMULATOR.md",
    "docs/CAPABILITIES.md",
    "docs/UNSUPPORTED.md",
    "docs/RECIPES.md",
    "docs/RECOVERY.md",
    "docs/VERIFY.md",
    "docs/provenance.md",
    "docs/AGENTS.md",
    "docs/SKILL.md",
    "docs/CHANGELOG.md",
    "docs/QUICKSTART.md",
    "docs/experiments/E0.md",
    "docs/experiments/E1.md",
    "docs/experiments/E2.md",
    "docs/experiments/E4a.md",
    "docs/experiments/E4b.md",
    "docs/experiments/E5.md",
    "docs/experiments/SESSION-MCP-LIVE.md",
)
EXPERIMENT_HEADINGS = ("Result", "Conclusion", "Confidence", "Decision")
CLAIMS_RE = re.compile(
    r"<!--\s*claims:\s*verified=(\d+)\s+partial=(\d+)\s+unverified=(\d+)\s+"
    r"blocked=(\d+)\s+planned=(\d+)\s*-->")
COMMAND_RE = re.compile(r"^-\s+`([a-z0-9][a-z0-9-]*)`", re.M)
STALE_ATTACH_RE = re.compile(r"GX3_ATTACH=1`?\s*แล้วเรียกคำสั่ง")
TEST_COUNT_RE = re.compile(r"<!--\s*test-count:\s*(\d+)\s*-->")
# Invocations in docs/RECIPES.md: the wrapper variable $W, the wrapper script,
# or the module form.  The captured token is the command name.
RECIPES_INVOKE_RE = re.compile(
    r"(?:\$W|gx3ctl\.ps1|python -m gxw3ctl)\s+([a-z][a-z0-9-]*)")
SKILL_MAX_BYTES = 24 * 1024


def claims_problem(text, summary):
    match = CLAIMS_RE.search(text)
    if not match:
        return "README is missing the claims marker (<!-- claims: ... -->)"
    got = {k: int(v) for k, v in zip(("verified", "partial", "unverified",
                                      "blocked", "planned"), match.groups())}
    want = {k: int((summary.get("by_status") or {}).get(k, 0))
            for k in ("verified", "partial", "unverified", "blocked", "planned")}
    if got != want:
        return "claims marker %s does not match registry summary %s" % (got, want)
    return None


def test_count_problem(root, readme_text):
    """README's stated test count must equal unittest discovery."""
    match = TEST_COUNT_RE.search(readme_text)
    if not match:
        return "README is missing the <!-- test-count: N --> marker"
    tests_dir = os.path.join(root, "tests")
    if not os.path.isdir(tests_dir):
        return None
    try:
        suite = unittest.TestLoader().discover(tests_dir, top_level_dir=root)
        actual = suite.countTestCases()
    except Exception as exc:  # noqa: BLE001 - report as a doc-check problem
        return "cannot count tests via unittest discovery: %s" % exc
    stated = int(match.group(1))
    if actual != stated:
        return ("README test-count marker says %d but unittest discovery found %d"
                % (stated, actual))
    return None


def commands_problem(doc_text, names):
    documented = sorted(set(COMMAND_RE.findall(doc_text)))
    expected = sorted(set(names))
    missing = [n for n in expected if n not in documented]
    extra = [n for n in documented if n not in expected]
    if missing or extra:
        return "docs/COMMANDS.md drift: missing=%s extra=%s" % (missing, extra)
    return None


def recipes_problem(doc_text, names):
    used = sorted(set(RECIPES_INVOKE_RE.findall(doc_text)))
    unknown = [c for c in used if c not in set(names)]
    if unknown:
        return "docs/RECIPES.md invokes unknown command(s): %s" % unknown
    return None


def skill_problem(rel, text):
    problems = []
    if not text.startswith("---"):
        return ["docs/SKILL.md is missing YAML frontmatter (--- name: ... ---)"]
    parts = text.split("---", 2)
    if len(parts) < 3:
        return ["docs/SKILL.md frontmatter is not closed with ---"]
    front = parts[1]
    for field in ("name", "description"):
        if not re.search(r"^%s:\s*\S" % field, front, re.M):
            problems.append("docs/SKILL.md frontmatter is missing %r" % field)
    if len(text.encode("utf-8")) > SKILL_MAX_BYTES:
        problems.append("docs/SKILL.md is over the %d-byte budget" % SKILL_MAX_BYTES)
    return problems


def load_generator(root):
    path = os.path.join(root, "tools", "gen_capabilities.py")
    spec = importlib.util.spec_from_file_location("_gxw3_gen_capabilities", path)
    if spec is None or spec.loader is None:
        raise ImportError("cannot load %s" % path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def capabilities_problem(root):
    full = os.path.join(root, "docs", "CAPABILITIES.md")
    if not os.path.isfile(full):
        return None
    try:
        generator = load_generator(root)
        expected = generator.render(root)
    except Exception as exc:  # noqa: BLE001 - report as a doc-check problem
        return "cannot run tools/gen_capabilities.py: %s" % exc
    with open(full, encoding="utf-8") as handle:
        current = handle.read()
    if current.replace("\r\n", "\n") != expected:
        return ("docs/CAPABILITIES.md is stale; run tools/gen_capabilities.py "
                "(counts/rows must match registry/capabilities.json)")
    return None


def check(root=None):
    root = os.path.abspath(root or ROOT)
    problems = []
    readme_path = os.path.join(root, "README.md")
    if not os.path.isfile(readme_path):
        return ["README.md not found"]
    with open(readme_path, encoding="utf-8") as handle:
        readme = handle.read()
    if "STATUS BANNER" not in readme:
        problems.append("README status banner is missing")
    if "caps --check" not in readme:
        problems.append("README does not point at `caps --check`")
    if STALE_ATTACH_RE.search(readme):
        problems.append("README still claims GX3_ATTACH can mutate a project")
    problem = test_count_problem(root, readme)
    if problem:
        problems.append(problem)
    cap_path = os.path.join(root, "registry", "capabilities.json")
    if not os.path.isfile(cap_path):
        problems.append("registry/capabilities.json not found")
    else:
        summary = registry.summary(cap_path)
        problem = claims_problem(readme, summary)
        if problem:
            problems.append(problem)
    for rel in REQUIRED_DOCS:
        full = os.path.join(root, rel)
        if not os.path.isfile(full):
            problems.append("missing required doc: %s" % rel)
            continue
        with open(full, encoding="utf-8") as handle:
            text = handle.read()
        if not text.strip():
            problems.append("required doc is empty: %s" % rel)
            continue
        if rel == "docs/SKILL.md":
            problems.extend(skill_problem(rel, text))
        else:
            first = next((line for line in text.splitlines() if line.strip()), "")
            if not first.startswith("# "):
                problems.append("%s has no top-level '# ' heading" % rel)
        if rel.startswith("docs/experiments/"):
            for heading in EXPERIMENT_HEADINGS:
                if not re.search(r"^#+\s+%s\b" % re.escape(heading), text, re.M):
                    problems.append("%s is missing a '%s' heading" % (rel, heading))
    problem = capabilities_problem(root)
    if problem:
        problems.append(problem)
    commands_doc = os.path.join(root, "docs", "COMMANDS.md")
    recipes_doc = os.path.join(root, "docs", "RECIPES.md")
    if os.path.isfile(commands_doc) and os.path.isfile(recipes_doc):
        from gxw3ctl.__main__ import command_names
        names = command_names()
        with open(commands_doc, encoding="utf-8") as handle:
            problem = commands_problem(handle.read(), names)
        if problem:
            problems.append(problem)
        with open(recipes_doc, encoding="utf-8") as handle:
            problem = recipes_problem(handle.read(), names)
        if problem:
            problems.append(problem)
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(prog="check_docs.py")
    parser.add_argument("--root", default=None)
    args = parser.parse_args(argv)
    problems = check(args.root)
    print({"ok": not problems, "problems": problems})
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
