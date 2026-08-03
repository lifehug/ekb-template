# Etherfuse Knowledge Base — Template

> **This is the code, not the knowledge base.** It's a scrubbed copy of the system
> Etherfuse runs internally: every script, skill, cron job, config, and the web app —
> with all company knowledge removed. `wiki/`, `shared/`, `teams/`, and `state/` are
> empty scaffolding with a README explaining what belongs in each. See
> [TEMPLATE.md](TEMPLATE.md) for exactly what was stripped and how to stand up your own.
>
> Read this file top to bottom for the answer to "what do we use, and how do we use it".

A git-backed knowledge system with two layers: **executive nodes** that capture team-specific intelligence, and a **compiled wiki** that synthesizes everything into structured, searchable pages. QMD makes it all searchable. The nightly pipeline keeps it current.

## Why This Exists

This repo is Etherfuse's implementation of the idea Andrej Karpathy calls an ["LLM Wiki"](https://x.com/karpathy/status/2039805659525644595) ([and expanded on here](https://x.com/karpathy/status/2040470801506541998)) — using an LLM to incrementally *compile* raw sources into a living, interlinked knowledge base, rather than RAG'ing over raw documents at query time.

That's what this repo does, applied to a company instead of a research topic:

- **Raw sources** stream in from Linear, Fireflies, Slack, Gmail, Attio, and Telegram — ingested per-person.
- **Compile** (nightly `delta`) extracts the definitive statements from new sources and writes them into one page per company, market, or concept.
- **The walk** continuously revisits existing pages — resolving contradictions, refreshing stale claims — so the wiki converges on truth even when no new data arrives.
- **Synthesize** probes the graph neighborhood-by-neighborhood for cross-corpus connections no single page states.
- **Fresh (`kb fresh`)** is the standing volatile-data research engine: it deposits current market snapshots and renders `shared/volatile.md` for existing wiki citations.
- **QMD** indexes the whole thing so every agent — scouts, briefings, OpenClaw — starts from accumulated knowledge instead of re-deriving context on every question.

## The Improvement Loop

The pipeline is designed so the knowledge base gets **strictly better every day**, inside a fixed dollar budget (see `docs/compile-architecture.md`). Three loops run at different tempos, all incremental via a per-machine ledger:

**Delta (nightly) — keep it current.** Hash-diffs every raw source against the ledger — over the compile-visible content, so overlapping ingest re-pulls and re-worded classifier frontmatter don't count as changes — and compiles only what's genuinely new. Cost scales with new content, so a quiet night is nearly free and a busy one still finishes in minutes. A transcript ingested at 1:00 AM is on the company's wiki page by ~2:35.

**Walk (continuous) — converge on truth.** New data isn't the only way pages improve. Each walk tick pops ~25–30 pages off a priority queue — open contradiction flags first, then active deals and human-pinned pages, then the stalest pages, with a ~15% purely random slice so nothing starves — and runs a focused maintenance pass on each: resolve flagged contradictions, retire claims the evidence no longer supports, tighten citations, repair cross-links. At the default budget the entire wiki cycles every ~3 weeks while hot pages refresh every few days. Over time this random-walk process approaches the best answer the sources support — without ever paying for a full recompile.

*Think of it this way: delta is adding new books to the library; walk is the librarian going through the shelves, fixing misfiled entries, correcting outdated facts, and making sure everything is consistent — even when no new books arrive.*

**Synthesize (continuous) — compound the understanding.** Instead of one giant periodic synthesis pass, budgeted probes examine one *neighborhood* per call — an entity, its linked pages, and the raw sources behind them — using extended thinking to find non-obvious connections. Findings are deduped by claim hash, so only genuinely new insight is written. A few probes per night cover the whole entity graph every few months, indefinitely: full synthesis is achieved **over a time period**, as an accumulating asset in `teams/ai/synthesis/`, rather than as a single expensive event.

**The ratchet.** Every AI page-write passes an accept-only-if-better gate: deterministic checks (no lost frontmatter, timelines append-only) plus a cheap LLM judge comparing old vs. new (no lost facts, no lost citations). Rejected rewrites keep the old page and flag it for retry; genuine judgment calls escalate to a human. Iteration can therefore only move pages up or leave them alone — which is what makes "better every day" a mechanical property instead of a hope.

**Memory as a Tool — compile and routing learn from their own output.** After every compile and heal cycle, two lightweight scripts close the feedback loop:
- **`distill_feedback.py`** reads wiki-warnings, lint flags, and heal repair logs and abstracts them into generalizable principles stored in `config/compile-memory.md`. The compiler reads this file at the start of every run — so errors that recur get a standing instruction not to repeat them, and successful repair patterns are automatically reinforced.
- **`routing_learner.py`** reads `state/routing-recommendations.json` (written by the router each compile) and, once a pattern has appeared 3+ times, proposes one-sentence additions to the relevant `information.md` or `exclude.md`. This means the routing table self-improves toward the content each team actually wants, without manual edits.

Both run after every compile_walk (Tue–Sat) and after every heal_all (Mon). Routing changes land in the folder guidance files so the *next* compile picks them up automatically.

## Research Engines — one contract, any team

Any tool that **goes out to learn something and stores it in the EKB** — the CMO's X/LinkedIn scouts, BD's meeting prep, a competitor watcher, `kb-research` itself — is a *research engine*. Discovery logic is each engine's own; **storage is uniform**, enforced by one contract (`config/research-contract.md`):

Engines come in just **two archetypes**, differing only in what populates their work-list — the deposit is identical either way:
- **Draining queue** — human-supplied questions answered once (`kb-research`, reading `shared/research/queue.yaml`).
- **Self-refreshing standing engine** — a target set regenerated from live state every run, never draining: `kb-fresh` (volatile-data TTLs), `kb-upgrade` (low-trust pages to corroborate), `xscout`/`linkedin-scout` (social feeds).

The rule for new work: a one-off question → add it to the queue, don't build an engine; build an engine only for *standing* work (copy `fresh`). Either way:

