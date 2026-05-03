#!/bin/bash
set -euo pipefail

# Always run from this script's directory so relative paths work
cd "$(dirname "$0")"

# Source env vars (Telegram creds, GMAIL_LABEL, ATS_WATCHER_ENABLED, etc.)
set -a
source .env
set +a

TS=$(date +%Y%m%d-%H%M)
LOG_DIR="logs"
mkdir -p "$LOG_DIR" output state outputs

# ---------------------------------------------------------------------------
# CLI flag parsing
# Preserved: --skip-ats (Round 8)
# New: --from-stage <pipeline|sonnet|opus>  start at a non-default stage with
#      pre-staged inputs (useful for fixture testing and Phase 6 validation)
#      --skip-telegram  skip Telegram send (test mode only)
#      --fixture-dir <path>  override outputs/ for pre-staged input files
# ---------------------------------------------------------------------------
SKIP_ATS=false
FROM_STAGE="pipeline"   # default: run full 3-layer chain
SKIP_TELEGRAM=false
FIXTURE_DIR=""
OVERRIDE_RUN_ID=""
DRY_RUN_OPUS=false
MOCK_RESPONSE=""
PARALLEL_TEST=false

while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-ats)        SKIP_ATS=true ; shift ;;
    --from-stage)      FROM_STAGE="$2" ; shift 2 ;;
    --skip-telegram)   SKIP_TELEGRAM=true ; shift ;;
    --fixture-dir)     FIXTURE_DIR="$2" ; shift 2 ;;
    --run-id)          OVERRIDE_RUN_ID="$2" ; shift 2 ;;
    --dry-run)         DRY_RUN_OPUS=true ; shift ;;
    --mock-response)   MOCK_RESPONSE="$2" ; shift 2 ;;
    --parallel-test)   PARALLEL_TEST=true; SKIP_TELEGRAM=true ; shift ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

case "$FROM_STAGE" in
  pipeline|sonnet|opus) ;;
  *) echo "Invalid --from-stage value: $FROM_STAGE (must be pipeline, sonnet, or opus)" >&2; exit 2 ;;
esac

# Run-level identifiers (--run-id override for test/fixture use only)
# --parallel-test prefixes the RUN_ID so all output files land under PARALLEL-TEST-*
# and can never collide with or overwrite production digest-<TS>.md files.
if [ "$PARALLEL_TEST" = "true" ]; then
  RUN_ID="PARALLEL-TEST-${OVERRIDE_RUN_ID:-$TS}"
else
  RUN_ID="${OVERRIDE_RUN_ID:-$TS}"
fi
RUN_LOG="$LOG_DIR/cron-$RUN_ID.log"
TIMING_LOG="$LOG_DIR/timing-$RUN_ID.log"

# The outputs directory for this run. --fixture-dir overrides the default.
OUTPUTS_DIR="${FIXTURE_DIR:-outputs}"

# ---------------------------------------------------------------------------
# ATS watcher gating (Round 8 semantics preserved verbatim)
# ---------------------------------------------------------------------------
if [ "${ATS_WATCHER_ENABLED:-true}" = "true" ] && [ "$SKIP_ATS" = "false" ]; then
  ATS_RUN_MODE=true
else
  ATS_RUN_MODE=false
fi

# ---------------------------------------------------------------------------
# Sentinel for silent-failure detection (same as legacy run.sh)
# ---------------------------------------------------------------------------
SENTINEL=$(mktemp)
trap 'rm -f "$SENTINEL"' EXIT

echo "$(date '+%Y-%m-%dT%H:%M:%S%z') RUN_START run_id=$RUN_ID from_stage=$FROM_STAGE skip_ats=$SKIP_ATS skip_telegram=$SKIP_TELEGRAM" >> "$TIMING_LOG"
SECONDS=0

# ---------------------------------------------------------------------------
# Round 15 macro-level timeout wrapper.
# Wraps the full python3 chain in a 30-min hard timeout using the perl-alarm
# pattern (macOS lacks GNU coreutils `timeout`). On non-zero exit the wrapper
# returns the child's exit code (or 124 for the alarm). On failure, send a
# Telegram ping and exit 1.
# ---------------------------------------------------------------------------

