---
name: kb-research
description: Produce an authoritative research brief on a specific question by going to the internet first, then pulling from EKB and other named sources, synthesizing with citations. Use when the user says "research X", "produce a brief on Y", "flow of funds for Z", "who are the top companies for…", or when a meeting action item calls for a deliverable. Also use whenever you are doing any discovery work (web searches, Google Drive pulls, PDF analysis) before adding content to the EKB — /kb-research preserves raw context, /kb-add does not. Complements /kb-ingest (which captures raw source data); /kb-research goes out, learns, and stores both raw context and a synthesized brief.
argument-hint: "<question> [--sources web,ekb,fireflies,gmail,linear,slack,telegram,attio,google-drive] [--meeting <fireflies-id>] [--for <audience>]"
---

# Produce a research brief

This skill takes a question, **goes to the internet first**, stores raw context, then synthesizes and writes two outputs:
1. **Raw context files** in `shared/research/raw/` — every external page, PDF, or doc fetched, stored verbatim so the EKB doesn't depend on external URLs staying live
2. **Synthesized brief** in `shared/research/<topic>.md` (or the appropriate tier dir) — the answer, with inline citations pointing to the raw context files

The self-reinforcing flywheel: raw context files are QMD-indexed, so future queries find them instantly instead of re-fetching the internet. Every brief also feeds `wiki_compile.py` when updating entity/concept pages.

**Use this skill vs /kb-add:**
- `/kb-research` — when you are doing ANY discovery step (searching, fetching, reading external sources). This is the right tool even if the final output is small.
- `/kb-add` — ONLY when content is already in hand and there is zero discovery involved (e.g. the user pastes text they already have).

**Unattended counterpart:** `scripts/research.py` + `cron/research.sh` — runs a live web pass via the model router's `search` role (Grok built-in search). Queue questions in **`shared/research/queue.yaml`** (committed — anyone adds + pushes; the research machine processes nightly) or `research-queue.yaml` (per-machine, gitignored). Queue items support `tier:` and `requested_by:`.

## Access tiers (same rules as /kb-ingest — read before writing)

Five tiers, path-enforced in `ekb-explorer/server.js:levelForPath()`:

| Tier | Directories | Default for research briefs |
|---|---|---|
| `general` | `shared/research/`, `shared/bd/`, `wiki/`, `teams/sales/` | 99% of briefs start here |
| `finance` | `teams/cfo/docs/research/` | Briefs about treasury, legal posture, compliance strategy |
| `tech` | `teams/cto/docs/research/` | Rare — architectural/security analysis |
| `marketing` | `teams/cmo/docs/research/` | Rare — campaign/positioning research |
| `executive` | `teams/ceo/docs/research/` | Fundraising strategy, M&A analysis, sensitive partnership positioning |

When the brief's content is ambiguous, **pick the more restrictive tier.** A brief that mostly synthesizes public info but ends with sensitive strategic recommendations belongs in the higher tier.

## Storage rule (Research Engine Contract)

kb-research is a registered research engine (`config/research-engines.yaml`). ALL storage — raw context files AND the brief — goes through the deposit layer, never hand-written frontmatter:

```bash
echo "$page_text" | python3 -m lib.deposit raw --engine kb-research \
    --source web --source-ref "<URL>" --slug <source-slug>
cat brief.md | python3 -m lib.deposit brief --engine kb-research \
    --slug <topic-slug> --title "<question>" --source "label=ref" [--tier finance]
```

Deposit computes paths, fills the frontmatter contract, redacts, and is idempotent; it hard-refuses invalid deposits with the fix in the error. The frontmatter/tier guidance below describes what deposit produces — do not reimplement it. Verify with `python3 scripts/research.py --lint kb-research`.

## Steps

### 1. Clarify the question

If the user's prompt isn't a crisp question, tighten it into one sentence. Good brief questions are narrow and answerable:

- ✓ "What's the flow of funds for a multinational's trapped-cash repatriation from Brazil using Etherfuse Stablebond rails?"
- ✓ "Who are the top 15 LatAm fintechs we should engage in Q2 for Stablebond distribution, ranked by fit?"
- ✗ "Research LatAm" (too broad — push back)
- ✗ "What should we do about <counterparty>?" (ambiguous — narrow to a specific decision)

If the question is genuinely broad and exploratory, offer to break it into 2-3 sub-briefs.

### 2. Identify sources

Default source order — **web first, EKB second**:

1. **Web** (primary) — `WebSearch` + `WebFetch`. Start here unless the user says otherwise. This is where new information lives.
2. **EKB** — `qmd query` before fetching the web to avoid re-researching what's already known. If QMD returns a strong hit (score > 80%), use it and skip web fetching for that sub-question. But do not skip web entirely — the EKB may be stale or incomplete.
3. **Google Drive** — `mcp__claude_ai_Google_Drive__search_files` + `read_file_content` for internal docs
4. **Fireflies** — meeting transcripts (specific IDs or time-ranged search)
5. **Gmail** — relevant threads
6. **Linear** — issues/docs/projects
7. **Slack** — channels or DMs
8. **Telegram** — groups via Threadtap
9. **Attio** — CRM notes/meetings/emails/call recordings

