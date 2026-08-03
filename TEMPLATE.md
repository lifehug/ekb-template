# About this template

This repo is a copy of the Etherfuse Knowledge Base (EKB) with all knowledge removed.
It exists to answer one question — *what do we use, and how do we use it?* — without
handing over the company's data.

Everything that makes the system work is here: the pipeline scripts, the agent skills,
the cron wiring, the model router, the accept-only-if-better judge, the deploy path, and
the RBAC-filtered web app. What's gone is the corpus.

Start with [README.md](README.md) for the architecture, [CLAUDE.md](CLAUDE.md) for the
operating rules an agent follows inside the repo, and `docs/` for the runbooks.

## What's included

| Path | What it is |
|------|-----------|
| `kb` | The single CLI entrypoint — onboarding, pull/commit/push across repos, context building, lint review, pinning |
| `lib/` | Ingest orchestrator, per-source fetchers, LLM classifier, redaction, deposit contract, access rules, source-space definition |
| `scripts/` | Compile (`delta`/`focus`/`walk`/`full`), the write-gate judge, capsules, synthesis, lint suite, research engines, page trust, notifiers, deploy |
| `cron/` | The unattended pipeline: ingest → lint → compile → synth → deploy, plus the standing research engines |
| `config/` | Routing table, exclusion regexes, access tiers, team matrix, research-engine registry, mission — templated where they held company content |
| `.claude/skills/`, `.agents/skills/` | The interactive counterparts of every phase, for Claude Code and Codex |
| `ekb-explorer/` | The web app: Express server with per-tier RBAC, single-page front end, admin dashboard |
| `docs/` | Runbooks: compile architecture, compile machine, research, desktop setup, teammate ingest |
| `tests/` | Test suite covering access, classification, capsules, compile gating, sources, healing |
| `Dockerfile`, `fly.toml` | How the Explorer ships |
| `wiki/SCHEMA.md` | The page-schema governance doc the compiler and agents must follow |

## What was removed

- **All knowledge.** `wiki/`, `shared/`, `teams/*/`, and `state/` are empty; each has a
  README describing what lands there and how. In the live repo these hold thousands of
  compiled pages, raw sources, capsules, and ledger state.
- **Private team repos.** The live system nests private git repos inside
  `teams/{cfo,ceo,cmo,sales,ai}/`. Those are gitignored here as they are there, so this
  template only shows the public shell. `teams/_template/` holds the scaffold that
  `/team add` generates; `teams/cto/` keeps its real `information.md` / `exclude.md` as a
  worked example.
- **Learned state.** `config/compile-memory.md`, `config/judge-rubric-additions.md`, and
  `config/placement-lint-ignore.md` accumulate lessons from real rejections and real
  file paths. They ship as empty, documented templates — they refill themselves.
- **Company specifics.** `config/COMPANY.md` (business strategy), the tier overrides in
  `config/access.json`, owner names in `config/teams.md`, notification destinations,
  Firebase project keys, the fly.io app name, and partner names used as examples in
  skills and tests. Placeholders mark every one.
- **One-off remediation scripts.** `backfill_*`, `migrate_*`, and the page-specific
  rewriters inside `scripts/heal.py` were history, not system; `heal.py` keeps the
  registry with the shape documented and no entries.
- **Secrets.** No `.env`, no `sources.yaml`, no tokens. `.env.example` and
  `sources.yaml.example` are the templates.

## Standing up your own

```bash
git clone <this repo> my-knowledge-base && cd my-knowledge-base
pip install -r requirements.txt

./kb onboard          # identity, information.md/exclude.md, sources + credentials,
                      # sources.yaml, optional nightly ingest cron

bun install -g https://github.com/tobi/qmd   # search engine
qmd collection add "$PWD/shared" --name kb-shared
qmd embed
```

Then work through, in order:

1. **`config/COMPANY.md` and `config/MISSION.md`** — the north-stars every compile and
   synthesis pass reads. The system prioritizes badly if these are vague.
2. **`config/routing.md`** — the content-to-directory table. This is what the classifier
   matches against, so it decides where everything lands.
3. **`config/access.json`** — your tiers, teams, and path overrides. Use `/team`
   (`scripts/team.py`) rather than hand-editing; several files must stay in sync.
4. **`config/exclusions.md`** — the redaction regexes applied to every artifact at ingest.
5. **`sources.yaml`** — which fetchers run for you, with which filters and lookback.

Get sources in with `/kb-ingest`, `/kb-research`, or `/kb-add`, then compile:

```bash
python3 -m lib.ingest --dry-run     # verify fetchers and routing first
cron/compile.sh delta               # or /kb-compile interactively
```

The nightly cron lines are in [README.md](README.md#full-pipeline-flow-with-routing--lint)
and `docs/compile-architecture.md`. Two rules are worth respecting from day one: only
**one** machine compiles (concurrent hosts race on wiki writes), and only the designated
host deploys.

## Provenance is the load-bearing part

If you take one idea from this repo, take this one. Every source file carries frontmatter:

```yaml
---
source: fireflies | linear | gmail | slack | attio | authored | external-research | pdf-extract
source_ref: "transcript-id, issue-id, path, or description"
source_date: YYYY-MM-DD
source_trust: authoritative | corroborated | reported | opinion
---
```

`source_trust` gates what the compiler may assert: `authoritative` becomes stated fact
with a citation, `corroborated` becomes fact when two sources agree, `reported` can only
ever be an attributed quote, and `opinion` never reaches a wiki page at all. Raw sources
keep full fidelity; the wiki stays defensible. Strip that field and the whole thing
degrades into a summarizer.

---

*Questions about the system: ask Dave. This template is a snapshot — the live repo keeps moving.*
