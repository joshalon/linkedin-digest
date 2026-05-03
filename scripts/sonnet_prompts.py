"""Per-ambiguity-reason prompt templates for the Sonnet ambiguous-resolver.

Phase 3 of the linkedin-digest architecture migration. Each template wraps:

  * A shared strategic-context preamble (the user's role-fit profile, the
    2-Signal pattern, geo) — about 300 tokens.
  * A focused yes/no question per ``ambiguity_reason`` so Sonnet does not
    re-evaluate the entire row.
  * Per-rule supporting context (e.g. VC verification heuristics for the
    geographic affiliation filter, role-fit definitions for role_category_mismatch).
  * The job row's identifying fields plus the per-rule ``context`` dict
    that Tier 2 / Tier 3 emitted alongside the Ambiguous record.
  * Optional JD body text, lazy-fetched only when the template requires it.

Each rendered template stays well under ~2000 tokens (the body of the JD
is the dominant variable; we hard-truncate to 6000 chars so the total
prompt stays < ~3000 tokens worst case).

The output schema is fixed across every template — Sonnet returns a
single-line JSON object with ``verdict``, ``confidence``, ``reasoning``.
Phase 4 (Opus synthesizer) consumes that schema directly.

Source-of-truth references used by templates:

  * docs/RULE_CLASSIFICATION.md
  * playbook/USER_PROFILE.md
  * playbook/VC_FILTER_CHEAT_SHEET.md
  * playbook/FORBIDDEN_CLAIMS.md
  * playbook/JD_EVALUATION_HEURISTICS.md

Templates do NOT re-load these files at render time — the relevant
heuristics are inlined per-template so the resolver does not need
repository-state access at runtime.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

# ---------------------------------------------------------------------------
# Shared building blocks
# ---------------------------------------------------------------------------

# ~280 tokens. Used by every template. Captures the user's geo, role fit, and
# the strategic 2-Signal pattern that drives borderline decisions.
# Populate from playbook/USER_PROFILE.md before deploying.
SHARED_PREAMBLE = """You are evaluating a single LinkedIn job posting on behalf of the user,
based in <HOME_LOCATION>. The user's job-search strategy is documented in
playbook/USER_PROFILE.md. Key facts:

- Location: <HOME_LOCATION>. Remote preferred. Hybrid acceptable only within
  the configured commute radius (max 2 days/week). See USER_PROFILE.md for
  exact commute rules and acceptable metros.
- Experience level: Configured in USER_PROFILE.md (example: ~2 years backend SWE).
  Skip requirements above the configured experience ceiling.
- Primary fit: Configured in USER_PROFILE.md (example: AI Product Manager,
  AI Implementation Consultant, Solutions Engineer, AI Adoption Analyst,
  Backend SWE at AI-native shops naming specific tools in JD).
- Avoid: Configured in USER_PROFILE.md (example: pure ML/GenAI Engineer,
  Sales Ops/RevOps, team-lead roles, LeetCode-style coding assessments).
- 2-Signal pattern: a JD only counts as AI-native if at least TWO
  independent signals corroborate it (named tool, named workflow,
  AI-fluent leadership, etc.). One scattered AI mention is NOT enough.
- Hard filters: geographic affiliation exclusions (see playbook/VC_FILTER_CHEAT_SHEET.md),
  defense/weapons companies, and any other categories in USER_PROFILE.md sec 4.
- Honesty rule: The user uses AI tools to direct architecture; they do
  NOT hand-code certain framework internals. A JD that demands those
  skills as REQUIRED cannot be applied to honestly. See FORBIDDEN_CLAIMS.md.

You will be asked ONE focused question. Answer only that question."""


OUTPUT_SCHEMA = """Return ONLY a JSON object on a single line, no prose, no markdown fence:
{"verdict": "fit"|"skip"|"ambiguous_unresolved",
 "confidence": <integer 0-10>,
 "reasoning": "<one sentence, max 30 words>"}

