#!/usr/bin/env python3
"""Analyze past scout briefings → suggest top engagement topics.

One-shot helper for seeding wiki/theses/social-engagement-topics.md.
Reads briefings from teams/cmo/docs/research/, extracts topic-tag frequencies
and aggregated metrics (likes/RTs/impressions) from the briefing bodies, then
prints a ranked draft top-10 to stdout for human review.

Not auto-run. Invoke manually:
  python3 scripts/seed_social_topics.py > /tmp/top10-draft.md
Then curate and commit to wiki/theses/social-engagement-topics.md.
"""
from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RESEARCH_DIR = REPO_ROOT / "teams" / "cmo" / "docs" / "research"

# Canonical topic lexicon — crude keyword-cluster mapping. Extend as briefings evolve.
TOPIC_KEYWORDS = {
    "cetes-tokenization": ["cetes", "tokenized cetes", "mexican sovereign"],
    "rwa-yield-onchain": ["rwa yield", "tokenized treasuries", "real yield", "t-bills onchain"],
    "stablecoin-regulation-latam": ["stablecoin regulation", "stablecoin bill", "genius act", "mica"],
    "non-usd-stablecoins": ["non-usd", "local currency crypto", "beyondusd", "mxne", "pyusd"],
    "institutional-custody": ["<custodian names>", "institutional custody", "tokenization"],
    "brazilian-yield-expansion": ["tesouro", "brazil fintech", "brazilian yield", "bcb"],
    "solana-rwa-ecosystem": ["solana rwa", "solana ecosystem", "solana tvl"],
    "defi-composability": ["defi yield", "yield vault", "morpho", "pendle", "aave"],
    "competitor-moves": ["<competitor names>", "tokenized treasuries"],
    "emerging-markets-finance": ["emerging markets", "dollarization", "remittance crypto", "unbanked"],
    "sovereign-debt-tokenization": ["sovereign debt", "government bonds", "tokenized treasuries", "bond issuance"],
    "korean-adoption": ["korea", "ktb", "<local partner>"],
    "european-yield": ["gilts", "eurob", "mica"],
}

METRIC_RE = re.compile(r"\*\*Metrics:\*\*\s*(\d+)\s*likes?,\s*(\d+)\s*(?:RTs?|reactions?|comments?),\s*(\d+)\s*impressions?")


def score_briefings() -> list[tuple[str, int, int]]:
    """Return [(topic_key, briefing_hits, engagement_score), ...] sorted by composite."""
    hits = Counter()
    engagement = defaultdict(int)
    if not RESEARCH_DIR.exists():
        return []
    for briefing in RESEARCH_DIR.glob("*.md"):
        text = briefing.read_text(errors="ignore").lower()
        brief_metrics = [int(m.group(1)) + int(m.group(2)) + int(m.group(3)) // 50
                         for m in METRIC_RE.finditer(briefing.read_text(errors="ignore"))]
        brief_total = sum(brief_metrics)
        for topic, keywords in TOPIC_KEYWORDS.items():
            if any(kw in text for kw in keywords):
                hits[topic] += 1
                engagement[topic] += brief_total
    # Composite score: frequency of appearance + log-ish of engagement
    scored = []
    for topic in TOPIC_KEYWORDS:
        f = hits[topic]
        e = engagement[topic]
        score = f * 100 + e  # briefing frequency dominates; engagement is tie-breaker
        scored.append((topic, f, e, score))
    scored.sort(key=lambda x: x[3], reverse=True)
    return [(t, f, e) for t, f, e, _ in scored]


def render_wiki(scored: list[tuple[str, int, int]]) -> str:
    top10 = scored[:10]
    today = Path(__file__).parent.parent.name  # placeholder
    lines = [
        "---",
        "type: analysis",
        "title: Top Social Engagement Topics",
        "last_updated: 2026-04-16",
        "curation: human (seeded from briefing analysis)",
        "---",
        "",
        "# Top Social Engagement Topics",
        "",
        "The XScout and LinkedIn Scout read this page to pick 2-3 topics at random per run.",
        "Topics are ranked by composite score: briefing frequency + embedded engagement metrics.",
        "",
        "**Edit this file directly** to reshape scout priorities. Scouts read the page on every run;",
        "changes take effect immediately.",
        "",
        "## Active Top 10",
        "",
    ]
    for i, (topic, freq, eng) in enumerate(top10, 1):
        lines.append(f"{i}. **{topic}** — appeared in {freq} past briefings (aggregate engagement: {eng:,})")
    lines.append("")
    lines.append("## Also Watching")
    lines.append("")
    for topic, freq, eng in scored[10:20]:
        lines.append(f"- {topic} ({freq} briefings, engagement: {eng:,})")
    lines.append("")
    lines.append("## Notes")
    lines.append("")
    lines.append("- Scouts pick 2-3 topics at random per run, with a gap rule to avoid picking the same topic twice in a row.")
    lines.append("- If this file is missing or malformed, scouts fall back to `teams/cmo/skills/<scout>/scout-topics.yaml`.")
    lines.append("- Future: an engagement feedback loop will re-rank automatically based on post performance. See `~/Desktop/engagement-feedback-loop-spec.md`.")
    return "\n".join(lines) + "\n"


def main() -> int:
    scored = score_briefings()
    if not scored:
        print("No briefings found in teams/cmo/docs/research/. Run migrate_scout_briefings.py first.", file=sys.stderr)
        return 1
    print(render_wiki(scored))
    return 0


if __name__ == "__main__":
    sys.exit(main())
