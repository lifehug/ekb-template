#!/usr/bin/env python3
"""Re-judge all pending escalations using the updated source-aware judge.

For each pending file:
1. Read the live version (OLD) and pending version (NEW)
2. Extract source paths from the pending file's frontmatter
3. Run the new judge with merge_source_paths
4. If accept → promote pending to live, clear ledger flag
5. If still escalate/reject → leave in pending, report why

Usage:
    python3 scripts/rejudge_pending.py              # dry-run (default)
    python3 scripts/rejudge_pending.py --apply       # actually promote accepted pages
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
KB_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

import compile_judge  # noqa: E402
from compile_llm import CostMeter  # noqa: E402
from compile_state import Ledger  # noqa: E402
import wiki_warnings  # noqa: E402

PENDING_DIR = KB_ROOT / "state" / "pending"
LEDGER_PATH = KB_ROOT / "state" / "compile-ledger.json"

FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
FM_SOURCES_RE = re.compile(r'^\s*-\s*"(.+?)"', re.MULTILINE)


def _extract_sources_from_frontmatter(text: str) -> list[str]:
    """Pull source paths from the frontmatter sources: list."""
    m = FRONTMATTER_RE.match(text or "")
    if not m:
        return []
    fm = m.group(1)
    # Find the sources: block
    in_sources = False
    sources = []
    for line in fm.splitlines():
        if line.strip().startswith("sources:"):
            in_sources = True
            continue
        if in_sources:
            sm = re.match(r'^\s+-\s+"(.+?)"', line)
            if sm:
                sources.append(sm.group(1))
            elif line.strip() and not line.strip().startswith("-"):
                break  # end of sources list
    return sources


def _page_type(rel: str) -> str:
    """Infer page type from path."""
    if "compliance" in rel:
        return "compliance"
    if "legal" in rel:
        return "legal"
    if "executive" in rel or "teams/ceo" in rel:
        return "executive"
    if "concepts" in rel:
        return "concept"
    if "markets" in rel:
        return "market"
    if "theses" in rel:
        return "thesis"
    if "companies" in rel:
        return "company"
    if "people" in rel:
        return "person"
    return "wiki"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true",
                        help="Actually promote accepted pages (default: dry-run)")
    parser.add_argument("--budget-usd", type=float, default=2.0,
                        help="Budget cap (default $2)")
    args = parser.parse_args()

    meter = CostMeter(budget_usd=args.budget_usd, label="rejudge")
    ledger = Ledger.load(LEDGER_PATH)

    pending_files = sorted(PENDING_DIR.rglob("*.md"))
    print(f"Found {len(pending_files)} pending escalations\n")

    results = {"accept": [], "reject": [], "escalate": [], "error": []}

    for pending_path in pending_files:
        rel = str(pending_path.relative_to(PENDING_DIR))
        live_path = KB_ROOT / rel

        if not live_path.exists():
            # New page (no live version) — should auto-accept
            old_text = ""
        else:
            old_text = live_path.read_text(encoding="utf-8")

        new_text = pending_path.read_text(encoding="utf-8")
        source_paths = _extract_sources_from_frontmatter(new_text)
        ptype = _page_type(rel)

        try:
            verdict, reason = compile_judge.judge(
                old_text, new_text, ptype,
                meter=meter, merge_source_paths=source_paths)
        except Exception as e:
            print(f"  ❌ {rel}: error — {e}")
            results["error"].append(rel)
            continue

        icon = {"accept": "✅", "reject": "🔴", "escalate": "🟡"}.get(verdict, "❓")
        print(f"  {icon} {rel}: {verdict}")
        if verdict != "accept":
            print(f"     → {reason}")

        results[verdict].append(rel)

        if verdict == "accept" and args.apply:
            # Promote: move pending → live, clear ledger flag
            live_path.parent.mkdir(parents=True, exist_ok=True)
            live_path.write_text(new_text, encoding="utf-8")
            pending_path.unlink()
            ledger.clear_flags(rel, prefix="judge_escalated")
            ledger.mark_page_maintained(rel)
            wiki_warnings.resolve_judge_escalation(
                rel, resolution="accepted by rejudge", kb_root=KB_ROOT)

    if args.apply:
        ledger.save()

    print(f"\n{'='*60}")
    print(f"Results: {len(results['accept'])} accept, "
          f"{len(results['escalate'])} escalate, "
          f"{len(results['reject'])} reject, "
          f"{len(results['error'])} error")
    print(f"Cost: {meter.summary()}")
    if not args.apply:
        print(f"\nDry-run — no files changed. Run with --apply to promote accepted pages.")


if __name__ == "__main__":
    main()
