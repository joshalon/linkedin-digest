"""Tier 1 hard-exclusion filters for the linkedin-digest pipeline.

Phase 2A of the Python migration. These five rules execute deterministically
against parser-extracted fields with zero model tokens. They run before Tier 2
soft filters and Tier 3 scoring. First match wins — each row receives at most
one Tier-1 drop.

The five Tier-1 rules (per ``docs/RULE_CLASSIFICATION.md`` Tier 1 section):

1. ``excluded_companies`` — case-insensitive substring on ``row.company``
   against ``cfg["hard_filters"]["excluded_companies"]``.
2. ``recruiter_middlemen`` — case-insensitive substring on ``row.company``
   against ``cfg["hard_filters"]["recruiter_middlemen"]``.
3. ``title_skip_keywords`` — case-insensitive substring on ``row.title``
   against ``cfg["hard_filters"]["title_skip_keywords"]``.
4. ``location_blocks`` — case-insensitive substring on ``row.location``
   against ``cfg["hard_filters"]["location_blocks"]``, with the Remote
   escape: any occurrence of ``"remote"`` (case-insensitive) in
   ``row.location`` bypasses this rule and defers to the Tier-2 commute
   rule and the Round-9 ``specified_offices_in_location_blocks`` rule.
5. ``already_seen`` — ``row.job_id`` membership check against the seen-jobs
   state set. In dry-run mode the caller should pass an empty set to skip
   the dedup check (per ``daily_prompt.md`` lines 4-7).

Rules HYBRID/Tier-2 and therefore intentionally NOT implemented here:

- ``jd_skip_phrases`` — reclassified HYBRID and renamed to
  ``team_lead_gate`` (literal-list path + paraphrase escalation). Lives in
  the Tier 2 module.
- ``acceptable_locations`` — vestigial (no downstream consumer per the
  RULE_CLASSIFICATION.md grep audit). Phase 2 may remove from filters.yaml.

Drop-reason strings match the run-log conventions in
``logs/run-*.jsonl`` (``dropped_tier_1`` aggregate, with per-rule names
``excluded_companies``, ``recruiter_middlemen``, ``title_skip_keywords``,
``location_blocks``, ``already_seen``).

Doctest examples
----------------

>>> cfg = {"hard_filters": {
...     "excluded_companies": ["Meta", "Lockheed Martin"],
...     "recruiter_middlemen": ["Jobright", "RemoteHunter"],
...     "title_skip_keywords": ["Engineering Manager", "Director"],
...     "location_blocks": ["New York, NY", "San Francisco"],
... }}

excluded_companies: substring, case-insensitive

>>> r = JobRow("j1", "Software Engineer", "META PLATFORMS", "Remote",
...           "fully_remote", "https://x")
>>> survivors, dropped = apply_tier_1([r], cfg)
>>> len(survivors), dropped[0].rule, dropped[0].matched
(0, 'excluded_companies', 'Meta')

recruiter_middlemen: substring on company

>>> r = JobRow("j2", "PM", "Jobright Talent Co.", "Remote", "fully_remote", "u")
>>> _, dropped = apply_tier_1([r], cfg)
>>> dropped[0].rule
'recruiter_middlemen'

title_skip_keywords: substring on title

>>> r = JobRow("j3", "Engineering Manager, Platform", "AcmeCo",
...           "Boston, MA", "hybrid", "u")
>>> _, dropped = apply_tier_1([r], cfg)
>>> dropped[0].rule, dropped[0].matched
('title_skip_keywords', 'Engineering Manager')

location_blocks: blocked metro drops

>>> r = JobRow("j4", "PM", "AcmeCo", "New York, NY", "onsite", "u")
>>> _, dropped = apply_tier_1([r], cfg)
>>> dropped[0].rule, dropped[0].matched
('location_blocks', 'New York, NY')

location_blocks: Remote escape — bypasses the rule

>>> r = JobRow("j5", "PM", "AcmeCo", "Remote (New York, NY)", "fully_remote", "u")
>>> survivors, dropped = apply_tier_1([r], cfg)
>>> len(survivors), len(dropped)
(1, 0)

already_seen: dedup against seen-jobs set

>>> r = JobRow("linkedin_123", "PM", "AcmeCo", "Remote", "fully_remote", "u")
>>> survivors, dropped = apply_tier_1([r], cfg, seen_ids={"linkedin_123"})
>>> dropped[0].rule, dropped[0].matched
('already_seen', 'linkedin_123')

First-match-wins ordering: excluded_companies trumps title_skip_keywords

>>> r = JobRow("j6", "Engineering Manager", "Meta", "Remote",
...           "fully_remote", "u")
>>> _, dropped = apply_tier_1([r], cfg)
>>> dropped[0].rule
'excluded_companies'
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Set, Tuple


@dataclass
class JobRow:
    """A single posting flowing through the filter pipeline.

    Fields populated by upstream parsers (``scripts/parse_linkedin.py`` and
    the ATS fetchers under ``scripts/ats_fetchers/``). ``description`` is
    typically ``None`` until the Tier-3 WebFetch step. ``ambiguity_reason``
    is set by Tier-2/3 hybrid rules when escalating to a model pass.
    """

    job_id: str
    title: str
    company: str
    location: str
    workplace_type: str  # "fully_remote" | "hybrid" | "onsite" | "unclear"
    url: str
    salary_low: Optional[int] = None
    salary_high: Optional[int] = None
    description: Optional[str] = None
    source: str = "linkedin"  # or "ats"
    ambiguity_reason: Optional[str] = None


@dataclass
class Dropped:
    """A drop record. Emitted into the run log under ``dropped_tier_1``."""

    job_id: str
    rule: str
    reason: str = ""
    matched: Optional[str] = None
    tier: int = 1
    details: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Per-rule predicates. Each returns ``Optional[Dropped]`` — ``None`` means
# survive, otherwise the Dropped record. No side effects.
# ---------------------------------------------------------------------------


def _first_substring_match(haystack: str, needles: Iterable[str]) -> Optional[str]:
    """Return the first needle that appears (case-insensitive) in haystack.

    Order is the iteration order of ``needles``; the YAML list order is
    preserved by ``yaml.safe_load``.
    """
    h = haystack.lower()
    for needle in needles:
        if needle and needle.lower() in h:
            return needle
    return None


def check_excluded_companies(row: JobRow, cfg: dict) -> Optional[Dropped]:
    needles = cfg.get("hard_filters", {}).get("excluded_companies", []) or []
    matched = _first_substring_match(row.company, needles)
    if matched is None:
        return None
    return Dropped(
        job_id=row.job_id,
        rule="excluded_companies",
        reason=f"company '{row.company}' matches excluded_companies entry '{matched}'",
        matched=matched,
    )


def check_recruiter_middlemen(row: JobRow, cfg: dict) -> Optional[Dropped]:
    needles = cfg.get("hard_filters", {}).get("recruiter_middlemen", []) or []
    matched = _first_substring_match(row.company, needles)
    if matched is None:
        return None
    return Dropped(
        job_id=row.job_id,
        rule="recruiter_middlemen",
        reason=f"company '{row.company}' matches recruiter_middlemen entry '{matched}'",
        matched=matched,
    )


def check_title_skip_keywords(row: JobRow, cfg: dict) -> Optional[Dropped]:
    needles = cfg.get("hard_filters", {}).get("title_skip_keywords", []) or []
    matched = _first_substring_match(row.title, needles)
    if matched is None:
        return None
    return Dropped(
        job_id=row.job_id,
        rule="title_skip_keywords",
        reason=f"title '{row.title}' matches title_skip_keywords entry '{matched}'",
        matched=matched,
    )


def check_location_blocks(row: JobRow, cfg: dict) -> Optional[Dropped]:
    """Drop if location matches a blocked metro AND has no Remote escape.

    Per ``daily_prompt.md`` step 4 bullet 4 and
    ``docs/RULE_CLASSIFICATION.md`` Tier 1 ``location_blocks`` entry: any
    occurrence of "remote" (case-insensitive) anywhere in
    ``row.location`` bypasses the block and defers to Tier-2 logic.
    """
    loc = row.location or ""
    if "remote" in loc.lower():
        return None
    needles = cfg.get("hard_filters", {}).get("location_blocks", []) or []
    matched = _first_substring_match(loc, needles)
    if matched is None:
        return None
    return Dropped(
        job_id=row.job_id,
        rule="location_blocks",
        reason=f"location '{loc}' matches location_blocks entry '{matched}' (no Remote escape)",
        matched=matched,
    )


def check_already_seen(row: JobRow, seen_ids: Set[str]) -> Optional[Dropped]:
    """Dedup check against ``state/seen_jobs.json`` keys.

    Caller is responsible for loading the state file (or passing an empty
    set in dry-run mode per ``daily_prompt.md`` lines 4-7).
    """
    if not seen_ids or row.job_id not in seen_ids:
        return None
    return Dropped(
        job_id=row.job_id,
        rule="already_seen",
        reason=f"job_id '{row.job_id}' present in seen_jobs state",
        matched=row.job_id,
    )


# ---------------------------------------------------------------------------
# Orchestrator. First match wins; rule order matches daily_prompt.md step 4.
# ---------------------------------------------------------------------------


def apply_tier_1(
    rows: List[JobRow],
    cfg: dict,
    seen_ids: Optional[Set[str]] = None,
) -> Tuple[List[JobRow], List[Dropped]]:
    """Apply all 5 Tier-1 hard-exclusion rules.

    Args:
        rows: Inbound parsed job rows (LinkedIn email cards + ATS rows).
        cfg: Parsed ``filters.yaml`` (use ``yaml.safe_load``).
        seen_ids: Set of job_ids already surfaced (from
            ``state/seen_jobs.json``). Pass ``None`` or an empty set in
            dry-run mode to skip the ``already_seen`` check.

    Returns:
        ``(survivors, dropped)`` — survivors retain original input order;
        dropped lists carry one record per rejected row (first-match-wins,
        so each rejected row appears exactly once in ``dropped``).
    """
    seen: Set[str] = seen_ids or set()
    survivors: List[JobRow] = []
    dropped: List[Dropped] = []

    # Order mirrors daily_prompt.md step 4 bullets 1-5.
    for row in rows:
        drop_record: Optional[Dropped] = (
            check_excluded_companies(row, cfg)
            or check_recruiter_middlemen(row, cfg)
            or check_title_skip_keywords(row, cfg)
            or check_location_blocks(row, cfg)
            or check_already_seen(row, seen)
        )
        if drop_record is None:
            survivors.append(row)
        else:
            dropped.append(drop_record)

    return survivors, dropped


if __name__ == "__main__":  # pragma: no cover
    import doctest

    doctest.testmod(verbose=True)
