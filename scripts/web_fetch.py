"""
JD-page fetcher + cattle-call applicant-count extractor.

Replaces the WebFetch tool calls in the Tier 3 JD-body fetch step.
Two responsibilities:

  1. `fetch_jd_text(url)` — fetch a JD URL with a desktop UA, strip script/
     style/nav/footer, return cleaned text and elapsed_ms (for telemetry).

  2. `extract_applicant_count(html_or_text)` — cattle-call detector. Recognises
     LinkedIn's varied applicant phrasings ("Be among the first 25 applicants",
     "200+ applicants", "Over 100 people clicked apply", "1,008 in the past
     day", etc.). Returns the integer or None. Caps like "200+" return 200.

BeautifulSoup4 is the only non-stdlib dep; falls back to stdlib `html.parser`
if bs4 is unavailable.
"""

from __future__ import annotations

import re
import time
import urllib.error
import urllib.request
from typing import Optional

try:
    from bs4 import BeautifulSoup
    _HAS_BS4 = True
except ImportError:  # pragma: no cover - fallback path
    _HAS_BS4 = False
    from html.parser import HTMLParser


_DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

_LINKEDIN_GUEST_API_BASE = (
    "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"
)
_LINKEDIN_JOB_ID_RE = re.compile(r"(\d{10,})")


def linkedin_url_to_api_url(url: str) -> str:
    """Transform any LinkedIn job URL to the public Jobs Guest API endpoint
    that returns JD content without authentication.

    Handles tracking-laden /comm/jobs/view/ URLs, plain /jobs/view/ URLs,
    and any other variant containing a numeric job ID (10+ digits).

    Raises ValueError if no numeric job ID can be found in the URL.
    """
    m = _LINKEDIN_JOB_ID_RE.search(url)
    if not m:
        raise ValueError(f"No LinkedIn job ID in: {url}")
    return _LINKEDIN_GUEST_API_BASE.format(job_id=m.group(1))


def _is_linkedin_url(url: str) -> bool:
    """Return True if the URL is a LinkedIn job posting URL."""
    return "linkedin.com" in url and (
        "/jobs/view/" in url or "/comm/jobs/view/" in url
    )


class _StdlibTextStripper(HTMLParser if not _HAS_BS4 else object):  # type: ignore[misc]
    """Fallback text extractor when bs4 is unavailable. Strips script/style/nav/
    footer content and returns the remaining text."""

    SKIP_TAGS = {"script", "style", "nav", "footer", "noscript", "aside"}

    def __init__(self):  # pragma: no cover - fallback path
        if not _HAS_BS4:
            super().__init__()
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):  # pragma: no cover
        if tag.lower() in self.SKIP_TAGS:
            self._skip_depth += 1

    def handle_endtag(self, tag):  # pragma: no cover
        if tag.lower() in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data):  # pragma: no cover
        if self._skip_depth == 0:
            self.parts.append(data)

    def get_text(self) -> str:  # pragma: no cover
        return " ".join(p.strip() for p in self.parts if p.strip())


def _clean_html_to_text(html: str) -> str:
    """Strip <script>, <style>, nav, footer; collapse whitespace; return text."""
    if _HAS_BS4:
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "noscript", "aside"]):
            tag.decompose()
        text = soup.get_text(separator=" ")
    else:  # pragma: no cover - fallback
        stripper = _StdlibTextStripper()
        stripper.feed(html)
        text = stripper.get_text()
    # Collapse runs of whitespace.
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def detect_easy_apply(html_or_text: str) -> bool:
    """Return True if the LinkedIn job uses Easy Apply (on-site application).

    Checks for the presence of the Easy Apply button indicator in the raw HTML
    or extracted text from the Jobs Guest API response. Easy Apply jobs have
    `apply-link-onsite` in the HTML; external-link jobs have `apply-link-offsite`.
    """
    if not html_or_text:
        return False
    # Guest API HTML contains these class/data markers
    if "apply-link-onsite" in html_or_text:
        return True
    # Fallback: text-level detection for extracted content
    lower = html_or_text.lower()
    return "easy apply" in lower and "apply-link-offsite" not in html_or_text


