# Research Engine Contract (v1)

Machine instructions for building anything that **goes out to learn something
and stores it in the EKB** — scouts, meeting prep, competitor watchers,
question answerers, any team script that gathers external information. If you
(an AI agent) are asked to build such a tool, follow this contract. The
`/new-research-engine` skill walks these steps; this document is the
authority.

A research engine = **your discovery logic** (unique per engine — APIs,
search, scraping, MCP tools; the contract does not constrain it) + **the
standard deposit** (uniform for every engine; the contract IS the deposit).

## Two archetypes (pick one; the deposit is identical either way)

Engines differ in exactly one place — **what populates the work-list** — and
that splits them cleanly in two. Everything downstream of the work-list (gather
→ deposit → compile picks it up → it becomes an authoritative source) is the
same. Knowing which archetype you're building tells you how to schedule it.

| | Work-list source | Drains? | Examples | How it's scheduled |
|---|---|---|---|---|
| **A. Draining queue** | human-supplied questions in `shared/research/queue.yaml` (or the per-machine `research-queue.yaml`) | yes — each item is answered once, then moves to `completed:` | `kb-research` | the queue cron (`cron/research.sh`) processes pending items |
| **B. Self-refreshing standing engine** | regenerated from **live state** every run — never drains | no — recomputes its targets each run | `fresh` (volatile-data TTLs), `upgrade` (low-trust pages), `xscout`/`linkedin-scout` (social feeds) | its own `run.py --auto`, either a direct crontab line or a `cron/<engine>.sh` wrapper |

**The rule for new work.** A one-off "find me X" → **don't build an engine**;
add it to the queue (Archetype A) and the existing runner handles it. Only build
a new engine when the work is **standing** — a target set that regenerates from
live state on a cadence (a new feed, a new volatile domain, a new KB-state-driven
sweep). Standing engines are near-identical to `fresh`; copy it.

**Wrapper vs. direct cron (Archetype B only).** If the engine's output must enter
the compile/deploy path (deposits to `shared/research/` that the wiki cites),
give it a `cron/<engine>.sh` wrapper that does `kb pull → run --auto →
commit/push → qmd reindex → request_deploy` — like `cron/fresh.sh` and
`cron/upgrade.sh`, and declare a `cron:` field in the registry. If the output is
only a notification/briefing (xscout, linkedin-scout), a direct
`run.py --auto` crontab line is enough — no wrapper, no `cron:` field.

**Skill naming.** Shared/pipeline engines take the `kb-` prefix
(`kb-research`, `kb-fresh`, `kb-upgrade`); the engine key, script, and cron keep
the bare name (`upgrade` → `scripts/upgrade.py` → `cron/upgrade.sh`, skill
`kb-upgrade`). Team-owned engines stay bare (`xscout`, `linkedin-scout`).

## Rules

1. **The deposit is the mandatory output.** Every run that learned something
   MUST store it via `lib/deposit.py`. Deliverables (PDF, OpenClaw/Telegram
   message, Linear comment, terminal output) are OPTIONAL and flexible — when
   present, render them FROM the deposited markdown, never instead of it. An
   engine with no human-facing output at all is fully compliant.

2. **Register before depositing.** Add an entry to
   `config/research-engines.yaml` (fields documented in that file). The
   `trust_default` is chosen WITH the user at creation time — propose one
   (briefs from synthesis over cited sources → `authoritative`; briefings
   over social/unverified feeds → `reported`) and have the user confirm.

3. **Never construct output paths.** `lib/deposit.py` computes them from the
   registry: shared engines → `shared/research/` (+`raw/`); team engines →
   `teams/<team>/docs/research/<engine>/` (+`raw/`); elevated tiers →
   `teams/cfo|ceo/docs/research/<engine>/` (guarded — refused when the
   private repo is absent; the refusal is correct, do not work around it).
   Every computed location is inside compile's scanned source dirs, so
   deposits are visible to the next nightly delta by construction.

4. **Deposit raw context** for everything fetched externally (verbatim,
   minimally cleaned, never summarized — summaries belong in the brief),
   UNLESS the registry declares `deposits_raw: false` (a conscious exemption
   for high-volume feeds; briefings then carry `source_ref` URLs instead).

