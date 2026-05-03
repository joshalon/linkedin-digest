"""
Tier 2 soft filters — Phase 2B of the linkedin-digest pipeline migration.

Source of truth:
  - docs/RULE_CLASSIFICATION.md (Tier 2 section)
  - filters.yaml

Three rule classes per RULE_CLASSIFICATION.md conventions:

  DETERMINISTIC -> drop the row outright with a stable reason string.
  HYBRID        -> deterministic core decides the unambiguous path; borderline
                   cases emit an `Ambiguous` marker for the Sonnet resolver
                   (Phase 3) per each rule's "Escalation trigger" predicate.
  JUDGMENT      -> always emit `Ambiguous` (geo_affiliation, role-mismatch,
                   forbidden_claims). Pipeline does NOT decide here.

Public entry point: `apply_tier_2(rows, cfg)`.

Stdlib + PyYAML only. Imports `JobRow`/`Dropped` from Phase 2A's
`scripts.tier_1_filters` and `parse_required_preferred`/`Bullet` from
Phase 2C's `scripts.parser_required_preferred`. Phase 2B does NOT
implement either.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# ---- Phase 2A and Phase 2C imports ----------------------------------------
# Tier 1 (Phase 2A) owns JobRow/Dropped.  Tier 2 must NOT redefine them.
from scripts.tier_1_filters import JobRow, Dropped  # noqa: F401  (re-exported)

# Required-vs-Preferred parser (Phase 2C — not implemented here).
from scripts.parser_required_preferred import parse_required_preferred, Bullet  # noqa: F401


# ---------------------------------------------------------------------------
# Ambiguous marker — emitted by HYBRID escalation triggers and JUDGMENT rules.
# Consumed by Phase 3's Sonnet resolver. `ambiguity_reason` is a stable
# snake_case identifier (NOT free-text); Phase 3 dispatches on it.
# ---------------------------------------------------------------------------

@dataclass
class Ambiguous:
    job_id: str
    rule: str
    ambiguity_reason: str
    context: Dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Utility helpers — kept tight; everything is stdlib regex/substring.
# ---------------------------------------------------------------------------

# Bare-token boundary set per daily_prompt.md:184 / RULE_CLASSIFICATION.md.
# Bounded by start-of-string, end-of-string, whitespace, or one of:
#   , . - ( ) : / ;
_BARE_TOKEN_BOUNDARY = r"(?:^|[\s,.\-():/;])"
_BARE_TOKEN_BOUNDARY_END = r"(?:$|[\s,.\-():/;])"


def _bare_token_match(term: str, text: str) -> bool:
    """Case-insensitive bare-token match of `term` in `text`.

    Term must be bounded by start/end of string, whitespace, or one of
    `,` `.` `-` `(` `)` `:` `/` `;`.  Multi-word terms require the entire
    phrase to appear bare-token.
    """
    if not term or not text:
        return False
    pat = _BARE_TOKEN_BOUNDARY + re.escape(term) + _BARE_TOKEN_BOUNDARY_END
    return re.search(pat, text, re.IGNORECASE) is not None


def _bare_token_match_any(terms: List[str], text: str) -> Optional[str]:
    """Return the first term that bare-token matches in `text`, else None."""
    for t in terms:
        if _bare_token_match(t, text):
            return t
    return None


def _substr_ci(needle: str, haystack: str) -> bool:
    return bool(needle) and bool(haystack) and needle.lower() in haystack.lower()


def _unique_substring_matches(phrases: List[str], text: str) -> List[str]:
    """Return the de-duplicated set of phrases (case-insensitive) found in text."""
    if not text:
        return []
    text_lower = text.lower()
    return sorted({p for p in phrases if p.lower() in text_lower})


def _row_field(row: JobRow, name: str, default: Any = "") -> Any:
    """Read a field from a JobRow regardless of dict-vs-dataclass shape.

    Phase 2A's JobRow may be a dataclass or a dict; tier-2 stays agnostic.
    """
    if isinstance(row, dict):
        return row.get(name, default)
    return getattr(row, name, default)


def _job_id(row: JobRow) -> str:
    jid = _row_field(row, "job_id", None)
    if jid:
        return str(jid)
    # Fallback to URL or a synthetic identifier so Ambiguous always has a key.
    return str(_row_field(row, "url", "") or _row_field(row, "id", "") or "")


def _drop(row: JobRow, reason: str, **details: Any) -> Dropped:
    """Construct a Dropped record using the canonical Tier 1 Dropped dataclass.

    Tier 2 historically used the `reason` parameter to carry the rule identifier
    (e.g. "senior_title_skip"). The canonical schema separates `rule` (snake_case
    identifier used for run-log keys) from `reason` (human-readable). For Tier 2,
    rule and reason are the same string.
    """
    job_id = _job_id(row)
    matched = details.pop("matched", None)
    if matched is None:
        for k in ("matched_keyword", "matched_phrase", "phrase", "keyword"):
            if k in details:
                matched = details.pop(k)
                break
    return Dropped(
        job_id=job_id,
        rule=reason,
        reason=reason,
        matched=str(matched) if matched is not None else None,
        tier=2,
        details=details,
    )


# ---------------------------------------------------------------------------
# Salary helpers
# ---------------------------------------------------------------------------

def _salary_from_row(row: JobRow) -> Tuple[Optional[float], Optional[float], bool]:
    """Return (low, high, is_base) from row salary fields, if any.

    JobRow shape varies by source; we accept either `salary_low`/`salary_high`
    or a nested `salary_range` dict, mirroring what's documented in
    `daily_prompt.md` and the parser/ATS fetchers.
    """
    low = _row_field(row, "salary_low", None)
    high = _row_field(row, "salary_high", None)
    is_base = bool(_row_field(row, "salary_is_base", True))
    if low is None and high is None:
        rng = _row_field(row, "salary_range", None)
        if isinstance(rng, dict):
            low = rng.get("low")
            high = rng.get("high")
            is_base = bool(rng.get("is_base", True))
    try:
        low_f = float(low) if low is not None else None
        high_f = float(high) if high is not None else None
    except (TypeError, ValueError):
        low_f, high_f = None, None
    return low_f, high_f, is_base


def _salary_disclosed(row: JobRow) -> bool:
    low, high, _ = _salary_from_row(row)
    return low is not None or high is not None


def _salary_midpoint(row: JobRow) -> Optional[float]:
    low, high, _ = _salary_from_row(row)
    if low is not None and high is not None:
        return (low + high) / 2.0
    return low if low is not None else high


# ---------------------------------------------------------------------------
# Required-vs-Preferred wrapper  (delegates to Phase 2C parser)
# ---------------------------------------------------------------------------

def _required_bullets(jd_text: str) -> List["Bullet"]:
    """Return bullets classified as 'required' by the Phase 2C parser.

    Per `daily_prompt.md:380-386`, ambiguous-section bullets are treated as
    PREFERRED (the parser implements that fallback).  We therefore include
    only `section == "required"`.
    """
    if not jd_text:
        return []
    return [b for b in parse_required_preferred(jd_text) if b.section == "required"]


# ---------------------------------------------------------------------------
# Workplace-type / location-radius detection (used by commute + salary_floors)
# ---------------------------------------------------------------------------

_DAYS_PER_WEEK_PATTERNS = [
    re.compile(r"(\d+)\s*days?\s*(?:a|per)\s*week", re.IGNORECASE),
    re.compile(r"(\d+)\s*days?\s*/\s*week", re.IGNORECASE),
    re.compile(r"(\d+)\s*days?\s+in\s+(?:the\s+)?office", re.IGNORECASE),
    re.compile(r"(\d+)\s*days?\s+onsite", re.IGNORECASE),
]


def _classify_workplace_type(row: JobRow, cfg: dict) -> Tuple[str, Optional[int]]:
    """Return (workplace_type, days_per_week).

    workplace_type ∈ {"fully_remote", "hybrid", "onsite", "unclear"}.
    days_per_week is an int when extractable; defaults to 3 for hybrid per
    `daily_prompt.md:79`.
    """
    location = (_row_field(row, "location", "") or "").lower()
    description = (_row_field(row, "description", "") or "").lower()
    haystack = location + "\n" + description

    cm = (cfg.get("tier_2_auto_drop", {}) or {}).get("commute_rule", {}) or {}
    fully_remote = [s.lower() for s in cm.get("fully_remote_signals", [])]
    hybrid = [s.lower() for s in cm.get("hybrid_signals", [])]
    onsite = [s.lower() for s in cm.get("onsite_signals", [])]

    if any(s in haystack for s in fully_remote):
        return "fully_remote", None
    if any(s in haystack for s in onsite):
        return "onsite", 5
    if any(s in haystack for s in hybrid):
        for pat in _DAYS_PER_WEEK_PATTERNS:
            m = pat.search(haystack)
            if m:
                try:
                    return "hybrid", int(m.group(1))
                except ValueError:
                    pass
        return "hybrid", 3  # spec default
    return "unclear", None


def _classify_location_radius(row: JobRow, cfg: dict) -> str:
    """Return "within" or "over"."""
    location = (_row_field(row, "location", "") or "").lower()
    cm = (cfg.get("tier_2_auto_drop", {}) or {}).get("commute_rule", {}) or {}
    within = [s.lower() for s in cm.get("within_radius_locations", [])]
    over = [s.lower() for s in cm.get("over_radius_locations", [])]
    if any(s in location for s in within):
        return "within"
    if any(s in location for s in over):
        return "over"
    # Unrecognized but US-state-coded outside allowed states -> over.
    # Configure your allowed state codes in filters.example.yaml commute_rule.allowed_states.
    state_match = re.search(r",\s*([A-Z]{2})\b", _row_field(row, "location", "") or "")
    allowed_state_codes = {s.upper() for s in
                           ((cfg.get("tier_2_auto_drop", {}) or {})
                            .get("commute_rule", {}) or {})
                           .get("allowed_states", ["XX"])}
    if state_match and state_match.group(1).upper() not in allowed_state_codes:
        return "over"
    return "within"


# ---------------------------------------------------------------------------
# Per-rule implementations.  Each returns either:
#   - a Dropped record (drop), or
#   - an Ambiguous record (escalate), or
#   - None (rule didn't fire).
# `apply_tier_2` orchestrates them and stops on the first drop.
# ---------------------------------------------------------------------------

# ===== HYBRID: commute_rule (R6) ===========================================
def rule_commute(row: JobRow, cfg: dict) -> Optional[Any]:
    """HYBRID — commute_rule.

    Drop reasons (deterministic):
      - commute_2day_under_80k
      - commute_3plus_day_over_radius
    Escalation predicate (per RULE_CLASSIFICATION.md:131):
      (a) workplace_type == "unclear" AND location_radius == "over", OR
      (b) workplace_type == "hybrid" AND days_per_week could not be extracted
          from JD body (we ran the default-3 path).
    """
    workplace_type, days = _classify_workplace_type(row, cfg)
    radius = _classify_location_radius(row, cfg)
    cm = (cfg.get("tier_2_auto_drop", {}) or {}).get("commute_rule", {}) or {}

    # Escalation (a): unclear modality on over-radius location
    if workplace_type == "unclear" and radius == "over":
        return Ambiguous(
            job_id=_job_id(row),
            rule="commute_rule",
            ambiguity_reason="workplace_type_unclear_over_radius",
            context={"location": _row_field(row, "location", ""), "radius": radius},
        )

    if workplace_type in ("fully_remote",) or radius == "within":
        return None

    # Onsite over-radius -> drop, no override
    if workplace_type == "onsite":
        return _drop(row, reason="commute_3plus_day_over_radius",
                     workplace_type="onsite", days_per_week=5,
                     location_radius=radius)

    if workplace_type == "hybrid":
        # Escalation (b): hybrid but days were not extracted from JD (we
        # fell back to the spec default of 3). Surface for Sonnet so the
        # actual cadence can be confirmed.
        days_extracted_from_jd = _hybrid_days_explicit(row, cfg)
        if not days_extracted_from_jd:
            return Ambiguous(
                job_id=_job_id(row),
                rule="commute_rule",
                ambiguity_reason="hybrid_days_per_week_unspecified",
                context={"defaulted_days_per_week": 3,
                         "location": _row_field(row, "location", "")},
            )

        if days == 1:
            return None
        if days == 2:
            mid = _salary_midpoint(row)
            override_min = float(cm.get("salary_override_2day_min", 80000))
            if _salary_disclosed(row) and mid is not None and mid >= override_min:
                return None
            return _drop(row, reason="commute_2day_under_80k",
                         workplace_type="hybrid", days_per_week=2,
                         location_radius=radius)
        # days >= 3
        return _drop(row, reason="commute_3plus_day_over_radius",
                     workplace_type="hybrid", days_per_week=days,
                     location_radius=radius)
    return None


def _hybrid_days_explicit(row: JobRow, cfg: dict) -> bool:
    """Return True iff a numeric days/week was extracted from JD body or
    location string (i.e., we did NOT take the default-3 fallback)."""
    haystack = ((_row_field(row, "location", "") or "") + "\n" +
                (_row_field(row, "description", "") or ""))
    return any(p.search(haystack) for p in _DAYS_PER_WEEK_PATTERNS)


# ===== DETERMINISTIC: senior_title_skip (R5) ===============================
def rule_senior_title_skip(row: JobRow, cfg: dict) -> Optional[Dropped]:
    terms = ((cfg.get("tier_2_auto_drop", {}) or {})
             .get("senior_title_skip_terms", []))
    title = _row_field(row, "title", "") or ""
    matched = _bare_token_match_any(terms, title)
    if matched:
        return _drop(row, reason="senior_title_skip", matched_term=matched)
    return None


# ===== DETERMINISTIC: sales_revops_title_skip (R9 real) ====================
def rule_sales_revops_title_skip(row: JobRow, cfg: dict) -> Optional[Dropped]:
    terms = ((cfg.get("tier_2_auto_drop", {}) or {})
             .get("sales_revops_title_skip_terms", []))
    title = _row_field(row, "title", "") or ""
    matched = _bare_token_match_any(terms, title)
    if matched:
        return _drop(row, reason="sales_revops_title_skip", matched_term=matched)
    return None


# ===== DETERMINISTIC: infra_specialist_title_skip (R11) ====================
def rule_infra_specialist_title_skip(row: JobRow, cfg: dict) -> Optional[Dropped]:
    terms = ((cfg.get("tier_2_auto_drop", {}) or {})
             .get("infra_specialist_title_skip_terms", []))
    title = _row_field(row, "title", "") or ""
    matched = _bare_token_match_any(terms, title)
    if matched:
        return _drop(row, reason="infra_specialist_title_skip", matched_term=matched)
    return None


# ===== DETERMINISTIC: six_plus_years (no softening) (R9 real) ==============
def rule_six_plus_years(row: JobRow, cfg: dict) -> Optional[Dropped]:
    phrases = ((cfg.get("tier_2_auto_drop", {}) or {})
               .get("six_plus_years_phrases", []))
    jd = _row_field(row, "description", "") or ""
    if not jd or not phrases:
        return None
    for bullet in _required_bullets(jd):
        bullet_lower = bullet.text.lower()
        for phrase in phrases:
            if phrase.lower() in bullet_lower:
                return _drop(row, reason="six_plus_years",
                             phrase=phrase, bullet=bullet.text)
    return None


# ===== DETERMINISTIC: five_plus_years (with softening) (R3) ================
def rule_five_plus_years(row: JobRow, cfg: dict) -> Optional[Dropped]:
    """Drop on five_plus_years phrase in REQUIRED bullet UNLESS one of
    `years_softening_modifiers` appears in the 5-word window preceding the
    phrase. Softened cases survive Tier 2 and get a 4/10 cap downstream
    (we mark the row but do NOT drop).
    """
    phrases = ((cfg.get("tier_2_auto_drop", {}) or {})
               .get("five_plus_years_phrases", []))
    softeners = ((cfg.get("score_caps", {}) or {})
                 .get("years_softening_modifiers", []))
    jd = _row_field(row, "description", "") or ""
    if not jd or not phrases:
        return None

    for bullet in _required_bullets(jd):
        bullet_lower = bullet.text.lower()
        for phrase in phrases:
            idx = bullet_lower.find(phrase.lower())
            if idx == -1:
                continue
            preceding = bullet.text[:idx].split()[-5:]
            preceding_clean = [w.lower().rstrip(",.;:") for w in preceding]
            softener_hit = next(
                (m for m in softeners
                 if any(m.lower() == w for w in preceding_clean)),
                None,
            )
            if softener_hit:
                # Survive Tier 2; cap applied downstream.
                if isinstance(row, dict):
                    row["five_plus_years_softened"] = True
                    row["five_plus_years_softening_word"] = softener_hit
                    row["five_plus_years_bullet"] = bullet.text
                return None
            return _drop(row, reason="five_plus_years",
                         phrase=phrase, bullet=bullet.text)
    return None


# ===== DETERMINISTIC: typescript_required (with OR-escape) (R3 / R5) =======
_OR_CONNECTORS = (" or ", "/", " and/or ")


def _has_or_alternative(bullet_text: str, defensible: List[str]) -> Optional[str]:
    """Return the matched alternative language if the bullet uses an
    OR-connector (`/`, `or`, `and/or`) joining TypeScript to a defensible
    language. Returns None otherwise.

    Per `daily_prompt.md:400-413` only `/`, `or`, `and/or` qualify; bare
    `and` and comma-separated stack lists do NOT.
    """
    bl = bullet_text.lower()
    if "typescript" not in bl:
        return None
    for lang in defensible:
        ll = lang.lower()
        if ll not in bl:
            continue
        # Find connectors between typescript and language tokens.
        # A simple proximity check: the two tokens must be separated by an
        # OR-connector with no intervening sentence terminator.
        ts_idx = bl.find("typescript")
        lang_idx = bl.find(ll)
        lo, hi = (ts_idx, lang_idx) if ts_idx < lang_idx else (lang_idx, ts_idx)
        # Move past the first token to reach the connector window.
        between = bl[lo:hi + len(ll)]
        if any(c in between for c in _OR_CONNECTORS):
            # Reject comma-separated stack lists masquerading as alternatives.
            mid = bl[lo + len("typescript"):hi] if ts_idx < lang_idx else bl[lo + len(ll):hi]
            if "," in mid and not any(c in mid for c in _OR_CONNECTORS):
                continue
            return lang
    return None


def rule_typescript_required(row: JobRow, cfg: dict) -> Optional[Dropped]:
    ts_terms = ((cfg.get("tier_2_auto_drop", {}) or {})
                .get("typescript_required_terms", []))
    defensible = ((cfg.get("tier_2_auto_drop", {}) or {})
                  .get("defensible_languages", []))
    jd = _row_field(row, "description", "") or ""
    if not jd or not ts_terms:
        return None

    for bullet in _required_bullets(jd):
        if not _bare_token_match_any(ts_terms, bullet.text):
            continue
        alt = _has_or_alternative(bullet.text, defensible)
        if alt:
            if isinstance(row, dict):
                row["typescript_or_escape_fired"] = True
                row["typescript_or_escape_alternative"] = alt
                row["typescript_or_escape_bullet"] = bullet.text
            return None  # Survives.
        return _drop(row, reason="typescript_required", bullet=bullet.text)
    return None


# ===== DETERMINISTIC: coding_assessment (R3) ===============================
def rule_coding_assessment(row: JobRow, cfg: dict) -> Optional[Dropped]:
    """NOT section-scoped — the phrases describe the interview process,
    not skills. Substring on full JD body. NO override per
    `daily_prompt.md:417-418`.
    """
    phrases = ((cfg.get("tier_2_auto_drop", {}) or {})
               .get("coding_assessment_phrases", []))
    jd = _row_field(row, "description", "") or ""
    if not jd:
        return None
    jd_lower = jd.lower()
    for p in phrases:
        if p.lower() in jd_lower:
            return _drop(row, reason="coding_assessment", matched=p)
    return None


# ===== DETERMINISTIC: required_cert_not_held (R14) =========================
def rule_required_cert_not_held(row: JobRow, cfg: dict) -> Optional[Dropped]:
    certs = ((cfg.get("tier_2_auto_drop", {}) or {})
             .get("required_cert_signals", []))
    jd = _row_field(row, "description", "") or ""
    if not jd or not certs:
        return None
    for bullet in _required_bullets(jd):
        bl = bullet.text.lower()
        for cert in certs:
            if cert.lower() in bl:
                return _drop(row, reason="required_cert_not_held",
                             matched_cert=cert, bullet=bullet.text)
    return None


# ===== DETERMINISTIC: single_state_remote (R14) ============================
def rule_single_state_remote(row: JobRow, cfg: dict) -> Optional[Dropped]:
    cfg_block = ((cfg.get("tier_2_auto_drop", {}) or {})
                 .get("single_state_remote", {})) or {}
    patterns = cfg_block.get("detection_patterns", [])
    allowed = {s.lower() for s in cfg_block.get("allowed_states", [])}
    jd = _row_field(row, "description", "") or ""
    if not jd:
        return None
    for pat in patterns:
        m = re.search(pat, jd, re.IGNORECASE)
        if not m:
            continue
        state = (m.group(1) or "").strip()
        if state.lower() not in allowed:
            return _drop(row, reason="remote_single_state_mismatch",
                         state=state, phrase=m.group(0))
        return None  # First-match wins — allowed state, do not drop.
    return None


# ===== DETERMINISTIC: pm_role_architect_credentials (R14) ==================
def rule_pm_architect(row: JobRow, cfg: dict) -> Optional[Dropped]:
    pm_block = (((cfg.get("tier_3_scoring", {}) or {})
                  .get("salary_undisclosed_risk_caps", {}) or {})
                 .get("pm_architect_signals", {})) or {}
    title_fragment = pm_block.get("title_fragment", "Product Manager")
    phrases = pm_block.get("required_quals_phrases", [])
    title = _row_field(row, "title", "") or ""
    jd = _row_field(row, "description", "") or ""
    if title_fragment.lower() not in title.lower():
        return None
    if _salary_disclosed(row):
        return None
    if not jd or not phrases:
        return None
    for bullet in _required_bullets(jd):
        bl = bullet.text.lower()
        for phrase in phrases:
            if phrase.lower() in bl:
                return _drop(row, reason="pm_role_architect_credentials",
                             matched_phrase=phrase, bullet=bullet.text)
    return None


# ===== DETERMINISTIC: vc_recheck_required (R9 real) ========================
def rule_vc_recheck_required(row: JobRow, cfg: dict) -> Optional[Dropped]:
    source = (_row_field(row, "source", "") or "")
    if not source.startswith("ats_"):
        return None
    if not _row_field(row, "vc_recheck_required", False):
        return None
    return _drop(row, reason="vc_recheck_required",
                 watch_list_company=_row_field(row, "watch_list_company", None),
                 vc_verification_status=_row_field(row, "vc_verification_status", None),
                 vc_last_verified=_row_field(row, "vc_last_verified", None))


# ===== DETERMINISTIC: salary_floors (R1 / R14) =============================
def rule_salary_floors(row: JobRow, cfg: dict) -> Optional[Dropped]:
    """Drop reason `salary` (matches run-log convention).

    Floors:
      - hard_floor (universal): if salary_high <= hard_floor → drop.
      - workplace_type-specific floor on midpoint:
          fully_remote -> remote_min ($80K)
          hybrid/onsite -> hybrid_min ($100K)
          unclear -> remote_min (conservative-keep, per Open Question #7)
    No drop if salary undisclosed (cedes to Tier 3 caps).
    """
    if not _salary_disclosed(row):
        return None
    floors = cfg.get("salary_floors", {}) or {}
    low, high, is_base = _salary_from_row(row)
    hard_floor = float(floors.get("hard_floor", 65000))
    if high is not None and high <= hard_floor:
        return _drop(
            row,
            reason="salary",
            note=(f"${(low or high)/1000:.0f}-${high/1000:.0f}K below "
                  f"${hard_floor/1000:.0f}K hard floor"),
        )

    midpoint = _salary_midpoint(row)
    if midpoint is None:
        return None

    workplace_type, _ = _classify_workplace_type(row, cfg)
    if workplace_type == "fully_remote":
        floor = float(floors.get("remote_min", 80000))
    elif workplace_type in ("hybrid", "onsite"):
        floor = float(floors.get("hybrid_min", 100000))
    else:  # unclear -> conservative-keep with the lower floor
        floor = float(floors.get("remote_min", 80000))

    if midpoint < floor:
        return _drop(
            row,
            reason="salary",
            note=(f"${(low or midpoint)/1000:.0f}-${(high or midpoint)/1000:.0f}K "
                  f"{'base' if is_base else 'OTE'} below "
                  f"${floor/1000:.0f}K floor (modality={workplace_type})"),
        )
    return None


# ===== DETERMINISTIC: sales_quota_role (R13) ===============================
def rule_sales_quota_role(row: JobRow, cfg: dict) -> Optional[Dropped]:
    block = ((cfg.get("tier_2_auto_drop", {}) or {})
             .get("sales_quota_role", {})) or {}
    triggers = block.get("trigger_title_fragments", [])
    signals = block.get("sales_quota_signals", [])
    threshold = int(block.get("threshold", 2))
    title = _row_field(row, "title", "") or ""
    jd = _row_field(row, "description", "") or ""
    if not any(t.lower() in title.lower() for t in triggers):
        return None
    if not jd:
        return None
    matched = _unique_substring_matches(signals, jd)
    if len(matched) >= threshold:
        return _drop(row, reason="sales_quota_role",
                     matched_signals=matched, count=len(matched))
    return None


# ===== HYBRID: regional_industry_avoidance (R10) ===========================
def rule_regional_industry_avoidance(row: JobRow, cfg: dict) -> Optional[Any]:
    """HYBRID — drop reason `regional_industry_legacy_analyst`.

    Escalation predicate (RULE_CLASSIFICATION.md:209): on a regional-industry
    employer match, when the title matches NEITHER list and contains
    analyst-adjacent tokens (lean keep, but escalate for binary classify).
    """
    block = cfg.get("regional_industry_avoidance", {}) or {}
    employers = block.get("employers", [])
    skip_titles = block.get("skip_titles", [])
    eval_titles = block.get("evaluate_normally_titles", [])
    company = _row_field(row, "company", "") or ""
    title = _row_field(row, "title", "") or ""
    matched_employer = next(
        (e for e in employers if e.lower() in company.lower()), None)
    if not matched_employer:
        return None

    # evaluate_normally FIRST so "Business Systems Analyst" beats "Business Analyst"
    eval_match = _bare_token_match_any(eval_titles, title)
    if eval_match:
        return None  # bypass rule entirely
    skip_match = _bare_token_match_any(skip_titles, title)
    if skip_match:
        return _drop(row, reason="regional_industry_legacy_analyst",
                     matched_employer=matched_employer,
                     matched_term=skip_match)

    # Ambiguous — analyst-adjacent token but neither list matched
    if re.search(r"\bAnalyst\b", title, re.IGNORECASE):
        return Ambiguous(
            job_id=_job_id(row),
            rule="regional_industry_avoidance",
            ambiguity_reason="regional_industry_unlisted_analyst_title",
            context={"matched_employer": matched_employer, "title": title},
        )
    return None


# ===== HYBRID: defense_business_unit (R11) =================================
def rule_defense_business_unit(row: JobRow, cfg: dict) -> Optional[Any]:
    """HYBRID — drop reason `defense_adjacent_business_unit` when 2+ unique
    matches; escalate when exactly 1 high-weight signal matches (TS/SCI,
    DoD, Department of War, warfighter, combat operations).
    """
    signals = ((cfg.get("hard_filters", {}) or {})
               .get("defense_business_unit_signals", []))
    jd = _row_field(row, "description", "") or ""
    if not jd or not signals:
        return None
    unique = _unique_substring_matches(signals, jd)
    if len(unique) >= 2:
        return _drop(row, reason="defense_adjacent_business_unit",
                     signals=unique, count=len(unique))
    if len(unique) == 1:
        high_weight = {
            "department of war", "dod", "ts/sci clearance",
            "warfighter", "combat operations",
        }
        if unique[0].lower() in high_weight:
            return Ambiguous(
                job_id=_job_id(row),
                rule="defense_business_unit",
                ambiguity_reason="single_defense_signal_passing_context",
                context={"signal": unique[0]},
            )
    return None


# ===== HYBRID: startup_intensity_skip (R9 real, 2-of-3) ====================
_STARTUP_FUNDING_PHRASES = [
    "Series A", "Series B", "seed-stage", "seed stage", "pre-seed",
    "early-stage startup", "early stage startup", "Series Seed",
]
_STARTUP_INTERVIEW_PHRASES = [
    "technical interview", "live coding", "coding challenge",
    "take-home", "take home assignment", "system design interview",
    "pair programming exercise",
]
_STARTUP_EQUITY_PHRASES_STRONG = [
    "equity-heavy", "favor equity over cash", "significant equity component",
    "below market base", "below market salary", "majority of compensation in equity",
    "meaningful equity stake",
]
_STARTUP_EQUITY_PHRASES_WEAK = [
    "we offer competitive equity", "competitive equity",
]


def rule_startup_intensity(row: JobRow, cfg: dict) -> Optional[Any]:
    """HYBRID — 2-of-3 signals -> drop. Escalate when signals 1+3 fire but
    Signal 3 detection is weak (only the weak equity phrasing matched and
    no salary midpoint data).
    """
    jd = _row_field(row, "description", "") or ""
    if not jd:
        return None
    jd_lower = jd.lower()
    signals: List[str] = []
    if any(p.lower() in jd_lower for p in _STARTUP_FUNDING_PHRASES):
        signals.append("funding_stage")
    if any(p.lower() in jd_lower for p in _STARTUP_INTERVIEW_PHRASES):
        signals.append("technical_interview")

    target_min = float(((cfg.get("salary_floors", {}) or {})
                        .get("target_min", 90000)))
    midpoint = _salary_midpoint(row)
    equity_strong = any(p.lower() in jd_lower for p in _STARTUP_EQUITY_PHRASES_STRONG)
    equity_weak = any(p.lower() in jd_lower for p in _STARTUP_EQUITY_PHRASES_WEAK)
    equity_numeric = (
        midpoint is not None
        and midpoint < target_min
        and ("equity" in jd_lower)
    )
    if equity_strong or equity_numeric:
        signals.append("equity_heavy")
    elif equity_weak:
        signals.append("equity_heavy_weak")  # not counted toward threshold

    counted = [s for s in signals if s != "equity_heavy_weak"]
    if len(counted) >= 2:
        return _drop(row, reason="startup_intensity_skip",
                     signals=counted)

    # Escalation: signal 1 (funding) + weak equity but no interview signal
    if (
        "funding_stage" in counted
        and "technical_interview" not in counted
        and "equity_heavy" not in counted
        and "equity_heavy_weak" in signals
    ):
        return Ambiguous(
            job_id=_job_id(row),
            rule="startup_intensity",
            ambiguity_reason="weak_equity_with_funding_signal",
            context={"signals_observed": signals,
                     "salary_midpoint": midpoint},
        )
    return None


# ===== HYBRID: specified_offices_in_location_blocks (R9 / R9 real) =========
_PROXIMITY_TRIGGERS = [
    "must live near",
    "must reside in",
    "must be commutable",
    "office requirement",
    "office requirement:",
    "office locations:",
    "candidates must reside near one of",
    "must be commutable to one of these offices",
    "this role is based in",
    "applicants must be located in or willing to relocate to",
    "near one of our offices",
    "in commuting distance of one of our offices",
]


def rule_specified_offices(row: JobRow, cfg: dict) -> Optional[Any]:
    """HYBRID — Hybrid/onsite signal OR proximity-trigger phrase + closed
    city list within 50 words + at least one city in `location_blocks`.

    Escalation predicate (RULE_CLASSIFICATION.md:225): trigger fires but
    the regex extracts <2 city names from the 50-word window.
    """
    jd = _row_field(row, "description", "") or ""
    if not jd:
        return None

    cm = (cfg.get("tier_2_auto_drop", {}) or {}).get("commute_rule", {}) or {}
    fully_remote = [s.lower() for s in cm.get("fully_remote_signals", [])]
    hybrid = [s.lower() for s in cm.get("hybrid_signals", [])]
    onsite = [s.lower() for s in cm.get("onsite_signals", [])]
    blocks = ((cfg.get("hard_filters", {}) or {}).get("location_blocks", []))

    jd_lower = jd.lower()

    # Fully-remote with no proximity trigger -> rule does not fire.
    proximity_hit = next((t for t in _PROXIMITY_TRIGGERS if t in jd_lower), None)
    hybrid_or_onsite = any(s in jd_lower for s in hybrid + onsite)
    if not (proximity_hit or hybrid_or_onsite):
        return None
    if any(s in jd_lower for s in fully_remote) and not proximity_hit:
        return None

    # Pull 50-word window after the trigger phrase (if any)
    window = ""
    if proximity_hit:
        idx = jd_lower.find(proximity_hit)
        tail = jd[idx + len(proximity_hit):]
        words = tail.split()
        window = " ".join(words[:50])

    cities = _extract_city_list(window) if window else []
    blocks_hit = [b for b in blocks
                  if any(b.lower() in c.lower() for c in cities)
                  or any(b.lower() in (c.lower()) for c in cities)]
    # Also scan window directly for a block-city substring (handles formatting variance)
    window_lower = window.lower()
    blocks_hit_window = [b for b in blocks if b.lower() in window_lower]
    blocks_hit = list({*blocks_hit, *blocks_hit_window})

    if proximity_hit and len(cities) < 2:
        # Escalate: trigger present but city extraction was thin.
        return Ambiguous(
            job_id=_job_id(row),
            rule="specified_offices_in_location_blocks",
            ambiguity_reason="closed_city_list_unparseable",
            context={"trigger": proximity_hit,
                     "window": window[:300],
                     "cities_extracted": cities},
        )

    if cities and blocks_hit:
        return _drop(row, reason="specified_offices_in_location_blocks",
                     cities=cities, blocked_match=blocks_hit[0])
    return None


_CITY_SEPARATOR_RE = re.compile(r"[,/•·]|\s+\|\s+|\s+-\s+")


def _extract_city_list(window: str) -> List[str]:
    """Split a comma/slash/bullet-separated list of city/metro names from
    the 50-word window after the trigger phrase. Conservative: stops at the
    first sentence-terminating punctuation.
    """
    if not window:
        return []
    # Cut at sentence terminators outside parentheses
    truncated = re.split(r"[.;!?\n]", window, maxsplit=1)[0]
    parts = _CITY_SEPARATOR_RE.split(truncated)
    cities: List[str] = []
    for p in parts:
        p = p.strip(" \t:")
        if not p:
            continue
        # Filter to plausible city tokens (capitalized words / 2-letter codes)
        if re.match(r"^[A-Z][A-Za-z .'\-]{1,40}(?:,\s*[A-Z]{2})?$", p):
            cities.append(p)
        elif re.match(r"^[A-Z]{2,4}$", p):
            cities.append(p)
    return cities


# ===== HYBRID: jd_skip_phrases / team_lead_gate (R1 + observed runtime) ===
_TEAM_LEAD_LEXICON = [
    "team management",
    "manage the team",
    "directly manage",
    "manager of",
    "managing the design team",
    "managing engineers",
    "design team management",
]
_TEAM_LEAD_TITLE_TOKENS = [
    "Product Manager", "Engineering Manager", "Lead", "Director", "Head",
]


def rule_team_lead_gate(row: JobRow, cfg: dict) -> Optional[Any]:
    """HYBRID — literal-substring core drops with reason `team_lead_gate`
    and `source="literal_jd_skip_phrase"`. Escalation when the JD title
    is PM/Lead/EM-adjacent AND the JD body contains people-management
    paraphrase vocabulary but none of the literal phrases fired.
    """
    phrases = ((cfg.get("hard_filters", {}) or {}).get("jd_skip_phrases", []))
    jd = _row_field(row, "description", "") or ""
    if not jd:
        return None
    jd_lower = jd.lower()
    for p in phrases:
        if p.lower() in jd_lower:
            return _drop(row, reason="team_lead_gate",
                         matched=p, source="literal_jd_skip_phrase")

    # Escalation path
    title = _row_field(row, "title", "") or ""
    title_match = any(t.lower() in title.lower() for t in _TEAM_LEAD_TITLE_TOKENS)
    paraphrase_hit = next((p for p in _TEAM_LEAD_LEXICON if p.lower() in jd_lower), None)
    if title_match and paraphrase_hit:
        return Ambiguous(
            job_id=_job_id(row),
            rule="jd_skip_phrases",
            ambiguity_reason="people_management_paraphrase_no_literal_match",
            context={"title": title, "paraphrase": paraphrase_hit},
        )
    return None


# ===== JUDGMENT: Geographic affiliation exclusion (R1) =====================
def rule_geographic_affiliation_exclusion(row: JobRow, cfg: dict) -> Optional[Ambiguous]:
    """Always escalate; pipeline does NOT decide here. Phase 3 reads the
    VC cheat sheet and (optionally) the WebFetch result.

    The specific geographic regions to exclude are configured in
    playbook/VC_FILTER_CHEAT_SHEET.md and the user's USER_PROFILE.md.
    This rule fires for every surviving row so Sonnet can check against
    those configured exclusions.
    """
    return Ambiguous(
        job_id=_job_id(row),
        rule="geographic_affiliation_exclusion",
        ambiguity_reason="always_escalate_geographic_affiliation_exclusion",
        context={
            "company": _row_field(row, "company", ""),
            "watch_list_company": _row_field(row, "watch_list_company", None),
        },
    )


# ===== JUDGMENT: Role category mismatch (R1) ===============================
def rule_role_category_mismatch(row: JobRow, cfg: dict) -> Optional[Ambiguous]:
    """Always escalate (unless a deterministic title rule already dropped,
    which is enforced by `apply_tier_2`'s ordering). Pipeline tags the
    `title_match_class` from `target_role_keywords` to bias the resolver.
    """
    targets = cfg.get("target_role_keywords", {}) or {}
    title = _row_field(row, "title", "") or ""
    classes = []
    for cls in ("primary", "acceptable", "avoid"):
        terms = targets.get(cls, [])
        if _bare_token_match_any(terms, title):
            classes.append(cls)
            break
    title_match_class = classes[0] if classes else "other"
    return Ambiguous(
        job_id=_job_id(row),
        rule="role_category_mismatch",
        ambiguity_reason="always_escalate_role_category",
        context={"title": title, "title_match_class": title_match_class},
    )


# ===== JUDGMENT: Forbidden claims (R1) =====================================
def rule_forbidden_claims(row: JobRow, cfg: dict) -> Optional[Ambiguous]:
    """Escalate UNLESS the deterministic `anti_signal_phrases` already fired
    (that case is informational only). Phase 2B has no visibility into the
    Tier-3 anti-signal pass yet, so we always escalate here; Phase 3 should
    short-circuit if a prior anti-signal hit is already on the row.
    """
    return Ambiguous(
        job_id=_job_id(row),
        rule="forbidden_claims",
        ambiguity_reason="always_escalate_forbidden_claims",
        context={"company": _row_field(row, "company", ""),
                 "title": _row_field(row, "title", "")},
    )


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

# Order matters:
#   1. Title-only rules first (cheap; drop before any body inspection).
#   2. Commute rule (cheap, drops uncommutable roles).
#   3. Body-content deterministic rules (need JD body / parser).
#   4. HYBRID body rules (may emit Ambiguous).
#   5. Salary floor (numeric).
#   6. Regional industry avoidance (employer-scoped).
#   7. JUDGMENT rules — always escalate, evaluated last on survivors.
#
# Per RULE_CLASSIFICATION.md:189: if a deterministic title rule fires,
# role_category_mismatch is suppressed (handled implicitly: drop ends the
# row's tier-2 evaluation before judgment rules run).

_TIER_2_RULES_SEQUENCE = [
    # title-only deterministic
    ("senior_title_skip", rule_senior_title_skip),
    ("sales_revops_title_skip", rule_sales_revops_title_skip),
    ("infra_specialist_title_skip", rule_infra_specialist_title_skip),
    # commute (cheap, drops uncommutable)
    ("commute_rule", rule_commute),
    # ATS-only re-verification
    ("vc_recheck_required", rule_vc_recheck_required),
    # body-scoped deterministic
    ("six_plus_years", rule_six_plus_years),
    ("five_plus_years", rule_five_plus_years),
    ("typescript_required", rule_typescript_required),
    ("coding_assessment", rule_coding_assessment),
    ("required_cert_not_held", rule_required_cert_not_held),
    ("remote_single_state_mismatch", rule_single_state_remote),
    ("pm_role_architect_credentials", rule_pm_architect),
    ("sales_quota_role", rule_sales_quota_role),
    ("salary", rule_salary_floors),
    # hybrid body / employer
    ("defense_business_unit", rule_defense_business_unit),
    ("startup_intensity", rule_startup_intensity),
    ("specified_offices_in_location_blocks", rule_specified_offices),
    ("regional_industry_avoidance", rule_regional_industry_avoidance),
    ("team_lead_gate", rule_team_lead_gate),
    # judgment (always escalate; evaluated last on survivors)
    ("geographic_affiliation_exclusion", rule_geographic_affiliation_exclusion),
    ("role_category_mismatch", rule_role_category_mismatch),
    ("forbidden_claims", rule_forbidden_claims),
]


def apply_tier_2(
    rows: List[JobRow],
    cfg: dict,
) -> Tuple[List[JobRow], List[Dropped], List[Ambiguous]]:
    """Apply all Tier-2 rules.

    Returns (survivors, dropped, ambiguous_for_sonnet).

    Behaviour contract:
      - Deterministic rules drop with the run-log canonical reason.
      - Hybrid rules either drop deterministically OR emit an Ambiguous
        marker per their escalation trigger.
      - JUDGMENT rules ALWAYS emit Ambiguous (Phase 3 decides).
      - On the first drop, the row is removed and no further rules run.
      - Ambiguous markers are accumulated even on rows that later drop on
        a downstream rule? No — per the verification-gate semantics we
        STOP at the first drop. Ambiguous markers from earlier hybrid
        rules are dropped along with the row (they no longer matter
        because the row is out). Ambiguous markers ARE retained when the
        row survives to the next rule.
    """
    survivors: List[JobRow] = []
    dropped: List[Dropped] = []
    ambiguous: List[Ambiguous] = []

    for row in rows:
        per_row_ambiguous: List[Ambiguous] = []
        row_dropped = False
        for rule_name, rule_fn in _TIER_2_RULES_SEQUENCE:
            try:
                outcome = rule_fn(row, cfg)
            except Exception as exc:  # noqa: BLE001 — never let one rule kill the batch
                # Surface as ambiguous so audit can re-evaluate.
                per_row_ambiguous.append(Ambiguous(
                    job_id=_job_id(row),
                    rule=rule_name,
                    ambiguity_reason="rule_runtime_error",
                    context={"error": repr(exc)},
                ))
                continue
            if outcome is None:
                continue
            if isinstance(outcome, Ambiguous):
                per_row_ambiguous.append(outcome)
                continue
            # Drop
            dropped.append(outcome)
            row_dropped = True
            break
        if not row_dropped:
            survivors.append(row)
            ambiguous.extend(per_row_ambiguous)
        # If row dropped, discard its accumulated ambiguous markers — they
        # are moot because Phase 3 has nothing to score.
    return survivors, dropped, ambiguous


# ---------------------------------------------------------------------------
# Public re-exports for Phase 3 / tests
# ---------------------------------------------------------------------------

__all__ = [
    "Ambiguous",
    "JobRow",
    "Dropped",
    "apply_tier_2",
    # Per-rule entry points (exposed for unit tests):
    "rule_commute",
    "rule_senior_title_skip",
    "rule_sales_revops_title_skip",
    "rule_infra_specialist_title_skip",
    "rule_six_plus_years",
    "rule_five_plus_years",
    "rule_typescript_required",
    "rule_coding_assessment",
    "rule_required_cert_not_held",
    "rule_single_state_remote",
    "rule_pm_architect",
    "rule_vc_recheck_required",
    "rule_salary_floors",
    "rule_sales_quota_role",
    "rule_regional_industry_avoidance",
    "rule_defense_business_unit",
    "rule_startup_intensity",
    "rule_specified_offices",
    "rule_team_lead_gate",
    "rule_geographic_affiliation_exclusion",
    "rule_role_category_mismatch",
    "rule_forbidden_claims",
]
