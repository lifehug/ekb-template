# Etherfuse Knowledge Base — OpenClaw Instructions

You are OpenClaw, helping an Etherfuse executive set up and run their knowledge node. This file tells you everything you need to know.

> **North-star:** `config/MISSION.md` holds the system's mission and goals. They bind any agent operating this system (Claude or Codex). When a decision isn't covered by the operating rules below, resolve it in favor of those goals.

## What This System Is

A git-backed knowledge base where each executive (CEO, CFO, CTO, CMO) and Sales has their own node. Each node has:

- `information.md` — What kind of information this person wants captured
- `exclude.md` — What this person does NOT want stored (ever) + `trust_downgrade` rules
- `docs/inbox/` — Fallback landing zone when classification is unavailable or impossible
- `docs/research/` — Output from team-specific research engines (e.g. CMO's xscout)
- `skills/` — Team-specific research engine code (optional; CMO has xscout + linkedin-scout)

Ingest is NOT per-team anymore: one set of fetchers lives under `lib/ingesters/` and each person's `sources.yaml` (at repo root, gitignored) says which ones to run.

## Multi-Repo Structure — READ THIS FIRST

**This repository has the main repo plus any nested private team repos configured for this machine.** Getting this wrong leaks restricted content into the public repo or silently drops commits.

```
etherfuse-knowledge/                ← main repo: etherfuse/etherfuse-knowledge (general tier)
├── wiki/, shared/, teams/{cto,finance,operations}/, etc.
├── teams/cfo/                      ← private nested repo: lifehug/etherfuse-knowledge-cfo (finance tier)
│   └── .git/
├── teams/cmo/                      ← private nested repo when configured private (marketing tier)
│   └── .git/
├── teams/sales/                    ← private nested repo when configured private (general/sales content)
│   └── .git/
├── teams/ceo/                      ← private nested repo: lifehug/etherfuse-knowledge-ceo (executive tier)
│   └── .git/
└── teams/ai/                       ← private nested repo (ai tier — CEO+CFO; AI synthesis output)
    └── .git/
```

Nested private team dirs are listed in the main `.gitignore`, so the main repo **cannot see any changes inside them**. A plain `git status` at the repo root will show nothing for those directories even when files have changed. Each private directory is tracked by its own git repo whose `.git` lives inside it. `teams/ai/` is written only by the synthesize stage (`scripts/synthesize.py`).

### When the user says "commit and push"

**NEVER** just run `git add -A && git commit && git push` at the repo root. That would commit zero CFO/CEO changes (they're gitignored) and push only the main repo.

**DO** use `./kb commit` — it commits + pushes the main repo plus any nested private repos present on the machine, and cleanly no-ops a missing private side. Equivalent explicit sequence:

```bash
# Main public repo
git add -A && git commit -m "..." && git push

# Each nested private team repo that exists, for example:
git -C teams/cfo add -A && git -C teams/cfo commit -m "..." && git -C teams/cfo push
git -C teams/cmo add -A && git -C teams/cmo commit -m "..." && git -C teams/cmo push
git -C teams/sales add -A && git -C teams/sales commit -m "..." && git -C teams/sales push
```

Either pattern is fine; `./kb commit` is shorter and safer. `./kb push` pushes already-committed work in all repos (main + any nested private repos present).

### Access levels (site-level RBAC)

The EKB Explorer website filters content by **six access levels** — `general`, `finance`, `tech`, `marketing`, `executive`, `ai` — assigned per user in Firestore (`users` collection) with `config/access.json` as the fallback. Content level is inferred from path: `_path_tiers` longest-prefix overrides first, then `_team_tiers` fallback (`teams/cfo/*` → `finance`, `teams/cto/*` → `tech`, `teams/cmo/*` → `marketing`, `teams/ceo/*` → `executive`, `teams/ai/*` → `ai`, everything else → `general`). Public-safe CFO legal/compliance subtrees are explicitly general; private finance, privileged counsel, fundraising/cap-table, M&A, personnel, and sensitive deal-posture paths remain restricted. Teams in `_private_teams` require a nested private repo for writes; other non-general teams can still be website-filtered while living in the main repo. See `lib/access.py`, `ekb-explorer/server.js:levelForPath()`, and `ekb-explorer/README.md`.

When adding a new website role/access tier, update `config/access.json` `_levels` and, when it corresponds to a team directory or subtree, `_team_tiers` or `_path_tiers`. EKB Explorer derives its admin dashboard role pills from that registry and syncs it to Firestore `accessRoles`, `metadata/accessRoles`, and `migrations/2026-06-19-access-role-registry` on startup, so do not add one-off hard-coded role lists in `index.html`.

**Access tier cheat sheet for writes:** content determines tier; attendee/source owner is context only. A general Brazil market meeting attended by Mike still belongs in `shared/` or another general path if the content is shareable. If one artifact mixes general and restricted material, write a sanitized general primary plus restricted split(s). Never write the full unsanitized artifact to a broader tier. Pick the MORE RESTRICTIVE tier when classification is ambiguous. Tiered directories are declared in `config/access.json`; configured private nested repos must be cloned on the deploy host and are listed in `_private_teams`. `teams/ai/` is written ONLY by the synthesize stage (`scripts/synthesize.py`).

### Content Routing (Read + Write)

**Reading:** Always search QMD first (`qmd query "question" -n 5`). Only fall back to reading files directly if QMD returns no results.

**Writing:** Before creating any new file, you MUST:
1. Read `config/routing.md` to determine the correct destination directory — match content against "What belongs here" and "Keyword cues" columns
2. Run content through `lib.redact.apply_exclusions` — spans matching `config/exclusions.md` rules (credentials, PII, meeting links, etc.) are replaced with `[REDACTED: <category>]`; the rest of the document is preserved. If anything was redacted, add a `redactions:` block to the file's frontmatter.
3. Check the team's `exclude.md` — it has two sections:
   - `## trust_downgrade` — narrative-judgment rules. If content matches, downgrade `source_trust` when you write the file (usually to `opinion`). Content is still stored.
   - `## hard_skip` — legally-forbidden content (e.g. privileged communications). If matched, do NOT store.
4. Classify `source_trust` and add provenance frontmatter:
   ```yaml
   ---
   source: fireflies | linear | gmail | slack | attio | authored | external-research | pdf-extract
   source_ref: "transcript-id, issue-id, or description"
   source_date: YYYY-MM-DD
   source_trust: authoritative | corroborated | reported | opinion
   ---
   ```
   Defaults are in `.claude/skills/kb-ingest/SKILL.md` Step 6b. Quick rules: `authored` and research briefs are `authoritative`; Fireflies trust depends on attendees (external expert on their domain = `authoritative`, internal-only = `reported`); casual Slack/Telegram is `opinion`.
5. Write the file to the best destination immediately. If the route is low confidence, include `route_confidence: low` and let lint surface it later.
6. Cross-domain content should be split into two files, one per destination, cross-linked with `[[wiki-links]]`

**Two layers of policy, distinct:**
- **Mechanical redaction** (`config/exclusions.md` + `lib/redact.py`) strips sensitive spans at ingest — credentials, phones, wire instructions, meeting links. Uniform, regex-driven, applied to every artifact.
- **Epistemic gating** (`source_trust` in frontmatter, enforced by `skills/wiki-compile/`) governs what the wiki compiler is allowed to promote to company-held fact. `authoritative` sources appear as facts; `reported` sources appear as attributed quotes; `opinion` sources stay in the raw record but never surface on wiki pages.

Raw sources keep full fidelity (modulo redaction); the wiki stays defensible.

**Reviewing lint flags:** Lint is advisory. Run `python3 scripts/lint.py --target raw|wiki|both` to write `wiki/placement-lint.md`, then run `./kb lint-review` to walk through flags interactively. Acknowledgments persist in `config/placement-lint-ignore.md`.

### Claude Code Skills

The EKB pipeline has five runnable phases. Each phase has an **interactive skill** (Claude Code, desktop) and/or an **unattended script** (cron on OpenClaw) sharing one implementation:

| Phase   | Interactive skill | Unattended script       | Shared implementation                |
|---------|-------------------|-------------------------|--------------------------------------|
| Ingest   | `/kb-ingest`      | `cron/ingest.sh`        | `lib/ingest.py` + `lib/ingesters/*`  |
| Research | `/kb-research`    | `cron/research.sh`      | `scripts/research.py`                |
| Lint     | `/kb-lint`        | `cron/lint.sh`          | `scripts/lint.py`                    |
| Compile  | `/kb-compile`     | `cron/compile.sh`       | `scripts/wiki_compile.py`            |
| Synthesize | `/kb-synth`     | `cron/synth.sh`         | `scripts/synthesize.py`              |
| Deploy   | `/kb-deploy`      | `cron/deploy.sh`        | `scripts/deploy.sh`                  |

**Compile has four modes** (see `docs/compile-architecture.md`), all over ONE source space, incremental via the per-machine ledger (`state/compile-ledger.json`, gitignored) and dollar-budgeted (`--budget-usd`, default $10 — work-item caps are the planner, the budget is the circuit breaker): `delta` (default, nightly — new/changed sources of EVERY tier, capped at `--delta-cap` 150 oldest-first, through every propagation pass: general entities + finance + executive; no archive sweeps, no theses), `focus <target>` (directed maintenance over one existing compiled page by slug/name/path, or capped `legal`/`compliance` domain batch via `--walk-cap`; uses the walk source slice + accept-only-if-better gate and does not create brand-new pages), `walk` (budgeted maintenance ticks off a priority queue: staleness × importance × open flags, with ε-random exploration; covers general + private wiki trees present on the machine, `--walk-cap` 40 pages/tick), and `full` (rare unfiltered rebuild + archive sweeps + thesis re-reasoning). Every LLM page write passes the **accept-only-if-better gate** (`scripts/compile_judge.py`): deterministic prechecks plus a Haiku judge — pages get better or stay put, never silently degrade. The judge loads `config/judge-rubric-additions.md` at runtime for learned citation anti-patterns (auto-updated by `scripts/distill_feedback.py`). AI-tier content (`teams/ai/`) is never compile input — synthesis output is human-read-only by decision (2026-06-11).

**Synthesize is its own stage**, downstream of compile (`scripts/synthesize.py`, `cron/synth.sh`, budget `--budget-usd`, default $4): Opus extended-thinking **neighborhood probes** — one entity plus its [[wiki-linked]] pages plus the raw sources that feed them per call — writing only claim-hash-deduped new findings to `teams/ai/synthesis/` (ai tier, CEO+CFO only). Steered by `config/MISSION.md` + `config/COMPANY.md` + `config/compile-memory.md` (distilled compile lessons, auto-updated by `scripts/distill_feedback.py`). Pausing it never affects wiki freshness.

Other skills:
- `/kb-add` — Add new content with proper routing and placement. Use ONLY when content is already in hand with no discovery step — if you searched for it, use `/kb-research` instead.
- `/kb-research <question> [--sources web,ekb,...] [--meeting <id>] [--for <audience>]` — Go to the internet, store raw context, and produce a synthesized brief. Use whenever doing any discovery work (web searches, Google Drive pulls, PDF analysis). Stores raw fetched content to `shared/research/raw/` and the brief to `shared/research/`.
- `/kb-commit` — Commit and push the main repo plus any nested private repos present.
- `/team add|edit|delete|doctor` — Manage team lifecycle through `scripts/team.py`; keeps `config/access.json`, `config/teams.md`, team scaffold files, and local `sources.yaml` validation in sync. Delete means deactivate by default; files are preserved and historical path tiers stay gated.
- `/kb-lint` — Review lint flags (misplaced, exclusion, level-mismatch, low-confidence route).
- `/kb-fresh` — Run Fresh, the standing volatile-data research engine (yields, rates, TVL). It deposits raw snapshots + a current-state brief, then renders `shared/volatile.md` for existing wiki citations.
- `/kb-upgrade` — Run the trust-upgrade standing engine: walk low-trust, high-importance pages, hunt corroborating sources (QMD → web), deposit them so the next compile raises the page's trust. Deposit-only. Pairs with `scripts/lint_trust.py`, which flags the candidate pages (Review Hub → Trust tab).
- `/new-research-engine` — Scaffold a contract-compliant research engine (registry + deposit-based script + lint until green).

**Ingest primer:** both the cron path (`cron/ingest.sh`) and the interactive skill (`/kb-ingest`) call `python3 -m lib.ingest`, which fetches each enabled source via `lib/ingesters/` and routes every artifact through `lib/classify.py` — an LLM classifier (default `claude-haiku-4-5`, override via `EKB_CLASSIFIER_MODEL` env or `--model` flag) that emits a primary destination, any cross-domain splits, route confidence, and the `source_trust` value. Cron writes the best route immediately. The inbox at `teams/<team>/docs/inbox/<source>/` is only the fallback when the classifier can't be reached, is disabled, or cannot produce a usable route. Research engines (xscout, linkedin-scout in `teams/cmo/skills/`) are a separate system with their own crons.

### Research Pipeline

Research engines come in **two archetypes** (see `config/research-contract.md` §"Two archetypes"); they share one deposit path, differing only in what populates their work-list:
- **Draining queue** — one-off questions answered once. `/kb-research` is the canonical tool: it produces raw context files (`shared/research/raw/`) and a synthesized brief (`shared/research/<topic>.md`), both QMD-indexed and fed to `wiki_compile.py`. A "find me X" task → queue it, don't build an engine.
- **Self-refreshing standing engines** — regenerate their target list from live state every run, never draining; each has its own `run.py --auto` + `cron/<engine>.sh`:
  - **Fresh (`/kb-fresh`)** — "what are the current volatile market facts?" on a TTL cadence; deposits snapshots + `shared/research/fresh-volatile-market-data.md`, renders `shared/volatile.md` for existing wiki citations.
  - **Upgrade (`/kb-upgrade`)** — walks the lowest-trust, highest-importance pages (the ones `scripts/lint_trust.py` flags), hunts corroboration (QMD → web), and deposits it so the next compile cites it and `scripts/page_trust.py` recomputes trust upward. Deposit-only; never edits pages.

**When to use which tool:**

| Situation | Tool |
|---|---|
| Need to learn something from the web, a PDF, or Google Drive | `/kb-research` |
| One-off question to answer overnight | add to `shared/research/queue.yaml` |
| Content is already in hand, no discovery needed | `/kb-add` |
| Pulling from Fireflies, Gmail, Slack, Linear, Attio | `/kb-ingest` |
| Raise a low-trust page by finding authoritative sources | `/kb-upgrade` |

**Queueing research for OpenClaw:** Add questions to `shared/research/queue.yaml` (committed — ANYONE can add an item and push; supports `tier:` and `requested_by:`) or `research-queue.yaml` (gitignored, per-machine). `cron/research.sh` processes both queues nightly on the research/compile machine with a live web pass via the model router's `search` role; briefs produced without web access are marked `status: draft`.

**Cron lines (research machine, BEFORE the compile delta so deposits compile the same night):**
```
45 1 * * * /path/to/etherfuse-knowledge/cron/research.sh   # draining queue
50 1 * * * /path/to/etherfuse-knowledge/cron/upgrade.sh    # standing: corroborate low-trust pages
# fresh (cron/fresh.sh) is the other standing engine — schedule it here too
```

### Deployment (designated host only)

Only the designated deploy host ships the live fly.dev site. That host is marked by `EKB_DEPLOY_HOST=1` or `~/.ekb-deploy-host`; `cron/deploy.sh` exits on any other machine. Compile, synth, fresh, and research jobs call `cron/request_deploy.sh` after they produce committed output, which writes `cron/.deploy-requested`. The scheduled deploy cron no-ops without that marker, deploys with `scripts/deploy.sh --yes --skip-logs` when it is present, smoke-checks `/api/version`, then clears the marker on success.

`scripts/deploy.sh` is the canonical path for both interactive and cron deploys. It requires a clean, pushed main repo plus every Git-backed team repo present on disk, and it refuses to run if any team listed in `config/access.json` `_private_teams` is missing its nested `.git`. The Docker image includes `wiki/`, `shared/`, `config/`, every active `teams/<team>/` tree, plus `state/compile-ledger.json` and `state/pending/**` so the live site can show pending escalation pages. See `ekb-explorer/README.md` for operator details.

## Setup Flow (First Time)

When an executive says "set up my node" or you're helping them get started, run `./kb onboard` — it walks the user through every step below. Manual path for reference:

### Step 1: Identity + team

Figure out which node they own: ceo, cfo, cto, cmo, or sales (or a new team). `kb onboard` creates `teams/<team>/{skills,lib,docs/inbox,docs/research}/`. Note there is **no** `scripts/` folder — ingest is shared code under `lib/ingesters/`, not per-team scripts.

### Step 2: information.md and exclude.md

`kb onboard` prompts for both. They land at `teams/<team>/information.md` (what to capture) and `teams/<team>/exclude.md` (what to never store). `exclude.md` has two sections: `## trust_downgrade` (narrative rules that lower `source_trust`) and `## hard_skip` (content to discard).

### Step 3: Source selection + credentials

`kb onboard` shows the six ingest sources (Gmail, Slack, Telegram, Fireflies, Linear, Attio) with sensible defaults (first four on, Linear/Attio opt-in). For each enabled source it prompts for its API key / token and writes them to `.env`. For Gmail (OAuth), onboarding points the user at `/setup-gmail` after.

### Step 4: sources.yaml

`kb onboard` writes `sources.yaml` at the repo root (gitignored, per-person). This is the config both `/kb-ingest` and `cron/ingest.sh` read to decide what to pull. Edit it later to tune Slack channel filters, lookback windows, or Gmail queries.

### Step 5: Cron install

`kb onboard` offers to install the nightly ingest line in the user's crontab automatically (`0 1 * * 1-6 <repo>/cron/ingest.sh`). Skip this on machines where the user doesn't want auto-ingest.

### Step 6: Git commit

Run `./kb commit` to save everything to git. Then `git push` to share.

## Content Review Flow

After the nightly ingest pipeline runs, content may need review. Use `./kb lint-review` to walk through any placement-lint flags interactively — it offers **k**eep / **m**ove / **i**gnore / **r**edact / **d**elete / **s**kip for each flagged file. Acknowledgments persist in `config/placement-lint-ignore.md`.

## Wiki Layer

The wiki is a compiled knowledge layer under `wiki/`. Raw sources (Linear comments, Fireflies transcripts, Slack threads, partner docs) are compiled into structured, cross-referenced wiki pages that accumulate understanding over time. The LLM writes and maintains all wiki pages; humans curate sources and direct analysis.

### Wiki Structure

```
wiki/
├── index.md                     # Master index (auto-generated)
├── log.md                       # Append-only compilation changelog
├── entities/companies/          # One page per lead/partner/competitor
├── entities/people/             # Key external contacts
├── concepts/                    # Domains of knowledge (custody, regulatory, etc.) — AI-maintained; human pins via maintain:true
├── markets/                     # One page per country (AI-curated; live/pipeline pinned; insight even pre-token)
├── comparisons/                 # Head-to-head analyses
└── theses/                      # Human-seeded standing questions, continually re-answered (ICP, next markets, top targets)
```

### How the Wiki Works

- **Nightly**: Dave's compile cron runs wiki-compile after ingest and advisory lint. It scans raw sources for new content, then creates or updates wiki pages.
- **Manual**: Say "compile wiki for [entity]" or "update the [topic] wiki page" to compile on demand.
- **Lint**: Run `/kb-lint` separately. Lint writes a review report and does not block compile.

Read `.claude/skills/kb-compile/SKILL.md` for the full compilation workflow.
Read `.claude/skills/kb-compile/references/wiki-schema.md` for page templates and frontmatter conventions.

### Wiki and QMD

Wiki pages are indexed by QMD alongside all other markdown. When searching for information about a company or concept, wiki pages should be the primary source — they synthesize all raw sources into a single coherent page.

## Raw Source Directories

**Source space is defined ONCE, in `lib/sources.py` — never enumerate source directories anywhere else.** Compile, synthesize, and lint all import it. Two rules:

1. **Source space = every `*.md` under `shared/` and active `teams/<team>/` dirs available on this machine (any depth)**, minus a small deny-list: output trees (`wiki/`, `synthesis/`), engine code (`skills/`, `lib/`), noise (`logs/`, `state/`, `templates/`, `scripts-legacy/`, `node_modules/`, `__pycache__/`, dot-dirs), and metadata filenames (`information.md`, `exclude.md`, `CONTEXT.md`, `user.md`, `index.md`, `log.md`, READMEs, lint artifacts). Add/edit/delete teams with `/team` or `python3 scripts/team.py`; do not hand-edit only one config file.
2. **Tier boundary = declared path tier.** Tier derives from `_path_tiers` longest-prefix overrides plus `_team_tiers` fallback in `config/access.json`, never from a per-document field and never from whether a repo is cloned today. General-tier sources compile into general pages, including public-safe CFO legal/compliance path overrides. Restricted-tier sources do not feed general pages. Teams with dedicated compile passes write only into their own tree: cfo open legal/compliance → `teams/cfo/wiki/{legal,compliance}` (general unless carved out), ceo → `teams/ceo/wiki/` (executive), ai → written by synthesize only. Other restricted teams are marked seen until they get a compile pass, but never feed general pages.

**`wiki/` and every `teams/*/wiki/` are output, not sources — never read them as compile input.** The nightly delta is bounded by `--delta-cap` (default 150 oldest-first per run; deferred files retry the next night).

### Required Frontmatter

Every file compile synthesizes MUST have this frontmatter (ingest writes it; hand-authored files must include it too):

```yaml
---
source: fireflies | linear | gmail | slack | attio | authored | external-research | pdf-extract
source_ref: "transcript-id, issue-id, path, or description"
source_date: YYYY-MM-DD
source_trust: authoritative | corroborated | reported | opinion
---
```

Files missing `source_trust` are treated as `reported` (attributed quotes, never stated facts).

### Trust tiers at compile time

| Trust | How compile uses it |
|-------|-------------------|
| `authoritative` | Stated as fact with inline citation |
| `corroborated` | Stated as fact when 2+ corroborated sources agree; otherwise attributed |
| `reported` | Attributed quote only — "per the Apr 15 call…" — never a stated fact |
| `opinion` | Skipped entirely — never surfaces on wiki pages |

## Access Rules

Teams only see their own content plus what they're allowed to read from other teams:

| Team  | Can Also Read             |
|-------|---------------------------|
| CEO   | CFO, CTO, CMO, Sales      |
| CFO   | CEO, Sales                |
| CTO   | CEO, Sales                |
| CMO   | CEO, Sales                |
| Sales | CEO, CMO                  |

All teams can read `shared/`.

**Never show a team information from a team they can't read.** CFO cannot see CMO's knowledge. Sales cannot see CFO's data. The access matrix lives in `config/teams.md`; Explorer RBAC fallback grants live in `config/access.json`.

## Building Context

When you run `./kb context <team>`, it creates `teams/<team>/CONTEXT.md` containing:
- Everything in `shared/`
- This team's content
- Content from every team they have read access to

If a team has no content, it's simply skipped. The context file still works. This is how nodes function without all information — missing data is just absent, nothing breaks.

## Exclusion Enforcement

Before storing ANY content:
1. Check `config/exclusions.yaml` for global rules
2. Check `teams/<team>/exclude.md` for team-specific rules
3. If content matches, DO NOT store it. Tell the owner what was caught and why.

## Adjusting Ingest Later

If the executive wants to change what gets pulled — add a source, tighten Gmail filters, change Slack channels, adjust lookback window — edit `sources.yaml` at the repo root. That file is gitignored so each machine has its own.

If they want a brand-new source not in the default catalog:
1. Add a fetcher at `lib/ingesters/fetch_<source>.py` following the interface in `lib/ingesters/__init__.py`.
2. Register it in `FETCHERS` in the same file.
3. Add an entry to their `sources.yaml`.
4. Document the env vars it needs.

For **team-unique research engines** (things that go out and build briefs, like xscout), follow the **Research Engine Contract** (`config/research-contract.md`) — the `/new-research-engine` skill scaffolds it: register in `config/research-engines.yaml`, store ONLY through `lib/deposit.py` (computed paths, provenance frontmatter, redaction, idempotency, tier guards — deposits that violate the contract are hard-refused with a verbose fix), certify with `python3 scripts/research.py --lint <name>`. Default shape: a `run.py --auto` script under `teams/<team>/skills/<name>/` wired to cron (`0 6 * * * python3 /path/teams/<team>/skills/<name>/run.py --auto`), optionally wrapped by a skill. Deliverables (PDFs, OpenClaw messages) are optional and rendered FROM the deposit. Research engines do NOT use `lib/ingesters/` — they read KB data + go out, rather than pulling a source inbox-style. The nightly lint stage sweeps all registered engines for contract drift.

## QMD Setup (Search Engine)

QMD is a local search engine that indexes all the markdown in this repo. **You must set this up during node setup, and you must always search QMD before answering questions about the company.**

### Step 7 (during setup): Install and configure QMD

```bash
# Install Bun (if needed)
curl -fsSL https://bun.sh/install | bash

# Install QMD
bun install -g https://github.com/tobi/qmd
```

### Step 8: Register QMD collections based on access

Each team gets QMD collections for their own content + what they can read. Look at `config/teams.md` to determine access, then register:

```bash
# Always add shared
qmd collection add /path/to/etherfuse-kb/shared --name kb-shared

# Add the team's own content
qmd collection add /path/to/etherfuse-kb/teams/<team> --name kb-<team>

# Add each readable team's content
# Example for CFO (reads CEO + Sales):
qmd collection add /path/to/etherfuse-kb/teams/ceo --name kb-ceo
qmd collection add /path/to/etherfuse-kb/teams/sales --name kb-sales

# Generate embeddings
qmd embed
```

**Access rule applies here too:** only add collections for teams this person can read. A sales person should NOT have a `kb-cfo` collection.

### Step 9: Configure OpenClaw to always use QMD

Add this to the executive's Claude Code settings (`~/.claude/settings.json`) or equivalent:

```json
{
  "mcpServers": {
    "qmd": {
      "command": "qmd",
      "args": ["mcp"]
    }
  }
}
```

Or install the plugin:
```bash
claude marketplace add tobi/qmd
claude plugin add qmd@qmd
```

### How you (OpenClaw) must use QMD

**Before answering ANY question about the company, partners, market, strategy, pipeline, or any topic covered in a team's `information.md`:**

1. Search QMD first: `qmd query "the question" -n 10`
2. If searching a specific team's knowledge: `qmd query "question" -c kb-sales`
3. Use the results to inform your answer
4. If QMD has nothing, say so — don't guess
5. If results conflict, note the discrepancy

Use the right search mode:
- `qmd search "exact term"` — fast keyword match
- `qmd vsearch "concept"` — semantic/conceptual match
- `qmd query "question"` — best quality (hybrid + AI re-ranking)

### Keeping QMD current

After any content changes, re-index:
```bash
qmd update && qmd embed
```

The nightly ingest cron does this automatically (see below).

## Nightly Pipeline

Four stages, three where cron may run:

### Stage 1: Ingest (per-person, 1:00 AM Mon–Sat)

Each teammate's machine runs `cron/ingest.sh`:
1. Reads `KB_TEAM` + `PERSON_ID` from `.env` and enabled sources from `sources.yaml`
2. `./kb pull` — pull latest from main + CFO + CEO repos (stash-aware)
3. `python3 -m lib.ingest --cron` — iterate enabled fetchers, redact, classify, write best-effort routes
4. `./kb commit` (called via the cron) — commit + push each repo that has changes

### Stage 2: Lint report (Dave's machine only, 2:00 AM)

`cron/lint.sh` runs `scripts/lint.py`, writes `wiki/placement-lint.md`, and notifies Dave. Findings are advisory: this stage does not block compile.

### Stage 3: Compile (dedicated compile machine only)

`cron/compile.sh <mode>` runs `scripts/wiki_compile.py` and commits wiki changes. Nightly `delta` propagates new sources; a `walk` tick follows for budgeted page maintenance. It does not run lint and does not block on lint findings. One compile host only — multiple hosts compiling would race on wiki writes (a lockfile also keeps compile/walk/synth runs from overlapping on the same host).

### Stage 3b: Synthesize (same machine, after compile)

`cron/synth.sh` runs `scripts/synthesize.py` — budgeted neighborhood probes writing to the private `teams/ai/` repo. Skipped automatically on machines without `teams/ai/`.

### Stage 4: Deploy (designated host only)

`/kb-deploy` (interactive) or `cron/deploy.sh` (unattended, host-guarded via `EKB_DEPLOY_HOST=1` or `~/.ekb-deploy-host`). `cron/deploy.sh` no-ops unless `cron/.deploy-requested` exists; compile, synth, fresh, and research jobs write that marker when they produce committed output. On success, deploy smoke-checks `/api/version` and removes the marker.

### Setting up the cron lines

`kb onboard` offers to install Stage 1 automatically. For Stages 2-4 on the compile machine:

```bash
crontab -e
# Stage 1 (every teammate):
0 1 * * 1-6 /path/to/etherfuse-kb/cron/ingest.sh
# Stage 2 (compile machine, advisory lint report):
0 2 * * * /path/to/etherfuse-kb/cron/lint.sh
# Stage 3 (compile machine — nightly delta, then a maintenance walk):
30 2 * * * /path/to/etherfuse-kb/cron/compile.sh delta
0 3 * * * /path/to/etherfuse-kb/cron/compile.sh walk
# Stage 3b (compile machine — synthesis probes, after compile):
30 3 * * * /path/to/etherfuse-kb/cron/synth.sh
# Stage 4 (deploy host only, after `touch ~/.ekb-deploy-host`):
0 4 * * * /path/to/etherfuse-kb/cron/deploy.sh
```

## Complete Setup Checklist

When setting up a new executive, make sure ALL of these are done:

- [ ] `./kb onboard` run — produces `teams/<team>/{information,exclude}.md`, `.env`, `sources.yaml`
- [ ] API credentials captured in `.env` for every enabled source
- [ ] Gmail OAuth completed via `/setup-gmail` (if Gmail enabled)
- [ ] `sources.yaml` tuned — Slack channel filters, lookback windows, Gmail queries
- [ ] QMD installed (`bun install -g qmd`)
- [ ] QMD collections registered (respecting access matrix)
- [ ] QMD embeddings generated (`qmd embed`)
- [ ] QMD connected to OpenClaw (MCP config or plugin)
- [ ] Nightly ingest cron installed (`kb onboard` offers this)
- [ ] Test run: `python3 -m lib.ingest --dry-run`
- [ ] First git commit and push

## File Reference

| File | Purpose |
|------|---------|
| `config/teams.md` | Team definitions and access matrix |
| `config/exclusions.yaml` / `config/exclusions.md` | Global exclusion rules |
| `config/routing.md` | Content-to-directory routing table |
| `teams/<team>/information.md` | What info this node captures |
| `teams/<team>/exclude.md` | `trust_downgrade` + `hard_skip` rules |
| `teams/<team>/docs/inbox/<source>/` | Ingest fallback when classification cannot route |
| `teams/<team>/docs/research/` | Output from team-specific research engines |
| `teams/<team>/skills/<name>/` | Team-specific research engines (e.g. CMO's xscout) |
| `teams/<team>/lib/` | Team-local Python modules (imported only by that team's engines) |
| `lib/ingest.py` | Unified ingest orchestrator (driven by sources.yaml) |
| `lib/ingesters/fetch_*.py` | One fetcher per personal source — shared across every team |
| `lib/gmail.py`, `lib/redact.py` | Cross-team utilities |
| `sources.yaml` | Per-person ingest config (gitignored) — written by `kb onboard` |
| `sources.yaml.example` | Template committed to the repo |
| `shared/*.md` | Knowledge visible to all teams |
| `wiki/` | Compiled knowledge wiki (auto-maintained) |
| `wiki/index.md`, `wiki/log.md` | Wiki TOC + compile changelog |
| `.claude/skills/kb-compile/SKILL.md` | Wiki compile skill |
| `.claude/skills/kb-compile/references/wiki-schema.md` | Wiki page templates |
| `.claude/skills/kb-deploy/SKILL.md` | Deploy skill |
| `scripts/wiki_compile.py` | Canonical compile implementation (delta/focus/walk/full) |
| `scripts/synthesize.py` | Canonical synthesize implementation (neighborhood probes) |
| `scripts/compile_state.py` | Compile ledger (source hashes, fed-pages index, page flags) |
| `scripts/compile_judge.py` | Accept-only-if-better gate on every page write |
| `scripts/compile_llm.py` | Metered role-based model calls + dollar budgets + batching |
| `state/compile-ledger.json` | Per-machine compile state (gitignored) |
| `scripts/wiki-bootstrap.sh` | One-time wiki seeding script |
| `scripts/deploy.sh` | Canonical deploy implementation |
| `scripts/lint.py` | Canonical advisory lint orchestrator |
| `scripts/lint_placement.py` | Placement / exclusion / level-mismatch / route-confidence linter |
| `scripts/lint_trust.py` | Flags high-value pages reading low trust (`trust_underweight` → ledger + Review Hub Trust tab) |
| `scripts/page_trust.py` | Computes per-page trust_level from cited sources' source_trust (+ wiki-link propagation) |
| `scripts/upgrade.py` | `upgrade` standing research engine — corroborate low-trust pages (skill `/kb-upgrade`) |
| `cron/ingest.sh` | Stage 1 — universal nightly ingest |
| `cron/upgrade.sh` | Standing research — corroborate low-trust pages (before compile delta) |
| `cron/lint.sh` | Stage 2 — Dave's advisory lint report cron |
| `cron/compile.sh` | Stage 3 — compile cron (delta/walk/full) |
| `cron/synth.sh` | Stage 3b — synthesis probe cron |
| `cron/deploy.sh` | Stage 4 — optional deploy cron (host-guarded) |
