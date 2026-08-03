#!/usr/bin/env python3
"""Send new synthesis pages via Telegram after a synth run.

Parses the synth log for the latest run, reads any new pages written,
and sends them as formatted messages.

Usage:
  python3 synth_notify.py            # print to stdout
  python3 synth_notify.py --telegram # send to Telegram
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

KB_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KB_ROOT))
from lib.notify_links import page_title, page_url  # noqa: E402
from lib import slack_notify as _slack  # noqa: E402

LOG_FILE = KB_ROOT / "cron" / "synth.log"
SYNTHESIS_DIR = KB_ROOT / "teams" / "ai" / "synthesis"
# Destination chat for pipeline notifications — set EKB_TELEGRAM_CHAT_ID in .env
TELEGRAM_CHAT_ID = os.environ.get("EKB_TELEGRAM_CHAT_ID", "")


def parse_last_run(text: str) -> dict | None:
    """Extract info from the most recent synth run in the log."""
    # Find last complete run
    blocks = text.split("=== Synthesize starting ===")
    for block in reversed(blocks):
        if "=== Synthesize complete" not in block:
            continue

        result = {
            "new_pages": [],
            "neighborhood": None,
            "cost": None,
            "cap": None,
            "calls": None,
            "tokens_in": None,
            "tokens_out": None,
            "doc_count": None,
        }

        # Find wrote lines: "wrote synthesis: slug-name"
        for m in re.finditer(r"wrote synthesis: (.+)", block):
            result["new_pages"].append(m.group(1).strip())

        # Neighborhood: "Probe marsh-mma: 51 docs, 6 prior findings"
        m = re.search(r"Probe (\S+): (\d+) docs", block)
        if m:
            result["neighborhood"] = m.group(1)
            result["doc_count"] = int(m.group(2))

        # Summary line: "2 new pages · 1 calls · 109,787 in / 5,047 out tokens · $0.68 / $4.00 cap"
        m = re.search(
            r"(\d+) new pages? · (\d+) calls? · ([\d,]+) in / ([\d,]+) out tokens · \$([\d.]+) / \$([\d.]+) cap",
            block,
        )
        if m:
            result["calls"] = int(m.group(2))
            result["tokens_in"] = m.group(3)
            result["tokens_out"] = m.group(4)
            result["cost"] = m.group(5)
            result["cap"] = m.group(6)

        return result

    return None


def format_messages(run: dict) -> list[str]:
    """Build Telegram messages for the synth output."""
    if not run["new_pages"]:
        return [
            f"🧠 Synth complete — no new findings\n"
            f"Neighborhood: {run['neighborhood'] or '?'} ({run['doc_count'] or '?'} docs)\n"
            f"{run['doc_count'] or '?'} docs probed"
        ]

    messages = []
    header = f"🧠 Synth Output — {len(run['new_pages'])} new page{'s' if len(run['new_pages']) != 1 else ''}"
    if run["neighborhood"]:
        header += f" from {run['neighborhood']} neighborhood"
    header += "\n"

    footer = (
        f"\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{run['doc_count'] or '?'} docs probed"
    )

    for i, slug in enumerate(run["new_pages"], 1):
        title = page_title(SYNTHESIS_DIR / f"{slug}.md")
        # Title leads; clickable link to the deployed page underneath. The page
        # itself carries the full finding, warnings, and highlighting.
        page_text = f"📄 {i}. {title}\n{page_url(slug)}"

        # First message gets the header
        if i == 1:
            msg = header + "\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n" + page_text
        else:
            msg = page_text

        # Last page gets the footer
        if i == len(run["new_pages"]):
            msg += footer

        messages.append(msg)

    return messages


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


def _send_telegram(token: str, text: str, retries: int = 3) -> bool:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode(
        {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": text,
            "disable_web_page_preview": "true",
        }
    ).encode()
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=payload)
            with urllib.request.urlopen(req, timeout=15) as resp:
                result = json.loads(resp.read())
                return bool(result.get("ok"))
        except Exception as e:
            print(
                f"[synth_notify] telegram send failed (attempt {attempt+1}/{retries}): {e}",
                file=sys.stderr,
            )
            if attempt < retries - 1:
                time.sleep(3)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--telegram", action="store_true")
    args = parser.parse_args()

    if not LOG_FILE.exists():
        print("[synth_notify] no synth log found", file=sys.stderr)
        return 0

    text = LOG_FILE.read_text(encoding="utf-8", errors="replace")
    run = parse_last_run(text)

    if not run:
        print("[synth_notify] no complete synth run found in log", file=sys.stderr)
        return 0

    messages = format_messages(run)

    if args.telegram:
        token = _get_bot_token()
        if not token:
            print("[synth_notify] no Telegram bot token", file=sys.stderr)
            return 0
        ok = True
        for msg in messages:
            if not _send_telegram(token, msg):
                ok = False
            time.sleep(0.5)  # rate limit
        print(f"[synth_notify] telegram: {'sent' if ok else 'some failed'} ({len(messages)} messages)")
        # Mirror to Slack
        full_text = "\n\n".join(messages)
        if _slack.send(full_text):
            print("[synth_notify] slack: sent")
        else:
            print("[synth_notify] slack: failed", file=sys.stderr)
    else:
        for msg in messages:
            print(msg)
            print()

    return 0


if __name__ == "__main__":
    sys.exit(main())
