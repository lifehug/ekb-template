# Etherfuse Knowledge Base - Agent Instructions

This repo is intentionally dual-hosted for Claude Code and Codex. Do not migrate
one tool's files over the other tool's files; keep both compatibility layers in
place.

## Repo Identity

When the user says EKB or Etherfuse Knowledge Base, use this repository. On
Dave's machine the local path is `/path/to/etherfuse-knowledge`.

## Canonical Operating Manual

`CLAUDE.md` remains the canonical operating manual for the Etherfuse Knowledge
Base. Read it before doing knowledge-base work, and treat its routing, access,
redaction, commit, and deploy rules as binding for Codex as well.

`config/MISSION.md` holds the system's mission and goals. They are agent-agnostic
and bind Codex too — read them before knowledge-base work, and when a decision
isn't covered by CLAUDE.md's operating rules, resolve it in favor of those goals.

For Codex-specific discovery:

- Project instructions start here in `AGENTS.md`.
- Codex skill copies live in `.agents/skills/`.
- Claude Code skill copies remain in `.claude/skills/`.
- Keep matching skill bodies synchronized when updating either side.

## Critical Safety Rules

- This repository may have nested private repos under team directories
  (`teams/cfo/`, `teams/ceo/`, `teams/ai/`, `teams/sales/`, `teams/cmo/`
  when present). Use `./kb commit`,
  `./kb push`, and `./kb pull` when the user asks for repo-wide knowledge-base git
  operations.
- Never assume the root repo can see changes inside nested team repos; they are
  separate git repositories when present.
- Compile has four modes: `wiki_compile.py {delta,focus <target>,walk,full}`,
  incremental via the per-machine ledger (`state/compile-ledger.json`) and
  dollar-budgeted (`--budget-usd`, default $10 unless overridden). Nightly cron
  runs `delta` then a `walk` tick; `focus` is interactive and updates existing
  compiled pages only. Every page write passes the accept-only-if-better gate
  (`scripts/compile_judge.py`).
- Synthesize is its own pipeline stage: `scripts/synthesize.py` /
  `cron/synth.sh` runs extended-thinking neighborhood probes that write
  `teams/ai/synthesis/` (ai tier — CEO+CFO only), steered by
  `config/MISSION.md` + `config/COMPANY.md`, deduped by claim hash.
- Before storing content, follow `CLAUDE.md` content routing: read
  `config/routing.md`, apply `lib.redact.apply_exclusions`, check the relevant
  team's `exclude.md`, and add source provenance/frontmatter. Lint runs after
  ingest as an advisory review queue; it should not block compile or deploy.
- Pick the more restrictive access tier when classification is ambiguous.
- Search QMD first for knowledge questions: `qmd query "question" -n 5`.
- Research engines (Fresh, scouts, watchers, any tool that gathers external info)
  follow config/research-contract.md: registered in
  config/research-engines.yaml, deposit ONLY via lib/deposit.py, certified
  with `python3 scripts/research.py --lint <name>`.

## Current Pipeline Model

The intended operating model is:

`ingest -> lint/report -> compile -> synthesize -> index/publish`

Ingest writes the best route immediately. The inbox is only a fallback for
classifier/API failure, disabled classification, or impossible routing. Lint
writes `wiki/placement-lint.md` and notifies Dave, but cron continues.
This model overrides any older skill text that says compile runs lint or that
cron ingest normally writes everything to inbox.

## Codex Skill Mapping

The Codex skills mirror the existing Claude Code slash commands:

| Claude Code | Codex skill | Purpose |
|-------------|-------------|---------|
| `/kb-ingest` | `$kb-ingest` | Interactive ingest |
| `/kb-compile` | `$kb-compile` | Wiki compilation (delta/focus/walk/full) |
| `/kb-synth` | `$kb-synth` | Cross-corpus synthesis probes |
| `/kb-deploy` | `$kb-deploy` | Dave-only production deploy |
| `/kb-research` | `$kb-research` | Cited research briefs |
| `/kb-add` | `$kb-add` | Route and store new content |
| `/kb-commit` | `$kb-commit` | Commit and push all repos |
| `/kb-lint` | `$kb-lint` | Review placement lint flags |
| `/kb-fresh` | `$kb-fresh` | Fresh volatile-data research engine |
| `/kb-upgrade` | `$kb-upgrade` | Trust-upgrade engine — corroborate low-trust pages |
| `/kb-reindex` | `$kb-reindex` | Refresh QMD keyword and semantic search indexes |
| `/new-research-engine` | `$new-research-engine` | Scaffold a contract-compliant research engine |
| `/kb-classify` | `$kb-classify` | Semantic tier verification |
| `/setup-gmail` | `$setup-gmail` | Gmail OAuth setup |
| `/setup-scouts` | `$setup-scouts` | Scout personalization |
| `/xscout` | `$xscout` | X/Twitter scout |
| `/linkedin-scout` | `$linkedin-scout` | LinkedIn scout |
| `/meeting-prep` | `$meeting-prep` | Meeting briefing workflow |
| `/team` | `$team` | Manage team lifecycle, access, and source configuration |

When changing a workflow, update both `.claude/skills/<name>/SKILL.md` and
`.agents/skills/<name>/SKILL.md`, plus the Codex metadata at
`.agents/skills/<name>/agents/openai.yaml` if the user-facing name, description,
or default prompt changes.
