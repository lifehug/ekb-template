---
name: kb-synth
description: Synthesize phase of the EKB pipeline — AI-driven cross-corpus connection finding, run as budgeted neighborhood probes (one entity + its linked pages + their raw sources per Opus extended-thinking call). Writes only claim-hash-deduped new findings to teams/ai/synthesis/ (ai tier — CEO+CFO only). Downstream of compile; interactive counterpart of cron/synth.sh. Triggers on "synthesize", "kb synth", "run synthesis", "find connections", "probe [entity]".
---

# kb-synth

Run the EKB synthesize stage: surface meaningful, non-obvious connections across the knowledge graph that no single page states.

## Core Principle

Compile maintains *correct* pages under hard schemas and trust gates. Synthesis is *research* — free-rein hypothesis generation, ranked by business impact × speed × ease against `config/MISSION.md` + `config/COMPANY.md`. The two are separate stages with separate budgets: pausing synthesis never affects wiki freshness.

## How It Works

`scripts/synthesize.py` is the canonical implementation (cron and this skill share it):

1. **Pick neighborhoods** — company pages prioritized by fresh compile output since their last probe (tracked in the ledger), never-probed entities next, plus an ε-random slice so coverage spreads across the whole graph over weeks.
2. **Build the probe corpus** — the focal page + its `[[wiki-linked]]` pages + the raw sources that feed or mention them (ledger reverse index + term match). All-seeing: includes private CFO/CEO content when those repos are present. Bounded to one context window — no silent truncation.
3. **One Opus extended-thinking call per probe**, steered by MISSION + COMPANY, shown all prior finding titles/theses so it returns only genuinely new connections. Returning zero pages is a good outcome.
4. **Dedupe + write** — claims are hashed (slug + normalized thesis) into `state/compile-ledger.json`; only new claims become pages in `teams/ai/synthesis/` with provenance frontmatter (`source_trust: reported`, `confidence`, `neighborhood`). Index + log maintained in the same directory (titles stay ai-tier).

## Usage

```bash
python3 scripts/synthesize.py                 # probe until budget spent (default 4 probes)
python3 scripts/synthesize.py --entity canton # probe one specific neighborhood
python3 scripts/synthesize.py --probes 2      # cap probe count
python3 scripts/synthesize.py --dry-run
```

Budget: `--budget-usd` (default $4/run — no env config needed). The cost meter stops cleanly at the cap; the ledger checkpoints after every probe.

Interactive triggers: "synthesize", "probe canton", "find connections around korea".

## Access Tier (critical)

Output lands ONLY in `teams/ai/synthesis/` — the **ai tier (CEO + CFO)**, a private nested repo. Synthesis reads finance + executive data, so its findings must never be written to the general wiki, shared/, or any other tier. On machines without `teams/ai/`, the script exits without writing anywhere — do not work around this.

Every claim carries an inline `[citation]` to its source path. Humans review findings; strong ones may graduate into structured wiki sections (a human decision, not automatic).

## Scope

`--scope all` (whole-corpus backstop pass) is deliberately deferred — see `docs/compile-architecture.md`. Run probes for a few months first; add the global pass only if findings visibly miss cross-corpus links between unlinked neighborhoods.

## Cron Setup

```bash
# After the nightly delta + walk (see cron/compile.sh):
30 3 * * * /path/to/etherfuse-knowledge/cron/synth.sh
```

The cron shares compile's lockfile so runs never overlap, pulls all repos first, and commits via `./kb commit` (synthesis output lives in the private teams/ai repo).
