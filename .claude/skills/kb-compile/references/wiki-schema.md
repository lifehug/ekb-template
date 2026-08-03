# Wiki Schema Reference

Page templates and conventions for the Etherfuse Knowledge Base wiki layer.

## Frontmatter Convention

Every wiki page uses YAML frontmatter:

```yaml
---
title: "Page Title"
type: company | person | concept | thesis | market | comparison | analysis
created: YYYY-MM-DD
last_updated: YYYY-MM-DD
sources: 12          # count of raw sources that informed this page
status: active | stale | archived
tags: [custody, korea, stablebond]
pin: true            # OPTIONAL — read FULL source bodies on merge instead of the
                     # default compact evidence capsules (full fidelity for high-care
                     # pages). Set via `./kb pin add|remove <page>`. Distinct from
                     # `maintain`; a pinned page is also never auto-archived.
related:             # cross-references
  - "[[wave-digital]]"
  - "[[custody-models]]"
---
```

## Company Entity Page Template

File: `wiki/entities/companies/{slug}.md`

```markdown
---
title: "{Company Name}"
type: company
created: YYYY-MM-DD
last_updated: YYYY-MM-DD
sources: N
status: active
tags: []
linear_lead_id: "LEAD-XXX"
pipeline_stage: "Partners | Won | Negotiation | Proposal | Discovery | Contacted | In Progress | Nurture | KYB | Investors | Event | Wishlist"
related: []
---

> **Frontmatter contract (compile preserves, does not erode):** Compile carries every
> existing frontmatter field through verbatim, updating only `last_updated`, `sources`,
> and `sources_count`. `type: company` is always set. `pipeline_stage` mirrors the
> company's Linear stage and is sourced at **ingest**, not compile — compile never
> invents or changes it. A company **not on Linear** correctly has **no** `pipeline_stage`;
> the Explorer renders such companies with a neutral **black dot** (every company still
> shows a dot). The canonical stage values above are normalized in
> `ekb-explorer/server.js` (`normalizeStage`) and color-coded in `index.html` (`stageColors`).

# {Company Name}

> **One-line summary**: What they do and why they matter to Etherfuse.

## Overview

2-3 paragraph description: what the company does, their market position,
and the strategic opportunity for Etherfuse. Include relevant context about
their technology, regulatory status, and competitive positioning.

## Our Contacts

| Name | Role | Email | Notes |
|------|------|-------|-------|
| ... | ... | ... | Primary contact, met at Consensus HK |

## Interaction Timeline

Reverse chronological. Every touchpoint compiled from all sources.

### YYYY-MM-DD — {Meeting/Email/Slack: Brief Title}
- **Source**: Fireflies transcript / Gmail / Slack #channel
- **Key points**: What was discussed
- **Decisions**: What was decided
- **Action items**: What needs to happen next (and who owns it)

### YYYY-MM-DD — {Previous Interaction}
...

## Deal Status

- **Current stage**: {from Linear}
- **What we're offering**: Specific Stablebond products or integrations
- **What they need**: Their requirements, pain points, use case
- **Blockers**: What's preventing progress
- **Next step**: The specific next action with date
- **Circle-back date**: {if Nurture stage}

## Strategic Context

How this deal connects to broader Etherfuse strategy:
- Which markets/products does this involve?
- Does this open doors to other partnerships?
- Competitive dynamics (are they also talking to Range, Stripe, etc.?)

## Open Questions

Unresolved questions that need answers before the deal can progress.

## Related Pages

- [[concept-page]] — why it's related
- [[other-company]] — how they're connected
- [[market-page]] — relevant market context
```

## Person Entity Page Template

File: `wiki/entities/people/{slug}.md`

Use sparingly — only for key external contacts who span multiple deals or have strategic importance.