If the available signals are genuinely insufficient, return
verdict="ambiguous_unresolved" with confidence=0. Do not guess."""


def _row_block(row: Dict[str, Any]) -> str:
    """Render a compact identifying-fields block for the prompt."""
    fields = ("title", "company", "location", "workplace_type", "url",
              "salary_low", "salary_high", "source")
    lines = []
    for f in fields:
        v = row.get(f)
        if v in (None, ""):
            continue
        lines.append(f"  {f}: {v}")
    return "Job row:\n" + "\n".join(lines) if lines else "Job row: (empty)"


def _context_block(context: Dict[str, Any]) -> str:
    """Render the per-rule context dict as a JSON-style block."""
    if not context:
        return "Per-rule context: (empty)"
    import json as _json

    try:
        body = _json.dumps(context, indent=2, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        body = repr(context)
    return f"Per-rule context:\n{body}"


_JD_TRUNCATE_CHARS = 6000


def _jd_block(jd_text: Optional[str]) -> str:
    """Render a JD body block, truncated to keep prompt size bounded."""
    if not jd_text:
        return "JD body: (not fetched / empty)"
    body = jd_text.strip()
    if len(body) > _JD_TRUNCATE_CHARS:
        body = body[:_JD_TRUNCATE_CHARS] + "\n\n[... truncated ...]"
    return f"JD body (truncated to {_JD_TRUNCATE_CHARS} chars max):\n{body}"


# ---------------------------------------------------------------------------
# Per-ambiguity-reason templates. One function per ambiguity_reason.
# Each returns the full prompt string.
# ---------------------------------------------------------------------------


def template_geographic_affiliation_exclusion(
    row: Dict[str, Any], context: Dict[str, Any], jd_text: Optional[str]
) -> str:
    """Geographic affiliation exclusion filter.

    The user configures a set of geographic affiliation exclusions in
    playbook/VC_FILTER_CHEAT_SHEET.md. This template evaluates whether a
    company trips any configured exclusion (e.g. country-of-founding, VC
    backer with an office in an excluded region, state-connected funding).

    The specific exclusion criteria (country names, VC names, funding bodies)
    are defined in the user's VC_FILTER_CHEAT_SHEET.md. This template uses
    EXAMPLE_COUNTRY as a placeholder — replace with the actual exclusion
    criteria from your playbook before deploying.
    """
    company = row.get("company") or context.get("company") or "(unknown)"
    return f"""{SHARED_PREAMBLE}

QUESTION: Does the company "{company}" have material geographic affiliation
that trips the user's hard exclusion filter?

The geographic affiliation filter is from playbook/VC_FILTER_CHEAT_SHEET.md
and applies to:
  (a) Companies founded in an excluded region (see KNOWN_EXCLUDED in cheat sheet).
  (b) Companies whose backing investor has an office in an excluded region
      (e.g. if InvestorX has an office in ExcludedCity, ANY InvestorX-backed
      company trips the filter).
  (c) Direct funding from a VC based exclusively in an excluded region.
  (d) Companies funded by government-connected bodies from excluded regions.

Watch-list investors require verification before clearing — see WATCH_LIST
section of VC_FILTER_CHEAT_SHEET.md.

Sovereign wealth funds and other fund types exempted by the user are listed
in the CLEAN section of VC_FILTER_CHEAT_SHEET.md. Do NOT trip the filter
for those.

Use ONLY the company name, the row metadata below, and any plausible
inference from your training knowledge of the company's funding history
and headquarters. Do not fabricate citations.

{_row_block(row)}
{_context_block(context)}
{_jd_block(jd_text)}

Decision policy:
  verdict="skip"  -> material affiliation with an excluded region is present
                     (or strongly implied by known investor footprint).
  verdict="fit"   -> company is clearly clean of any configured exclusion.
  verdict="ambiguous_unresolved" -> you cannot determine from available
                     signals; surface for Opus / human review.

{OUTPUT_SCHEMA}"""


def template_role_category_mismatch(
    row: Dict[str, Any], context: Dict[str, Any], jd_text: Optional[str]
) -> str:
    title = row.get("title") or context.get("title") or "(unknown)"
    title_class = context.get("title_match_class", "other")
    return f"""{SHARED_PREAMBLE}