run_pipeline_chain_with_timeout() {
  perl -e '
    use strict; use warnings;
    my $pid = fork();
    die "fork: $!" unless defined $pid;
    if ($pid == 0) { exec @ARGV; die "exec: $!"; }
    $SIG{ALRM} = sub { kill "TERM", $pid; sleep 5; kill "KILL", $pid; exit 124; };
    alarm 1800;
    waitpid($pid, 0);
    exit($? >> 8);
  ' bash -c "$1"
}

# ---------------------------------------------------------------------------
# Helper: send Telegram failure ping (best-effort, never fatal)
# ---------------------------------------------------------------------------
telegram_fail() {
  local msg="$1"
  ./send_telegram.sh "$msg" || true
}

# ---------------------------------------------------------------------------
# Step 1 — pipeline.py
# Reads inbound jobs from stdin (fetch_emails + parse_linkedin feed it), runs
# Tier 1/2/3 deterministic filters and scoring, writes:
#   outputs/pipeline-$RUN_ID.json
#   outputs/pipeline-$RUN_ID-jds.json
# ---------------------------------------------------------------------------
PIPELINE_JSON="$OUTPUTS_DIR/pipeline-$RUN_ID.json"
JDS_JSON="$OUTPUTS_DIR/pipeline-$RUN_ID-jds.json"
SONNET_JSON="$OUTPUTS_DIR/sonnet-$RUN_ID.json"

run_step1() {
  # ATS watcher: run if enabled and not skipped (gated same as legacy)
  # --parallel-test passes --dry-run so state/seen_jobs_ats.json is never written.
  if [ "$ATS_RUN_MODE" = "true" ]; then
    if [ "$PARALLEL_TEST" = "true" ]; then
      python3 -m scripts.ats_watcher --dry-run >> "$RUN_LOG" 2>&1 || true
    else
      python3 -m scripts.ats_watcher >> "$RUN_LOG" 2>&1 || true
    fi
  fi

  # Fetch + parse emails, pipe into pipeline
  # --no-dedup is injected only under --parallel-test so the 17 restored emails
  # are not silently filtered by seen_jobs.json from this morning's production run.
  # In production (PARALLEL_TEST=false) this branch is never reached.
  local pipeline_extra=""
  local fetch_extra=""
  if [ "$PARALLEL_TEST" = "true" ]; then
    pipeline_extra="--no-dedup"
    # --include-read bypasses is:unread so the already-read emails are re-fetched.
    # Only safe under --parallel-test; production never sets this flag.
    fetch_extra="--include-read"
  fi

  # shellcheck disable=SC2086
  python3 -m scripts.fetch_emails \
      --label "$GMAIL_LABEL" \
      --hours "$LOOKBACK_HOURS" \
      $fetch_extra \
    | python3 -m scripts.parse_linkedin \
    | python3 -m scripts.pipeline \
        --run-id "$RUN_ID" \
        --output-dir "$OUTPUTS_DIR" \
        $pipeline_extra \
        >> "$RUN_LOG" 2>&1

  local rc=$?
  if [ $rc -ne 0 ]; then
    echo "$(date '+%Y-%m-%dT%H:%M:%S%z') STEP1 FAILED exit=$rc" >> "$TIMING_LOG"
    telegram_fail "<b>linkedin-digest FAILED</b>
Step: pipeline.py
Run ID: $RUN_ID
Exit: $rc
Log: $RUN_LOG"
    return 1
  fi
  echo "$(date '+%Y-%m-%dT%H:%M:%S%z') STEP1 OK" >> "$TIMING_LOG"
  return 0
}

