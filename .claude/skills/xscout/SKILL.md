---
name: xscout
description: Run XScout interactively. Surfaces X/Twitter engagement opportunities — brand mentions, RWA ecosystem trends, draft replies in your voice. Use when the user says "run xscout", "check X mentions", "scout twitter", or "what's happening on X in RWA".
argument-hint: "[--topic 'focus area'] [--dry-run]"
---

# Run XScout interactively

Drives `teams/cmo/skills/xscout/run.py` interactively so the user can focus the scout, review results in-conversation, and engage (post replies) through a human-in-the-loop flow.

## When to use

- User wants fresh X/Twitter intelligence for Etherfuse.
- User wants to engage with a specific tweet but wants a drafted reply first.
- User wants to check today's briefing before committing/posting.

## Prerequisites

Check these before running:
1. `teams/cmo/user.md` exists and is filled in (not the example). If missing, tell the user to run `/setup-scouts` first.
2. `teams/cmo/.env` exists with `XAI_API_KEY` and `ANTHROPIC_API_KEY`.
3. QMD is available: `which qmd` returns a path.

If any prerequisite fails, stop and tell the user what's missing.

## Workflow

1. **Ask the user** (optional): "Any specific topic to focus on, or let rotation pick?" If they give a topic, pass `--topic "<topic>"`.

2. **Invoke the engine** (Bash):
   ```bash
   python3 teams/cmo/skills/xscout/run.py [flags]
   ```
   For a review-before-send run, include `--no-telegram` so nothing ships externally before the user approves.

3. **Parse output.** The briefing path is printed to stderr (`💾 Saved: …`). The briefing markdown is on stdout.

4. **Summarize to the user:**
   - TL;DR (pulled from the briefing's `## TL;DR` section).
   - 2–3 top engagement opportunities with draft replies.
   - Path to the full briefing: `teams/cmo/docs/research/xscout/YYYY-MM-DD-xscout.md`.

5. **Offer next actions:**
   - "Post reply to tweet #N?" → runs `teams/cmo/skills/xscout/post_reply.sh <tweet-url> <reply-text>`.
   - "Send briefing to Telegram?" → re-run without `--no-telegram`.
   - "Regenerate with different topic?" → re-run with `--force --topic`.

## Output location

Briefings always land at `teams/cmo/docs/research/xscout/YYYY-MM-DD-xscout.md` via `lib.deposit`, with research-engine frontmatter (`produced_by: xscout`, `deposited: v1`, `level: marketing`). The file is indexed by QMD on next rebuild and visible in the EKB Explorer under `marketing` tier.

## Notes

- The briefing gate is automated — there's no "save to KB?" prompt anymore. The skill always writes.
- XScout searches online each run and does not cache raw scrape data in the skill tree. Operational state lives under `state/research-engines/xscout/`; metadata-only run telemetry lives at `logs/research-engines/xscout.jsonl`.
- For cron (unattended) runs on OpenClaw, run `python3 teams/cmo/skills/xscout/run.py --auto` from the repo root.
- Interactive and cron runs use the same script; the skill is only the human-in-the-loop wrapper.