```markdown
---
title: "{Person Name}"
type: person
created: YYYY-MM-DD
last_updated: YYYY-MM-DD
sources: N
status: active
tags: []
related: []
---

# {Person Name}

- **Role**: {Title} at {Company}
- **Email**: {if known}
- **Met via**: {How we first connected}
- **LinkedIn**: {if known}

## Context

What we know about this person's role, influence, and relevance to Etherfuse.

## Interaction History

Brief reverse-chronological log (link to company page for full details).

## Notes

Anything useful for future interactions — communication preferences,
interests, things they've expressed opinions about.
```

## Concept Page Template

File: `wiki/concepts/{slug}.md`

Concepts are **domains of knowledge / framings** relevant to us. They are maintained by the
compile engine (delta propagates extracted concepts; walk maintains them — `CONCEPT_MERGE_SYSTEM` / `write_concept_pages` in
`scripts/wiki_compile.py` — that prompt is the source of truth). `origin` records who created
the page: `human` (hand-seeded) or `ai` (auto-created from extraction). `maintain: true` is a
human pin — never removed, always improved. Unpinned `origin: ai` concepts that the corpus no
longer supports are **soft-archived** (`status: archived`, kept on disk, hidden from the index),
never hard-deleted. No page is frozen: the engine follows the evidence and surfaces
`> ⚠️ Evidence update …` when a prior claim weakens (truth-seeking over preserving a prior take).

```markdown
---
title: "{Concept Name}"
type: concept
maintain: true          # human pin (omit / false for AI-added concepts)
origin: human | ai
created: YYYY-MM-DD
last_updated: YYYY-MM-DD
sources: N
status: active | archived
tags: []
related: []
---

# {Concept Name}

> **One-line definition**: What this concept is.

## Why It Matters for Etherfuse

How this concept is relevant to our business, products, or strategy.

## How It Works

Technical or business explanation, calibrated for a BD team member
who needs to discuss this confidently with partners.

## Across Our Markets

How this concept manifests differently across Mexico (CETES),
Brazil (TESOURO), Korea (KTB), UK (GILTS), US (USTRY).

| Market | How It Works | Key Differences |
|--------|-------------|-----------------|
| Mexico | ... | ... |
| Korea  | ... | ... |

## Key Tradeoffs & Open Debates

What are the tensions or unresolved questions in this space?

## Related Entities

Which companies, people, and deals involve this concept?

- [[company-a]] — context
- [[company-b]] — context
```

## Market Page Template

File: `wiki/markets/{slug}.md`

One page per **country/jurisdiction**. Etherfuse intends to launch everywhere eventually, so a
market page is valuable even before a token exists there — it accumulates country insight.
Maintained by delta (extracted markets) and walk/full (all markets) (`MARKET_MERGE_SYSTEM` / `write_market_pages` in
`scripts/wiki_compile.py` is the source of truth). **AI-curated** like concepts: a country page is
auto-created (`origin: ai`) once the corpus shows real signal, and every market is enriched as
information arrives. Live/pipeline markets are human-pinned (`maintain: true`); markets are **not**
auto-archived — insight only accumulates. `market` = country name (drives the Explorer sidebar
label); `token` = the token/instrument name, set **only where a token actually exists** (the sidebar
shows "Country — TOKEN" when present, just "Country" otherwise). Unlike theses, market pages MAY
draw on and cite `teams/cfo/legal/` (country regulatory + market-sizing) — but never
`compliance/`, treasury, executive, or ai content.