- **Registered** in `config/research-engines.yaml` — team, trust default (confirmed by the user at creation), whether it deposits raw context.
- **Deposits only through `lib/deposit.py`** — output paths are computed (never invented), provenance frontmatter, redaction, idempotent re-runs, and tier guards are automatic. Invalid deposits are hard-refused with a verbose error that tells the (usually AI) caller exactly how to fix it.
- **The deposit is the mandatory output; deliverables are optional.** A PDF, OpenClaw message, or Linear comment is rendered *from* the deposited markdown — so the knowledge always compounds even when the deliverable is ephemeral.
- **Certified** with `python3 scripts/research.py --lint <engine>` — an itemized punch list until `COMPLIANT`; the nightly lint sweep watches every registered engine for drift.

Building or migrating an engine is an AI-sized task by design: `/new-research-engine` scaffolds a new one; for an existing script, the instruction is literally *"migrate this to the EKB Research Engine Contract — read `config/research-contract.md`"* (it has a §Migrating section). Deposited output lands in compile-scanned directories, so everything any engine learns is on the wiki the next night.

**Queueing research:** anyone can add a question to `shared/research/queue.yaml` (committed) and push — the research machine answers it nightly with a live web pass and deposits the brief before the compile delta runs.

---

## Architecture: Pipeline

The pipeline runs on two tempos. A **weekly reset** brings in all new sources and compiles them into the wiki. A **nightly maintenance tick** keeps existing pages accurate, learns from the previous cycle, and ships any changes. Monday bridges the two — heal repairs errors the delta introduced, then the learning scripts extract lessons before the nightly cadence resumes.

Each person's bot handles ingest on their own machine; a single dedicated **compile/deploy machine** runs everything else. Lint is a report, not a gate. Deploy remains host-guarded so only the machine with all private team repos and compile state can ship the live site. (Compile-machine setup: `docs/compile-machine-runbook.md`.)

> **Timing note:** The sequence below is illustrated with one concrete schedule (Fresh 10 PM → Ingest 11 PM → Lint 11:15 → Delta 11:30 → Heal 2:30 AM Mon → Walk 3 AM Tue–Sat → Synth 5 AM → Deploy 6 AM). The specific times aren't the point — the **order** and **why each step follows the previous one** is what matters.

