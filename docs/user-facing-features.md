# EKB User-Facing Features

This guide maps every operator-facing EKB feature to a practical use case, the command or website surface to use, and the output to expect.

## Quick Choice

| Need | Use | Output |
|---|---|---|
| Ask what the company already knows | Explorer Search / Ask | Answer with source references |
| Browse maintained company, market, concept, legal, compliance, thesis, person, or synthesis pages | Explorer Wiki | Compiled page with citations and related pages |
| Produce a cited one-off brief | `/kb-research` or `python3 scripts/research.py` | Deposited research brief under `shared/research/` or a restricted team path |
| Pull new source material from connected systems | `/kb-ingest` or `python3 -m lib.ingest` | Routed raw source markdown with trust, tier, redaction, and splits |
| Store content already in hand | `/kb-add` or `python3 -m lib.ingest --add` | Routed source markdown from pasted text, docs, or extracted PDFs |
| Turn raw sources into maintained wiki pages | `/kb-compile` or `python3 scripts/wiki_compile.py` | Updated `wiki/` and team wiki pages |
| Find cross-corpus opportunities and risks | `/kb-synth` or `python3 scripts/synthesize.py` | Executive-only synthesis pages in `teams/ai/synthesis/` |
| Refresh rates, yields, TVL, or other stale market facts | `/kb-fresh` or `./kb fresh` | Fresh brief, raw snapshots, and `shared/volatile.md` |
| Review routing, tier, exclusion, and citation problems | `/kb-lint`, `/kb-classify`, Explorer Review | Human review queue and warning reports |
| Publish the current EKB Explorer | `/kb-deploy` or `cron/deploy.sh` | Fly.io deployment with build metadata smoke check |
| Save changes across repos | `/kb-commit` or `./kb commit` | Commits and pushes main plus local nested private repos |
| Inspect team context, access, and exclusions | `./kb context`, `./kb status`, `./kb teams`, `./kb exclude` | Team-specific context files and access/routing visibility |
| Add or change teams and access tiers | `/team` or `./kb team` | Updated team/access config and scaffolded team directories |
| Set up a teammate or local source | `./kb onboard`, `/setup-gmail`, `/setup-scouts` | Local credentials/config for safe EKB use |
| Run recurring research engines | `/xscout`, `/linkedin-scout`, `/meeting-prep`, `/new-research-engine` | Deposited briefings plus optional external deliverables |

## Website Explorer

### Use Case: Answer a Question From Existing Knowledge

Use the Search page when you want a sourced answer without manually opening files.

Example prompt:

```text
What is our custody model in Korea?
```

What happens:
- The explorer searches QMD first and falls back to text search if QMD is unavailable.
- Results are filtered by your authorized access level before they reach the answer step.
- If `ANTHROPIC_API_KEY` is configured, the explorer streams a concise answer and source references.

Good for:
- Preparing before a call.
- Checking what EKB already knows before commissioning new research.
- Finding the source page behind a remembered claim.

### Use Case: Read the Compiled Wiki

Use the Wiki tab when you want the maintained source of truth rather than a one-off answer.

Main sections:
- Companies: partners, leads, investors, competitors, and customers.
- Concepts: durable domains such as custody, compliance, market making, treasury strategy, and stablecoin collateral.
- Theses: standing strategic questions such as ICP, next markets, and top targets.
- Markets: per-country and per-instrument pages.
- Legal and Compliance: public-safe compiled finance pages.
- People: strategically relevant external contacts.
- Synthesis: executive-only cross-corpus findings.

Example workflow:

1. Open Wiki.
2. Expand Companies.
3. Open a prospect page.
4. Check deal status, interaction timeline, related pages, and citations.
5. Open cited raw sources from the references when you need provenance.

### Use Case: Review Warnings and Access

Use the avatar menu for Review and Settings.

Review includes:
- Judge escalations from compile when the accept-only-if-better gate needs human judgment.
- Placement and citation lint reports for admins.
- Settings and current role grants.
- Admin user management when your account has admin rights.

Example workflow:

