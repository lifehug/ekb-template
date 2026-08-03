---
name: kb-compile
description: Compile phase of the EKB pipeline — synthesizes new raw sources (Linear comments, Fireflies transcripts, ingested notes) into maintained, cross-referenced wiki pages. Entity pages for companies and people, concept pages for markets and frameworks, comparison pages for competitive intel. Maintains index, cross-references, and changelog; enforces source-trust and access-tier gating. Interactive counterpart of cron/compile.sh (which runs scripts/wiki_compile.py unattended). Triggers on "compile wiki", "update wiki", "kb compile", "build wiki pages", "compile [entity]".
---

# kb-compile

Compile raw knowledge sources into maintained, cross-referenced wiki pages within the Etherfuse Knowledge Base.

## Core Principle

The KB already has raw sources — transcripts, articles, Linear comments, deal docs. This skill compiles them into **wiki pages that accumulate understanding over time**. Instead of re-searching raw sources on every question, the wiki pre-synthesizes knowledge so anyone on the team can read a single page and get the full picture.

The LLM writes and maintains all wiki pages. Humans curate sources and direct analysis. The wiki is the compiled artifact between raw data and decision-making.

## Wiki Directory Structure

All **public** wiki pages live under `wiki/` in the KB root. **CFO-sourced** wiki pages live under `teams/cfo/wiki/` inside the private CFO repo. Both trees mirror the same layout and are unioned by the website for users with Finance access.

```
wiki/                            # Public — seen by all authenticated users
├── index.md                     # Master index — TOC of all pages
├── log.md                       # Append-only changelog
├── entities/
│   ├── companies/               # One page per lead/partner/competitor
│   └── people/                  # Key external contacts
├── concepts/                    # Domains of knowledge / framings (AI-maintained; human pins via maintain:true)
├── markets/                     # Per-market Stablebond pages
├── comparisons/                 # Competitive analyses
└── theses/                      # Human-seeded standing questions, continually re-answered (ICP, next markets)

teams/cfo/wiki/                  # Private — Finance access only (nested CFO repo)
├── entities/companies/          # Same shape as public, for CFO-sourced synthesis
├── entities/people/
├── concepts/
├── legal/                       # Compiled finance legal pages (raw legal files are citations only)
├── compliance/                  # Compiled finance compliance pages (raw compliance files are citations only)
├── markets/
├── comparisons/
└── theses/

teams/ai/synthesis/              # Private — ai tier (CEO+CFO only), nested repo
├── index.md                     # Synthesis index + log (titles stay in ai tier)
├── log.md
└── <slug>.md                    # One page per AI-found cross-corpus connection
```

## Compile Modes (incremental + budgeted)

Compile has **four modes** (see `docs/compile-architecture.md`). One script — `scripts/wiki_compile.py [delta|walk|full]` or `scripts/wiki_compile.py focus <target>` — backs both desktop use and cron. `cron/compile.sh` forwards only unattended modes (`delta`, `walk`, `full`). All modes use the per-machine ledger (`state/compile-ledger.json`, gitignored) and are **dollar-budgeted** via `--budget-usd` (default $10, overridable by `EKB_COMPILE_BUDGET_USD` or a per-run flag).

| Mode | What runs | Cost | When |
|------|-----------|------|------|
| `delta` (default) | Hash-diffs sources against the ledger; new/changed sources of EVERY declared tier, capped at `--delta-cap` 150 oldest-first. General sources feed general entities/companies/people/concepts/markets. CFO/CEO sources feed their private passes. Restricted teams without compile passes are marked seen, never fed to general. ai-tier sources are marked seen (synthesis output is human-read-only by decision). | Proportional to new content | Nightly cron |
| `focus <target>` | Directed maintenance over one existing compiled page, resolved by slug/name fragment/path. `focus legal` and `focus compliance` run capped CFO-domain batches using `--walk-cap`. Uses ledger reverse index + term match and the same judge gate as walk. Does not create brand-new pages. | One page or a capped small batch | Interactive — "compile the latest on canton" |
| `walk` | Budgeted maintenance ticks off a priority queue (staleness × importance × open flags, ε-random exploration) over general + private wiki trees present on the machine; `--walk-cap` 40 pages/tick; ledger-saved per page | Linear in maintained pages | Nightly after delta |
| `full` | Unfiltered rebuild: all propagation passes + concept/finance/executive archive sweeps + thesis re-reasoning | Expensive — raise `--budget-usd` | Rare: migration, recovery, bootstrap |

