#!/usr/bin/env python3
"""Deliver judge escalations and extraction contradictions via Telegram.

Reads two sources:
  1. state/compile-ledger.json  — pages with open `judge_escalated:` flags
  2. wiki/log.md                — contradictions from the most recent compile entry

Usage:
  python3 judge_notify.py            # print summary to stdout
  python3 judge_notify.py --telegram # send each item as a Telegram message
  python3 judge_notify.py --since-hours N  # only escalations flagged in last N hours (default 26)

Telegram delivery is best-effort: exceptions are caught and logged, never raised.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

KB_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KB_ROOT))
from lib.notify_links import page_title, page_url  # noqa: E402

LEDGER_PATH = KB_ROOT / "state" / "compile-ledger.json"
NOTIFY_STATE_PATH = KB_ROOT / "state" / "judge-notify-sent.json"
WIKI_LOG = KB_ROOT / "wiki" / "log.md"

# Destination chat for pipeline notifications — set EKB_TELEGRAM_CHAT_ID in .env
TELEGRAM_CHAT_ID = os.environ.get("EKB_TELEGRAM_CHAT_ID", "")


# ---------------------------------------------------------------------------
# Source 1: judge escalations from ledger
# ---------------------------------------------------------------------------
def load_escalations(since_hours: int = 26) -> list[dict]:
    """Return pages with open judge_escalated: flags, optionally filtered by age."""
    if not LEDGER_PATH.exists():
        return []
    try:
        data = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []

    cutoff = datetime.now(timezone.utc) - timedelta(hours=since_hours) if since_hours else None
    results = []
    for page_path, rec in data.get("pages", {}).items():
        flags = [f for f in rec.get("flags", []) if f.startswith("judge_escalated:")]
        if not flags:
            continue
        # Age filter: use last_maintained timestamp if available
        if cutoff:
            ts_str = rec.get("last_maintained") or rec.get("last_compiled") or ""
            if ts_str:
                try:
                    ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                    if ts < cutoff:
                        continue
                except ValueError:
                    pass  # keep if we can't parse
        for flag in flags:
            reason = flag.removeprefix("judge_escalated:").strip()
            results.append({"page": page_path, "reason": reason})
    return results


# ---------------------------------------------------------------------------
# Source 2: contradictions from the last compile entry in wiki/log.md
# ---------------------------------------------------------------------------
def load_contradictions() -> list[dict]:
    """Parse the most recent compile log entry and return its contradictions."""
    if not WIKI_LOG.exists():
        return []
    text = WIKI_LOG.read_text(encoding="utf-8")

    # Split into per-compile sections; last non-lint section is the most recent compile
    sections = re.split(r"(?=^## \[)", text, flags=re.MULTILINE)
    compile_sections = [s for s in sections if re.match(r"## \[\d{4}-\d{2}-\d{2}\] Wiki compile", s)]
    if not compile_sections:
        return []

    last = compile_sections[-1]
    contradictions = []
    in_block = False
    for line in last.splitlines():
        if re.match(r"- Contradictions flagged \(\d+\):", line):
            in_block = True
            continue
        if in_block:
            m = re.match(r"\s+- (.+?):\s+(.+)$", line)
            if m:
                contradictions.append({"entity": m.group(1), "description": m.group(2)})
            elif line.startswith("- ") or line.startswith("##"):
                break  # end of contradiction block
    return contradictions


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------
def _entity_page_path(entity: str) -> str | None:
    """Best-effort: find a wiki entity page whose filename matches `entity`.

    Entity filenames are inconsistently cased (acme-bank.md, Northwind.md), so match
    case-insensitively on the slugified name. Returns a repo-relative path or None.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", entity.strip().lower()).strip("-")
    if not slug:
        return None
    entities_dir = KB_ROOT / "wiki" / "entities"
    if not entities_dir.is_dir():
        return None
    for p in entities_dir.rglob("*.md"):
        if p.stem.lower() == slug:
            return p.relative_to(KB_ROOT).as_posix()
    return None


def format_escalation(item: dict) -> str:
    # Title + clickable link lead; the page shows the diff highlights and the
    # 💬 reason popovers. Keep the short reason inline as a teaser.
    return (
        f"⚠️ Judge Escalation — {page_title(item['page'])}\n"
        f"{page_url(item['page'])}\n"
        f"Reason: {item['reason']}"
    )


def format_contradiction(item: dict) -> str:
    lines = [f"🔀 Contradiction Flagged — {item['entity']}"]
    page_path = _entity_page_path(item["entity"])
    if page_path:
        lines.append(page_url(page_path))
    lines.append(item["description"])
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


def _send_telegram(token: str, text: str, reply_markup: dict | None = None) -> bool:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    params: dict = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "disable_web_page_preview": "true",
    }
    if reply_markup:
        params["reply_markup"] = json.dumps(reply_markup)
    payload = urllib.parse.urlencode(params).encode()
    try:
        req = urllib.request.Request(url, data=payload)
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read())
            return bool(result.get("ok"))
    except Exception as e:
        print(f"[judge_notify] telegram send failed: {e}", file=sys.stderr)
        return False


def _escalation_buttons(page: str) -> dict:
    """Inline keyboard with Accept / Reject buttons for an escalation."""
    from lib.notify_links import page_id
    slug = page_id(page)
    # callback_data limit is 64 bytes — slug is always well within that.
    return {
        "inline_keyboard": [[
            {"text": "✅ Accept", "callback_data": f"ekb:accept:{slug}"},
            {"text": "❌ Reject", "callback_data": f"ekb:reject:{slug}"},
        ]]
    }


