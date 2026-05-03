"""Opus synthesis layer — Phase 4 of the linkedin-digest architecture migration.

Reads three input files produced by the preceding pipeline stages:
  - outputs/pipeline-<run_id>.json   (clearly_fit + ambiguous + dropped)
  - outputs/sonnet-<run_id>.json     (Sonnet verdicts on ambiguous bucket)
  - outputs/pipeline-<run_id>-jds.json  (JD body texts keyed by job_id)

Combines them into a single Opus input bucket, invokes
``claude -p --model claude-opus-4-7 --dangerously-skip-permissions``, parses
the Opus JSON response, and produces:
  - output/digest-<RUN_ID>.md          (the digest, sent to Telegram via --file)
  - logs/opus-<RUN_ID>.jsonl           (per-row decision telemetry)
  - logs/run-<RUN_ID>.jsonl            (summary event appended, same file as pipeline/sonnet events)

Round 12 integrity contract (non-negotiable):
  1. digest_markdown is written to disk FIRST, md5 captured AFTER write.
  2. send_telegram.sh --file mode is the ONLY allowed send method.
  3. The model never writes external_verification_passed (run.sh owns that).

Token estimation
----------------
``claude -p`` does not surface token counts, so telemetry uses character-based
estimates: ``int(len(text) / 3.5)``.  Same approach as sonnet_resolver.py.

Dry-run mode
------------
``--dry-run`` skips the real ``claude -p`` call and reads the mock response from
``--mock-response PATH`` instead.  The full file-write + telemetry + (mocked)
Telegram send pipeline is exercised as normal so CI can verify the wiring without
burning Opus quota.

Empty-bucket case
-----------------
If the combined input bucket has 0 rows (everything was dropped/skipped before
reaching Opus), we write a minimal "0 new jobs" digest, send it via --file mode,
append the summary event, and exit 0 — no Opus call is made.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUTS_DIR = REPO_ROOT / "outputs"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "output"
DEFAULT_LOGS_DIR = REPO_ROOT / "logs"
TOKEN_PATH = Path.home() / ".linkedin-digest-token"

CLAUDE_BIN = os.environ.get("CLAUDE_BIN", "claude")
OPUS_MODEL = "claude-opus-4-7"
OPUS_TIMEOUT_S = 300  # 5 minutes

JD_MAX_CHARS = 6000
JD_TRUNCATION_MARKER = " [TRUNCATED]"

PLAYBOOK_FILES = [
    "playbook/JOB_SEARCH_PLAYBOOK.md",
    "playbook/FORBIDDEN_CLAIMS.md",
    "playbook/JD_EVALUATION_HEURISTICS.md",
    "playbook/VC_FILTER_CHEAT_SHEET.md",
    "playbook/COMPANY_WATCH_LIST_EXAMPLE.md",
    "playbook/ACTIVE_PIPELINE.md",
]

# ---------------------------------------------------------------------------
# Auth / env (mirror of scripts/sonnet_resolver.py _load_oauth_token + _build_env)
# ---------------------------------------------------------------------------


def _load_oauth_token(path: Path = TOKEN_PATH) -> Optional[str]:
    """Read the Claude Code OAuth token from disk. Returns None if unreadable."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            value = fh.read().strip()
        return value or None
    except OSError:
        return None


def _build_env() -> Dict[str, str]:
    """Subprocess env: pass through parent env and inject the OAuth token if needed."""
    env = dict(os.environ)
    if "CLAUDE_CODE_OAUTH_TOKEN" not in env:
        token = _load_oauth_token()
        if token:
            env["CLAUDE_CODE_OAUTH_TOKEN"] = token
    return env


# ---------------------------------------------------------------------------
# Token estimation
# ---------------------------------------------------------------------------


def _estimate_tokens(text: str) -> int:
    """Conservative token estimate: ~3.5 chars per token (same as sonnet_resolver.py)."""
    if not text:
        return 0
    return int(len(text) / 3.5)


