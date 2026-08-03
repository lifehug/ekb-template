# Compile Architecture

This document is the durable operating reference for EKB compile. Historical
plan files were removed from the active tree; old migration context lives in Git
history.

## Purpose

Compile turns raw source material into maintained wiki pages. It is not a
one-shot report generator and it is not a raw-document RAG layer. The goal is a
wiki that accumulates understanding over time:

- New evidence reaches the right company, person, market, concept, legal,
  compliance, or thesis page.
- Existing pages are revisited so stale claims, contradictions, broken
  citations, and weak structure improve over time.
- Every AI page write must pass the accept-only-if-better gate, so a failed
  rewrite leaves the old page in place.

The canonical implementation is `scripts/wiki_compile.py`. Cron and interactive
skills call that same script.

## Machine Model

Compile is designed for a dedicated compile machine. Teammate machines ingest
their own data and push it to Git; the compile machine pulls all repos and runs
compile after ingest has landed.

The compile ledger lives at `state/compile-ledger.json` and is intentionally
gitignored. It is per-machine state, like local credentials:

- Losing it is safe. The next `delta` treats the visible corpus as new, and a
  `full` run can rebuild from scratch.
- Sharing it across machines is not required. The dedicated compile machine is
  the writer for compile output.
- Team dirs participate only when available on that machine. If a team is in
  `config/access.json` `_private_teams`, its nested repo must be cloned before
  that team can be read or written. Missing private teams are skipped rather
  than leaked into another tier.

## Pipeline Position

Compile is one stage in the EKB pipeline:

1. Ingest
2. Research
3. Lint
4. Compile
5. Synthesize
6. Deploy

Synthesis is separate from compile. Compile maintains schema-bound wiki pages.
Synthesis runs graph probes and writes discoveries to `teams/ai/synthesis/`.
Pausing synthesis must not affect wiki freshness.

## Source Space

`lib/sources.py` defines the raw source space. Compile does not maintain its own
source directory list.

General raw sources feed public `wiki/` pages. Restricted raw sources are
identified by declared path tier in `config/access.json`, not by repo presence,
and never feed public `wiki/` pages:

- `teams/cfo/*` sources can feed `teams/cfo/wiki/*`.
- `teams/ceo/*` sources can feed `teams/ceo/wiki/*`.
- Restricted teams without a compile pass are marked seen but not promoted.
- `teams/ai/*` content is human-read synthesis output and is marked seen by
  compile, but is not used as compile input.

Raw source files are citation targets. They are not sidebar pages.

## Ledger

The ledger gives compile memory:

- `sources`: content hash, first/last compiled timestamps, and the pages each
  source fed.
- `pages`: last maintained timestamp and flags that raise walk priority, such as
  contradictions or judge rejections.
- `synthesis`: neighborhood probe timestamps and claim hashes for the separate
  synthesis stage.

The ledger powers:

- Delta detection by source hash.
- Focus mode via the source-to-page reverse index.
- Walk prioritization.
- Budget-stop resumability.
- Dirty checks before spending model calls.

## Modes

Compile has four modes.

### `delta`

Default nightly mode:

```bash
python3 scripts/wiki_compile.py
python3 scripts/wiki_compile.py delta
cron/compile.sh delta
```

`delta` hash-diffs all raw sources against the ledger, caps the new/changed
source set with `--delta-cap` (default 150), processes the oldest sources first,
and runs the relevant propagation passes for every visible tier. It does not
run archive sweeps or thesis maintenance.

Cost scales with new content.

### `focus <target>`

Interactive directed maintenance:

```bash
python3 scripts/wiki_compile.py focus canton
python3 scripts/wiki_compile.py focus wiki/entities/companies/canton.md
python3 scripts/wiki_compile.py focus legal --walk-cap 5
```

`focus` resolves one existing page by slug, title fragment, or path, gathers a
focused source slice using the ledger reverse index plus term matching, and runs
the same accept-only-if-better gate used by walk. `focus legal` and
`focus compliance` run capped CFO-domain batches. Focus does not create
brand-new pages; run `delta` first when a new entity has no compiled page.

### `walk`

Budgeted maintenance over existing pages:

```bash
python3 scripts/wiki_compile.py walk --walk-cap 40 --budget-usd 2
cron/compile.sh walk --walk-cap 40 --budget-usd 2
```

`walk` scores compiled pages by staleness, importance, open flags, and a small
random exploration slice. Each selected page receives a focused maintenance pass
against a relevant source slice. Accepted changes land; rejected changes keep
the old page and leave a flag for retry or human review.

Cost scales with `--walk-cap` and `--budget-usd`, not with full corpus size.

### `full`

Rare rebuild mode:

```bash
python3 scripts/wiki_compile.py full --budget-usd 30
cron/compile.sh full --budget-usd 30
```