QUESTION: Does this role belong to one of the user's PRIMARY or ACCEPTABLE
target categories, given the JD body (not just the title)?

Primary targets (highest fit) — configured in USER_PROFILE.md:
  - AI Product Manager / GenAI Product Manager
  - Technical Product Manager (AI-flavored)
  - AI Implementation Consultant / Implementation Specialist
  - Solutions Engineer (AI-focused) / Customer Engineer (AI)
  - AI Adoption Analyst / AI Change Manager
  - Senior Operations Analyst on an AI-enabled team

Acceptable targets — configured in USER_PROFILE.md:
  - Business Systems Analyst (with AI / automation focus)
  - Process Automation Analyst
  - AI Strategy Analyst
  - Backend SWE at AI-native company explicitly naming target tools in JD
  - Domain-adjacent backend SWE (see USER_PROFILE.md for adjacency rules)

Avoid — configured in USER_PROFILE.md:
  - Pure AI / ML / GenAI Engineer (drills on transformers / RAG internals)
  - Data Engineer with required Kafka/Spark/Databricks
  - Senior SWE requiring 5+ years
  - Sales Ops / RevOps (Salesforce-heavy)
  - Roles whose interview process requires LeetCode / coding assessment
  - Roles requiring deep internals of transformers / fine-tuning / RAG / vector DBs

The deterministic title classifier marked this title as
title_match_class="{title_class}". Use the JD body to confirm or
override that classification.

{_row_block(row)}
{_context_block(context)}
{_jd_block(jd_text)}

Decision policy:
  verdict="fit"   -> JD body confirms this is a primary or acceptable
                     target (not just title-superficial).
  verdict="skip"  -> JD body reveals this is in the avoid list, or it's
                     a different role wearing a friendly title.
  verdict="ambiguous_unresolved" -> JD body does not give enough signal.

{OUTPUT_SCHEMA}"""


def template_forbidden_claims(
    row: Dict[str, Any], context: Dict[str, Any], jd_text: Optional[str]
) -> str:
    return f"""{SHARED_PREAMBLE}

QUESTION: Would applying to this role REQUIRE the user to make a claim
forbidden by playbook/FORBIDDEN_CLAIMS.md?

Forbidden REQUIRED-skill claims (apply only when these appear as
required, not preferred / nice-to-have) — see FORBIDDEN_CLAIMS.md for
the complete list. Examples:
  - Skills the user explicitly cannot defend in a technical interview
  - Framework internals they haven't implemented from scratch
  - Certifications they don't hold when listed as required
  - Languages listed as required with no OR-alternative in the defensible stack

The user's defensible stack is listed in USER_PROFILE.md under
"Defensible Technical Skills".

Note: forbidden claims are only triggered when listed under REQUIRED /
must-have / minimum qualifications. Same skill listed as "preferred"
or "nice to have" does NOT trigger the filter.

{_row_block(row)}
{_context_block(context)}
{_jd_block(jd_text)}

Decision policy:
  verdict="skip"  -> a forbidden skill is in REQUIRED qualifications.
  verdict="fit"   -> JD's required section is clean of forbidden items
                     (preferred-section mentions are fine).
  verdict="ambiguous_unresolved" -> required section unparseable.

{OUTPUT_SCHEMA}"""


def template_commute_hybrid_days(
    row: Dict[str, Any], context: Dict[str, Any], jd_text: Optional[str]
) -> str:
    return f"""{SHARED_PREAMBLE}

QUESTION: This role is hybrid but the deterministic parser could not
extract days_per_week from the JD or row metadata, so it defaulted to 3.
Does the JD actually specify a days-per-week cadence, and does that
cadence comply with the user's commute rules?

Commute rules (from playbook/USER_PROFILE.md and docs/RULE_CLASSIFICATION.md):
  - Hybrid acceptable: max 2 days/week, in the configured acceptable radius.
    See USER_PROFILE.md and filters.yaml for exact region list.
  - Hybrid 2 days requires salary midpoint >= configured minimum (else drop).
  - Hybrid 3+ days/week is a drop, regardless of salary.
  - NYC hybrid is a drop if configured as over-radius.

