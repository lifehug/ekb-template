# Wiki Schema — Governance Document

Read this before writing, updating, or compiling any wiki page.

## Purpose

This wiki is a persistent, compounding knowledge base. It pre-synthesizes raw sources (Linear comments, Fireflies transcripts, Slack messages, Gmail threads, Attio CRM deals/notes, partner docs) into structured pages so that any question about Etherfuse — a company, a deal, a market, a legal framework — can be answered by reading a single page rather than searching across dozens of scattered sources.

The wiki exists to make search precise. Every page is indexed by QMD and served through the EKB Explorer. When someone asks "what do we know about Acme Bank?" or "what's our custody model in Korea?", the answer comes from here. If the wiki is thin, search gives vague answers. If the wiki is rich, search gives specific, sourced answers.

**The standard**: If someone new joins the team and reads only one wiki page, do they have enough context to have an informed conversation about that topic?

## What Belongs

Definitive statements that compound over time:

- **Decisions made** — "We agreed to...", "The plan is..."
- **Facts** — product details, yields, pricing, timelines, regulatory status
- **Commitments and action items** — "Next step is...", "Due by..."
- **Contact information** — names, titles, roles, business emails
- **Deal status** — stage, what we're offering, what they need, blockers
- **Technical details** — APIs, chain support, custody arrangements, integration specs
- **Market intelligence** — competitor moves, industry trends, partner capabilities
- **Strategic positioning** — how we differentiate, pitch angles, narrative framing
- **Legal and regulatory frameworks** — statutes, opinions, compliance requirements
- **Relationship history** — chronological record of every meaningful interaction

Apply the 30-day test: would this still be true and useful in 30 days? If yes, it belongs.

## What Does Not Belong

- **READMEs** — navigation aids for the repo, not knowledge
- **Test data and client examples** — ephemeral, not reference material
- **Summaries of summaries** — if you're summarizing a summary, link to the original instead
- **Meeting logistics** — "can you hear me?", scheduling back-and-forth
- **Small talk and pleasantries** — greetings, weather, weekend plans
- **Personal data** — home addresses, personal phone numbers, family details
- **Credentials and secrets** — passwords, API keys, tokens, bank accounts
- **Speculation without basis** — "maybe they'll..." (unless clearly labeled as a hypothesis)
- **Interpersonal conflict** — if a decision was reached, capture the decision, not the argument
- **Venting** — "they're wasting our time" adds nothing
- **Duplicate information** — compile once, cite all sources

## Page Types

| Type | Location | Purpose |
|------|----------|---------|
| **Company** | `wiki/entities/companies/` | One page per lead, partner, investor, prospect, customer. Everything we know in one place. |
| **Concept** | `wiki/concepts/` | Domains of knowledge / framings (custody models, regulatory landscape, corporate treasury). AI-maintained at compile; AI may auto-create/soft-archive its own; humans pin with `maintain: true`. |
| **Market** | `wiki/markets/` | One page per country/jurisdiction (Mexico CETES, Korea KTB, …) — and early insight on countries we may enter, even pre-token. AI-curated at compile; live/pipeline pinned. `market`=country, `token` only where one exists. May cite configured general-tier sources, including public-safe `teams/cfo/legal/` and `teams/cfo/compliance/` paths. |
| **Thesis** | `wiki/theses/` | Human-seeded standing questions the AI continually re-answers (Ideal Customer Profile, Next 5 Markets, Top 10 Targets). Humans own the list; AI improves each. One-off briefs go to `shared/research/`. |
| **Legal** | `teams/cfo/wiki/legal/` | Compiled, human-readable public-safe legal pages. AI-maintained by compile modes that can see the CFO repo (`delta`, `walk`, `focus legal`, `full`); AI may auto-create/soft-archive its own; humans pin with `maintain: true`. Raw `teams/cfo/legal/` files are citations only. Privileged/private legal strategy remains restricted by path override. |
| **Compliance** | `teams/cfo/wiki/compliance/` | Compiled, human-readable public-safe compliance pages. AI-maintained by compile modes that can see the CFO repo (`delta`, `walk`, `focus compliance`, `full`); AI may auto-create/soft-archive its own; humans pin with `maintain: true`. Raw `teams/cfo/compliance/` files are citations only. Private customer dossiers, finance, personnel, and deal-posture material remain restricted by path override. |

## Sidebar-Visible Roots

The Explorer sidebar lists compiled wiki pages only. Raw source files should never appear as first-class list items; they are referenced only as citations/provenance inside compiled pages.

Sidebar-visible roots:

- `wiki/**`
- `teams/cfo/wiki/**`
- `teams/ceo/wiki/**`
- `teams/ai/synthesis/**`

Citation-only source roots:

- `shared/**`
- `teams/*/docs/**`
- `teams/cfo/legal/**`
- `teams/cfo/compliance/**`
- raw files directly under private team roots

## Company Page Structure

Every company page should answer: what do they do, why do we care, who do we talk to, what happened, what's next?

```
# {Company Name}
> **One-line summary**: What they do and why they matter to Etherfuse.

## Overview
What the company does. The strategic opportunity. 2-3 paragraphs.

## Our Contacts
| Name | Role | Email | Notes |
Names, roles, contact info. Business only.

## Interaction Timeline
Reverse chronological. Every touchpoint from all sources.
Each entry: date, source attribution, key points, decisions, action items.

## Deal Status
Current stage, what we're offering, what they need, blockers, next step.

## Strategic Context
How this connects to broader Etherfuse strategy. Which markets, which products.

## Open Questions
Unresolved items that need answers.

## Related Pages
[[wiki-links]] to connected companies, concepts, markets.
```

Skip any section you have no data for. Never add placeholder text like "No information available."

## Three Operations

