#!/usr/bin/env python3
"""
lever.py — ATS scraper for Lever job boards.

Fetches jobs from the Lever public JSON API and returns a list of
normalised job dicts that conform to the shared JobRow schema used across
all ATS scrapers in this project.

Usage (ad-hoc debugging):
    python3 scripts/ats_fetchers/lever.py <careers_url>

Example:
    python3 scripts/ats_fetchers/lever.py https://jobs.lever.co/spotify

Stdout: JSON array of job rows.
Stderr: Progress / warning messages.
Exit:   0 always (errors return []).
"""

import datetime
import json
import re
import sys
import time
import urllib.request
from typing import Any, Dict, List


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_LEVER_HOST_RE = re.compile(
    r"jobs\.lever\.co/([^/?#]+)", re.IGNORECASE
)
_API_BASE = "https://api.lever.co/v0/postings/{company}?mode=json"

# Politeness delay before every API call (seconds).
_PRE_CALL_SLEEP = 3

# HTTP timeout (seconds).
_HTTP_TIMEOUT = 10

# Source tag for all rows from this scraper.
_SOURCE = "ats_lever"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _extract_slug(careers_url: str) -> str | None:
    """Return the company slug from a Lever careers URL, or None."""
    m = _LEVER_HOST_RE.search(careers_url)
    if m:
        return m.group(1).strip("/")
    return None


def _epoch_ms_to_iso(epoch_ms: int | float) -> str:
    """Convert an epoch-milliseconds timestamp to an ISO 8601 string (UTC)."""
    dt = datetime.datetime.fromtimestamp(epoch_ms / 1000.0, tz=datetime.timezone.utc)
    return dt.isoformat()


def _map_job(job: Dict[str, Any], company: str) -> Dict[str, Any]:
    """Map a single Lever posting object to the shared JobRow schema."""
    categories = job.get("categories") or {}
    location: str = categories.get("location") or ""
    department: str | None = categories.get("team") or None

    created_at = job.get("createdAt")
    if created_at is not None:
        try:
            posted_date: str | None = _epoch_ms_to_iso(created_at)
        except (ValueError, OSError, OverflowError):
            posted_date = None
    else:
        posted_date = None

    return {
        "title": job.get("text", ""),
        "company": company,
        "location": location,
        "url": job.get("hostedUrl", ""),
        "posted_date": posted_date,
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
      "source": "ats_lever",
      "applicants_hint": None,
      "past_day_hint": None,
    }
    """
    slug = _extract_slug(careers_url)
    if not slug:
        print(
            f"[lever] WARNING: cannot extract company slug from URL: {careers_url}",
            file=sys.stderr,
        )
        return []

    api_url = _API_BASE.format(company=slug)

    # Politeness delay before the API call.
    print(f"[lever] sleeping {_PRE_CALL_SLEEP}s before fetching {api_url}", file=sys.stderr)
    time.sleep(_PRE_CALL_SLEEP)

    print(f"[lever] fetching {api_url}", file=sys.stderr)
    try:
        req = urllib.request.Request(
            api_url, headers={"User-Agent": "linkedin-digest-ats-fetcher/1.0"}
        )
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            if resp.status != 200:
                print(
                    f"[lever] WARNING: HTTP {resp.status} for {api_url}",
                    file=sys.stderr,
                )
                return []
            raw = resp.read()
    except OSError as exc:
        print(
            f"[lever] WARNING: request failed for {api_url}: {exc}",
            file=sys.stderr,
        )
        return []

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(
            f"[lever] WARNING: JSON parse error for {api_url}: {exc}",
            file=sys.stderr,
        )
        return []

    if not isinstance(payload, list):
        print(
            f"[lever] WARNING: unexpected payload shape — expected a JSON array",
            file=sys.stderr,
        )
        return []

    rows = []
    for job in payload:
        try:
            rows.append(_map_job(job, slug))
        except (KeyError, TypeError, IndexError) as exc:
            print(
                f"[lever] WARNING: skipping malformed job entry: {exc}",
                file=sys.stderr,
            )

    print(f"[lever] fetched {len(rows)} jobs for '{slug}'", file=sys.stderr)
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
