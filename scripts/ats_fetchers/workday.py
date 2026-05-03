#!/usr/bin/env python3
"""
workday.py — Workday ATS job board scraper.

Usage:
    python3 scripts/ats_fetchers/workday.py https://adobe.wd5.myworkdayjobs.com/external_experienced

Stdout: JSON array of job rows.
Stderr: Progress / warning messages.
"""

import json
import re
import sys
import time
import urllib.request
import urllib.error
from typing import List

from bs4 import BeautifulSoup


# ---------------------------------------------------------------------------
# Type alias
# ---------------------------------------------------------------------------

JobRow = dict


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Matches Workday URLs like:
#   https://adobe.wd5.myworkdayjobs.com/external_experienced
#   https://salesforce.wd12.myworkdayjobs.com/External_Career_Site
_WORKDAY_URL_RE = re.compile(
    r"https?://([^.]+)\.(wd\d+)\.myworkdayjobs\.com/([^/?#]+)",
    re.IGNORECASE,
)

_SLEEP_BETWEEN_CALLS = 5   # seconds (Workday is rate-sensitive)
_REQUEST_TIMEOUT = 10      # seconds

_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

_POST_BODY = json.dumps(
    {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}
).encode("utf-8")


# ---------------------------------------------------------------------------
# URL parsing
# ---------------------------------------------------------------------------

def _parse_workday_url(careers_url: str) -> tuple[str, str, str, str] | None:
    """
    Parse a Workday careers URL into its components.

    Returns (subdomain, wd_version, tenant, site) or None if not parseable.

    Example:
        https://adobe.wd5.myworkdayjobs.com/external_experienced
        → ("adobe", "wd5", "adobe", "external_experienced")

    Note: subdomain and tenant are the same value; we keep both to construct
    the full base URL and the API path.
    """
    m = _WORKDAY_URL_RE.match(careers_url)
    if not m:
        return None
    subdomain = m.group(1)
    wd_ver = m.group(2)
    site = m.group(3)
    tenant = subdomain  # tenant == subdomain in standard Workday URLs
    return subdomain, wd_ver, tenant, site


def _base_url(subdomain: str, wd_ver: str) -> str:
    """Return the Workday base URL for a given subdomain and version."""
    return f"https://{subdomain}.{wd_ver}.myworkdayjobs.com"


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def _post_json(url: str, body: bytes) -> dict | None:
    """
    POST *body* to *url* and parse the JSON response.

    Returns parsed dict or None on error.
    """
    print(f"[workday] POST {url}", file=sys.stderr)
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": _USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=_REQUEST_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        print(f"[workday] HTTP {exc.code} on POST {url}", file=sys.stderr)
        return None
    except Exception as exc:
        print(f"[workday] POST error for {url}: {exc}", file=sys.stderr)
        return None


def _fetch_html(url: str) -> str | None:
    """
    GET *url* and return the response body as text.

    Returns body string or None on error.
    """
    print(f"[workday] GET {url}", file=sys.stderr)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": _USER_AGENT, "Accept": "text/html"},
    )
    try:
        with urllib.request.urlopen(req, timeout=_REQUEST_TIMEOUT) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except Exception as exc:
        print(f"[workday] HTML fetch error for {url}: {exc}", file=sys.stderr)
        return None


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------

def _row_from_posting(posting: dict, tenant: str, base: str) -> JobRow:
    """
    Map a single Workday jobPosting object to the standard JobRow schema.

    Workday API response fields (observed):
      title, externalPath, locationsText, postedOn, bulletFields
    """
    title: str = posting.get("title", "").strip()
    external_path: str = posting.get("externalPath", "")
    location: str = posting.get("locationsText") or ""
    if location is None:
        location = ""

    # Build direct job URL from base + externalPath
    url = base + external_path if external_path else ""

    return {
        "title": title,
        "company": tenant,
        "location": location,
        "url": url,
        "posted_date": None,   # Workday gives "Posted X Days Ago", not ISO
        "department": None,    # Not exposed in the listing endpoint
        "source": "ats_workday",
        "applicants_hint": None,
        "past_day_hint": None,
    }


