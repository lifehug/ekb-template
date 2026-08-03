# Wiki Schema Reference

Page templates and conventions for the Etherfuse Knowledge Base wiki layer.

## Frontmatter Convention

Every wiki page uses YAML frontmatter:

```yaml
---
title: "Page Title"
type: company | person | concept | market | comparison | analysis
created: YYYY-MM-DD
last_updated: YYYY-MM-DD
sources: 12          # count of raw sources that informed this page
status: active | stale | archived
tags: [custody, korea, stablebond]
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
pipeline_stage: "Discovery | Proposal | Negotiation | Nurture | Won"
related: []
---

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

```markdown
---
title: "{Concept Name}"
type: concept
created: YYYY-MM-DD
last_updated: YYYY-MM-DD
sources: N
status: active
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

```markdown
---
title: "{Market Name} — {Bond Type}"
type: market
created: YYYY-MM-DD
last_updated: YYYY-MM-DD
sources: N
status: active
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

## Analysis Page Template

File: `wiki/analyses/{slug}.md`

For filing back research outputs, pitch analyses, strategic explorations.

```markdown
---
title: "{Analysis Title}"
type: analysis
created: YYYY-MM-DD
last_updated: YYYY-MM-DD
sources: N
status: active
tags: []
context: "Created for {what triggered this analysis}"
related: []
---

# {Analysis Title}

## Context

Why this analysis was done and what question it answers.

## Findings

The actual analysis content.

## Implications

What this means for Etherfuse's strategy or specific deals.

## Sources

What raw sources informed this analysis.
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
