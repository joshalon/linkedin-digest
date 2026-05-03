#!/usr/bin/env python3
"""Dedup helper for state/seen_jobs.json.

Schema: {job_id: iso8601_first_seen_string, ...}

Modes:
    --check <job_id>             Exit 0 if seen, exit 1 if not.
    --add <job_id> [<job_id>…]   Add new IDs, evict >90-day entries, write back.
    --evict-only                 Run 90-day eviction pass and write back.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
STATE_FILE = Path("state/seen_jobs.json")
TMP_FILE = Path("state/seen_jobs.json.tmp")
TZ_NY = ZoneInfo("America/New_York")
EVICTION_DAYS = 90

# ---------------------------------------------------------------------------
# Exit codes
# ---------------------------------------------------------------------------
EXIT_OK = 0
EXIT_NOT_FOUND = 1   # used by --check when job_id not present
EXIT_ERR = 1         # used by other error conditions (same value — context differs)
EXIT_ARG = 2


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _stderr(*args: object) -> None:
    print(*args, file=sys.stderr)


def _load_state() -> dict[str, str]:
    """Read and parse seen_jobs.json. Returns {} if file does not exist.

    Exits with exit code 1 if the file exists but is invalid JSON.
    """
    if not STATE_FILE.exists():
        return {}
    try:
        raw = STATE_FILE.read_text(encoding="utf-8")
        return json.loads(raw)
    except json.JSONDecodeError:
        _stderr("ERROR: state/seen_jobs.json is not valid JSON")
        sys.exit(EXIT_ERR)


def _save_state(data: dict[str, str]) -> None:
    """Write data to seen_jobs.json atomically via a .tmp file."""
    TMP_FILE.parent.mkdir(parents=True, exist_ok=True)
    TMP_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(TMP_FILE, STATE_FILE)


def _now_iso() -> str:
    """Return the current time as an ISO 8601 string in America/New_York."""
    return datetime.now(tz=TZ_NY).isoformat()


def _evict(data: dict[str, str]) -> tuple[dict[str, str], int]:
    """Remove entries whose first_seen timestamp is older than EVICTION_DAYS.

    Returns (cleaned_dict, eviction_count).
    """
    cutoff = datetime.now(tz=timezone.utc) - timedelta(days=EVICTION_DAYS)
    evicted = 0
    kept: dict[str, str] = {}

    for job_id, ts_str in data.items():
        try:
            # Parse the ISO 8601 string; handle both offset-aware and naive.
            dt = datetime.fromisoformat(ts_str)
            if dt.tzinfo is None:
                # Treat naive timestamps as UTC for safe comparison.
                dt = dt.replace(tzinfo=timezone.utc)
            if dt < cutoff:
                evicted += 1
                continue
        except ValueError:
            # If we can't parse the timestamp, keep the entry to avoid data loss.
            pass
        kept[job_id] = ts_str

    return kept, evicted


# ---------------------------------------------------------------------------
# Modes
# ---------------------------------------------------------------------------

def cmd_check(job_id: str) -> None:
    """Exit 0 if job_id exists in seen_jobs.json, else exit 1."""
    data = _load_state()
    if job_id in data:
        sys.exit(EXIT_OK)
    else:
        sys.exit(EXIT_NOT_FOUND)


def cmd_add(job_ids: list[str]) -> None:
    """Add new job_ids (with current timestamp), evict old entries, write back."""
    data = _load_state()
    now = _now_iso()
    added = 0

    for job_id in job_ids:
        if job_id not in data:
            data[job_id] = now
            added += 1

    data, evicted = _evict(data)
    _save_state(data)
    total = len(data)
    print(f"added {added}, evicted {evicted}, total {total}")


def cmd_evict_only() -> None:
    """Run the 90-day eviction pass and write back."""
    data = _load_state()
    data, evicted = _evict(data)
    _save_state(data)
    remaining = len(data)
    print(f"evicted {evicted}, remaining {remaining}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        prog="update_seen.py",
        description="Manage state/seen_jobs.json dedup state file.",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--check",
        metavar="JOB_ID",
        help="Exit 0 if JOB_ID is in seen_jobs.json; exit 1 otherwise.",
    )
    group.add_argument(
        "--add",
        nargs="+",
        metavar="JOB_ID",
        help="Add one or more JOB_IDs; evict >90-day entries; write back.",
    )
    group.add_argument(
        "--evict-only",
        action="store_true",
        help="Run 90-day eviction pass without adding new entries.",
    )

    args = parser.parse_args()

    if args.check is not None:
        cmd_check(args.check)
    elif args.add is not None:
        cmd_add(args.add)
    elif args.evict_only:
        cmd_evict_only()
    else:
        parser.print_help(sys.stderr)
        sys.exit(EXIT_ARG)


if __name__ == "__main__":
    main()
