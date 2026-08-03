#!/usr/bin/env python3
"""EKB Synthesize — its own pipeline stage (Ingest → Lint → Compile → Synthesize → Deploy).

Runs AI-driven cross-corpus connection-finding as budgeted NEIGHBORHOOD PROBES
instead of the old single 300K-truncated mega-prompt that hid behind compile:

  1. Pick a neighborhood — a company page + its [[wiki-linked]] pages + the
     raw sources that feed them (ledger reverse index + term match). A few
     hundred KB, comfortably one context window.
  2. Ask the synthesis model (Opus, adaptive thinking, steered by
     config/MISSION.md + config/COMPANY.md) for non-obvious connections
     WITHIN that slice that no single page states.
  3. Dedupe against prior findings via claim hashes in the ledger; write only
     genuinely new pages to teams/ai/synthesis/ (ai tier — CEO+CFO only).
  4. Repeat until the --budget-usd cap (default $4) is spent.

Probes prioritize neighborhoods with fresh compile output since their last
visit, with an ε-random slice so coverage spreads across the whole graph over
weeks. Synthesis is downstream of compile: schedule cron/synth.sh after the
nightly delta + walk. Pausing this stage never affects wiki freshness.

Usage:
    python3 scripts/synthesize.py                    # probe until budget spent
    python3 scripts/synthesize.py --probes 2         # cap probe count
    python3 scripts/synthesize.py --entity canton    # probe one neighborhood
    python3 scripts/synthesize.py --dry-run

``--scope all`` (whole-corpus backstop) is deliberately deferred — see
docs/compile-architecture.md.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from datetime import datetime
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
KB_ROOT = SCRIPT_DIR.parent

sys.path.insert(0, str(SCRIPT_DIR))
import compile_llm  # noqa: E402
from compile_llm import BudgetExceeded  # noqa: E402
from compile_state import Ledger, claim_hash  # noqa: E402
import wiki_compile as wc  # noqa: E402  (paths, corpus helpers, steering)

# Synthesis output lives in the private teams/ai repo (ai tier — CEO+CFO only),
# never in the general wiki/. Its own index + log keep titles out of general.
AI_DIR = KB_ROOT / "teams" / "ai"
SYNTHESIS_DIR = AI_DIR / "synthesis"
SYNTHESIS_INDEX = SYNTHESIS_DIR / "index.md"
SYNTHESIS_LOG = SYNTHESIS_DIR / "log.md"

LEDGER_PATH = KB_ROOT / "state" / "compile-ledger.json"

WIKILINK_RE = re.compile(r"\[\[([a-zA-Z0-9-]+)\]\]")


def log(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


METER = compile_llm.CostMeter()


# ---------------------------------------------------------------------------
# Corpus
# ---------------------------------------------------------------------------
def collect_all_seeing(sources: list[dict]) -> list[dict]:
    """The synthesis corpus is all-seeing: raw sources + compiled wiki trees.
    Raw private CFO/CEO content already arrives via collect_raw_sources()
    (lib/sources.py includes private nested repos when cloned); only the
    compiled wiki trees are extra, since wiki/ dirs are excluded as sources.
    Output goes to the ai tier, so this is safe."""
    corpus = [{"path": s["path"], "source_trust": s.get("source_trust", ""),
               "content": s.get("content", "")} for s in sources]
    seen = {s["path"] for s in corpus}

    extra_roots = [wc.WIKI_DIR]
    if wc._CFO_GIT.exists():
        extra_roots.append(KB_ROOT / "teams" / "cfo" / "wiki")
    if wc._CEO_GIT.exists():
        extra_roots.append(KB_ROOT / "teams" / "ceo" / "wiki")

    for root in extra_roots:
        for item in wc._gather_md(root):
            if item["path"] in seen:
                continue
            seen.add(item["path"])
            corpus.append(item)

    log(f"  Synthesis corpus: {len(corpus)} documents (raw + wiki + private tiers)")
    return corpus


def _page_doc(page_path: Path) -> dict | None:
    try:
        text = page_path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None
    return {"path": str(page_path.relative_to(KB_ROOT)), "content": text[:8000]}


def build_neighborhood(center: Path, corpus: list[dict], ledger: Ledger,
                       max_related: int = 12, cap_chars: int = 250_000) -> list[dict]:
    """Center page + its wiki-linked pages + raw sources that feed or mention
    them. Bounded so one probe is always a single model call."""
    docs: list[dict] = []
    seen: set = set()

    def _add(doc):
        if doc and doc["path"] not in seen:
            seen.add(doc["path"])
            docs.append(doc)

    _add(_page_doc(center))
    text = center.read_text(encoding="utf-8", errors="replace")

    # Related compiled pages via [[wiki-links]]
    links = WIKILINK_RE.findall(text)[:max_related]
    for slug in links:
        for d in (wc.COMPANIES_DIR, wc.CONCEPTS_DIR, wc.MARKETS_DIR,
                  wc.PEOPLE_DIR, wc.THESES_DIR):
            p = d / f"{slug}.md"
            if p.exists():
                _add(_page_doc(p))
                break

    # Raw sources: reverse index + term match against the all-seeing corpus
    rel = str(center.relative_to(KB_ROOT))
    fed = set(ledger.sources_feeding(rel))
    fm = wc._parse_frontmatter(text)
    terms = wc._market_terms(center.stem, fm)
    for doc in corpus:
        if doc["path"] in seen:
            continue
        hay = (doc["path"] + " " + doc.get("content", "")[:1500]).lower()
        if doc["path"] in fed or any(t in hay for t in terms):
            _add(doc)

    # Enforce the cap by dropping the least-relevant tail (term matches come
    # after center + linked pages, so trimming the end is the right order).
    total = 0
    bounded = []
    for d in docs:
        size = len(json.dumps(d, default=str))
        if total + size > cap_chars and bounded:
            break
        bounded.append(d)
        total += size
    return bounded


# ---------------------------------------------------------------------------
# Probe prompt
# ---------------------------------------------------------------------------
PROBE_SYSTEM = """You are the Etherfuse synthesis engine, examining ONE NEIGHBORHOOD of the knowledge graph: a focal entity, its related wiki pages, and the raw sources behind them. Your job is to surface meaningful, NON-OBVIOUS connections within this slice — patterns, risks, and opportunities that span MULTIPLE sources and that no single page already states.

