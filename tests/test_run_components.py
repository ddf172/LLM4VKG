"""Offline unit tests for the issue-#13 harness (no network, no keys).

Covers the audit findings on the Jev comparison harness:
  - finding 8: Matcher._coerce_result (run_components.py) is the single gate
    for every LLM/Jev answer and was previously untested.
  - finding 7: build() IS main()'s retriever->matcher->namer composition, so
    the wiring test can finally fail when that wiring breaks.
  - finding 10: the Jev cost constant and the percentile formula must have
    exactly one source (run_components.py) - no local duplicates.

Run from the repo root:
    python3 -m unittest discover -s tests -v
"""
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import run_components as rc  # noqa: E402


def fake_llm(prompt):
    """Stand-in LLM callable; only its identity is asserted."""
    return {"label": "mismatched", "target_concept": None}


class TestCoerceResult(unittest.TestCase):
    """_coerce_result validates every LLM-style {"label", "target_concept"}
    answer against the chain contract before it goes downstream."""

    TARGETS = ["Student", "Teacher", "Person"]

    def test_label_case_insensitive_target_canonicalised(self):
        r = rc.Matcher._coerce_result(
            {"label": " Highly Matching ", "target_concept": "student"},
            self.TARGETS)
        self.assertEqual(r["label"], "highly matching")
        self.assertEqual(r["target_concept"], "Student")

    def test_none_null_and_garbage_targets_become_no_target(self):
        # "None"/"null" are the prompt's own 'all mismatched' markers;
        # non-strings must not slip through either
        for bad in ("None", "null", None, 42):
            r = rc.Matcher._coerce_result(
                {"label": "highly matching", "target_concept": bad},
                self.TARGETS)
            self.assertEqual(r["label"], "mismatched", f"target={bad!r}")
            self.assertIsNone(r["target_concept"])

    def test_hallucinated_target_rejected(self):
        # a concept outside the candidate list violates the chain contract;
        # it must be demoted, never fed downstream
        r = rc.Matcher._coerce_result(
            {"label": "highly matching", "target_concept": "Ghost"},
            self.TARGETS)
        self.assertEqual(r["label"], "mismatched")
        self.assertIsNone(r["target_concept"])

    def test_mismatched_with_target_clears_target(self):
        r = rc.Matcher._coerce_result(
            {"label": "mismatched", "target_concept": "Teacher"},
            self.TARGETS)
        self.assertEqual(r["label"], "mismatched")
        self.assertIsNone(r["target_concept"])

    def test_unknown_label_demotes_and_target_survives_only_if_consistent(self):
        # unknown label -> mismatched; the mismatched+target rule then
        # clears the target, so a demoted answer can never keep a name
        r = rc.Matcher._coerce_result(
            {"label": "great match", "target_concept": "Person"},
            self.TARGETS)
        self.assertEqual(r["label"], "mismatched")
        self.assertIsNone(r["target_concept"])

    def test_valid_moderate_answer_passes_through(self):
        r = rc.Matcher._coerce_result(
            {"label": "moderately matching", "target_concept": "Person"},
            self.TARGETS)
        self.assertEqual(r["label"], "moderately matching")
        self.assertEqual(r["target_concept"], "Person")


class TestBuildWiring(unittest.TestCase):
    """build() is the ACTUAL composition main() uses - test it, don't
    re-invent it (the old hand-built wiring check could not fail)."""

    def test_jev_wiring(self):
        retriever, matcher, namer = rc.build(jev=True, llm=fake_llm)
        self.assertIsInstance(retriever, rc.Retriever)
        self.assertIsInstance(matcher, rc.JevMatcher)
        # the Jev matcher must NOT carry the LLM chain...
        self.assertIsNone(matcher._llm)
        # ...but the namer stays LLM-driven (Jev cannot generate names)
        self.assertIs(namer._llm, fake_llm)

    def test_llm_wiring(self):
        retriever, matcher, namer = rc.build(jev=False, llm=fake_llm)
        self.assertIsInstance(matcher, rc.Matcher)
        self.assertNotIsInstance(matcher, rc.JevMatcher)
        self.assertIs(matcher._llm, fake_llm)
        self.assertIs(namer._llm, fake_llm)

    def test_jev_wiring_needs_no_key_at_construction(self):
        # construction must not touch the network or demand a key; a missing
        # TYPESAFE_API_KEY only matters at invoke() time
        _r, matcher, _n = rc.build(jev=True)
        self.assertIsInstance(matcher, rc.JevMatcher)


class TestSharedHelpers(unittest.TestCase):
    """One source of truth for the cost constant and the percentile (audit
    finding 10): the three scripts must import, not re-define."""

    def test_pct_single_formula(self):
        self.assertTrue(math.isnan(rc.pct([], 50)))
        self.assertEqual(rc.pct([5], 50), 5)
        self.assertEqual(rc.pct([10, 20, 30, 40], 95), 40)
        # nearest-rank: round(0.5 * 3) = round(1.5) = 2 (banker's) -> vals[2]
        self.assertEqual(rc.pct([40, 10, 30, 20], 50), 30)

    def test_no_local_duplicates_in_scripts(self):
        for name in ("jev_test.py", "jev_benchmark.py", "jev_test_v2.py"):
            text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
            self.assertNotIn("def pct(", text,
                             f"{name} re-defines the percentile")
            self.assertNotIn("= 0.042", text,
                             f"{name} re-hardcodes the Jev cost constant")


if __name__ == "__main__":
    unittest.main(verbosity=2)