If the user named sources explicitly, honor that order. If this brief was triggered by a specific meeting (Fireflies `--meeting <id>`), pull that transcript first — it anchors the question, then continue with web.

### 3. Query the EKB first

Before pulling any external source, run `qmd query "<question>" -n 10` to see what's already in the KB. Existing research, partner pages, wiki entities, regulatory docs — they're all fair game and must be cited if used. Read the top hits in full.

Report to the user what you found in the EKB before pulling more sources. They may cancel the rest of the pull if the EKB already answers the question.

### 4. Pull external sources

For each source the user named (or that the EKB didn't fully answer), use the appropriate MCP tool:

- Fireflies → `mcp__claude_ai_Fireflies__fireflies_get_transcripts` with date/keyword filters, or `fireflies_get_transcript` for a specific one
- Gmail → Gmail MCP
- Linear → `mcp__claude_ai_Linear__list_issues` / `list_documents` / `get_project`
- Slack → Slack MCP search tools
- Telegram → `mcp__claude_ai_Threadtap__search_telegram`
- Attio → `mcp__claude_ai_Attio__search-*` (notes, emails, meetings, call recordings)
- Web → `WebSearch` + `WebFetch` for specific URLs

Keep a running source-label list. Every finding must trace back to at least one labeled source.

### 4b. Store raw context before synthesizing

For every external source fetched (web page, PDF, Google Drive doc, scraped content), write the raw extracted content to the EKB **before** synthesizing. This creates an audit trail and makes the brief self-contained even if original URLs go away. QMD indexes these files — future research finds them instead of re-fetching the internet.

**Where raw context goes:**
- General research → `shared/research/raw/YYYY-MM-DD-<source-slug>.md`
- Finance-tier content → `teams/cfo/docs/research/kb-research/raw/YYYY-MM-DD-<source-slug>.md`
- Executive-tier content → `teams/ceo/docs/research/kb-research/raw/YYYY-MM-DD-<source-slug>.md`

**Frontmatter for raw context files:**
```yaml
---
source: web | pdf-extract | google-drive
source_ref: "<URL or file ID>"
source_date: YYYY-MM-DD
source_trust: reported
---
```

**What to write:** the full extracted text of the page/doc, minimally cleaned (remove nav/ads/boilerplate, keep all content). Do NOT summarize here — summarization happens in the brief. Use the filename as the slug: `2026-06-04-brale-xyz-about.md`, `2026-06-04-mxne-proposal-pdf.md`.

**Skip this step for sources already in the EKB** (Fireflies transcripts that went through ingest, Linear issues, existing EKB files) — they already have a home. Also skip for Attio/Gmail/Slack MCP sources — those are logged by their own systems.

The synthesized brief cites raw context files via `[[shared/research/raw/...]]` wiki-links in its `related:` and `sources:` frontmatter.

### 5. Synthesize the brief

Produce ONE document with this structure (full template in `shared/research/README.md`):

```markdown
---
type: research
source: authored | external-research | synthesis
source_date: YYYY-MM-DD
source_trust: authoritative   # briefs are the KB's authored ground truth; use corroborated if findings are thin
level: <tier>
produced_by: kb-research
audience: "<audience>"
triggered_by: "<fireflies:id | linear:issue | ad-hoc>"
related: [...]
sources: [...]
tags: [...]
---

# <Question / topic>

## Executive summary
<1-2 paragraphs — the answer up front. Don't bury the lede.>

## Context
<Why this research was commissioned; what triggered it; what's at stake>

## Findings
### Finding 1: <headline claim>
<Evidence + inline citation markers [1], [2], …>

### Finding 2: …

## Recommendation / answer
<The thing the audience should do, informed by the findings. Be directive.>

## Open questions
<What we couldn't answer; what to revisit; what to ask whom>

## References
[1] <Source label> — <ref (URL / transcript ID / EKB path)>
[2] …
```

**Quality bar for a brief:**
- Lede up front — executive summary answers the question in ≤200 words
- Every claim cited — no floating assertions
- Recommendations are specific and actionable, not vague ("consider exploring…" is weak; "pursue the Brazil SPSAV partnership track with B3 by 2026-07-01" is strong)
- Length fits the question — a flow-of-funds might be 300 lines with diagrams; a target list might be 60 lines with a table
- Use tables for lists (targets, features, comparisons). Use prose for reasoning.

### 6. Route by tier

Default destination: `shared/research/<topic-slug>.md` (general tier).

**Split or elevate if:**
- Content includes strategic/investor/board/personnel topics → `teams/ceo/docs/research/<slug>.md` (executive tier). Often a partnership-strategy brief for an in-flight negotiation belongs here, while the public flow-of-funds piece stays in `shared/research/`.
- Content includes deep AML/KYC/treasury/jurisdictional legal analysis for issuer jurisdictions → `teams/cfo/docs/research/<slug>.md` (finance tier) or split (most of brief in shared, legal/compliance extract in finance — same pattern as `/kb-ingest` cross-domain split rule).

**Show the routing decision to the user before writing.** Explain the tier choice. If splitting, explain what goes where.

### 7. Write with frontmatter + citations

- Required frontmatter: `type`, `source`, `source_date`, **`source_trust`** (briefs default `authoritative` — without it compile demotes the brief to `reported` and can only quote it, never state its findings as fact), `level`, `produced_by`, `audience`, `triggered_by`, `sources` (array), `related`.
- `sources` is an ARRAY of `{label, ref}` objects — this is what makes the brief self-auditing. Every `[N]` citation in the body maps to an entry here.
- `related` is an array of wiki-link paths to KB pages the brief references or extends.

### 8. Cross-link back

For every EKB file cited in the brief, consider adding a `related:` frontmatter entry there pointing BACK to the new brief. This is optional for v1 (manual touch-up) but eventually `wiki_compile.py` should do it automatically.

### 9. Run lint

```bash
python3 scripts/lint.py --target raw --type placement # advisory review report if desired
```

For `shared/research/` briefs, full lint (or at least a lint of the new file) to catch level-mismatch and exclusion flags.

### 10. Remind to commit

Say: "Brief written to `<path>`. Run `/kb-commit` to push across repos. Related EKB pages that should eventually link back: <list>. Want me to update those links now, or leave for the next `wiki_compile.py` run?"

Do NOT auto-commit.

## Naming

Filename: `<topic-slug>.md` — no suffix, slug matches the question's core noun phrase. Examples:

- `meta-brazil-repatriation-flow-of-funds.md`
- `latam-stablebond-top-targets-q2-2026.md`
- `korea-ktb-distribution-partners.md`
- `tokenized-tbills-competitive-landscape.md`
- `b3-non-resident-account-path.md`

Use date suffixes (`-q2-2026`, `-2026-04`) ONLY when the brief is time-bound (target lists, quarterly landscapes). Timeless flow-of-funds or landscape briefs stay date-free so revisions overwrite.

## Examples

**"Research flow of funds for a trapped-cash repatriation from Brazil"**
→ Trigger: ad-hoc. Sources: EKB (the counterparty engagement memory, Brazil regulatory framework, exchange partner files), Fireflies (the negotiation transcript), external (CMS/GLI on Brazilian FX rules, IOF treatment). Synthesize into `shared/research/brazil-repatriation-flow-of-funds.md` (general — flow-of-funds is typically shareable). If the brief includes sensitive deal terms, elevate the "deal-specific" section to `teams/ceo/docs/research/<counterparty>-deal-terms.md` and keep the public flow-of-funds in shared.

**"Top 15 LatAm companies we should engage for Stablebond distribution this quarter"**
→ Sources: EKB (existing top-10-targets, partner pages, market research), Attio (CRM search for LatAm segment), Fireflies (recent demos + pitches to LatAm prospects), web (competitive landscape). Output: `shared/research/latam-stablebond-top-targets-q2-2026.md` with a ranked table + per-company rationale.

**"I need a competitive brief on tokenized T-bill providers for a board discussion"**
→ This is executive-bound. Output: `teams/ceo/docs/research/tokenized-tbills-competitive-landscape.md` (executive tier) with the strategic recommendation. If a subset of the research is public-safe (just the market landscape without our positioning), ALSO write `shared/research/tokenized-tbills-market-landscape.md` (general) and cross-link.

**Meeting follow-up**: "We had a call with Northwind Securities (Fireflies: 01X...), action item was 'produce a brief on KTB distribution options in Korea'"
→ Run with `--meeting 01X...`. Skill pulls that transcript, uses its action item as the question frame, pulls EKB (korea-ktb wiki, Northwind partner file) + external sources, writes `shared/research/korea-ktb-distribution-options.md`. `triggered_by: fireflies:01X...` in frontmatter — future `wiki_compile.py` can see the provenance chain.

## What this skill does NOT do

- Does NOT persist raw source data. The brief cites sources; if the user wants raw data in the EKB, they run `/kb-ingest` separately (the two skills compose).
- Does NOT write multiple briefs per invocation. One brief per run — if the question needs decomposing, ask the user to split it.
- Does NOT auto-commit.
- Does NOT invent sources or citations. If a claim can't be sourced, flag it in "Open questions" — do not make it up.
- Does NOT edit existing briefs in place unless the user explicitly says "update X". Default is to write a new brief; overwriting is a conscious choice.