### Ingest (Nightly)

The nightly compile scans for new content since the last run:
- Linear Sales Pipeline — new comments on leads
- Linear Lead-Gen — updates on partners, investors, prospects (Partners, Investors, In Progress, Contacted, Wishlist statuses)
- Fireflies — new meeting transcripts
- Attio CRM — new/updated deals, notes, event list entries (Money 2020 Asia, Event Outreach, Inbound Leads). Deals link to wiki pages via `linear_id` field.
- Raw sources — new files in shared/, teams/cfo/legal/, teams/cfo/compliance/

For each new content item: extract entities, update or create pages, add cross-references, update the index.

### Query (Continuous)

QMD indexes every markdown file. When anyone searches — through the Explorer, through Claude Code, through the scouts — the wiki is the primary source of answers. Pages must be specific enough that search results are useful, not generic.

### Lint (Weekly, Fridays)

Health check for wiki quality:
1. **Orphan pages** — no inbound links from other pages
2. **Stale pages** — active leads not updated in 30+ days
3. **Gap entities** — mentioned 3+ times across pages but no dedicated page
4. **Contradictions** — claims that conflict across pages
5. **Pipeline sync** — leads in Linear without wiki pages

Machine-readable warnings are synchronized into `state/wiki-warnings.json`.
Markdown files such as `wiki/placement-lint.md`, `wiki/citation-lint.md`, and
`wiki/placement-heal.md` are human-readable views. New warning producers should
write normalized records through `scripts/wiki_warnings.py` so healers,
Telegram summaries, and human reports can share one open/closed warning queue.

## Division of Labor

**Humans decide**: which sources to add, which leads to pursue, whether a contradiction should resolve one way or the other, strategic direction.

**The LLM handles**: cross-references, chronological ordering, deduplication, frontmatter maintenance, index regeneration, source attribution, contradiction flagging, gap detection.

The LLM does the bookkeeping. Humans do the judgment.

## Quality Rules

1. **Always read before writing** — never overwrite a page blindly. Read it first, integrate new information.
2. **Flag contradictions** — if new info conflicts with existing content, add a warning callout. Never silently overwrite.
3. **Cite sources inline** — every factual claim must have an inline citation. See Citation Format below.
4. **Cross-reference** — use `[[slug]]` wiki-links. If page A mentions company B and B has a page, link it. Ensure bidirectional linking.
5. **Reverse chronological** — interaction timelines go newest-first.
6. **No filler** — if a section would just say "No information available", don't include it.
7. **Frontmatter matters** — keep `last_updated`, `sources`, `tags`, `related` current. These drive search relevance and the Explorer sidebar.

## Citation Format

Every factual claim on a wiki page must trace to a source. Use inline citations in square brackets after the claim:

**For KB files (raw .md files in the repo):**
```markdown
Toss has ~30M registered users [shared/partners/northwind-krwq.md]
KTB yields ~2.25% APY [teams/cfo/legal/korea/regulatory-framework.md]
```

**For Linear issues:**
```markdown
Deal moved to Negotiation stage [Linear SALES-96]
```

**For Fireflies transcripts:**
```markdown
Counterparty confirmed ~$100M of trapped local-currency balances [Fireflies:01ABCDEF...]
```

**For Slack/Gmail:**
```markdown
Wire transfer to counterparty completed [Slack #compliance]
```

**Rules:**
- The Overview and Strategic Context sections MUST have citations, not just the Interaction Timeline
- Interaction Timeline entries still use `- **Source**: Type (ID)` as the primary citation for that block
- When a fact is compiled from multiple sources, cite the primary one
- If a source cannot be identified, mark it `[source needed]`

**How it renders:** The EKB Explorer displays citations as Wikipedia-style numbered superscripts. `[shared/partners/acme-bank.md]` becomes `[1]` in the text, with a numbered References section at the bottom of the page. Clicking a number scrolls to the reference; clicking the reference title opens the source document. The raw markdown intentionally uses file paths (not numbers) so pages remain readable outside the Explorer.

## Frontmatter Convention

```yaml
---
title: "Page Title"
type: company | concept | market | analysis | legal | compliance
created: YYYY-MM-DD
last_updated: YYYY-MM-DD
sources:                    # List of source file paths and external refs
  - shared/partners/meetings/2026-04-02-acme-bank-meeting.md
  - teams/cfo/legal/korea/regulatory-framework.md
  - "Linear SALES-96"
  - "Fireflies:01ABCDEFGHJKMNPQRSTVWXYZ0"
sources_count: 4            # Convenience count for search/display
status: active | stale | archived
tags: [relevant, tags]
linear_lead_id: "SALES-XXX" or "LEA-XXX"
pipeline_stage: "Discovery | Proposal | Negotiation | Nurture | Won | Wishlist | Partners"
related:
  - "[[other-page]]"
---
```

## Raw File Provenance

Every raw source file (meeting notes, partner docs, legal analysis, BD materials) should have frontmatter identifying its origin:

```yaml
---
source: fireflies | linear | gmail | slack | attio | authored | external-research | pdf-extract
source_ref: "transcript-id or issue-id or URL"
source_date: YYYY-MM-DD
---
```

This creates the full provenance chain: wiki claim → raw .md file → original source.

## Naming Conventions

- File slugs: lowercase, hyphens, no spaces — `canton-network.md`
- Match Linear lead names where possible
- For people: `first-last.md`
- For concepts: descriptive slug — `custody-models.md`, `ideal-customer-profile.md`

## Contradiction Handling

```markdown
> Warning: **Contradiction** (YYYY-MM-DD): {Source} says X, but this page
> previously stated Y based on {older source}. Needs resolution.
```

Flag it. Don't resolve it. The human resolves contradictions.
