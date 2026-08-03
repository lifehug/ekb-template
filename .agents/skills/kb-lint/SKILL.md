---
name: kb-lint
description: Run placement lint on the knowledge base — check for misplaced content, exclusion violations, and level mismatches. Use when the user says "lint", "check placement", "review flags", "kb lint".
---

# kb-lint

Check the knowledge base for misplaced files, exclusion violations, low-confidence routes, and access-tier mismatches. Lint is advisory by default: it writes a review report and never blocks compile/deploy unless a future explicit strict mode is used.

## Three Modes of Operation

### Mode 1: Lint Cron (Unattended — OpenClaw)

Called by `cron/lint.sh` after ingest and before compile. Runs `scripts/lint.py`, writes results to `wiki/placement-lint.md`, then delivers flags via Telegram (`scripts/lint_notify.py --telegram`). Cron treats findings as a morning review queue and continues.

All warning producers also synchronize machine-readable records into `state/wiki-warnings.json`. Treat this as the canonical warning queue for automation; the markdown reports remain human-readable views. Each warning has a stable ID, source, kind, affected path, message, open/closed status, timestamps, and a suggested heal strategy.

### Mode 2: Heal-All Cron (Unattended weekly repair loop)

Called by `cron/heal_all.sh` after the large weekly ingest and compile delta. This is the consolidated cron path for lint, judge escalations, and warning cleanup. The wrapper pulls all repos, takes the compile/synth/heal lock, runs `scripts/heal_all.py --apply`, commits/pushes, and requests deploy.

`scripts/heal_all.py` refreshes lint, then loops through heal phases from most deterministic to most model-heavy:

1. `heal.py lint --strategy placement`
2. `heal.py lint --strategy citations`
3. `heal.py escalation --strategy frontmatter`
4. `heal.py escalation --strategy citations`
5. `heal.py escalation --strategy truncation`
6. `heal.py escalation --strategy preserve`
7. `heal.py escalation --strategy missing`
8. `heal.py escalation --strategy all`

The loop reruns lint between rounds when repairs land, stops when stable or at `EKB_HEAL_ALL_MAX_ROUNDS`, and writes:

- `wiki/placement-heal.md` — human-readable classification of placement flags, safe move candidates, recurring confusion pairs, and routing-guidance recommendations.
- `state/placement-heal-ledger.json` — machine memory of repeated placement confusions over time.
- `state/routing-recommendations.json` — structured proposed edits for `information.md`, `exclude.md`, or seeded routing rows.
- `state/wiki-warnings.json` — unified open/closed warning ledger across placement, citation, classification, and judge escalation sources.
- `wiki/heal-all.md` — audit summary of the full cron loop.
- `state/heal-all-last.json` — machine-readable record of the last full loop.

Deleted-source restoration stays off by default. Only enable it deliberately with `EKB_HEAL_ALL_RESTORE_DELETED_SOURCES=1` after confirming the deleted sources should be recovered.

The heal-all lint refresh defaults to `EKB_HEAL_ALL_LINT_TYPE=placement` to keep the repair loop cheap; set `EKB_HEAL_ALL_LINT_TYPE=both` for a weekly semantic classification pass.

For manual dry runs, use `python3 scripts/heal_all.py --notify summary`. Add `--apply` only when you want the same behavior as cron.

### Mode 3: Interactive (Desktop Claude Code)

User says "lint", "check placement", or "run lint". Run `scripts/lint.py` with the appropriate flags, summarize `wiki/placement-lint.md`, then offer to walk the user through results interactively with `./kb lint-review`.

**Do not duplicate the script's logic here.** `scripts/lint.py`, `scripts/heal.py`, and `scripts/heal_all.py` are the canonical implementations for these modes.

---

## Flags

| Flag | Options | Default | What it does |
|------|---------|---------|-------------|
| `--target` | `raw` / `wiki` / `both` | `raw` | What to lint — raw source files, wiki pages, or everything |
| `--type` | `placement` / `classify` / `both` | `placement` | Which linter — keyword/regex (free), Haiku LLM (costs money), or both |
| `--full` | — | off (24h window) | Scan all files instead of just files changed in the last 24h |
| `--notify` | `telegram` / `summary` | none | Deliver results after running |

### Linter types explained

**`placement`** — Fast, free, no LLM. Checks if a file's keyword vocabulary matches its directory. Also checks for exclusion pattern hits (credentials, PII), frontmatter `level:` mismatches, and `route_confidence: low` review items. Use this frequently.

**`classify`** — Haiku LLM call per file. Semantically asks "what tier does this content belong in?" and compares to the directory-inferred tier. Catches things keyword matching misses. Use for weekly deep passes or when you suspect a whole batch is misrouted.

---

## Common Invocations

```bash
# Quick daily check — raw sources, last 24h, placement only
python3 scripts/lint.py

# Full placement scan of everything
python3 scripts/lint.py --target both --full

# Weekly deep pass — all files, both linters
python3 scripts/lint.py --target both --type both --full

# Wiki pages only
python3 scripts/lint.py --target wiki

# Run and notify via Telegram
python3 scripts/lint.py --notify telegram

# Dry-run the consolidated heal loop
python3 scripts/heal_all.py --notify summary

# Apply the consolidated heal loop, cron-style
python3 scripts/heal_all.py --apply --notify summary
```

---

## Interactive Steps (Desktop)

1. Run `python3 scripts/lint.py [flags]`
2. Read `wiki/placement-lint.md` for results
3. Check `python3 scripts/wiki_warnings.py --summary` for the unified open warning queue
4. Run `python3 scripts/heal.py lint --strategy placement --summary-only`
5. Read `wiki/placement-heal.md` for routing-learning recommendations
6. Show summary: N misplaced, N exclusion, N level-mismatch, N low-confidence-route, N classify flags, plus the top routing confusion pairs
7. If flags found, run `./kb lint-review` to walk through each one:
   - Show the file, the issue, and the suggested fix
   - Operator chooses the relevant action: keep, move, edit/redact, ignore, delete, or skip
8. For "move": `git mv` to relocate the file
9. For "ignore": add to `config/placement-lint-ignore.md`
10. For recurring routing confusion: edit the relevant `teams/<team>/information.md`, `teams/<team>/exclude.md`, or seeded routing row, then run `python3 scripts/build_routing_table.py`
11. Rerun `python3 scripts/lint.py [flags]` and compare whether the placement-heal recommendations reduced repeated flags
12. After review: `python3 kb commit` if any changes were made

For a full dry-run of what weekly cron would do, run `python3 scripts/heal_all.py --notify summary`, then read `wiki/heal-all.md`.

---

## Cron Schedule (Dave's machine)

```bash
# Daily — placement lint after ingest and before compile
0 2 * * 1-6 LINT_TARGET=raw LINT_TYPE=placement /path/to/etherfuse-knowledge/cron/lint.sh

# Weekly — full pass, both linters, raw+wiki
0 2 * * 0   LINT_TARGET=both LINT_TYPE=both LINT_FULL=1 /path/to/etherfuse-knowledge/cron/lint.sh

# Weekly heal-all — after Sunday ingest + compile delta/walk complete
30 2 * * 1  /path/to/etherfuse-knowledge/cron/heal_all.sh
```