```
╔═════════════════════════════════════════════════════════════════════════╗
║  WEEKLY RESET  — once a week, bring in everything new                  ║
║  (runs Sunday night; sequence is what matters, not the clock time)      ║
╚═════════════════════════════════════════════════════════════════════════╝

┌─────────────────────────────────────────────────────────────────────────┐
│  STEP 1 — FRESH  (compile machine)                                      │
│  cron/fresh.sh                                                          │
│                                                                         │
│  Runs first so volatile data (yields, rates, TVL) is current before     │
│  ingest pulls in new meeting transcripts that may reference yields.     │
│                                                                         │
│   scripts/fresh.py ── deposits to shared/volatile.md; commits + pushes  │
└─────────────────────────────────────────────────────────────────────────┘
              │
              ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  STEP 2 — INGEST  (every person's machine)                              │
│  cron/ingest.sh                                                         │
│                                                                         │
│   ./kb pull ──────────────────────────────────────────────────────────  │
│              main + cfo + ceo repos (stash-aware)                       │
│                                                                         │
│   python3 -m lib.ingest --cron                                          │
│     │                                                                   │
│     ├── reads sources.yaml (per-person, gitignored)                     │
│     │                                                                   │
│     ├── for each enabled source:                                        │
│     │     lib/ingesters/fetch_gmail.py      → GMAIL_OAUTH              │
│     │     lib/ingesters/fetch_fireflies.py  → FIREFLIES_API_KEY        │
│     │     lib/ingesters/fetch_slack.py      → SLACK_USER_TOKEN         │
│     │     lib/ingesters/fetch_telegram.py   → THREADTAP_API_KEY        │
│     │     lib/ingesters/fetch_linear.py     → LINEAR_API_KEY           │
│     │     lib/ingesters/fetch_attio.py      → ATTIO_API_KEY            │
│     │                                                                   │
│     ├── lib/classify.py (Haiku LLM) ─── determines:                    │
│     │     • destination path + access tier                              │
│     │     • source_trust (authoritative/corroborated/reported/opinion) │
│     │     • cross-domain splits (e.g. partner meeting + finance detail) │
│     │     • hard_skip matches (legally-forbidden content)               │
│     │                                                                   │
│     ├── lib/redact.py ─── strips credentials, PII, wire instructions   │
│     │                                                                   │
│     └── writes to best-fit destination (idempotent on re-pulls);        │
│         inbox only on fallback                                          │
│                                                                         │
│   ./kb commit ──────────────────────────────────────────────────────── │
│              commit + push main + private repos                         │
└─────────────────────────────────────────────────────────────────────────┘
              │
              │  (all machines push to GitHub; compile machine pulls all)
              ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  STEP 3 — LINT REPORT  (compile machine)                                │
│  cron/lint.sh                                                           │
│                                                                         │
│  Runs after ingest so it reads the night's fresh sources. Advisory       │
│  only — never blocks compile. Produces a morning review queue.          │
│                                                                         │
│   scripts/lint.py --target raw --type placement --notify telegram       │
│     ├── writes wiki/placement-lint.md                                   │
│     └── notifies Dave with flagged items for review                     │
└─────────────────────────────────────────────────────────────────────────┘
              │
              ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  STEP 4 — COMPILE DELTA  (compile machine)                              │
│  cron/compile.sh delta                                                  │
│                                                                         │
│   ./kb pull (picks up everyone's nightly pushes)                        │
│                                                                         │
│   scripts/wiki_compile.py delta ─────────────────────────────────────  │
│     │  hash-diffs raw sources (shared/, teams/*/docs/, cfo legal+      │
│     │  compliance) against state/compile-ledger.json                   │
│     ├── batched extraction over ONLY new/changed files (no truncation) │
│     ├── updates only the pages the delta touches:                       │
│     │     wiki/entities/{companies,people}/  wiki/{concepts,markets}/  │
│     │     teams/cfo/wiki/{legal,compliance}/                            │
│     ├── every write passes the accept-only-if-better judge gate         │
│     ├── records contradictions as walk-priority flags                   │
│     └── regenerates wiki/index.md; appends cost + changes to wiki/log.md│
│                                                                         │
│   scripts/build_routing_table.py ─── rebuild config/routing.md          │
│   ./kb commit                                                           │
└─────────────────────────────────────────────────────────────────────────┘

╔═════════════════════════════════════════════════════════════════════════╗
║  WEEKLY BRIDGE  — the day after reset: heal, then learn                ║
╚═════════════════════════════════════════════════════════════════════════╝

┌─────────────────────────────────────────────────────────────────────────┐
│  STEP 5 — HEAL ALL  (compile machine, runs after delta has settled)     │
│  cron/heal_all.sh                                                       │
│                                                                         │
│  Delta introduces new content which may create errors: bad citations,   │
│  wrong placements, broken cross-links. Heal runs after delta (not       │
│  after every walk) because that’s when the error surface is largest.    │
│                                                                         │
│   scripts/heal_all.py  (2 rounds, $2 budget, limit 20)                  │
│     ├── full lint + escalation pass over all flagged pages             │
│     ├── repairs bad citations, wrong placements, broken cross-links     │
│     └── pages that can’t be auto-repaired escalate to human review      │
│                                                                         │
│   ─── LEARN FROM THIS CYCLE ──────────────────────────────────────   │
│   scripts/distill_feedback.py --apply                                   │
│     └── reads heal repair logs → extracts patterns into compile-memory  │
│   scripts/routing_learner.py --apply                                    │
│     └── routing recs (seen 3+ times) → proposes information.md edits   │
└─────────────────────────────────────────────────────────────────────────┘

╔═════════════════════════════════════════════════════════════════════════╗
║  NIGHTLY MAINTENANCE  — Tue–Sat, keep the wiki accurate and current    ║
╚═════════════════════════════════════════════════════════════════════════╝

┌─────────────────────────────────────────────────────────────────────────┐
│  STEP 6 — COMPILE WALK  (compile machine)                               │
│  cron/compile.sh walk                                                   │
│                                                                         │
│  Walk doesn’t need new sources — it revisits existing pages to fix      │
│  contradictions, refresh stale claims, and tighten citations. Runs      │
│  after heal so the repair patterns it just learned are already in       │
│  compile-memory before the next page touches them.                      │
│                                                                         │
│   scripts/wiki_compile.py walk  (default $5; --budget-usd to change)    │
│     ├── priority queue: contradiction/judge flags → active deals →      │
│     │   pinned pages → stalest pages, + ε-random exploration            │
│     ├── focused maintenance pass per page, through the judge gate       │
│     └── ledger checkpointed per page — safe to kill anytime             │
│                                                                         │
│   ─── LEARN FROM THIS CYCLE ──────────────────────────────────────   │
│   scripts/distill_feedback.py --apply                                   │
│     └── wiki-warnings from this walk → updated compile-memory.md        │
│   scripts/routing_learner.py --apply                                    │
│     └── routing recs (seen 3+ times) → proposes information.md edits   │
└─────────────────────────────────────────────────────────────────────────┘
              │
              ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  STEP 7 — SYNTHESIZE  (compile machine)                                 │
│  cron/synth.sh                                                          │
│                                                                         │
│  Runs after walk so it sees the freshest compiled pages.                │
│                                                                         │
│   scripts/synthesize.py  (default $4; --budget-usd to change)           │
│     ├── picks neighborhoods with fresh compile output (+ ε random)      │
│     ├── one Opus extended-thinking probe per neighborhood               │
│     ├── claim-hash dedup — only genuinely new findings written          │
│     └── output: teams/ai/synthesis/ (ai tier — CEO+CFO only)            │
└─────────────────────────────────────────────────────────────────────────┘
              │
              ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  STEP 8 — DEPLOY (designated host only, marker-driven)                  │
│  /kb-deploy or cron/deploy.sh                                           │
│                                                                         │
│  Runs last, after synth, so the live site includes everything compiled  │
│  and synthesized that cycle.                                            │
│                                                                         │
│   host-guarded: EKB_DEPLOY_HOST=1 or ~/.ekb-deploy-host                 │
│   no-ops unless cron/.deploy-requested exists                           │
│                                                                         │
│   scripts/deploy.sh --yes --skip-logs                                   │
│     ├── builds Docker image from wiki/shared/config/teams/state         │
│     ├── verifies live /api/version build metadata                       │
│     └── flyctl deploy → fresh wiki + synthesis live on fly.dev          │
└─────────────────────────────────────────────────────────────────────────┘
```

---

## Two Ways to Run: OpenClaw (Cron) vs Desktop (Claude Code / Codex Skills)

Every phase of the pipeline can run in two modes. They share identical code — the difference is who confirms routing decisions and when.

```
╔══════════════════════════════════╦══════════════════════════════════════╗
║  OPENCLAW / CRON (unattended)    ║  DESKTOP SKILLS (interactive)        ║
╠══════════════════════════════════╬══════════════════════════════════════╣
║  Runs automatically at 1:00 AM   ║  You invoke via slash command        ║
║                                  ║                                      ║
║  cron/ingest.sh                  ║  /kb-ingest                          ║
║    └─ lib.ingest --cron          ║    └─ lib.ingest --dry-run           ║
║       classifies + writes        ║          --save-manifest /tmp/x.jsonl║
║       directly; no confirmation  ║       shows routing table to user    ║
║                                  ║       user confirms / overrides      ║
║                                  ║    └─ lib.ingest --from-manifest     ║
║                                  ║          writes exact decisions;     ║
║                                  ║          zero re-classification      ║
╠══════════════════════════════════╬══════════════════════════════════════╣
║  cron/compile.sh delta|walk      ║  /kb-compile [entity]                ║
║    └─ scripts/wiki_compile.py    ║    └─ wiki_compile.py focus <slug>   ║
║       (compile machine only)     ║       directed; or delta on demand   ║
╠══════════════════════════════════╬══════════════════════════════════════╣
║  cron/synth.sh                   ║  /kb-synth [--entity X]              ║
║    └─ scripts/synthesize.py      ║    └─ scripts/synthesize.py          ║
║       (compile machine only)     ║       probe one neighborhood now     ║
╠══════════════════════════════════╬══════════════════════════════════════╣
║  cron/lint.sh                    ║  /kb-lint                            ║
║    └─ scripts/lint.py            ║    └─ scripts/lint.py                ║
║       advisory report + notify   ║       then ./kb lint-review          ║
╠══════════════════════════════════╬══════════════════════════════════════╣
║  cron/deploy.sh                  ║  /kb-deploy                          ║
║    └─ scripts/deploy.sh          ║    └─ scripts/deploy.sh              ║
║       (host-guarded, marker)     ║       (confirms before executing)    ║
╠══════════════════════════════════╬══════════════════════════════════════╣
║  ./kb commit (called by cron)    ║  /kb-commit                          ║
║  ./kb pull (called by cron)      ║  /kb-research                        ║
║                                  ║  /kb-add                             ║
║                                  ║  /kb-fresh                           ║
╚══════════════════════════════════╩══════════════════════════════════════╝
```

