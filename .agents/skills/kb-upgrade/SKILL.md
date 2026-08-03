---
name: kb-upgrade
description: Run the trust-upgrade research engine interactively — surface low-trust wiki pages that should be authoritative, hunt corroborating sources (QMD → web), and deposit them so the next compile can raise their trust. Use when the user says "run upgrade", "kb upgrade", "upgrade trust", "corroborate low-trust pages", or wants to raise a specific page's trust.
---

# Run the `upgrade` research engine interactively

> `kb-upgrade` drives the `upgrade` engine (`scripts/upgrade.py`) — same pattern
> as `kb-fresh` → `fresh.py`. The engine key, script, and cron stay `upgrade`;
> the interactive skill is `kb-upgrade`.

Drives `scripts/upgrade.py` so the user can review the low-trust candidate list,
pick which pages to work, and see what corroboration was found before it's
deposited. Same engine the nightly `cron/upgrade.sh` runs unattended.

`upgrade` is **deposit-only**: it never edits wiki pages or sets trust. It
deposits corroborating sources to `shared/research/`; the next wiki compile
folds them in with citations and `scripts/page_trust.py` recomputes the page's
`trust_level` upward through the normal merge + accept-only-if-better path.

## Workflow

1. **Show the candidate list (dry-run first):**
   ```
   python3 scripts/upgrade.py --limit 10
   ```
   This prints the lowest-trust, highest-importance pages (live-token markets,
   pinned concepts, theses first) without writing anything. Relay the list to
   the user — page, current trust level, and why it reads low.

2. **Let the user choose scope.** Ask which pages to work (or "the top N"). For a
   targeted single page, they can name it; otherwise use `--limit N`.

3. **Run for real:**
   ```
   python3 scripts/upgrade.py --apply --limit <N>
   ```
   Each page gets a QMD pass + a live web pass (model router `search` role), and
   a corroboration brief is deposited to `shared/research/` (raw web findings to
   `shared/research/raw/`). Briefs with no web corroboration are marked `draft`.

4. **Summarize** what was deposited per page and which claims it corroborates.
   Remind the user that trust rises on the **next compile** (`/kb-compile`), not
   immediately — the deposit feeds the merge.

5. **Offer next step:** run `/kb-compile` on the affected pages to fold the
   corroboration in now, or let the nightly compile pick it up.

## Notes

- The candidate set is the same "high-value but low-trust" pages
  `scripts/lint_trust.py` flags (shown in the Review Hub → Trust tab), extended
  to all low/medium-trust pages.
- Registered in `config/research-engines.yaml`; certify compliance with
  `python3 scripts/research.py --lint upgrade`.
- Cron: `0 1 * * * /path/to/etherfuse-knowledge/cron/upgrade.sh` (before the
  compile delta). Bound per-run cost with `EKB_UPGRADE_LIMIT`.
