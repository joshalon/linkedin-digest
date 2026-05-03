#!/usr/bin/env python3
"""
greenhouse.py — ATS scraper for Greenhouse job boards.

Fetches jobs from the Greenhouse public JSON API and returns a list of
normalised job dicts that conform to the shared JobRow schema used across
all ATS scrapers in this project.

Usage (ad-hoc debugging):
    python3 scripts/ats_fetchers/greenhouse.py <careers_url>

Example:
    python3 scripts/ats_fetchers/greenhouse.py https://boards.greenhouse.io/anthropic

Stdout: JSON array of job rows.
Stderr: Progress / warning messages.
Exit:   0 always (errors return []).
"""

import json
import re
import sys
import time
import urllib.request
from typing import Any, Dict, List


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_GREENHOUSE_HOST_RE = re.compile(
    r"boards\.greenhouse\.io/([^/?#]+)", re.IGNORECASE
)
_API_BASE = "https://boards-api.greenhouse.io/v1/boards/{company}/jobs?content=true"

# Politeness delay before every API call (seconds).
_PRE_CALL_SLEEP = 3

# HTTP timeout (seconds).
_HTTP_TIMEOUT = 10

# Source tag for all rows from this scraper.
_SOURCE = "ats_greenhouse"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _extract_slug(careers_url: str) -> str | None:
    """Return the company slug from a Greenhouse careers URL, or None."""
    m = _GREENHOUSE_HOST_RE.search(careers_url)
    if m:
        return m.group(1).strip("/")
    return None


def _map_job(job: Dict[str, Any], company: str) -> Dict[str, Any]:
    """Map a single Greenhouse job object to the shared JobRow schema."""
    departments = job.get("departments") or []
    department: str | None = departments[0]["name"] if departments else None

    location_obj = job.get("location") or {}
    location: str = location_obj.get("name") or ""

    return {
        "title": job.get("title", ""),
        "company": company,
        "location": location,
        "url": job.get("absolute_url", ""),
        "posted_date": job.get("updated_at") or None,
        "department": department,
        "source": _SOURCE,
        "applicants_hint": None,
        "past_day_hint": None,
    }


# ---------------------------------------------------------------------------
# Public interface
# ---------------------------------------------------------------------------

def fetch_jobs(careers_url: str) -> List[Dict[str, Any]]:
    """
    Returns a list of job dicts with this schema:
    {
      "title": str,
      "company": str,
      "location": str,
      "url": str,            # direct application URL
      "posted_date": str,    # ISO 8601 if available, None if not
      "department": str,     # if available, None if not
      "source": "ats_greenhouse",
      "applicants_hint": None,
      "past_day_hint": None,
    }
    """
    slug = _extract_slug(careers_url)
    if not slug:
        print(
            f"[greenhouse] WARNING: cannot extract company slug from URL: {careers_url}",
            file=sys.stderr,
        )
        return []

    api_url = _API_BASE.format(company=slug)

    # Politeness delay before the API call.
    print(f"[greenhouse] sleeping {_PRE_CALL_SLEEP}s before fetching {api_url}", file=sys.stderr)
    time.sleep(_PRE_CALL_SLEEP)

    print(f"[greenhouse] fetching {api_url}", file=sys.stderr)
    try:
        req = urllib.request.Request(
            api_url, headers={"User-Agent": "linkedin-digest-ats-fetcher/1.0"}
        )
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            if resp.status != 200:
                print(
                    f"[greenhouse] WARNING: HTTP {resp.status} for {api_url}",
                    file=sys.stderr,
                )
                return []
            raw = resp.read()
    except OSError as exc:
        print(
            f"[greenhouse] WARNING: request failed for {api_url}: {exc}",
            file=sys.stderr,
        )
        return []

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(
            f"[greenhouse] WARNING: JSON parse error for {api_url}: {exc}",
            file=sys.stderr,
        )
        return []

    jobs_raw = payload.get("jobs")
    if not isinstance(jobs_raw, list):
        print(
            f"[greenhouse] WARNING: unexpected payload shape — 'jobs' key missing or not a list",
            file=sys.stderr,
        )
        return []

    rows = []
    for job in jobs_raw:
        try:
            rows.append(_map_job(job, slug))
        except (KeyError, TypeError, IndexError) as exc:
            print(
                f"[greenhouse] WARNING: skipping malformed job entry: {exc}",
                file=sys.stderr,
            )

    print(f"[greenhouse] fetched {len(rows)} jobs for '{slug}'", file=sys.stderr)
    return rows


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(
            f"Usage: python3 {sys.argv[0]} <careers_url>",
            file=sys.stderr,
        )
        sys.exit(1)

    results = fetch_jobs(sys.argv[1])
    print(json.dumps(results, indent=2))
