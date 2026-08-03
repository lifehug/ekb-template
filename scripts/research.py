#!/usr/bin/env python3
"""EKB Research — web-first research runner with raw context storage.

Pipeline:
    1. Query QMD for existing KB context (avoid re-researching what's known)
    2. WebSearch the question + related queries
    3. Fetch each relevant result (WebFetch)
    4. Store raw extracted content to shared/research/raw/
    5. Pull any named secondary sources (google-drive, fireflies, etc.)
    6. Synthesize brief using model_router (analysis role)
    7. Write brief to shared/research/<slug>.md (or tiered dir)
    8. Run lint_placement on new files
    9. Append to research-queue.yaml completed list

Usage:
    python3 scripts/research.py \\
        --question "What is the Brale MXNe revenue share model?" \\
        --sources web,ekb \\
        --slug brale-mxne-revenue-share \\
        --for internal \\
        [--dry-run]

    python3 scripts/research.py --queue   # process research-queue.yaml
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import datetime, date
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent
KB_ROOT = SCRIPT_DIR.parent
RESEARCH_DIR = KB_ROOT / "shared" / "research"
RAW_DIR = RESEARCH_DIR / "raw"
QUEUE_FILE = KB_ROOT / "research-queue.yaml"          # per-machine (gitignored)
TEAM_QUEUE_FILE = RESEARCH_DIR / "queue.yaml"          # committed — anyone can queue

ENGINE = "kb-research"  # this script's entry in config/research-engines.yaml

sys.path.insert(0, str(KB_ROOT))
from lib.deposit import (  # noqa: E402
    deposit_raw, deposit_brief, DepositError, load_registry, engine_dirs)
from lib.sources import team_included  # noqa: E402

sys.path.insert(0, str(SCRIPT_DIR))


def log(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# QMD query (subprocess)
# ---------------------------------------------------------------------------
def qmd_query(question: str, n: int = 10) -> str:
    try:
        result = subprocess.run(
            ["qmd", "query", question, "-n", str(n)],
            capture_output=True, text=True, timeout=30
        )
        return result.stdout.strip()
    except Exception as e:
        log(f"QMD query failed: {e}")
        return ""


# ---------------------------------------------------------------------------
# Unattended web research (model_router "search" role — Grok has live search
# built in). This is what makes cron research REAL: previously the unattended
# path wrote a placeholder where web content should be, then synthesized a
# "web-first" brief from nothing and marked the queue item done.
# ---------------------------------------------------------------------------
WEB_RESEARCH_PROMPT = """\
You are a research assistant with live web search. Research the question below \
thoroughly using current web sources.

Return your findings as markdown with this structure:
- One `## <headline finding>` section per distinct finding (3-8 findings)
- Under each: the evidence, with the source NAME and URL for every claim
- End with a `## Sources` list of every URL used

Rules: report only what sources actually say; include dates and numbers \
verbatim; if sources conflict, show both sides; if you cannot find solid \
sources for part of the question, say so explicitly under `## Gaps`."""


def web_research(question: str, slug: str, today: str, dry_run: bool) -> dict | None:
    """Live web pass via the search role. Writes the raw findings to
    shared/research/raw/ (audit trail + QMD-indexed) and returns a context
    block for synthesis. Returns None when no search-capable model resolves."""
    try:
        from model_router import get_client_and_model_safe, chat as router_chat
        client, model = get_client_and_model_safe("search")
        if client is None:
            return None
        text = router_chat(
            client, model,
            [{"role": "system", "content": WEB_RESEARCH_PROMPT},
             {"role": "user", "content": question}],
            max_tokens=4000, temperature=0.2,
        ).strip()
    except Exception as e:
        log(f"Web research failed: {e}")
        return None
    if not text:
        return None

    raw_path = deposit_raw(
        f"# Web research: {question}\n\n{text}\n",
        engine=ENGINE, source="web",
        source_ref=f"live-search ({model}): {question}",
        slug=f"{slug}-websearch", dry_run=dry_run,
    )
    log(f"Raw web findings {'would be ' if dry_run else ''}written: {raw_path}")
    return {
        "label": f"Web search ({model})",
        "content": text,
        "raw_file": str(raw_path.relative_to(KB_ROOT)),
    }


# ---------------------------------------------------------------------------
# Synthesis (model_router)
# ---------------------------------------------------------------------------
SYNTHESIS_PROMPT = """\
You are a research analyst for Etherfuse, a company that tokenizes sovereign bonds \
and issues stablecoins backed by government treasury bonds.