**Every LLM page write passes the accept-only-if-better gate** (`scripts/compile_judge.py`): deterministic prechecks (frontmatter keys preserved, timeline append-only, H1 present) then a Haiku judge comparing old vs new — verdicts accept / reject (old page kept, reason flagged in the ledger) / escalate (kept + surfaced for human review in `wiki/log.md`). Pages get better or stay put.

Interactive: plain "compile wiki" runs `delta`; **"compile the latest on X"** runs `focus x`. For a brand-new entity with no compiled page yet, run `delta` first so extraction can create it.

## Concept, Thesis, Finance & Market Maintenance

Two maintained page types share one principle — **the wiki exists to find the truth, not to preserve a prior opinion**, so when evidence shifts a page the engine surfaces it (`> ⚠️ Update …`) rather than silently keeping or rewriting it. No page is frozen.

- **Concepts** (`wiki/concepts/`) — domains of knowledge / framings. The AI may auto-create concepts from extraction (`origin: ai`) and soft-archive (`status: archived`, kept on disk, hidden from the index) the AI-added ones the corpus no longer supports. A human pin (`maintain: true`, set by hand) is never removed and always improved.
- **Theses** (`wiki/theses/`) — human-seeded standing questions continually re-answered (ICP, next markets, top targets). **Humans own the list**; the engine never creates or deletes thesis files, only improves them. Theses are **general tier** — fed only `shared/` + compiled `wiki/` and may cite only those paths (no finance/exec/ai leakage). Pages with a `consumed_by` field keep their machine-readable list structure intact for the downstream tool.
- **Open legal/compliance** (`teams/cfo/wiki/legal/`, `teams/cfo/wiki/compliance/`) — public-safe compiled pages. Raw `teams/cfo/legal/` and `teams/cfo/compliance/` files are citation/provenance targets only, never sidebar pages. AI may create and soft-archive pages with `origin: ai`; a human pin (`maintain: true`) prevents auto-archive. Privileged counsel, private finance, fundraising/cap-table, M&A, personnel, and sensitive deal posture remain restricted by explicit path tier.
- **Markets** (`wiki/markets/`) — one page per country. AI-curated like concepts: auto-creates a country page from corpus signal (insight accumulates even pre-launch) and enriches each as info arrives; live/pipeline markets pinned (`maintain: true`); **never** auto-archived. `market` = country (sidebar label); `token` set only where a token exists. Markets may cite configured general-tier sources, including public-safe `teams/cfo/legal/` and `teams/cfo/compliance/` paths, but never private treasury/finance, exec, ai, privileged counsel, personnel, M&A, or sensitive deal posture.

Source of truth is `scripts/wiki_compile.py` (`CONCEPT_MERGE_SYSTEM` / `THESIS_IMPROVE_SYSTEM`). One-off research briefs are NOT theses — file them in `shared/research/`.

## Synthesis (separate stage — `/kb-synth`)

Synthesis is **not a compile mode**. It is its own pipeline stage (Ingest → Lint → Compile → **Synthesize** → Deploy): `scripts/synthesize.py` interactively via `/kb-synth`, unattended via `cron/synth.sh`, budgeted by `--budget-usd` (default $4). It runs Opus extended-thinking **neighborhood probes** — one entity + its [[wiki-linked]] pages + the raw sources that feed them per call — steered by `config/MISSION.md` + `config/COMPANY.md`, deduped against prior findings via claim hashes in the ledger.

