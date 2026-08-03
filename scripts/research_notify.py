#!/usr/bin/env python3
"""Format and deliver research cron run summary.

Reads the most recent research run from cron/research.log and either:
  - prints a summary to stdout (default)
  - sends a Telegram message (--telegram)

Usage:
  python3 research_notify.py            # print summary
  python3 research_notify.py --telegram # send to Telegram
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

KB_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KB_ROOT))
LOG_FILE = KB_ROOT / "cron" / "research.log"

# Destination chat for pipeline notifications — set EKB_TELEGRAM_CHAT_ID in .env
TELEGRAM_CHAT_ID = os.environ.get("EKB_TELEGRAM_CHAT_ID", "")


# ---------------------------------------------------------------------------
# Parse
# ---------------------------------------------------------------------------

def parse_last_run(text: str) -> dict | None:
    blocks = re.split(r"(?=\[\d{4}-\d{2}-\d{2}.*Research cron starting)", text)
    for block in reversed(blocks):
        if "Research cron complete" not in block:
            continue

        result: dict = {
            "date": None,
            "slug": None,
            "output": None,
            "complete": True,
            "error": None,
        }

        # Date
        m = re.search(r"\[(\d{4}-\d{2}-\d{2})", block)
        if m:
            result["date"] = m.group(1)

        # Slug / source
        m = re.search(r"slug:\s*([\w\-]+)", block)
        if m:
            result["slug"] = m.group(1)

        # Output file
        m = re.search(r"Brief written:\s*(.+\.md)", block)
        if m:
            result["output"] = m.group(1).strip()

        # Error detection — abort messages written by research.py
        m = re.search(r"ERROR:\s*(.+)", block)
        if m:
            result["error"] = m.group(1).strip()
            result["complete"] = False

        return result

    return None


# ---------------------------------------------------------------------------
# Format
# ---------------------------------------------------------------------------

def _humanize(slug: str) -> str:
    return slug.replace("-", " ").replace("_", " ").title()


def format_message(run: dict) -> str:
    date = run.get("date") or "?"
    slug = run.get("slug") or "?"
    output = run.get("output") or ""
    error = run.get("error")

    label = _humanize(slug) if slug != "?" else "unknown"

    if error or not run.get("complete"):
        return (
            f"\u26a0\ufe0f Research Failed — {label}\n"
            f"Date: {date}\n"
            f"Error: {error or 'run did not complete'}\n"
            f"Queue item left pending — will retry next cron run."
        )

    # Build a page link if we can
    from lib.notify_links import page_url
    page_id = Path(output).stem if output else slug
    link = page_url(page_id)

    return (
        f"\U0001f52c Research Complete — {label}\n"
        f"{link}\n"
        f"Date: {date}"
    )


# ---------------------------------------------------------------------------
# Delivery
# ---------------------------------------------------------------------------

def _get_bot_token() -> str | None:
    for path in (
        Path.home() / ".openclaw" / "openclaw.json",
        Path.home() / ".config" / "openclaw" / "openclaw.json",
    ):
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text())
            token = (data.get("channels", {}).get("telegram") or {}).get("botToken")
            if token:
                return token
        except (json.JSONDecodeError, OSError):
            continue
    return None


def _send_telegram(token: str, text: str) -> bool:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "disable_web_page_preview": "true",
    }).encode()
    try:
        req = urllib.request.Request(url, data=payload)
        with urllib.request.urlopen(req, timeout=10) as resp:
            return bool(json.loads(resp.read()).get("ok"))
    except Exception as e:
        print(f"[research_notify] telegram failed: {e}", file=sys.stderr)
        return False


def deliver(run: dict) -> None:
    msg = format_message(run)

    token = _get_bot_token()
    if token:
        if _send_telegram(token, msg):
            print("[research_notify] telegram: sent")
        else:
            print("[research_notify] telegram: failed", file=sys.stderr)
    else:
        print("[research_notify] no telegram token — skipping", file=sys.stderr)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--telegram", action="store_true")
    args = parser.parse_args()

    if not LOG_FILE.exists():
        print(f"[research_notify] no log at {LOG_FILE}", file=sys.stderr)
        return 0

    text = LOG_FILE.read_text(encoding="utf-8", errors="replace")
    run = parse_last_run(text)

    if not run:
        print("[research_notify] no complete research run found in log", file=sys.stderr)
        return 0

    if args.telegram:
        deliver(run)
    else:
        print(format_message(run))

    return 0


if __name__ == "__main__":
    sys.exit(main())
