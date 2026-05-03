#!/usr/bin/env python3
"""Fetch LinkedIn alert emails from Gmail and emit structured JSON."""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

# ---------------------------------------------------------------------------
# Optional dotenv support — not required; caller (run.sh) may source .env
# ---------------------------------------------------------------------------
try:
    from dotenv import load_dotenv  # type: ignore
    load_dotenv()
except ImportError:
    pass

# ---------------------------------------------------------------------------
# Constants / defaults
# ---------------------------------------------------------------------------
SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
DEFAULT_CREDENTIALS = "secrets/credentials.json"
DEFAULT_TOKEN = "secrets/token.json"
TZ_NY = ZoneInfo("America/New_York")

# ---------------------------------------------------------------------------
# Exit codes
# ---------------------------------------------------------------------------
EXIT_OK = 0
EXIT_AUTH = 1
EXIT_API = 2
EXIT_ARG = 3


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _stderr(*args: object) -> None:
    """Print a message to stderr (never to stdout)."""
    print(*args, file=sys.stderr)


def _resolve_path(env_key: str, default: str) -> Path:
    """Resolve a path from env var or default, relative to cwd."""
    raw = os.environ.get(env_key, default)
    p = Path(raw)
    if not p.is_absolute():
        p = Path.cwd() / p
    return p


def _build_service():
    """Load credentials, refresh if needed, return a Gmail API service object.

    Returns the (service, creds) tuple.
    Exits with EXIT_AUTH on any failure.
    """
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
    except ImportError:
        _stderr("ERROR: Google API packages not installed.")
        _stderr("Run: pip3 install --user google-api-python-client google-auth-oauthlib google-auth-httplib2")
        sys.exit(EXIT_AUTH)

    token_path = _resolve_path("GMAIL_TOKEN_FILE", DEFAULT_TOKEN)

    if not token_path.exists():
        _stderr(f"ERROR: Token file not found: {token_path}")
        _stderr("Re-run the OAuth flow interactively to generate a token before using cron mode.")
        sys.exit(EXIT_AUTH)

    _stderr("Loading token…")
    try:
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    except Exception as exc:
        _stderr(f"ERROR: Failed to load token file: {exc}")
        sys.exit(EXIT_AUTH)

    if not creds.valid:
        if creds.expired and creds.refresh_token:
            _stderr("Refreshing token…")
            try:
                creds.refresh(Request())
            except Exception as exc:
                _stderr(f"ERROR: Token refresh failed: {exc}")
                sys.exit(EXIT_AUTH)
            _stderr("Token refreshed. Writing back to disk…")
            try:
                token_path.write_text(creds.to_json())
                _stderr("Token saved.")
            except Exception as exc:
                _stderr(f"WARNING: Could not write refreshed token back to {token_path}: {exc}")
        else:
            _stderr("ERROR: Token is invalid and cannot be refreshed.")
            _stderr("Re-run the OAuth flow interactively to obtain a fresh token.")
            sys.exit(EXIT_AUTH)

    _stderr("Building Gmail service…")
    try:
        service = build("gmail", "v1", credentials=creds)
    except Exception as exc:
        _stderr(f"ERROR: Failed to build Gmail service: {exc}")
        sys.exit(EXIT_AUTH)

    return service, creds


# ---------------------------------------------------------------------------
# Mode 0: --auth-init (one-time interactive OAuth)
# ---------------------------------------------------------------------------

def cmd_auth_init() -> None:
    """Run an interactive OAuth flow and write a fresh token.json.

    Use this once after first install or when the cached token is revoked.
    Opens a browser; requires the user present.
    """
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        _stderr("ERROR: google-auth-oauthlib not installed.")
        _stderr("Run: pip3 install --user google-auth-oauthlib")
        sys.exit(EXIT_AUTH)

    creds_path = _resolve_path("GMAIL_CREDENTIALS_FILE", DEFAULT_CREDENTIALS)
    token_path = _resolve_path("GMAIL_TOKEN_FILE", DEFAULT_TOKEN)

    if not creds_path.exists():
        _stderr(f"ERROR: OAuth client file not found: {creds_path}")
        sys.exit(EXIT_AUTH)

    _stderr(f"Starting OAuth flow using {creds_path}")
    _stderr("A browser window will open. Sign in and grant Gmail access.")
    flow = InstalledAppFlow.from_client_secrets_file(str(creds_path), SCOPES)
    creds = flow.run_local_server(port=0)

    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(creds.to_json())
    try:
        os.chmod(token_path, 0o600)
    except OSError:
        pass
    _stderr(f"Token written to {token_path} (mode 600).")
    print("auth-init OK")