The location for this role is "{context.get('location', row.get('location', ''))}";
deterministic default was {context.get('defaulted_days_per_week', 3)} days/week.

{_row_block(row)}
{_context_block(context)}
{_jd_block(jd_text)}

Decision policy:
  verdict="fit"   -> JD specifies <=2 days/week AND location is in an
                     acceptable region AND salary >= configured minimum (if 2 days).
  verdict="skip"  -> JD specifies 3+ days/week, OR location is over-radius,
                     OR <=2 days but salary below minimum with no override.
  verdict="ambiguous_unresolved" -> JD body still does not specify days.

{OUTPUT_SCHEMA}"""


def template_commute_workplace_unclear(
    row: Dict[str, Any], context: Dict[str, Any], jd_text: Optional[str]
) -> str:
    return f"""{SHARED_PREAMBLE}

QUESTION: This row's workplace type is "unclear" and its location is
outside the user's commute radius. From the JD body / row metadata, is the
role actually fully remote, or does it require any in-office presence?

Commute rules:
  - Fully remote: keep regardless of location string.
  - Hybrid / onsite outside the configured acceptable radius is a drop.
    See USER_PROFILE.md and filters.yaml commute_rule for the acceptable regions.

Location: "{context.get('location', row.get('location', ''))}"
Radius classification: "{context.get('radius', 'over')}"

{_row_block(row)}
{_context_block(context)}
{_jd_block(jd_text)}

Decision policy:
  verdict="fit"   -> JD confirms fully remote (no in-office requirement).
  verdict="skip"  -> JD reveals onsite or hybrid expectation outside radius.
  verdict="ambiguous_unresolved" -> JD does not clarify modality.

{OUTPUT_SCHEMA}"""


def template_regional_industry_avoidance(
    row: Dict[str, Any], context: Dict[str, Any], jd_text: Optional[str]
) -> str:
    employer = context.get("matched_employer", row.get("company", "?"))
    title = context.get("title", row.get("title", "?"))
    return f"""{SHARED_PREAMBLE}

QUESTION: This role is at a legacy-industry employer
("{employer}") with an analyst-flavored title ("{title}") that does
NOT match the explicit skip term list. Per playbook/USER_PROFILE.md, the
legacy-industry auto-skip applies UNLESS:
  - Salary disclosed >= configured hybrid floor, AND
  - Modern stack (Python / cloud / AI) is named in the JD.

If the title is genuinely AI/automation-flavored AND both conditions
hold, this is a fit. Otherwise it's the legacy-analyst pattern.

Legacy-industry employers are configured in filters.example.yaml regional_industry_avoidance.employers.

{_row_block(row)}
{_context_block(context)}
{_jd_block(jd_text)}

Decision policy:
  verdict="fit"   -> title is AI/automation-flavored AND salary >= configured floor AND
                     modern stack named.
  verdict="skip"  -> legacy analyst pattern (no AI/automation framing,
                     or under salary floor, or legacy stack).
  verdict="ambiguous_unresolved" -> cannot determine without JD body.

{OUTPUT_SCHEMA}"""


def template_defense_borderline(
    row: Dict[str, Any], context: Dict[str, Any], jd_text: Optional[str]
) -> str:
    signal = context.get("signal", "(unknown)")
    return f"""{SHARED_PREAMBLE}

QUESTION: This JD contained exactly ONE high-weight defense signal
("{signal}"). One signal alone is below the deterministic 2-of-N
threshold, but a single high-weight signal can mean either (a) the
company's primary mission is defense / weapons (skip per the user's ethics
filter) or (b) defense is mentioned only as one customer segment among
many in a passing mention (keep).

Read the JD body. Decide whether defense / weapons / DoD work is the
company's CORE business or a tangential customer segment.

The ethics filter (playbook/USER_PROFILE.md sec 4): permanent skip on
companies whose products are used to kill people, plus their
subsidiaries. See USER_PROFILE.md and filters.yaml excluded_companies for
the specific list.

