#!/usr/bin/env python3
"""
ats_watcher.py — Round 8 multi-source ingestion orchestrator.

Reads COMPANY_WATCH_LIST.md, dispatches each auto-scrapeable entry to the
correct ATS scraper, aggregates results, dedups against state/seen_jobs_ats.json
(separate namespace from the LinkedIn dedup state), and emits the new-jobs
list as JSON to stdout. Stats are written to stderr.

Usage:
    python3 scripts/ats_watcher.py
    python3 scripts/ats_watcher.py --watch-list playbook/COMPANY_WATCH_LIST.md
    python3 scripts/ats_watcher.py --state state/seen_jobs_ats.json

Exit codes:
    0 — success (zero or more new jobs written to stdout)
    1 — fatal error (state file malformed, watch list missing, etc.)

Per-scraper failures are logged to stderr but do NOT abort the run — the
remaining scrapers continue. The orchestrator only fails fatally if state or
watch-list files are missing/malformed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

# Allow running as a script from the project root: `python3 scripts/ats_watcher.py`
# This adds the project root to sys.path so `from scripts.ats_fetchers import ...`
# works regardless of cwd.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from scripts.ats_fetchers import dispatch_for_company, is_scrapeable  # noqa: E402


TZ_NY = ZoneInfo("America/New_York")

# Match a top-level company heading like "## Anthropic" but NOT section
# headings like "## Tier 1 — AI-native ..." (those contain an em-dash) or
# "## Update protocol". We disambiguate by requiring the next non-blank line
# to start with "- Tier:" (the schema's first field). This is implemented in
# parse_watch_list, not in this regex.
_HEADING_RE = re.compile(r"^##\s+(.+?)\s*$")
_FIELD_RE = re.compile(r"^-\s+([A-Za-z][A-Za-z ]*?):\s*(.*)$")


def _stderr(msg: str) -> None:
    print(msg, file=sys.stderr)


# ---------------------------------------------------------------------------
# COMPANY_WATCH_LIST.md parsing
# ---------------------------------------------------------------------------

def parse_watch_list(path: Path) -> List[Dict[str, Any]]:
    """
    Parse COMPANY_WATCH_LIST.md into a list of company-entry dicts.

    Each entry has keys: name, tier, why, ats_platform, careers_url,
    last_validated, notes (optional).

    Section headings ("## Tier 1 — ...", "## Update protocol", etc.) are
    skipped. Company entries are distinguished by having "- Tier:" as the
    first field bullet under the heading.
    """
    if not path.exists():
        _stderr(f"FATAL: COMPANY_WATCH_LIST.md not found at {path}")
        sys.exit(1)

    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()

    entries: List[Dict[str, Any]] = []
    i = 0
    n = len(lines)

    while i < n:
        m = _HEADING_RE.match(lines[i])
        if not m:
            i += 1
            continue

        heading = m.group(1).strip()

        # Collect the field bullets immediately following this heading,
        # until the next "## " heading or "---" or "## " section break or EOF.
        j = i + 1
        fields: Dict[str, str] = {}
        while j < n:
            line = lines[j]
            if line.startswith("## ") or line.strip() == "---":
                break
            fm = _FIELD_RE.match(line)
            if fm:
                key = fm.group(1).strip().lower().replace(" ", "_")
                value = fm.group(2).strip()
                fields[key] = value
            j += 1

        # Heuristic: is this heading a real company entry?
        # Real entries have a "tier" field with a 1/2/3 value.
        if "tier" in fields and fields["tier"].strip() in {"1", "2", "3"}:
            entries.append({
                "name": heading,
                "tier": fields["tier"].strip(),
                "why": fields.get("why_on_list", ""),
                "ats_platform": fields.get("ats_platform", "").strip().lower(),
                "careers_url": fields.get("careers_url", "").strip(),
                "last_validated": fields.get("last_validated", "").strip(),
                "vc_verification_status": fields.get("vc_verification_status", "unknown").strip(),
                "vc_last_verified": fields.get("vc_last_verified", "").strip(),
                "notes": fields.get("notes", ""),
            })

        i = j

    return entries


# ---------------------------------------------------------------------------
# job_id derivation (matches parse_linkedin._sha_job_id semantics)
# ---------------------------------------------------------------------------

def derive_job_id(title: str, company: str, url: str) -> str:
    """
    Stable SHA1-based dedup key. Matches parse_linkedin.py's fallback
    job_id format (sha1_<16 hex chars>) so the dedup namespace is
    consistent across sources — though ATS jobs live in a separate state
    file (state/seen_jobs_ats.json), keeping the format aligned makes
    cross-file comparison and migration easier later.
    """
    key = f"{title}|{company}|{url}"
    return "sha1_" + hashlib.sha1(key.encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Dedup state
# ---------------------------------------------------------------------------

def load_state(path: Path) -> Dict[str, str]:
    """
    Read state/seen_jobs_ats.json. Returns {} if file is missing.
    Exits 1 if the file exists but is malformed (do NOT silently reset).
    """
    if not path.exists():
        # Acceptable on first run — caller decides whether to create.
        _stderr(f"[ats_watcher] state file {path} does not exist; treating as empty.")
        return {}
    try:
        raw = path.read_text(encoding="utf-8")
        if not raw.strip():
            return {}
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        _stderr(
            f"FATAL: {path} is malformed JSON ({exc}); refusing to silently reset. "
            f"Inspect the file manually."
        )
        sys.exit(1)
    if not isinstance(data, dict):
        _stderr(f"FATAL: {path} is valid JSON but not an object/dict.")
        sys.exit(1)
    return data


def save_state(path: Path, state: Dict[str, str]) -> None:
    """Atomic write: write to tmp, then rename."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------------------