Output lands in `teams/ai/synthesis/` — the **`ai` access tier (CEO + CFO only)**, a private nested repo. All-seeing synthesis reads finance + executive data, so its output must never appear in the general/public tier. Every synthesis claim carries an inline `[citation]` back to its source. Humans review; strong findings may later "graduate" into a structured section. See `.claude/skills/kb-synth/SKILL.md`.

**Access-level routing rule.** General pages may only use configured general-tier sources. Restricted sources are identified by `config/access.json` path tier (`_path_tiers` longest-prefix overrides, then `_team_tiers` fallback), not by whether a repo is cloned today. Public-safe CFO legal/compliance material may feed general pages; private finance, privileged counsel, fundraising/cap-table, M&A, personnel, executive, ai, or sensitive deal-posture sources must not. A public-sourced page and a restricted page about the same entity can coexist as two separate files. Cross-link them with `[[wiki-links]]` — the website resolves links across both trees when the viewer has access. On machines where a private team repo is absent, skip that team's restricted synthesis; do not write it anywhere else.

**Explorer/sidebar rule.** The sidebar lists compiled pages only. Raw sources (per `lib/sources.py`: every `*.md` under `shared/` and `teams/` except wiki output and other deny-listed dirs) are citation/provenance targets, not sidebar pages. Legal and Compliance sidebar sections are populated only from `teams/cfo/wiki/legal/` and `teams/cfo/wiki/compliance/`.

Read `references/wiki-schema.md` for page templates and frontmatter conventions.
Read `references/source-filters.md` for source qualification rules — what to include and exclude.

## Two Modes of Operation

### Mode 1: Nightly Cron (Automated)

Called by `cron/compile.sh`, which invokes `scripts/wiki_compile.py`. The script is the **canonical compile implementation** — both cron and this skill produce the same output by running the same script.

### Mode 2: Manual Compile (Interactive)

User says "compile wiki for Canton" or "update the Wave wiki page". Run `python3 scripts/wiki_compile.py focus canton` (or with `--dry-run` to preview) — focus gathers only that page's relevant sources (ledger reverse index + term match) and rebuilds it through the judge gate. It resolves existing pages by slug, name fragment, or explicit path; use an explicit path if the slug is ambiguous. Plain "compile wiki" runs `python3 scripts/wiki_compile.py` (delta).

**Do not re-implement compile logic here.** This SKILL.md is the human-readable spec; `scripts/wiki_compile.py` is the execution path for both modes.

---

## Nightly Compile Workflow

### Step 1: Determine What's New

Read `wiki/log.md` to find the last compile timestamp. If no log exists, use 7 days ago as default.

Scan for new content since last compile across these sources, **in parallel**:

```
┌──────────────────────────────────────────────────────────────────┐
│  PARALLEL: Detect new content (batch in ONE function_calls)      │
├──────────────────────────────────────────────────────────────────┤
│  1. Linear Sales Pipeline: list_issues with comments             │
│     → Get all leads, check for comments after last_compile       │
│                                                                  │
│  2. Linear Lead-Gen: list_issues modified after last_compile     │
│     → Partners, investors, prospects (not just sales leads)      │
│                                                                  │
│  3. Fireflies: fireflies_get_transcripts                         │
│     → Meetings recorded since last_compile                       │
│                                                                  │
│  4. Attio CRM: deals, notes, and event list entries              │
│     → New/updated deals with region/category tags                │
│     → Notes attached to deals or companies                       │
│     → Event list entries (conferences, inbound leads)            │
│                                                                  │
│  5. Gmail: threads with external contacts                        │
│     → Deal-relevant content, partner communications              │
│                                                                  │
│  6. Slack: channel messages with decisions or deal updates        │
│     → Shared links, announced changes, partner mentions          │
│                                                                  │
│  7. Local raw sources: check filesystem                          │
│     → New files anywhere in the source space (lib/sources.py)   │
└──────────────────────────────────────────────────────────────────┘
```

### Step 2: Entity Extraction