1. Open the avatar menu.
2. Review escalations first because they represent proposed page changes that were not auto-accepted.
3. Review lint flags next: misplaced content, exclusion hits, level mismatches, low-confidence routes, and broken citations.
4. Use `./kb lint-review` locally for file-moving or ignore-list actions.

## Research

### Use Case: Produce an Authoritative Brief

Use research when you have a question that requires synthesis across EKB, web, and optionally connected sources.

Example:

```bash
python3 scripts/research.py \
  --question "Who are the top LatAm fintechs we should engage for Stablebond distribution this quarter?" \
  --slug latam-stablebond-top-targets-q2-2026 \
  --sources web,ekb \
  --for "BD team"
```

Expected output:
- A cited brief under `shared/research/` by default.
- A restricted brief under `teams/cfo/docs/research/`, `teams/ceo/docs/research/`, `teams/cto/docs/research/`, or `teams/cmo/docs/research/` when the topic requires a private tier.
- Source records and frontmatter that let compile reuse the brief later.

Use research for:
- Market landscapes.
- Ranked target lists.
- Flow-of-funds analysis.
- Board or executive decision briefs.
- Meeting action items that require a written answer.

Queued research:

```bash
python3 scripts/research.py --queue --max-items 3
```

Use queued research when a question should be answered by the research machine during the nightly run instead of answered immediately. Queue items live in committed research queue files, then the runner deposits the resulting brief before compile.

Do not use research when the data is already in hand and just needs storage. Use Add instead.

## Ingest

### Use Case: Pull Recent Source Material

Use ingest when source material lives in a connected system such as Fireflies, Gmail, Linear, Slack, Attio, or Telegram.

Interactive preview:

```bash
MANIFEST=$(mktemp /tmp/ekb-ingest-XXXXXX.jsonl)
python3 -m lib.ingest --source fireflies --since 3d --dry-run --save-manifest "$MANIFEST"
```

After reviewing decisions:

```bash
python3 -m lib.ingest --from-manifest "$MANIFEST"
```

Cron path:

```bash
python3 -m lib.ingest --cron
```

What ingest does:
- Fetches artifacts from enabled sources in `sources.yaml`.
- Classifies each artifact into a destination path.
- Derives the access tier from the path.
- Sets `source_trust`.
- Applies redaction and hard-skip rules.
- Writes sanitized primary files plus restricted splits when content crosses tiers.

Use ingest for:
- "Ingest my Fireflies from the last 3 days."
- "Pull Linear and Gmail since last Monday."
- "Ingest the Korea KTB material for tomorrow's prep."

## Add

### Use Case: Store Content Already in Hand

Use Add when you already have the material: pasted notes, a partner document, an extracted PDF, or a manually authored note.

Examples:

```bash
python3 -m lib.ingest --add partner-notes.md --add-source authored --dry-run
python3 -m lib.ingest --add partner-notes.md --add-source authored
```

Pasted content:

```bash
echo "<content>" | python3 -m lib.ingest --add - --add-title "Northwind custody terms"
```

What Add does:
- Uses the same classify, redact, route, and write path as ingest.
- Applies provenance using `--add-source`.
- Lets you hint trust with `--add-trust`, while the classifier makes the final routing decision.

Use Add for:
- A partner sends a PDF and you extracted the text.
- Someone pastes meeting notes into chat.
- A teammate wrote a short memo that should compound into the EKB.

## Compile

### Use Case: Update the Wiki From Raw Sources

Use compile after ingest, add, research, or fresh creates new source material.

Nightly-style delta:

```bash
python3 scripts/wiki_compile.py delta
```

Focused update:

```bash
python3 scripts/wiki_compile.py focus northwind
```

Maintenance walk:

```bash
python3 scripts/wiki_compile.py walk --budget-usd 5
```

What compile does:
- Reads source files and `source_trust`.
- Creates or updates compiled wiki pages.
- Preserves source-tier boundaries.
- Adds citations and cross-links.
- Runs every write through the accept-only-if-better gate.
- Records rejections and escalations for review.