```markdown
---
title: "{Country}{ — TOKEN if any}"
type: market
market: "{Country}"          # drives the sidebar label
token: "CETES"               # OMIT for insight-only / pre-token markets
maintain: true               # human pin for live/pipeline markets (omit for AI-added)
origin: human | ai
created: YYYY-MM-DD
last_updated: YYYY-MM-DD
sources: N
status: research | pre-launch | active
tags: []
related: []
---

# {Market Name} — {Bond Type} Stablebond

## Market Overview

Country-level context: bond market size, yield environment, regulatory
framework, and why this market is attractive for Stablebonds.

## Our Product

- **Stablebond type**: {CETES/TESOURO/KTB/GILTS/USTRY}
- **Chains deployed**: {Solana/Stellar/Base}
- **Custody partner**: {who holds the underlying bonds}
- **Current AUM**: {if known}

## Regulatory Status

- **Cleared**: What approvals we have
- **In progress**: What we're working on
- **Risks**: Known regulatory risks or upcoming changes

## Key Partners in This Market

Links to entity pages for partners operating in this market.

## Competitive Landscape

Who else is doing tokenized bonds in this market?

## Timeline

Key milestones — launch dates, regulatory approvals, partnership signings.
```

## Comparison Page Template

File: `wiki/comparisons/{slug}.md`

```markdown
---
title: "{Subject A} vs {Subject B}"
type: comparison
created: YYYY-MM-DD
last_updated: YYYY-MM-DD
sources: N
status: active
tags: []
related: []
---

# {Subject A} vs {Subject B}

## Summary

2-3 sentence summary of the key differences and which is better for what.

## Comparison

| Dimension | {A} | {B} |
|-----------|-----|-----|
| ... | ... | ... |

## Analysis

Deeper discussion of tradeoffs, with citations to source pages.

## Implications for Etherfuse

What this comparison means for our strategy or positioning.
```

## Thesis Page Template

File: `wiki/theses/{slug}.md`

Theses are **human-seeded standing questions** Etherfuse has committed to continually
re-answer (e.g. Ideal Customer Profile, "Next 5 Markets to Enter", Top 10 Targets). **Humans own
the list** — the compile engine never creates or deletes thesis files; it only improves each one
by walk/focus/full (`THESIS_IMPROVE_SYSTEM` / `write_thesis_pages` in `scripts/wiki_compile.py`
is the source of truth). Theses are **general tier**, so they are fed a strictly general corpus
(`shared/` + compiled `wiki/`) and may cite only `shared/`/`wiki/` paths — never finance/exec/ai.
Truth-seeking: when evidence changes the answer, the engine changes it and notes `> ⚠️ Update …`.
If a page has a `consumed_by` field, a downstream tool parses it (e.g. the scout topic rotation,
the Explorer homepage) — the engine preserves that machine-readable list structure.

One-off research briefs are NOT theses — file those in `shared/research/`.

```markdown
---
title: "{Standing Question}"
type: thesis
maintain: true
origin: human
consumed_by: "optional — tool/path that parses this page; engine preserves its list structure"
created: YYYY-MM-DD
last_updated: YYYY-MM-DD
sources: N
status: active
tags: []
related: []
---

# {Standing Question}

> **Standing question:** The question we commit to keep re-answering.

## Current Answer

The best current answer, ranked/prioritized where the question calls for it. Inline [citations]
to general-tier sources only.

## Why / Rationale

The evidence and reasoning behind the current answer.

## What Would Change It

Leading indicators and open questions whose answers would shift the conclusion.

## Related Pages

- [[page]] — why it's related
```

## Cross-Reference Conventions

- Use `[[slug]]` wiki-link syntax for internal references
- When mentioning an entity that has a page, always link it
- Every page's `related` frontmatter should list its most important links
- Backlinks are bidirectional: if A links to B, B's related section should include A

## Contradiction Handling

When new information conflicts with existing wiki content:

```markdown
> ⚠️ **Contradiction** (YYYY-MM-DD): {Source} says X, but this page
> previously stated Y based on {older source}. Needs resolution.
```

Do NOT silently overwrite. Flag it. The team resolves contradictions manually.

## Naming Conventions

- File slugs: lowercase, hyphens, no spaces: `canton-network.md`
- Match Linear lead names where possible
- For people: `first-last.md`
- For concepts: descriptive slug: `custody-models.md`, `market-making.md`
