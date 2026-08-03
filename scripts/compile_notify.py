#!/usr/bin/env python3
"""Send compile run summary via Telegram or print to stdout.

Parses the most recent compile run from cron/compile.log.

Usage:
  python3 compile_notify.py            # print summary
  python3 compile_notify.py --telegram # send to Telegram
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
LOG_FILE = KB_ROOT / "cron" / "compile.log"
# Destination chat for pipeline notifications — set EKB_TELEGRAM_CHAT_ID in .env
TELEGRAM_CHAT_ID = os.environ.get("EKB_TELEGRAM_CHAT_ID", "")


def parse_last_run(text: str) -> dict | None:
    # Find last "=== Wiki compile" block
    blocks = re.split(r"(?=^.*=== Wiki compile \()", text, flags=re.MULTILINE)
    for block in reversed(blocks):
        if not any(marker in block for marker in (
            "=== Wiki compile complete ===",
            "=== Walk tick complete ===",
            "=== Focus compile complete ===",
            "=== Compile complete ===",
        )):
            continue

        result = {
            "date": None,
            "mode": None,
            "total_sources": None,
            "delta_count": None,
            "delta_cap": None,
            "deferred": None,
            "tier_split": None,
            "extraction_batches": None,
            "entities": None,
            "companies_created": 0,
            "companies_updated": 0,
            "companies_skipped": 0,
            "people_created": 0,
            "people_updated": 0,
            "people_skipped": 0,
            "ledger_marked": None,
            # walk-specific
            "walk_accepted": None,
            "walk_unchanged": None,
            "walk_rejected": None,
            "walk_escalated": None,
            "walk_spend": None,
            "walk_projection": None,
        }

        # Date + mode
        m = re.search(r"Wiki compile \((\d{4}-\d{2}-\d{2})\) · mode=(\w+)", block)
        if m:
            result["date"] = m.group(1)
            result["mode"] = m.group(2)

        # Raw sources
        m = re.search(r"Raw sources: (\d+) files collected", block)
        if m:
            result["total_sources"] = int(m.group(1))

        # Delta filter
        m = re.search(r"Delta filter: (\d+) new/changed out of (\d+) total", block)
        if m:
            result["delta_count"] = int(m.group(1))

        # Delta cap
        m = re.search(r"Delta cap: compiling (\d+) oldest of (\d+); (\d+) deferred", block)
        if m:
            result["delta_cap"] = int(m.group(1))
            result["deferred"] = int(m.group(3))

        # Tier split
        m = re.search(r"Tier split: (.+)", block)
        if m:
            result["tier_split"] = m.group(1).strip()

        # Extraction batches
        m = re.search(r"Extraction: \d+ sources in (\d+) batch", block)
        if m:
            result["extraction_batches"] = int(m.group(1))

        # Entities
        m = re.search(r"Entities: (\d+) companies, (\d+) people, (\d+) concepts, (\d+) markets", block)
        if m:
            result["entities"] = {
                "companies": int(m.group(1)),
                "people": int(m.group(2)),
                "concepts": int(m.group(3)),
                "markets": int(m.group(4)),
            }

        # Companies
        m = re.search(r"Created: (\d+), Updated: (\d+), Skipped: (\d+)", block)
        if m:
            result["companies_created"] = int(m.group(1))
            result["companies_updated"] = int(m.group(2))
            result["companies_skipped"] = int(m.group(3))

        # People
        m = re.search(r"People — created: (\d+), updated: (\d+), skipped: (\d+)", block)
        if m:
            result["people_created"] = int(m.group(1))
            result["people_updated"] = int(m.group(2))
            result["people_skipped"] = int(m.group(3))

        # Ledger
        m = re.search(r"Ledger updated: (\d+) sources marked compiled", block)
        if m:
            result["ledger_marked"] = int(m.group(1))

        # No new sources
        if "No new source files to compile" in block:
            result["delta_count"] = 0

        # Walk tick summary
        m = re.search(
            r"Walk tick: (\d+) accepted, (\d+) unchanged, (\d+) rejected, (\d+) escalated",
            block,
        )
        if m:
            result["walk_accepted"] = int(m.group(1))
            result["walk_unchanged"] = int(m.group(2))
            result["walk_rejected"] = int(m.group(3))
            result["walk_escalated"] = int(m.group(4))

        # Walk spend
        m = re.search(r"Spend: .+?\$(\d+\.\d+) / \$[\d.]+ cap", block)
        if m:
            result["walk_spend"] = m.group(1)

        # Walk projection
        m = re.search(r"Projection: (.+)", block)
        if m:
            result["walk_projection"] = m.group(1).strip()

        return result

    return None


def format_summary(run: dict, show_spend: bool = False) -> str:
    lines = [f"📦 Compile complete ({run['date'] or 'unknown'})"]
    lines.append(f"Mode: {run['mode'] or '?'}")
    lines.append("")

    if run["delta_count"] == 0:
        lines.append("No new sources to compile — all up to date.")
        return "\n".join(lines)

    # Walk mode: show pages maintained, not source delta
    if run["mode"] == "walk" and run["walk_accepted"] is not None:
        wa = run["walk_accepted"]
        wu = run["walk_unchanged"]
        wr = run["walk_rejected"]
        we = run["walk_escalated"]
        total_walked = wa + wu + wr + we
        lines.append(f"Pages walked: {total_walked}")
        parts = []
        if wa:
            parts.append(f"{wa} accepted")
        if wu:
            parts.append(f"{wu} unchanged")
        if we:
            parts.append(f"{we} escalated")
        if wr:
            parts.append(f"{wr} rejected")
        if parts:
            lines.append(f"  {', '.join(parts)}")
        if show_spend and run["walk_spend"]:
            lines.append(f"Spend: ${run['walk_spend']}")
        if show_spend and run["walk_projection"]:
            lines.append(f"Projection: {run['walk_projection']}")
        return "\n".join(lines)

    # Delta
    delta = run["delta_cap"] or run["delta_count"] or "?"
    total = run["total_sources"] or "?"
    lines.append(f"Sources: {delta} compiled out of {total} total")
    if run["deferred"]:
        lines.append(f"  {run['deferred']} deferred to next run")

    # Extraction
    if run["extraction_batches"]:
        lines.append(f"Extraction: {run['extraction_batches']} batches")

    # Entities
    if run["entities"]:
        e = run["entities"]
        lines.append(f"Entities found: {e['companies']} companies, {e['people']} people, {e['concepts']} concepts, {e['markets']} markets")

    lines.append("")

    # Pages
    cc, cu, cs = run["companies_created"], run["companies_updated"], run["companies_skipped"]
    pc, pu, ps = run["people_created"], run["people_updated"], run["people_skipped"]
    if cc or cu:
        lines.append(f"Companies: {cc} created, {cu} updated" + (f", {cs} skipped" if cs else ""))
    if pc or pu:
        lines.append(f"People: {pc} created, {pu} updated" + (f", {ps} skipped" if ps else ""))

    # Ledger
    if run["ledger_marked"]:
        lines.append(f"\nLedger: {run['ledger_marked']} sources marked compiled")

    return "\n".join(lines)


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
    import time
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "disable_web_page_preview": "true",
    }).encode()
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=payload)
            with urllib.request.urlopen(req, timeout=15) as resp:
                result = json.loads(resp.read())
                return bool(result.get("ok"))
        except Exception as e:
            print(f"[compile_notify] telegram send failed (attempt {attempt+1}/{retries}): {e}", file=sys.stderr)
            if attempt < retries - 1:
                time.sleep(3)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--telegram", action="store_true")
    parser.add_argument("--spend", action="store_true",
                        help="include spend/projection lines (default: off)")
    args = parser.parse_args()

    if not LOG_FILE.exists():
        print("[compile_notify] no compile log found", file=sys.stderr)
        return 0

    text = LOG_FILE.read_text(encoding="utf-8", errors="replace")
    run = parse_last_run(text)

    if not run:
        print("[compile_notify] no complete compile run found in log", file=sys.stderr)
        return 0

    summary = format_summary(run, show_spend=args.spend)

    if args.telegram:
        token = _get_bot_token()
        if not token:
            print("[compile_notify] no Telegram bot token", file=sys.stderr)
            return 0
        ok = _send_telegram(token, summary)
        print(f"[compile_notify] telegram: {'sent' if ok else 'failed'}")
    else:
        print(summary)

    return 0


if __name__ == "__main__":
    sys.exit(main())