# Main flow
# ---------------------------------------------------------------------------

def run(watch_list_path: Path, state_path: Path, dry_run: bool = False) -> int:
    entries = parse_watch_list(watch_list_path)
    total_companies = len(entries)
    _stderr(f"[ats_watcher] parsed {total_companies} entries from {watch_list_path}")

    scrapeable = [e for e in entries if is_scrapeable(e["ats_platform"])]
    _stderr(
        f"[ats_watcher] {len(scrapeable)} entries are auto-scrapeable "
        f"(skipping {total_companies - len(scrapeable)} careers_page/unknown/manual entries)"
    )

    state = load_state(state_path)
    _stderr(f"[ats_watcher] loaded dedup state: {len(state)} known job_ids")

    all_jobs: List[Dict[str, Any]] = []
    failures_by_platform: Dict[str, int] = defaultdict(int)
    successes_by_platform: Dict[str, int] = defaultdict(int)
    jobs_by_platform: Dict[str, int] = defaultdict(int)

    for entry in scrapeable:
        platform = entry["ats_platform"]
        try:
            jobs = dispatch_for_company(entry)
        except Exception as exc:
            _stderr(
                f"[ats_watcher] WARNING: scraper for {entry['name']!r} "
                f"({platform}) raised {type(exc).__name__}: {exc}; continuing."
            )
            failures_by_platform[platform] += 1
            continue

        if jobs is None:
            # Non-scrapeable per dispatcher (shouldn't happen given our
            # is_scrapeable filter above, but defensive).
            continue

        if not jobs:
            # Either company has zero jobs OR scraper failed gracefully.
            # We can't reliably distinguish without more info; count as 0.
            successes_by_platform[platform] += 1
            continue

        # Tag each row with the watch-list company's display name so the
        # downstream digest has the canonical name (scraper's "company"
        # field is the URL slug, which may not match the display name).
        for job in jobs:
            job["watch_list_company"] = entry["name"]
            job["watch_list_tier"] = entry["tier"]
            job["vc_verification_status"] = entry.get("vc_verification_status", "unknown")
            job["vc_last_verified"] = entry.get("vc_last_verified", "")

        all_jobs.extend(jobs)
        jobs_by_platform[platform] += len(jobs)
        successes_by_platform[platform] += 1

    _stderr(
        f"[ats_watcher] aggregate: {len(all_jobs)} jobs from "
        f"{sum(successes_by_platform.values())} companies; "
        f"failures={dict(failures_by_platform)}; "
        f"jobs_by_platform={dict(jobs_by_platform)}"
    )

    # Dedup against state.
    new_jobs: List[Dict[str, Any]] = []
    seen_again = 0
    today_iso = datetime.now(TZ_NY).isoformat()
    now_dt = datetime.now(TZ_NY)

    for job in all_jobs:
        title = job.get("title") or ""
        company = job.get("company") or job.get("watch_list_company") or ""
        url = job.get("url") or ""
        if not title or not url:
            _stderr(
                f"[ats_watcher] WARNING: skipping job with missing title/url: {job!r}"
            )
            continue
        job_id = derive_job_id(title, company, url)
        job["job_id"] = job_id

        # Compute vc_recheck_required.
        vc_status = job.get("vc_verification_status", "unknown")
        vc_last_verified_str = job.get("vc_last_verified", "")
        recheck = False
        recheck_reason = ""
        if vc_status in {"watch_pending", "unknown"}:
            recheck = True
            recheck_reason = vc_status
        elif vc_status == "verified_clean" and vc_last_verified_str:
            try:
                last_verified_dt = datetime.fromisoformat(vc_last_verified_str).replace(
                    tzinfo=TZ_NY
                )
                days_old = (now_dt - last_verified_dt).days
                if days_old > 90:
                    recheck = True
                    recheck_reason = f"stale: {days_old} days since last verification"
            except ValueError:
                recheck = True
                recheck_reason = f"unparseable vc_last_verified: {vc_last_verified_str!r}"
        elif vc_status == "verified_clean" and not vc_last_verified_str:
            recheck = True
            recheck_reason = "verified_clean but no last_verified date"
        job["vc_recheck_required"] = recheck

        if job_id in state:
            seen_again += 1
            continue
        new_jobs.append(job)
        state[job_id] = today_iso

    _stderr(
        f"[ats_watcher] dedup: {len(new_jobs)} new, {seen_again} already-seen"
    )

    # Emit WARN for any new job with vc_recheck_required=True.
    # Aggregate per-company so we don't spam one line per job.
    _recheck_companies: Dict[str, str] = {}
    for job in new_jobs:
        if job.get("vc_recheck_required"):
            co = job.get("watch_list_company", job.get("company", "unknown"))
            vc_status = job.get("vc_verification_status", "unknown")
            vc_last_verified_str = job.get("vc_last_verified", "")
            if vc_status in {"watch_pending", "unknown"}:
                reason = vc_status
            elif vc_status == "verified_clean" and vc_last_verified_str:
                try:
                    last_verified_dt = datetime.fromisoformat(vc_last_verified_str).replace(
                        tzinfo=TZ_NY
                    )
                    days_old = (now_dt - last_verified_dt).days
                    reason = f"stale: {days_old} days since last verification"
                except ValueError:
                    reason = f"unparseable vc_last_verified: {vc_last_verified_str!r}"
            else:
                reason = f"vc_status={vc_status!r}, vc_last_verified={vc_last_verified_str!r}"
            if co not in _recheck_companies:
                _recheck_companies[co] = reason
    for co, reason in sorted(_recheck_companies.items()):
        _stderr(f"[ats_watcher] WARN: vc_recheck_required company={co!r} reason={reason!r}")

    # Aggregate VC stats for final stats line.
    vc_recheck_count = sum(1 for j in new_jobs if j.get("vc_recheck_required"))
    vc_status_breakdown: Dict[str, int] = defaultdict(int)
    for job in new_jobs:
        vc_status_breakdown[job.get("vc_verification_status", "unknown")] += 1

    # Persist state (skipped in dry-run).
    if dry_run:
        _stderr(
            f"[ats_watcher] DRY RUN — skipping state write to {state_path} "
            f"(would have added {len(new_jobs)} ids)"
        )
    else:
        save_state(state_path, state)
        _stderr(f"[ats_watcher] state saved to {state_path} ({len(state)} total ids)")

    # Emit the new-jobs JSON to stdout.
    print(json.dumps(new_jobs, indent=2, ensure_ascii=False))

    # Final stats line for cron logs.
    _stderr(
        json.dumps({
            "total_companies": total_companies,
            "scrapeable_companies": len(scrapeable),
            "total_jobs_returned": len(all_jobs),
            "new_after_dedup": len(new_jobs),
            "already_seen": seen_again,
            "scraper_failures_by_platform": dict(failures_by_platform),
            "jobs_by_platform": dict(jobs_by_platform),
            "vc_recheck_required_count": vc_recheck_count,
            "vc_status_breakdown": dict(vc_status_breakdown),
        })
    )

    return 0


def main() -> None:
    p = argparse.ArgumentParser(description="ATS Watcher orchestrator")
    p.add_argument(
        "--watch-list",
        type=Path,
        default=Path("playbook/COMPANY_WATCH_LIST.md"),
        help="Path to COMPANY_WATCH_LIST.md",
    )
    p.add_argument(
        "--state",
        type=Path,
        default=Path("state/seen_jobs_ats.json"),
        help="Path to dedup state file",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Read state and dedup as usual, but do NOT write state at end",
    )
    args = p.parse_args()

    # Belt-and-suspenders: if PARALLEL_TEST env var is set, force dry-run
    # regardless of CLI flag, so state/seen_jobs_ats.json is never written
    # during a parallel-test run even if --dry-run was accidentally omitted.
    parallel_test = os.environ.get("PARALLEL_TEST", "").lower() == "true"
    dry_run = args.dry_run or parallel_test

    sys.exit(run(args.watch_list, args.state, dry_run=dry_run))


if __name__ == "__main__":
    main()
