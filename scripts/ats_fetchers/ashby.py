#!/usr/bin/env python3
"""
ashby.py — Ashby ATS job board scraper.

Usage:
    python3 scripts/ats_fetchers/ashby.py https://jobs.ashbyhq.com/anthropic

Stdout: JSON array of job rows.
Stderr: Progress / warning messages.

JobRow schema:
  {
    "title": str,
    "company": str,
    "location": str,
    "url": str,            # direct application URL
    "posted_date": str,    # ISO 8601 if available, None if not
    "department": str,     # if available, None if not
    "source": "ats_ashby",
    "applicants_hint": None,
    "past_day_hint": None,
    "description": str,    # full plain-text JD body, or None if unavailable
  }

Description-fetch strategy (in order of preference):
  1. Old posting-API list response includes descriptionPlain/descriptionHtml inline.
  2. New GraphQL API (jobs.ashbyhq.com/api/non-user-graphql):
     a. List query (jobBoardWithTeams) returns only brief fields — no descriptions.
     b. Per-posting query (ApiJobPosting) returns descriptionHtml.
        Applied with 1.5s inter-request sleep, capped at _MAX_PER_JOB_FETCHES.
"""

import json
import re
import sys
import time
import urllib.parse
import urllib.request
import urllib.error
from typing import List, Optional


# ---------------------------------------------------------------------------
# Type alias
# ---------------------------------------------------------------------------

JobRow = dict


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_ASHBY_JOBS_URL_RE = re.compile(
    r"jobs\.ashbyhq\.com/([^/?#]+)",
    re.IGNORECASE,
)

_API_TEMPLATE = "https://api.ashbyhq.com/posting-api/job-board/{company}?includeCompensation=true"
_HTML_TEMPLATE = "https://jobs.ashbyhq.com/{company}"
_GRAPHQL_URL = "https://jobs.ashbyhq.com/api/non-user-graphql"

_SLEEP_BEFORE_REQUEST = 3   # seconds — before the primary list request
_SLEEP_PER_JOB = 1.5        # seconds — between per-job description fetches
_MAX_PER_JOB_FETCHES = 50   # hard cap on per-job description requests per invocation
_REQUEST_TIMEOUT = 10       # seconds

_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


# ---------------------------------------------------------------------------
# URL parsing
# ---------------------------------------------------------------------------

def _extract_company_slug(careers_url: str) -> str | None:
    """
    Extract the company slug from an Ashby careers URL.

    Accepts:
      - https://jobs.ashbyhq.com/anthropic
      - https://jobs.ashbyhq.com/anthropic/some-job-id
    Returns the slug (e.g. "anthropic") or None if not parseable.
    """
    m = _ASHBY_JOBS_URL_RE.search(careers_url)
    if m:
        return m.group(1)
    return None


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def _fetch_json(url: str) -> dict | None:
    """
    Fetch a URL and parse the response as JSON.

    Returns the parsed dict or None on any error.
    """
    print(f"[ashby] fetching {url}", file=sys.stderr)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=_REQUEST_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        print(f"[ashby] HTTP {exc.code} for {url}", file=sys.stderr)
        return None
    except Exception as exc:
        print(f"[ashby] request error for {url}: {exc}", file=sys.stderr)
        return None


def _fetch_text(url: str) -> str | None:
    """
    Fetch a URL and return the response body as text.

    Returns the body string or None on any error.
    """
    print(f"[ashby] fetching HTML fallback {url}", file=sys.stderr)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": _USER_AGENT, "Accept": "text/html"},
    )
    try:
        with urllib.request.urlopen(req, timeout=_REQUEST_TIMEOUT) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except Exception as exc:
        print(f"[ashby] HTML fetch error for {url}: {exc}", file=sys.stderr)
        return None


