#!/usr/bin/env python3
"""
parse_linkedin.py — LinkedIn job-alert email parser.

Usage:
    cat email.json | python3 scripts/parse_linkedin.py

Stdin:  A single JSON object (one email message) OR a JSON array of objects.
Stdout: JSON array of job rows (may be empty []).
Stderr: Progress / count messages.
Exit:   0 always except 2 on malformed JSON input.
"""

import hashlib
import json
import re
import sys
from urllib.parse import urlparse, parse_qs

from bs4 import BeautifulSoup


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Pattern for LinkedIn job-view URLs — matches both /jobs/view/ and /comm/jobs/view/
_JOBS_VIEW_RE = re.compile(
    r"linkedin\.com(?:/comm)?/jobs/view/(\d+)",
    re.IGNORECASE,
)

# Text values in job-links that are definitely NOT job titles
_SKIP_TITLES = frozenset(
    [
        "unsubscribe",
        "manage preferences",
        "view all jobs",
        "view all",
        "see more",
        "see all",
    ]
)


# Round 6: applicant signal patterns (case-insensitive). Order matters —
# more specific patterns first to avoid greedy capture by generic ones.
_APPLICANTS_PATTERNS = [
    re.compile(r"over\s+(\d+)\s+people\s+clicked\s+apply", re.IGNORECASE),
    re.compile(r"over\s+(\d+)\s+applicants?", re.IGNORECASE),
    re.compile(r"(\d+)\+\s+applicants?", re.IGNORECASE),
    re.compile(r"(\d+)\s+applicants?", re.IGNORECASE),
]
_PAST_DAY_PATTERN = re.compile(
    r"(\d+)\s+in\s+the\s+past\s+(?:day|24\s*hours?)", re.IGNORECASE
)


def _extract_applicant_signals(combined_text: str) -> tuple[int | None, int | None]:
    """
    Return (applicants_hint, past_day_hint) extracted from combined card text.
    Returns (None, None) if no signal matches.
    """
    applicants_hint = None
    for pattern in _APPLICANTS_PATTERNS:
        m = pattern.search(combined_text)
        if m:
            try:
                applicants_hint = int(m.group(1))
            except (ValueError, IndexError):
                pass
            break

    past_day_hint = None
    m = _PAST_DAY_PATTERN.search(combined_text)
    if m:
        try:
            past_day_hint = int(m.group(1))
        except (ValueError, IndexError):
            pass

    return applicants_hint, past_day_hint


# ---------------------------------------------------------------------------
# job_id derivation
# ---------------------------------------------------------------------------

def _extract_job_id_from_url(url: str) -> str | None:
    """
    Return the numeric LinkedIn job ID found in *url*, or None.

    Checks (in priority order):
      1. Path:  /comm/jobs/view/<N>/  or  /jobs/view/<N>
      2. Query: currentJobId=<N>
    """
    # 1. Path-based extraction
    m = _JOBS_VIEW_RE.search(url)
    if m:
        return m.group(1)

    # 2. Query-param fallback
    try:
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        if "currentJobId" in qs:
            return qs["currentJobId"][0]
    except Exception:
        pass

    return None


def _canonical_url(url: str) -> str:
    """Strip query string and fragment from *url* for stable hashing."""
    try:
        p = urlparse(url)
        return p._replace(query="", fragment="").geturl()
    except Exception:
        return url


def _sha_job_id(title: str, company: str, url: str) -> str:
    """SHA-1-based fallback job_id from (title, company, canonical_url)."""
    key = f"{title}|{company}|{_canonical_url(url)}"
    return "sha1_" + hashlib.sha1(key.encode()).hexdigest()[:16]


def derive_job_id(url: str, title: str, company: str) -> str:
    """Return a stable, dedup-safe job identifier."""
    numeric_id = _extract_job_id_from_url(url)
    if numeric_id:
        return f"linkedin_{numeric_id}"
    return _sha_job_id(title, company, url)


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

def _clean(text: str) -> str:
    """Collapse whitespace and strip."""
    return " ".join(text.split()).strip()


