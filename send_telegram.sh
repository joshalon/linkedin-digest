#!/bin/bash
# Thin wrapper around scripts/send_telegram.py. Two modes:
#
#   ./send_telegram.sh "<payload>"
#       Direct payload mode (backward-compatible). Used by run.sh failure
#       notifications, recovery resends, and any caller that already has
#       the bytes in hand.
#
#   ./send_telegram.sh --file <path>
#       File mode (Round 12 hardening). Reads bytes from <path>, logs the
#       source path + md5 to logs/send-telegram-<ts>.log, then sends those
#       exact bytes. Forces the digest payload to come from disk so the
#       headless session cannot substitute in-context working notes.
#
# In both modes, a logs/send-telegram-<ts>.log file records the send so
# run.sh can verify post-hoc that the digest send was --file mode pointing
# at the on-disk archive.
set -euo pipefail
cd "$(dirname "$0")"

SEND_LOG_DIR="logs"
mkdir -p "$SEND_LOG_DIR"
SEND_LOG="$SEND_LOG_DIR/send-telegram-$(date +%Y%m%d-%H%M%S).log"
TS_ISO=$(date '+%Y-%m-%dT%H:%M:%S%z')

if [ "${1:-}" = "--file" ]; then
  if [ -z "${2:-}" ]; then
    echo "send_telegram.sh: --file requires a path argument" >&2
    exit 2
  fi
  SRC="$2"
  if [ ! -f "$SRC" ]; then
    echo "send_telegram.sh: file not found: $SRC" >&2
    exit 2
  fi
  if [ ! -s "$SRC" ]; then
    echo "send_telegram.sh: file empty: $SRC" >&2
    exit 2
  fi
  MD5=$(/sbin/md5 -q "$SRC")
  SIZE=$(wc -c < "$SRC" | tr -d ' ')
  {
    echo "mode=file"
    echo "timestamp=$TS_ISO"
    echo "source_path=$SRC"
    echo "md5=$MD5"
    echo "size_bytes=$SIZE"
  } > "$SEND_LOG"
  PAYLOAD=$(cat "$SRC")
  if python3 scripts/send_telegram.py "$PAYLOAD"; then
    echo "status=delivered" >> "$SEND_LOG"
    echo "log=$SEND_LOG"
    echo "md5=$MD5"
    exit 0
  else
    RC=$?
    echo "status=failed exit=$RC" >> "$SEND_LOG"
    exit "$RC"
  fi
else
  {
    echo "mode=direct"
    echo "timestamp=$TS_ISO"
  } > "$SEND_LOG"
  if python3 scripts/send_telegram.py "$@"; then
    echo "status=delivered" >> "$SEND_LOG"
    exit 0
  else
    RC=$?
    echo "status=failed exit=$RC" >> "$SEND_LOG"
    exit "$RC"
  fi
fi