Produce a research brief answering the question below. Use the provided context \
(EKB knowledge base excerpts + fetched web content). Every claim must cite a \
source using [N] notation. Be directive in recommendations.

Structure:
## Executive summary
<1-2 paragraphs — the answer up front>

## Context
<Why this research was commissioned; what's at stake>

## Findings
### Finding 1: <headline claim>
<Evidence + inline citations [1], [2]>
### Finding 2: ...

## Recommendation / answer
<Specific, actionable directive>

## Open questions
<What remains unanswered>

## References
[1] <Source label> — <ref>
[2] ...
"""


def synthesize(question: str, context_blocks: list[dict], audience: str, dry_run: bool) -> str:
    if dry_run:
        return f"# {question}\n\n[DRY RUN — synthesis skipped]\n"

    try:
        from model_router import get_client_and_model_safe, chat as router_chat
        client, model = get_client_and_model_safe("analysis")
        if client is None:
            log("No model client available — writing placeholder brief")
            return f"# {question}\n\n[No model client available — fill in manually]\n"

        context_text = "\n\n---\n\n".join(
            f"Source [{i+1}]: {b['label']}\n{b['content'][:3000]}"
            for i, b in enumerate(context_blocks)
        )
        messages = [
            {"role": "system", "content": SYNTHESIS_PROMPT},
            {"role": "user", "content": f"Question: {question}\n\nAudience: {audience}\n\n{context_text}"},
        ]
        return router_chat(client, model, messages, max_tokens=4000, temperature=0.3)
    except Exception as e:
        log(f"Synthesis failed: {e}")
        return f"# {question}\n\n[Synthesis error: {e}]\n"


# ---------------------------------------------------------------------------
# Core research runner
# ---------------------------------------------------------------------------
def run_research(
    question: str,
    slug: str,
    sources: list[str],
    audience: str,
    triggered_by: str,
    dry_run: bool,
    tier: str = "general",
) -> Path | None:
    today = date.today().isoformat()
    context_blocks: list[dict] = []
    raw_files: list[str] = []
    source_refs: list[dict] = []
    draft = False

    log(f"Research: {question!r}")
    log(f"Sources: {sources}, slug: {slug}, tier: {tier}, dry_run: {dry_run}")

    # 1. EKB first (avoid re-work)
    if "ekb" in sources:
        log("Querying EKB (QMD)...")
        ekb_result = qmd_query(question)
        if ekb_result:
            context_blocks.append({"label": "EKB knowledge base", "content": ekb_result})
            source_refs.append({"label": "EKB — QMD query", "ref": f"qmd:{slug}"})
            log(f"EKB: {len(ekb_result)} chars")

    # 2. Web (primary) — live search via the router's search role
    if "web" in sources:
        log("Web research (search role)...")
        web_block = web_research(question, slug, today, dry_run)
        if web_block:
            context_blocks.append(web_block)
            raw_files.append(web_block["raw_file"])
            source_refs.append({
                "label": web_block["label"],
                "ref": web_block["raw_file"],
            })
        else:
            # No search-capable model — abort rather than deposit a useless brief.
            # The queue item stays pending so the next cron attempt (once the
            # model is available) will pick it up and do the real work.
            log(f"ERROR: No search model available for role 'search'. "
                f"Aborting — queue item '{slug}' left pending for retry. "
                f"Fix: ensure XAI_API_KEY is set and model_router resolves 'search' role.")
            return None

    # 3. Synthesize
    log("Synthesizing brief...")
    brief_body = synthesize(question, context_blocks, audience, dry_run)

    # 4. Deposit the brief — paths, tier guards, frontmatter contract,
    # redaction, and idempotency all live in lib/deposit.
    try:
        out_path = deposit_brief(
            f"# {question}\n\n" + brief_body,
            engine=ENGINE, slug=slug, title=question,
            sources=source_refs, related=raw_files,
            tier=None if tier == "general" else tier,
            audience=audience, triggered_by=triggered_by,
            draft=draft, dry_run=dry_run,
        )
    except DepositError as e:
        log(str(e))
        return None
    log(f"Brief {'would be ' if dry_run else ''}written: {out_path}")
    if dry_run:
        return out_path

    # 5. Lint
    try:
        result = subprocess.run(
            ["python3", str(SCRIPT_DIR / "lint_placement.py")],
            capture_output=True, text=True, cwd=str(KB_ROOT)
        )
        log(f"Lint: {result.stdout.strip().split(chr(10))[-1]}")
    except Exception as e:
        log(f"Lint failed: {e}")

    return out_path


# ---------------------------------------------------------------------------
# Queue processing
# ---------------------------------------------------------------------------
def _process_one_queue(queue_file: Path, label: str, dry_run: bool,
                       max_items: int = 0, already_done: int = 0) -> tuple[int, int]:
    """Process one queue file (per-machine or team-committed). Returns
    (queued_item_count, items_completed_this_run). When max_items > 0,
    stops after (max_items - already_done) completions so the caller can
    enforce a global cap across both queues."""
    import yaml

    if not queue_file.exists():
        return 0, 0
    data = yaml.safe_load(queue_file.read_text()) or {}
    queue = data.get("queue") or []
    completed = data.get("completed") or []
    if not queue:
        return 0, 0

    budget = max_items - already_done if max_items > 0 else 0
    if max_items > 0 and budget <= 0:
        log(f"Skipping {label} queue — max-items budget exhausted")
        return len(queue), 0

    log(f"Processing {len(queue)} items from {label} queue ({queue_file.name})"
        f"{f' (budget: {budget})' if max_items > 0 else ''}...")
    newly_done = []
    remaining = []

    for item in queue:
        # Budget check: if max_items is set and we've completed enough, defer the rest
        if max_items > 0 and len(newly_done) >= budget:
            remaining.append(item)
            continue

        question = item.get("question", "")
        slug = item.get("slug", "")
        sources = item.get("sources") or ["web", "ekb"]
        audience = item.get("for", "internal")
        tier = item.get("tier", "general")
        requested_by = item.get("requested_by", "")

        if not question or not slug:
            log(f"Keeping invalid queue item for correction: {item}")
            remaining.append(item)
            continue

        if isinstance(sources, list):
            sources_list = sources
        else:
            sources_list = [s.strip() for s in str(sources).split(",")]

        out_path = run_research(
            question=question,
            slug=slug,
            sources=sources_list,
            audience=audience,
            triggered_by=f"research-queue ({requested_by or label})",
            dry_run=dry_run,
            tier=tier,
        )

        if out_path is None:
            log(f"Research failed for queued item {slug!r}; keeping it queued")
            remaining.append(item)
            continue

        newly_done.append({
            "question": question,
            "slug": slug,
            "requested_by": requested_by,
            "output": str(out_path.relative_to(KB_ROOT)),
            "completed_at": date.today().isoformat(),
        })

    if not dry_run:
        data["queue"] = remaining
        data["completed"] = completed + newly_done
        queue_file.write_text(yaml.dump(data, default_flow_style=False, allow_unicode=True))
        log(f"{label} queue processed. {len(newly_done)} completed; "
            f"{len(remaining)} left queued.")
    return len(queue), len(newly_done)


def process_queue(dry_run: bool, max_items: int = 0) -> int:
    """Process BOTH queues: the committed team queue (shared/research/queue.yaml
    — anyone on any machine adds items there and pushes; the research machine
    picks them up on its nightly pull) and the per-machine gitignored queue
    (research-queue.yaml — this machine owner's private list).

    When max_items > 0, processes at most that many items total across both
    queues and leaves the rest queued for the next run."""
    try:
        import yaml  # noqa: F401
    except ImportError:
        log("PyYAML not available — install with: pip install pyyaml")
        return 1

    if max_items > 0:
        log(f"Max items per run: {max_items}")

    n1, done1 = _process_one_queue(TEAM_QUEUE_FILE, "team", dry_run,
                                    max_items=max_items, already_done=0)
    n2, done2 = _process_one_queue(QUEUE_FILE, "machine", dry_run,
                                    max_items=max_items, already_done=done1)
    if n1 + n2 == 0:
        log("Both queues empty — nothing to process")
    elif max_items > 0:
        total_remaining = (n1 - done1) + (n2 - done2)
        log(f"Completed {done1 + done2}/{max_items} max. "
            f"{total_remaining} items remain queued for next run.")
    return 0



# ---------------------------------------------------------------------------
# Research Engine Contract linter — `research.py --lint <engine|all>`
# Certifies an engine's OUTPUTS against config/research-contract.md. Advisory
# (like all EKB lint): it surfaces drift, the deposit layer prevents it.
# ---------------------------------------------------------------------------
_REQUIRED_FM = ("source", "source_ref", "source_date", "source_trust", "produced_by")
_SKIP_NAMES = ("README.md", "queue.yaml", "index.md", "log.md")


def _lint_file(path: Path, engine: str) -> tuple[list[str], list[str]]:
    """Returns (failures, warnings) for one output file."""
    import re as _re
    failures, warnings = [], []
    text = path.read_text(encoding="utf-8", errors="replace")
    m = _re.match(r"^---\n(.*?)\n---\n", text, _re.DOTALL)
    if not m:
        return [f"{path.name}: no frontmatter block"], []
    fm = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith((" ", "-")):
            k, v = line.split(":", 1)
            fm[k.strip()] = v.strip().strip('"')
    for field in _REQUIRED_FM:
        if not fm.get(field):
            failures.append(f"{path.name}: missing {field}")
    if fm.get("produced_by") and fm["produced_by"] != engine:
        failures.append(f"{path.name}: produced_by={fm['produced_by']} (expected {engine})")
    if fm.get("source_trust") and fm["source_trust"] not in (
            "authoritative", "corroborated", "reported", "opinion"):
        failures.append(f"{path.name}: invalid source_trust '{fm['source_trust']}'")
    if not fm.get("deposited"):
        warnings.append(f"{path.name}: no deposit stamp (predates adoption or "
                        f"hand-written — rewrite via lib/deposit)")
    return failures, warnings


def _registry_path(raw_path: str) -> Path:
    p = Path(str(raw_path)).expanduser()
    if p.is_absolute():
        return p
    return KB_ROOT / p


def _unavailable_team_for_path(path: Path) -> str | None:
    try:
        rel = path.relative_to(KB_ROOT)
    except ValueError:
        return None
    parts = rel.parts
    if len(parts) >= 2 and parts[0] == "teams" and not team_included(parts[1], KB_ROOT):
        return parts[1]
    return None


def lint_engine(engine: str) -> bool:
    """Print an itemized compliance report. Returns True if compliant."""
    print(f"\n{engine} — Research Engine Contract v1")
    try:
        cfg = load_registry().get(engine)
        if cfg is None:
            print(f" ✗ not registered in config/research-engines.yaml")
            print(f"RESULT: NON-COMPLIANT — register the engine (or run "
                  f"/new-research-engine)")
            return False
        print(f" ✓ registered (team: {cfg.get('team', '?')}, kind: {cfg.get('kind', '?')}, "
              f"trust_default: {cfg.get('trust_default', '?')})")
        brief_dir, raw_dir = engine_dirs(engine)
    except DepositError as e:
        print(f" ✗ {e.problem}")
        return False

    # produced_by filter: in shared dirs multiple engines coexist
    def _mine(d: Path) -> list[Path]:
        out = []
        for f in sorted(d.glob("*.md")) if d.exists() else []:
            if f.name in _SKIP_NAMES:
                continue
            head = f.read_text(encoding="utf-8", errors="replace")[:2000]
            if f"produced_by: {engine}" in head or cfg.get("team", "shared") != "shared":
                out.append(f)
        return out

    failures, warnings = [], []
    for field in ("entry", "skill"):
        value = cfg.get(field)
        if not value:
            continue
        resolved = _registry_path(value)
        if resolved.exists():
            print(f" ✓ {field} exists: {value}")
        else:
            unavailable_team = _unavailable_team_for_path(resolved)
            detail = resolved.relative_to(KB_ROOT) if resolved.is_relative_to(KB_ROOT) else resolved
            if unavailable_team:
                warnings.append(
                    f"registry {field} path not checked: {value} "
                    f"(teams/{unavailable_team} is not present on this machine)"
                )
            else:
                failures.append(f"registry {field} path missing: {value} (resolved {detail})")

    briefs, raws = _mine(brief_dir), _mine(raw_dir)
    for f in briefs + raws:
        fa, wa = _lint_file(f, engine)
        failures += fa
        warnings += wa

    n = len(briefs) + len(raws)
    if n == 0:
        print(f" – no outputs yet ({brief_dir.relative_to(KB_ROOT)})")
    else:
        ok = n - len({f.split(':')[0] for f in failures})
        print(f" {'✓' if not failures else '✗'} frontmatter contract: "
              f"{ok}/{n} files clean")
        if not cfg.get("deposits_raw"):
            print(" – raw deposits: exempt by declaration")
        elif briefs and not raws:
            warnings.append(
                f"deposits_raw: true but no stamped raw deposits found under "
                f"{raw_dir.relative_to(KB_ROOT)} (pre-adoption raw files are "
                f"not counted)")
        else:
            print(f" ✓ raw deposits: {len(raws)} files")
    for w in warnings:
        print(f" ⚠ {w}")
    for f in failures:
        print(f" ✗ {f}")
    ok = not failures
    print(f"RESULT: {'COMPLIANT' if ok else 'NON-COMPLIANT'}"
          + (f" — {len(failures)} failure(s)" if failures else "")
          + (f", {len(warnings)} warning(s)" if warnings else ""))
    return ok


def lint_all(report: bool = False) -> int:
    engines = sorted(load_registry())
    results = {e: lint_engine(e) for e in engines}
    bad = [e for e, ok in results.items() if not ok]
    if report:
        report_path = KB_ROOT / "wiki" / "placement-lint.md"
        lines = ["", "## Research engine contract",
                 f"_Swept {len(engines)} registered engine(s)._", ""]
        for e, ok in results.items():
            lines.append(f"- {'✅' if ok else '❌'} `{e}` — "
                         f"{'compliant' if ok else 'run: python3 scripts/research.py --lint ' + e}")
        with report_path.open("a") as fh:
            fh.write("\n".join(lines) + "\n")
    return 1 if bad else 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description="EKB Research — web-first research runner")
    parser.add_argument("--question", help="Research question to answer")
    parser.add_argument("--slug", help="Output filename slug (no extension)")
    parser.add_argument("--sources", default="web,ekb",
                        help="Comma-separated source list: web,ekb,google-drive,fireflies (default: web,ekb)")
    parser.add_argument("--for", dest="audience", default="internal",
                        help="Intended audience (default: internal)")
    parser.add_argument("--tier", default="general",
                        choices=["general", "finance", "executive", "tech", "marketing"],
                        help="Output tier (default: general). Private tiers "
                             "require their nested repo on this machine.")
    parser.add_argument("--triggered-by", default="ad-hoc",
                        help="What triggered this research (default: ad-hoc)")
    parser.add_argument("--queue", action="store_true",
                        help="Process both research queues (team + per-machine)")
    parser.add_argument("--lint", default=None, metavar="ENGINE",
                        help="Certify a registered research engine against the "
                             "contract ('all' for every engine)")
    parser.add_argument("--report", action="store_true",
                        help="With --lint all: append a summary section to "
                             "wiki/placement-lint.md (nightly lint sweep)")
    parser.add_argument("--max-items", type=int, default=0, metavar="N",
                        help="Process at most N items per queue run (0 = unlimited)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Log what would happen without writing files")
    args = parser.parse_args()

    if args.lint:
        if args.lint == "all":
            return lint_all(report=args.report)
        return 0 if lint_engine(args.lint) else 1

    if args.queue:
        return process_queue(args.dry_run, max_items=args.max_items)

    if not args.question:
        parser.error("--question is required (or use --queue to process the queue)")
    if not args.slug:
        parser.error("--slug is required when using --question")

    sources = [s.strip() for s in args.sources.split(",")]

    out_path = run_research(
        question=args.question,
        slug=args.slug,
        sources=sources,
        audience=args.audience,
        triggered_by=args.triggered_by,
        dry_run=args.dry_run,
        tier=args.tier,
    )

    return 0 if out_path else 1


if __name__ == "__main__":
    sys.exit(main())
