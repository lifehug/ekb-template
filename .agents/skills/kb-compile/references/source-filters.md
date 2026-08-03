# Source Qualification Filters

Rules for how sources feed into wiki pages. Every source file has a `source_trust` field in its frontmatter (`authoritative | corroborated | reported | opinion`) — this file explains what the wiki compiler is allowed to do with each tier.

The core principle: **raw sources are the historical record; wiki pages are the compiled company understanding.** The wiki must not promote opinions, one-off claims, or interpersonal arguments to authoritative statements. The `source_trust` tier governs how a source can appear on a wiki page.

## Trust tiers

| Tier | Meaning |
|---|---|
| `authoritative` | Official documents, signed contracts, counsel opinions, regulator correspondence, authored briefings, subject-matter-expert Fireflies on-topic. The source IS the fact. |
| `corroborated` | Structured system-of-record content — Linear tickets, Attio deals, release notes. Represents agreed state, but not a subject-matter authority. |
| `reported` | Single-source statements from neutral observers — Fireflies with external hearsay, internal-only meetings, general Gmail threads, Slack deal updates. One mouth, one claim. |
| `opinion` | Personal opinions, venting, speculation, interpersonal arguments, rhetorical claims. Preserved in raw source for history; **never flows into wiki synthesis.** |

See `.claude/skills/kb-ingest/SKILL.md` Step 6b for the source → default trust mapping. Fireflies trust is attendee-dependent — external expert on their domain is `authoritative`, internal-only is `reported`.

## Synthesis gate — what each tier may do on a wiki page

| Trust | Stated as fact? | Attributed quote? | Sole source for a claim? |
|---|---|---|---|
| `authoritative` | Yes | Yes | Yes |
| `corroborated` | Yes | Yes | Yes if 2+ `corroborated` sources agree on the claim |
| `reported` | Only with corroboration (2+ `reported` OR 1 `corroborated+`) | Yes, with attribution ("per the Apr 15 call with Christos…") | No — a single `reported` source gets attributed, not stated as fact |
| `opinion` | No | **No** | No — `opinion` sources are skipped during wiki synthesis |

**Attributed quote format:** `per the YYYY-MM-DD <source_type> (<source_ref>), <who> said <what>`. The attribution makes it clear the claim is a report, not a company-held fact.

**Contradictions:** when 2+ `corroborated`+ sources disagree, add a `> ⚠️ Contradiction` callout on the wiki page rather than silently picking one. Cite all conflicting sources.

## Backward compatibility

A source file missing the `source_trust` frontmatter field is treated as `reported` by the compiler. This covers existing files written before the tagging cutover. Do not backfill — tag forward only.

## What still gets skipped at the content level

Even within a trusted source, the compiler should skip:

- **Credentials and secrets** — already handled by `config/exclusions.md` redaction at ingest; shouldn't appear in raw files. If they do, skip the span.
- **Personal data** — home addresses, personal phone numbers, family details. Already redacted mechanically; skip any residual at synthesis.
- **Small talk and pleasantries** — greetings, "how are you", scheduling back-and-forth, "can you hear me?". These carry no facts.
- **Duplicate information** — if the same fact appears across multiple sources, compile once and cite all sources in the citation list.

## The 30-day test

Even for `authoritative` content, apply:

> **"Would this still be true and useful in 30 days?"**

If yes, compile it. If no (e.g., a specific meeting-time detail, a one-day stock price), skip.

## Per-source notes

### Fireflies
Trust depends on attendees and topic — inspect before using:
- External subject-matter expert on their domain (BMA rep on BMA rules, Northwind exec on Korean securities) → `authoritative`.
- External attendee discussing a third party → `reported` (hearsay).
- Internal-only (team status, standup, retro, 1:1s) → `reported`. Needs corroboration to promote to wiki; often the whole artifact is `opinion`-adjacent.
- Heated arguments / venting in any meeting → classify the artifact `opinion`; skip from synthesis.

### Linear
Comments, issue bodies, lead-sync auto-comments default to `corroborated` — structured system of record. Extract decisions, status changes, action items.

### Slack
Deal updates, decisions, shared links → `reported`. Casual chatter / memes / reactions / interpersonal disputes → `opinion`. The ingest classifier decides per message or per thread.

### Gmail
From a subject-matter authority (regulator, counsel, signed business counterparty) → `authoritative`. General external correspondence → `reported`. Automated notifications / newsletters → skip at ingest, never make it to the compiler.

### Attio
Deal records, structured notes, event list entries default to `corroborated`. Compile substantive business fields; skip system metadata.

### Authored / external-research
The author/researcher stands behind the claim → `authoritative` by default. These files often already have inline citations; preserve them.
