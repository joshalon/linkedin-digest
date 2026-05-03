"""
ats_fetchers — dispatcher for per-platform ATS scrapers.

Each per-platform module exposes a uniform interface:

    def fetch_jobs(careers_url: str) -> List[Dict[str, Any]]

This package's `dispatch_for_company` routes a single COMPANY_WATCH_LIST.md
entry to the correct scraper based on its `ats_platform` field. Platforms
that aren't auto-scrapeable ("careers_page", "unknown",
"manual_check_required") are skipped with an INFO log.

Usage:
    from scripts.ats_fetchers import dispatch_for_company
    jobs = dispatch_for_company(company_entry)

A `company_entry` is a dict with at least the keys:
    - name: str (display name, e.g. "Anthropic")
    - ats_platform: str (one of greenhouse/lever/workday/ashby/careers_page/unknown/manual_check_required)
    - careers_url: str
"""

import sys
from typing import Any, Callable, Dict, List, Optional

from . import ashby, greenhouse, lever, workday


_SCRAPEABLE: Dict[str, Callable[[str], List[Dict[str, Any]]]] = {
    "greenhouse": greenhouse.fetch_jobs,
    "lever": lever.fetch_jobs,
    "ashby": ashby.fetch_jobs,
    "workday": workday.fetch_jobs,
}

_SKIP_PLATFORMS = frozenset({"careers_page", "unknown", "manual_check_required"})


def dispatch_for_company(company_entry: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """
    Route *company_entry* to the correct ATS scraper.

    Returns the list of normalised job rows (possibly empty), or None if
    the company's ats_platform is non-scrapeable (careers_page / unknown /
    manual_check_required). Returning None vs [] lets callers distinguish
    "skipped" from "scraped, no results".

    On scraper failure (caught inside each per-platform module): the scraper
    itself returns [], so this dispatcher returns []. We don't add a second
    layer of try/except — that would mask real bugs in the scrapers.
    """
    name = company_entry.get("name", "<unknown>")
    platform = (company_entry.get("ats_platform") or "").strip().lower()
    careers_url = company_entry.get("careers_url", "")

    if platform in _SKIP_PLATFORMS:
        print(
            f"[dispatch] skip {name!r}: ats_platform={platform!r} "
            f"(non-scrapeable)",
            file=sys.stderr,
        )
        return None

    scraper = _SCRAPEABLE.get(platform)
    if scraper is None:
        print(
            f"[dispatch] WARNING: unknown ats_platform={platform!r} for {name!r}; "
            f"treating as non-scrapeable.",
            file=sys.stderr,
        )
        return None

    if not careers_url:
        print(
            f"[dispatch] WARNING: empty careers_url for {name!r} "
            f"(platform={platform}); skipping.",
            file=sys.stderr,
        )
        return []

    print(
        f"[dispatch] {name!r} → {platform} ({careers_url})",
        file=sys.stderr,
    )
    jobs = scraper(careers_url)
    if not isinstance(jobs, list):
        print(
            f"[dispatch] WARNING: {platform} scraper returned non-list "
            f"for {name!r}; coercing to [].",
            file=sys.stderr,
        )
        return []
    return jobs


def is_scrapeable(platform: str) -> bool:
    """Return True if *platform* is one of greenhouse/lever/ashby/workday."""
    return (platform or "").strip().lower() in _SCRAPEABLE


__all__ = [
    "dispatch_for_company",
    "is_scrapeable",
    "ashby",
    "greenhouse",
    "lever",
    "workday",
]
