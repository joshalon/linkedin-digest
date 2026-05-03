"""Unit tests for the Phase 3→4 geographic-affiliation demotion logic in resolve_one.

These tests exercise the demotion gate added to scripts/sonnet_resolver.py
without making any real Sonnet calls, network requests, or telemetry I/O.

Background
----------
When Sonnet evaluates a row with ambiguity_reason=
"always_escalate_geographic_affiliation_exclusion" and returns verdict="fit",
the resolver applies a confidence threshold before passing the verdict to Opus.

Rows with fit verdicts below the confidence threshold are demoted to
ambiguous_unresolved so Opus can apply stricter re-verification. This prevents
Sonnet from unilaterally clearing a company whose funding history is ambiguous
in training data.

Threshold history
-----------------
- Original threshold: confidence < 9 (demoted 7, 8 — too strict, 84% FP rate)
- Current threshold:  confidence < 7 (only demotes 0–6; 7+ stands)

The threshold was calibrated from real production data: Sonnet verdicts of 7-8
with strong specific reasoning were empirically found to be reliable and should
not be demoted.

Test cases
----------
A  — DEMOTES: geo_affiliation reason + fit verdict + confidence 5 (below threshold)
A2 — DEMOTES: geo_affiliation reason + fit verdict + confidence 6 (below threshold)
A3 — KEEPS:   geo_affiliation reason + fit verdict + confidence 7 (at threshold — NOT demoted)
B  — KEEPS:   geo_affiliation reason + fit verdict + confidence 8 (above threshold)
B2 — KEEPS:   geo_affiliation reason + fit verdict + confidence 9 (above threshold)
C  — KEEPS:   non-geo_affiliation reason + fit verdict + confidence 5 (wrong reason)
D  — DEMOTES: geo_affiliation reason + fit verdict + confidence None (parse failure)
E  — original_sonnet_confidence preserved on demotion
"""

import json
import unittest
from unittest.mock import patch

from scripts.sonnet_resolver import resolve_one


def _fake_invocation(verdict: str, confidence, reasoning: str) -> dict:
    """Build a mock invoke_sonnet return value for the given verdict/confidence.
    Accepts None confidence to simulate a parse-failure path.
    """
    raw = json.dumps(
        {"verdict": verdict, "confidence": confidence, "reasoning": reasoning}
    )
    return {
        "raw_text": raw,
        "stderr": "",
        "latency_ms": 100,
        "exit_code": 0,
        "timed_out": False,
    }


def _fake_invocation_no_confidence(verdict: str, reasoning: str) -> dict:
    """Build a mock invoke_sonnet return value with no confidence field (absent)."""
    raw = json.dumps({"verdict": verdict, "reasoning": reasoning})
    return {
        "raw_text": raw,
        "stderr": "",
        "latency_ms": 100,
        "exit_code": 0,
        "timed_out": False,
    }


def _geo_affiliation_row() -> dict:
    """Minimal row dict with always_escalate_geographic_affiliation_exclusion reason."""
    return {
        "job_id": "test-job-001",
        "ambiguity_reason": "always_escalate_geographic_affiliation_exclusion",
        "company": "ExampleSaasCo",
        "url": "",
        "context": {},
    }


def _other_reason_row() -> dict:
    """Row with a non-geo_affiliation ambiguity reason."""
    return {
        "job_id": "test-job-002",
        "ambiguity_reason": "ai_native_gate_b_undefended_or_ambiguous",
        "company": "AcmeCo",
        "url": "",
        "context": {},
    }