def _parse_html_fallback(html: str, tenant: str, base: str) -> List[JobRow]:
    """
    Last-resort HTML parsing of a Workday job listing page using BeautifulSoup.

    Attempts to extract job titles and links from the rendered HTML.
    Returns whatever it can find; returns [] if nothing is recoverable.
    """
    print("[workday] attempting HTML fallback parse", file=sys.stderr)
    soup = BeautifulSoup(html, "html.parser")

    rows: List[JobRow] = []

    # Workday job cards are typically anchor tags with data-automation-id
    # or li elements with job-related classes.  We try a few selectors.
    job_links = soup.find_all(
        "a",
        attrs={"data-automation-id": re.compile(r"job", re.IGNORECASE)},
    )

    if not job_links:
        # Broader fallback: any anchor whose href contains "/job/"
        job_links = [
            a for a in soup.find_all("a", href=True)
            if "/job/" in a.get("href", "")
        ]

    seen_urls: set[str] = set()
    for a in job_links:
        title = a.get_text(strip=True)
        href = a.get("href", "")
        if not title or not href:
            continue

        # Build absolute URL
        if href.startswith("http"):
            url = href
        else:
            url = base + (href if href.startswith("/") else "/" + href)

        if url in seen_urls:
            continue
        seen_urls.add(url)

        rows.append(
            {
                "title": title,
                "company": tenant,
                "location": "",
                "url": url,
                "posted_date": None,
                "department": None,
                "source": "ats_workday",
                "applicants_hint": None,
                "past_day_hint": None,
            }
        )

    print(f"[workday] HTML fallback found {len(rows)} jobs", file=sys.stderr)
    return rows


# ---------------------------------------------------------------------------
# Main interface
# ---------------------------------------------------------------------------

def fetch_jobs(careers_url: str) -> List[JobRow]:
    """
    Returns a list of job dicts with this schema:
    {
      "title": str,
      "company": str,
      "location": str,
      "url": str,            # direct application URL
      "posted_date": str,    # ISO 8601 if available, None if not
      "department": str,     # if available, None if not
      "source": "ats_workday",
      "applicants_hint": None,
      "past_day_hint": None,
    }
    """
    parsed = _parse_workday_url(careers_url)
    if parsed is None:
        print(
            f"[workday] could not parse Workday URL: {careers_url}",
            file=sys.stderr,
        )
        return []

    subdomain, wd_ver, tenant, site = parsed
    base = _base_url(subdomain, wd_ver)

    print(
        f"[workday] tenant={tenant}, site={site}, base={base}",
        file=sys.stderr,
    )

    # --- Primary path: POST JSON API ---
    api_url = f"{base}/wday/cxs/{tenant}/{site}/jobs"

    print(f"[workday] sleeping {_SLEEP_BETWEEN_CALLS}s before request", file=sys.stderr)
    time.sleep(_SLEEP_BETWEEN_CALLS)

    data = _post_json(api_url, _POST_BODY)

    if data is not None and "jobPostings" in data:
        postings = data.get("jobPostings", [])
        if postings:
            rows: List[JobRow] = []
            for posting in postings:
                if isinstance(posting, dict):
                    rows.append(_row_from_posting(posting, tenant, base))
            print(
                f"[workday] fetched {len(rows)} jobs via POST API "
                f"(total={data.get('total', '?')})",
                file=sys.stderr,
            )
            return rows
        # API responded but returned empty list — fall through to HTML
        print("[workday] POST API returned 0 postings, trying HTML fallback", file=sys.stderr)
    else:
        print("[workday] POST API failed, trying HTML fallback", file=sys.stderr)

    # --- Fallback path: HTML page scrape ---
    print(f"[workday] sleeping {_SLEEP_BETWEEN_CALLS}s before HTML fallback request", file=sys.stderr)
    time.sleep(_SLEEP_BETWEEN_CALLS)

    html_url = f"{base}/{site}"
    html = _fetch_html(html_url)

    if html is None:
        print(
            f"[workday] WARNING: all fetch attempts failed for '{careers_url}', returning []",
            file=sys.stderr,
        )
        return []

    rows = _parse_html_fallback(html, tenant, base)
    if not rows:
        print(
            f"[workday] WARNING: HTML fallback returned 0 jobs for '{careers_url}'",
            file=sys.stderr,
        )
    return rows


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    """Run fetch_jobs for a careers URL passed on the command line."""
    if len(sys.argv) < 2:
        print(
            "Usage: python3 scripts/ats_fetchers/workday.py <careers_url>",
            file=sys.stderr,
        )
        sys.exit(1)

    careers_url = sys.argv[1]
    jobs = fetch_jobs(careers_url)
    print(json.dumps(jobs, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
