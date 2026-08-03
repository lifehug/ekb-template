#!/usr/bin/env python3
"""Deliver lint results from wiki/placement-lint.md.

Two modes:
  --summary  (default)  print a one-line count per flag type
  --telegram            send each flag as a separate Telegram message
                         (bot token from ~/.openclaw/openclaw.json;
                          chat_id from EKB_TELEGRAM_CHAT_ID)

Parses the lint report with the same regex-based logic used by
`kb lint-review` (kb:_parse_lint_report) plus a parser for the
"## Content classification flags" section written by lint_classify.py.

Telegram delivery is best-effort: any exception is caught and logged,
never raised, so a broken network link doesn't fail the compile cron.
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
from lib.notify_links import hub_url, page_url  # noqa: E402
from lib import slack_notify as _slack  # noqa: E402

LINT_REPORT = KB_ROOT / "wiki" / "placement-lint.md"

# Dave's personal chat. The bot auths against ~/.openclaw/openclaw.json
# (channels.telegram.botToken), same location lib/telegram.py uses.
# Destination chat for pipeline notifications — set EKB_TELEGRAM_CHAT_ID in .env
TELEGRAM_CHAT_ID = os.environ.get("EKB_TELEGRAM_CHAT_ID", "")


# ---------------------------------------------------------------------------
# Parsing — mirrors kb:_parse_lint_report, extended with classification flags.
# ---------------------------------------------------------------------------
def parse_lint_report(text: str) -> list[dict]:
    flags: list[dict] = []
    lines = text.splitlines()
    section: str | None = None
    current: dict | None = None

    def flush():
        nonlocal current
        if current:
            flags.append(current)
            current = None

    for line in lines:
        if line.startswith("## Misplaced content"):
            flush(); section = "misplaced"; continue
        if line.startswith("## Exclusion pattern hits"):
            flush(); section = "exclusion"; continue
        if line.startswith("## Level mismatches"):
            flush(); section = "level-mismatch"; continue
        if line.startswith("## Low-confidence routes"):
            flush(); section = "route-confidence"; continue
        if line.startswith("## Route review flags"):
            flush(); section = "route-review"; continue
        if line.startswith("## Content classification flags"):
            flush(); section = "classification"; continue
        if line.startswith("## "):
            flush(); section = None; continue
        if not section:
            continue

        if line.startswith("### "):
            flush()
            if section == "misplaced":
                m = re.match(r"###\s+`([^`]+)`\s*→.*`([^`]+)`", line)
                if m:
                    current = {"kind": "misplaced", "path": m.group(1),
                               "suggested": m.group(2), "detail": []}
            elif section == "level-mismatch":
                m = re.match(r"###\s+`([^`]+)`", line)
                if m:
                    current = {"kind": "level-mismatch", "path": m.group(1),
                               "detail": []}
            elif section == "classification":
                m = re.match(r"###\s+`([^`]+)`", line)
                if m:
                    current = {"kind": "classification", "path": m.group(1),
                               "detail": []}
            elif section == "route-confidence":
                m = re.match(r"###\s+`([^`]+)`", line)
                if m:
                    current = {"kind": "route-confidence", "path": m.group(1),
                               "detail": []}
            elif section == "route-review":
                m = re.match(r"###\s+`([^`]+)`", line)
                if m:
                    current = {"kind": "route-confidence", "path": m.group(1),
                               "detail": []}
            else:
                m = re.match(r"###\s+`([^`]+)`", line)
                if m:
                    current = {"kind": "exclusion", "path": m.group(1),
                               "detail": []}
        elif current is not None:
            if not line.startswith("- "):
                continue
            body = line[2:].strip()
            current["detail"].append(body)
            if current["kind"] == "exclusion":
                m = re.match(r"Matched:\s*`([^`]+)`\s*\(reason:\s*(.+?)\)\s*$", body)
                if m:
                    current["match"] = m.group(1)
                    current["reason"] = m.group(2)
                m = re.match(r"Line\s+(\d+):\s*(.+)$", body)
                if m:
                    current["line_num"] = m.group(1)
                    current["line"] = m.group(2)
            elif current["kind"] == "level-mismatch":
                m = re.match(r"Declared:\s*`level:\s*([a-zA-Z_-]+)`", body)
                if m:
                    current["declared"] = m.group(1)
                m = re.match(r"Expected \(from directory\):\s*`level:\s*([a-zA-Z_-]+)`", body)
                if m:
                    current["expected"] = m.group(1)
            elif current["kind"] == "classification":
                m = re.match(r"Current tier.*?`([a-zA-Z_-]+)`", body)
                if m:
                    current["current"] = m.group(1)
                m = re.match(r"Recommended tier.*?`([a-zA-Z_-]+)`", body)
                if m:
                    current["recommended"] = m.group(1)
            elif current["kind"] == "route-confidence":
                m = re.match(r"Issue:\s*`([^`]+)`", body)
                if m:
                    issue = m.group(1)
                    if issue in {"sensitivity-review", "shadowed-source"}:
                        current["kind"] = issue
                m = re.match(r"Current placement:\s*`([^`]+)`", body)
                if m:
                    current["current"] = m.group(1)
                m = re.match(r"Route reason:\s*(.+)$", body)
                if m:
                    current["reason"] = m.group(1)
            elif current["kind"] in {"sensitivity-review", "shadowed-source"}:
                m = re.match(r"Current placement:\s*`([^`]+)`", body)
                if m:
                    current["current"] = m.group(1)
                m = re.match(r"Route reason:\s*(.+)$", body)
                if m:
                    current["reason"] = m.group(1)
    flush()
    return flags


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------
def format_flag(flag: dict) -> str:
    path = flag.get("path", "?")
    link = page_url(path)
    if flag["kind"] == "exclusion":
        match = flag.get("match", "?")
        reason = flag.get("reason", "?")
        line = flag.get("line") or ""
        out = (
            f"🔍 Lint Flag — Exclusion\n"
            f"{link}\n"
            f"File: {path}\n"
            f"Match: {match} ({reason})"
        )
        if line:
            out += f"\nLine: {line}"
        return out
    if flag["kind"] == "misplaced":
        return (
            f"🔍 Lint Flag — Misplaced\n"
            f"{link}\n"
            f"File: {path}\n"
            f"Suggested: {flag.get('suggested', '?')}"
        )
    if flag["kind"] == "classification":
        return (
            f"🔍 Lint Flag — Classification\n"
            f"{link}\n"
            f"File: {path}\n"
            f"Current tier: {flag.get('current', '?')}\n"
            f"Recommended: {flag.get('recommended', '?')}"
        )
    if flag["kind"] == "route-confidence":
        return (
            f"🔍 Lint Flag — Low Confidence Route\n"
            f"{link}\n"
            f"File: {path}\n"
            f"Current placement: {flag.get('current', '?')}\n"
            f"Reason: {flag.get('reason', 'review route')}"
        )
    if flag["kind"] == "sensitivity-review":
        return (
            f"🔍 Lint Flag — Sensitivity Review\n"
            f"{link}\n"
            f"File: {path}\n"
            f"Current placement: {flag.get('current', '?')}\n"
            f"Reason: {flag.get('reason', 'review sensitivity')}"
        )
    if flag["kind"] == "shadowed-source":
        return (
            f"🔍 Lint Flag — Shadowed Source\n"
            f"{link}\n"
            f"File: {path}\n"
            f"Current placement: {flag.get('current', '?')}\n"
            f"Reason: {flag.get('reason', 'excluded from source space')}"
        )
    if flag["kind"] == "level-mismatch":
        return (
            f"🔍 Lint Flag — Level Mismatch\n"
            f"{link}\n"
            f"File: {path}\n"
            f"Declared: {flag.get('declared', '?')}\n"
            f"Expected: {flag.get('expected', '?')}"
        )
    return f"🔍 Lint Flag — {flag['kind']}\n{link}\nFile: {path}"


# ---------------------------------------------------------------------------
# Telegram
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
        print(f"[lint_notify] telegram send failed: {e}", file=sys.stderr)
        return False


def deliver_telegram(flags: list[dict]) -> int:
    token = _get_bot_token()
    if not token:
        print("[lint_notify] no Telegram bot token in ~/.openclaw/openclaw.json — skipping",
              file=sys.stderr)
        return 0
    if not flags:
        _send_telegram(token, "✅ Lint clean — no flags")
        return 0
    # Lead with a clickable link into the Review Hub's lint list. Lint flags
    # target raw source files (not published pages), so the hub is their home.
    _send_telegram(
        token,
        f"🔍 Lint — {len(flags)} flag{'s' if len(flags) != 1 else ''} to review\n"
        f"{hub_url('lint')}",
    )
    time.sleep(1)
    sent = 0
    for i, flag in enumerate(flags):
        if _send_telegram(token, format_flag(flag)):
            sent += 1
        # Be polite to the Telegram rate limiter.
        if i < len(flags) - 1:
            time.sleep(1)
    return sent


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
def print_summary(flags: list[dict]) -> None:
    counts: dict[str, int] = {}
    for f in flags:
        counts[f["kind"]] = counts.get(f["kind"], 0) + 1
    if not flags:
        print("Lint clean — 0 flags.")
        return
    print(f"Lint summary — {len(flags)} total flag(s)")
    for kind in (
        "misplaced",
        "exclusion",
        "level-mismatch",
        "route-confidence",
        "sensitivity-review",
        "shadowed-source",
        "classification",
    ):
        if kind in counts:
            print(f"  {kind:16s} {counts[kind]}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--telegram", action="store_true",
                        help="Send each flag as a Telegram message.")
    parser.add_argument("--slack", action="store_true",
                        help="Mirror output to Slack.")
    parser.add_argument("--summary", action="store_true",
                        help="Print summary to stdout (default).")
    args = parser.parse_args()

    if not LINT_REPORT.exists():
        print(f"[lint_notify] no report at {LINT_REPORT.relative_to(KB_ROOT)}",
              file=sys.stderr)
        return 0

    text = LINT_REPORT.read_text(encoding="utf-8")
    flags = parse_lint_report(text)

    if args.telegram:
        sent = deliver_telegram(flags)
        print(f"[lint_notify] telegram: sent {sent}/{len(flags)} flag message(s)")
        # Mirror to Slack (only when --slack flag passed)
        if args.slack:
            if flags:
                slack_text = "\n\n".join(format_flag(f) for f in flags)
            else:
                slack_text = "✅ Lint clean — no flags"
            if _slack.send(slack_text):
                print("[lint_notify] slack: sent")
            else:
                print("[lint_notify] slack: failed", file=sys.stderr)
        return 0

    # Default: summary
    print_summary(flags)
    return 0


if __name__ == "__main__":
    sys.exit(main())