# ---------------------------------------------------------------------------
# Step 2 — sonnet_resolver.py
# Reads ambiguous bucket from pipeline JSON, resolves each row via Sonnet,
# writes outputs/sonnet-$RUN_ID.json and logs/sonnet-$RUN_ID.jsonl.
# ---------------------------------------------------------------------------
run_step2() {
  python3 -m scripts.sonnet_resolver \
    --pipeline-json "$PIPELINE_JSON" \
    --jds-json "$JDS_JSON" \
    --run-id "$RUN_ID" \
    --output "$SONNET_JSON" \
    --logs-dir "$LOG_DIR" \
    >> "$RUN_LOG" 2>&1

  local rc=$?
  if [ $rc -ne 0 ]; then
    echo "$(date '+%Y-%m-%dT%H:%M:%S%z') STEP2 FAILED exit=$rc" >> "$TIMING_LOG"
    telegram_fail "<b>linkedin-digest FAILED</b>
Step: sonnet_resolver.py
Run ID: $RUN_ID
Exit: $rc
Log: $RUN_LOG"
    return 1
  fi
  echo "$(date '+%Y-%m-%dT%H:%M:%S%z') STEP2 OK" >> "$TIMING_LOG"
  return 0
}

# ---------------------------------------------------------------------------
# Step 3 — opus_synthesizer.py
# Reads pipeline + sonnet + jds JSONs, invokes Opus, writes digest and
# sends via --file mode (Round 12 contract). Handles its own Telegram send.
# ---------------------------------------------------------------------------
run_step3() {
  local extra_flags=""
  if [ "$SKIP_TELEGRAM" = "true" ]; then
    extra_flags="$extra_flags --skip-telegram"
  fi
  if [ "$DRY_RUN_OPUS" = "true" ]; then
    extra_flags="$extra_flags --dry-run"
    if [ -n "$MOCK_RESPONSE" ]; then
      extra_flags="$extra_flags --mock-response $MOCK_RESPONSE"
    fi
  fi

  # shellcheck disable=SC2086
  python3 -m scripts.opus_synthesizer \
    --pipeline-json "$PIPELINE_JSON" \
    --sonnet-json "$SONNET_JSON" \
    --jds-json "$JDS_JSON" \
    --run-id "$RUN_ID" \
    --output-dir output \
    --logs-dir "$LOG_DIR" \
    $extra_flags \
    >> "$RUN_LOG" 2>&1

  local rc=$?
  if [ $rc -ne 0 ]; then
    echo "$(date '+%Y-%m-%dT%H:%M:%S%z') STEP3 FAILED exit=$rc" >> "$TIMING_LOG"
    telegram_fail "<b>linkedin-digest FAILED</b>
Step: opus_synthesizer.py
Run ID: $RUN_ID
Exit: $rc
Log: $RUN_LOG"
    return 1
  fi
  echo "$(date '+%Y-%m-%dT%H:%M:%S%z') STEP3 OK" >> "$TIMING_LOG"
  return 0
}

# ---------------------------------------------------------------------------
# Build the shell command to run inside the timeout wrapper based on --from-stage.
# telegram_fail is always included because the step functions call it.
# ---------------------------------------------------------------------------
build_chain_cmd() {
  local func_defs
  case "$FROM_STAGE" in
    pipeline)
      func_defs="$(declare -f telegram_fail run_step1 run_step2 run_step3)"
      echo "${func_defs}; run_step1 && run_step2 && run_step3"
      ;;
    sonnet)
      func_defs="$(declare -f telegram_fail run_step2 run_step3)"
      echo "${func_defs}; run_step2 && run_step3"
      ;;
    opus)
      func_defs="$(declare -f telegram_fail run_step3)"
      echo "${func_defs}; run_step3"
      ;;
  esac
}

# Export variables needed by subshell
export RUN_ID RUN_LOG TIMING_LOG LOG_DIR OUTPUTS_DIR PIPELINE_JSON JDS_JSON SONNET_JSON SKIP_TELEGRAM ATS_RUN_MODE DRY_RUN_OPUS MOCK_RESPONSE PARALLEL_TEST

# Run the chain inside the Round 15 macro-level perl-alarm timeout
CHAIN_CMD="$(build_chain_cmd)"
if run_pipeline_chain_with_timeout "$CHAIN_CMD"; then
  CHAIN_EXIT=0
else
  CHAIN_EXIT=$?
fi

