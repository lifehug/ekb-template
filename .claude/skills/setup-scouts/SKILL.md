---
name: setup-scouts
description: Walk a new teammate through setting up XScout and LinkedIn Scout for themselves — handles, API keys, LinkedIn OAuth, Telegram, voice calibration. Use when the user says "set up scouts", "set up xscout", "set up linkedin scout", "onboard scouts", or when user.md/.env are missing.
---

# Scout Onboarding Walkthrough

One-time interactive setup that personalizes XScout and LinkedIn Scout for the current teammate. Writes `teams/cmo/user.md` (per-user config, gitignored) and `teams/cmo/.env` (per-user secrets, gitignored). Ends with a dry-run of both scouts to verify the setup.

## When to use

- First time running scouts on a machine.
- User.md or .env got deleted and needs recreation.
- User explicitly asks "set up scouts" / "onboard me".

## Flow

### Step 1 — Detect current state

Check which files already exist:
- `teams/cmo/user.md` — if exists, ask "user.md exists. Update it or start fresh?" (default: update).
- `teams/cmo/.env` — if exists, ask same.
- `teams/cmo/user.md.example` — must exist (committed); read it to understand the schema.

### Step 2 — Collect handles

Ask the user:
1. "What's your X/Twitter handle? (e.g., @joshfuse)"
2. "What's your LinkedIn handle or profile slug? (e.g., josh-etherfuse)"

### Step 3 — Collect API keys

Check shell environment first:
- `$XAI_API_KEY` — if set, offer to reuse.
- `$ANTHROPIC_API_KEY` — same.

Prompt for any missing keys:
1. "XAI API key (get from https://console.x.ai/)"
2. "Anthropic API key (get from https://console.anthropic.com/)"

These go into `teams/cmo/.env`, NOT user.md.

### Step 4 — Telegram setup

1. Ask: "Do you have a Telegram bot already? (Usually @etherfuse_scout_bot or similar.)"
2. If no, walk them through @BotFather setup:
   - Open Telegram → message @BotFather → `/newbot` → follow prompts → save the token.
3. Ask for the bot token → goes into `.env` as `TELEGRAM_BOT_TOKEN`.
4. Walk getting chat_id:
   - DM the bot from their own account.
   - Visit `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser.
   - Extract the `chat.id` field.
5. Store chat_id in user.md frontmatter (`telegram.chat_id`).

### Step 5 — LinkedIn OAuth

1. Explain: "LinkedIn OAuth requires a one-time flow. This opens a browser, you approve, and we capture the token."
2. Invoke from the repo root: `python3 teams/cmo/skills/linkedin-scout/lnauth.py`
3. On success, `LINKEDIN_ACCESS_TOKEN` gets written to `.env`.
4. If it fails, show the error and let the user skip (they can run `lnauth.py` manually later).

### Step 6 — Voice calibration (auto-harvest from the user's handles)

Automate this step using `teams/cmo/lib/voice_harvest.py`. The helper pulls recent posts from X and LinkedIn via Grok's search tools so the user doesn't have to paste anything.

1. **Harvest X tweets** (requires `XAI_API_KEY` in `.env`):
   ```bash
   python3 teams/cmo/lib/voice_harvest.py --x "<x_handle>" --limit 25
   ```
   Returns JSON array of recent posts (text, url, timestamp, likes, is_reply).

2. **Harvest LinkedIn posts** (optional — LinkedIn is less publicly searchable; may return fewer results):
   ```bash
   python3 teams/cmo/lib/voice_harvest.py --linkedin "<linkedin_handle>" --limit 15
   ```

3. **Extract voice traits and build the hybrid user.md body.** The body has five sections — read `teams/cmo/user.md.example` for the schema and canonical order:

   - **`# My voice` (shared):** identity/tone that applies across BOTH platforms — the values, attitude, rhetorical habits, contrast framings. Derive from patterns present in BOTH X and LinkedIn samples (or just X if LinkedIn returned empty).
   - **`## On X` (X-specific):** case conventions, reply style, length, emoji/hashtag use, how standalone tweets differ from replies. Derive from the X samples only.
   - **`## On LinkedIn` (LinkedIn-specific):** formality, paragraph structure, opening conventions, hashtag/emoji rules, whether they cite specifics. Derive from LinkedIn samples if any; otherwise propose sensible defaults based on the user's X voice + common LinkedIn norms (proper case, 150-300 words, cite specifics, no corporate-speak).
   - **`## Topics I personally weigh more` (shared):** 3-6 topics the user writes about most across both platforms.
   - **`## Things I avoid` (shared):** 3-6 topics/phrases/framings absent from their writing or commonly rejected anti-patterns.

4. **Propose the full user.md body to the user for review.** Show the markdown in the conversation; ask "does this sound like you?" and iterate on specific sections (e.g., "tighten the X section", "LinkedIn should be more formal").

5. **Fallbacks by harvest outcome:**
   - X empty + LinkedIn empty → ask user to paste 3-5 posts from each platform, OR write a skeleton for them to fill in.
   - X found + LinkedIn empty → write X section from data, write LinkedIn section from defaults, tell the user to edit LinkedIn later.
   - Both found → full auto-build.

6. **Do NOT hardcode the user's voice into the scouts.** The voice lives in `teams/cmo/user.md`. The scouts read it at runtime via `load_voice_guidelines(platform)` which slices the right subsection.

### Step 7 — Write files

1. **`teams/cmo/user.md`** — YAML frontmatter with collected structured data, markdown body with voice calibration.
2. **`teams/cmo/.env`** — key=value lines for XAI_API_KEY, ANTHROPIC_API_KEY, LINEAR_API_KEY (if known), TELEGRAM_BOT_TOKEN, LINKEDIN_ACCESS_TOKEN.

Both files are gitignored — confirm this by running `git check-ignore teams/cmo/user.md teams/cmo/.env`.

### Step 8 — Validate

Run dry-run for both scouts:
```bash
python3 teams/cmo/skills/xscout/run.py --dry-run
python3 teams/cmo/skills/linkedin-scout/run.py --dry-run
```

If either fails, surface the error and help debug. Common issues:
- Missing QMD collection → point to `qmd collection add` instructions.
- Missing env var → user skipped a step.
- LinkedIn token expired → re-run `lnauth.py`.

### Step 9 — Next steps

Print to the user:
- "✓ Scouts set up. Invoke `/xscout` or `/linkedin-scout` to run interactively."
- "For nightly cron runs, add `cd /path/to/etherfuse-knowledge && python3 teams/cmo/skills/xscout/run.py --auto` to crontab (on OpenClaw if that's your automation host)."
- "To change your voice calibration later, edit `teams/cmo/user.md` directly."

## Safety

- Never commit `user.md` or `.env` — both are gitignored.
- Never print API keys or tokens back in-conversation after writing. Confirm with "✓ stored in .env" only.
- If any file write fails (permissions, etc.), stop and surface the error — don't leave partial state.
