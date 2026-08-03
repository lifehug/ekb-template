#!/usr/bin/env python3
"""upgrade — raise low-trust wiki pages by hunting corroborating sources.

Research Engine Contract v1 (config/research-contract.md). A STANDING engine:
each run walks the lowest-trust, highest-importance wiki pages, and for each
hunts corroborating evidence (QMD first, then a live web pass via the model
router `search` role). It DEPOSITS what it finds (raw context + a per-page
corroboration brief) into shared/research/ via lib/deposit.py.

It does NOT edit wiki pages or set trust directly. The deposited sources are
QMD-indexed and feed the next wiki compile, which cites them and lets
scripts/page_trust.py recompute the page's trust_level upward. Trust rises
through the normal merge + accept-only-if-better path — no bypass.

Candidates are the same "high-value but low-trust" pages scripts/lint_trust.py
flags, extended to all low/medium-trust pages, importance-ranked.

    python3 scripts/upgrade.py                 # dry-run, top candidates
    python3 scripts/upgrade.py --apply          # deposit for real
    python3 scripts/upgrade.py --auto --limit 3 # cron: bounded nightly batch
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
KB_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(KB_ROOT))

import page_trust  # noqa: E402
import lint_trust  # noqa: E402
import research  # noqa: E402 — reuse qmd_query
from lib.deposit import deposit_raw, deposit_brief, DepositError  # noqa: E402

ENGINE = "upgrade"

_IMPORTANCE = {"thesis": 3, "market": 2}  # base by type; +2 if lint_trust flags it
_TRUST_RANK = {"low": 0, "medium": 1}


def candidates(limit: int) -> list[dict]:
    """Low/medium-trust wiki pages, importance-ranked (low + high-value first)."""
    out = []
    for tree in page_trust._WIKI_TREES(KB_ROOT):
        for f in sorted(tree.rglob("*.md")):
            if f.name in page_trust.REPORT_FILES:
                continue
            fm = page_trust._read_frontmatter(f.read_text(encoding="utf-8", errors="ignore"))
            level = str(fm.get("trust_level", "")).lower()
            if level not in _TRUST_RANK:
                continue
            high_value = lint_trust.importance_reason(fm)
            importance = _IMPORTANCE.get(str(fm.get("type", "")).lower(), 1)
            if high_value:
                importance += 2
            out.append({
                "rel": str(f.relative_to(KB_ROOT)),
                "title": fm.get("title") or f.stem.replace("-", " "),
                "level": level,
                "reason": high_value or "low-trust page",
                "rationale": fm.get("trust_rationale", ""),
                "rank": (importance, -_TRUST_RANK[level]),  # higher importance, low before medium
            })
    out.sort(key=lambda c: c["rank"], reverse=True)
    return out[:limit]


def _web_corroborate(question: str, slug: str, apply: bool) -> dict | None:
    """Live web pass via the model router `search` role; deposits raw under upgrade."""
    try:
        from model_router import get_client_and_model_safe, chat as router_chat
        client, model = get_client_and_model_safe("search")
        if client is None:
            return None
        prompt = ("You are a research assistant with live web search. Find AUTHORITATIVE, "
                  "citable public sources (regulators, official filings, primary docs, "
                  "reputable press) that corroborate or correct the claims below. List each "
                  "source with its URL and what it confirms. If you cannot corroborate a "
                  "claim, say so explicitly.")
        text = router_chat(
            client, model,
            [{"role": "system", "content": prompt}, {"role": "user", "content": question}],
            max_tokens=3000, temperature=0.2,
        ).strip()
    except Exception as e:
        print(f"  web pass failed: {e}")
        return None
    if not text:
        return None
    raw_path = deposit_raw(
        f"# Corroboration web search\n\n{question}\n\n---\n\n{text}\n",
        engine=ENGINE, source="web",
        source_ref=f"live-search ({model})", slug=f"{slug}-corroboration",
        dry_run=not apply,
    )
    return {"model": model, "content": text, "raw": str(raw_path)}


def corroborate_page(cand: dict, apply: bool) -> Path | None:
    """Hunt corroboration for one page and deposit a brief. Returns brief path or None."""
    slug = Path(cand["rel"]).stem
    title = cand["title"]
    question = (f"Corroborate the key claims on the Etherfuse wiki page '{title}' "
                f"({cand['rel']}). Current trust is {cand['level']} — {cand['rationale']}. "
                f"Find authoritative sources that would let these claims be stated as fact.")

    kb_ctx = research.qmd_query(question, n=6)
    web = _web_corroborate(question, slug, apply)
    if not web and "no results" in (kb_ctx or "").lower():
        print(f"  {cand['rel']}: no corroboration found")
        return None

    body_parts = [
        f"Corroboration pass for **[{title}]({cand['rel']})** "
        f"(trust: {cand['level']} — {cand['reason']}).\n",
        f"**Why it reads low:** {cand['rationale']}\n" if cand["rationale"] else "",
        "## Existing KB corroboration (QMD)\n\n" + (kb_ctx or "_none_") + "\n",
    ]
    sources = [{"label": "QMD KB search", "ref": f"qmd: {cand['rel']}"}]
    if web:
        body_parts.append("## Web corroboration\n\n" + web["content"] + "\n")
        sources.append({"label": f"Web search ({web['model']})", "ref": web["raw"]})
    body_parts.append("\n_Deposited by the `upgrade` engine; the next compile folds "
                      "corroborated sources into the page and trust recomputes._")

    try:
        return deposit_brief(
            "\n".join(p for p in body_parts if p),
            engine=ENGINE, slug=f"upgrade-{slug}",
            title=f"Trust upgrade — {title}",
            sources=sources, related=[cand["rel"]],
            triggered_by="cron" if not apply else "manual",
            draft=web is None,  # no web pass → mark draft (reported trust)
            dry_run=not apply,
        )
    except DepositError as e:
        print(f"  deposit refused for {cand['rel']}: {e}")
        return None


def run(apply: bool = False, limit: int = 5) -> int:
    cands = candidates(limit)
    print(f"[upgrade] {len(cands)} candidate page(s) (limit {limit}):")
    deposited = 0
    for c in cands:
        print(f"  • {c['level']:6} {c['rel']}  ({c['reason']})")
    for c in cands:
        path = corroborate_page(c, apply)
        if path:
            deposited += 1
            print(f"    {'deposited' if apply else 'would deposit'}: {path}")
    print(f"\n[upgrade] {'deposited' if apply else 'would deposit'} {deposited} brief(s). "
          f"{'' if apply else 'Dry-run — use --apply (or --auto) to write.'}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true", help="write deposits (default: dry-run)")
    ap.add_argument("--auto", action="store_true", help="cron mode: apply, no prompts")
    ap.add_argument("--limit", type=int, default=5, help="max pages per run (default 5)")
    args = ap.parse_args()
    return run(apply=args.apply or args.auto, limit=args.limit)


if __name__ == "__main__":
    raise SystemExit(main())
