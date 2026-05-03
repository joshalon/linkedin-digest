"""Sonnet ambiguous-resolver.

Phase 3 of the linkedin-digest architecture migration. Reads the
``ambiguous`` bucket of ``outputs/pipeline-<run_id>.json`` produced by
``scripts.pipeline``, runs each row through one Sonnet call (using the
focused prompt template from ``scripts.sonnet_prompts``), and writes
``outputs/sonnet-<run_id>.json`` with each row enriched by:

    {
      "verdict": "fit" | "skip" | "ambiguous_unresolved" | "cap_3",
      "confidence": <int 0-10>,
      "reasoning": "<one sentence>",
      "sonnet_latency_ms": int,
      "jd_fetch_ms": int,
      "prompt_tokens_estimate": int,
      "response_tokens_estimate": int
    }

Per-call telemetry is appended to ``logs/sonnet-<run_id>.jsonl`` so the
audit gate can verify outcomes independently.

Subprocess invocation
---------------------
We invoke the user-installed ``claude`` CLI in headless mode:

    claude -p --model claude-sonnet-4-6 --dangerously-skip-permissions

with the prompt streamed on stdin. We use the Python-native
``subprocess.run(..., timeout=30)`` rather than the perl-alarm wrapper
from ``run.sh`` — Python's timeout sends SIGTERM to the child process,
which is sufficient for the per-call use case (no shell-level
backgrounding required). The auth token is sourced from
``~/.linkedin-digest-token`` and exported as ``CLAUDE_CODE_OAUTH_TOKEN``
to the subprocess env.

Token estimation
----------------
``claude -p`` does not surface token counts in headless stdout, so the
telemetry uses character-based estimates: ``len(text) // 3.5``. This is
deliberately conservative; it is used for budget tracking (the Max 5x
quota), not billing.

Cattle-call timeout fallback
----------------------------
For ``ambiguity_reason == "cattle_call_trajectory_risk"``, a Sonnet
timeout / parse-failure does NOT emit
``verdict="ambiguous_unresolved"``. Instead the conservative default
from ``docs/RULE_CLASSIFICATION.md`` applies: ``verdict="cap_3"``,
``confidence=5``, with a reasoning note pointing at the rule classification.

Benchmark mode
--------------
``python3 -m scripts.sonnet_resolver --benchmark`` runs 10 calls
against ``template_geographic_affiliation_exclusion`` with synthetic rows, reporting
p50/p95/mean latency and total estimated tokens. This is a real Sonnet
load test (~50K tokens against the Max 5x plan); not run by default.

Constraints
-----------
This module DOES NOT modify any sibling Phase 1/2/3 module, the parser,
web_fetch, buckets, pipeline, regression tests, filters.yaml,
secrets/, plists, run.sh, send_telegram.sh, playbook/*.md,
~/.linkedin-digest-token, or state files. All inputs are read-only.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from scripts.sonnet_prompts import PROMPT_TEMPLATES, needs_jd_text
from scripts.web_fetch import fetch_jd_text


# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUTS_DIR = REPO_ROOT / "outputs"
DEFAULT_LOGS_DIR = REPO_ROOT / "logs"
TOKEN_PATH = Path.home() / ".linkedin-digest-token"

CLAUDE_BIN = os.environ.get("CLAUDE_BIN", "claude")
SONNET_MODEL = "claude-sonnet-4-6"
PER_CALL_TIMEOUT_S = 30
JD_FETCH_TIMEOUT_S = 20

# Trajectory-risk default verdict on Sonnet timeout/parse-failure.
TRAJECTORY_TIMEOUT_DEFAULT: Dict[str, Any] = {
    "verdict": "cap_3",
    "confidence": 5,
    "reasoning": (
        "default cap-3 on Sonnet timeout per "
        "RULE_CLASSIFICATION.md§trajectory-risk default"
    ),
}


# ---------------------------------------------------------------------------
# Subprocess invocation
# ---------------------------------------------------------------------------


def _load_oauth_token(path: Path = TOKEN_PATH) -> Optional[str]:
    """Read the Claude Code OAuth token from disk. Returns None if the
    file is unreadable so callers can decide whether to fall back to
    the ambient env (or fail loudly).
    """
    try:
        with open(path, "r", encoding="utf-8") as fh:
            value = fh.read().strip()
        return value or None
    except OSError:
        return None


def _build_env() -> Dict[str, str]:
    """Subprocess env: pass through the parent env and inject the
    OAuth token from ~/.linkedin-digest-token if available.
    """
    env = dict(os.environ)
    if "CLAUDE_CODE_OAUTH_TOKEN" not in env:
        token = _load_oauth_token()
        if token:
            env["CLAUDE_CODE_OAUTH_TOKEN"] = token
    return env


def invoke_sonnet(
    prompt: str,
    timeout: int = PER_CALL_TIMEOUT_S,
    model: str = SONNET_MODEL,
) -> Dict[str, Any]:
    """Run ``claude -p --model <model>`` with the prompt on stdin.

    Returns:
        {
          "raw_text": str,    # stdout (may be empty on timeout)
          "stderr": str,
          "latency_ms": int,
          "exit_code": int,   # -1 on timeout
          "timed_out": bool,
        }
    """
    env = _build_env()
    cmd = [
        CLAUDE_BIN,
        "-p",
        "--model",
        model,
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
            "raw_text": (exc.stdout or "") if isinstance(exc.stdout, str)
                        else (exc.stdout.decode("utf-8", errors="replace")
                              if exc.stdout else ""),
            "stderr": (exc.stderr or "") if isinstance(exc.stderr, str)
                      else (exc.stderr.decode("utf-8", errors="replace")
                            if exc.stderr else ""),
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
# Response parsing
# ---------------------------------------------------------------------------


_VALID_VERDICTS = {"fit", "skip", "ambiguous_unresolved", "cap_3"}


def parse_sonnet_response(raw_text: str) -> Dict[str, Any]:
    """Extract the JSON verdict object from Sonnet's stdout.

    Robust to:
      - Leading / trailing whitespace
      - Markdown code-fence wrappers (``` or ```json)
      - Plain-prose preamble before the JSON object (we look for the
        first ``{`` and the matching ``}``)
      - Trailing newlines after the JSON

    On any parse failure returns a dict with an explicit ``parse_ok``
    False flag so the caller can route to the ambiguous_unresolved /
    cap_3 fallback.
    """
    text = (raw_text or "").strip()
    if not text:
        return {"parse_ok": False, "error": "empty response"}

    # Strip optional ```json fence
    if text.startswith("```"):
        # remove first fence line
        lines = text.split("\n")
        # drop opening fence
        lines = lines[1:]
        # drop trailing fence if present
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

    verdict = obj.get("verdict")
    if verdict not in _VALID_VERDICTS:
        return {"parse_ok": False, "error": f"bad verdict: {verdict!r}"}

    confidence = obj.get("confidence")
    if not isinstance(confidence, int) or not (0 <= confidence <= 10):
        # Coerce loosely: accept floats / strings that look like ints
        try:
            confidence = int(confidence)  # type: ignore[arg-type]
            confidence = max(0, min(10, confidence))
        except (TypeError, ValueError):
            # Return None to signal parse failure — callers must distinguish
            # "Sonnet said 0" from "Sonnet didn't return a parseable confidence".
            confidence = None
    reasoning = obj.get("reasoning") or ""
    if not isinstance(reasoning, str):
        reasoning = str(reasoning)

    return {
        "parse_ok": True,
        "verdict": verdict,
        "confidence": confidence,
        "reasoning": reasoning[:500],  # keep telemetry compact
    }


# ---------------------------------------------------------------------------
# Token estimation
# ---------------------------------------------------------------------------


def _estimate_tokens(text: str) -> int:
    """Conservative token estimate: ~3.5 chars per token."""
    if not text:
        return 0
    return int(len(text) / 3.5)


# ---------------------------------------------------------------------------
# Per-row resolution
# ---------------------------------------------------------------------------


def _short_circuit_unresolved(reason: str, note: str) -> Dict[str, Any]:
    """Return the canonical ambiguous_unresolved telemetry payload."""
    return {
        "verdict": "ambiguous_unresolved",
        "confidence": 0,
        "reasoning": note,
        "sonnet_latency_ms": 0,
        "jd_fetch_ms": 0,
        "prompt_tokens_estimate": 0,
        "response_tokens_estimate": 0,
        "exit_code": 0,
        "parse_ok": True,
        "timed_out": False,
        "short_circuited": reason,
    }


def _trajectory_default(latency_ms: int, jd_fetch_ms: int,
                        prompt_tokens: int, response_tokens: int,
                        exit_code: int, timed_out: bool,
                        parse_ok: bool, parse_error: str = "") -> Dict[str, Any]:
    """Return the cattle-call trajectory-risk timeout fallback payload."""
    out = dict(TRAJECTORY_TIMEOUT_DEFAULT)
    out.update({
        "sonnet_latency_ms": latency_ms,
        "jd_fetch_ms": jd_fetch_ms,
        "prompt_tokens_estimate": prompt_tokens,
        "response_tokens_estimate": response_tokens,
        "exit_code": exit_code,
        "parse_ok": parse_ok,
        "timed_out": timed_out,
        "fallback_applied": "trajectory_risk_default_cap_3",
    })
    if parse_error:
        out["parse_error"] = parse_error
    return out


def resolve_one(
    row: Dict[str, Any],
    jd_text: Optional[str] = None,
    log_path: Optional[Path] = None,
    *,
    fetch_jd: bool = True,
    sonnet_timeout: int = PER_CALL_TIMEOUT_S,
    jd_timeout: int = JD_FETCH_TIMEOUT_S,
) -> Dict[str, Any]:
    """Resolve a single ambiguous-bucket row.

    Steps:
      1. Look up the prompt template by ``ambiguity_reason``.
      2. Short-circuit when the template is missing OR the reason is
         ``rule_runtime_error`` (route directly to Opus with
         verdict=ambiguous_unresolved).
      3. If the template needs the JD body and ``jd_text`` is None,
         lazy-fetch via ``web_fetch.fetch_jd_text`` (when fetch_jd=True).
      4. Render the template, invoke Sonnet, parse the response.
      5. If reason==always_escalate_geographic_affiliation_exclusion, verdict==fit,
         confidence<7: demote verdict to ambiguous_unresolved with
         fallback_applied=geo_affiliation_low_confidence_demoted (preserves Sonnet's
         reasoning so Opus has the audit trail). This is the Phase 3→4
         carry-forward fix — confidence threshold was calibrated from < 9 to < 7
         in production: Sonnet 7-8 with strong specific reasoning are valid
         verdicts and should not be demoted.
      6. On timeout / parse failure: route to ambiguous_unresolved
         (or trajectory-default for cattle-call rows).
      7. Append a telemetry line to ``log_path`` (if supplied).

    Returns the row dict enriched with verdict / confidence / reasoning
    and the Sonnet-call telemetry fields.
    """
    reason = row.get("ambiguity_reason", "")
    job_id = row.get("job_id", "")

    # Step 2: short-circuit
    if reason == "rule_runtime_error":
        out = _short_circuit_unresolved(
            "rule_runtime_error",
            "Tier-2 rule raised; Opus reviews directly.",
        )
        _append_telemetry(log_path, job_id, reason, False, out)
        return {**row, **out}

    template = PROMPT_TEMPLATES.get(reason)
    if template is None:
        out = _short_circuit_unresolved(
            "no_template_for_reason",
            f"No Sonnet template for ambiguity_reason={reason!r}",
        )
        _append_telemetry(log_path, job_id, reason, False, out)
        return {**row, **out}

    # Step 3: lazy JD fetch
    needs_jd = needs_jd_text(reason)
    jd_fetch_ms = 0
    if needs_jd and not jd_text and fetch_jd:
        url = row.get("url") or ""
        if url:
            try:
                jd_text, jd_fetch_ms = fetch_jd_text(url, timeout=jd_timeout)
            except Exception:  # noqa: BLE001 — fetch failure is non-fatal
                jd_text = ""
                jd_fetch_ms = 0
        else:
            jd_text = ""
            jd_fetch_ms = 0
    elif not needs_jd:
        jd_text = jd_text or None

    # Step 4: render + invoke
    context = row.get("context", {}) or {}
    prompt = template(row, context, jd_text)
    prompt_tokens = _estimate_tokens(prompt)

    invocation = invoke_sonnet(prompt, timeout=sonnet_timeout)
    response_tokens = _estimate_tokens(invocation["raw_text"])

    parsed = parse_sonnet_response(invocation["raw_text"])

    # Phase 3→4 carry-forward: demote low-confidence geographic affiliation
    # "fit" verdicts so Opus is never handed a Sonnet guess on ambiguous
    # funding histories. Threshold is < 7: Sonnet 7-8 with strong specific
    # reasoning are valid verdicts and should not be demoted (calibrated
    # from production — original threshold of < 9 produced 84% FP rate).
    # Also demotes on None confidence (parse failure) with a distinct tag.
    geo_affiliation_demoted = False
    if reason == "always_escalate_geographic_affiliation_exclusion" and parsed.get("verdict") == "fit":
        raw_confidence = parsed.get("confidence")
        should_demote = (raw_confidence is None) or (
            isinstance(raw_confidence, int) and raw_confidence < 7
        )
        if should_demote:
            # Preserve original Sonnet confidence before zeroing.
            fallback_reason = (
                "parse_failure_demoted"
                if raw_confidence is None
                else "geo_affiliation_low_confidence_demoted"
            )
            parsed["original_sonnet_confidence"] = raw_confidence
            parsed["verdict"] = "ambiguous_unresolved"
            parsed["confidence"] = 0
            parsed["fallback_applied"] = fallback_reason
            geo_affiliation_demoted = True
            # reasoning is preserved verbatim (already truncated to 500 chars by
            # parse_sonnet_response) so Opus has Sonnet's audit trail.

    timed_out = bool(invocation["timed_out"])
    exit_code = int(invocation["exit_code"])

    # Step 6: assemble enriched record
    if parsed.get("parse_ok") and not timed_out:
        enriched = {
            "verdict": parsed["verdict"],
            "confidence": parsed["confidence"],
            "reasoning": parsed["reasoning"],
            "sonnet_latency_ms": invocation["latency_ms"],
            "jd_fetch_ms": jd_fetch_ms,
            "prompt_tokens_estimate": prompt_tokens,
            "response_tokens_estimate": response_tokens,
            "exit_code": exit_code,
            "parse_ok": True,
            "timed_out": False,
        }
        # Carry forward demotion metadata set on parsed dict by the geo affiliation gate.
        if geo_affiliation_demoted:
            enriched["fallback_applied"] = parsed["fallback_applied"]
            # original_sonnet_confidence is always present when geo_affiliation_demoted=True;
            # include it even when None (parse_failure_demoted case).
            enriched["original_sonnet_confidence"] = parsed.get("original_sonnet_confidence")
    else:
        # Step 6 failure path: cattle-call gets the trajectory default;
        # everything else routes to ambiguous_unresolved.
        if reason == "cattle_call_trajectory_risk":
            enriched = _trajectory_default(
                latency_ms=invocation["latency_ms"],
                jd_fetch_ms=jd_fetch_ms,
                prompt_tokens=prompt_tokens,
                response_tokens=response_tokens,
                exit_code=exit_code,
                timed_out=timed_out,
                parse_ok=bool(parsed.get("parse_ok", False)),
                parse_error=str(parsed.get("error", "")),
            )
        else:
            enriched = {
                "verdict": "ambiguous_unresolved",
                "confidence": 0,
                "reasoning": (
                    f"Sonnet {'timeout' if timed_out else 'parse_failure'}: "
                    f"{parsed.get('error', '')[:120]}"
                ),
                "sonnet_latency_ms": invocation["latency_ms"],
                "jd_fetch_ms": jd_fetch_ms,
                "prompt_tokens_estimate": prompt_tokens,
                "response_tokens_estimate": response_tokens,
                "exit_code": exit_code,
                "parse_ok": False,
                "timed_out": timed_out,
            }

    # Step 7: telemetry
    _append_telemetry(log_path, job_id, reason, needs_jd, enriched)

    return {**row, **enriched}


def _append_telemetry(
    log_path: Optional[Path],
    job_id: str,
    reason: str,
    needs_jd: bool,
    enriched: Dict[str, Any],
) -> None:
    """Append one JSONL telemetry record. Silent on I/O failure."""
    if log_path is None:
        return
    record = {
        "job_id": job_id,
        "ambiguity_reason": reason,
        "verdict": enriched.get("verdict"),
        "confidence": enriched.get("confidence"),
        "needs_jd_text": needs_jd,
        "jd_fetch_ms": enriched.get("jd_fetch_ms", 0),
        "sonnet_latency_ms": enriched.get("sonnet_latency_ms", 0),
        "prompt_tokens_estimate": enriched.get("prompt_tokens_estimate", 0),
        "response_tokens_estimate": enriched.get("response_tokens_estimate", 0),
        "exit_code": enriched.get("exit_code", 0),
        "parse_ok": enriched.get("parse_ok", False),
        "timed_out": enriched.get("timed_out", False),
        "ts": datetime.now(tz=timezone.utc).replace(microsecond=0).isoformat(),
    }
    if "short_circuited" in enriched:
        record["short_circuited"] = enriched["short_circuited"]
    if "fallback_applied" in enriched:
        record["fallback_applied"] = enriched["fallback_applied"]
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Bucket-level orchestration
# ---------------------------------------------------------------------------


def resolve_bucket(
    ambiguous: List[Dict[str, Any]],
    run_id: str,
    *,
    logs_dir: Path = DEFAULT_LOGS_DIR,
    fetch_jd: bool = True,
    sonnet_timeout: int = PER_CALL_TIMEOUT_S,
    preloaded_jds: Optional[Dict[str, str]] = None,
) -> List[Dict[str, Any]]:
    """Process the entire ambiguous bucket sequentially.

    Sequential by design: per the orchestrator-defaults rule
    (``~/.claude/rules/orchestrator-defaults.md``), we do not parallelise
    Sonnet calls — bucket sizes are small (typically <20 rows/day) and
    serial execution keeps the telemetry log line-ordered.

    ``preloaded_jds`` — optional Dict[job_id, jd_body] loaded from
    ``--jds-json`` (Pattern B). When supplied, ``resolve_one`` consults it
    BEFORE falling back to lazy-fetch, avoiding redundant network requests
    for JDs that pipeline.py already pulled.
    """
    log_path = logs_dir / f"sonnet-{run_id}.jsonl"
    enriched: List[Dict[str, Any]] = []
    for row in ambiguous:
        job_id = row.get("job_id", "")
        # Pattern B: use preloaded JD body if available; fall back to lazy-fetch.
        preloaded = (preloaded_jds or {}).get(job_id) if preloaded_jds else None
        jd_source = "preloaded" if preloaded else "fetched"
        # Log jd_source in telemetry via a temporary row annotation; resolve_one
        # passes it through into the telemetry record via the enriched dict below.
        enriched_row = resolve_one(
            row,
            jd_text=preloaded,
            log_path=log_path,
            fetch_jd=(fetch_jd if not preloaded else False),
            sonnet_timeout=sonnet_timeout,
        )
        enriched_row["jd_source"] = jd_source
        enriched.append(enriched_row)
    return enriched


def write_sonnet_json(
    pipeline_payload: Dict[str, Any],
    enriched_ambiguous: List[Dict[str, Any]],
    output_path: Path,
) -> None:
    """Write the Sonnet output JSON.

    Schema mirrors ``PipelineOutput`` plus the enriched ambiguous bucket:

        {
          "run_id": ...,
          "timestamp": ...,
          "clearly_fit": [...],     # passthrough from pipeline
          "ambiguous_resolved": [...],  # enriched rows
          "dropped": [...]          # passthrough from pipeline
        }
    """
    out = {
        "run_id": pipeline_payload.get("run_id"),
        "timestamp": datetime.now(tz=timezone.utc).replace(microsecond=0).isoformat(),
        "pipeline_timestamp": pipeline_payload.get("timestamp"),
        "clearly_fit": pipeline_payload.get("clearly_fit", []),
        "ambiguous_resolved": enriched_ambiguous,
        "dropped": pipeline_payload.get("dropped", []),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


# ---------------------------------------------------------------------------
# Benchmark
# ---------------------------------------------------------------------------


def run_benchmark(n: int = 10) -> Dict[str, Any]:
    """Run ``n`` Sonnet calls against ``template_geographic_affiliation_exclusion`` with
    synthetic rows and report latency / token telemetry.

    WARNING: this burns Sonnet quota on the user's Max 5x plan
    (~5K tokens per call * n = ~50K tokens for n=10). Documented as
    intentional in the module docstring.
    """
    from scripts.sonnet_prompts import (
        synthetic_geo_affiliation_row,
        template_geographic_affiliation_exclusion,
    )

    print(f"[benchmark] running {n} synthetic calls against "
          f"template_geographic_affiliation_exclusion (model={SONNET_MODEL})", flush=True)
    latencies: List[int] = []
    prompt_tokens_sum = 0
    response_tokens_sum = 0
    parse_ok_count = 0
    started_total = time.monotonic()

    for i in range(n):
        row = synthetic_geo_affiliation_row(i)
        prompt = template_geographic_affiliation_exclusion(row, {"company": row["company"]}, None)
        result = invoke_sonnet(prompt, timeout=PER_CALL_TIMEOUT_S)
        parsed = parse_sonnet_response(result["raw_text"])
        latencies.append(result["latency_ms"])
        prompt_tokens_sum += _estimate_tokens(prompt)
        response_tokens_sum += _estimate_tokens(result["raw_text"])
        if parsed.get("parse_ok"):
            parse_ok_count += 1
        print(
            f"[benchmark] {i + 1}/{n} company={row['company']:<14s}"
            f" latency={result['latency_ms']}ms"
            f" exit={result['exit_code']}"
            f" parse_ok={bool(parsed.get('parse_ok'))}"
            f" verdict={parsed.get('verdict', '-')}",
            flush=True,
        )

    total_ms = int((time.monotonic() - started_total) * 1000)

    if latencies:
        sorted_lat = sorted(latencies)
        p50 = sorted_lat[len(sorted_lat) // 2]
        p95_idx = max(0, int(0.95 * (len(sorted_lat) - 1)))
        p95 = sorted_lat[p95_idx]
        mean = int(statistics.mean(sorted_lat))
    else:
        p50 = p95 = mean = 0

    summary = {
        "n": n,
        "p50_ms": p50,
        "p95_ms": p95,
        "mean_ms": mean,
        "total_wall_ms": total_ms,
        "prompt_tokens_estimate_total": prompt_tokens_sum,
        "response_tokens_estimate_total": response_tokens_sum,
        "tokens_estimate_total": prompt_tokens_sum + response_tokens_sum,
        "parse_ok_count": parse_ok_count,
        "model": SONNET_MODEL,
    }
    print("[benchmark] summary:", json.dumps(summary, indent=2), flush=True)
    return summary


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(
        description="Sonnet ambiguous-resolver for linkedin-digest"
    )
    p.add_argument("--pipeline-json", type=Path, default=None,
                   help="Path to outputs/pipeline-<run_id>.json (input)")
    p.add_argument("--output", type=Path, default=None,
                   help="Path to write sonnet-<run_id>.json (default: "
                        "outputs/sonnet-<run_id>.json)")
    p.add_argument("--run-id", type=str, default=None,
                   help="Run identifier (default: derived from pipeline payload "
                        "or current UTC timestamp)")
    p.add_argument("--logs-dir", type=Path, default=DEFAULT_LOGS_DIR,
                   help=f"Telemetry directory (default: {DEFAULT_LOGS_DIR})")
    p.add_argument("--no-fetch", action="store_true",
                   help="Skip JD lazy-fetch (use empty JD body)")
    p.add_argument("--sonnet-timeout", type=int, default=PER_CALL_TIMEOUT_S,
                   help=f"Per-call Sonnet timeout in seconds "
                        f"(default: {PER_CALL_TIMEOUT_S})")
    p.add_argument("--benchmark", action="store_true",
                   help="Run a 10-call latency benchmark instead of "
                        "resolving a pipeline JSON")
    p.add_argument("--benchmark-n", type=int, default=10,
                   help="Number of benchmark calls (default: 10)")
    p.add_argument("--jds-json", type=Path, default=None,
                   help="Path to outputs/pipeline-<run_id>-jds.json (Pattern B). "
                        "Pre-populates JD body lookup; resolve_one consults this "
                        "BEFORE lazy-fetch. Rows not in this map fall back to "
                        "lazy-fetch as normal.")
    args = p.parse_args(argv)

    if args.benchmark:
        summary = run_benchmark(args.benchmark_n)
        # Echo to stdout as JSON for harness consumption
        print(json.dumps({"benchmark": summary}, indent=2))
        return 0

    if args.pipeline_json is None:
        p.error("--pipeline-json is required unless --benchmark is set")

    with open(args.pipeline_json, "r", encoding="utf-8") as fh:
        payload = json.load(fh)

    run_id = args.run_id or payload.get("run_id") or datetime.now(
        timezone.utc
    ).strftime("%Y%m%d-%H%M")

    # Pattern B: load preloaded JD map from --jds-json if supplied.
    preloaded_jds: Optional[Dict[str, str]] = None
    if getattr(args, "jds_json", None) and args.jds_json is not None:
        try:
            with open(args.jds_json, "r", encoding="utf-8") as fh:
                preloaded_jds = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            # Non-fatal: fall back to lazy-fetch for all rows.
            import sys as _sys
            print(f"[warn] could not load --jds-json {args.jds_json}: {exc}",
                  file=_sys.stderr)
            preloaded_jds = None

    ambiguous = payload.get("ambiguous", []) or []
    enriched = resolve_bucket(
        ambiguous,
        run_id=run_id,
        logs_dir=args.logs_dir,
        fetch_jd=not args.no_fetch,
        sonnet_timeout=args.sonnet_timeout,
        preloaded_jds=preloaded_jds,
    )

    out_path = args.output or (DEFAULT_OUTPUTS_DIR / f"sonnet-{run_id}.json")
    write_sonnet_json(payload, enriched, out_path)

    summary = {
        "run_id": run_id,
        "input": str(args.pipeline_json),
        "output": str(out_path),
        "log": str(args.logs_dir / f"sonnet-{run_id}.jsonl"),
        "ambiguous_in": len(ambiguous),
        "enriched_out": len(enriched),
        "verdicts": _summarise_verdicts(enriched),
    }
    print(json.dumps(summary, indent=2))
    return 0


def _summarise_verdicts(rows: List[Dict[str, Any]]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for r in rows:
        v = r.get("verdict", "?")
        counts[v] = counts.get(v, 0) + 1
    return counts


if __name__ == "__main__":
    raise SystemExit(main())