{_row_block(row)}
{_context_block(context)}
{_jd_block(jd_text)}

Decision policy:
  verdict="skip"  -> defense / weapons is a core business or business
                     unit; signal is load-bearing.
  verdict="fit"   -> signal is a passing mention of one customer
                     segment among many; core business is civilian.
  verdict="ambiguous_unresolved" -> JD body unclear on company mission.

{OUTPUT_SCHEMA}"""


def template_startup_intensity(
    row: Dict[str, Any], context: Dict[str, Any], jd_text: Optional[str]
) -> str:
    signals = context.get("signals_observed", [])
    midpoint = context.get("salary_midpoint")
    return f"""{SHARED_PREAMBLE}

QUESTION: This early-stage startup tripped weak intensity signals
({signals}) — funding stage named, weak equity language present, no
technical-interview signal. Salary midpoint: {midpoint}.

The startup_intensity_skip rule fires when 2-of-3 signals corroborate
that the role expects equity-heavy comp + below-market base + heavy
interview process. We are below threshold; the question is whether the
JD's equity language is genuinely "prominent" or just boilerplate.

Boilerplate: "We offer competitive equity" appearing once in the
benefits section.

Prominent: a section explaining that compensation is weighted toward
equity, or framing equity as a meaningful part of the package.

{_row_block(row)}
{_context_block(context)}
{_jd_block(jd_text)}

Decision policy:
  verdict="skip"  -> equity language is genuinely prominent OR midpoint
                     is materially below the configured salary target floor.
  verdict="fit"   -> equity mention is boilerplate AND comp is in range.
  verdict="ambiguous_unresolved" -> JD comp section unclear.

{OUTPUT_SCHEMA}"""


def template_specified_offices(
    row: Dict[str, Any], context: Dict[str, Any], jd_text: Optional[str]
) -> str:
    trigger = context.get("trigger", "(unknown)")
    window = context.get("window", "")
    cities = context.get("cities_extracted", [])
    return f"""{SHARED_PREAMBLE}

QUESTION: This JD contained a proximity-trigger phrase ("{trigger}")
followed by a closed city list, but the deterministic regex extracted
fewer than 2 city names from the 50-word window. Read the window text
and decide whether ANY of the cities named are also in the user's
location_blocks list (cities that are NOT in the acceptable commute radius).

Window (50 words after trigger):
  {window}

Cities the deterministic regex matched: {cities}

{_row_block(row)}
{_context_block(context)}
{_jd_block(jd_text)}

Decision policy:
  verdict="skip"  -> the closed city list contains a non-acceptable
                     metro AND no acceptable metro overrides it.
  verdict="fit"   -> all cities in the closed list are inside the user's
                     acceptable radius / acceptable regions.
  verdict="ambiguous_unresolved" -> window text genuinely unparseable.

{OUTPUT_SCHEMA}"""


def template_team_lead_paraphrase(
    row: Dict[str, Any], context: Dict[str, Any], jd_text: Optional[str]
) -> str:
    title = context.get("title", row.get("title", "?"))
    paraphrase = context.get("paraphrase", "(unknown)")
    return f"""{SHARED_PREAMBLE}

QUESTION: This role's title ("{title}") is PM / Lead / EM-adjacent
AND the JD body contains the people-management paraphrase
"{paraphrase}", but none of the literal jd_skip_phrases fired. Is the
paraphrase load-bearing — i.e., does the JD genuinely require the user to
manage / mentor / grow a team as part of the role — or is it an
incidental mention?

The team-lead gate (playbook/USER_PROFILE.md sec 4): any role
requiring "managing, mentoring, and growing a team" or "lead/mentor
engineers" as a REQUIRED qualification is an auto-skip, regardless of
IC title. Optional / preferred mentions of mentorship are fine.

{_row_block(row)}
{_context_block(context)}
{_jd_block(jd_text)}

