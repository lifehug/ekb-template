---
name: kb-fresh
description: Run Fresh, the volatile-data research engine. Refreshes yields, rates, and TVL by depositing raw source snapshots plus a current-state research artifact, then rendering shared/volatile.md for existing wiki citations. Use when the user says "refresh yields", "update rates", "fresh data", or "run fresh".
---

# Run Fresh

Fresh is the volatile-data research engine. It answers a standing research
question: "What are the current Etherfuse market facts with a shelf life?"

Fresh follows the Research Engine Contract: source snapshots and the current
brief are deposited via `lib.deposit`, while `shared/volatile.md` is rendered as
a compatibility view for existing wiki citations.

## When to use

- User wants current Stablebond APYs, TVL, central bank rates, or volatile market facts.
- User says "run fresh", "refresh yields", "update rates", or "fresh data".
- The compile machine needs to refresh volatile data before nightly compile.

## Workflow

1. Run the engine:
```bash
./kb fresh [--force] [--dry-run]
```

For an engine-only run without git commit/push behavior:
```bash
python3 scripts/fresh.py [--force] [--dry-run]
```

2. Read the command output. It reports:
- which entries were already fresh
- which sources were refreshed
- which manual entries are stale
- the deposited brief path, usually `shared/research/fresh-volatile-market-data.md`

3. Summarize to the user:
- the deposited brief path
- the volatile compatibility path: `shared/volatile.md`
- the changed APY/TVL rows, if any
- any stale manual sources that still need human refresh

4. If the user ran with `--no-push` or engine-only mode, remind them to run
`/kb-commit` to save. Normal `./kb fresh` and `cron/fresh.sh` handle commit
and push unless `--no-push` or `--dry-run` is used.

## Output location

- Current brief: `shared/research/fresh-volatile-market-data.md`
- Raw source snapshots: `shared/research/raw/YYYY-MM-DD-fresh-*.md`
- Compatibility view: `shared/volatile.md`
- Telemetry: `logs/research-engines/fresh.jsonl`

## Notes

- Fresh is not a queued one-off research question. It is a standing research
engine with TTL/staleness checks.
- `shared/volatile-refresh.log` is now a short compatibility status file; the
durable research output is the deposited brief and raw snapshots.
