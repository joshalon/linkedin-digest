"""Dry-run integration test for scripts/opus_synthesizer.py.

Verifies the full file-write + telemetry + (mocked) Telegram send pipeline
without making any real Opus call or network request.

Dry-run mechanism
-----------------
We pass ``--dry-run --mock-response tests/fixtures/opus_mock_response.json``
to the synthesizer.  In dry-run mode, ``invoke_opus`` reads the mock JSON
from disk instead of calling ``claude -p``.

Telegram suppression
--------------------
We pass ``--skip-telegram`` to the synthesizer CLI.  This is a CLI flag
that makes ``run_synthesizer`` call ``_send_telegram_file(..., skip_send=True)``,
which returns 0 immediately without invoking send_telegram.sh.  No
subprocess patching is needed because the flag is a first-class parameter.

Round 12 assertions
-------------------
Test (e) verifies that ``digest_archive_md5`` in the run summary event
matches the actual md5 of the written digest file, proving the file-mode
contract: write → md5-after-write → log the md5.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Fixture root
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURE_PATH = REPO_ROOT / "tests" / "fixtures" / "opus_test_basic.json"
MOCK_RESPONSE_PATH = REPO_ROOT / "tests" / "fixtures" / "opus_mock_response.json"


# ---------------------------------------------------------------------------
# Helper: split combined fixture into three temp files
# ---------------------------------------------------------------------------


def _write_split_fixtures(tmp_dir: Path, fixture: dict) -> tuple[Path, Path, Path]:
    """Write the three input files from the combined fixture into tmp_dir."""
    pipeline_path = tmp_dir / "pipeline-TEST-FIXTURE.json"
    sonnet_path = tmp_dir / "sonnet-TEST-FIXTURE.json"
    jds_path = tmp_dir / "pipeline-TEST-FIXTURE-jds.json"

    pipeline_path.write_text(
        json.dumps(fixture["pipeline"], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    sonnet_path.write_text(
        json.dumps(fixture["sonnet"], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    jds_path.write_text(
        json.dumps(fixture["jds"], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return pipeline_path, sonnet_path, jds_path


# ---------------------------------------------------------------------------
# Main test
# ---------------------------------------------------------------------------


def test_opus_synthesizer_dryrun():
    """Full dry-run integration test for opus_synthesizer."""
    # Load combined fixture
    assert FIXTURE_PATH.exists(), f"Test fixture missing: {FIXTURE_PATH}"
    assert MOCK_RESPONSE_PATH.exists(), f"Mock response missing: {MOCK_RESPONSE_PATH}"

    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        output_dir = tmp_dir / "output"
        logs_dir = tmp_dir / "logs"
        output_dir.mkdir()
        logs_dir.mkdir()

        # Split fixture into three files
        pipeline_path, sonnet_path, jds_path = _write_split_fixtures(tmp_dir, fixture)

        # Import here so REPO_ROOT inside the module resolves correctly
        from scripts.opus_synthesizer import run_synthesizer

        rc = run_synthesizer(
            pipeline_path=pipeline_path,
            sonnet_path=sonnet_path,
            jds_path=jds_path,
            run_id="TEST-FIXTURE",
            output_dir=output_dir,
            logs_dir=logs_dir,
            dry_run=True,
            mock_response_path=MOCK_RESPONSE_PATH,
            skip_telegram=True,
            repo_root=REPO_ROOT,
        )

        assert rc == 0, f"run_synthesizer returned non-zero exit code: {rc}"

        # (a) Digest file was written
        digest_path = output_dir / "digest-TEST-FIXTURE.md"
        assert digest_path.exists(), f"Digest file not created: {digest_path}"
        digest_text = digest_path.read_text(encoding="utf-8")

        # (b) Digest contains "Forward Deployed" (row 1 surfaced)
        assert "Forward Deployed" in digest_text, (
            "Expected 'Forward Deployed' in digest (row 1 should be surfaced)"
        )

        # (b) ExampleImplCo appears ONLY in skipped/Notes section, NOT in ranked surfaced list
        # The digest has ranked jobs under "### 1." and "### 2." — ExampleImplCo should not
        # appear in a "### N." heading, only in Notes.
        lines = digest_text.split("\n")
        ranked_section_lines = []
        in_notes = False
        for line in lines:
            if line.strip().startswith("### Notes"):
                in_notes = True
            if not in_notes:
                ranked_section_lines.append(line)

        ranked_text = "\n".join(ranked_section_lines)
        assert "ExampleImplCo" not in ranked_text, (
            "ExampleImplCo should NOT appear in the ranked surfaced section "
            f"(only in Notes/skip section). Found in: {ranked_text[:500]}"
        )

        # ExampleImplCo should be somewhere in the digest (in Notes)
        assert "ExampleImplCo" in digest_text, (
            "ExampleImplCo should appear in the digest (in Notes/skip section)"
        )

        # (c) opus jsonl has exactly 3 per-row decision lines
        opus_jsonl_path = logs_dir / "opus-TEST-FIXTURE.jsonl"
        assert opus_jsonl_path.exists(), f"Opus JSONL not created: {opus_jsonl_path}"
        opus_lines = [
            line for line in opus_jsonl_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        decision_lines = []
        for line in opus_lines:
            try:
                obj = json.loads(line)
                if "opus_decision" in obj:
                    decision_lines.append(obj)
            except json.JSONDecodeError:
                pass
        assert len(decision_lines) == 3, (
            f"Expected 3 per-row decision lines in opus jsonl, got {len(decision_lines)}"
        )

        # (d) run jsonl has the opus_synthesis_complete event
        run_jsonl_path = logs_dir / "run-TEST-FIXTURE.jsonl"
        assert run_jsonl_path.exists(), f"Run JSONL not created: {run_jsonl_path}"
        run_lines = [
            line for line in run_jsonl_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        run_events = []
        for line in run_lines:
            try:
                obj = json.loads(line)
                run_events.append(obj)
            except json.JSONDecodeError:
                pass
        synthesis_events = [e for e in run_events if e.get("event") == "opus_synthesis_complete"]
        assert len(synthesis_events) >= 1, (
            "Expected at least one opus_synthesis_complete event in run jsonl"
        )
        summary_event = synthesis_events[0]

        # (e) digest_archive_md5 matches actual md5 of the written file
        actual_md5 = hashlib.md5(digest_path.read_bytes()).hexdigest()
        logged_md5 = summary_event.get("digest_archive_md5", "")
        assert logged_md5 == actual_md5, (
            f"digest_archive_md5 mismatch: logged={logged_md5!r} actual={actual_md5!r}"
        )

        # Extra sanity: rows_in=3, rows_surfaced=2
        assert summary_event.get("rows_in") == 3, (
            f"Expected rows_in=3, got {summary_event.get('rows_in')}"
        )
        assert summary_event.get("rows_surfaced") == 2, (
            f"Expected rows_surfaced=2, got {summary_event.get('rows_surfaced')}"
        )

        # VC re-verification: ExampleImplCo should appear in vc_reverify_decisions with "skip"
        vc_decisions = summary_event.get("vc_reverify_decisions", {})
        assert "ExampleImplCo" in vc_decisions, (
            f"Expected ExampleImplCo in vc_reverify_decisions, got {vc_decisions}"
        )
        assert vc_decisions["ExampleImplCo"] == "skip", (
            f"Expected ExampleImplCo vc decision='skip', got {vc_decisions['ExampleImplCo']!r}"
        )


# ---------------------------------------------------------------------------
# Additional: empty-bucket case
# ---------------------------------------------------------------------------


def test_opus_synthesizer_empty_bucket():
    """Verify the empty-bucket case: no Opus call, 0-jobs digest written + sent."""
    empty_pipeline = {
        "run_id": "TEST-EMPTY",
        "timestamp": "2026-05-02T12:00:00+00:00",
        "clearly_fit": [],
        "ambiguous": [],
        "dropped": [],
    }
    empty_sonnet = {
        "run_id": "TEST-EMPTY",
        "timestamp": "2026-05-02T12:05:00+00:00",
        "pipeline_timestamp": "2026-05-02T12:00:00+00:00",
        "clearly_fit": [],
        "ambiguous_resolved": [],
        "dropped": [],
    }

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        output_dir = tmp_dir / "output"
        logs_dir = tmp_dir / "logs"
        output_dir.mkdir()
        logs_dir.mkdir()

        pipeline_path = tmp_dir / "pipeline-TEST-EMPTY.json"
        sonnet_path = tmp_dir / "sonnet-TEST-EMPTY.json"
        jds_path = tmp_dir / "pipeline-TEST-EMPTY-jds.json"

        pipeline_path.write_text(json.dumps(empty_pipeline, indent=2), encoding="utf-8")
        sonnet_path.write_text(json.dumps(empty_sonnet, indent=2), encoding="utf-8")
        jds_path.write_text("{}", encoding="utf-8")

        from scripts.opus_synthesizer import run_synthesizer

        rc = run_synthesizer(
            pipeline_path=pipeline_path,
            sonnet_path=sonnet_path,
            jds_path=jds_path,
            run_id="TEST-EMPTY",
            output_dir=output_dir,
            logs_dir=logs_dir,
            dry_run=False,  # dry_run doesn't matter — no Opus call happens
            mock_response_path=None,
            skip_telegram=True,
            repo_root=REPO_ROOT,
        )
        assert rc == 0, f"Empty bucket should exit 0, got {rc}"

        digest_path = output_dir / "digest-TEST-EMPTY.md"
        assert digest_path.exists(), "Empty-bucket digest file should be written"
        digest_text = digest_path.read_text(encoding="utf-8")
        assert "0 new jobs" in digest_text, "Empty-bucket digest should say '0 new jobs'"

        run_jsonl_path = logs_dir / "run-TEST-EMPTY.jsonl"
        assert run_jsonl_path.exists(), "Run JSONL should be written for empty bucket"
        events = [
            json.loads(line)
            for line in run_jsonl_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        synthesis_events = [e for e in events if e.get("event") == "opus_synthesis_complete"]
        assert synthesis_events, "opus_synthesis_complete event should be written for empty bucket"
        evt = synthesis_events[0]
        assert evt.get("rows_in") == 0
        assert evt.get("rows_surfaced") == 0