# ---------------------------------------------------------------------------
# Mode 1: --auth-test
# ---------------------------------------------------------------------------

def cmd_auth_test() -> None:
    """Build the Gmail service and print the authenticated email address."""
    service, _ = _build_service()
    try:
        profile = service.users().getProfile(userId="me").execute()
        email = profile.get("emailAddress", "<unknown>")
    except Exception as exc:
        _stderr(f"ERROR: getProfile call failed: {exc}")
        sys.exit(EXIT_API)

    # Only this line goes to stdout
    print(f"auth OK {email}")


# ---------------------------------------------------------------------------
# Mode 2: --label / --hours
# ---------------------------------------------------------------------------

def _extract_header(headers: list[dict], name: str) -> str:
    """Return the value of the first header matching `name` (case-insensitive)."""
    name_lower = name.lower()
    for h in headers:
        if h.get("name", "").lower() == name_lower:
            return h.get("value", "")
    return ""


def _decode_part_data(data: str) -> str:
    """Decode a base64url-encoded Gmail part body to a UTF-8 string."""
    # Gmail uses URL-safe base64 without padding
    padded = data + "=" * (-len(data) % 4)
    raw_bytes = base64.urlsafe_b64decode(padded)
    return raw_bytes.decode("utf-8", errors="replace").replace("\x00", "�")


def _collect_html_parts(payload: dict) -> list[str]:
    """Recursively walk Gmail MIME parts and collect text/html content."""
    mime_type = payload.get("mimeType", "")
    parts = payload.get("parts", [])

    if mime_type == "text/html":
        body_data = payload.get("body", {}).get("data", "")
        if body_data:
            return [_decode_part_data(body_data)]
        return []

    # Recurse into multipart/* containers
    if mime_type.startswith("multipart/") and parts:
        results: list[str] = []
        for part in parts:
            results.extend(_collect_html_parts(part))
        return results

    return []


def _collect_plain_parts(payload: dict) -> list[str]:
    """Recursively walk Gmail MIME parts and collect text/plain content."""
    mime_type = payload.get("mimeType", "")
    parts = payload.get("parts", [])

    if mime_type == "text/plain":
        body_data = payload.get("body", {}).get("data", "")
        if body_data:
            return [_decode_part_data(body_data)]
        return []

    if mime_type.startswith("multipart/") and parts:
        results: list[str] = []
        for part in parts:
            results.extend(_collect_plain_parts(part))
        return results

    return []


def _extract_body(payload: dict) -> str:
    """Extract the best available body from a Gmail message payload."""
    html_parts = _collect_html_parts(payload)
    if html_parts:
        return "".join(html_parts)

    # Fall back to plain text
    plain_parts = _collect_plain_parts(payload)
    if plain_parts:
        return "".join(plain_parts)

    # Last resort: top-level body data (non-multipart messages)
    body_data = payload.get("body", {}).get("data", "")
    if body_data:
        return _decode_part_data(body_data)

    return ""


def _internal_date_to_rfc3339(internal_date_ms: str) -> str:
    """Convert Gmail internalDate (ms since epoch) to RFC3339 in America/New_York."""
    ts_seconds = int(internal_date_ms) / 1000.0
    dt_utc = datetime.fromtimestamp(ts_seconds, tz=timezone.utc)
    dt_ny = dt_utc.astimezone(TZ_NY)
    return dt_ny.isoformat()