def _is_job_link(href: str) -> bool:
    """Return True if *href* looks like a LinkedIn jobs/view link."""
    return bool(_JOBS_VIEW_RE.search(href or ""))


def _is_skip_title(title: str) -> bool:
    """Return True if *title* should be excluded (non-job link)."""
    return title.lower() in _SKIP_TITLES


# ---------------------------------------------------------------------------
# Sibling-text extraction helpers
# ---------------------------------------------------------------------------

def _texts_from_block(container) -> list[str]:
    """
    Return a flat list of non-empty text strings from every text node and
    leaf element inside *container*, excluding the job-title anchor itself.
    Useful for extracting company / location / posted_hint.
    """
    texts: list[str] = []
    for element in container.descendants:
        # Skip the title anchor — we already captured it
        if element.name == "a" and _is_job_link(element.get("href", "")):
            continue
        if isinstance(element, str):
            t = _clean(element)
            if t:
                texts.append(t)
    return texts


def _walk_up_to_block(anchor) -> object:
    """
    Walk up the DOM from *anchor* until we find a block-level container
    (tr, td, div, li, article, section) or we exhaust the tree.
    We want the smallest container that still holds company/location/hint.
    """
    BLOCK_TAGS = {"tr", "td", "div", "li", "article", "section", "table"}
    node = anchor.parent
    while node is not None:
        if node.name in BLOCK_TAGS:
            return node
        node = node.parent
    return anchor.parent  # last resort


def _find_enclosing_row_block(anchor) -> object:
    """
    Return the best container block for a job entry.

    Strategy: walk up looking for a <tr> that contains more than just the
    title link — ideally the nearest <table> that groups title + company +
    location + hint rows.  If the <td> parent <tr> is a single-cell row
    (common in LinkedIn table-based layouts), we step one more level to the
    enclosing <table> and use that.
    """
    # Find nearest <tr>
    node = anchor.parent
    while node and node.name != "tr":
        node = node.parent

    if node is None:
        return _walk_up_to_block(anchor)

    # Check if this <tr> has a parent <table>  — if so, use the <table>
    # because the company/location rows are sibling <tr>s inside the same table
    parent_table = node.find_parent("table")
    if parent_table:
        return parent_table

    return node


# ---------------------------------------------------------------------------
# Core single-message parser
# ---------------------------------------------------------------------------

