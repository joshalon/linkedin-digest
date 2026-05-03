"""linkedin-digest deterministic pipeline.

Orchestrates Tier 1 -> Tier 2 -> Tier 3 across the modules built in Phase 2.
Zero Anthropic-quota tokens. Outputs three buckets:

    clearly_fit  -> rows that scored >= floor with no ambiguity markers
    ambiguous    -> rows flagged for Sonnet escalation (Phase 3)
    dropped      -> rows dropped by Tier 1/2/3 with rule + reason

Designed to replace the deterministic portion of the prior single-session
``claude -p`` pipeline. Per the architecture migration plan, Phase 3 (Sonnet
ambiguous-resolver) and Phase 4 (Opus digest synthesizer) consume this
output directly.

Usage:

    # As a library:
    from scripts.pipeline import run_pipeline
    output, jd_texts = run_pipeline(rows, cfg=cfg, seen_ids=seen_ids)

    # As a CLI: reads JSON list of rows from stdin, writes PipelineOutput
    # JSON to outputs/pipeline-<run_id>.json AND a JD-body lookup to
    # outputs/pipeline-<run_id>-jds.json (Pattern B — consumed by
    # sonnet_resolver.py via --jds-json):
    cat parsed_rows.json | python3 -m scripts.pipeline --run-id 20260501-1700
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import yaml

from scripts.tier_1_filters import JobRow, Dropped, apply_tier_1
from scripts.tier_2_filters import Ambiguous, apply_tier_2
from scripts.tier_3_scoring import ScoreResult, score_tier_3
from scripts.web_fetch import fetch_jd_text, fetch_jd_with_metadata
from scripts.buckets import assemble_buckets, write_pipeline_json, PipelineOutput


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FILTERS = REPO_ROOT / "filters.yaml"
DEFAULT_SEEN_LINKEDIN = REPO_ROOT / "state" / "seen_jobs.json"
DEFAULT_OUTPUTS_DIR = REPO_ROOT / "outputs"


def load_filters(path: Path = DEFAULT_FILTERS) -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


def load_seen_ids(*paths: Path) -> set:
    """Load the union of seen job_ids from one or more state files.

    Supports two file schemas:
      - Dict schema (current): {job_id: timestamp, ...} — keys are the job_ids.
        This is the format written by scripts/update_seen.py.
      - List schemas (legacy): [job_id, ...] or {"job_ids": [...]} or
        {"seen_ids": [...]}.

    Missing files are skipped silently — first-run semantics.
    Empty files return an empty set without raising.
    """
    seen: set = set()
    for p in paths:
        if not p.exists():
            continue
        try:
            with open(p) as f:
                data = json.load(f)
            if isinstance(data, dict):
                # Current schema: {job_id: timestamp} — keys are the job_ids.
                # Also handle legacy list-wrapper variants for forward compat.
                if "job_ids" in data:
                    ids = data["job_ids"]
                elif "seen_ids" in data:
                    ids = data["seen_ids"]
                else:
                    # Current schema: every key is a job_id.
                    ids = list(data.keys())
            else:
                # Plain list: [job_id, ...]
                ids = data
            for jid in ids:
                seen.add(str(jid))
        except (json.JSONDecodeError, OSError):
            continue
    return seen


def _row_from_dict(d: dict) -> JobRow:
    """Coerce an input dict into a JobRow. Unknown fields are preserved
    via setattr so downstream rules that consult arbitrary attributes
    (e.g. ``vc_recheck_required``, ``raw_score``) can read them.
    """
    known = {
        "job_id", "title", "company", "location", "workplace_type", "url",
        "salary_low", "salary_high", "description", "source",
        "ambiguity_reason",
    }
    base = {k: d.get(k) for k in known if k in d}
    base.setdefault("job_id", str(d.get("id") or d.get("url") or ""))
    base.setdefault("title", "")
    base.setdefault("company", "")
    base.setdefault("location", "")
    base.setdefault("workplace_type", "unclear")
    base.setdefault("url", "")
    base.setdefault("source", "linkedin")
    row = JobRow(**base)
    # Preserve extra attributes the rules may read.
    for k, v in d.items():
        if k not in known:
            setattr(row, k, v)
    return row


def fetch_jds_for(
    rows: Iterable[JobRow], timeout: int = 30
) -> tuple[Dict[str, str], Dict[str, bool]]:
    """Fetch JD body text for each row by URL.

    Returns ``(jd_texts, easy_apply_flags)`` where:
    - ``jd_texts``: dict job_id -> cleaned text (empty string on failure)
    - ``easy_apply_flags``: dict job_id -> bool (True = LinkedIn Easy Apply)

    Failures yield empty strings for text and False for easy_apply.
    Tier 3 rules degrade gracefully on empty text.
    """
    texts: Dict[str, str] = {}
    easy_apply: Dict[str, bool] = {}
    for r in rows:
        if not r.url:
            texts[r.job_id] = ""
            easy_apply[r.job_id] = False
            continue
        try:
            text, _, is_ea = fetch_jd_with_metadata(r.url, timeout=timeout)
        except Exception:
            text = ""
            is_ea = False
        texts[r.job_id] = text or (r.description or "")
        easy_apply[r.job_id] = is_ea
    return texts, easy_apply


def run_pipeline(
    rows: List[JobRow],
    cfg: dict,
    seen_ids: Optional[set] = None,
    *,
    run_id: Optional[str] = None,
    fetch_jds: bool = True,
    jd_timeout: int = 30,
) -> "tuple[PipelineOutput, Dict[str, str], Dict[str, bool]]":
    """Execute Tier 1 -> Tier 2 -> Tier 3 and return (PipelineOutput, jd_texts, easy_apply_flags).

    ``fetch_jds=True`` triggers per-row WebFetch via ``scripts.web_fetch``
    for rows that survive Tier 2. Set False in tests to skip network I/O;
    rows' ``description`` field is used as the JD text fallback.

    The second return value is the jd_texts dict (job_id -> body text) built
    during Tier 3 scoring. Callers can persist this as Pattern B jds.json for
    downstream layers (sonnet_resolver, opus_synthesizer) to consume without
    re-fetching.

    The third return value is easy_apply_flags (job_id -> bool) indicating
    whether each LinkedIn job uses Easy Apply. Always False for non-LinkedIn URLs.
    """
    run_id = run_id or datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")

    survivors_t1, dropped_t1 = apply_tier_1(rows, cfg, seen_ids=seen_ids)
    survivors_t2, dropped_t2, ambiguous_t2 = apply_tier_2(survivors_t1, cfg)

    if fetch_jds:
        jd_texts, easy_apply_flags = fetch_jds_for(survivors_t2, timeout=jd_timeout)
    else:
        jd_texts = {r.job_id: (r.description or "") for r in survivors_t2}
        easy_apply_flags: Dict[str, bool] = {r.job_id: False for r in survivors_t2}

    scored, dropped_t3, ambiguous_t3 = score_tier_3(
        survivors_t2, jd_texts, cfg
    )

    out = assemble_buckets(
        survivors=survivors_t2,
        scored=scored,
        dropped_t1=dropped_t1,
        dropped_t2=dropped_t2,
        dropped_t3=dropped_t3,
        ambiguous_t2=ambiguous_t2,
        ambiguous_t3=ambiguous_t3,
        run_id=run_id,
    )
    return out, jd_texts, easy_apply_flags


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description="linkedin-digest deterministic pipeline")
    p.add_argument("--input", type=Path, default=None,
                   help="Path to JSON list of rows (default: stdin)")
    p.add_argument("--run-id", type=str, default=None,
                   help="Run identifier (default: UTC timestamp)")
    p.add_argument("--filters", type=Path, default=DEFAULT_FILTERS,
                   help=f"Filters YAML (default: {DEFAULT_FILTERS})")
    p.add_argument("--no-fetch", action="store_true",
                   help="Skip WebFetch; use row.description as JD text")
    p.add_argument("--no-dedup", action="store_true",
                   help="Skip seen_ids dedup (dry-run semantics)")
    p.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUTS_DIR)
    args = p.parse_args(argv)

    cfg = load_filters(args.filters)
    seen_ids = None if args.no_dedup else load_seen_ids(DEFAULT_SEEN_LINKEDIN)

    if args.input:
        with open(args.input) as f:
            raw_rows = json.load(f)
    else:
        raw_rows = json.load(sys.stdin)
    if not isinstance(raw_rows, list):
        raise ValueError("Input must be a JSON list of row dicts")
    rows = [_row_from_dict(d) for d in raw_rows]

    run_id = args.run_id or datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    out, jd_texts, easy_apply_flags = run_pipeline(
        rows, cfg, seen_ids=seen_ids, run_id=run_id, fetch_jds=not args.no_fetch
    )

    args.output_dir.mkdir(parents=True, exist_ok=True)
    out_path = args.output_dir / f"pipeline-{run_id}.json"
    write_pipeline_json(out, str(out_path))

    # Pattern B persistence: write jd_texts to pipeline-<run_id>-jds.json so
    # downstream layers (sonnet_resolver, opus_synthesizer) can consume JD bodies
    # without re-fetching. Truncate to 6000 chars per row (matching opus_synthesizer
    # JD_MAX_CHARS) to keep file sizes reasonable.
    # Also embed is_easy_apply metadata under "__easy_apply__" key for downstream
    # layers to consume without re-fetching.
    jds_path = args.output_dir / f"pipeline-{run_id}-jds.json"
    JD_MAX = 6000
    jds_out: Dict[str, Any] = {
        jid: (body[:JD_MAX] if body and len(body) > JD_MAX else (body or ""))
        for jid, body in jd_texts.items()
    }
    # Embed Easy Apply flags as a reserved metadata key (not a job_id).
    jds_out["__easy_apply__"] = easy_apply_flags
    with open(jds_path, "w", encoding="utf-8") as fh:
        json.dump(jds_out, fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    print(json.dumps({
        "run_id": run_id,
        "output_path": str(out_path),
        "jds_path": str(jds_path),
        "clearly_fit": len(out.clearly_fit),
        "ambiguous": len(out.ambiguous),
        "dropped": len(out.dropped),
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
