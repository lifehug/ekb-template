#!/usr/bin/env python3
"""Gmail search/read helpers for EKB ingest scripts.

Per-user credentials resolution (first match wins):
  1. $GMAIL_CREDENTIALS_PATH
  2. ~/.ekb_gmail_credentials.json
  3. ~/.bd_gmail_credentials.json   (compat: legacy BD setup)
  4. <repo-root>/gmail_credentials.json   (gitignored)

Token is cached at ~/.ekb_gmail_token.json (user-local, outside repo).
If that token is missing, falls back to ~/.bd_gmail_token.json for the
initial run so existing BD users don't re-auth.

Run `/setup-gmail` (or see lib/README.md) to set up credentials the
first time on a new machine.

CLI usage:
  python3 lib/gmail.py --query "from:someone@partner.com" --max 5
  python3 lib/gmail.py --query "..." --full              # include bodies
  python3 lib/gmail.py --thread <thread_id>              # fetch a whole thread
"""

import argparse
import base64
import json
import os
import sys
from datetime import datetime
from pathlib import Path

TOKEN_PATH = os.path.expanduser("~/.ekb_gmail_token.json")
LEGACY_TOKEN_PATH = os.path.expanduser("~/.bd_gmail_token.json")
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]


def _candidate_credential_paths():
    env_path = os.environ.get("GMAIL_CREDENTIALS_PATH")
    if env_path:
        yield env_path
    yield os.path.expanduser("~/.ekb_gmail_credentials.json")
    yield os.path.expanduser("~/.bd_gmail_credentials.json")
    repo_root = Path(__file__).resolve().parent.parent
    yield str(repo_root / "gmail_credentials.json")


def get_credentials_path():
    for path in _candidate_credential_paths():
        if path and os.path.exists(path):
            return path
    return None


def authenticate():
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        sys.stderr.write(
            "Missing Google API libs. Install with:\n"
            "  pip install google-api-python-client google-auth-oauthlib\n"
        )
        sys.exit(1)

    token_path = TOKEN_PATH if os.path.exists(TOKEN_PATH) else (
        LEGACY_TOKEN_PATH if os.path.exists(LEGACY_TOKEN_PATH) else TOKEN_PATH
    )

    creds = None
    if os.path.exists(token_path):
        try:
            creds = Credentials.from_authorized_user_file(token_path, SCOPES)
        except ValueError:
            # Token scope mismatch — re-auth
            creds = None

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as e:
                sys.stderr.write(f"Token refresh failed: {e}\n")
                creds = None

        if not creds:
            creds_path = get_credentials_path()
            if not creds_path:
                sys.stderr.write(
                    "No Gmail OAuth credentials found.\n\n"
                    "Run /setup-gmail in Claude Code, or manually:\n"
                    "  1. https://console.cloud.google.com/ → enable Gmail API\n"
                    "  2. Create OAuth 2.0 credentials (Desktop app)\n"
                    "  3. Save the downloaded JSON as ~/.ekb_gmail_credentials.json\n"
                    "     (or set $GMAIL_CREDENTIALS_PATH to point at it)\n"
                )
                sys.exit(1)

            flow = InstalledAppFlow.from_client_secrets_file(creds_path, SCOPES)
            creds = flow.run_local_server(port=0)

        with open(TOKEN_PATH, "w") as f:
            f.write(creds.to_json())
        sys.stderr.write(f"Token saved to {TOKEN_PATH}\n")

    return creds


def get_gmail_service(creds=None):
    try:
        from googleapiclient.discovery import build
    except ImportError:
        sys.stderr.write(
            "Missing google-api-python-client. Install with:\n"
            "  pip install google-api-python-client\n"
        )
        sys.exit(1)
    if creds is None:
        creds = authenticate()
    return build("gmail", "v1", credentials=creds)


def search_emails(service, query, max_results=10):
    resp = service.users().messages().list(
        userId="me", q=query, maxResults=max_results
    ).execute()
    return resp.get("messages", [])