`full` is for bootstrap, recovery, or schema migration. It processes the full
visible source corpus, runs archive sweeps, and re-reasons theses. It is not a
scheduled default.

## Budgeting

Every mode is dollar-budgeted with `--budget-usd`, defaulting to
`EKB_COMPILE_BUDGET_USD` or `$10`. Work-item caps such as `--delta-cap` and
`--walk-cap` are the primary planner; the dollar budget is the circuit breaker.

When a run stops on budget, unfinished sources remain unmarked so the next run
can resume.

## Accept-Only-If-Better Gate

Every LLM page write goes through `scripts/compile_judge.py`:

- Deterministic checks verify required structure, frontmatter preservation, and
  citation basics.
- A judge model compares old vs. new for lost facts, lost citations, missing
  sections, or degraded reasoning.
- Verdicts are `accept`, `reject`, or `escalate`.

Rejected rewrites keep the old page. Escalations are surfaced for human review.

## Synthesis

`scripts/synthesize.py` and `cron/synth.sh` run after compile. Synthesis uses
budgeted neighborhood probes over compiled pages plus the raw sources that feed
them. Findings are claim-hash deduped and written only to `teams/ai/synthesis/`.

`--scope all` is deliberately deferred. Use neighborhood probes until observed
coverage shows that distant, unlinked graph areas are being missed.

## Cron Shape

The compile machine runs via macOS launchd plists in `~/Library/LaunchAgents/`
and OpenClaw cron jobs. The two systems complement each other: plists for
pure-shell pipeline stages, OpenClaw for agent-driven tasks.

### Sunday Night / Monday Morning (weekly big update)

```
Sun 10:00 PM   ekb.fresh          Volatile data refresh
Sun 11:00 PM   ekb.ingest         Full weekly source ingest
Sun 11:15 PM   ekb.lint            Lint scan after ingest
Sun 11:30 PM   ekb.compile_delta   Delta compile (auto-cap covers full backlog)
Mon  1:45 AM   ekb.research        Research queue
Mon  2:30 AM   ekb.heal_all        Full heal + distill_feedback + routing_learner
Mon  5:00 AM   ekb.synth           Synthesis probes
Mon  6:00 AM   ekb.deploy          Deploy to Explorer
```

### Nightly (Tue–Sat)

```
     1:45 AM   ekb.research        Research queue (daily)
     3:00 AM   ekb.compile_walk    Budgeted maintenance walk (Tue–Sat)
     5:00 AM   ekb.synth           Synthesis probes (daily)
     6:00 AM   ekb.deploy          Deploy (daily)
```

### Daytime (OpenClaw crons)

```
     7:35 AM   com.lifehug.daily   Lifehug daily question (daily)
     7:45 AM   xscout-daily        X/Twitter scout (daily)
     8:00 AM   linkedin-scout-mwf  LinkedIn scout (Mon/Wed/Fri)
    12:00 PM   fitness-daily       Workout reminder (Mon–Sat)
     8:00 PM   fitness-checkin     Evening check-in (Mon–Sat)
```

`cron/compile.sh` and `cron/heal_all.sh` share a lockfile
(`cron/.compile.lock`) so pipeline stages do not overlap. Compile also
rotates `cron/compile.log` before each run when the file exceeds 5 MiB, keeping
5 old runtime logs by default. Override with `EKB_COMPILE_LOG_MAX_BYTES` and
`EKB_COMPILE_LOG_ROTATIONS`. `wiki/log.md` is not rotated by compile; it is the
durable append-only changelog.

## Compile Memory

The system accumulates wisdom about its own failure modes through a feedback
loop. After each Monday heal_all cycle, `scripts/distill_feedback.py` reads
resolved warnings, lint patterns, heal repair frequencies, and compile log
contradictions, then distills them into persistent principles:

- `config/compile-memory.md` — injected into every compile prompt via
  `_load_steering()` alongside MISSION.md and COMPANY.md
- `config/judge-rubric-additions.md` — loaded at runtime by
  `compile_judge.py` to extend the base JUDGE_SYSTEM rubric

Both files are git-committed, human-editable, and safe to delete (conditional
loads — missing file = no change). The distiller also writes:

- `state/proposed-citation-aliases.json` — discovered path migrations
- `state/routing-proposals.md` — routing guidance improvements (via
  `scripts/routing_learner.py`)
- `state/distill-history.json` — metrics trend (one JSON line per run)

See `plans/ekb-compile-memory.md` for the full design.

## Operating Rules

- Do not add a second compile implementation in a skill or cron wrapper.
- Do not use `level`, `quick`, or `standard` as compile concepts.
- Do not write private-tier source facts into public `wiki/`.
- Do not route raw source files into the Explorer sidebar.
- Do not mark a source compiled unless the relevant pass actually consumed it.
