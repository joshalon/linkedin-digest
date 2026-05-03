"""Unit tests for scripts/parse_linkedin.py — format regression + new format.

Three test cases:
  A. Old HTML structure (pre-2026-05): title in anchor, company/location in
     separate <td> elements. Regression guard if LinkedIn reverts.
  B. New HTML structure (2026-05+): anchor text contains the full combined
     "Job Title Company · Location [signals]" string.
  C. Edge case: job posting with no company / incomplete block — graceful
     fallback to empty company/location fields.

These tests use inline HTML snippets and do NOT make any live requests.
"""

import json
import unittest

from scripts.parse_linkedin import parse_message


# ---------------------------------------------------------------------------
# HTML fixture helpers
# ---------------------------------------------------------------------------

def _wrap_html(body_content: str) -> str:
    """Wrap *body_content* in a minimal valid HTML email skeleton."""
    return (
        "<!DOCTYPE html><html><head><meta charset='UTF-8'></head>"
        "<body>" + body_content + "</body></html>"
    )


def _make_msg(html: str, message_id: str = "test-msg-001") -> dict:
    return {"message_id": message_id, "html_body": html}


# ---------------------------------------------------------------------------
# Fixture A — old format (pre-2026-05)
# Each field is in a separate <td>; anchor text = job title only.
# ---------------------------------------------------------------------------
OLD_FORMAT_HTML = _wrap_html("""
<table>
  <tr>
    <td>
      <a href="https://www.linkedin.com/comm/jobs/view/3812345678/?midToken=AQF">
        Senior Operations Analyst
      </a>
    </td>
  </tr>
  <tr><td>Acme Corp</td></tr>
  <tr><td>Remote</td></tr>
  <tr><td>2 days ago</td></tr>
</table>
""")

# ---------------------------------------------------------------------------
# Fixture B — new format (2026-05+)
# Anchor text is the full combined string; company embedded after " · ".
# ---------------------------------------------------------------------------
NEW_FORMAT_HTML = _wrap_html("""
<table>
  <tr>
    <td>
      <a href="https://www.linkedin.com/comm/jobs/view/4348168004/?midToken=AQG">
        Product Manager, Enterprise Developer Enablement Netflix · United States (Remote) Actively recruiting
      </a>
    </td>
  </tr>
  <tr><td>Product Manager, Enterprise Developer Enablement</td></tr>
  <tr><td>Netflix · United States (Remote) Actively recruiting</td></tr>
</table>
""")

# Variant of new format — recruiter middleman (Jobs Ai) should have correct company.
NEW_FORMAT_HTML_RECRUITER = _wrap_html("""
<table>
  <tr>
    <td>
      <a href="https://www.linkedin.com/comm/jobs/view/4409164940/?midToken=AQH">
        AI Product Manager (Remote) Jobs Ai · United States (Remote) Easy Apply
      </a>
    </td>
  </tr>
  <tr><td>AI Product Manager (Remote)</td></tr>
  <tr><td>Jobs Ai · United States (Remote) Easy Apply</td></tr>
</table>
""")

# ---------------------------------------------------------------------------
# Fixture C — no company block (anchor has no surrounding sibling texts)
# Parser must return empty-string company/location without raising.
# ---------------------------------------------------------------------------
NO_COMPANY_HTML = _wrap_html("""
<div>
  <a href="https://www.linkedin.com/jobs/view/9999000001?midToken=AQI">
    Staff Engineer
  </a>
</div>
""")


class TestParseLinkedinOldFormat(unittest.TestCase):
    """Fixture A: old HTML structure still works after the fix."""

    def setUp(self):
        self.jobs = parse_message(_make_msg(OLD_FORMAT_HTML))

    def test_parses_one_job(self):
        self.assertEqual(len(self.jobs), 1)

    def test_title_is_just_job_title(self):
        job = self.jobs[0]
        self.assertEqual(job["title"], "Senior Operations Analyst")

    def test_company_is_acme(self):
        job = self.jobs[0]
        self.assertEqual(job["company"], "Acme Corp")

    def test_location_is_remote(self):
        job = self.jobs[0]
        self.assertEqual(job["location"], "Remote")

    def test_job_id_has_linkedin_prefix(self):
        job = self.jobs[0]
        self.assertTrue(job["job_id"].startswith("linkedin_3812345678"),
                        f"Unexpected job_id: {job['job_id']}")


class TestParseLinkedinNewFormat(unittest.TestCase):
    """Fixture B: new HTML structure — company correctly extracted from ' · ' split."""

    def setUp(self):
        self.jobs = parse_message(_make_msg(NEW_FORMAT_HTML))

    def test_parses_one_job(self):
        self.assertEqual(len(self.jobs), 1)

    def test_title_is_clean_job_title(self):
        """Title must NOT contain ' · Company · Location' suffix."""
        job = self.jobs[0]
        self.assertEqual(job["title"],
                         "Product Manager, Enterprise Developer Enablement")
        self.assertNotIn("·", job["title"],
                         "Title should not contain middle-dot separator")

    def test_company_is_netflix(self):
        """Company must be 'Netflix', not the job title text."""
        job = self.jobs[0]
        self.assertEqual(job["company"], "Netflix")

    def test_location_is_us_remote(self):
        job = self.jobs[0]
        # Location may contain trailing signals; the key requirement is it
        # starts with the actual location and NOT the company name.
        self.assertIn("United States (Remote)", job["location"])
        self.assertNotIn("Netflix", job["location"].split(" · ")[0])

    def test_job_id_has_linkedin_prefix(self):
        job = self.jobs[0]
        self.assertTrue(job["job_id"].startswith("linkedin_4348168004"),
                        f"Unexpected job_id: {job['job_id']}")


class TestParseLinkedinNewFormatRecruiter(unittest.TestCase):
    """Fixture B variant: recruiter middleman — company = 'Jobs Ai', not job title."""

    def setUp(self):
        self.jobs = parse_message(_make_msg(NEW_FORMAT_HTML_RECRUITER))

    def test_parses_one_job(self):
        self.assertEqual(len(self.jobs), 1)

    def test_title_is_clean(self):
        job = self.jobs[0]
        self.assertEqual(job["title"], "AI Product Manager (Remote)")

    def test_company_is_jobs_ai(self):
        job = self.jobs[0]
        self.assertEqual(job["company"], "Jobs Ai",
                         f"Expected 'Jobs Ai' but got: {job['company']!r}")


class TestParseLinkedinNoCompany(unittest.TestCase):
    """Fixture C: posting with no company block — graceful fallback."""

    def setUp(self):
        self.jobs = parse_message(_make_msg(NO_COMPANY_HTML))

    def test_parses_one_job(self):
        self.assertEqual(len(self.jobs), 1)

    def test_title_is_populated(self):
        job = self.jobs[0]
        self.assertEqual(job["title"], "Staff Engineer")

    def test_company_falls_back_to_empty(self):
        """No surrounding sibling texts — company must be empty string, not raise."""
        job = self.jobs[0]
        self.assertEqual(job["company"], "")

    def test_location_falls_back_to_empty(self):
        job = self.jobs[0]
        self.assertEqual(job["location"], "")


if __name__ == "__main__":
    unittest.main()