You are steered by two documents provided below: the KB MISSION (how to synthesize) and the COMPANY goals (what Etherfuse is trying to achieve). Judge "meaningful" against the COMPANY goals: prioritize connections that accelerate revenue, open or deepen the biggest and fastest-converting markets, surface easy wins, identify institutional partners, increase product/asset usage, or reveal where we can out-compete. Rank by impact × speed × ease.

You are also given EXISTING FINDINGS (titles + theses already written). Do NOT restate or lightly rephrase any of them — return only genuinely new connections. Returning zero pages is a perfectly good outcome; few high-quality syntheses beat many shallow ones.

Rules:
- Every claim must carry an inline citation to its source path in square brackets, e.g. [shared/partners/foo.md] or [teams/cfo/legal/...]. Traceability is mandatory.
- Be concrete and decision-useful. No filler, no hedging boilerplate.

Return ONLY valid JSON, no prose, no code fences:
{
  "pages": [
    {
      "slug": "lowercase-hyphenated",
      "title": "Short title",
      "thesis": "One-sentence claim.",
      "confidence": "high | medium | low",
      "body": "Markdown body with the argument, the connected sources, and inline [citations]."
    }
  ],
  "notes": "optional one-line meta note"
}
If there is nothing genuinely new to synthesize here, return {"pages": [], "notes": "..."}."""


def _existing_findings() -> list[dict]:
    out = []
    if not SYNTHESIS_DIR.exists():
        return out
    for p in sorted(SYNTHESIS_DIR.glob("*.md")):
        if p.name in ("index.md", "log.md"):
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"^> (.+)$", text, re.MULTILINE)
        out.append({"slug": p.stem, "thesis": m.group(1).strip() if m else ""})
    return out


def run_probe(center: Path, corpus: list[dict], ledger: Ledger, steering: str,
              today: str, dry_run: bool) -> int:
    """One neighborhood probe. Returns number of new pages written."""
    METER.check()
    neighborhood = build_neighborhood(center, corpus, ledger)
    findings = _existing_findings()
    log(f"  Probe {center.stem}: {len(neighborhood)} docs, "
        f"{len(findings)} prior findings")

    payload = (
        steering
        + "\n\n=== EXISTING FINDINGS (do not restate) ===\n"
        + json.dumps(findings, default=str)[:20000]
        + f"\n\n=== NEIGHBORHOOD (focal: {center.stem}) — path → content ===\n"
        + json.dumps(neighborhood, default=str)
    )

    # Adaptive thinking on Anthropic Opus models (the adapter handles it).
    # Kimi models get reasoning_effort=high (router moves it into extra_body).
    _, model = compile_llm.resolve("synthesis")
    extra = {}
    if "kimi" in str(model).lower():
        extra = {"reasoning_effort": "high"}
    elif str(model).startswith("claude") or "opus" in str(model):
        extra = {"thinking": {"type": "adaptive"},
                 "output_config": {"effort": "high"}}

    data = compile_llm.chat_json("synthesis", PROBE_SYSTEM, payload,
                                 meter=METER, max_tokens=16000, **extra)
    ledger.mark_neighborhood(center.stem)
    if data is None:
        log(f"  Probe {center.stem}: model call failed or unparsable")
        return 0

    written = 0
    pages = data.get("pages", []) or []
    for pg in pages:
        slug = wc._slugify(pg.get("slug") or pg.get("title", ""))
        thesis = pg.get("thesis", "")
        if not slug:
            continue
        ch = claim_hash(slug, thesis)
        if ledger.claim_seen(ch):
            log(f"    duplicate claim skipped: {slug}")
            continue
        if dry_run:
            log(f"    [dry-run] would write synthesis: {slug}")
            ledger.add_claim(ch)
            written += 1
            continue
        SYNTHESIS_DIR.mkdir(parents=True, exist_ok=True)
        page_path = SYNTHESIS_DIR / f"{slug}.md"
        fm = (
            "---\n"
            f"title: \"{pg.get('title','').replace(chr(34), chr(39))}\"\n"
            "type: synthesis\n"
            "source: synthesis\n"
            f"source_date: {today}\n"
            "source_trust: reported\n"
            f"confidence: {pg.get('confidence','medium')}\n"
            f"neighborhood: \"{center.stem}\"\n"
            "---\n\n"
        )
        page_path.write_text(
            f"{fm}# {pg.get('title','Synthesis')}\n\n> {thesis}\n\n{pg.get('body','')}\n")
        ledger.add_claim(ch)
        written += 1
        log(f"    wrote synthesis: {slug}")

    if written and not dry_run:
        _write_index_and_log(today, [p for p in pages], data.get("notes", ""),
                             center.stem)
    return written


def _write_index_and_log(today: str, pages: list, notes: str, focal: str) -> None:
    SYNTHESIS_DIR.mkdir(parents=True, exist_ok=True)
    lines = ["# Synthesis — AI-driven cross-corpus connections", "",
             "> Auto-maintained by `scripts/synthesize.py` (neighborhood probes). "
             "Reviewed by humans; may graduate into structured sections.", ""]
    for p in sorted(SYNTHESIS_DIR.glob("*.md")):
        if p.name in ("index.md", "log.md"):
            continue
        name = p.stem.replace("-", " ").title()
        lines.append(f"- [{name}]({p.name})")
    lines += ["", "---", f"*Last synthesized: {today}*", ""]
    SYNTHESIS_INDEX.write_text("\n".join(lines) + "\n")

    if not SYNTHESIS_LOG.exists():
        SYNTHESIS_LOG.write_text(
            "# Synthesis Log\n\nChronological record of synthesis runs.\n\n---\n\n")
    entry = [f"## [{today}] Probe · {focal}", "",
             f"- Pages produced ({len(pages)}): "
             f"{', '.join(wc._slugify(p.get('slug') or p.get('title','')) for p in pages) if pages else 'none'}"]
    if notes:
        entry.append(f"- Notes: {notes}")
    entry.append("")
    with SYNTHESIS_LOG.open("a") as fh:
        fh.write("\n".join(entry) + "\n")


# ---------------------------------------------------------------------------
# Probe selection
# ---------------------------------------------------------------------------
def pick_neighborhoods(ledger: Ledger, n: int, epsilon: float = 0.2) -> list[Path]:
    """Prefer neighborhoods whose pages were maintained since the last probe
    (fresh compile output = new connection potential), then never-probed, with
    an ε-random slice for graph coverage."""
    candidates = [p for p in wc.COMPANIES_DIR.glob("*.md")
                  if p.name != "index.md"] if wc.COMPANIES_DIR.exists() else []
    if not candidates:
        return []

    def _freshness(p: Path) -> float:
        rel = str(p.relative_to(KB_ROOT))
        maintained = ledger.page(rel).get("last_maintained") or ""
        visited = ledger.neighborhood_visited(p.stem) or ""
        if not visited:
            return 2.0  # never probed
        return 1.0 if maintained > visited else 0.0

    ranked = sorted(candidates, key=lambda p: (-_freshness(p), p.stem))
    n_random = max(1, int(n * epsilon))
    rng = random.Random()
    randoms = rng.sample(candidates, min(n_random, len(candidates)))
    picked: list[Path] = []
    for p in ranked:
        if len(picked) >= n - len(randoms):
            break
        if p not in randoms:
            picked.append(p)
    picked += [r for r in randoms if r not in picked]
    return picked[:n]


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(
        description="EKB synthesis stage — budgeted neighborhood probes")
    parser.add_argument("--probes", type=int, default=4,
                        help="Max probes this run (default 4)")
    parser.add_argument("--entity", default=None,
                        help="Probe one specific neighborhood (company slug)")
    parser.add_argument("--budget-usd", type=float, default=None,
                        help="Budget cap in USD (default 4.0)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    budget = args.budget_usd if args.budget_usd is not None else 4.0
    global METER
    METER = compile_llm.CostMeter(budget_usd=budget, label="synthesize")

    today = datetime.now().strftime("%Y-%m-%d")
    log(f"=== Synthesize ({today}) · budget ${budget:.2f} · max {args.probes} probes ===")

    if not AI_DIR.exists():
        log("teams/ai/ not present on this machine (private ai-tier repo) — "
            "synthesis output has nowhere safe to land. Exiting.")
        return

    ledger = Ledger.load(LEDGER_PATH)
    steering = wc._load_steering()

    log("Collecting corpus...")
    sources = wc.collect_raw_sources()
    corpus = collect_all_seeing(sources)

    if args.entity:
        slug = wc._slugify(args.entity)
        center = wc.COMPANIES_DIR / f"{slug}.md"
        if not center.exists():
            log(f"No company page for '{args.entity}' — run compile first.")
            return
        centers = [center]
    else:
        centers = pick_neighborhoods(ledger, args.probes)

    total_written = 0
    for center in centers:
        try:
            total_written += run_probe(center, corpus, ledger, steering,
                                       today, args.dry_run)
        except BudgetExceeded as e:
            log(f"  {e}")
            break
        if not args.dry_run:
            ledger.save()

    if not args.dry_run:
        ledger.save()
    log(f"=== Synthesize complete · {total_written} new pages · {METER.summary()} ===")


if __name__ == "__main__":
    main()