**Key difference — ingest confirmation:** The cron path classifies and writes in one pass (fast, unattended). The interactive path can use a two-phase manifest approach so the LLM runs exactly once and what you approve is exactly what gets written. In both modes, lint is the review queue after ingest, not a prerequisite for writing.

```
PHASE 1 — classify only (no writes):
  python3 -m lib.ingest --source X --since 3d \
    --dry-run --save-manifest /tmp/ekb.jsonl

  Shows routing decisions:
    reap-etherfuse:2026-04-04 → shared/partners/reap.md (general, reported, high)
    northwind-korea:2026-04-03  → teams/ceo/partners/northwind.md (executive, reported, medium)
    [skip] solana-defi-chat   → too sparse, no business content

PHASE 2 — write exact decisions (zero LLM calls):
  python3 -m lib.ingest --from-manifest /tmp/ekb.jsonl
```

---

## Full Pipeline Flow with Routing & Lint

```
  External Sources
  ─────────────────
  Gmail     Fireflies   Slack   Telegram   Linear   Attio
    │           │          │        │          │       │
    └───────────┴──────────┴────────┴──────────┴───────┘
                           │
                    lib/ingesters/
                    fetch_*.py
                    (one per source)
                           │
                    ┌──────▼──────────────────────────────────┐
                    │  Artifact shape:                        │
                    │  source, source_ref, source_date        │
                    │  title, body (markdown)                 │
                    │  source_trust (hint from fetcher)       │
                    │  metadata (attendees, chat, channel...) │
                    └──────┬──────────────────────────────────┘
                           │
              ┌────────────▼────────────────────┐
              │  lib/redact.py                  │
              │  strips: credentials, PII,      │
              │  phone numbers, wire info,      │
              │  meeting links, API keys        │
              └────────────┬────────────────────┘
                           │
              ┌────────────▼────────────────────────────────────┐
              │  lib/classify.py  (Haiku LLM)                   │
              │                                                  │
              │  Reads: config/routing.md                       │
              │         teams/<team>/information.md             │
              │         teams/<team>/exclude.md                 │
              │         (prompt-cached across a run)            │
              │                                                  │
              │  Decides:                                        │
              │  ┌─────────────────────────────────────────┐   │
              │  │ primary path + tier + source_trust      │   │
              │  │ confidence (high/medium/low)             │   │
              │  │ splits[] (cross-domain extra files)      │   │
              │  │ skip (hard_skip rule matched)            │   │
              │  └─────────────────────────────────────────┘   │
              └────────────┬──────┬──────────────────────────────┘
                    ┌──────┘      └──────┐
               skip?                 route
                    │                    │
                 discard            ┌────▼──────────────────────┐
                                    │  Write + frontmatter       │
                                    │  ---                       │
                                    │  source: fireflies         │
                                    │  source_date: 2026-04-18   │
                                    │  level: executive          │
                                    │  source_trust: reported    │
                                    │  route_confidence: low     │
                                    │  related: [split-path]     │
                                    │  redactions: [{...}]       │
                                    │  ---                       │
                                    └────┬──────────────────────┘
                                         │
                    ┌────────────────────┴─────────────────────┐
                    │  Destination (determined by config tier): │
                    │                                           │
                    │  executive  → teams/ceo/                  │
                    │  finance    → teams/cfo/                  │
                    │  tech       → teams/cto/                  │
                    │  marketing  → teams/cmo/                  │
                    │  general    → shared/ or teams/sales/     │
                    │                                           │
                    │  private teams require nested repo        │
                    │  mixed routes need sanitized primary      │
                    │  cron: writes directly                    │
                    │  desktop: writes after manifest approval  │
                    └────────────────┬──────────────────────────┘
                                     │
                    ┌────────────────▼──────────────────────────┐
                    │  scripts/lint.py                          │
                    │  (advisory; does not block compile)       │
                    │                                           │
                    │  Checks:                                  │
                    │  • level: frontmatter matches directory   │
                    │  • route_confidence: low review items     │
                    │  • no exclusion-rule content present      │
                    │  • keyword routing matches placement      │
                    │                                           │
                    │  Flags → wiki/placement-lint.md           │
                    │  Walk interactively: /kb-lint             │
                    └────────────────┬──────────────────────────┘
                                     │
                    ┌────────────────▼──────────────────────────┐
                    │  scripts/wiki_compile.py  (nightly)       │
                    │                                           │
                    │  source_trust gate:                       │
                    │  authoritative → stated as fact           │
                    │  corroborated  → fact with 2+ sources     │
                    │  reported      → attributed quote         │
                    │  opinion       → raw record only, no wiki │
                    │                                           │
                    │  writes wiki/entities/companies/*.md      │
                    │         wiki/markets/*.md                 │
                    │         wiki/concepts/*.md                │
                    └───────────────────────────────────────────┘
```

---

## Ingest Sources

Six sources, all configured per-person in `sources.yaml` (gitignored).

| Source | Env Var | What it pulls | Trust default | Config options |
|--------|---------|---------------|---------------|----------------|
| **gmail** | `~/.ekb_gmail_credentials.json` (OAuth) | Email threads | `reported` | `since`, `query`, `limit` |
| **fireflies** | `FIREFLIES_API_KEY` | Meeting transcripts | `reported` / `authoritative`* | `since`, `limit` |
| **slack** | `SLACK_USER_TOKEN` | Channel messages, grouped by (channel, day) | `reported` | `since`, `channels`, `channel_prefixes` |
| **telegram** | `THREADTAP_API_KEY` | Group/DM messages via ThreadTap MCP, grouped by (chat, day) | `opinion` | `since`, `queries`, `limit_per_query`, `chats` |
| **linear** | `LINEAR_API_KEY` | Issues + comments | `corroborated` | `since`, `teams`, `limit` |
| **attio** | `ATTIO_API_KEY` | CRM notes | `corroborated` | `since`, `limit` |

