#!/usr/bin/env python3
"""Warm the evidence-capsule cache AND quantify the token reduction.

Capsules generate lazily during compile/ingest; this pre-generates them for the
whole compile source space in one budgeted, concurrent pass, then reports how
much smaller the capsule representation is than the full source bodies — the
headline "how much does compile shrink?" number.

Idempotent: a source whose capsule is already cached (same sha256 + schema) is a
no-op LLM-wise but is still measured for the reduction report.

    python3 scripts/warm_capsules.py                      # default $5, 8 workers
    python3 scripts/warm_capsules.py --budget-usd 30
    python3 scripts/warm_capsules.py --workers 12
    python3 scripts/warm_capsules.py --report-only        # measure cached only, no LLM
    python3 scripts/warm_capsules.py --limit 50           # smoke test

Capsules land in state/capsules/ (git-tracked) — commit with `./kb commit`.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import compile_llm  # noqa: E402
import capsule  # noqa: E402
from compile_llm import BudgetExceeded  # noqa: E402
import wiki_compile  # noqa: E402


def _toks(chars: int) -> int:
    return chars // 4  # rough chars→tokens, consistent both sides


def _measure(s: dict, meter, report_only: bool) -> dict:
    """Generate (or read) one capsule and measure full vs capsule injection size."""
    rel, sha = s.get("path", ""), s.get("sha256", "")
    full_chars = len(json.dumps(s, default=str))  # full source dict (incl. body)
    cached = capsule._read_cache(rel, sha) is not None
    if report_only and not cached:
        return {"skip": True, "full": full_chars}
    cap = capsule.capsule(s, meter)
    cap_chars = len(json.dumps(capsule.render_capsule(cap), default=str))
    return {"full": full_chars, "cap": cap_chars,
            "cached": cached, "degraded": bool(cap.get("degraded"))}


def main() -> int:
    ap = argparse.ArgumentParser(description="Warm + measure the capsule cache.")
    ap.add_argument("--budget-usd", type=float, default=5.0,
                    help="Hard dollar cap (circuit breaker). Default $5.")
    ap.add_argument("--workers", type=int, default=8, help="Concurrent capsule calls.")
    ap.add_argument("--limit", type=int, default=0, help="Cap sources processed (0=all).")
    ap.add_argument("--report-only", action="store_true",
                    help="Measure already-cached capsules only; generate nothing.")
    args = ap.parse_args()

    sources = wiki_compile.collect_raw_sources(compile_input_only=True)
    if args.limit:
        sources = sources[: args.limit]

    meter = compile_llm.CostMeter(budget_usd=args.budget_usd, label="warm-capsules")
    full_tot = cap_tot = measured = generated = degraded = skipped = 0
    stopped = False

    def run(s):
        return _measure(s, meter, args.report_only)

    with cf.ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        futs = {ex.submit(run, s): s for s in sources}
        for i, fut in enumerate(cf.as_completed(futs), 1):
            try:
                r = fut.result()
            except BudgetExceeded:
                stopped = True
                continue
            except Exception as e:
                print(f"[warm] error: {e}", file=sys.stderr)
                continue
            if r.get("skip"):
                skipped += 1
                continue
            measured += 1
            full_tot += r["full"]
            cap_tot += r["cap"]
            if not r["cached"]:
                generated += 1
            if r.get("degraded"):
                degraded += 1
            if generated and generated % 50 == 0 and not r["cached"]:
                print(f"[warm] {generated} generated · {meter.summary()}")

    if stopped:
        print(f"\n[warm] budget cap (${args.budget_usd:.2f}) reached — rest stays "
              f"uncached; compile/ingest will warm it. {meter.summary()}")

    pct = round(100 * (full_tot - cap_tot) / full_tot) if full_tot else 0
    print("\n" + "=" * 64)
    print(f"Capsule reduction over {measured} measured sources"
          + (f" ({skipped} uncached, skipped in report-only)" if skipped else ""))
    print(f"  full source dicts : {full_tot:>12,} chars  (~{_toks(full_tot):,} tok)")
    print(f"  capsules          : {cap_tot:>12,} chars  (~{_toks(cap_tot):,} tok)")
    print(f"  REDUCTION         : {pct}%  ({_toks(full_tot - cap_tot):,} tok saved if "
          f"compile read capsules for all)")
    print(f"  generated this run: {generated} ({degraded} degraded) · spend {meter.summary()}")
    print("=" * 64)
    print("Capsules are git-tracked under state/capsules/ — `./kb commit` to share.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
