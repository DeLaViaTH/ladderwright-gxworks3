"""T17: full refs-derived reserved-mnemonic seed tests.

Follow-up to the live U-19 root cause (t7): GX Works3 1.130 / FX5U fails the
caller rebuild with 0x1AA0 when a label or pin name is a MELSEC ladder
instruction mnemonic (SUM and SEL live-verified).  ``validators`` now imports
the full seed from ``gxw3ctl.mnemonics``, generated deterministically from the
reference instruction registry under ``refs/``, instead of the hand-curated
173-entry list (which left e.g. ``mean`` / ``abs`` / ``ave`` / ``zone``
accepted).

Matching rule (unchanged, conservative): SUM/SEL are case-insensitive;
every other seeded mnemonic is rejected for all-lower or all-upper spellings
only, so camelCase labels such as ``bIn`` / ``vSum`` / ``dSum`` / ``DIB_00``
stay accepted.

Run (no GX Works3 required):
    python -W ignore -m unittest discover -s tests -t .
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gxw3ctl import authoring, mnemonics, validators  # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "base_ld_fx5u.xml")
XHTML_NS = "http://www.w3.org/1999/xhtml"

# The 12 unseeded spellings named in t7's root-cause report (P-A): real
# MELSEC application instructions that the hand-curated seed missed.
UNSEEDED_LOWER = ("mean", "abs", "ave", "sqr", "bon", "cmp",
                  "zone", "band", "limt", "btow", "bset", "brst")

# camelCase / underscored labels used by existing tests and examples; none of
# them may be rejected by the expanded seed.
CAMEL_CASE_LABELS = ("bIn", "vSum", "dSum", "DIB_00", "F_Add", "FB_Add2",
                     "Mean", "Abs", "Sqr", "Zone")

# Live-verified conflicts stay case-insensitive whatever the spelling.
LIVE_CONFLICTS = ("sum", "SUM", "Sum", "sUm", "sel", "SEL", "Sel", "sEl")


def _find(findings, code):
    return [f for f in findings if f["code"] == code]


def _fun_block(pins=("inA IN:INT", "F_Add OUT:INT")):
    return ([";*;FUN BLK START", "LD TRUE", "FUNCALL F_Add"] + list(pins)
            + [";*;FUN BLK END", "LD SM400", "OUT M0", "END"])


class SeedSizeAndDriftTest(unittest.TestCase):
    def test_seed_is_the_mnemonics_module_set(self):
        # validators re-exports the generated set (single source of truth)
        self.assertIs(validators.INSTRUCTION_MNEMONICS,
                      mnemonics.MELSEC_LADDER_MNEMONICS)
        self.assertEqual(validators.INSTRUCTION_MNEMONICS,
                         mnemonics.REFERENCE_MNEMONICS | mnemonics.EXTRA_MNEMONICS)

    def test_seed_size(self):
        # the hand-curated guard had 173 names; the refs-derived seed is >800
        self.assertGreater(len(mnemonics.REFERENCE_MNEMONICS), 800)
        self.assertGreater(len(validators.INSTRUCTION_MNEMONICS), 800)
        # extras are carried-over names the refs registry does not list
        self.assertEqual(mnemonics.REFERENCE_MNEMONICS
                         & mnemonics.EXTRA_MNEMONICS, frozenset())
        self.assertEqual(len(validators.INSTRUCTION_MNEMONICS),
                         len(mnemonics.REFERENCE_MNEMONICS)
                         + len(mnemonics.EXTRA_MNEMONICS))
        # stored lower-case: _instruction_mnemonic_conflict() casefolds names
        self.assertTrue(all(name == name.lower()
                            for name in validators.INSTRUCTION_MNEMONICS))

    def test_unseeded_mnemonics_are_in_the_seed(self):
        for name in UNSEEDED_LOWER:
            self.assertIn(name, validators.INSTRUCTION_MNEMONICS, name)
        # live-verified names stay in the seed as well
        for name in ("sum", "sel"):
            self.assertIn(name, validators.INSTRUCTION_MNEMONICS, name)
            self.assertIn(name, validators.VERIFIED_INSTRUCTION_LABEL_CONFLICTS)

    def test_extras_are_not_produced_by_refs(self):
        # defensive: if a refs source starts listing an extra, move it into
        # the generated block instead of duplicating it
        self.assertEqual(mnemonics.EXTRA_MNEMONICS
                         & mnemonics.REFERENCE_MNEMONICS, frozenset())

    @unittest.skipUnless(os.path.isdir(os.path.join(ROOT, "refs")),
                         "refs/ checkout not present")
    def test_regenerating_from_refs_does_not_drift(self):
        fresh = mnemonics.enumerate_ref_mnemonics(ROOT)
        self.assertEqual(fresh, mnemonics.REFERENCE_MNEMONICS)
        for name in UNSEEDED_LOWER:
            self.assertIn(name, fresh, name)

    @unittest.skipUnless(os.path.isdir(os.path.join(ROOT, "refs")),
                         "refs/ checkout not present")
    def test_generated_block_round_trips(self):
        # the generator renders the same block for the same set, so
        # `python -m gxw3ctl.mnemonics --write` is a no-op on a clean tree
        block = mnemonics._render_block(mnemonics.REFERENCE_MNEMONICS)
        self.assertIn(mnemonics._BEGIN, block)
        self.assertIn(mnemonics._END, block)
        fresh = mnemonics.enumerate_ref_mnemonics(ROOT)
        self.assertEqual(block, mnemonics._render_block(fresh))


class NewlySeededLabelRejectionTest(unittest.TestCase):
    def test_all_lower_spellings_rejected_as_reserved_word(self):
        for name in UNSEEDED_LOWER:
            problems = validators.label_name_problems(name)
            self.assertEqual(len(problems), 1, name)
            code, message = problems[0]
            self.assertEqual(code, "reserved_word", name)
            self.assertIn("instruction mnemonic", message, name)
            self.assertIn("rename", message, name)

    def test_all_upper_spellings_rejected_as_reserved_word(self):
        for name in UNSEEDED_LOWER:
            problems = validators.label_name_problems(name.upper())
            self.assertEqual(len(problems), 1, name.upper())
            self.assertEqual(problems[0][0], "reserved_word", name.upper())
            self.assertIn("instruction mnemonic", problems[0][1], name.upper())

    def test_all_lower_pin_rows_flagged_as_fb_call_pin_mnemonic(self):
        for name in UNSEEDED_LOWER:
            findings = validators.validate_instructions(
                _fun_block(pins=("%s OUT:INT" % name, "F_Add OUT:INT")),
                kind="program")
            rows = _find(findings, "fb_call_pin_mnemonic")
            self.assertEqual(len(rows), 1, name)
            self.assertEqual(rows[0]["severity"], "error", name)
            self.assertEqual(rows[0]["object"], name)
            self.assertIn("0x1AA0", rows[0]["message"], name)
            self.assertIn("rename", rows[0]["message"], name)
            self.assertEqual(_find(findings, "fb_call_pin_row"), [], name)

    def test_all_upper_pin_rows_flagged_as_fb_call_pin_mnemonic(self):
        for name in UNSEEDED_LOWER:
            findings = validators.validate_instructions(
                _fun_block(pins=("%s OUT:INT" % name.upper(), "F_Add OUT:INT")),
                kind="program")
            rows = _find(findings, "fb_call_pin_mnemonic")
            self.assertEqual(len(rows), 1, name.upper())
            self.assertEqual(rows[0]["object"], name.upper())

    def test_authoring_rejects_newly_seeded_label_before_gx(self):
        text = authoring.read_xml(FIXTURE)[0]
        for bad in ("mean", "abs", "zone", "MEAN", "ZONE"):
            with self.assertRaises(ValueError) as ctx:
                authoring.build_import(text, {"pous": [{
                    "name": "FB_MnemFull", "pou_type": "function_block",
                    "local_labels": [{"name": bad, "data_type": "INT",
                                      "class": "VAR_OUTPUT"}],
                    "st_text": ";"}]})
            self.assertIn("instruction mnemonic", str(ctx.exception), bad)
            self.assertIn("label rejected", str(ctx.exception), bad)


class ConservativeMatchingStillHoldsTest(unittest.TestCase):
    def test_camel_case_labels_stay_accepted(self):
        for name in CAMEL_CASE_LABELS:
            self.assertEqual(validators.label_name_problems(name), [], name)
            findings = validators.validate_instructions(
                _fun_block(pins=("%s OUT:INT" % name, "F_Add OUT:INT")),
                kind="program")
            self.assertEqual(_find(findings, "fb_call_pin_mnemonic"), [], name)
            self.assertEqual(_find(findings, "fb_call_pin_row"), [], name)

    def test_live_sum_sel_stay_case_insensitive(self):
        for name in LIVE_CONFLICTS:
            problems = validators.label_name_problems(name)
            self.assertEqual(len(problems), 1, name)
            self.assertEqual(problems[0][0], "reserved_word", name)
            self.assertIn("instruction mnemonic", problems[0][1], name)
            findings = validators.validate_instructions(
                _fun_block(pins=("%s OUT:INT" % name,)),
                kind="program")
            self.assertEqual(len(_find(findings, "fb_call_pin_mnemonic")), 1,
                             name)

    def test_existing_fixture_labels_still_clean(self):
        for name in ("LampIn", "LampOut", "ProgMain", "ProgPou", "FB_E2_1",
                     "iVal", "oVal", "inA", "inB", "vOn", "vOff", "bResult",
                     "vSum", "vSel", "DIB_00"):
            self.assertEqual(validators.label_name_problems(name), [], name)

    def test_expanded_mnemonics_recognised_in_ladder_rows(self):
        # A newly seeded instruction row closes the pin section of a FUN
        # block instead of being read as a malformed pin row.
        rows = [";*;FUN BLK START", "LD TRUE", "FUNCALL F_Add",
                "inA IN:INT", "F_Add OUT:INT", "MEAN D0 D10",
                ";*;FUN BLK END", "LD SM400", "OUT M0", "END"]
        findings = validators.validate_instructions(rows, kind="program")
        self.assertEqual(_find(findings, "fb_call_pin_row"), [])
        self.assertEqual(_find(findings, "fb_call_pin_mnemonic"), [])
        self.assertEqual(_find(findings, "fb_block_marker_mismatch"), [])
        self.assertEqual(_find(findings, "fb_call_header"), [])
        # the call itself is still reported as a same-import ladder call
        self.assertTrue(_find(findings, "fb_call_in_ladder_list"))


if __name__ == "__main__":
    unittest.main()