def get_email_metadata(service, message_id):
    msg = service.users().messages().get(
        userId="me",
        id=message_id,
        format="metadata",
        metadataHeaders=["From", "To", "Cc", "Subject", "Date"],
    ).execute()
    headers = {h["name"]: h["value"] for h in msg.get("payload", {}).get("headers", [])}
    internal_date = int(msg.get("internalDate", 0)) / 1000
    return {
        "id": message_id,
        "thread_id": msg.get("threadId"),
        "date": datetime.fromtimestamp(internal_date).strftime("%Y-%m-%d %H:%M"),
        "subject": headers.get("Subject", "(no subject)"),
        "from": headers.get("From", ""),
        "to": headers.get("To", ""),
        "cc": headers.get("Cc", ""),
        "snippet": msg.get("snippet", ""),
    }


def _extract_text_from_parts(parts):
    out = []
    for part in parts:
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data", "")
        if mime == "text/plain" and data:
            out.append(base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore"))
        elif "parts" in part:
            out.extend(_extract_text_from_parts(part["parts"]))
    return out


def get_email_body(service, message_id):
    msg = service.users().messages().get(
        userId="me", id=message_id, format="full"
    ).execute()
    payload = msg.get("payload", {})
    mime = payload.get("mimeType", "")
    if mime == "text/plain":
        data = payload.get("body", {}).get("data", "")
        if data:
            return base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore")
    if "parts" in payload:
        text_parts = _extract_text_from_parts(payload["parts"])
        if text_parts:
            return "\n".join(text_parts)
    return msg.get("snippet", "")


def get_email_full(service, message_id):
    meta = get_email_metadata(service, message_id)
    meta["body"] = get_email_body(service, message_id)
    return meta


def get_thread(service, thread_id):
    """Fetch every message in a thread with full bodies, oldest first."""
    thread = service.users().threads().get(
        userId="me", id=thread_id, format="full"
    ).execute()
    messages = []
    for msg in thread.get("messages", []):
        meta = {
            "id": msg["id"],
            "thread_id": thread_id,
        }
        headers = {h["name"]: h["value"] for h in msg.get("payload", {}).get("headers", [])}
        internal_date = int(msg.get("internalDate", 0)) / 1000
        meta["date"] = datetime.fromtimestamp(internal_date).strftime("%Y-%m-%d %H:%M")
        meta["subject"] = headers.get("Subject", "(no subject)")
        meta["from"] = headers.get("From", "")
        meta["to"] = headers.get("To", "")
        meta["cc"] = headers.get("Cc", "")
        meta["snippet"] = msg.get("snippet", "")
        payload = msg.get("payload", {})
        mime = payload.get("mimeType", "")
        body = ""
        if mime == "text/plain":
            data = payload.get("body", {}).get("data", "")
            if data:
                body = base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore")
        elif "parts" in payload:
            text_parts = _extract_text_from_parts(payload["parts"])
            body = "\n".join(text_parts) if text_parts else msg.get("snippet", "")
        meta["body"] = body
        messages.append(meta)
    return messages


def format_email(email):
    snippet = email.get("snippet", "")
    if len(snippet) > 120:
        snippet = snippet[:120] + "..."
    return "\n".join([
        f"Date:    {email['date']}",
        f"From:    {email['from']}",
        f"To:      {email['to']}",
        f"Subject: {email['subject']}",
        f"Thread:  {email['thread_id']}",
        f"Snippet: {snippet}",
    ])


def main():
    parser = argparse.ArgumentParser(description="Search or fetch Gmail messages.")
    parser.add_argument("--query", help="Gmail search query (same syntax as the UI)")
    parser.add_argument("--thread", help="Fetch a full thread by thread ID")
    parser.add_argument("--max", type=int, default=10, help="Max search results")
    parser.add_argument("--full", action="store_true", help="Include full bodies")
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    args = parser.parse_args()

    if not args.query and not args.thread:
        parser.print_help()
        sys.exit(1)

    service = get_gmail_service()

    if args.thread:
        messages = get_thread(service, args.thread)
        if args.json:
            print(json.dumps(messages, indent=2))
        else:
            for m in messages:
                print("=" * 60)
                print(format_email(m))
                if args.full:
                    print("---")
                    print(m.get("body", ""))
                print()
        return

    msgs = search_emails(service, args.query, args.max)
    if not msgs:
        print("No messages.", file=sys.stderr)
        return
    results = []
    for m in msgs:
        results.append(get_email_full(service, m["id"]) if args.full else get_email_metadata(service, m["id"]))
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for i, email in enumerate(results, 1):
            print(f"--- {i} ---")
            print(format_email(email))
            if args.full:
                print("---")
                print(email.get("body", ""))
            print()


if __name__ == "__main__":
    main()
