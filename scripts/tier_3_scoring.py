"""
Tier 3 scoring + boost/cap stack — Phase 2C of the linkedin-digest migration.

Source of truth:
  - docs/RULE_CLASSIFICATION.md — Tier 3 section (9 DETERMINISTIC + 2 HYBRID
    + 2 JUDGMENT = 13 rules; 11 implemented here; the 2 JUDGMENT rules
    (raw_score prose and "Why" reasoning) are Opus's territory and skipped).
  - filters.yaml and RULE_CLASSIFICATION.md — Tier 3 spec (steps 6.c2 / 6.d / 6.d_ai / 6.d2 /
    score floor).
  - filters.yaml — score weights, caps, thresholds.

Order of operations (per filters.yaml and RULE_CLASSIFICATION.md step 6 and RULE_CLASSIFICATION.md
Tier 3 ordering):

  Step 1 — Cattle-call AUTO-DROP (drop_total >= 1500 OR drop_past_day >= 400)
           → Dropped(reason="cattle_call_drop")
  Step 2 — Compute base raw_score (caller-supplied; defaults to filters.yaml
           signal_weights additive base when raw_score field absent).
  Step 3 — AI-native eligibility gate (Gates A/C/D deterministic; Gate B
           hybrid: emit Ambiguous when parser flags the matched bullet as
           ambiguous-section OR multi_line=True).
  Step 4 — AI-native high-signal boost (forced 0 if gate failed).
  Step 5 — AI-native anti-signal penalty (UNIQUE matches in REQUIRED quals,
           bypasses gate).
  Step 6 — adjusted_score = clamp(raw_score + ai_boost - ai_penalty, 0..10)
  Step 7 — Apply score caps (min() across whichever fired):
             - four_plus_years cap (4)
             - cattle_call hard cap (3, no override)
             - cattle_call soft cap (5, salary-override at >=120K midpoint)
             - cattle_call trajectory-risk cap (3) — emitted as Ambiguous when
               the predicate is borderline (past_day null + email hint capped)
             - salary-undisclosed seed/Series-A cap (3)
             - salary-undisclosed high-volume cap (3)
             - customer-facing-heavy cap (4)
             - staleness  → Dropped(reason="stale")
  Step 8 — Score floor: final_score < 3 → Dropped(reason="below_score_floor")
           (INCLUSIVE: 3 surfaces).

The HYBRID rules emit `Ambiguous` records and pass the row through to the
survivors list with no score change pending Sonnet's verdict (per the
contract in the task spec). Specifically:

  - AI-native Gate B → ambiguity_reason="ai_native_gate_b_undefended_or_ambiguous"
  - Cattle-call trajectory risk → ambiguity_reason="cattle_call_trajectory_risk"

Pure stdlib + PyYAML (only filters.yaml consumption; YAML parsing happens
upstream — this module receives a dict).

Imports `JobRow`/`Dropped` from Tier 1, `Ambiguous` from Tier 2, and the
Required/Preferred parser from `parser_required_preferred`. Does NOT
modify any of those upstream modules.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from scripts.tier_1_filters import JobRow, Dropped
from scripts.tier_2_filters import Ambiguous
from scripts.parser_required_preferred import parse_required_preferred, Bullet


# ---------------------------------------------------------------------------
# Public dataclass
# ---------------------------------------------------------------------------


@dataclass
class ScoreResult:
    """Per-row Tier-3 outcome for a row that survived to the survivors list.

    `breakdown` is a dict of stable, snake_case keys usable as run-log
    columns:
      - base                       : raw_score before any deltas
      - ai_native_boost            : +int (0..4)
      - ai_native_anti_signal      : +int (penalty magnitude)
      - ai_native_high_signals     : list[str]
      - ai_native_anti_signals     : list[str]
      - adjusted_score             : raw + boost - penalty (clamped 0..10)
      - four_plus_cap              : int|None  (4 if fired)
      - cattle_call_cap            : int|None  (3 hard / 5 soft / None)
      - cattle_call_band           : "hard"|"soft"|None
      - cattle_call_total          : int|None
      - cattle_call_past_day       : int|None
      - cattle_call_harvested_from : "jd_page"|"email"|"email_card_only"|"neither"
      - salary_undisclosed_seed_cap   : int|None  (3 if fired)
      - salary_undisclosed_volume_cap : int|None  (3 if fired)
      - customer_facing_heavy_cap : int|None  (4 if fired)
      - applied_caps              : list[str] of cap names that fired
      - staleness                 : matched signal phrase | None
    """

    job_id: str
    final_score: float
    breakdown: Dict[str, Any]
    cattle_call_cap_applied: bool
    ai_native_boost_applied: bool
    eligibility_gate_passed: bool


# ---------------------------------------------------------------------------
# Helpers (mirror Tier 2 conventions)
# ---------------------------------------------------------------------------

_BARE_TOKEN_BOUNDARY = r"(?:^|[\s,.\-():/;])"
_BARE_TOKEN_BOUNDARY_END = r"(?:$|[\s,.\-():/;])"


def _bare_token_match(term: str, text: str) -> bool:
    if not term or not text:
        return False
    pat = _BARE_TOKEN_BOUNDARY + re.escape(term) + _BARE_TOKEN_BOUNDARY_END
    return re.search(pat, text, re.IGNORECASE) is not None


def _row_field(row: JobRow, name: str, default: Any = "") -> Any:
    if isinstance(row, dict):
        return row.get(name, default)
    return getattr(row, name, default)


def _job_id(row: JobRow) -> str:
    jid = _row_field(row, "job_id", None)
    if jid:
        return str(jid)
    return str(_row_field(row, "url", "") or "")


def _drop(row: JobRow, reason: str, **details: Any) -> Dropped:
    """Construct a Dropped record. Tier 1's dataclass uses
    (job_id, rule, reason, matched). We map our Tier-3 reasons to that
    shape; `matched` carries the most-discriminating detail (e.g., the
    matched cattle-call number)."""
    job_id = _job_id(row)
    matched = details.get("matched")
    if matched is None:
        # Pick a single best-effort discriminator.
        for k in ("phrase", "signal", "total", "past_day", "bullet"):
            if k in details and details[k] is not None:
                matched = str(details[k])
                break
    # Encode all detail fields into the human-readable reason string so
    # nothing is lost when Tier 1's slim Dropped is the carrier.
    extras = ", ".join(f"{k}={v!r}" for k, v in details.items() if k != "matched")
    full_reason = reason if not extras else f"{reason} ({extras})"
    try:
        return Dropped(
            job_id=job_id,
            rule=reason,
            reason=full_reason,
            matched=matched if matched is None else str(matched),
        )
    except TypeError:  # pragma: no cover — defensive for shape drift
        return Dropped(job_id=job_id, rule=reason, reason=full_reason)


def _required_bullets(jd_text: str) -> List[Bullet]:
    """Bullets classified as 'required' by the structural parser. Per
    filters.yaml and RULE_CLASSIFICATION.md:386, ambiguous-section bullets default to PREFERRED, so
    they are NOT included here."""
    if not jd_text:
        return []
    return [b for b in parse_required_preferred(jd_text) if b.section == "required"]


def _all_bullets(jd_text: str) -> List[Bullet]:
    if not jd_text:
        return []
    return parse_required_preferred(jd_text)


def _salary_low_high(row: JobRow) -> Tuple[Optional[float], Optional[float]]:
    low = _row_field(row, "salary_low", None)
    high = _row_field(row, "salary_high", None)
    if low is None and high is None:
        rng = _row_field(row, "salary_range", None)
        if isinstance(rng, dict):
            low = rng.get("low")
            high = rng.get("high")
    try:
        return (
            float(low) if low is not None else None,
            float(high) if high is not None else None,
        )
    except (TypeError, ValueError):
        return None, None


def _salary_disclosed(row: JobRow) -> bool:
    low, high = _salary_low_high(row)
    return low is not None or high is not None


def _salary_midpoint(row: JobRow) -> Optional[float]:
    low, high = _salary_low_high(row)
    if low is not None and high is not None:
        return (low + high) / 2.0
    return low if low is not None else high


def _raw_score(row: JobRow, default: float = 5.0) -> float:
    """Caller-supplied raw_score (from Sonnet's d-step prose call).
    Falls back to `default` when absent — Phase 3 will populate this."""
    rs = _row_field(row, "raw_score", None)
    if rs is None:
        return float(default)
    try:
        return float(rs)
    except (TypeError, ValueError):
        return float(default)


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _round1(x: float) -> float:
    return round(float(x), 1)


# ---------------------------------------------------------------------------
# Cattle-call signal harvest (filters.yaml and RULE_CLASSIFICATION.md:507-512 patterns A/A2/B/C/D/E)
# ---------------------------------------------------------------------------

# Pattern A: <N> Candidates who clicked apply  →  total
_CC_PATTERN_A = re.compile(
    r"(\d{1,3}(?:,\d{3})*|\d+)\s*(?:total\s+)?Candidates?\s+who\s+clicked\s+apply",
    re.IGNORECASE,
)
# Pattern A2: Candidates who clicked apply ... <N> total  (multi-line widget)
_CC_PATTERN_A2 = re.compile(
    r"Candidates?\s+who\s+clicked\s+apply[\s\S]{0,40}?(\d{1,3}(?:,\d{3})*|\d+)\s*total",
    re.IGNORECASE,
)
# Pattern B: <N> [Applicants/Candidates] in the past (24 hours|day)
_CC_PATTERN_B = re.compile(
    r"(\d{1,3}(?:,\d{3})*|\d+)\s*(?:Applicants?|Candidates?)?\s*"
    r"(?:in\s+the\s+past\s+(?:24\s+hours?|day))",
    re.IGNORECASE,
)
# Pattern C: Over <N> applicants/candidates → total (lower bound)
_CC_PATTERN_C = re.compile(
    r"Over\s+(\d+)\s+(?:applicants?|candidates?)",
    re.IGNORECASE,
)
# Pattern D: <N> applicants/people clicked|applied in the past 24
_CC_PATTERN_D = re.compile(
    r"(\d+)\s*(?:applicants?|people)\s+(?:clicked|applied)\s+in\s+the\s+past\s+24",
    re.IGNORECASE,
)
# Pattern E: <N> in the past (24 hours|day)  (no anchor word)
_CC_PATTERN_E = re.compile(
    r"(\d{1,3}(?:,\d{3})*|\d+)\s+in\s+the\s+past\s+(?:24\s+hours?|day)",
    re.IGNORECASE,
)


def _to_int(s: str) -> Optional[int]:
    try:
        return int(s.replace(",", ""))
    except (ValueError, AttributeError):
        return None


def harvest_cattle_call_signals(
    jd_body: str, email_card_hints: Optional[Dict[str, Any]] = None
) -> Tuple[Optional[int], Optional[int], str]:
    """Return (total, past_day, harvested_from). See filters.yaml and RULE_CLASSIFICATION.md:492-541.

    Override semantics: JD-page numerics override email-card hints when
    both are present.

      - "jd_page"        : at least one JD-page numeric matched
      - "email"          : only email-card values present
      - "email_card_only": JD-page WebFetch attempted but no patterns hit;
                           email-card value(s) used
      - "neither"        : both null
    """
    body = jd_body or ""
    total: Optional[int] = None
    past_day: Optional[int] = None

    # JD-page harvest. Order: A (one-line) → A2 (multi-line widget) → C (Over N).
    for pat in (_CC_PATTERN_A, _CC_PATTERN_A2):
        m = pat.search(body)
        if m:
            n = _to_int(m.group(1))
            if n is not None:
                total = n
                break
    if total is None:
        m = _CC_PATTERN_C.search(body)
        if m:
            n = _to_int(m.group(1))
            if n is not None:
                total = n
    # past_day patterns: D (anchored "applicants ... in the past 24") →
    # B (loose "<N> [applicants] in the past 24") → E (bare "<N> in the past 24").
    # Note: D and E share much of B's surface; we evaluate D first (most
    # specific), then B, then E (least specific). All three match the same
    # number when present; D is preferred because it asserts the verb
    # "clicked/applied". B is the most common LinkedIn widget phrasing.
    for pat in (_CC_PATTERN_D, _CC_PATTERN_B, _CC_PATTERN_E):
        m = pat.search(body)
        if m:
            n = _to_int(m.group(1))
            if n is not None:
                past_day = n
                break

    jd_page_hit = total is not None or past_day is not None

    # Fall back to email-card hints if JD-page yielded nothing.
    email_total = None
    email_past_day = None
    if email_card_hints:
        email_total = email_card_hints.get("applicants_hint")
        email_past_day = email_card_hints.get("past_day_hint")
        try:
            email_total = (
                int(email_total) if email_total is not None and not isinstance(email_total, str)
                else (_to_int(str(email_total)) if email_total is not None else None)
            )
        except (TypeError, ValueError):
            email_total = None
        try:
            email_past_day = (
                int(email_past_day)
                if email_past_day is not None and not isinstance(email_past_day, str)
                else (_to_int(str(email_past_day)) if email_past_day is not None else None)
            )
        except (TypeError, ValueError):
            email_past_day = None

    if jd_page_hit:
        # JD-page wins. Prefer JD-page values; only fill missing dimensions
        # from email-card if they aren't on the JD page.
        if total is None and email_total is not None:
            total = email_total
        if past_day is None and email_past_day is not None:
            past_day = email_past_day
        return total, past_day, "jd_page"

    # No JD-page hits.
    if email_total is not None or email_past_day is not None:
        # Distinguish "WebFetch attempted but no pattern matched" (email_card_only)
        # from "no JD body fetched at all" (email).  We treat a non-empty
        # jd_body as evidence of an attempted WebFetch.
        return (
            email_total,
            email_past_day,
            "email_card_only" if body.strip() else "email",
        )
    return None, None, "neither"


# ---------------------------------------------------------------------------
# Eligibility gate (Gate A deterministic; Gate B hybrid; Gates C/D defensive)
# ---------------------------------------------------------------------------


def _eligibility_gate(
    row: JobRow, jd_body: str, cfg: dict
) -> Tuple[bool, Optional[str], Optional[str], Optional[Ambiguous]]:
    """Return (gate_passed, reason, detail, ambiguous_or_None).

    `gate_passed=False` means the boost is suppressed (penalty still applies
    per spec). The `ambiguous_or_None` slot is non-None when Gate B's
    HYBRID predicate fires (parser flags the framework-bullet as
    ambiguous-section OR multi_line=True).
    """
    eg = (
        (cfg.get("tier_3_scoring", {}) or {})
        .get("ai_native_signals", {})
        .get("eligibility_gate", {})
    ) or {}
    founder_phrases = [p.lower() for p in eg.get("founder_required_phrases", [])]
    framework_phrases = [p.lower() for p in eg.get("undefended_framework_required_phrases", [])]

    defensible = [
        d.lower()
        for d in (
            (cfg.get("tier_2_auto_drop", {}) or {}).get("defensible_languages", []) or []
        )
    ]
    senior_terms = [
        t
        for t in (
            (cfg.get("tier_2_auto_drop", {}) or {}).get("senior_title_skip_terms", []) or []
        )
    ]
    six_plus = [
        p.lower()
        for p in (
            (cfg.get("tier_2_auto_drop", {}) or {}).get("six_plus_years_phrases", []) or []
        )
    ]

    bullets = _all_bullets(jd_body)
    required = [b for b in bullets if b.section == "required"]

    # Gate A — founder phrase in REQUIRED.
    for b in required:
        bl = b.text.lower()
        for phrase in founder_phrases:
            if phrase and phrase in bl:
                return False, "founder_required", phrase, None

    # Gate B — undefended framework in REQUIRED, no defensible OR-alt.
    for b in required:
        bl = b.text.lower()
        for phrase in framework_phrases:
            if not phrase or phrase not in bl:
                continue
            # OR-alternative escape (mirrors TypeScript pattern from Tier 2).
            has_or_alt = False
            connectors = (" or ", " / ", " and/or ", "/")
            for conn in connectors:
                if conn not in bl:
                    continue
                # Same-bullet defensible-language presence is sufficient
                # signal of an OR-alt construction per spec wording.
                for lang in defensible:
                    if lang and lang in bl:
                        has_or_alt = True
                        break
                if has_or_alt:
                    break
            if has_or_alt:
                continue  # gate does not fire
            # HYBRID: ambiguous-section OR multi_line → escalate
            if b.multi_line or b.section == "ambiguous":
                amb = Ambiguous(
                    job_id=_job_id(row),
                    rule="ai_native_eligibility_gate",
                    ambiguity_reason="ai_native_gate_b_undefended_or_ambiguous",
                    context={
                        "framework": phrase,
                        "bullet": b.text,
                        "multi_line": b.multi_line,
                        "section": b.section,
                    },
                )
                # Conservative default: gate fails on ambiguity (suppress
                # boost; role still surfaces) per RULE_CLASSIFICATION.md
                # ai_native_eligibility_gate "Default on timeout".
                return False, "undefended_framework_required", phrase, amb
            return False, "undefended_framework_required", phrase, None

    # Gate C — defensive 6+ years check (should have dropped at Tier 2).
    for b in required:
        bl = b.text.lower()
        for phrase in six_plus:
            if phrase and phrase in bl:
                return False, "six_plus_years_in_required", phrase, None

    # Gate D — defensive senior-title check.
    title = _row_field(row, "title", "") or ""
    for term in senior_terms:
        if _bare_token_match(term, title):
            return False, "senior_title", term, None

    return True, None, None, None


# ---------------------------------------------------------------------------
# AI-native boost / penalty
# ---------------------------------------------------------------------------


def _ai_boost(jd_body: str, cfg: dict) -> Tuple[int, List[str]]:
    """Step 1 boost: count UNIQUE high_signal_phrases in entire JD body.
    Returns (boost_value, matched_phrases). boost = min(4, unique * 2)."""
    if not jd_body:
        return 0, []
    phrases = (
        (cfg.get("tier_3_scoring", {}) or {})
        .get("ai_native_signals", {})
        .get("high_signal_phrases", [])
    ) or []
    body_lc = jd_body.lower()
    matched = sorted({p for p in phrases if p and p.lower() in body_lc})
    return min(4, len(matched) * 2), matched


def _ai_penalty(jd_body: str, cfg: dict) -> Tuple[int, List[str]]:
    """Step 2 penalty: UNIQUE anti_signal_phrases in REQUIRED bullets only.
    No cap. Returns (penalty_value, matched_phrases)."""
    phrases = (
        (cfg.get("tier_3_scoring", {}) or {})
        .get("ai_native_signals", {})
        .get("anti_signal_phrases", [])
    ) or []
    if not phrases:
        return 0, []
    required = _required_bullets(jd_body)
    if not required:
        return 0, []
    haystack = "\n".join(b.text for b in required).lower()
    matched = sorted({p for p in phrases if p and p.lower() in haystack})
    return len(matched) * 3, matched


# ---------------------------------------------------------------------------
# Cap predicates
# ---------------------------------------------------------------------------


def _four_plus_cap(jd_body: str, cfg: dict) -> Optional[int]:
    """four_plus_years cap (cap=4) — filters.yaml and RULE_CLASSIFICATION.md:636-637."""
    phrases = (
        (cfg.get("score_caps", {}) or {}).get("four_plus_years_phrases", []) or []
    )
    required = _required_bullets(jd_body)
    for b in required:
        bl = b.text.lower()
        for phrase in phrases:
            if phrase and phrase.lower() in bl:
                return 4
    return None


def _cattle_call_caps(
    total: Optional[int],
    past_day: Optional[int],
    salary_midpoint: Optional[float],
    cfg: dict,
) -> Tuple[Optional[int], Optional[str]]:
    """Cattle-call HARD/SOFT caps. Returns (cap_value, band_name).

    - HARD: total>=hard_total (800) or past_day>=hard_past_day (200) → cap=3.
    - SOFT: total>=soft_total (300) or past_day>=soft_past_day (75) →
            cap=5 unless salary midpoint >= salary_override_midpoint ($120K).
    Order: HARD wins over SOFT.
    """
    th = (cfg.get("score_caps", {}) or {}).get("cattle_call_thresholds", {}) or {}
    hard_total = th.get("hard_total", 800)
    hard_past_day = th.get("hard_past_day", 200)
    soft_total = th.get("soft_total", 300)
    soft_past_day = th.get("soft_past_day", 75)
    override_mid = th.get("salary_override_midpoint", 120000)

    total_v = total or 0
    past_v = past_day or 0
    if total_v >= hard_total or past_v >= hard_past_day:
        return 3, "hard"
    if total_v >= soft_total or past_v >= soft_past_day:
        if salary_midpoint is not None and salary_midpoint >= override_mid:
            return None, None
        return 5, "soft"
    return None, None


def _trajectory_risk_predicate(
    total: Optional[int],
    past_day: Optional[int],
    email_card_hints: Optional[Dict[str, Any]],
) -> bool:
    """filters.yaml and RULE_CLASSIFICATION.md:565-580. Fires when past_day is null AND either
    total>=800 OR the email card past_day_hint was capped ('Over 100' /
    '100+') without a precise number."""
    if past_day is not None:
        return False
    if total is not None and total >= 800:
        return True
    if email_card_hints:
        hint = email_card_hints.get("past_day_hint")
        if isinstance(hint, str):
            h = hint.strip().lower()
            if "+" in h or h.startswith("over"):
                return True
    return False


def _salary_undisclosed_caps(
    row: JobRow, jd_body: str, total: Optional[int], cfg: dict
) -> Tuple[Optional[int], Optional[int], List[str]]:
    """Returns (seed_cap, volume_cap, matched_seed_phrases). Skipped entirely
    when salary is disclosed."""
    if _salary_disclosed(row):
        return None, None, []
    block = (
        (cfg.get("tier_3_scoring", {}) or {}).get("salary_undisclosed_risk_caps", {}) or {}
    )
    cap_score = int(block.get("cap_score", 3))
    seed_phrases = block.get("seed_or_series_a_signals", []) or []
    high_thresh = int(block.get("high_applicant_threshold", 300))

    seed_cap: Optional[int] = None
    matched_seed: List[str] = []
    if jd_body:
        body_lc = jd_body.lower()
        matched_seed = sorted({p for p in seed_phrases if p and p.lower() in body_lc})
        if matched_seed:
            seed_cap = cap_score

    volume_cap: Optional[int] = None
    if total is not None and total >= high_thresh:
        volume_cap = cap_score

    return seed_cap, volume_cap, matched_seed


def _customer_facing_heavy_cap(jd_body: str, cfg: dict) -> Tuple[Optional[int], List[str]]:
    """filters.yaml and RULE_CLASSIFICATION.md:715-746. UNIQUE matches across the whole JD body;
    cap=4 when count>=threshold."""
    block = (
        (cfg.get("tier_3_scoring", {}) or {}).get("customer_facing_heavy_signals", {}) or {}
    )
    threshold = int(block.get("threshold", 3))
    phrases = block.get("signal_phrases", []) or []
    if not jd_body or not phrases:
        return None, []
    body_lc = jd_body.lower()
    matched = sorted({p for p in phrases if p and p.lower() in body_lc})
    if len(matched) >= threshold:
        return 4, matched
    return None, matched


def _staleness(jd_body: str, cfg: dict) -> Optional[str]:
    sigs = cfg.get("staleness_signals", []) or []
    if not jd_body:
        return None
    body_lc = jd_body.lower()
    for s in sigs:
        if s and s.lower() in body_lc:
            return s
    return None


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def score_tier_3(
    rows: List[JobRow],
    jd_texts: Dict[str, str],
    cfg: dict,
) -> Tuple[List[ScoreResult], List[Dropped], List[Ambiguous]]:
    """Score Tier-3-eligible rows.

    Args:
        rows: Tier-2 survivors.
        jd_texts: dict job_id -> JD body. Caller (pipeline.py) is
            responsible for fetching via scripts.web_fetch.fetch_jd_text.
            Optionally maps job_id -> dict({"text": str, "email_card_hints": dict})
            for trajectory-risk inputs; a bare str is also accepted.
        cfg: Parsed filters.yaml dict.

    Returns:
        (scored_above_floor, dropped, ambiguous).
        - scored_above_floor: ScoreResult for survivors whose final_score
          >= score_floor_minimum (3) (INCLUSIVE).
        - dropped: Dropped records for cattle_call_drop, stale, and
          below_score_floor.
        - ambiguous: Ambiguous records emitted by HYBRID rules
          (ai_native_gate_b, cattle_call_trajectory_risk).
    """
    score_floor = int(
        ((cfg.get("tier_3_scoring", {}) or {}).get("score_floor_minimum", 3))
    )

    th = (cfg.get("score_caps", {}) or {}).get("cattle_call_thresholds", {}) or {}
    drop_total = int(th.get("drop_total", 1500))
    drop_past_day = int(th.get("drop_past_day", 400))

    scored: List[ScoreResult] = []
    dropped: List[Dropped] = []
    ambiguous: List[Ambiguous] = []

    for row in rows:
        job_id = _job_id(row)
        slot = jd_texts.get(job_id)
        email_card_hints: Optional[Dict[str, Any]] = None
        if isinstance(slot, dict):
            jd_body = slot.get("text") or slot.get("jd_body") or ""
            email_card_hints = slot.get("email_card_hints")
        else:
            jd_body = slot or ""

        # Staleness gate (Tier 3 step 6.b).
        stale_signal = _staleness(jd_body, cfg)
        if stale_signal:
            dropped.append(_drop(row, reason="stale", signal=stale_signal))
            continue

        # Step 1: cattle-call AUTO-DROP (Tier 2-style drop emitted from Tier 3).
        total, past_day, harvested_from = harvest_cattle_call_signals(
            jd_body, email_card_hints
        )
        if (total is not None and total >= drop_total) or (
            past_day is not None and past_day >= drop_past_day
        ):
            dropped.append(
                _drop(
                    row,
                    reason="cattle_call_drop",
                    total=total,
                    past_day=past_day,
                    harvested_from=harvested_from,
                )
            )
            continue

        # Step 2: base raw_score.
        raw = _raw_score(row)

        # Step 3: AI-native eligibility gate.
        gate_passed, gate_reason, gate_detail, gate_amb = _eligibility_gate(
            row, jd_body, cfg
        )
        if gate_amb is not None:
            ambiguous.append(gate_amb)

        # Step 4: AI-native boost (forced 0 if gate failed).
        boost_value, high_matched = _ai_boost(jd_body, cfg)
        if not gate_passed:
            boost_value = 0
        ai_native_boost_applied = boost_value > 0

        # Step 5: AI-native anti-signal penalty (bypasses gate).
        penalty_value, anti_matched = _ai_penalty(jd_body, cfg)

        # Step 6: adjusted_score = clamp(raw + boost - penalty, 0..10).
        adjusted = _clamp(raw + boost_value - penalty_value, 0.0, 10.0)

        # Step 7: caps.
        applied_caps: List[str] = []
        cap_floor: float = 10.0  # min cap; start at "no cap"

        four_cap = _four_plus_cap(jd_body, cfg)
        if four_cap is not None:
            applied_caps.append("four_plus_years")
            cap_floor = min(cap_floor, four_cap)

        salary_mid = _salary_midpoint(row)
        cc_cap, cc_band = _cattle_call_caps(total, past_day, salary_mid, cfg)
        if cc_cap is not None:
            applied_caps.append(f"cattle_call_{cc_band}")
            cap_floor = min(cap_floor, cc_cap)

        # Trajectory-risk: HYBRID — emit Ambiguous, do NOT apply
        # deterministically. Per the task spec ("HYBRID rules emit
        # `Ambiguous`; do not decide them deterministically; pass through to
        # survivors with no score change pending Sonnet's verdict").
        if _trajectory_risk_predicate(total, past_day, email_card_hints):
            ambiguous.append(
                Ambiguous(
                    job_id=job_id,
                    rule="cattle_call_trajectory_risk",
                    ambiguity_reason="cattle_call_trajectory_risk",
                    context={
                        "total": total,
                        "past_day": past_day,
                        "email_hint": (
                            email_card_hints.get("past_day_hint")
                            if email_card_hints
                            else None
                        ),
                        "harvested_from": harvested_from,
                    },
                )
            )

        seed_cap, volume_cap, seed_matched = _salary_undisclosed_caps(
            row, jd_body, total, cfg
        )
        if seed_cap is not None:
            applied_caps.append("salary_undisclosed_seed")
            cap_floor = min(cap_floor, seed_cap)
        if volume_cap is not None:
            applied_caps.append("salary_undisclosed_volume")
            cap_floor = min(cap_floor, volume_cap)

        cfh_cap, cfh_matched = _customer_facing_heavy_cap(jd_body, cfg)
        if cfh_cap is not None:
            applied_caps.append("customer_facing_heavy")
            cap_floor = min(cap_floor, cfh_cap)

        final_score = _round1(_clamp(min(adjusted, cap_floor), 0.0, 10.0))

        breakdown: Dict[str, Any] = {
            "base": _round1(raw),
            "ai_native_boost": boost_value,
            "ai_native_anti_signal": penalty_value,
            "ai_native_high_signals": high_matched,
            "ai_native_anti_signals": anti_matched,
            "ai_native_eligibility_gate_failed": (not gate_passed),
            "ai_native_eligibility_gate_reason": gate_reason,
            "ai_native_eligibility_gate_detail": gate_detail,
            "adjusted_score": _round1(adjusted),
            "four_plus_cap": four_cap,
            "cattle_call_cap": cc_cap,
            "cattle_call_band": cc_band,
            "cattle_call_total": total,
            "cattle_call_past_day": past_day,
            "cattle_call_harvested_from": harvested_from,
            "salary_undisclosed_seed_cap": seed_cap,
            "salary_undisclosed_seed_phrases": seed_matched,
            "salary_undisclosed_volume_cap": volume_cap,
            "customer_facing_heavy_cap": cfh_cap,
            "customer_facing_heavy_signals": cfh_matched,
            "applied_caps": applied_caps,
            "staleness": None,  # already handled above; kept for schema stability
        }

        # Step 8: score floor (INCLUSIVE — final_score == 3 surfaces).
        if final_score < score_floor:
            dropped.append(
                _drop(
                    row,
                    reason="below_score_floor",
                    raw_score_before_caps=_round1(raw),
                    final_score_before_floor=final_score,
                    applied_caps=applied_caps,
                )
            )
            continue

        scored.append(
            ScoreResult(
                job_id=job_id,
                final_score=final_score,
                breakdown=breakdown,
                cattle_call_cap_applied=cc_cap is not None,
                ai_native_boost_applied=ai_native_boost_applied,
                eligibility_gate_passed=gate_passed,
            )
        )

    return scored, dropped, ambiguous


# ---------------------------------------------------------------------------
# Self-tests — run with: `python3 scripts/tier_3_scoring.py`
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    passed = 0
    failed = 0

    def _assert(cond: bool, label: str):
        global passed, failed
        if cond:
            passed += 1
            print(f"  PASS: {label}")
        else:
            failed += 1
            print(f"  FAIL: {label}")

    # Minimal cfg mirroring filters.yaml's relevant sections.
    cfg = {
        "staleness_signals": [
            "no longer accepting applications",
            "this position has been filled",
        ],
        "score_caps": {
            "four_plus_years_phrases": [
                "4+ years",
                "4 or more years",
                "minimum 4 years",
                "at least 4 years",
            ],
            "cattle_call_thresholds": {
                "soft_total": 300,
                "soft_past_day": 75,
                "salary_override_midpoint": 120000,
                "hard_total": 800,
                "hard_past_day": 200,
                "drop_total": 1500,
                "drop_past_day": 400,
            },
        },
        "tier_2_auto_drop": {
            "defensible_languages": ["Python", "Go", "Golang", "C#", "Rust"],
            "senior_title_skip_terms": [
                "Architect",
                "Staff",
                "Principal",
                "Director",
                "VP",
                "Head of",
                "Lead Engineer",
                "Tech Lead",
            ],
            "six_plus_years_phrases": [
                "6+ years",
                "7+ years",
                "8+ years",
                "around 8 years",
            ],
        },
        "tier_3_scoring": {
            "ai_native_signals": {
                "high_signal_phrases": [
                    "Claude Code",
                    "Cursor",
                    "MCP server",
                    "agentic workflows",
                    "AI-native",
                    "Forward Deployed Engineer",
                ],
                "anti_signal_phrases": [
                    "implement RAG pipelines from scratch",
                    "transformer architecture",
                    "model fine-tuning",
                ],
                "eligibility_gate": {
                    "founder_required_phrases": [
                        "founded a business",
                        "co-founder",
                    ],
                    "undefended_framework_required_phrases": [
                        "Ruby on Rails",
                        "Django",
                        "Elixir",
                    ],
                },
            },
            "salary_undisclosed_risk_caps": {
                "cap_score": 3,
                "seed_or_series_a_signals": [
                    "seed-stage",
                    "Series A",
                    "founding engineer",
                ],
                "high_applicant_threshold": 300,
            },
            "customer_facing_heavy_signals": {
                "threshold": 3,
                "signal_phrases": [
                    "manage customer relationships",
                    "stakeholder management",
                    "trusted advisor",
                    "run training sessions",
                    "running customer demos",
                ],
            },
            "score_floor_minimum": 3,
        },
    }

    # ----- Test 1: clean AI-native role passes Gate A and gets the boost -----
    jd_clean_ai = """
About the role
We use Claude Code daily and ship with Cursor.

Required Qualifications:
- 3 years of Python experience
- Strong communication

Preferred Qualifications:
- Familiarity with agentic workflows
"""
    row1 = JobRow(
        job_id="t1",
        title="AI Product Manager",
        company="OK Co",
        location="Remote",
        workplace_type="fully_remote",
        url="https://x/1",
        salary_low=110000,
        salary_high=140000,
    )
    # Inject raw_score=6 via attribute pre-set; raw is read by _raw_score.
    setattr(row1, "raw_score", 6)
    scored, drops, ambs = score_tier_3([row1], {"t1": jd_clean_ai}, cfg)
    _assert(len(scored) == 1, "test1: one survivor")
    _assert(len(drops) == 0, "test1: no drops")
    sr1 = scored[0]
    _assert(sr1.eligibility_gate_passed is True, "test1: Gate A passed")
    _assert(sr1.ai_native_boost_applied is True, "test1: boost applied")
    _assert(
        sr1.breakdown["ai_native_boost"] == 4,
        f"test1: boost == 4 (got {sr1.breakdown['ai_native_boost']})",
    )
    _assert(
        sr1.final_score == 10.0,
        f"test1: final_score 10.0 after +4 boost on raw 6 (got {sr1.final_score})",
    )

    # ----- Test 2: 6-year-required role hits the four_plus cap (via parser) -----
    # Per spec, six_plus would have dropped at Tier 2; here we use a 4+
    # year role with NO six_plus phrases to exercise the four_plus cap.
    jd_4plus = """
Required Qualifications:
- 4+ years of Python experience required
- Strong written communication

Preferred Qualifications:
- AWS familiarity
"""
    row2 = JobRow(
        job_id="t2",
        title="Senior Operations Analyst",
        company="OK Co",
        location="Remote",
        workplace_type="fully_remote",
        url="https://x/2",
        salary_low=95000,
        salary_high=115000,
    )
    setattr(row2, "raw_score", 7)  # raw 7, four_plus cap=4 → final 4
    scored, drops, ambs = score_tier_3([row2], {"t2": jd_4plus}, cfg)
    _assert(len(scored) == 1, "test2: one survivor")
    sr2 = scored[0]
    _assert(
        "four_plus_years" in sr2.breakdown["applied_caps"],
        "test2: four_plus_years cap fired",
    )
    _assert(
        sr2.final_score == 4.0,
        f"test2: final_score capped at 4.0 (got {sr2.final_score})",
    )

    # ----- Test 3: cattle-call hard cap (200 past_day) -----
    jd_cattle = """
Some intro paragraph about a great company.
We are hiring.

Candidates who clicked apply
500    total
220    in the past day

Required Qualifications:
- Curiosity and 2 years of experience
"""
    row3 = JobRow(
        job_id="t3",
        title="Operations Analyst",
        company="OK Co",
        location="Remote",
        workplace_type="fully_remote",
        url="https://x/3",
        salary_low=90000,
        salary_high=110000,
    )
    setattr(row3, "raw_score", 7)
    scored, drops, ambs = score_tier_3([row3], {"t3": jd_cattle}, cfg)
    _assert(len(scored) == 1, "test3: one survivor (200+ past_day caps, doesn't drop)")
    sr3 = scored[0]
    _assert(
        sr3.breakdown["cattle_call_band"] == "hard",
        f"test3: hard band (got {sr3.breakdown['cattle_call_band']})",
    )
    _assert(
        sr3.cattle_call_cap_applied is True, "test3: cattle_call_cap_applied=True"
    )
    _assert(
        sr3.final_score == 3.0,
        f"test3: final_score capped at 3 (got {sr3.final_score})",
    )

    # ----- Test 4: score-floor drop fires for low-scoring role -----
    jd_floor = """
Required Qualifications:
- 4+ years of experience required

Preferred:
- Bonus skill
"""
    row4 = JobRow(
        job_id="t4",
        title="Operations Analyst",
        company="OK Co",
        location="Remote",
        workplace_type="fully_remote",
        url="https://x/4",
        salary_low=90000,
        salary_high=110000,
    )
    setattr(row4, "raw_score", 2)  # raw 2 → no cap binds, floor drops it
    scored, drops, ambs = score_tier_3([row4], {"t4": jd_floor}, cfg)
    _assert(len(scored) == 0, "test4: no survivors (below score floor)")
    _assert(
        any(d.rule == "below_score_floor" for d in drops),
        "test4: below_score_floor drop fired",
    )

    # ----- Test 5: cattle-call AUTO-DROP for >=1500 total -----
    jd_drop = """
Candidates who clicked apply
1700    total
50    in the past day

Required Qualifications:
- 2 years of any experience
"""
    row5 = JobRow(
        job_id="t5",
        title="Operations Analyst",
        company="OK Co",
        location="Remote",
        workplace_type="fully_remote",
        url="https://x/5",
        salary_low=90000,
        salary_high=110000,
    )
    setattr(row5, "raw_score", 7)
    scored, drops, ambs = score_tier_3([row5], {"t5": jd_drop}, cfg)
    _assert(len(scored) == 0, "test5: cattle_call_drop yields no survivor")
    _assert(
        any(d.rule == "cattle_call_drop" for d in drops),
        "test5: cattle_call_drop reason emitted",
    )

    # ----- Test 6: trajectory-risk Ambiguous emitted -----
    jd_traj = """
Over 900 applicants

Required Qualifications:
- 2 years of any experience
"""
    row6 = JobRow(
        job_id="t6",
        title="Operations Analyst",
        company="OK Co",
        location="Remote",
        workplace_type="fully_remote",
        url="https://x/6",
        salary_low=90000,
        salary_high=110000,
    )
    setattr(row6, "raw_score", 6)
    scored, drops, ambs = score_tier_3([row6], {"t6": jd_traj}, cfg)
    _assert(
        any(a.ambiguity_reason == "cattle_call_trajectory_risk" for a in ambs),
        "test6: trajectory_risk Ambiguous emitted (past_day null + total>=800)",
    )

    print()
    print(f"Total: {passed} passed, {failed} failed")
    if failed:
        raise SystemExit(1)