echo "$(date '+%Y-%m-%dT%H:%M:%S%z') CHAIN END exit=$CHAIN_EXIT elapsed=${SECONDS}s" >> "$TIMING_LOG"

if [ "$CHAIN_EXIT" -ne 0 ]; then
  echo "$(date '+%Y-%m-%dT%H:%M:%S%z') PIPELINE CHAIN FAILED exit=$CHAIN_EXIT (124=30-min timeout)" >> "$TIMING_LOG"
  if [ "$CHAIN_EXIT" -eq 124 ]; then
    telegram_fail "<b>linkedin-digest TIMEOUT</b>
Full pipeline chain exceeded 30-minute limit.
Run ID: $RUN_ID
Timing log: $TIMING_LOG"
  fi
  exit 1
fi

# ---------------------------------------------------------------------------
# Silent-failure check: confirm run-*.jsonl was produced
# ---------------------------------------------------------------------------
RUN_JSONL=$(find "$LOG_DIR" -maxdepth 1 -name "run-*.jsonl" -newer "$SENTINEL" -type f -print 2>/dev/null | head -1)
if [ -z "$RUN_JSONL" ]; then
  NOW=$(date '+%Y-%m-%dT%H:%M:%S%z')
  {
    echo ""
    echo "=== SILENT FAILURE DETECTED ==="
    echo "Pipeline chain exited 0 but produced no run log."
    echo "Timestamp: $NOW"
  } >> "$RUN_LOG"
  telegram_fail "<b>linkedin-digest SILENT FAILURE</b>
Chain exited 0 but no run log was produced.
Timestamp: $NOW
Log: $RUN_LOG"
  exit 2
fi

# ---------------------------------------------------------------------------
# Silent-failure check #2: confirm digest was produced
# ---------------------------------------------------------------------------
DIGEST_FILE=$(find output -maxdepth 1 -name "digest-*.md" -newer "$SENTINEL" -type f -print 2>/dev/null | head -1)
if [ -z "$DIGEST_FILE" ]; then
  NOW=$(date '+%Y-%m-%dT%H:%M:%S%z')
  {
    echo ""
    echo "=== SILENT FAILURE DETECTED ==="
    echo "Run log present but no digest produced."
    echo "Run log: $RUN_JSONL"
    echo "Timestamp: $NOW"
  } >> "$RUN_LOG"
  if [ "$SKIP_TELEGRAM" != "true" ]; then
    telegram_fail "<b>linkedin-digest SILENT FAILURE</b>
Run log present but no digest produced.
Run log: $RUN_JSONL
Timestamp: $NOW
Log: $RUN_LOG"
  fi
  exit 2
fi

# ---------------------------------------------------------------------------
# Step 4 — Round 12 external integrity verification
# Finds the latest send-telegram-*.log, parses logged md5, /sbin/md5 -q the
# disk archive, compares, posts INTEGRITY WARNING if mismatch, appends
# external_verification JSONL event.
#
# SKIP_TELEGRAM mode: production runs do not set --skip-telegram; integrity
# verification proceeds unchanged against the real send-log md5.
# ---------------------------------------------------------------------------
SEND_LOG_LATEST=$(find "$LOG_DIR" -maxdepth 1 -name 'send-telegram-*.log' -newer "$SENTINEL" -type f -print 2>/dev/null | xargs -I{} ls -t {} 2>/dev/null | head -1)
EXTERNAL_VERIF=false
EXTERNAL_NOTE=""
if [ -z "$SEND_LOG_LATEST" ]; then
  EXTERNAL_NOTE="no send-telegram log produced this run (DRY_RUN or model bypassed wrapper)"
  if [ "${DRY_RUN:-}" = "1" ] || [ "${DRY_RUN:-}" = "true" ] || [ "${DRY_RUN:-}" = "yes" ]; then
    EXTERNAL_VERIF=true
    EXTERNAL_NOTE="DRY_RUN — send skipped, no verification needed"
  fi
  if [ "$SKIP_TELEGRAM" = "true" ]; then
    EXTERNAL_VERIF=true
    EXTERNAL_NOTE="SKIP_TELEGRAM — send skipped in test mode, no verification needed"
  fi