def cmd_fetch(label: str, hours: int, include_read: bool = False) -> None:
    """Fetch messages matching label + time window and emit a JSON array to stdout.

    By default, restricts to UNREAD messages — once the digest pipeline marks a
    message read, it stays out of subsequent fetches. Pass include_read=True
    (CLI: --include-read) to bypass the unread filter for manual recovery
    (e.g. re-processing after a silent failure).
    """
    service, _ = _build_service()

    unread_clause = "" if include_read else "is:unread "
    query = f'label:"{label}" {unread_clause}newer_than:{hours}h'.replace("  ", " ").strip()
    _stderr(f"Querying Gmail: {query!r}")

    messages_all: list[dict] = []
    next_page_token: str | None = None

    try:
        while True:
            kwargs: dict = {
                "userId": "me",
                "q": query,
                "maxResults": 500,
            }
            if next_page_token:
                kwargs["pageToken"] = next_page_token

            response = service.users().messages().list(**kwargs).execute()
            batch = response.get("messages", [])
            messages_all.extend(batch)
            _stderr(f"  Retrieved {len(batch)} message IDs (total so far: {len(messages_all)})")

            next_page_token = response.get("nextPageToken")
            if not next_page_token:
                break
    except Exception as exc:
        _stderr(f"ERROR: messages.list call failed: {exc}")
        sys.exit(EXIT_API)

    if not messages_all:
        _stderr("No messages matched the query.")
        print("[]")
        return

    _stderr(f"Fetching full payload for {len(messages_all)} message(s)…")
    results: list[dict] = []

    for msg_stub in messages_all:
        msg_id = msg_stub["id"]
        try:
            full_msg = service.users().messages().get(
                userId="me",
                id=msg_id,
                format="full",
            ).execute()
        except Exception as exc:
            _stderr(f"  WARNING: Failed to fetch message {msg_id}: {exc}")
            continue

        payload = full_msg.get("payload", {})
        headers = payload.get("headers", [])

        subject = _extract_header(headers, "Subject")
        from_addr = _extract_header(headers, "From")
        internal_date = full_msg.get("internalDate", "0")
        received_at = _internal_date_to_rfc3339(internal_date)
        html_body = _extract_body(payload)

        results.append({
            "message_id": full_msg.get("id", ""),
            "thread_id": full_msg.get("threadId", ""),
            "subject": subject,
            "from": from_addr,
            "received_at": received_at,
            "html_body": html_body,
        })

    _stderr(f"Done. Emitting {len(results)} message(s) as JSON.")
    print(json.dumps(results, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------------------
# Mode 3: --mark-read
# ---------------------------------------------------------------------------

def cmd_mark_read(message_ids: list[str]) -> None:
    """Remove UNREAD label from the given message IDs via batchModify."""
    service, _ = _build_service()
    try:
        service.users().messages().batchModify(
            userId="me",
            body={"ids": message_ids, "removeLabelIds": ["UNREAD"]},
        ).execute()
    except Exception as exc:
        _stderr(f"ERROR: batchModify failed: {exc}")
        sys.exit(EXIT_API)
    print(f"marked-read {len(message_ids)} message(s)")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        prog="fetch_emails.py",
        description="Fetch LinkedIn alert emails from Gmail and emit JSON.",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--auth-init",
        action="store_true",
        help="Run one-time interactive OAuth flow; opens browser, writes token.json.",
    )
    group.add_argument(
        "--auth-test",
        action="store_true",
        help="Test authentication only; prints 'auth OK <email>' and exits.",
    )
    group.add_argument(
        "--label",
        metavar="LABEL",
        help="Gmail label name to filter messages (required with --hours).",
    )
    group.add_argument(
        "--mark-read",
        nargs="+",
        metavar="MESSAGE_ID",
        help="Remove UNREAD label from one or more Gmail message IDs (uses batchModify).",
    )
    parser.add_argument(
        "--hours",
        type=int,
        metavar="N",
        help="Fetch messages from the last N hours (required with --label).",
    )
    parser.add_argument(
        "--include-read",
        action="store_true",
        help="Bypass the default is:unread filter (manual recovery use only).",
    )

    args = parser.parse_args()

    if args.auth_init:
        cmd_auth_init()
        sys.exit(EXIT_OK)

    if args.auth_test:
        cmd_auth_test()
        sys.exit(EXIT_OK)

    if args.mark_read:
        cmd_mark_read(args.mark_read)
        sys.exit(EXIT_OK)

    # --label mode: --hours is required
    if args.label is not None:
        if args.hours is None:
            parser.error("--hours is required when --label is specified")
        if args.hours < 1:
            parser.error("--hours must be a positive integer")
        cmd_fetch(args.label, args.hours, include_read=args.include_read)
        sys.exit(EXIT_OK)

    # Should not be reachable given the mutually-exclusive group
    parser.print_help()
    sys.exit(EXIT_ARG)


if __name__ == "__main__":
    main()