*Fireflies trust is upgraded to `authoritative` when an external subject-matter expert is an attendee on their own domain topic.

### Telegram via ThreadTap

Telegram is ingested via [ThreadTap](https://threadtap.co) — a hosted service that exposes your Telegram DMs and group chats via an MCP endpoint. No MTProto/bot setup required.

ThreadTap requires a `query` parameter; there's no "list recent messages" API. The fetcher runs a configurable set of keyword queries and unions the results, de-duped by `(chat, sender, timestamp, text_hash)`:

```yaml
telegram:
  enabled: true
  since: 2d
  limit_per_query: 20
  queries:
    - partnership
    - integration
    - stablebond
    - treasury
    - yield
  # chats:           # optional substring filters; omit to scan all
  #   - Etherfuse
  #   - RWA
```

Set `THREADTAP_API_KEY` in `.env`. Get the key at threadtap.co — connect your Telegram account there.

### Source trust model

`source_trust` in frontmatter controls what the wiki compiler is allowed to promote to company-held fact:

| Value | Wiki treatment | Typical sources |
|-------|---------------|-----------------|
| `authoritative` | Stated as fact | Authored docs, research briefs, external expert on their domain |
| `corroborated` | Fact with ≥2 sources | Linear, Attio (structured records) |
| `reported` | Attributed quote ("X said...") | Gmail, Fireflies (internal), Slack |
| `opinion` | Stays in raw record, never promoted | Telegram, casual Slack |

---

## Desktop Workflow — Claude Code and Codex Skills

Invoke these inside a Claude Code or Codex session. Claude Code discovers the
wrappers in `.claude/skills/`; Codex discovers the mirrored wrappers in
`.agents/skills/` and reads `AGENTS.md`, which points back to `CLAUDE.md` as the
canonical operating manual. The skills are thin, conversation-aware wrappers
around the same code the cron runs.

| Skill | Invoke | What it does | Typical triggers |
|-------|--------|-------------|-----------------|
| `/kb-ingest` | `/kb-ingest [--source X] [--since N]` | Interactive ingest — classify, show routing table, write via manifest (zero re-classification) | "ingest my fireflies from last week", "pull the Meta meeting yesterday", "ingest telegram" |
| `/kb-compile` | `/kb-compile [entity]` | Interactive wiki compile — `focus <entity>` for a directed update, or `delta` to propagate new sources | "compile the latest on Canton", "update the Korea market page" |
| `/kb-synth` | `/kb-synth [--entity X]` | Run synthesis probes now — find non-obvious cross-corpus connections (ai tier output) | "synthesize", "probe canton", "find connections around korea" |
| `/kb-deploy` | `/kb-deploy` | Designated-host deploy — confirms, runs `scripts/deploy.sh`, smoke-checks production | "deploy", "ship to fly" |
| `/kb-research` | `/kb-research <question>` | Authoritative brief from named sources + web, with citations | "research flow of funds for Meta Brazil", "top 15 LatAm companies for Stablebond" |
| `/kb-add` | `/kb-add` | Save pasted content / a note / a PDF to the right KB location with routing + redaction | "add this to the KB", "store this meeting summary" |
| `/kb-commit` | `/kb-commit` | Commit + push main plus any nested private repos present | "commit", "push the changes" |
| `/team` | `/team add|edit|delete|doctor` | Manage team lifecycle and keep access/source config in sync | "add a team", "edit team access", "team doctor" |
| `/kb-lint` | `/kb-lint` | Walk `wiki/placement-lint.md` flags interactively — keep/move/ignore/delete | "review lint", "check placement" |
| `/kb-fresh` | `/kb-fresh` | Run Fresh, the volatile-data research engine for yields, rates, and TVL | "refresh yields", "update volatile" |
| `/kb-upgrade` | `/kb-upgrade` | Run the trust-upgrade engine — hunt corroborating sources for low-trust pages so the next compile raises their trust | "run upgrade", "corroborate low-trust pages" |
| `/new-research-engine` | `/new-research-engine` | Scaffold a contract-compliant research engine (registry + deposit template + lint) | "build a research engine", "make a script that researches X" |
| `/kb-classify` | `/kb-classify` | Semantic tier check on existing files (Haiku-based, catches what keyword lint misses) | "classify", "check content tiers" |
| `/setup-gmail` | `/setup-gmail` | One-time Gmail OAuth setup | "set up gmail", "connect gmail" |
| `/setup-scouts` | `/setup-scouts` | One-time XScout + LinkedIn Scout personalization | "set up scouts", "onboard xscout" |
| `/xscout` | `/xscout` | X/Twitter engagement — brand mentions, RWA trends, draft replies | "run xscout", "what's happening on X in RWA" |
| `/linkedin-scout` | `/linkedin-scout` | LinkedIn engagement — institutional signals, draft comments | "run linkedin scout", "check LinkedIn" |

### Skill + Cron interaction diagram

```
  YOUR MACHINE                           COMPILE MACHINE
  ─────────────                          ───────────────
  1:00 AM                                  2:30 AM
  cron/ingest.sh                           cron/compile.sh delta
       │                                        │
       │  ./kb pull                             │  ./kb pull ◄─── gets your ingest push
       │  lib.ingest --cron                     │  wiki_compile.py delta
       │  ./kb commit ──────────────────────►   │  ./kb commit
       │                                        │  3:00 AM  cron/compile.sh walk
  Or interactively any time:                    │  3:30 AM  cron/synth.sh
  /kb-ingest                                    │
       │                                        │           DEPLOY HOST (marker-driven)
       │  lib.ingest --dry-run                  │           /kb-deploy
       │    --save-manifest /tmp/x.jsonl        │                │
       │  [you review + confirm]                │           scripts/deploy.sh
       │  lib.ingest --from-manifest            │                │
       │  /kb-commit ───────────────────────►   │           fly.dev ✓
                                                │
  /kb-compile focus <entity>                    │
  (on demand, any machine):                     │
       │  wiki_compile.py focus x ───────────►  │
       │  ./kb commit                           │
```

---

## For Agents: Read the Operating Manual First

`CLAUDE.md` is the canonical operating manual for OpenClaw, Claude Code, and
Codex. Codex also has `AGENTS.md` as a small compatibility entrypoint. Together
they tell agents how to:
1. Walk an executive through setting up their node
2. Run the daily ingest pipeline
3. Compile and maintain wiki pages from raw sources
4. Set up QMD so you always search the KB before answering questions
5. Configure nightly cron jobs

**Start there.**

---

## Structure

```
etherfuse-knowledge/
│
├── CLAUDE.md                           ← Canonical AI agent operating manual
├── AGENTS.md                           ← Codex compatibility entrypoint
├── README.md                           ← You are here
├── kb                                  ← CLI (pull, commit, push, fresh, lint-review, onboard…)
├── scripts/team.py                     ← Team add/edit/delete/doctor config manager
├── sources.yaml                        ← Per-person ingest config (gitignored, written by kb onboard)
├── sources.yaml.example                ← Template committed to repo
│
├── .claude/skills/                     ← CLAUDE CODE SKILLS
│   ├── kb-ingest/SKILL.md              ← Manifest-based interactive ingest
│   ├── kb-compile/SKILL.md             ← Interactive wiki compile (delta/focus/walk/full)
│   ├── kb-synth/SKILL.md               ← Synthesis probes (ai tier)
│   ├── kb-deploy/SKILL.md              ← Interactive deploy (designated host only)
│   ├── kb-research/SKILL.md            ← Authoritative research briefs
│   ├── kb-add/SKILL.md                 ← Save specific content with routing
│   ├── kb-commit/SKILL.md              ← Commit + push main + private repos
│   ├── team/SKILL.md                   ← Team lifecycle manager
│   ├── kb-lint/SKILL.md                ← Walk lint flags interactively
│   ├── kb-fresh/SKILL.md               ← Fresh volatile-data research engine
│   ├── kb-upgrade/SKILL.md             ← Trust-upgrade research engine (corroborate low-trust pages)
│   ├── kb-classify/SKILL.md            ← Semantic tier verification
│   ├── setup-gmail/SKILL.md            ← Gmail OAuth onboarding
│   ├── setup-scouts/SKILL.md           ← Scout personalization
│   ├── xscout/SKILL.md                 ← X/Twitter engagement
│   └── linkedin-scout/SKILL.md         ← LinkedIn engagement
│
├── .agents/skills/                     ← CODEX MIRROR OF THE SAME SKILLS
│   ├── */SKILL.md                      ← Same workflow bodies as .claude/skills
│   └── */agents/openai.yaml            ← Codex UI metadata for skill chips
│
├── config/                             ← SYSTEM CONFIG
│   ├── teams.md                        ← Team definitions + access matrix
│   ├── research-contract.md            ← Research Engine Contract (machine build instructions)
│   ├── research-engines.yaml           ← Research engine registry (deposit targets, trust defaults)
│   ├── access.json                     ← Site RBAC fallback (Firestore is source of truth)
│   ├── exclusions.md / exclusions.yaml ← Never-store rules (passwords, PII, salary)
│   ├── routing.md                      ← Auto-generated routing table (do not edit)
│   └── placement-lint-ignore.md        ← Acknowledged lint exceptions
│
├── cron/
│   ├── fresh.sh                        ← Sun 10 PM: volatile data refresh (yields, rates, TVL)
│   ├── ingest.sh                       ← Sun 11 PM: universal ingest (all machines)
│   ├── lint.sh                         ← Sun 11:15 PM: advisory lint report (compile machine)
│   ├── compile.sh                      ← Sun 11:30 PM (delta) + Tue–Sat 3 AM (walk); runs distill+routing after each
│   ├── heal_all.sh                     ← Mon 2:30 AM: full repair loop; runs distill+routing after
│   ├── heal.sh                         ← Targeted single-page heal (called by heal_all or on demand)
│   ├── synth.sh                        ← Daily 5 AM: synthesis probes (compile machine)
│   └── deploy.sh                       ← Daily 6 AM: deploy to fly.dev (opt-in, host-guarded)
│
├── lib/                                ← SHARED PYTHON CODE
│   ├── ingest.py                       ← Unified ingest orchestrator + manifest support
│   ├── classify.py                     ← Haiku-based artifact routing
│   ├── redact.py                       ← Exclusion redaction engine
│   ├── deposit.py                      ← Research deposit layer (the only blessed engine write path)
│   ├── gmail.py                        ← Gmail OAuth helper
│   └── ingesters/
│       ├── __init__.py                 ← Artifact/FetchContext types + FETCHERS registry
│       ├── fetch_gmail.py              ← Gmail threads
│       ├── fetch_fireflies.py          ← Meeting transcripts
│       ├── fetch_slack.py              ← Channel messages
│       ├── fetch_telegram.py           ← Telegram via ThreadTap MCP
│       ├── fetch_linear.py             ← Issues + comments
│       └── fetch_attio.py              ← CRM notes
│
├── scripts/                            ← OPERATIONAL SCRIPTS
│   ├── lint.py                         ← Canonical advisory lint orchestrator
│   ├── lint_placement.py               ← Routing + exclusion + level/confidence lint
│   ├── lint_classify.py                ← Semantic tier validation (LLM-based)
│   ├── lint_citations.py               ← Citation validity checks
│   ├── lint_trust.py                   ← Trust-level drift detection
│   ├── build_routing_table.py          ← Regenerate config/routing.md
│   ├── wiki_compile.py                 ← Canonical compile implementation (delta/focus/walk/full)
│   ├── wiki_warnings.py                ← Collect compile warnings into state/wiki-warnings.json
│   ├── synthesize.py                   ← Canonical synthesize implementation (neighborhood probes)
│   ├── heal.py                         ← Single-page targeted repair (lint + rewrite + judge)
│   ├── heal_all.py                     ← Full KB repair loop — called by cron/heal_all.sh
│   ├── distill_feedback.py             ← Reads compile/heal signals → updates config/compile-memory.md
│   ├── routing_learner.py              ← Reads routing recs → proposes information.md/exclude.md edits
│   ├── compile_state.py                ← Per-machine compile ledger
│   ├── compile_judge.py                ← Accept-only-if-better gate
│   ├── compile_llm.py                  ← Metered model calls + dollar budgets + batching
│   ├── fresh.py                        ← Volatile-data research engine (yields, rates, TVL)
│   ├── research.py                     ← Research queue engine (draining queue via queue.yaml)
│   ├── upgrade.py                      ← Trust-upgrade engine (corroborate low-trust pages)
│   ├── page_trust.py                   ← Page-level trust scoring + propagation
│   ├── deploy.sh                       ← Canonical deploy implementation
│   └── wiki-bootstrap.sh               ← One-time wiki seeding
│
├── shared/                             ← COMPANY-WIDE KNOWLEDGE (general tier)
│   ├── master-knowledge-base.md        ← Products, yields, thesis, regulatory, market data
│   ├── volatile.md                     ← Auto-refreshed yields, rates, TVL
│   ├── partners/                       ← Partner profiles and research (33+ files)
│   ├── research/                       ← Research briefs (deposited by registered engines)
│   │   └── queue.yaml                  ← Team research queue — anyone adds + pushes
│   └── ...
│
├── wiki/                               ← COMPILED WIKI (auto-maintained)
│   ├── index.md                        ← Master table of contents
│   ├── log.md                          ← Compilation changelog
│   ├── placement-lint.md               ← Latest lint report
│   ├── entities/companies/             ← One page per company (500+ pages)
│   ├── entities/people/                ← Key external contacts
│   ├── concepts/                       ← Domains of knowledge (AI-maintained; human pins via maintain:true)
│   ├── markets/                        ← One page per country (AI-curated; insight even pre-token)
│   ├── comparisons/                    ← Head-to-head analyses
│   └── theses/                         ← Human-seeded standing questions, continually re-answered
│
└── teams/                              ← PER-EXECUTIVE NODES
    │  Each node:
    │  ├── information.md    "What I want captured"
    │  ├── exclude.md        "trust_downgrade + hard_skip rules"
    │  ├── docs/inbox/       Fallback when classification cannot route
    │  ├── docs/research/    Team-specific research engine output
    │  └── skills/           Optional research engines (e.g. CMO xscout)
    │
    ├── ceo/  ← NESTED PRIVATE REPO: lifehug/etherfuse-knowledge-ceo (executive tier)
    ├── cfo/  ← NESTED PRIVATE REPO: lifehug/etherfuse-knowledge-cfo (finance tier)
    ├── ai/   ← NESTED PRIVATE REPO: synthesis output (ai tier — CEO+CFO only)
    ├── cto/  ← tech tier (in main repo)
    ├── cmo/  ← marketing tier (in main repo)
    └── sales/ ← general tier (in main repo)
```

---

## Multi-Repo Structure

This repo has one main git repo plus any nested private team repos present on the current machine:

```
etherfuse-knowledge/           ← main: etherfuse/etherfuse-knowledge  (general tier)
├── teams/cfo/                 ← private nested: lifehug/etherfuse-knowledge-cfo (finance tier)
│   └── .git/
├── teams/cmo/                 ← private nested: marketing tier, when configured private
│   └── .git/
├── teams/sales/               ← private nested: general/sales content, when configured private
│   └── .git/
├── teams/ceo/                 ← private nested: lifehug/etherfuse-knowledge-ceo (executive tier)
│   └── .git/
└── teams/ai/                  ← private nested: synthesis output (ai tier — CEO+CFO only)
    └── .git/
```

Private team dirs are in the main `.gitignore` — the main repo cannot see changes inside them. **Never run `git add -A` at the repo root** expecting it to commit nested team content.

**Always use `./kb commit`** — it commits + pushes every repo in one command, skipping any private repo not cloned on the current machine.

```bash
./kb commit   # commits main + any cloned nested team repos, pushes all
./kb pull     # pulls all repos, stash-aware
./kb push     # pushes any unpushed commits across all repos
```

---

## Access Tiers

Six tiers enforced by `ekb-explorer/server.js:levelForPath()`. Tier is determined by file path using `config/access.json` `_team_tiers` — not frontmatter and not which machine happens to have a repo cloned.

| Tier | Directories | Audience |
|------|-------------|---------|
| `general` | `wiki/`, `shared/`, `teams/sales/`, all unlisted active teams | All authenticated `@etherfuse.com` users |
| `finance` | `teams/cfo/*` | Explicit grant only |
| `tech` | `teams/cto/*` | Explicit grant only |
| `marketing` | `teams/cmo/*` | Explicit grant only |
| `executive` | `teams/ceo/*` | Explicit grant only |
| `ai` | `teams/ai/*` (synthesis findings) | CEO + CFO only |

Teams in `config/access.json` `_private_teams` require a nested private repo before writes and before deploy. Other team dirs can still be website-filtered tiers while living in the main repo.

The classifier biases toward **more restrictive** on ambiguity. Content determines tier; attendee/source owner is only context. Cross-domain content (e.g. a Brazil market meeting with a legal section) is split into paired files cross-linked via `related:` frontmatter. If a general primary is written alongside restricted splits, the primary must be sanitized so restricted material is not stored in a broader tier.

`scripts/lint_placement.py` runs **level-mismatch** and **route-confidence** checks: if a file's `level:` frontmatter disagrees with its directory's inferred tier, or ingest marked the route as low confidence, it is flagged for later review.

**Team read-access matrix** (which team's content each role can see):

| Team  | Can also read |
|-------|--------------|
| CEO   | CFO, CTO, CMO, Sales |
| CFO   | CEO, Sales |
| CTO   | CEO, Sales |
| CMO   | CEO, Sales |
| Sales | CEO, CMO |

---

## Commands

### `lib.ingest` — the core ingest engine

```bash
python3 -m lib.ingest [FLAGS]
```

| Flag | Purpose |
|------|---------|
| `--cron` | Terse output, no per-artifact prints — used by `cron/ingest.sh` |
| `--source NAME` | Limit to one source (repeatable: `--source fireflies --source gmail`) |
| `--since N` | Override lookback for all sources (`7d`, `24h`, `2026-04-10`) |
| `--dry-run` | Classify but don't write — use with `--save-manifest` |
| `--no-classify` | Skip LLM; use the team inbox fallback instead of best-effort routing |
| `--model MODEL` | Override classifier model (default: `$EKB_CLASSIFIER_MODEL` or `claude-haiku-4-5`) |
| `--save-manifest PATH` | Save `(artifact, ClassifierResult)` pairs to JSONL after classifying |
| `--from-manifest PATH` | Replay a saved manifest — write exactly those decisions, zero re-classification |

**Interactive pattern:**
```bash
# Phase 1: classify once, save decisions
MANIFEST=$(mktemp /tmp/ekb-XXXXXX.jsonl)
python3 -m lib.ingest --source telegram --since 7d \
    --dry-run --save-manifest $MANIFEST

# Phase 2: write exact decisions (no second LLM call)
python3 -m lib.ingest --from-manifest $MANIFEST
rm $MANIFEST
```

### `kb` CLI

| Command | What it does |
|---------|-------------|
| `./kb onboard` | Interactive setup: identity, sources, credentials, sources.yaml, crontab |
| `./kb pull` | Pull latest from main + nested private repos (stash-aware) |
| `./kb commit` | Stage + commit + push main + nested private repos |
| `./kb push` | Push unpushed commits across main + nested private repos |
| `./kb team add/edit/delete/doctor` | Manage team lifecycle and validate access/source sync |
| `./kb context <team>` | Build team-specific CONTEXT.md file |
| `./kb status [team]` | Show team doc and research-skill counts |
| `./kb teams` | List teams and access |
| `./kb exclude [team]` | Show exclusion rules for a team |
| `./kb lint-review` | Walk lint flags interactively |
| `./kb fresh` | Run Fresh, deposit volatile-data research outputs, render `shared/volatile.md`, commit, push, reindex QMD |
| `./kb fresh --force` | Refresh all volatile data regardless of expiry |
| `./kb fresh --dry-run` | Show what Fresh would do without writing deposits or rendered files |

---

## Routing + Exclusion Safety

Each team has:
- **`information.md`** — what this team WANTS captured
- **`exclude.md`** — two sections:
  - `## trust_downgrade` — content to store at `opinion` trust (not promoted to wiki)
  - `## hard_skip` — content to never store at all

Global:
- **`config/exclusions.md`** — patterns that never go anywhere: passwords, API keys, SSNs, wire instructions, phone numbers

### Where checks happen

| Check | When | What it catches |
|-------|------|-----------------|
| `lib/redact.py` | At write time (every artifact) | Credentials, PII, wire instructions — replaced with `[REDACTED: <category>]` |
| `exclude.md hard_skip` | At classify time | Legally-forbidden content — artifact silently discarded |
| `exclude.md trust_downgrade` | At classify time | Venting, rumors, unverified claims — stored as `opinion` |
| `lib/classify.py` | At classify time | Overall routing, tier assignment, cross-domain splits |
| `scripts/lint.py` | After ingest, before compile, or on desktop demand | Advisory review report in `wiki/placement-lint.md` |
| `lint_placement.py` | Called by `scripts/lint.py` | Level-mismatch, low-confidence routes, exclusion hits, keyword misrouting |
| `lint_classify.py` | Weekly/deep lint via `scripts/lint.py --type classify|both` | Semantic tier mismatches keyword lint can't catch |

---

## Onboarding a New Person

Run `./kb onboard` — it walks through every step. Manual path:

1. Clone main repo: `git clone git@github.com:etherfuse/etherfuse-knowledge.git`
2. Clone private repos if applicable:
   - Finance: `git clone git@github.com:lifehug/etherfuse-knowledge-cfo.git teams/cfo`
   - Executive: `git clone git@github.com:lifehug/etherfuse-knowledge-ceo.git teams/ceo`
   - Any other team listed in `config/access.json` `_private_teams`
3. `./kb onboard` — creates `.env`, `sources.yaml`, `teams/<team>/{information,exclude}.md`; optionally installs 1 AM cron line
4. For Gmail: run `/setup-gmail` in Claude Code to complete OAuth
5. Install QMD:
   ```bash
   curl -fsSL https://bun.sh/install | bash
   bun install -g https://github.com/tobi/qmd
   ```
6. Register QMD collections per your access matrix:
   ```bash
   qmd collection add /path/to/etherfuse-knowledge/shared --name kb-shared
   qmd collection add /path/to/etherfuse-knowledge/teams/<team> --name kb-<team>
   # add each readable team's collection (see access matrix above)
   qmd embed
   ```
7. Test: `python3 -m lib.ingest --dry-run`

---

## QMD Search

```bash
# Install
curl -fsSL https://bun.sh/install | bash
bun install -g https://github.com/tobi/qmd

# Search
qmd query "what do we know about the Korean market?"     # hybrid + AI reranking (best)
qmd vsearch "tokenized treasury onboarding"              # semantic
qmd search "Northwind Securities"                          # keyword

# Update after ingest
qmd update && qmd embed
```

Connect to Claude Code (MCP):
```json
{
  "mcpServers": {
    "qmd": { "command": "qmd", "args": ["mcp"] }
  }
}
```

---

## EKB Explorer (Web UI)

```bash
cd ekb-explorer && npm start
# → http://localhost:3000
```

Live on fly.dev after each deploy. Access is enforced per tier — users get the content their `levels` grant in Firestore (`users/<email>.levels`), falling back to `config/access.json`.

---

## Requirements

- Python 3 + `pip install -r requirements.txt`
- `ANTHROPIC_API_KEY` in `.env` (compile + synthesize; `OPENAI_API_KEY` optional fallback)
- Budgets: compile defaults to `$10` via `--budget-usd` / `EKB_COMPILE_BUDGET_USD`; synth defaults to `$4`. Override per run on the cron line when tuning spend.
- Git
- Claude Code (`claude` CLI) — required for interactive skills
- QMD (`bun install -g https://github.com/tobi/qmd`) — required for search
- GitHub CLI (`gh`) — optional
- Compile-machine setup: see `docs/compile-machine-runbook.md`
