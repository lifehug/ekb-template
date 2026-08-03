#!/usr/bin/env python3
"""Format and deliver ingest run summary.

Reads the most recent ingest run from cron/ingest.log and either:
  - prints a summary to stdout (default)
  - sends a Telegram message (--telegram)

Usage:
  python3 ingest_notify.py            # print summary
  python3 ingest_notify.py --telegram # send to Dave's Telegram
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
LOG_FILE = KB_ROOT / "cron" / "ingest.log"

# Destination chat for pipeline notifications — set EKB_TELEGRAM_CHAT_ID in .env
TELEGRAM_CHAT_ID = os.environ.get("EKB_TELEGRAM_CHAT_ID", "")


# ---------------------------------------------------------------------------
# Parse the most recent ingest run from the log
# ---------------------------------------------------------------------------
def parse_last_run(text: str) -> dict | None:
    """Return a dict with the parsed summary of the last complete ingest run."""
    # Split by run boundaries; pick last complete one
    blocks = re.split(r"(?=^=== Ingest starting — )", text, flags=re.MULTILINE)
    for block in reversed(blocks):
        if "=== Ingest complete —" not in block:
            continue

        result: dict = {
            "team": None,
            "person": None,
            "sources": {},
            "total_written": None,
            "total_fetched": None,
            "total_skipped": None,
            "classifier_errors": None,
            "files_committed": [],
            "complete": False,
        }

        # Header: === Ingest starting — person=dave team=ceo sources=5 ... ===
        m = re.search(r"person=(\S+)\s+team=(\S+)", block)
        if m:
            result["person"] = m.group(1)
            result["team"] = m.group(2)

        # Per-source lines: [gmail] fetched=39 written=15 splits=3 skipped=24 errors=0
        for src_match in re.finditer(
            r"\[(\w+)\] fetched=(\d+) written=(\d+) splits=(\d+) skipped=(\d+) errors=(\d+)",
            block,
        ):
            name = src_match.group(1)
            result["sources"][name] = {
                "fetched": int(src_match.group(2)),
                "written": int(src_match.group(3)),
                "splits": int(src_match.group(4)),
                "skipped": int(src_match.group(5)),
                "errors": int(src_match.group(6)),
            }

        # Summary line: === Ingest complete — 125/149 written, 24 skipped, 0 classifier errors ===
        m = re.search(r"=== Ingest complete — (\d+)/(\d+) written, (\d+) skipped, (\d+) classifier", block)
        if m:
            result["total_written"] = int(m.group(1))
            result["total_fetched"] = int(m.group(2))
            result["total_skipped"] = int(m.group(3))
            result["classifier_errors"] = int(m.group(4))
            result["complete"] = True

        # Files committed (create mode lines)
        result["files_committed"] = re.findall(r"create mode \d+ (.+)", block)

        if result["complete"]:
            return result

    return None


# ---------------------------------------------------------------------------
# Format
# ---------------------------------------------------------------------------
def format_summary(run: dict) -> str:
    lines = ["📥 Ingest complete"]

    total_w = run.get("total_written", "?")
    total_f = run.get("total_fetched", "?")
    total_s = run.get("total_skipped", "?")
    errs = run.get("classifier_errors", 0)

    lines.append(f"{total_w}/{total_f} written · {total_s} skipped · {errs} errors")
    lines.append("")

    source_order = ["gmail", "fireflies", "linear", "slack", "attio"]
    sources = run.get("sources", {})
    all_keys = source_order + [k for k in sources if k not in source_order]
    for src in all_keys:
        if src not in sources:
            continue
        s = sources[src]
        if s["fetched"] == 0 and s["written"] == 0:
            continue
        err_str = f" ⚠️ {s['errors']} errors" if s["errors"] else ""
        lines.append(f"  {src}: {s['written']}/{s['fetched']} written, {s['skipped']} skipped{err_str}")

    new_files = run.get("files_committed", [])
    if new_files:
        lines.append("")
        lines.append(f"New files ({len(new_files)}):")
        for f in new_files[:10]:
            lines.append(f"  • {Path(f).name}")
        if len(new_files) > 10:
            lines.append(f"  … and {len(new_files) - 10} more")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Telegram (mirrors lint_notify.py)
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
            result = json.loads(resp.read())
            return bool(result.get("ok"))
    except Exception as e:
        print(f"[ingest_notify] telegram send failed: {e}", file=sys.stderr)
        return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--telegram", action="store_true",
                        help="Send summary as a Telegram message.")
    args = parser.parse_args()

    if not LOG_FILE.exists():
        print("[ingest_notify] no ingest log found", file=sys.stderr)
        return 0

    text = LOG_FILE.read_text(encoding="utf-8", errors="replace")
    run = parse_last_run(text)

    if not run:
        print("[ingest_notify] no complete ingest run found in log", file=sys.stderr)
        return 0

    summary = format_summary(run)

    if args.telegram:
        token = _get_bot_token()
        if not token:
            print("[ingest_notify] no Telegram bot token — skipping", file=sys.stderr)
            return 0
        ok = _send_telegram(token, summary)
        print(f"[ingest_notify] telegram: {'sent' if ok else 'failed'}")
    else:
        print(summary)

    return 0


if __name__ == "__main__":
    sys.exit(main())