# ---------------------------------------------------------------------------
# Playbook loading
# ---------------------------------------------------------------------------


def _load_playbook_files(
    repo_root: Path, log_warnings: List[str]
) -> Tuple[str, List[str]]:
    """Load all playbook files, return (section_text, missing_files)."""
    lines = ["=== STRATEGIC CONTEXT ===", ""]
    missing: List[str] = []
    for rel_path in PLAYBOOK_FILES:
        abs_path = repo_root / rel_path
        lines.append(f"--- FILE: {rel_path} ---")
        if abs_path.exists():
            try:
                content = abs_path.read_text(encoding="utf-8")
                lines.append(content)
            except OSError as exc:
                lines.append(f"MISSING: could not read {abs_path}: {exc}")
                missing.append(rel_path)
        else:
            lines.append(f"MISSING: file not found at {abs_path}")
            missing.append(rel_path)
        lines.append("")
    if missing:
        log_warnings.append(f"missing_playbook_files: {missing}")
    return "\n".join(lines), missing


# ---------------------------------------------------------------------------
# Input bucket assembly
# ---------------------------------------------------------------------------


def _assemble_input_rows(
    pipeline_payload: Dict[str, Any],
    sonnet_payload: Dict[str, Any],
    jds_map: Dict[str, str],
    opus_log_entries: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Combine pipeline + sonnet outputs into Opus input rows.

    Include:
      a. ALL clearly_fit rows from pipeline (direct to Opus)
      b. Sonnet-resolved-as-fit with confidence >= 7
      c. Sonnet ambiguous_unresolved rows
      d. Sonnet geo_affiliation_low_confidence_demoted rows (geographic exclusion filter)
      e. Sonnet cap_3 rows

    Exclude (logged to opus_log_entries):
      f. Sonnet skip-verdicted rows
      g. Sonnet fit verdicts with confidence < 7 (treated as ambiguous, see note)
    """
    rows: List[Dict[str, Any]] = []

    # (a) clearly_fit rows from pipeline
    for row in pipeline_payload.get("clearly_fit", []):
        enriched = dict(row)
        # Map final_score to deterministic_score for Opus
        enriched.setdefault("deterministic_score", row.get("final_score"))
        enriched.setdefault("score_caps_applied", [])
        enriched.setdefault("score_boosts_applied", [])
        enriched["ambiguity_reason"] = None
        enriched["sonnet_verdict"] = None
        enriched["sonnet_confidence"] = None
        enriched["sonnet_reasoning"] = None
        enriched["fallback_applied"] = None
        enriched["jd_text"] = _truncate_jd(jds_map.get(row.get("job_id", ""), ""))
        rows.append(enriched)

    # Sonnet-resolved rows
    for row in sonnet_payload.get("ambiguous_resolved", []):
        verdict = row.get("verdict")
        confidence = row.get("confidence", 0)
        fallback = row.get("fallback_applied")
        job_id = row.get("job_id", "")

        # (f) skip — log and exclude
        if verdict == "skip":
            opus_log_entries.append({
                "event": "sonnet_skip_excluded",
                "job_id": job_id,
                "reason": row.get("reasoning", ""),
                "verdict": verdict,
                "ts": _now_iso(),
            })
            continue

        # (g) fit but low confidence — treat as ambiguous (include but note)
        if verdict == "fit" and isinstance(confidence, int) and confidence < 7:
            enriched = _enrich_sonnet_row(row, jds_map)
            # Treat as ambiguous_unresolved for Opus
            enriched["sonnet_verdict"] = "fit_low_confidence_routed_ambiguous"
            rows.append(enriched)
            continue

        # (b) fit with confidence >= 7
        if verdict == "fit":
            rows.append(_enrich_sonnet_row(row, jds_map))
            continue

        # (d) geo_affiliation_low_confidence_demoted (ambiguous_unresolved with that fallback)
        if verdict == "ambiguous_unresolved" and fallback == "geo_affiliation_low_confidence_demoted":
            rows.append(_enrich_sonnet_row(row, jds_map))
            continue

        # (c) ambiguous_unresolved
        if verdict == "ambiguous_unresolved":
            rows.append(_enrich_sonnet_row(row, jds_map))
            continue

        # (e) cap_3
        if verdict == "cap_3":
            rows.append(_enrich_sonnet_row(row, jds_map))
            continue

        # Fallback: unknown verdict — treat as ambiguous
        rows.append(_enrich_sonnet_row(row, jds_map))

    return rows


def _enrich_sonnet_row(row: Dict[str, Any], jds_map: Dict[str, str]) -> Dict[str, Any]:
    """Build an Opus input row from a Sonnet-resolved row."""
    enriched = dict(row)
    job_id = row.get("job_id", "")
    # Map breakdown fields to spec schema
    breakdown = row.get("breakdown", {}) or {}
    enriched.setdefault("deterministic_score", row.get("final_score", breakdown.get("final_score")))
    enriched.setdefault("score_caps_applied", breakdown.get("caps_applied", []))
    enriched.setdefault("score_boosts_applied", breakdown.get("boosts_applied", []))
    # Sonnet fields
    enriched["sonnet_verdict"] = row.get("verdict")
    enriched["sonnet_confidence"] = row.get("confidence")
    enriched["sonnet_reasoning"] = row.get("reasoning")
    enriched["fallback_applied"] = row.get("fallback_applied")
    enriched["jd_text"] = _truncate_jd(jds_map.get(job_id, ""))
    return enriched


def _truncate_jd(text: str) -> str:
    """Truncate JD text to JD_MAX_CHARS and append truncation marker if cut."""
    if not text:
        return ""
    if len(text) > JD_MAX_CHARS:
        return text[:JD_MAX_CHARS] + JD_TRUNCATION_MARKER
    return text


# ---------------------------------------------------------------------------
# Opus prompt construction
# ---------------------------------------------------------------------------

_SIGNAL_BRIEF = """\
=== 2-SIGNAL TARGETING PATTERN ===

The user's proven targeting pattern is two signals:
  Signal 1 — Geographic + role-fit hard filters (configured commute radius, target titles only, salary floor, no excluded companies)
  Signal 2 — AI-native JD language (named AI tools, agentic workflows, AI-native company culture signals)
Roles matching one or both signals strongly are higher priority. Apply this pattern when ranking and reasoning."""

_TASK_INSTRUCTIONS = """\
=== YOUR TASKS ===

You are Opus, the synthesis layer for the user's job digest. Apply the 2-Signal pattern + strategic context loaded above. For each row in the input bucket, do the following:

TASK 1 — VC RE-VERIFICATION (rows with fallback_applied='geo_affiliation_low_confidence_demoted'):
  - Lookup company against VC_FILTER_CHEAT_SHEET.md
  - If company matches a KNOWN_EXCLUDED investor in the cheat sheet:
    decision='skip', reason='geo_affiliation_confirmed_<vc>'
  - If company not in cheat sheet AND no excluded-region mention in JD text:
    decision='skip', reason='geo_affiliation_unverifiable_default_skip'
    (conservative — when in doubt, skip per the user's hard rule)
  - If clearly clean (e.g. major US public company with well-known US-only investors):
    decision='surface'

TASK 2 — RESOLVE AMBIGUOUS_UNRESOLVED ROWS:
  - Read JD text + Sonnet's reasoning
  - Apply 2-Signal pattern + the user's defensible territory (per FORBIDDEN_CLAIMS.md and USER_PROFILE.md)
  - Decision: surface or skip with reasoning

TASK 3 — FINAL RANKING:
  - Order surfaced rows by genuine fit, not just numerical score
  - Two roles at deterministic_score=5 may rank differently based on AI-native signal strength, applicant count, salary clarity, defensible JD body shape
  - When ambiguous: prefer roles where the user's documented portfolio is the natural fit narrative

TASK 4 — COMPOSE 'WHY' REASONING:
  Per surfaced job, write a prose paragraph (60-120 words) explaining:
  - Why this scored what it scored
  - Specifically what makes it a fit (or stretch)
  - Honest gap acknowledgment if applicable
  - Match the existing digest tone (direct, specific, actionable; see ACTIVE_PIPELINE.md for prior digest examples)

TASK 5 — FLAG CONCERNING PATTERNS:
  For each surfaced job, flag if any apply:
  - 'stretch_pattern': long-shot fit being optimistically framed (ref FORBIDDEN_CLAIMS.md)
  - 'headline_signal_only': good salary + AI mention but JD body shape mismatched
  - 'already_applied': cross-check ACTIVE_PIPELINE.md, do NOT re-surface roles already applied to

  Add these flags to the row's 'opus_concerns' field.

TASK 6 — COMPOSE DIGEST MARKDOWN:
  Use this exact structure (match existing digest format from output/digest-<TS>.md historical examples):

  # LinkedIn Digest — <YYYY-MM-DD> <HH:MM> ET

  <N> new jobs (<inbound> inbound · <t1_drops> Tier 1 drops · <t2_drops> Tier 2 drops · <stale> stale · <t3_drops> Tier 3 body drops)

  ---

  ### 1. <Title> @ <Company> — <score>/10
  - Location: <loc> | Salary: <range> | Framing: <ops|pm|ai-solutions|implementation|hybrid>
  - Why: <opus prose paragraph from Task 4>
  - Gap: <opus gap acknowledgment if applicable>
  - Link: <url>

  <repeat for each surfaced job, ranked>

  ---
  ### Stale — removed from digest
  <list>

  ---
  ### Tier 3 body drops (passed Tier 2, dropped on JD inspection)
  <list>

  ---
  ### Notes
  <opus's run-specific notes: filter pattern observations, VC verification results, any concerning trends across surfaced set>

OUTPUT FORMAT (CRITICAL — return ONLY this JSON, no preamble, no postamble, no markdown fences):

{
  "digest_markdown": "<full markdown content as a single JSON string with \\n line breaks>",
  "per_row_decisions": [
    {
      "job_id": "...",
      "opus_decision": "surface" | "skip",
      "opus_reasoning": "<one sentence>",
      "opus_concerns": [...],
      "final_rank": <int or null if skipped>
    },
    ...
  ]
}"""


def build_opus_prompt(
    rows: List[Dict[str, Any]],
    run_id: str,
    repo_root: Path,
    log_warnings: List[str],
) -> Tuple[str, List[str]]:
    """Construct the full Opus prompt. Returns (prompt_text, missing_playbook_files)."""
    # Section 1: strategic context
    section1, missing_files = _load_playbook_files(repo_root, log_warnings)

    # Section 2: 2-signal brief (verbatim)
    section2 = _SIGNAL_BRIEF

    # Section 3: input bucket JSON
    payload = {
        "run_id": run_id,
        "rows": rows,
    }
    section3 = "=== INPUT BUCKET ===\n\n" + json.dumps(payload, indent=2, ensure_ascii=False)

    # Section 4: task instructions (verbatim)
    section4 = _TASK_INSTRUCTIONS

    prompt = "\n\n".join([section1, section2, section3, section4])
    return prompt, missing_files


# ---------------------------------------------------------------------------
# Opus invocation
# ---------------------------------------------------------------------------


def invoke_opus(
    prompt: str,
    *,
    timeout: int = OPUS_TIMEOUT_S,
    dry_run: bool = False,
    mock_response_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Invoke Opus via claude CLI or return mock response in dry-run mode.

    Returns:
        {
          "raw_text": str,
          "stderr": str,
          "latency_ms": int,
          "exit_code": int,   # -1 on timeout
          "timed_out": bool,
        }
    """
    if dry_run:
        if mock_response_path is None:
            return {
                "raw_text": '{"digest_markdown": "# dry-run\\n0 new jobs", "per_row_decisions": []}',
                "stderr": "",
                "latency_ms": 0,
                "exit_code": 0,
                "timed_out": False,
            }
        try:
            raw = mock_response_path.read_text(encoding="utf-8")
        except OSError as exc:
            return {
                "raw_text": "",
                "stderr": f"could not read mock-response file: {exc}",
                "latency_ms": 0,
                "exit_code": 1,
                "timed_out": False,
            }
        return {
            "raw_text": raw,
            "stderr": "",
            "latency_ms": 0,
            "exit_code": 0,
            "timed_out": False,
        }

    env = _build_env()
    cmd = [
        CLAUDE_BIN,
        "-p",
        "--model",
        OPUS_MODEL,
        "--dangerously-skip-permissions",
    ]
    started = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            check=False,
        )
        latency_ms = int((time.monotonic() - started) * 1000)
        return {
            "raw_text": proc.stdout or "",
            "stderr": proc.stderr or "",
            "latency_ms": latency_ms,
            "exit_code": int(proc.returncode),
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        latency_ms = int((time.monotonic() - started) * 1000)
        return {
            "raw_text": (
                (exc.stdout or "")
                if isinstance(exc.stdout, str)
                else (exc.stdout.decode("utf-8", errors="replace") if exc.stdout else "")
            ),
            "stderr": (
                (exc.stderr or "")
                if isinstance(exc.stderr, str)
                else (exc.stderr.decode("utf-8", errors="replace") if exc.stderr else "")
            ),
            "latency_ms": latency_ms,
            "exit_code": -1,
            "timed_out": True,
        }
    except FileNotFoundError as exc:
        latency_ms = int((time.monotonic() - started) * 1000)
        return {
            "raw_text": "",
            "stderr": f"claude binary not found: {exc!r}",
            "latency_ms": latency_ms,
            "exit_code": 127,
            "timed_out": False,
        }


# ---------------------------------------------------------------------------
# Response parsing (mirrors sonnet_resolver.py brace-balance scanner)
# ---------------------------------------------------------------------------


def parse_opus_response(raw_text: str) -> Dict[str, Any]:
    """Extract the JSON object from Opus's stdout.

    Robust to:
      - Leading/trailing whitespace
      - Markdown code-fence wrappers (``` or ```json)
      - Prose preamble before the JSON object
      - Trailing newlines

    Returns dict with parse_ok=True on success, parse_ok=False on failure.
    """
    text = (raw_text or "").strip()
    if not text:
        return {"parse_ok": False, "error": "empty response"}

    # Strip optional ```json fence
    if text.startswith("```"):
        lines = text.split("\n")
        lines = lines[1:]
        while lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    # Locate first { and matching } via brace-balance scan
    start = text.find("{")
    if start < 0:
        return {"parse_ok": False, "error": "no opening brace"}
    depth = 0
    end = -1
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if esc:
            esc = False
            continue
        if ch == "\\":
            esc = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i
                break
    if end < 0:
        return {"parse_ok": False, "error": "unbalanced braces"}

    blob = text[start: end + 1]
    try:
        obj = json.loads(blob)
    except json.JSONDecodeError as exc:
        return {"parse_ok": False, "error": f"json decode: {exc!r}"}

    if not isinstance(obj, dict):
        return {"parse_ok": False, "error": "not a json object"}

    if "digest_markdown" not in obj:
        return {"parse_ok": False, "error": "missing digest_markdown key"}
    if "per_row_decisions" not in obj:
        return {"parse_ok": False, "error": "missing per_row_decisions key"}

    return {"parse_ok": True, "data": obj}


# ---------------------------------------------------------------------------
# Telegram alerting
# ---------------------------------------------------------------------------


def _send_telegram_text(message: str, repo_root: Path) -> None:
    """Send a text alert via send_telegram.sh (non-digest alerting only)."""
    try:
        subprocess.run(
            [str(repo_root / "send_telegram.sh"), message],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except Exception:  # noqa: BLE001
        pass


def _send_telegram_file(
    file_path: Path,
    repo_root: Path,
    skip_send: bool = False,
) -> int:
    """Send digest via send_telegram.sh --file mode (Round 12 contract).

    Returns the exit code. Non-zero exit is logged as a warning but does
    NOT fail the run — run.sh handles md5 verification post-hoc.
    """
    if skip_send:
        return 0
    try:
        result = subprocess.run(
            [str(repo_root / "send_telegram.sh"), "--file", str(file_path)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        return int(result.returncode)
    except Exception:  # noqa: BLE001
        return 1


# ---------------------------------------------------------------------------
# Output writers
# ---------------------------------------------------------------------------


def _write_digest(
    digest_markdown: str,
    run_id: str,
    output_dir: Path,
) -> Tuple[Path, str]:
    """Write digest to disk and return (path, md5_hex).

    Round 12: write first, md5 AFTER.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    digest_path = output_dir / f"digest-{run_id}.md"
    digest_path.write_text(digest_markdown, encoding="utf-8")
    # md5 computed from the bytes on disk (Round 12 contract)
    md5_hex = hashlib.md5(digest_path.read_bytes()).hexdigest()
    return digest_path, md5_hex


def _write_opus_jsonl(
    per_row_decisions: List[Dict[str, Any]],
    run_id: str,
    logs_dir: Path,
) -> None:
    """Append per-row decisions to logs/opus-<run_id>.jsonl."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / f"opus-{run_id}.jsonl"
    with open(log_path, "a", encoding="utf-8") as fh:
        for decision in per_row_decisions:
            fh.write(json.dumps(decision, ensure_ascii=False) + "\n")


def _append_run_event(
    event: Dict[str, Any],
    run_id: str,
    logs_dir: Path,
) -> None:
    """Append a summary event to logs/run-<run_id>.jsonl."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / f"run-{run_id}.jsonl"
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")


def _write_opus_warnings(
    warnings: List[str],
    log_entries: List[Dict[str, Any]],
    run_id: str,
    logs_dir: Path,
) -> None:
    """Append warning/skip events to logs/opus-<run_id>.jsonl."""
    if not (warnings or log_entries):
        return
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / f"opus-{run_id}.jsonl"
    with open(log_path, "a", encoding="utf-8") as fh:
        for entry in log_entries:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        for w in warnings:
            fh.write(json.dumps({"event": "warning", "msg": w, "ts": _now_iso()}, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# Empty-bucket case
# ---------------------------------------------------------------------------


def _build_empty_digest(run_id: str) -> str:
    """Build a minimal '0 new jobs' digest string."""
    today = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
    return (
        f"# LinkedIn Digest — {today} ET\n\n"
        "0 new jobs\n\n"
        "---\n\n"
        "### Notes\n"
        "Empty input bucket — no rows reached Opus synthesis.\n"
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now(tz=timezone.utc).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------------------
# Main synthesizer
# ---------------------------------------------------------------------------


def run_synthesizer(
    pipeline_path: Path,
    sonnet_path: Path,
    jds_path: Path,
    run_id: str,
    output_dir: Path,
    logs_dir: Path,
    *,
    dry_run: bool = False,
    mock_response_path: Optional[Path] = None,
    skip_telegram: bool = False,
    repo_root: Path = REPO_ROOT,
) -> int:
    """Execute the full Opus synthesis pipeline.

    Returns exit code (0 = success, 1 = failure).
    """
    log_warnings: List[str] = []
    opus_log_entries: List[Dict[str, Any]] = []

    # --- Load inputs ---
    with open(pipeline_path, "r", encoding="utf-8") as fh:
        pipeline_payload = json.load(fh)
    with open(sonnet_path, "r", encoding="utf-8") as fh:
        sonnet_payload = json.load(fh)
    jds_map: Dict[str, str] = {}
    if jds_path.exists():
        with open(jds_path, "r", encoding="utf-8") as fh:
            jds_map = json.load(fh)
    else:
        log_warnings.append(f"jds file not found: {jds_path}")

    # --- Assemble input bucket ---
    rows = _assemble_input_rows(
        pipeline_payload, sonnet_payload, jds_map, opus_log_entries
    )
    rows_in = len(rows)

    # --- Write pre-run warnings/skips to jsonl ---
    _write_opus_warnings(log_warnings, opus_log_entries, run_id, logs_dir)

    # --- Empty bucket case ---
    if rows_in == 0:
        digest_md = _build_empty_digest(run_id)
        digest_path, md5_hex = _write_digest(digest_md, run_id, output_dir)
        telegram_rc = _send_telegram_file(digest_path, repo_root, skip_send=skip_telegram)
        if telegram_rc != 0:
            _append_run_event(
                {"event": "warning", "msg": f"send_telegram.sh exited {telegram_rc}", "ts": _now_iso()},
                run_id, logs_dir,
            )
        _append_run_event(
            {
                "event": "opus_synthesis_complete",
                "run_id": run_id,
                "rows_in": 0,
                "rows_surfaced": 0,
                "digest_archive_md5": md5_hex,
                "concerns_flagged": [],
                "vc_reverify_decisions": {},
                "opus_latency_ms": 0,
                "opus_prompt_tokens": 0,
                "opus_response_tokens": 0,
                "ts": _now_iso(),
            },
            run_id, logs_dir,
        )
        return 0

    # --- Build prompt ---
    prompt, missing_playbook = build_opus_prompt(rows, run_id, repo_root, log_warnings)
    if missing_playbook:
        _write_opus_warnings(
            [f"missing_playbook_files: {missing_playbook}"], [], run_id, logs_dir
        )

    # --- Invoke Opus ---
    invocation = invoke_opus(
        prompt,
        timeout=OPUS_TIMEOUT_S,
        dry_run=dry_run,
        mock_response_path=mock_response_path,
    )
    latency_ms = invocation["latency_ms"]
    prompt_tokens = _estimate_tokens(prompt)
    response_tokens = _estimate_tokens(invocation["raw_text"])

    # --- Handle invocation failures ---
    if invocation["timed_out"]:
        _append_run_event(
            {
                "event": "opus_timeout",
                "run_id": run_id,
                "timeout_fired": True,
                "opus_latency_ms": latency_ms,
                "ts": _now_iso(),
            },
            run_id, logs_dir,
        )
        _send_telegram_text(
            f"Opus synthesis FAILED — timeout, run_id={run_id}",
            repo_root,
        )
        return 1

    if invocation["exit_code"] not in (0, None):
        stderr_tail = (invocation.get("stderr") or "")[-1000:]
        _append_run_event(
            {
                "event": "opus_error",
                "run_id": run_id,
                "exit_code": invocation["exit_code"],
                "error_msg": stderr_tail,
                "ts": _now_iso(),
            },
            run_id, logs_dir,
        )
        _send_telegram_text(
            f"Opus synthesis FAILED — exit {invocation['exit_code']}, run_id={run_id}",
            repo_root,
        )
        return 1

    # --- Parse response ---
    parsed = parse_opus_response(invocation["raw_text"])
    if not parsed.get("parse_ok"):
        raw_truncated = (invocation["raw_text"] or "")[:4000]
        _append_run_event(
            {
                "event": "opus_parse_failure",
                "run_id": run_id,
                "parse_error": parsed.get("error", ""),
                "raw_response_truncated": raw_truncated,
                "ts": _now_iso(),
            },
            run_id, logs_dir,
        )
        _send_telegram_text(
            f"Opus synthesis FAILED — JSON parse error, run_id={run_id}",
            repo_root,
        )
        return 1

    opus_data = parsed["data"]
    digest_markdown = opus_data.get("digest_markdown", "")
    per_row_decisions = opus_data.get("per_row_decisions", [])

    # --- Write digest (Round 12: write first, md5 after) ---
    digest_path, md5_hex = _write_digest(digest_markdown, run_id, output_dir)

    # --- Send via --file mode (Round 12 contract) ---
    telegram_rc = _send_telegram_file(digest_path, repo_root, skip_send=skip_telegram)
    if telegram_rc != 0:
        _append_run_event(
            {"event": "warning", "msg": f"send_telegram.sh --file exited {telegram_rc}", "ts": _now_iso()},
            run_id, logs_dir,
        )

    # --- Write per-row decisions to opus jsonl ---
    _write_opus_jsonl(per_row_decisions, run_id, logs_dir)

    # --- Compute summary fields ---
    rows_surfaced = sum(
        1 for d in per_row_decisions if d.get("opus_decision") == "surface"
    )
    all_concerns: List[str] = []
    for d in per_row_decisions:
        if d.get("opus_decision") == "surface":
            for c in d.get("opus_concerns", []):
                if c and c not in all_concerns:
                    all_concerns.append(c)
    vc_decisions: Dict[str, str] = {}
    for row in rows:
        if row.get("fallback_applied") == "geo_affiliation_low_confidence_demoted":
            company = row.get("company", row.get("job_id", "?"))
            job_id = row.get("job_id", "")
            decision_record = next(
                (d for d in per_row_decisions if d.get("job_id") == job_id), None
            )
            if decision_record:
                vc_decisions[company] = decision_record.get("opus_decision", "unknown")

    # --- Append summary event to run-<run_id>.jsonl ---
    _append_run_event(
        {
            "event": "opus_synthesis_complete",
            "run_id": run_id,
            "rows_in": rows_in,
            "rows_surfaced": rows_surfaced,
            "digest_archive_md5": md5_hex,
            "concerns_flagged": all_concerns,
            "vc_reverify_decisions": vc_decisions,
            "opus_latency_ms": latency_ms,
            "opus_prompt_tokens": prompt_tokens,
            "opus_response_tokens": response_tokens,
            "ts": _now_iso(),
        },
        run_id, logs_dir,
    )

    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(
        description="Opus synthesis layer for linkedin-digest (Phase 4)"
    )
    p.add_argument("--pipeline-json", type=Path, required=True,
                   help="Path to outputs/pipeline-<run_id>.json")
    p.add_argument("--sonnet-json", type=Path, required=True,
                   help="Path to outputs/sonnet-<run_id>.json")
    p.add_argument("--jds-json", type=Path, required=True,
                   help="Path to outputs/pipeline-<run_id>-jds.json")
    p.add_argument("--run-id", type=str, default=None,
                   help="Run identifier (default: derived from pipeline payload or current UTC timestamp)")
    p.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR,
                   help=f"Directory for digest .md file (default: {DEFAULT_OUTPUT_DIR})")
    p.add_argument("--logs-dir", type=Path, default=DEFAULT_LOGS_DIR,
                   help=f"Directory for telemetry jsonl files (default: {DEFAULT_LOGS_DIR})")
    p.add_argument("--dry-run", action="store_true",
                   help="Skip real claude -p call; use --mock-response instead")
    p.add_argument("--mock-response", type=Path, default=None,
                   help="Path to JSON file with fake Opus response (used with --dry-run)")
    p.add_argument("--skip-telegram", action="store_true",
                   help="Skip Telegram send (used in tests to avoid network calls)")
    args = p.parse_args(argv)

    # Derive run_id
    if args.run_id:
        run_id = args.run_id
    else:
        # Try to read from pipeline JSON
        try:
            with open(args.pipeline_json, "r", encoding="utf-8") as fh:
                payload = json.load(fh)
            run_id = payload.get("run_id") or datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
        except Exception:  # noqa: BLE001
            run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")

    return run_synthesizer(
        pipeline_path=args.pipeline_json,
        sonnet_path=args.sonnet_json,
        jds_path=args.jds_json,
        run_id=run_id,
        output_dir=args.output_dir,
        logs_dir=args.logs_dir,
        dry_run=args.dry_run,
        mock_response_path=args.mock_response,
        skip_telegram=args.skip_telegram,
        repo_root=REPO_ROOT,
    )


if __name__ == "__main__":
    raise SystemExit(main())