Decision policy:
  verdict="skip"  -> JD requires people-management or directly leading
                     a team as a primary responsibility.
  verdict="fit"   -> mentorship is mentioned only as a soft preference,
                     OR the role is genuinely IC with no team-lead duty.
  verdict="ambiguous_unresolved" -> JD body too vague to call.

{OUTPUT_SCHEMA}"""


def template_ai_native_gate_b(
    row: Dict[str, Any], context: Dict[str, Any], jd_text: Optional[str]
) -> str:
    framework = context.get("framework", "?")
    bullet = context.get("bullet", "")
    multi_line = context.get("multi_line", False)
    section = context.get("section", "?")
    return f"""{SHARED_PREAMBLE}

QUESTION: Does the AI-native eligibility gate (Gate B) FAIL or PASS for
this role? The Gate-B framework phrase "{framework}" appears in a
bullet that the structural parser flagged as ambiguous (section=
"{section}", multi_line={multi_line}). The parser could not confirm an
OR-alternative defensible path on the same bullet.

Gate B logic (docs/RULE_CLASSIFICATION.md§ai_native_eligibility_gate):
  - If the framework requirement (e.g. "deep LangChain experience",
    "build RAG pipelines from scratch", "fine-tune transformers") is
    REQUIRED with NO defensible alternative on the SAME bullet, the
    gate FAILS and the AI-native boost is suppressed. The role can
    still surface (just without the boost).
  - If the same bullet contains an OR / "or equivalent" alternative
    pointing to a defensible skill (see USER_PROFILE.md for the
    defensible stack), the gate PASSES.

The matched bullet:
  "{bullet}"

{_row_block(row)}
{_context_block(context)}
{_jd_block(jd_text)}

Decision policy:
  verdict="skip"  -> gate FAILS (suppress boost; surface as "fit" but
                     downgraded). Use "skip" semantically as "gate
                     fails" — Phase 4 will translate.
  verdict="fit"   -> gate PASSES (allow the AI-native boost).
  verdict="ambiguous_unresolved" -> bullet text genuinely unreadable.

NOTE: For this template only, "skip" means "gate fails / suppress
boost", NOT "drop the row". Phase 4 (Opus) understands the convention.

{OUTPUT_SCHEMA}"""


def template_cattle_call_trajectory(
    row: Dict[str, Any], context: Dict[str, Any], jd_text: Optional[str]
) -> str:
    total = context.get("total")
    past_day = context.get("past_day")
    email_hint = context.get("email_hint")
    harvested_from = context.get("harvested_from")
    return f"""{SHARED_PREAMBLE}

QUESTION: Should the cattle-call cap=3 apply to this role given the
applicant trajectory? Inputs:
  total applicants: {total}
  past-24h applicants: {past_day}
  email-card hint: {email_hint}
  harvest source: {harvested_from}

The trajectory-risk predicate fires when applicant velocity suggests
the role will become saturated quickly even if the current absolute
counts are below the hard ceilings. The cap=3 outcome is conservative:
the role still surfaces but the score is capped so it does not push
above better-targeted roles.

A no-cap verdict is appropriate ONLY if you can determine the email
hint was a stale aggregate (e.g. counts show the role has been open
for weeks with no new applicants in past_day, suggesting velocity has
stalled).

{_row_block(row)}
{_context_block(context)}
{_jd_block(jd_text)}

Decision policy:
  verdict="skip"  -> apply cap=3 (trajectory genuinely concerning).
                     Phase 4 translates "skip" to cap=3 here.
  verdict="fit"   -> trajectory has stalled / hint was stale; no cap.
  verdict="ambiguous_unresolved" -> insufficient evidence to call.
                     Resolver will substitute the conservative
                     default (cap=3) per RULE_CLASSIFICATION.md.