class TestGeoAffiliationDemotion(unittest.TestCase):

    # ------------------------------------------------------------------
    # Test case A — DEMOTES (confidence 5, below threshold < 7)
    # ------------------------------------------------------------------
    def test_a_demotes_when_geo_affiliation_fit_confidence_5(self):
        """resolve_one must demote fit→ambiguous_unresolved when confidence=5 (<7)."""
        reasoning_text = "Company appears US-based from public information"
        fake_result = _fake_invocation("fit", 5, reasoning_text)

        with patch(
            "scripts.sonnet_resolver.invoke_sonnet", return_value=fake_result
        ):
            enriched = resolve_one(_geo_affiliation_row(), fetch_jd=False, log_path=None)

        self.assertEqual(
            enriched["verdict"],
            "ambiguous_unresolved",
            "Verdict must be demoted to ambiguous_unresolved for confidence=5",
        )
        self.assertEqual(
            enriched["confidence"],
            0,
            "Confidence must be zeroed by demotion",
        )
        self.assertEqual(
            enriched.get("fallback_applied"),
            "geo_affiliation_low_confidence_demoted",
            "fallback_applied tag must be set",
        )
        self.assertIn(
            "Company appears US-based",
            enriched["reasoning"],
            "Sonnet's original reasoning must be preserved",
        )
        self.assertTrue(
            enriched["parse_ok"],
            "parse_ok must remain True — the parse succeeded, only verdict was demoted",
        )

    # ------------------------------------------------------------------
    # Test case A2 — DEMOTES (confidence 6, below threshold < 7)
    # ------------------------------------------------------------------
    def test_a2_demotes_when_geo_affiliation_fit_confidence_6(self):
        """resolve_one must demote fit→ambiguous_unresolved when confidence=6 (<7)."""
        fake_result = _fake_invocation("fit", 6, "some reasoning")

        with patch(
            "scripts.sonnet_resolver.invoke_sonnet", return_value=fake_result
        ):
            enriched = resolve_one(_geo_affiliation_row(), fetch_jd=False, log_path=None)

        self.assertEqual(enriched["verdict"], "ambiguous_unresolved",
                         "Verdict must be demoted for confidence=6")
        self.assertEqual(enriched.get("fallback_applied"), "geo_affiliation_low_confidence_demoted")

    # ------------------------------------------------------------------
    # Test case A3 — KEEPS (confidence 7, at threshold — NOT demoted)
    # ------------------------------------------------------------------
    def test_a3_keeps_when_geo_affiliation_fit_confidence_7(self):
        """resolve_one must NOT demote when confidence=7 (threshold is < 7, exclusive)."""
        reasoning_text = "Strong evidence company is US-only with well-documented investors"
        fake_result = _fake_invocation("fit", 7, reasoning_text)

        with patch(
            "scripts.sonnet_resolver.invoke_sonnet", return_value=fake_result
        ):
            enriched = resolve_one(_geo_affiliation_row(), fetch_jd=False, log_path=None)

        self.assertEqual(
            enriched["verdict"],
            "fit",
            "Verdict must remain fit when confidence=7 (threshold is < 7)",
        )
        self.assertNotIn(
            "fallback_applied",
            enriched,
            "fallback_applied must not be set when confidence=7",
        )

    # ------------------------------------------------------------------
    # Test case B — KEEPS (confidence 8, above threshold)
    # ------------------------------------------------------------------
    def test_b_keeps_when_geo_affiliation_fit_confidence_8(self):
        """resolve_one must NOT demote when confidence=8."""
        reasoning_text = "Investor verified as US-only based on SEC filings"
        fake_result = _fake_invocation("fit", 8, reasoning_text)

        with patch(
            "scripts.sonnet_resolver.invoke_sonnet", return_value=fake_result
        ):
            enriched = resolve_one(_geo_affiliation_row(), fetch_jd=False, log_path=None)

        self.assertEqual(
            enriched["verdict"],
            "fit",
            "Verdict must remain fit when confidence=8",
        )
        self.assertNotIn(
            "fallback_applied",
            enriched,
            "fallback_applied must not be set when no demotion occurs",
        )

    # ------------------------------------------------------------------
    # Test case B2 — KEEPS (confidence 9, above threshold)
    # ------------------------------------------------------------------
    def test_b2_keeps_when_geo_affiliation_fit_confidence_9(self):
        """resolve_one must NOT demote when confidence=9."""
        reasoning_text = "Investor verified as US-only based on SEC filings"
        fake_result = _fake_invocation("fit", 9, reasoning_text)

        with patch(
            "scripts.sonnet_resolver.invoke_sonnet", return_value=fake_result
        ):
            enriched = resolve_one(_geo_affiliation_row(), fetch_jd=False, log_path=None)

        self.assertEqual(
            enriched["verdict"],
            "fit",
            "Verdict must remain fit when confidence==9",
        )
        self.assertNotIn(
            "fallback_applied",
            enriched,
            "fallback_applied must not be set when no demotion occurs",
        )
        self.assertEqual(
            enriched["reasoning"],
            reasoning_text,
            "Reasoning must be preserved unchanged",
        )

    # ------------------------------------------------------------------
    # Test case C — KEEPS (different reason, demotion must not fire)
    # ------------------------------------------------------------------
    def test_c_keeps_when_non_geo_affiliation_reason_fit_low_confidence(self):
        """resolve_one must NOT demote when ambiguity_reason is not geo_affiliation."""
        reasoning_text = "AI-native signals clearly present in JD"
        fake_result = _fake_invocation("fit", 5, reasoning_text)

        with patch(
            "scripts.sonnet_resolver.invoke_sonnet", return_value=fake_result
        ):
            enriched = resolve_one(_other_reason_row(), fetch_jd=False, log_path=None)

        self.assertEqual(
            enriched["verdict"],
            "fit",
            "Verdict must remain fit for non-geo_affiliation reason",
        )
        self.assertNotIn(
            "fallback_applied",
            enriched,
            "fallback_applied must not be set for non-geo_affiliation reason",
        )

    # ------------------------------------------------------------------
    # Test case D — DEMOTES (None confidence from parse failure)
    # ------------------------------------------------------------------
    def test_d_demotes_when_geo_affiliation_fit_confidence_none(self):
        """resolve_one must demote fit→ambiguous_unresolved when confidence is None."""
        reasoning_text = "Company seems US but confidence field missing"
        # Simulate Sonnet returning a non-parseable confidence value
        raw = json.dumps({"verdict": "fit", "confidence": "uncertain", "reasoning": reasoning_text})
        fake_result = {
            "raw_text": raw,
            "stderr": "",
            "latency_ms": 100,
            "exit_code": 0,
            "timed_out": False,
        }

        with patch(
            "scripts.sonnet_resolver.invoke_sonnet", return_value=fake_result
        ):
            enriched = resolve_one(_geo_affiliation_row(), fetch_jd=False, log_path=None)

        self.assertEqual(
            enriched["verdict"],
            "ambiguous_unresolved",
            "Verdict must be demoted on None confidence (parse failure)",
        )
        self.assertEqual(
            enriched.get("fallback_applied"),
            "parse_failure_demoted",
            "fallback_applied must be parse_failure_demoted for None confidence",
        )

    # ------------------------------------------------------------------
    # Test case E — original_sonnet_confidence preserved on demotion
    # ------------------------------------------------------------------
    def test_e_original_confidence_preserved_on_demotion(self):
        """original_sonnet_confidence must be stored in enriched record on demotion."""
        fake_result = _fake_invocation("fit", 5, "low confidence reasoning")

        with patch(
            "scripts.sonnet_resolver.invoke_sonnet", return_value=fake_result
        ):
            enriched = resolve_one(_geo_affiliation_row(), fetch_jd=False, log_path=None)

        self.assertIn(
            "original_sonnet_confidence",
            enriched,
            "original_sonnet_confidence must be present after demotion",
        )
        self.assertEqual(
            enriched["original_sonnet_confidence"],
            5,
            "original_sonnet_confidence must preserve the pre-demotion value",
        )


if __name__ == "__main__":
    unittest.main()