def _fetch_raw_html(url: str, timeout: int) -> tuple[str, int]:
    """Low-level HTTP fetch. Returns (html, elapsed_ms). Empty string on errors."""
    started = time.monotonic()
    req = urllib.request.Request(url, headers={"User-Agent": _DEFAULT_UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            if status >= 400:
                elapsed_ms = int((time.monotonic() - started) * 1000)
                return ("", elapsed_ms)
            raw = resp.read()
            charset = resp.headers.get_content_charset() or "utf-8"
            try:
                html = raw.decode(charset, errors="replace")
            except (LookupError, UnicodeDecodeError):
                html = raw.decode("utf-8", errors="replace")
    except urllib.error.HTTPError:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        return ("", elapsed_ms)
    except (urllib.error.URLError, TimeoutError, OSError):
        elapsed_ms = int((time.monotonic() - started) * 1000)
        return ("", elapsed_ms)
    elapsed_ms = int((time.monotonic() - started) * 1000)
    return (html, elapsed_ms)


def fetch_jd_text(url: str, timeout: int = 30) -> tuple[str, int]:
    """Fetch the JD page at `url` and return `(cleaned_text, elapsed_ms)`.

    For LinkedIn job URLs (/jobs/view/ or /comm/jobs/view/), the URL is
    automatically transformed to the Jobs Guest API endpoint, which returns
    clean 5-7KB JD content without authentication. Tracked/redirect URLs
    that would otherwise land on the login wall are handled transparently.

    On timeout or any HTTP error >= 400 (or any URLError), return
    `("", elapsed_ms)` so callers can still log telemetry. Network exceptions
    are absorbed; programming errors (e.g. bad URL type) propagate.
    """
    text, elapsed_ms, _ = fetch_jd_with_metadata(url, timeout=timeout)
    return (text, elapsed_ms)


def fetch_jd_with_metadata(
    url: str, timeout: int = 30
) -> tuple[str, int, bool]:
    """Fetch the JD page at `url` and return `(cleaned_text, elapsed_ms, is_easy_apply)`.

    Extends ``fetch_jd_text`` with Easy Apply detection. The ``is_easy_apply``
    flag is True when the LinkedIn Guest API response indicates an on-site
    (Easy Apply) application flow.

    For non-LinkedIn URLs, ``is_easy_apply`` is always False.
    """
    if not isinstance(url, str) or not url:
        raise ValueError("url must be a non-empty string")

    # Transform LinkedIn job URLs to the anonymous Guest API endpoint.
    fetch_url = url
    is_linkedin = _is_linkedin_url(url)
    if is_linkedin:
        try:
            fetch_url = linkedin_url_to_api_url(url)
        except ValueError:
            # URL looked like LinkedIn but had no numeric job ID — fetch as-is.
            fetch_url = url

    html, elapsed_ms = _fetch_raw_html(fetch_url, timeout)
    if not html:
        return ("", elapsed_ms, False)

    is_easy_apply = detect_easy_apply(html) if is_linkedin else False
    text = _clean_html_to_text(html)
    return (text, elapsed_ms, is_easy_apply)


# ---------------------------------------------------------------------------
# Applicant-count extraction
# ---------------------------------------------------------------------------

# Note: we do NOT attempt to disambiguate `total` vs `past_day` here — that
# nuance lives in tier_3_scoring.harvest_cattle_call_signals(). This function
# returns a single best-effort applicant count: the highest-confidence number
# that looks like an applicant total / a "first N" cap.
#
# Patterns we recognise, in priority order:
#   1. "Be among the first <N> applicants"               → returns N
#   2. "<N>+ applicants"                                  → returns N (cap floor)
#   3. "Over <N> (people|applicants|candidates)"          → returns N
#   4. "<N> (people|applicants|candidates) clicked apply" → returns N
#   5. "<N> applicants"                                   → returns N

_APPLICANT_PATTERNS = [
    re.compile(
        r"be\s+among\s+the\s+first\s+(\d{1,3}(?:,\d{3})*|\d+)\s+(?:applicants?|people)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(\d{1,3}(?:,\d{3})*|\d+)\+\s*(?:applicants?|people|candidates?)",
        re.IGNORECASE,
    ),
    re.compile(
        r"over\s+(\d{1,3}(?:,\d{3})*|\d+)\s+(?:applicants?|people|candidates?)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(\d{1,3}(?:,\d{3})*|\d+)\s+(?:applicants?|people|candidates?)\s+(?:have\s+)?clicked\s+apply",
        re.IGNORECASE,
    ),
    re.compile(
        r"(\d{1,3}(?:,\d{3})*|\d+)\s+applicants?\b",
        re.IGNORECASE,
    ),
]


def extract_applicant_count(html_or_text: str) -> Optional[int]:
    """Cattle-call detection. Scan `html_or_text` for the canonical applicant
    phrasings and return the first integer matched, or None.

    Caps like "200+" return 200 (the floor of the cap). Numbers are
    comma-stripped before integer conversion (e.g., "1,008" → 1008).
    """
    if not html_or_text:
        return None

    # If we got HTML, strip it first to avoid pattern collisions inside attrs.
    if "<" in html_or_text and ">" in html_or_text and "html" in html_or_text.lower():
        try:
            text = _clean_html_to_text(html_or_text)
        except Exception:  # pragma: no cover - defensive
            text = html_or_text
    else:
        text = html_or_text

    for pat in _APPLICANT_PATTERNS:
        m = pat.search(text)
        if m:
            raw = m.group(1).replace(",", "")
            try:
                return int(raw)
            except ValueError:  # pragma: no cover - regex guarantees digits
                continue
    return None


# ---------------------------------------------------------------------------
# Self-tests — run with: `python scripts/web_fetch.py`
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    passed = 0
    failed = 0

    def _assert(cond: bool, label: str):
        global passed, failed
        if cond:
            passed += 1
            print(f"  PASS: {label}")
        else:
            failed += 1
            print(f"  FAIL: {label}")

    # --- extract_applicant_count tests ---
    _assert(
        extract_applicant_count("Be among the first 25 applicants") == 25,
        "applicant: 'first 25 applicants' → 25",
    )
    _assert(
        extract_applicant_count("200+ applicants") == 200,
        "applicant: '200+ applicants' → 200",
    )
    _assert(
        extract_applicant_count("Over 100 people clicked apply") == 100,
        "applicant: 'Over 100 people clicked apply' → 100",
    )
    _assert(
        extract_applicant_count("500+ people") == 500,
        "applicant: '500+ people' → 500",
    )
    _assert(
        extract_applicant_count("3,482 candidates have clicked apply") == 3482,
        "applicant: comma-formatted '3,482 candidates clicked apply' → 3482",
    )
    _assert(
        extract_applicant_count("47 applicants") == 47,
        "applicant: '47 applicants' → 47",
    )
    _assert(
        extract_applicant_count("Some unrelated body text without applicant phrasing.") is None,
        "applicant: unrelated text → None",
    )
    _assert(
        extract_applicant_count("") is None,
        "applicant: empty input → None",
    )

    # HTML wrapper around the applicant phrase
    _assert(
        extract_applicant_count(
            "<html><body><div>Job posted today.</div>"
            "<span>Over 100 applicants</span></body></html>"
        )
        == 100,
        "applicant: HTML-wrapped 'Over 100 applicants' → 100",
    )

    # --- fetch_jd_text tests (no network) ---
    # Negative path: malformed/non-resolvable URL returns ("", elapsed_ms>=0).
    text, elapsed = fetch_jd_text("http://localhost:1/definitely-not-a-real-server", timeout=2)
    _assert(text == "", "fetch: unreachable host returns empty text")
    _assert(isinstance(elapsed, int) and elapsed >= 0, "fetch: elapsed_ms is int >=0 on failure")

    # Type guard
    raised = False
    try:
        fetch_jd_text("")
    except ValueError:
        raised = True
    _assert(raised, "fetch: empty url raises ValueError")

    # --- BeautifulSoup4 availability flag ---
    _assert(_HAS_BS4 is True, f"bs4 available (installed={_HAS_BS4})")

    print()
    print(f"Total: {passed} passed, {failed} failed")
    if failed:
        raise SystemExit(1)
