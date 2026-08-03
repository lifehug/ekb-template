---
name: linkedin-scout
description: Run LinkedIn Scout interactively. Surfaces LinkedIn engagement opportunities — thought-leadership posts, institutional adoption signals, draft comments in your voice. Use when the user says "run linkedin scout", "check LinkedIn", "scout linkedin", or "what's happening on LinkedIn in RWA".
argument-hint: "[--topic 'focus area'] [--dry-run]"
---

# Run LinkedIn Scout interactively

Drives `teams/cmo/skills/linkedin-scout/run.py` interactively. Same pattern as `/xscout` but for LinkedIn.

## When to use

- User wants fresh LinkedIn intelligence.
- User wants to draft a comment on a specific post.
- User wants to check today's briefing before committing.

## Prerequisites

1. `teams/cmo/user.md` filled in (linkedin_handle set in frontmatter, voice in body).
2. `teams/cmo/.env` has `XAI_API_KEY`, `ANTHROPIC_API_KEY`, `LINKEDIN_ACCESS_TOKEN`.
3. QMD available.

If `LINKEDIN_ACCESS_TOKEN` is missing or expired, tell the user to run `python3 teams/cmo/skills/linkedin-scout/lnauth.py` to refresh.

## Workflow

1. **Ask the user** (optional): "Specific topic or let rotation pick?"

2. **Invoke the engine:**
   ```bash
   python3 teams/cmo/skills/linkedin-scout/run.py [flags]
   ```
   For review-first runs: `--no-telegram`.

3. **Parse + summarize.** Same shape as XScout: TL;DR, top 2–3 opportunities with drafts, path to full briefing at `teams/cmo/docs/research/linkedin-scout/YYYY-MM-DD-linkedin-scout.md`.

4. **Offer next actions:**
   - "Post comment on post #N?" → `python3 teams/cmo/skills/linkedin-scout/lnpost.py --url <url> --text <text>`.
   - "Send to Telegram?" → re-run without `--no-telegram`.
   - "Regenerate?" → `--force`.

## LinkedIn quirks

- 14-day cooldown on re-surfacing the same author (tunable via `--cooldown-days`).
- Drafts are longer (150-300 words) and more formal than X drafts — LinkedIn norms penalize terse posts.
- `lnpost.py` posts via the user's authenticated token — **once posted, visible on the user's public profile**. Always confirm before posting.

## Output location

`teams/cmo/docs/research/linkedin-scout/YYYY-MM-DD-linkedin-scout.md`, written via `lib.deposit` with research-engine frontmatter (`produced_by: linkedin-scout`, `deposited: v1`, `level: marketing`).

LinkedIn Scout searches online each run and does not cache raw scrape data in the skill tree. Operational state lives under `state/research-engines/linkedin-scout/`; metadata-only run telemetry lives at `logs/research-engines/linkedin-scout.jsonl`.

Interactive and cron runs use the same script; the skill is only the human-in-the-loop wrapper. Cron uses `python3 teams/cmo/skills/linkedin-scout/run.py --auto`.
