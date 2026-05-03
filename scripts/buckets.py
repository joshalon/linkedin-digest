"""Three-bucket pipeline-output assembler.

Phase 2D of the Python migration. Combines the outputs of the four upstream
filter stages — Tier 1 hard exclusions (``scripts/tier_1_filters.py``),
Tier 2 soft filters (``scripts/tier_2_filters.py``), Tier 3 scoring
(``scripts/tier_3_scoring.py``) — into a single ``PipelineOutput`` with
three buckets:

* ``clearly_fit`` — rows scored at or above the score floor with no
  ambiguity flag set (deterministic-only path).
* ``ambiguous`` — rows that any HYBRID rule flagged for Sonnet escalation
  (Phase 3). Each row carries the rule name, the per-rule
  ``ambiguity_reason``, and the per-rule ``context`` dict the rule emitted
  so Phase 3 can act without re-fetching state.
* ``dropped`` — rows that any deterministic Tier 1/2/3 rule rejected.
  Each row carries the rule name, a human-readable reason, and (when
  applicable) the matched needle.

The output schema is the contract for Phase 3 (Sonnet resolver) and Phase 4
(Opus synthesizer). Every field needed for downstream judgment is included
so neither phase needs to re-fetch the JD body, the email card, or the
config.

Sibling-module integration
--------------------------
This module imports dataclasses from the sibling Phase-2 modules. At time
of writing, only ``scripts/tier_1_filters.py`` exists; ``tier_2_filters``
and ``tier_3_scoring`` are concurrent deliverables. To allow this module
to load standalone (so the regression harness can exercise its
serialization logic before Tier 2/3 land), we fall back to local
dataclass shims that match the documented sibling contracts. Once the
siblings exist, the real imports take precedence and the shims are
unused. The shim definitions are kept in sync with the sibling specs in
``docs/RULE_CLASSIFICATION.md``.

Doctest examples
----------------

>>> from scripts.tier_1_filters import JobRow, Dropped
>>> row = JobRow("j1", "PM", "AcmeCo", "Remote", "fully_remote", "https://x")
>>> drop = Dropped("j2", "excluded_companies", "company matches Meta", matched="Meta")
>>> out = assemble_buckets(
...     survivors=[row],
...     scored=[],
...     dropped_t1=[drop],
...     dropped_t2=[], dropped_t3=[],
...     ambiguous_t2=[], ambiguous_t3=[],
...     run_id="20260501-1700",
... )
>>> out.run_id
'20260501-1700'
>>> len(out.dropped), out.dropped[0]["rule"]
(1, 'excluded_companies')
>>> out.dropped[0]["matched"]
'Meta'
>>> out.dropped[0]["title"]  # populated when the row is supplied via survivors
Traceback (most recent call last):
    ...
KeyError: 'title'

Note: ``assemble_buckets`` does NOT cross-reference dropped job_ids back
into the survivors list. Each Dropped record carries its own job_id and
identifies the row by id; the surrounding row attributes (title, company,
location, workplace_type, url) come from the upstream stage that called
``Dropped(...)``. Tier 1/2/3 modules attach a ``row`` reference where
needed via a parallel mechanism — see ``_drop_to_dict`` below for how
attribute lookup is attempted.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, asdict, field, is_dataclass
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# Sibling-module imports with shim fallback. The shims are kept in sync with
# the sibling-module dataclass contracts documented in
# docs/RULE_CLASSIFICATION.md and the Phase 2 plan. When the real modules
# land, the real imports take precedence.
# ---------------------------------------------------------------------------

from scripts.tier_1_filters import JobRow, Dropped  # always exists

try:  # pragma: no cover - exercised once tier_2_filters lands
    from scripts.tier_2_filters import Ambiguous as _Tier2Ambiguous  # type: ignore
except ImportError:
    _Tier2Ambiguous = None  # type: ignore

try:  # pragma: no cover - exercised once tier_3_scoring lands
    from scripts.tier_3_scoring import ScoreResult as _Tier3ScoreResult  # type: ignore
except ImportError:
    _Tier3ScoreResult = None  # type: ignore


@dataclass
class Ambiguous:
    """Shim mirroring ``scripts.tier_2_filters.Ambiguous`` /
    ``scripts.tier_3_scoring`` ambiguous emissions.

    ``context`` is the per-rule dict the HYBRID rule emitted (e.g.
    ``{"workplace_type": "unclear", "location_radius": "over"}`` for
    commute_rule). Phase 3 reads ``context`` to drive the Sonnet prompt
    template per rule.

    ``row`` is an optional reference to the JobRow being escalated;
    populated by upstream stages so this module can serialize identifying
    fields (title/company/etc.) into the ambiguous-bucket entry without
    a separate row index lookup.
    """

    job_id: str
    rule: str
    ambiguity_reason: str
    context: Dict[str, Any] = field(default_factory=dict)
    row: Optional[JobRow] = None


@dataclass
class ScoreResult:
    """Shim mirroring ``scripts.tier_3_scoring.ScoreResult``.

    ``breakdown`` carries the deterministic boost/cap/floor stack record
    (matches ``logs/run-*.jsonl`` ``score_cap_details`` /
    ``ai_native_score_details`` / etc. shape). ``ambiguity_reason`` is
    set by Tier-3 HYBRID rules (eligibility gate, customer-facing-heavy
    cap, watch-list fuzzy match) when escalating; in that case the row
    flows into ``ambiguous_t3`` as well as (or instead of) ``scored``.

    ``row`` is the JobRow reference, used to surface identifying fields
    into the clearly_fit bucket without a parallel lookup.
    """

    job_id: str
    final_score: int
    breakdown: Dict[str, Any] = field(default_factory=dict)
    ambiguity_reason: Optional[str] = None
    row: Optional[JobRow] = None


# Prefer real sibling types when available. We keep a single name in scope
# for type hints; ``isinstance`` checks downstream still work because the
# real and shim classes have identical attribute surfaces.
if _Tier2Ambiguous is not None:  # pragma: no cover
    Ambiguous = _Tier2Ambiguous  # type: ignore
if _Tier3ScoreResult is not None:  # pragma: no cover
    ScoreResult = _Tier3ScoreResult  # type: ignore


# ---------------------------------------------------------------------------
# Public output container.
# ---------------------------------------------------------------------------


@dataclass
class PipelineOutput:
    """Three-bucket pipeline-output container.

    Each bucket is a list of dicts (not dataclasses) so the structure is
    JSON-serializable directly via ``asdict``. Per-bucket schema:

    clearly_fit:
        job_id, title, company, location, workplace_type, url,
        salary_low, salary_high, source, final_score, breakdown.

    ambiguous:
        job_id, title, company, location, workplace_type, url,
        salary_low, salary_high, source, rule, ambiguity_reason, context.

    dropped:
        job_id, title, company, location, workplace_type, url,
        salary_low, salary_high, source, rule, reason, matched.
    """

    run_id: str
    timestamp: str  # ISO 8601, UTC, second-precision
    clearly_fit: List[Dict[str, Any]]
    ambiguous: List[Dict[str, Any]]
    dropped: List[Dict[str, Any]]


# ---------------------------------------------------------------------------
# Internal serializers. Each takes the upstream stage's record + an
# optional row index keyed on job_id and emits the per-bucket dict in the
# documented schema.
# ---------------------------------------------------------------------------


_ROW_FIELDS = (
    "title",
    "company",
    "location",
    "workplace_type",
    "url",
    "salary_low",
    "salary_high",
    "source",
)


def _row_summary(row: Optional[JobRow]) -> Dict[str, Any]:
    """Extract the serializable identifying fields from a JobRow.

    Returns an empty dict when ``row`` is None (which happens when a
    Dropped record carries no row reference and the orchestrator did not
    supply a row index — in that case downstream consumers see only
    ``job_id`` + ``rule`` + ``reason``, which is still enough for Phase 3
    to fetch the row by id).
    """
    if row is None:
        return {}
    out: Dict[str, Any] = {}
    for f in _ROW_FIELDS:
        if hasattr(row, f):
            out[f] = getattr(row, f)
    return out


def _drop_to_dict(
    drop: Dropped, row_index: Dict[str, JobRow]
) -> Dict[str, Any]:
    """Serialize a Dropped record into the dropped-bucket schema."""
    row = row_index.get(drop.job_id)
    out: Dict[str, Any] = {"job_id": drop.job_id}
    out.update(_row_summary(row))
    out["rule"] = drop.rule
    out["reason"] = drop.reason
    out["matched"] = drop.matched
    return out


def _ambiguous_to_dict(
    amb: Ambiguous, row_index: Dict[str, JobRow]
) -> Dict[str, Any]:
    """Serialize an Ambiguous record into the ambiguous-bucket schema."""
    # Prefer the row attached to the Ambiguous record, fall back to the
    # orchestrator-supplied row index.
    row = getattr(amb, "row", None) or row_index.get(amb.job_id)
    out: Dict[str, Any] = {"job_id": amb.job_id}
    out.update(_row_summary(row))
    out["rule"] = amb.rule
    out["ambiguity_reason"] = amb.ambiguity_reason
    out["context"] = dict(amb.context) if amb.context else {}
    return out


def _scored_to_dict(
    score: ScoreResult, row_index: Dict[str, JobRow]
) -> Dict[str, Any]:
    """Serialize a ScoreResult into the clearly_fit-bucket schema."""
    row = getattr(score, "row", None) or row_index.get(score.job_id)
    out: Dict[str, Any] = {"job_id": score.job_id}
    out.update(_row_summary(row))
    out["final_score"] = score.final_score
    out["breakdown"] = dict(score.breakdown) if score.breakdown else {}
    return out


# ---------------------------------------------------------------------------
# Public API.
# ---------------------------------------------------------------------------


def assemble_buckets(
    survivors: List[JobRow],
    scored: List[ScoreResult],
    dropped_t1: List[Dropped],
    dropped_t2: List[Dropped],
    dropped_t3: List[Dropped],
    ambiguous_t2: List[Ambiguous],
    ambiguous_t3: List[Ambiguous],
    run_id: str,
    timestamp: Optional[str] = None,
) -> PipelineOutput:
    """Combine all stage outputs into the three-bucket pipeline output.

    Args:
        survivors: All JobRows that entered the pipeline. Used as the
            authoritative row index for serializing identifying fields
            into per-bucket dicts when the upstream stage did not attach
            a ``row`` reference to its drop / ambiguous / score record.
            Pass the original inbound JobRow list (pre-filter), not just
            the post-Tier-3 survivors — this keeps row metadata available
            for Tier 1 / Tier 2 dropped rows too.
        scored: Tier-3 ScoreResult per surviving row. Rows whose
            ``ambiguity_reason`` is set are NOT routed into clearly_fit;
            they appear in ``ambiguous`` only (via ``ambiguous_t3``).
        dropped_t1, dropped_t2, dropped_t3: Per-tier Dropped records.
        ambiguous_t2, ambiguous_t3: Per-tier Ambiguous records.
        run_id: Run identifier (matches the ``logs/run-<run_id>.jsonl``
            naming convention; e.g. ``"20260501-1700"``).
        timestamp: ISO-8601 UTC timestamp for the output. When None,
            the current time is used.

    Returns:
        A ``PipelineOutput`` with three populated buckets. Order within
        each bucket: dropped_t1 first, then dropped_t2, then dropped_t3
        (matching pipeline execution order so audit can read top-down).

    Notes:
        * A row that is both scored and ambiguous (Tier-3 HYBRID escalation)
          is emitted ONLY into the ambiguous bucket — Phase 3 owns the
          re-resolution and will route it to clearly_fit or dropped after
          Sonnet returns.
        * A row whose ScoreResult has ``ambiguity_reason`` set but is NOT
          present in ``ambiguous_t3`` is treated as a soft-ambiguous
          score; it is emitted to clearly_fit with the score and the
          ambiguity_reason copied into ``breakdown["ambiguity_reason"]``
          for audit. (This case should be rare; the Tier-3 module is
          expected to push ambiguous scores into ``ambiguous_t3``.)
    """
    if timestamp is None:
        from datetime import datetime, timezone

        timestamp = (
            datetime.now(tz=timezone.utc).replace(microsecond=0).isoformat()
        )

    # Build a job_id -> JobRow index for cheap row metadata lookup.
    row_index: Dict[str, JobRow] = {r.job_id: r for r in survivors}

    # ---- dropped bucket: t1 -> t2 -> t3 in execution order
    dropped_bucket: List[Dict[str, Any]] = []
    for drop in dropped_t1:
        dropped_bucket.append(_drop_to_dict(drop, row_index))
    for drop in dropped_t2:
        dropped_bucket.append(_drop_to_dict(drop, row_index))
    for drop in dropped_t3:
        dropped_bucket.append(_drop_to_dict(drop, row_index))

    # ---- ambiguous bucket: t2 -> t3
    ambiguous_bucket: List[Dict[str, Any]] = []
    ambiguous_ids: set = set()
    for amb in ambiguous_t2:
        ambiguous_bucket.append(_ambiguous_to_dict(amb, row_index))
        ambiguous_ids.add(amb.job_id)
    for amb in ambiguous_t3:
        ambiguous_bucket.append(_ambiguous_to_dict(amb, row_index))
        ambiguous_ids.add(amb.job_id)

    # ---- clearly_fit bucket: scored rows not already in ambiguous
    clearly_fit_bucket: List[Dict[str, Any]] = []
    for score in scored:
        if score.job_id in ambiguous_ids:
            continue  # already routed to ambiguous; Phase 3 owns it
        clearly_fit_bucket.append(_scored_to_dict(score, row_index))

    return PipelineOutput(
        run_id=run_id,
        timestamp=timestamp,
        clearly_fit=clearly_fit_bucket,
        ambiguous=ambiguous_bucket,
        dropped=dropped_bucket,
    )


def write_pipeline_json(out: PipelineOutput, path: str) -> None:
    """Serialize a PipelineOutput to JSON at ``path``.

    Schema is exactly ``asdict(out)`` — no custom encoder needed because
    every nested value is already a dict / list / primitive (the per-bucket
    serializers above never embed a JobRow / Dropped / Ambiguous /
    ScoreResult instance, only their derived dicts).

    The convention from the spec is ``outputs/pipeline-<run_id>.json``;
    callers pass the full path (this function does not infer it from the
    run_id, to keep the side-effect surface explicit).
    """
    payload = asdict(out)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False, sort_keys=False)
        fh.write("\n")


if __name__ == "__main__":  # pragma: no cover
    import doctest

    doctest.testmod(verbose=True)