def parse_message(msg: dict) -> list[dict]:
    """
    Parse one email message dict (A2 schema) and return a list of job rows.

    Returns [] (not raises) if parsing fails or finds no jobs.
    """
    msg_id = msg.get("message_id", "<unknown>")
    html = msg.get("html_body", "")
    if not html:
        print(f"No html_body in message {msg_id}", file=sys.stderr)
        return []

    soup = BeautifulSoup(html, "html.parser")

    seen_job_ids: set[str] = set()
    jobs: list[dict] = []

    # Find every anchor whose href matches a LinkedIn jobs/view URL
    for anchor in soup.find_all("a", href=_is_job_link):
        href = anchor.get("href", "")
        title = _clean(anchor.get_text())

        # Skip anchors with empty or blacklisted titles
        if not title or _is_skip_title(title):
            continue

        # Derive stable job_id first for dedup
        job_id_temp = derive_job_id(href, title, "")  # company unknown yet
        numeric_id = _extract_job_id_from_url(href)

        # ------------------------------------------------------------------
        # Extract company / location / posted_hint from surrounding block
        # ------------------------------------------------------------------
        container = _find_enclosing_row_block(anchor)
        sibling_texts = _texts_from_block(container)

        # The title text itself may appear in sibling_texts — remove it
        sibling_texts = [t for t in sibling_texts if t != title]

        # ------------------------------------------------------------------
        # Detect new vs old LinkedIn alert email format.
        #
        # Old format (pre-2026-05): anchor text = job title only. Sibling
        # block contains separate text nodes for company and location:
        #   sibling_texts[0] = "Acme Corp"
        #   sibling_texts[1] = "Remote"  (no " · " separator)
        #
        # New format (2026-05+): anchor text includes the full combined
        # string "Job Title Company · Location [Signals]". After filtering
        # out the exact anchor text, the remaining sibling_texts are:
        #   sibling_texts[0] = job title (repeated text node)
        #   sibling_texts[1] = "Company · Location [Signals]"  (contains " · ")
        #
        # Detection: if sibling_texts[1] contains " · ", use new-format
        # extraction; otherwise fall back to old-format heuristics.
        # ------------------------------------------------------------------
        company = ""
        location = ""
        posted_hint = ""

        s0 = sibling_texts[0] if len(sibling_texts) > 0 else ""
        s1 = sibling_texts[1] if len(sibling_texts) > 1 else ""

        MID_DOT = " · "  # U+00B7 MIDDLE DOT with surrounding spaces
        if MID_DOT in s1:
            # New format: s1 = "Company · Location [signals]"
            # Split only on the FIRST occurrence so company/location can
            # themselves contain " · " (unlikely but defensive).
            dot_idx = s1.index(MID_DOT)
            company = s1[:dot_idx].strip()
            location = s1[dot_idx + len(MID_DOT):].strip()
            # In the new format the anchor already contains the full combined
            # text; use s0 (the repeated title text node) as the clean title
            # if it is non-empty, otherwise keep the anchor text as-is.
            if s0:
                title = s0
        else:
            # Old format: separate sibling text nodes per field.
            company = s0
            location = s1

        # Time-hint pattern: "N days ago", "1 week ago", "5 hours ago", "Just now"
        TIME_RE = re.compile(
            r"^\d+\s+(second|minute|hour|day|week|month)s?\s+ago$|^just\s+now$",
            re.IGNORECASE,
        )
        # Scan from end of sibling_texts for a time hint
        for t in reversed(sibling_texts):
            if TIME_RE.match(t):
                posted_hint = t
                # If location looks like the hint, clear it
                if location == posted_hint:
                    location = ""
                break

        # Round 6: harvest applicant signals from full card text. Join all
        # sibling texts (and title) to handle signals spanning text nodes.
        combined = " ".join([title] + sibling_texts)
        applicants_hint, past_day_hint = _extract_applicant_signals(combined)

        # Re-derive job_id with actual company now known
        job_id = derive_job_id(href, title, company)

        # Dedup: skip if we've already recorded this job in this message
        dedup_key = numeric_id if numeric_id else job_id
        if dedup_key in seen_job_ids:
            print(
                f"  [dedup] skipping duplicate job {dedup_key} ('{title}')",
                file=sys.stderr,
            )
            continue
        seen_job_ids.add(dedup_key)

        jobs.append(
            {
                "job_id": job_id,
                "title": title,
                "company": company,
                "location": location,
                "url": href,
                "posted_hint": posted_hint,
                "applicants_hint": applicants_hint,
                "past_day_hint": past_day_hint,
            }
        )

    print(f"Parsed {len(jobs)} jobs from message {msg_id}", file=sys.stderr)
    return jobs


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"JSON parse error: {exc}", file=sys.stderr)
        sys.exit(2)

    # Accept both a single object and an array of objects
    if isinstance(data, dict):
        messages = [data]
    elif isinstance(data, list):
        messages = data
    else:
        print("Input must be a JSON object or array of objects", file=sys.stderr)
        sys.exit(2)

    all_jobs: list[dict] = []
    for msg in messages:
        all_jobs.extend(parse_message(msg))

    # Cross-email dedup: if the same job_id appears in multiple emails,
    # keep only the first occurrence (earlier email wins). This prevents
    # N×M row explosion when the same job alert is sent more than once.
    seen_global: set[str] = set()
    deduped: list[dict] = []
    for job in all_jobs:
        jid = job.get("job_id", "")
        if jid and jid in seen_global:
            print(
                f"  [cross-email dedup] dropping duplicate job_id {jid}",
                file=sys.stderr,
            )
            continue
        if jid:
            seen_global.add(jid)
        deduped.append(job)

    print(json.dumps(deduped, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