elif grep -q '^mode=file$' "$SEND_LOG_LATEST"; then
  LOGGED_PATH=$(awk -F= '/^source_path=/{sub(/^source_path=/,""); print; exit}' "$SEND_LOG_LATEST")
  LOGGED_MD5=$(awk -F= '/^md5=/{sub(/^md5=/,""); print; exit}' "$SEND_LOG_LATEST")
  LOGGED_STATUS=$(awk -F= '/^status=/{sub(/^status=/,""); print; exit}' "$SEND_LOG_LATEST")
  if [ -z "$LOGGED_PATH" ] || [ -z "$LOGGED_MD5" ]; then
    EXTERNAL_NOTE="send-telegram log missing required fields"
  elif [ ! -f "$LOGGED_PATH" ]; then
    EXTERNAL_NOTE="logged source path not on disk: $LOGGED_PATH"
  else
    DISK_MD5=$(/sbin/md5 -q "$LOGGED_PATH")
    if [ "$DISK_MD5" = "$LOGGED_MD5" ] && [ "$LOGGED_STATUS" = "delivered" ]; then
      EXTERNAL_VERIF=true
      EXTERNAL_NOTE="verified send_method=--file source=$LOGGED_PATH md5=$LOGGED_MD5 status=$LOGGED_STATUS"
    else
      EXTERNAL_NOTE="md5/status mismatch — disk=$DISK_MD5 logged=$LOGGED_MD5 status=$LOGGED_STATUS"
    fi
  fi
else
  LATEST_MODE=$(awk -F= '/^mode=/{sub(/^mode=/,""); print; exit}' "$SEND_LOG_LATEST")
  EXTERNAL_NOTE="latest send-telegram was mode=$LATEST_MODE (expected mode=file). Round 12 contract bypassed."
fi

# Append the external verification result as a separate JSONL event.
EXTERNAL_TS=$(date -u '+%Y-%m-%dT%H:%M:%SZ')
EV_TS="$EXTERNAL_TS" \
EV_LOG_PATH="$SEND_LOG_LATEST" \
EV_PASS="$EXTERNAL_VERIF" \
EV_NOTE="$EXTERNAL_NOTE" \
python3 -c '
import json, os
event = {
    "event": "external_verification",
    "timestamp": os.environ["EV_TS"],
    "send_telegram_log_path": os.environ["EV_LOG_PATH"],
    "external_verification_passed": os.environ["EV_PASS"] == "true",
    "external_verification_note": os.environ["EV_NOTE"],
}
print(json.dumps(event))
' >> "$RUN_JSONL" 2>/dev/null || true
# Also append to RUN_LOG (the cron-*.log capture) for human inspection.
{
  echo ""
  echo "=== Round 12 external verification ==="
  echo "external_verification_passed=$EXTERNAL_VERIF"
  echo "external_verification_note=$EXTERNAL_NOTE"
  echo "send_telegram_log_path=$SEND_LOG_LATEST"
} >> "$RUN_LOG"

if [ "$EXTERNAL_VERIF" = "false" ]; then
  ./send_telegram.sh "<b>linkedin-digest INTEGRITY WARNING (post-hoc)</b>
External verification failed.
Note: $EXTERNAL_NOTE
Run log: $RUN_LOG
Disk archive: $DIGEST_FILE
Send log: $SEND_LOG_LATEST" || true
fi

# ---------------------------------------------------------------------------
# Step 5 — Run summary
# Reads layers' events from logs/run-$RUN_ID.jsonl, computes elapsed time
# and aggregate counts, appends one new "runsh_summary" event.
# ---------------------------------------------------------------------------
ELAPSED=$SECONDS
DIGEST_MD5=""
if [ -n "$DIGEST_FILE" ]; then
  DIGEST_MD5=$(/sbin/md5 -q "$DIGEST_FILE" 2>/dev/null || true)
fi