**Read `source_trust` from each source's frontmatter before extracting.** The trust tier governs how the source can appear on a wiki page — see `references/source-filters.md` for the synthesis-gate table. Short version:

- `opinion` → skip the entire source for synthesis (raw file stays in the repo for provenance).
- `reported` → extract, but a single `reported` source can only appear as an **attributed quote** on the wiki page ("per the Apr 15 call, Christos said…"), never as a stated fact.
- `corroborated` → extract; a claim needs 2+ `corroborated` sources to appear as a stated fact.
- `authoritative` → extract as fact with inline citation.

Files missing `source_trust` (existing pre-cutover content) are treated as `reported`.

For all sources, extract only definitive statements — decisions, facts, action items, requirements — not conversational filler, personal data, or interpersonal conflict. When in doubt, favor attribution over assertion.

For each qualifying content item, extract:
- **Company names** mentioned (match against existing wiki/entities/companies/)
- **People names** with roles and affiliations
- **Concepts** discussed (custody, compliance, market-making, yield, etc.)
- **Markets** referenced (Mexico, Korea, Brazil, UK, US, new markets)
- **Decisions made** and **action items**
- **Competitive mentions** (Range, Stripe, Franklin Templeton, etc.)

### Step 3: Compile Wiki Pages

For each extracted entity, check if a wiki page exists:

**If page exists → UPDATE:**
1. Read the current page
2. Integrate new information into the appropriate section — apply the trust gate: state claims as fact only when backed by `authoritative`, or 2+ `corroborated`, or 1 `corroborated` + 1 `reported`. Otherwise attribute.
3. **Add inline citations** for every new fact — use `[source-path]` format (see wiki/SCHEMA.md Citation Format)
4. Update the `last_updated` frontmatter and add new source paths to the `sources` array
5. Add new cross-references (links to other wiki pages)
6. Flag contradictions between `corroborated`+ sources with a `> ⚠️ Contradiction` callout (don't silently overwrite)

**If page doesn't exist → CREATE:**
1. Use the appropriate template from `references/wiki-schema.md`
2. Populate with all available information, **citing sources inline** for every fact; attribute rather than assert when the only backing is a single `reported` source
3. Set `sources` frontmatter as an array of source file paths
4. Add cross-references to related existing pages
5. Add backlinks from related pages to the new page

**Choose the tree — general vs restricted:**
- If content is derived from **restricted path-tier** sources → that content MUST NOT appear in general pages. Either:
  - (a) write the private content to a restricted team wiki path, OR
  - (b) split into two pages: a public page with only general-tier sources, and a restricted page with the private detail. Cross-link them with `[[wiki-links]]`.
- Public-safe legal/compliance sources under opened CFO subtrees may appear in general pages.
- If a required private team repo does not exist on the current machine, skip restricted pages entirely — do not write them anywhere else.

**Compliance vs Legal vs General — content segregation:**
- `teams/cfo/compliance/` = Public-safe processes for jurisdictions where Etherfuse *issues* assets (Mexico, Kazakhstan). AML, KYC, PLD, risk methodology, onboarding due diligence. Private customer dossiers, treasury, personnel, and deal posture stay restricted.
- `teams/cfo/legal/{country}/` = Public-safe understanding of laws in any country where Etherfuse assets exist. Country-specific regulatory frameworks, legislation, and non-privileged counsel opinions. Privileged strategy, fundraising/cap-table, and sensitive negotiation posture stay restricted.
- `wiki/concepts/` = High-level business concepts safe for all employees. May reference public-safe legal/regulatory/compliance detail when backed by general-tier sources, but MUST NOT include restricted private finance, privileged counsel, personnel, M&A, or sensitive deal posture.

### Step 4: Update Cross-References

After all pages are updated:
1. Scan for mentions of entities that have wiki pages but aren't linked
2. Add `[[wiki-links]]` where appropriate
3. Ensure bidirectional linking (if A mentions B, B's "Related" section includes A)

### Step 5: Update Index

Regenerate `wiki/index.md`:
- Group by category (entities, concepts, markets, comparisons, theses)
- Each entry: `- [Page Title](path) — one-line summary (sources: N, last updated: DATE)`
- Sort by last_updated within each category
- Include page count and total source count at top

### Step 6: Append to Log

Add entry to `wiki/log.md`:

```markdown
## [YYYY-MM-DD] compile | Nightly

**New content processed:**
- 3 Linear lead-sync comments (Wave, Canton, Paxos)
- 1 Fireflies transcript (Wirex sync call)
- 2 raw source articles

**Pages created:** 1
- wiki/entities/companies/wirex.md

**Pages updated:** 4
- wiki/entities/companies/wave-digital.md — added Q2 timeline from Linear comment
- wiki/entities/companies/canton-network.md — integrated meeting notes
- wiki/concepts/custody-models.md — added Wirex custody details
- wiki/markets/korea-ktb.md — updated Northwind status

**Cross-references added:** 7
**Contradictions flagged:** 0
```

### Step 7: Stop

Do not run lint from compile. Lint is a separate advisory stage handled by `/kb-lint` or `cron/lint.sh`.

---

## Manual Compile Workflow

When user says "compile wiki for [entity]" or "update [topic] wiki page":

1. Run `python3 scripts/wiki_compile.py focus <slug>` — it gathers the existing page's relevant sources (ledger reverse index + term match) and rebuilds it through the judge gate
2. If the user wants extra context pulled first (Linear, Fireflies, Gmail), ingest that via `/kb-ingest` before the focus run so it's in the raw record
3. Show the user the updated page; the gate's verdict (and any rejection reason) is in the run output
4. For a brand-new entity with no page yet, run delta first — its sources create the page
5. For people pages, run delta; focus intentionally skips deterministic people templates

---

## Page Quality Standards

Every wiki page should answer the question: **"If someone new joins the team and reads only this page, do they have enough context to have an informed conversation?"**

For company entity pages specifically:
- What do they do and why do we care?
- Who are our contacts and what's their role?
- Full interaction history (chronological)
- Current deal status and next steps
- Open questions and blockers
- How they connect to other entities in our pipeline

For concept pages:
- What is it and why does it matter for Etherfuse?
- How does it work across our different markets?
- What are the tradeoffs or open debates?
- Links to every entity page where this concept is relevant

## Error Handling

- If a source can't be accessed: log the error, continue with other sources
- If a wiki page can't be written: log the error, continue with other pages
- Never block the entire compile for a single failure
- Report all errors in the log entry
- If compile finds zero new content: log "No new content" and exit cleanly

## Cron Setup

## Compile Stage

Both `cron/compile.sh` and this desktop skill run the same compile script. Compile is a standalone stage: it does not run lint and does not block on lint findings.

| # | Step | Script | Notes |
|---|------|--------|-------|
| 1 | Pull all repos | `python3 kb pull` | main + CFO + CEO |
| 2 | Wiki compile | `python3 scripts/wiki_compile.py` | LLM — entity extraction + page writing |
| 3 | Build routing table | `python3 scripts/build_routing_table.py` | LLM — keyword cues for the separate lint stage |
| 4 | Commit + push | `python3 kb commit` | All three repos |

**Desktop mode:** Run this skill when the user wants to compile on demand. If they want the review queue, invoke `/kb-lint` as a separate skill before or after compile.

**Cron mode:** `cron/lint.sh` runs separately before compile, writes/notifies the report, and allows `cron/compile.sh` to continue.

## Cron Setup

See `cron/compile.sh` for the nightly wrapper (mode-aware, lockfile-guarded). Schedule after the 1:00 AM ingest stage, on the single compile machine only:

```bash
30 2 * * * /path/to/etherfuse-knowledge/cron/compile.sh delta
0  3 * * * /path/to/etherfuse-knowledge/cron/compile.sh walk
30 3 * * * /path/to/etherfuse-knowledge/cron/synth.sh   # synthesize stage
```
