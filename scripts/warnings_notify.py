#!/usr/bin/env python3
"""Single consolidated warnings digest for Telegram.

Collapses the per-item notification flood (lint flags, judge escalations,
contradictions) into ONE count summary, e.g.

    🔔 KB warnings digest (2026-06-24)
    Lint: 12  (4 misplaced · 3 exclusion · 5 route)
    Citations: 2
    Trust: 3
    Escalations: 2 · Contradictions: 1
    → Review Hub: https://…/#review/lint

Sources (no new counting logic — reuses existing aggregators):
  - state/wiki-warnings.json via wiki_warnings.open_warnings()
    (every linter + compile escalation writes here)
  - wiki/log.md contradictions via judge_notify.load_contradictions()

Telegram-only. This digest never posts to Slack — only /kb-synth does.

Usage:
  python3 warnings_notify.py             # print digest to stdout
  python3 warnings_notify.py --telegram  # send one Telegram message
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

KB_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KB_ROOT))

import scripts.wiki_warnings as wiki_warnings  # noqa: E402
from lib.notify_links import hub_url  # noqa: E402
# Reuse the Telegram POST + token loader rather than re-implementing them.
from scripts.compile_notify import _get_bot_token, _send_telegram  # noqa: E402
from scripts.judge_notify import load_contradictions  # noqa: E402


# Map each warning's source → the user-facing category. Lint and classification
# both surface as "Lint"; everything in the ledger that isn't a known linter or
# escalation falls into "Other" so nothing is silently dropped.
_SOURCE_CATEGORY = {
    "lint_placement": "Lint",
    "lint_classify": "Lint",
    "lint_citations": "Citations",
    "lint_trust": "Trust",
    "wiki_compile": "Escalations",
}

# Pretty labels for the per-kind sub-breakdown on the Lint line.
_LINT_KIND_LABEL = {
    "misplaced": "misplaced",
    "exclusion_hit": "exclusion",
    "level_mismatch": "level-mismatch",
    "classification_mismatch": "classification",
}


def _lint_kind_label(kind: str) -> str:
    if kind in _LINT_KIND_LABEL:
        return _LINT_KIND_LABEL[kind]
    # route_confidence, route_review, sensitivity_review, shadowed_source, … all
    # roll up under "route" — they're route-placement review flags.
    return "route"


def collect() -> dict:
    """Return {category: count}, a Lint sub-breakdown, and contradictions count."""
    cats: dict[str, int] = {}
    lint_kinds: dict[str, int] = {}
    for rec in wiki_warnings.open_warnings():
        source = str(rec.get("source") or "")
        kind = str(rec.get("kind") or "")
        category = _SOURCE_CATEGORY.get(source, "Other")
        cats[category] = cats.get(category, 0) + 1
        if category == "Lint":
            label = _lint_kind_label(kind)
            lint_kinds[label] = lint_kinds.get(label, 0) + 1
    return {
        "cats": cats,
        "lint_kinds": lint_kinds,
        "contradictions": len(load_contradictions()),
    }


def format_digest(data: dict) -> str:
    cats = data["cats"]
    lint_kinds = data["lint_kinds"]
    contradictions = data["contradictions"]
    today = datetime.now().strftime("%Y-%m-%d")

    total = sum(cats.values()) + contradictions
    if total == 0:
        return f"✅ KB clean — no open warnings ({today})"

    lines = [f"🔔 KB warnings digest ({today})"]

    # Lint (with sub-breakdown)
    if cats.get("Lint"):
        detail = " · ".join(
            f"{n} {label}" for label, n in sorted(lint_kinds.items(), key=lambda x: -x[1])
        )
        suffix = f"  ({detail})" if detail else ""
        lines.append(f"Lint: {cats['Lint']}{suffix}")

    if cats.get("Citations"):
        lines.append(f"Citations: {cats['Citations']}")
    if cats.get("Trust"):
        lines.append(f"Trust: {cats['Trust']}")

    # Escalations + contradictions share a line
    esc = cats.get("Escalations", 0)
    if esc or contradictions:
        parts = []
        if esc:
            parts.append(f"Escalations: {esc}")
        if contradictions:
            parts.append(f"Contradictions: {contradictions}")
        lines.append(" · ".join(parts))

    if cats.get("Other"):
        lines.append(f"Other: {cats['Other']}")

    lines.append(f"→ Review Hub: {hub_url('lint')}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--telegram", action="store_true",
                        help="Send the digest as one Telegram message.")
    args = parser.parse_args()

    digest = format_digest(collect())

    if args.telegram:
        token = _get_bot_token()
        if not token:
            print("[warnings_notify] no Telegram bot token — skipping", file=sys.stderr)
            return 0
        ok = _send_telegram(token, digest)
        print(f"[warnings_notify] telegram: {'sent' if ok else 'failed'}")
    else:
        print(digest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