# ---------------------------------------------------------------------------
# Sent-state: deduplicate across runs
# ---------------------------------------------------------------------------
def _item_key(item: dict) -> str:
    """Stable hash for an escalation or contradiction — same item = same key."""
    raw = json.dumps(item, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:20]


def _load_sent() -> dict:
    if not NOTIFY_STATE_PATH.exists():
        return {"sent": {}}
    try:
        return json.loads(NOTIFY_STATE_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"sent": {}}


def _save_sent(state: dict) -> None:
    NOTIFY_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    NOTIFY_STATE_PATH.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def _prune_sent(state: dict, all_escalations: list[dict], all_contradictions: list[dict]) -> None:
    """Remove keys whose flags are no longer open in the ledger (auto-cleanup)."""
    live_keys = {_item_key(i) for i in all_escalations + all_contradictions}
    state["sent"] = {k: v for k, v in state["sent"].items() if k in live_keys}


def deliver_telegram(escalations: list[dict], contradictions: list[dict]) -> int:
    """Send one Telegram message per item (legacy per-item mode)."""
    token = _get_bot_token()
    if not token:
        print("[judge_notify] no Telegram bot token — skipping", file=sys.stderr)
        return 0

    state = _load_sent()
    _prune_sent(state, escalations, contradictions)

    all_items = (
        [(format_escalation(e), e) for e in escalations]
        + [(format_contradiction(c), c) for c in contradictions]
    )

    # Only send items not already sent
    new_items = [(text, item) for text, item in all_items
                 if _item_key(item) not in state["sent"]]

    if not new_items:
        total = len(all_items)
        print(f"[judge_notify] all {total} item(s) already sent — skipping")
        return 0

    sent = 0
    now = datetime.now(timezone.utc).isoformat()
    for i, (text, item) in enumerate(new_items):
        # Add accept/reject buttons to escalations (not contradictions)
        markup = _escalation_buttons(item["page"]) if "page" in item and "reason" in item else None
        if _send_telegram(token, text, reply_markup=markup):
            state["sent"][_item_key(item)] = now
            sent += 1
        if i < len(new_items) - 1:
            time.sleep(1)

    _save_sent(state)
    return sent


def deliver_telegram_summary(escalations: list[dict], contradictions: list[dict]) -> int:
    """Send a single consolidated Telegram summary message."""
    token = _get_bot_token()
    if not token:
        print("[judge_notify] no Telegram bot token — skipping", file=sys.stderr)
        return 0

    state = _load_sent()
    _prune_sent(state, escalations, contradictions)

    all_items = escalations + contradictions
    new_items = [item for item in all_items if _item_key(item) not in state["sent"]]

    if not new_items:
        print(f"[judge_notify] all {len(all_items)} item(s) already sent — skipping")
        return 0

    new_escalations = [i for i in new_items if "page" in i and "reason" in i]
    new_contradictions = [i for i in new_items if "entity" in i]

    lines = [f"\u26a0\ufe0f Judge Summary \u2014 {len(new_escalations)} escalation(s), {len(new_contradictions)} contradiction(s)"]

    if new_escalations:
        lines.append("")
        lines.append("Escalations:")
        for e in new_escalations:
            title = page_title(e["page"])
            reason_short = e["reason"][:120] + ("..." if len(e["reason"]) > 120 else "")
            url = page_url(e["page"])
            lines.append(f"\u2022 {title} \u2014 {reason_short}")
            if url:
                lines.append(f"  {url}")

    if new_contradictions:
        lines.append("")
        lines.append("Contradictions:")
        for c in new_contradictions:
            desc_short = c["description"][:120] + ("..." if len(c["description"]) > 120 else "")
            lines.append(f"\u2022 {c['entity']} \u2014 {desc_short}")

    text = "\n".join(lines)
    now = datetime.now(timezone.utc).isoformat()

    if _send_telegram(token, text):
        for item in new_items:
            state["sent"][_item_key(item)] = now
        _save_sent(state)
        return len(new_items)
    return 0


# ---------------------------------------------------------------------------
# Summary (stdout)
# ---------------------------------------------------------------------------
def print_summary(escalations: list[dict], contradictions: list[dict]) -> None:
    total = len(escalations) + len(contradictions)
    if total == 0:
        print("Judge clean — 0 escalations, 0 contradictions.")
        return
    print(f"Judge summary — {len(escalations)} escalation(s), {len(contradictions)} contradiction(s)")
    for e in escalations:
        print(f"  [escalation] {e['page']}: {e['reason']}")
    for c in contradictions:
        print(f"  [contradiction] {c['entity']}: {c['description'][:120]}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--telegram", action="store_true",
                        help="Send each item as an individual Telegram message (legacy).")
    parser.add_argument("--summary", action="store_true",
                        help="Send a single consolidated Telegram summary message.")
    parser.add_argument("--since-hours", type=int, default=26, metavar="N",
                        help="Only include escalations flagged in last N hours (0=all). Default 26.")
    args = parser.parse_args()

    escalations = load_escalations(since_hours=args.since_hours)
    contradictions = load_contradictions()

    if args.summary:
        total = len(escalations) + len(contradictions)
        sent = deliver_telegram_summary(escalations, contradictions)
        print(f"[judge_notify] telegram summary: sent {sent}/{total} new item(s)")
        return 0

    if args.telegram:
        total = len(escalations) + len(contradictions)
        sent = deliver_telegram(escalations, contradictions)
        print(f"[judge_notify] telegram: sent {sent}/{total} message(s)")
        return 0

    print_summary(escalations, contradictions)
    return 0


if __name__ == "__main__":
    sys.exit(main())