5. **Operational logs are not research artifacts.** Engines may write
   metadata-only run telemetry (status, counts, paths, durations, errors) to
   `logs/research-engines/<engine>.jsonl` via `lib.research_log`. These files
   are gitignored and per-machine. Never put raw fetched content, source text,
   summaries, recommendations, or drafts in operational logs; those belong in
   `deposit_raw` or `deposit_brief`. Per-machine dedup/cooldown state belongs
   under `state/research-engines/<engine>/`, not under a skill-local `data/`
   or `state/` directory.

6. **Default shape: script + skill, like the EKB pipeline phases.** A script
   with an `--auto` (cron) path, optionally wrapped by a thin skill for
   interactive use — both calling the same code. Not a requirement (a pure
   skill like meeting-prep is fine), but build this shape unless told
   otherwise. Cron wiring: `0 6 * * * python3 /path/teams/<team>/skills/<name>/run.py --auto`.

7. **Trust the refusals.** `deposit_raw`/`deposit_brief` hard-refuse invalid
   deposits with a verbose error explaining why and how to fix it. Fix your
   call; never bypass with a direct file write — a hand-written file fails
   lint (no `deposited:` stamp).

## The API

```python
import sys; sys.path.insert(0, "<kb_root>")
from lib.deposit import deposit_raw, deposit_brief, DepositError

# every fetched page/post/doc, verbatim:
deposit_raw(page_text, engine="my-engine", source="web",
            source_ref="https://...", slug="canton-custody-thread")

# the run's synthesized output:
deposit_brief(markdown_body, engine="my-engine",
              slug="canton-watch-2026-06", title="Canton watch — June",
              sources=[{"label": "X thread", "ref": "https://..."}],
              related=[str(raw_path)], triggered_by="cron")
```

Shell / agent-skill equivalent (body on stdin):

```bash
echo "$content" | python3 -m lib.deposit raw --engine my-engine \
    --source web --source-ref "https://..." --slug canton-thread
cat brief.md | python3 -m lib.deposit brief --engine my-engine \
    --slug canton-watch --title "Canton watch" --source "X=https://..."
```

What the deposit layer does for you (do not reimplement any of it): computed
paths, provenance frontmatter, redaction (`lib/redact`), idempotent re-runs,
the `deposited: v1` compliance stamp, tier guards.

## Certification

```bash
python3 scripts/research.py --lint <engine>    # itemized ✓/✗ punch list
```

Iterate until `RESULT: COMPLIANT`. The nightly lint stage sweeps every
registered engine and reports drift in `wiki/placement-lint.md` (advisory —
lint never gates).

## Migrating an existing script

If you (an AI agent) were told to migrate an existing tool to this contract,
the discovery and synthesis logic stays UNTOUCHED — you are only replacing how
results are stored:

1. Read the script. Identify every place it writes a file, posts a message, or
   renders a PDF from gathered information.
2. Register it (Rule 2) — infer team/kind from where it lives and how it runs;
   propose `deposits_raw` and `trust_default` per Rule 2/4 and confirm with
   the user.
3. Replace each KB file-write with `deposit_raw` (fetched context) or
   `deposit_brief` (synthesized output). Delete any hand-rolled frontmatter,
   redaction, or path construction — deposit owns all of it.
4. Keep deliverables (messages, PDFs, Linear comments) but reorder if needed:
   deposit first, render the deliverable from the deposited markdown.
5. Certify: `python3 scripts/research.py --lint <name>` and fix until
   `RESULT: COMPLIANT`. Run the script once with `--dry-run` (add the flag if
   it lacks one — deposit supports `dry_run=True`).
6. Old output files the script wrote pre-migration will show as lint warnings
   ("no deposit stamp") — leave them; they age out or get re-deposited on the
   next run.

## Why this exists

Deposited output lands in directories the compile delta scans, with the
frontmatter trust gating needs — so everything any engine learns flows into
the wiki that night and into synthesis after. An engine that stores its
findings its own way produces files compile can't trust and lint can't check;
that knowledge is effectively lost. Deposit = the engine's work compounds.