RUN_JSONL_PATH="$RUN_JSONL" \
SUMMARY_RUN_ID="$RUN_ID" \
SUMMARY_ELAPSED="$ELAPSED" \
SUMMARY_DIGEST_MD5="$DIGEST_MD5" \
SUMMARY_EXT_PASS="$EXTERNAL_VERIF" \
PIPELINE_JSON="$PIPELINE_JSON" \
python3 -c '
import json, os

run_jsonl_path = os.environ["RUN_JSONL_PATH"]
run_id = os.environ["SUMMARY_RUN_ID"]
elapsed_s = int(os.environ["SUMMARY_ELAPSED"])
digest_md5 = os.environ["SUMMARY_DIGEST_MD5"]
ext_pass = os.environ["SUMMARY_EXT_PASS"] == "true"

# Read all existing events from run-<run_id>.jsonl
events = []
try:
    with open(run_jsonl_path) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
except OSError:
    pass

# Find the pipeline_complete event — pipeline.py writes a summary to stdout
# (not to run jsonl), so we read the pipeline output JSON to get counts.
pipeline_json_path = os.environ.get("PIPELINE_JSON", "")
rows_inbound = rows_t1_dropped = rows_t2_dropped = rows_ambiguous = rows_clearly_fit = 0
if pipeline_json_path:
    try:
        with open(pipeline_json_path) as f:
            p = json.load(f)
        rows_clearly_fit = len(p.get("clearly_fit", []))
        rows_ambiguous = len(p.get("ambiguous", []))
        dropped = p.get("dropped", [])
        rows_inbound = rows_clearly_fit + rows_ambiguous + len(dropped)
        rows_t1_dropped = sum(1 for d in dropped if str(d.get("rule","")).startswith("t1_") or d.get("rule","") in ("excluded_companies","dedup_seen","location_hard_exclude","excluded_title","excluded_companies_t1"))
        rows_t2_dropped = len(dropped) - rows_t1_dropped
    except Exception:
        pass

# Find opus_synthesis_complete event for opus metrics
opus_event = next((e for e in events if e.get("event") == "opus_synthesis_complete"), {})
opus_call_made = bool(opus_event) and opus_event.get("opus_latency_ms", 0) > 0
opus_latency_ms = opus_event.get("opus_latency_ms", 0)
opus_tokens = (opus_event.get("opus_prompt_tokens", 0) or 0) + (opus_event.get("opus_response_tokens", 0) or 0)

# Count sonnet calls and demotions from sonnet telemetry jsonl
sonnet_calls_made = 0
sonnet_demotions = 0
sonnet_jsonl = run_jsonl_path.replace(f"run-{run_id}", f"sonnet-{run_id}")
try:
    with open(sonnet_jsonl) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                if rec.get("job_id"):
                    sonnet_calls_made += 1
                    if rec.get("fallback_applied") == "geo_affiliation_low_confidence_demoted":
                        sonnet_demotions += 1
            except json.JSONDecodeError:
                pass
except OSError:
    pass

from datetime import datetime, timezone
summary = {
    "event": "runsh_summary",
    "run_id": run_id,
    "rows_inbound": rows_inbound,
    "rows_t1_dropped": rows_t1_dropped,
    "rows_t2_dropped": rows_t2_dropped,
    "rows_ambiguous": rows_ambiguous,
    "rows_clearly_fit": rows_clearly_fit,
    "sonnet_calls_made": sonnet_calls_made,
    "sonnet_demotions": sonnet_demotions,
    "opus_call_made": opus_call_made,
    "opus_latency_ms": opus_latency_ms,
    "opus_tokens": opus_tokens,
    "digest_archive_md5": digest_md5,
    "external_verification_passed": ext_pass,
    "elapsed_s": elapsed_s,
    "ts": datetime.now(tz=timezone.utc).replace(microsecond=0).isoformat(),
}
with open(run_jsonl_path, "a") as f:
    f.write(json.dumps(summary) + "\n")
print(json.dumps({"runsh_summary": "written", "elapsed_s": elapsed_s}))
' 2>/dev/null || true

echo "Run complete: run_id=$RUN_ID elapsed=${ELAPSED}s log=$RUN_LOG"
exit 0