Use compile for:
- "Update the Northwind page after the latest call."
- "Create wiki pages for newly ingested partner meetings."
- "Refresh stale legal or compliance pages."

## Synthesis

### Use Case: Find Non-Obvious Connections

Use synthesis after compile when you want the system to probe for strategic connections, opportunities, risks, or contradictions that no single page states.

Examples:

```bash
python3 scripts/synthesize.py --entity canton
python3 scripts/synthesize.py --probes 2 --budget-usd 4
python3 scripts/synthesize.py --dry-run
```

Expected output:
- New findings under `teams/ai/synthesis/`.
- `ai` tier only, because synthesis can read finance and executive context.
- Deduped findings, cited back to source paths.

Use synthesis for:
- "Find connections around Korea KTB."
- "Probe the latest partner graph for hidden risks."
- "What opportunities emerge from recent compile output?"

## Fresh

### Use Case: Refresh Volatile Market Facts

Use Fresh when the answer depends on current APYs, rates, TVL, or other facts with a shelf life.

Examples:

```bash
./kb fresh
./kb fresh --force
./kb fresh --dry-run
```

Engine-only mode:

```bash
python3 scripts/fresh.py --force
```

Expected output:
- Current brief: `shared/research/fresh-volatile-market-data.md`
- Raw snapshots under `shared/research/raw/`
- Compatibility view: `shared/volatile.md`
- Telemetry under `logs/research-engines/fresh.jsonl`

Use Fresh for:
- Stablebond APY checks.
- Market TVL refreshes.
- Central bank rate refreshes.
- Wiki citations that need current volatile data.

## Lint, Classify, and Review

### Use Case: Check Whether Content Is in the Right Place

Fast placement lint:

```bash
python3 scripts/lint.py
```

Full review:

```bash
python3 scripts/lint.py --target both --type both --full
```

LLM tier classification:

```bash
python3 scripts/lint_classify.py --full
```

Interactive local review:

```bash
./kb lint-review
```

What these checks catch:
- Misplaced content.
- Exclusion pattern hits.
- Path/frontmatter level mismatch.
- Low-confidence routes.
- Semantic tier mismatches.
- Broken citations and warning records.

Use review before:
- Deploying a large new ingest batch.
- Committing sensitive routing changes.
- Tightening routing rules after repeated placement confusion.

## Context, Status, and Exclusions

### Use Case: Inspect What a Team Can See

Team context and access commands help operators understand what will be visible to a specific team or machine.

Examples:

```bash
./kb context cfo
./kb status
./kb status cmo
./kb teams
./kb exclude cfo
```

Expected output:
- `context <team>` builds a team-specific context file for agent use.
- `status` shows team membership and local state.
- `teams` lists configured teams and their access.
- `exclude <team>` shows exclusion rules that affect routing, redaction, and trust downgrades.

Use these commands when:
- A teammate asks why a file is or is not visible.
- You are debugging a routing or lint issue.
- You need to verify a private team repo is represented correctly.
- You are preparing an agent context for a team-scoped task.

## Deploy

### Use Case: Publish the Current Explorer

Use deploy from the designated deploy host only.

Interactive:

```bash
./scripts/deploy.sh
```

Cron:

```bash
cron/deploy.sh
```

What deploy checks:
- Host guard: `EKB_DEPLOY_HOST=1` or `~/.ekb-deploy-host`.
- Clean and synced main and nested private repos.
- `flyctl` auth.
- Required private repos are present.
- Build metadata after deploy matches the shipped commit.

Use deploy for:
- Shipping new compiled wiki output.
- Shipping new explorer features.
- Publishing docs changes like this guide.

## Commit, Pull, and Push

### Use Case: Save EKB Changes Across Repos

Use the `kb` wrapper instead of hand-rolling repo lists.

```bash
./kb commit
./kb commit --no-push
./kb pull
./kb push
```

What it handles:
- Main repo plus nested private repos present on the machine.
- Timestamped commit messages.
- No-op behavior when a nested private repo is not cloned.
- Push/pull workflows that keep generated KB changes moving.