def _post_graphql(operation_name: str, query: str, variables: dict) -> dict | None:
    """
    POST a GraphQL request to the Ashby non-user endpoint.

    Returns the parsed response dict or None on any error.
    """
    url = f"{_GRAPHQL_URL}?op={urllib.parse.quote(operation_name)}"
    payload = json.dumps({
        "operationName": operation_name,
        "variables": variables,
        "query": query,
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=_REQUEST_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        print(f"[ashby] GraphQL HTTP {exc.code} for op={operation_name}", file=sys.stderr)
        return None
    except Exception as exc:
        print(f"[ashby] GraphQL error for op={operation_name}: {exc}", file=sys.stderr)
        return None


_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\n{3,}")


def _strip_html(html: str) -> str:
    """
    Strip HTML tags using simple regex and normalise whitespace.

    Acceptable simplification per spec — no BeautifulSoup dependency.
    """
    text = _HTML_TAG_RE.sub("", html)
    # Decode common HTML entities
    text = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    text = text.replace("&nbsp;", " ").replace("&#39;", "'").replace("&quot;", '"')
    # Collapse runs of 3+ newlines to 2
    text = _WHITESPACE_RE.sub("\n\n", text)
    return text.strip()


# ---------------------------------------------------------------------------
# GraphQL queries (embedded as strings)
# ---------------------------------------------------------------------------

_GQL_JOB_BOARD_LIST = """
query JobBoardWithTeams($organizationHostedJobsPageName: String!) {
  jobBoard: jobBoardWithTeams(organizationHostedJobsPageName: $organizationHostedJobsPageName) {
    teams { id name externalName }
    jobPostings {
      id
      title
      teamId
      locationId
      locationName
    }
  }
}
"""

_GQL_JOB_POSTING_DETAIL = """
query ApiJobPosting($organizationHostedJobsPageName: String!, $jobPostingId: String!) {
  jobPosting(
    organizationHostedJobsPageName: $organizationHostedJobsPageName
    jobPostingId: $jobPostingId
  ) {
    id
    title
    departmentName
    locationName
    descriptionHtml
  }
}
"""


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------

def _row_from_api_job(job: dict, company: str) -> JobRow:
    """
    Map a single Ashby API job object to the standard JobRow schema.

    Ashby API field names observed in practice:
      - title, department (not departmentName), location (not locationName),
        jobUrl, applyUrl, publishedAt (not publishedDate)
    The spec also documents departmentName / locationName / publishedDate;
    we handle both variants for forward-compatibility.

    Description handling:
      - Old posting-API includes descriptionPlain and descriptionHtml inline.
        Prefer descriptionPlain; fall back to HTML-stripped descriptionHtml.
      - New GraphQL per-posting response includes only descriptionHtml.
      - If neither is present, description is None.
    """
    title = job.get("title", "").strip()

    # location: API uses "location" in observed responses; spec says "locationName"
    location: str = (
        job.get("location")
        or job.get("locationName")
        or ""
    )
    if location is None:
        location = ""

    # url: prefer jobUrl; fall back to applyUrl
    url: str = job.get("jobUrl") or job.get("applyUrl") or ""

    # posted_date: API uses "publishedAt"; spec says "publishedDate"
    posted_date: str | None = job.get("publishedAt") or job.get("publishedDate") or None

    # department: API uses "department"; spec says "departmentName"
    department: str | None = (
        job.get("department")
        or job.get("departmentName")
        or None
    )
    if department == "":
        department = None

    # description: prefer plain text; fall back to HTML-stripped; None if absent
    description: Optional[str] = None
    desc_plain = job.get("descriptionPlain")
    desc_html = job.get("descriptionHtml")
    if desc_plain and desc_plain.strip():
        description = desc_plain.strip()
    elif desc_html and desc_html.strip():
        description = _strip_html(desc_html)
    if description == "":
        description = None

    return {
        "title": title,
        "company": company,
        "location": location,
        "url": url,
        "posted_date": posted_date,
        "department": department,
        "source": "ats_ashby",
        "applicants_hint": None,
        "past_day_hint": None,
        "description": description,
    }


def _parse_next_data_html(html: str, company: str) -> List[JobRow]:
    """
    Fallback: parse jobs from Ashby's Next.js __NEXT_DATA__ script block.

    Ashby's job board pages embed all job data in a JSON blob inside
    <script id="__NEXT_DATA__">...</script>.
    """
    # Find the __NEXT_DATA__ block
    pattern = re.compile(
        r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
        re.DOTALL | re.IGNORECASE,
    )
    m = pattern.search(html)
    if not m:
        print("[ashby] __NEXT_DATA__ block not found in HTML", file=sys.stderr)
        return []

    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        print(f"[ashby] failed to parse __NEXT_DATA__ JSON: {exc}", file=sys.stderr)
        return []

    # Navigate into the props tree to find the jobs array.
    # Path varies; common patterns:
    #   props.pageProps.jobBoard.jobPostings
    #   props.pageProps.jobs
    jobs_raw: list = []
    props = data.get("props", {})
    page_props = props.get("pageProps", {})

    # Try multiple known paths
    for path in [
        ["jobBoard", "jobPostings"],
        ["jobs"],
        ["initialJobPostings"],
    ]:
        node = page_props
        for key in path:
            if isinstance(node, dict):
                node = node.get(key)
        if isinstance(node, list) and node:
            jobs_raw = node
            break

    if not jobs_raw:
        print("[ashby] no jobs found in __NEXT_DATA__", file=sys.stderr)
        return []

    rows: List[JobRow] = []
    for job in jobs_raw:
        if not isinstance(job, dict):
            continue
        rows.append(_row_from_api_job(job, company))

    print(f"[ashby] parsed {len(rows)} jobs from HTML fallback", file=sys.stderr)
    return rows


# ---------------------------------------------------------------------------
# Main interface
# ---------------------------------------------------------------------------

def _fetch_descriptions_graphql(company: str, rows: List[JobRow]) -> List[JobRow]:
    """
    Enrich rows with description via per-posting GraphQL calls.

    Used when the list endpoint didn't supply descriptions (new Vite app path).
    Applies a sleep of _SLEEP_PER_JOB between requests and stops after
    _MAX_PER_JOB_FETCHES requests.

    Mutates rows in-place AND returns them.
    """
    fetched = 0
    cap_hit = False

    for row in rows:
        if row.get("description"):
            continue  # already have a description

        # Extract job ID from jobUrl: https://jobs.ashbyhq.com/<company>/<job-id>
        job_url = row.get("url", "")
        job_id_match = re.search(
            r"jobs\.ashbyhq\.com/[^/]+/([0-9a-f-]+)",
            job_url,
            re.IGNORECASE,
        )
        if not job_id_match:
            continue

        job_id = job_id_match.group(1)

        if fetched >= _MAX_PER_JOB_FETCHES:
            if not cap_hit:
                print(
                    f"[ashby] per-job description fetch cap ({_MAX_PER_JOB_FETCHES}) hit "
                    f"for '{company}'; remaining jobs will have description=None",
                    file=sys.stderr,
                )
                cap_hit = True
            break

        time.sleep(_SLEEP_PER_JOB)
        resp = _post_graphql(
            "ApiJobPosting",
            _GQL_JOB_POSTING_DETAIL,
            {
                "organizationHostedJobsPageName": company,
                "jobPostingId": job_id,
            },
        )
        fetched += 1

        if resp is None:
            continue

        if resp.get("errors"):
            print(
                f"[ashby] GraphQL errors for job {job_id}: "
                f"{resp['errors'][0].get('message', '?')}",
                file=sys.stderr,
            )
            continue

        posting = (resp.get("data") or {}).get("jobPosting")
        if not posting:
            continue

        desc_html = posting.get("descriptionHtml")
        if desc_html and desc_html.strip():
            row["description"] = _strip_html(desc_html) or None

        # Backfill department if missing from list response
        if not row.get("department"):
            row["department"] = posting.get("departmentName") or None

    print(
        f"[ashby] fetched descriptions via GraphQL for {fetched} jobs under '{company}'",
        file=sys.stderr,
    )
    return rows


def _fetch_jobs_graphql(company: str) -> List[JobRow]:
    """
    Fetch jobs via the new Ashby GraphQL API (Vite app backend).

    The list query returns only brief fields (no descriptions).
    Descriptions are fetched per-posting via a second query.

    Returns a list of JobRows, or [] if the board is not found.
    """
    resp = _post_graphql(
        "JobBoardWithTeams",
        _GQL_JOB_BOARD_LIST,
        {"organizationHostedJobsPageName": company},
    )
    if resp is None:
        return []

    if resp.get("errors"):
        for err in resp["errors"]:
            print(f"[ashby] GraphQL list error: {err.get('message')}", file=sys.stderr)
        return []

    job_board = (resp.get("data") or {}).get("jobBoard")
    if not job_board:
        print(
            f"[ashby] GraphQL: jobBoard is null for '{company}' — board not found",
            file=sys.stderr,
        )
        return []

    postings_brief = job_board.get("jobPostings") or []
    teams_by_id = {t["id"]: t for t in (job_board.get("teams") or [])}

    rows: List[JobRow] = []
    for posting in postings_brief:
        if not isinstance(posting, dict):
            continue
        team_id = posting.get("teamId")
        team = teams_by_id.get(team_id) if team_id else None
        dept = (team or {}).get("name") if team else None

        job_id = posting.get("id", "")
        job_url = f"https://jobs.ashbyhq.com/{company}/{job_id}" if job_id else ""

        rows.append({
            "title": (posting.get("title") or "").strip(),
            "company": company,
            "location": posting.get("locationName") or "",
            "url": job_url,
            "posted_date": None,
            "department": dept or None,
            "source": "ats_ashby",
            "applicants_hint": None,
            "past_day_hint": None,
            "description": None,
        })

    print(
        f"[ashby] GraphQL list: {len(rows)} jobs for '{company}'",
        file=sys.stderr,
    )

    if rows:
        _fetch_descriptions_graphql(company, rows)

    return rows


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
      "source": "ats_ashby",
      "applicants_hint": None,
      "past_day_hint": None,
      "description": str,    # full plain-text JD body, or None if unavailable
    }
    """
    company = _extract_company_slug(careers_url)
    if not company:
        print(
            f"[ashby] could not extract company slug from URL: {careers_url}",
            file=sys.stderr,
        )
        return []

    print(f"[ashby] company slug: {company}", file=sys.stderr)

    # Mandatory sleep before HTTP call
    print(f"[ashby] sleeping {_SLEEP_BEFORE_REQUEST}s before request", file=sys.stderr)
    time.sleep(_SLEEP_BEFORE_REQUEST)

    # --- Primary path: old JSON posting-API (includes descriptions inline) ---
    api_url = _API_TEMPLATE.format(company=company)
    data = _fetch_json(api_url)

    if data is not None and "jobs" in data:
        jobs_raw = data.get("jobs", [])
        rows: List[JobRow] = []
        for job in jobs_raw:
            if isinstance(job, dict):
                rows.append(_row_from_api_job(job, company))
        with_desc = sum(1 for r in rows if r.get("description"))
        print(
            f"[ashby] fetched {len(rows)} jobs via API for '{company}' "
            f"({with_desc} with description, {len(rows) - with_desc} without)",
            file=sys.stderr,
        )
        return rows

    # --- Secondary path: new GraphQL API ---
    print(
        f"[ashby] old API failed for '{company}'; trying GraphQL",
        file=sys.stderr,
    )
    rows = _fetch_jobs_graphql(company)
    if rows:
        with_desc = sum(1 for r in rows if r.get("description"))
        print(
            f"[ashby] GraphQL path: {len(rows)} jobs for '{company}' "
            f"({with_desc} with description, {len(rows) - with_desc} without)",
            file=sys.stderr,
        )
        return rows

    # --- Fallback path: HTML __NEXT_DATA__ parsing ---
    print(
        f"[ashby] GraphQL path failed or empty for '{company}'; trying HTML fallback",
        file=sys.stderr,
    )
    html_url = _HTML_TEMPLATE.format(company=company)
    html = _fetch_text(html_url)

    if html is None:
        print(
            f"[ashby] WARNING: all fetch attempts failed for '{company}', returning []",
            file=sys.stderr,
        )
        return []

    rows = _parse_next_data_html(html, company)
    if not rows:
        print(
            f"[ashby] WARNING: HTML fallback returned 0 jobs for '{company}'",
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
            "Usage: python3 scripts/ats_fetchers/ashby.py <careers_url>",
            file=sys.stderr,
        )
        sys.exit(1)

    careers_url = sys.argv[1]
    jobs = fetch_jobs(careers_url)
    with_desc = sum(1 for j in jobs if j.get("description"))
    print(
        f"[ashby] STATS: {len(jobs)} total rows, "
        f"{with_desc} with description, "
        f"{len(jobs) - with_desc} without",
        file=sys.stderr,
    )
    print(json.dumps(jobs, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