{OUTPUT_SCHEMA}"""


# ---------------------------------------------------------------------------
# Public dispatch table
# ---------------------------------------------------------------------------


PROMPT_TEMPLATES: Dict[str, Callable[[Dict[str, Any], Dict[str, Any], Optional[str]], str]] = {
    # JUDGMENT (always-escalate)
    "always_escalate_geographic_affiliation_exclusion": template_geographic_affiliation_exclusion,
    "always_escalate_role_category": template_role_category_mismatch,
    "always_escalate_forbidden_claims": template_forbidden_claims,
    # HYBRID Tier 2 commute
    "hybrid_days_per_week_unspecified": template_commute_hybrid_days,
    "workplace_type_unclear_over_radius": template_commute_workplace_unclear,
    # HYBRID Tier 2 employer / body
    "regional_industry_unlisted_analyst_title": template_regional_industry_avoidance,
    "single_defense_signal_passing_context": template_defense_borderline,
    "weak_equity_with_funding_signal": template_startup_intensity,
    "closed_city_list_unparseable": template_specified_offices,
    "people_management_paraphrase_no_literal_match": template_team_lead_paraphrase,
    # HYBRID Tier 3
    "ai_native_gate_b_undefended_or_ambiguous": template_ai_native_gate_b,
    "cattle_call_trajectory_risk": template_cattle_call_trajectory,
    # rule_runtime_error: NO template — sonnet_resolver short-circuits and
    # routes directly to Opus with verdict="ambiguous_unresolved" and a note.
}


# Templates whose question genuinely needs the JD body. Lazy-fetch is
# driven from this set in sonnet_resolver.resolve_one.
_JD_REQUIRED_REASONS = frozenset({
    "always_escalate_role_category",            # role-fit needs JD body
    "always_escalate_forbidden_claims",         # required-section detection
    "single_defense_signal_passing_context",    # context disambiguation
    "people_management_paraphrase_no_literal_match",  # paraphrase context
    "ai_native_gate_b_undefended_or_ambiguous",  # bullet inspection
    "regional_industry_unlisted_analyst_title",  # AI/automation framing detection
    "weak_equity_with_funding_signal",          # equity-language prominence
    "closed_city_list_unparseable",             # the window only lives in JD body
    "hybrid_days_per_week_unspecified",         # explicit days extraction
    "workplace_type_unclear_over_radius",       # modality confirmation
})


def needs_jd_text(ambiguity_reason: str) -> bool:
    """Per-template flag: does this template's question require the JD body?

    Used by sonnet_resolver for Pattern A (lazy fetch) telemetry. Templates
    that operate purely on row metadata + context dict (e.g. geographic
    affiliation, cattle-call trajectory) skip the fetch.
    """
    return ambiguity_reason in _JD_REQUIRED_REASONS


# ---------------------------------------------------------------------------
# Test helper — synthetic row + context for benchmarking. Not used in
# production; sonnet_resolver imports this only when --benchmark is set.
# ---------------------------------------------------------------------------


def synthetic_geo_affiliation_row(idx: int) -> Dict[str, Any]:
    """Construct a synthetic geographic_affiliation_exclusion row for benchmarking.

    Uses illustrative companies with a mix of obviously-clean and potentially
    ambiguous funding histories. Replace with companies relevant to your own
    exclusion criteria when adapting this system.
    """
    companies = [
        ("ExampleCorp", "hypothetical company for testing"),
        ("AnotherCo", "hypothetical company with diverse investors"),
        ("AIStartup Inc", "AI lab, US-based investors"),
        ("TechPlatform", "SaaS platform, public company"),
        ("CloudProvider", "cloud infrastructure, US public"),
        ("DataTools Co", "data tooling, PE-backed"),
        ("ObservabilityCo", "observability SaaS, public"),
        ("InfraTooling", "infrastructure tooling, public"),
        ("PaymentsCo", "payments infrastructure, public"),
        ("CollabSaaS", "collaboration platform, public"),
    ]
    name, blurb = companies[idx % len(companies)]
    return {
        "job_id": f"bench-{idx}",
        "title": "AI Implementation Consultant",
        "company": name,
        "location": "Remote (US)",
        "workplace_type": "fully_remote",
        "url": f"https://example.com/jobs/{idx}",
        "salary_low": 110_000,
        "salary_high": 140_000,
        "source": "linkedin",
        "_blurb": blurb,
    }