Use commit after:
- Ingest writes files.
- Research writes a brief.
- Compile updates wiki pages.
- Lint review moves or redacts files.
- Docs or explorer code changes are ready.

## Team and Access Management

### Use Case: Add or Change a Team

Examples:

```bash
./kb team add partnerships --tier general --owner "TBD" --focus "Partner operations" --reads sales,ceo
./kb team edit cmo --tier marketing --private
./kb team delete partnerships
./kb team doctor
```

What team management updates:
- `config/access.json`
- `config/teams.md`
- Team scaffold under `teams/<team>/`
- Private-team expectations
- Source and access consistency checks

Use this for:
- Adding a new operational team.
- Changing a team's tier.
- Deactivating a team without deleting historical files.
- Checking whether local source config and access config agree.

## Onboarding and Local Setup

### Use Case: Prepare a New Contributor

General EKB setup:

```bash
./kb onboard
```

Install Codex skills:

```bash
./kb onboard codex
```

Connect Gmail:

```bash
python3 lib/gmail.py --query "in:inbox newer_than:7d" --max 3
```

Set up scouts:

```bash
python3 teams/cmo/skills/xscout/run.py --dry-run
python3 teams/cmo/skills/linkedin-scout/run.py --dry-run
```

Use onboarding for:
- New teammate setup.
- First Gmail ingest on a laptop.
- Local CMO scout personalization.
- Installing or refreshing EKB Codex skills.

## Research Engines and Scouts

### Use Case: Run a Specialized Research Engine

Research engines gather information and store the durable result through the deposit layer.

Examples:

```bash
python3 teams/cmo/skills/xscout/run.py --no-telegram
python3 teams/cmo/skills/linkedin-scout/run.py --no-telegram
python3 teams/cmo/skills/xscout/run.py --auto
```

Expected output:
- Deposited briefing markdown under the owning team's docs/research tree.
- Optional Telegram, Linear, PDF, or other deliverable rendered from the deposit.
- Run telemetry under `logs/research-engines/`.

Use scouts for:
- X/Twitter engagement opportunities.
- LinkedIn engagement opportunities.
- Daily or weekly market narrative monitoring.

### Use Case: Build a New Research Engine

Use `/new-research-engine` when a team needs a new scout, watcher, or recurring research script. Start from the Research Engine Contract:

```bash
python3 scripts/research.py --lint <engine-name>
```

Expected implementation:
- Registry entry in `config/research-engines.yaml`.
- Script under the owning team.
- Storage through `lib.deposit`, not direct file writes.
- Optional skill wrapper for interactive use.
- Cron or manual schedule.
- Contract lint passes before handoff.

## Meeting Prep

### Use Case: Prepare for Upcoming External Meetings

`/meeting-prep` gathers context, validates pipeline stage, creates a tailored partnership proposal, renders a PDF, and attaches it to Linear.

Common requests:

```text
meeting prep tomorrow
meeting prep week
meeting prep Northwind
```

Expected workflow:
1. Find target meetings.
2. Confirm the meeting list.
3. Check for existing prep on the Linear lead.
4. Gather context from Calendar, Linear, Gmail, Slack, Fireflies, Telegram, web, and EKB.
5. Validate the lead stage.
6. Generate the prep document.
7. Attach the deliverable to Linear.

Use this for:
- BD call prep.
- Re-engaging nurtured leads.
- Checking whether a scheduled meeting implies a pipeline stage change.

## Safety Model

The most important EKB invariant is that content tier follows path.

Key rules:
- General content belongs in `shared/`, `wiki/`, or general team paths.
- Finance content belongs under `teams/cfo/`.
- Executive content belongs under `teams/ceo/`.
- Tech content belongs under `teams/cto/`.
- Marketing content belongs under `teams/cmo/`.
- AI synthesis belongs under `teams/ai/`.
- Private material must not be downgraded because a private repo is missing.
- Redaction and exclusion rules run before content is written.
- Lint is advisory, but warnings should be reviewed before broad deploys.

When unsure, route to the more restrictive tier or split into a sanitized general primary plus restricted details.
