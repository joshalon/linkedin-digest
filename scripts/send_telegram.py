#!/usr/bin/env python3
"""Send HTML-mode Telegram messages with automatic chunking at 4000-char boundaries.

Usage:
    python3 scripts/send_telegram.py "<html content>"
    echo "<html content>" | python3 scripts/send_telegram.py -
    python3 scripts/send_telegram.py --test
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import urllib.parse
import urllib.request
from typing import Iterator

# ---------------------------------------------------------------------------
# Optional dotenv support
# ---------------------------------------------------------------------------
try:
    from dotenv import load_dotenv  # type: ignore
    load_dotenv()
except ImportError:
    pass

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
TELEGRAM_API_BASE = "https://api.telegram.org"
CHUNK_LIMIT = 4000   # characters — leaves 96-char headroom below Telegram's 4096 limit
INTER_CHUNK_SLEEP = 0.5  # seconds between API calls to respect rate limits

# Each entry is a (open_tag_prefix, close_tag) pair. Order matters for reopening.
# Note: chunk splitting is done on \n boundaries; this digest format generates
# self-contained paragraphs per job entry so mid-tag splits should not occur.
# The balancer below handles the edge case if they do.
_BALANCE_PAIRS = [
    ("<pre", "</pre>"),
    ("<code", "</code>"),
    ("<b>", "</b>"),
    ("<i>", "</i>"),
    ("<u>", "</u>"),
    ("<s>", "</s>"),
]

# ---------------------------------------------------------------------------
# Exit codes
# ---------------------------------------------------------------------------
EXIT_OK = 0
EXIT_FAIL = 1      # missing config or send failure
EXIT_ARG = 2       # invalid argument


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _stderr(*args: object) -> None:
    print(*args, file=sys.stderr)


def _get_env_or_die() -> tuple[str, str]:
    """Return (BOT_TOKEN, CHAT_ID) or exit 1 with a clear message."""
    token = os.environ.get("JOBHUNTER_TELEGRAM_BOT_TOKEN", "")
    chat_id = os.environ.get("JOBHUNTER_TELEGRAM_CHAT_ID", "")
    missing = []
    if not token:
        missing.append("JOBHUNTER_TELEGRAM_BOT_TOKEN")
    if not chat_id:
        missing.append("JOBHUNTER_TELEGRAM_CHAT_ID")
    if missing:
        _stderr(f"ERROR: Missing required environment variable(s): {', '.join(missing)}")
        _stderr("Set them in your .env file or export them before running.")
        sys.exit(EXIT_FAIL)
    return token, chat_id


def _split_into_chunks(text: str) -> list[str]:
    """Split text into chunks of at most CHUNK_LIMIT characters.

    Split on \\n boundaries where possible; hard-split individual lines that
    are longer than CHUNK_LIMIT as a last resort.
    """
    if len(text) <= CHUNK_LIMIT:
        return [text]

    lines = text.split("\n")
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for line in lines:
        # Handle a single line that is itself longer than the chunk limit.
        if len(line) > CHUNK_LIMIT:
            # Flush whatever we have first.
            if current:
                chunks.append("\n".join(current))
                current = []
                current_len = 0
            # Hard-split the oversized line at character boundaries.
            for start in range(0, len(line), CHUNK_LIMIT):
                chunks.append(line[start : start + CHUNK_LIMIT])
            continue

        # Would adding this line (plus a newline separator) exceed the limit?
        needed = len(line) + (1 if current else 0)  # +1 for the \n between items
        if current_len + needed > CHUNK_LIMIT:
            # Flush current chunk and start a new one.
            chunks.append("\n".join(current))
            current = [line]
            current_len = len(line)
        else:
            current.append(line)
            current_len += needed

    if current:
        chunks.append("\n".join(current))

    return chunks


def _balance_html_tags(chunk: str) -> str:
    """Close any open <b>, <i>, <u>, <s>, <code>, <pre> tags at the end of a chunk.

    This is a simple heuristic balancer for the Telegram-supported inline tags.
    It counts opens vs closes and appends missing close tags.
    """
    # Only inline/block tags Telegram HTML mode supports.
    open_stack: list[str] = []
    for open_prefix, close_tag in _BALANCE_PAIRS:
        # Count occurrences — simple approach: count open minus close.
        open_count = chunk.lower().count(open_prefix)
        close_count = chunk.lower().count(close_tag.lower())
        unclosed = open_count - close_count
        if unclosed > 0:
            open_stack.extend([close_tag] * unclosed)
    if open_stack:
        return chunk + "".join(open_stack)
    return chunk


def _send_chunk(token: str, chat_id: str, text: str) -> None:
    """POST a single chunk to the Telegram sendMessage API.

    Exits with EXIT_FAIL on any HTTP non-2xx or network error.
    """
    url = f"{TELEGRAM_API_BASE}/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }
    data = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            status = resp.status
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        _stderr(f"ERROR: Telegram API returned HTTP {exc.code}: {body}")
        sys.exit(EXIT_FAIL)
    except Exception as exc:
        _stderr(f"ERROR: Failed to reach Telegram API: {exc}")
        sys.exit(EXIT_FAIL)

    if not (200 <= status < 300):
        _stderr(f"ERROR: Telegram API returned HTTP {status}: {body}")
        sys.exit(EXIT_FAIL)


def _send_message(text: str) -> int:
    """Send `text` as one or more Telegram messages. Returns the chunk count."""
    token, chat_id = _get_env_or_die()
    chunks = _split_into_chunks(text)
    # Balance HTML tags at chunk boundaries if there are multiple chunks.
    if len(chunks) > 1:
        balanced: list[str] = []
        for i, chunk in enumerate(chunks):
            balanced.append(_balance_html_tags(chunk))
        chunks = balanced

    for i, chunk in enumerate(chunks):
        if i > 0:
            time.sleep(INTER_CHUNK_SLEEP)
        _send_chunk(token, chat_id, chunk)

    return len(chunks)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        prog="send_telegram.py",
        description="Send HTML-mode Telegram message(s) with automatic chunking.",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "message",
        nargs="?",
        help="HTML message string to send. Use '-' to read from stdin.",
    )
    group.add_argument(
        "--test",
        action="store_true",
        help="Send a synthetic test message and exit.",
    )

    args = parser.parse_args()

    if args.test:
        text = "<b>linkedin-digest test</b> — if you see this, send_telegram.py works."
        n = _send_message(text)
        print(f"sent {n} chunk(s)")
        sys.exit(EXIT_OK)

    # Message argument
    raw = args.message
    if raw is None:
        parser.print_help(sys.stderr)
        sys.exit(EXIT_ARG)

    if raw == "-":
        text = sys.stdin.read()
    else:
        text = raw

    if not text:
        _stderr("ERROR: Empty message — nothing to send.")
        sys.exit(EXIT_FAIL)

    n = _send_message(text)
    print(f"sent {n} chunk(s)")
    sys.exit(EXIT_OK)


if __name__ == "__main__":
    main()
