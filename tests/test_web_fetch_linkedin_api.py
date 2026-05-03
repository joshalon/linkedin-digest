"""Unit + integration tests for linkedin_url_to_api_url and the Guest API fetch path.

Test cases
----------
U1 — Tracking URL (/comm/jobs/view/{id}/?trackingId=...) → Guest API URL
U2 — Plain URL (/jobs/view/{id}) → Guest API URL (same result)
U3 — URL without numeric job ID → raises ValueError
I1 — Integration: fetch real JD content via Guest API, verify > 1000 chars
"""

import unittest

from scripts.web_fetch import linkedin_url_to_api_url, fetch_jd_text


EXPECTED_API_URL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/4399071204"


class TestLinkedinUrlToApiUrl(unittest.TestCase):
    """Unit tests for the URL transform helper — no network, no I/O."""

    def test_u1_tracking_url(self):
        """Tracking-laden /comm/jobs/view/ URL extracts correct job ID."""
        tracking_url = (
            "https://www.linkedin.com/comm/jobs/view/4399071204/"
            "?trackingId=az7aEDN03Ztmg2HMRUkVUQ%3D%3D"
            "&refId=SHX18bwmOWUwLJNNXitZPg%3D%3D"
        )
        result = linkedin_url_to_api_url(tracking_url)
        self.assertEqual(
            result,
            EXPECTED_API_URL,
            "Tracking URL must map to Guest API endpoint with correct job ID",
        )

    def test_u2_plain_url(self):
        """Plain /jobs/view/{id} URL produces the same Guest API URL."""
        plain_url = "https://www.linkedin.com/jobs/view/4399071204"
        result = linkedin_url_to_api_url(plain_url)
        self.assertEqual(
            result,
            EXPECTED_API_URL,
            "Plain /jobs/view/ URL must produce the same Guest API endpoint",
        )

    def test_u3_no_job_id_raises_value_error(self):
        """URL without a 10+ digit numeric job ID raises ValueError."""
        with self.assertRaises(ValueError, msg="Should raise ValueError for URL with no job ID"):
            linkedin_url_to_api_url("https://www.linkedin.com/jobs/search/?keywords=python")

    def test_u3b_non_linkedin_url_without_id_raises(self):
        """Non-numeric-only URL raises ValueError."""
        with self.assertRaises(ValueError):
            linkedin_url_to_api_url("https://www.linkedin.com/in/someprofile")


class TestLinkedinGuestApiFetch(unittest.TestCase):
    """Integration test: fetch real JD content via the Guest API path.

    Requires network access. Skipped automatically if the fetch returns
    empty (e.g., rate-limited or no network) to avoid flakiness in CI.
    """

    def test_i1_fetch_real_jd_via_guest_api(self):
        """fetch_jd_text on a LinkedIn tracking URL returns real JD content > 1000 chars."""
        # Job 4399071204 is a sample LinkedIn job ID used for integration testing.
        tracking_url = (
            "https://www.linkedin.com/comm/jobs/view/4399071204/"
            "?trackingId=az7aEDN03Ztmg2HMRUkVUQ%3D%3D"
        )
        text, elapsed_ms = fetch_jd_text(tracking_url, timeout=30)

        if not text:
            self.skipTest(
                "fetch_jd_text returned empty string — network unavailable or job delisted"
            )

        self.assertGreater(
            len(text),
            1000,
            f"Expected JD content > 1000 chars from Guest API; got {len(text)} chars. "
            "If this is ~138 chars, the login wall is being hit instead of the Guest API.",
        )
        # Sanity: should not look like the LinkedIn login wall
        self.assertNotIn(
            "Sign in",
            text[:200],
            "Response looks like the LinkedIn login wall, not JD content",
        )


if __name__ == "__main__":
    unittest.main()
