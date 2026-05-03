"""Unit tests for pipeline.load_seen_ids() — Bug 3 regression guard.

Verifies that load_seen_ids correctly handles the current state file schema
{job_id: timestamp, ...} (a dict whose keys are job IDs), as well as the
legacy list-based schemas for backward compatibility.
"""

import json
import tempfile
import unittest
from pathlib import Path

from scripts.pipeline import load_seen_ids


class TestLoadSeenIdsDictSchema(unittest.TestCase):
    """Current schema: {job_id: timestamp, ...} — keys are the job IDs."""

    def test_returns_keys_as_seen_set(self):
        """Primary regression test for Bug 3."""
        data = {
            "abc123": "2026-05-01T10:00:00-04:00",
            "def456": "2026-05-02T10:00:00-04:00",
        }
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        ) as fh:
            json.dump(data, fh)
            tmp = Path(fh.name)
        try:
            result = load_seen_ids(tmp)
            self.assertEqual(result, {"abc123", "def456"})
        finally:
            tmp.unlink(missing_ok=True)

    def test_returns_all_keys_from_real_format(self):
        """Simulate the real seen_jobs.json format with linkedin_ prefixed IDs."""
        data = {
            "linkedin_4403748590": "2026-04-25T12:44:20.126119-04:00",
            "linkedin_4405826176": "2026-04-25T12:44:20.126119-04:00",
            "linkedin_4395727511": "2026-04-25T12:44:20.126119-04:00",
        }
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        ) as fh:
            json.dump(data, fh)
            tmp = Path(fh.name)
        try:
            result = load_seen_ids(tmp)
            self.assertEqual(
                result,
                {
                    "linkedin_4403748590",
                    "linkedin_4405826176",
                    "linkedin_4395727511",
                },
            )
        finally:
            tmp.unlink(missing_ok=True)


class TestLoadSeenIdsLegacySchemas(unittest.TestCase):
    """Legacy schemas still work (forward compatibility)."""

    def test_list_schema(self):
        data = ["id_aaa", "id_bbb", "id_ccc"]
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        ) as fh:
            json.dump(data, fh)
            tmp = Path(fh.name)
        try:
            result = load_seen_ids(tmp)
            self.assertEqual(result, {"id_aaa", "id_bbb", "id_ccc"})
        finally:
            tmp.unlink(missing_ok=True)

    def test_job_ids_key_schema(self):
        data = {"job_ids": ["id_111", "id_222"]}
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        ) as fh:
            json.dump(data, fh)
            tmp = Path(fh.name)
        try:
            result = load_seen_ids(tmp)
            self.assertEqual(result, {"id_111", "id_222"})
        finally:
            tmp.unlink(missing_ok=True)

    def test_seen_ids_key_schema(self):
        data = {"seen_ids": ["id_333", "id_444"]}
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        ) as fh:
            json.dump(data, fh)
            tmp = Path(fh.name)
        try:
            result = load_seen_ids(tmp)
            self.assertEqual(result, {"id_333", "id_444"})
        finally:
            tmp.unlink(missing_ok=True)


class TestLoadSeenIdsEdgeCases(unittest.TestCase):
    """Edge cases: missing file, empty file, bad JSON."""

    def test_missing_file_returns_empty_set(self):
        result = load_seen_ids(Path("/tmp/does_not_exist_linkedin_digest.json"))
        self.assertEqual(result, set())

    def test_empty_dict_returns_empty_set(self):
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        ) as fh:
            json.dump({}, fh)
            tmp = Path(fh.name)
        try:
            result = load_seen_ids(tmp)
            self.assertEqual(result, set())
        finally:
            tmp.unlink(missing_ok=True)

    def test_empty_list_returns_empty_set(self):
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        ) as fh:
            json.dump([], fh)
            tmp = Path(fh.name)
        try:
            result = load_seen_ids(tmp)
            self.assertEqual(result, set())
        finally:
            tmp.unlink(missing_ok=True)

    def test_corrupt_json_returns_empty_set(self):
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        ) as fh:
            fh.write("{bad json")
            tmp = Path(fh.name)
        try:
            result = load_seen_ids(tmp)
            self.assertEqual(result, set())
        finally:
            tmp.unlink(missing_ok=True)

    def test_union_of_multiple_files(self):
        """Passing multiple paths returns union of all IDs."""
        data1 = {"id_aaa": "2026-01-01T00:00:00Z", "id_bbb": "2026-01-02T00:00:00Z"}
        data2 = {"id_ccc": "2026-01-03T00:00:00Z"}
        with (
            tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f1,
            tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f2,
        ):
            json.dump(data1, f1)
            json.dump(data2, f2)
            tmp1, tmp2 = Path(f1.name), Path(f2.name)
        try:
            result = load_seen_ids(tmp1, tmp2)
            self.assertEqual(result, {"id_aaa", "id_bbb", "id_ccc"})
        finally:
            tmp1.unlink(missing_ok=True)
            tmp2.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
