---
name: setup-gmail
description: Walk a new teammate through connecting Gmail to EKB — Google Cloud OAuth setup, credentials download, first-auth run, and a test search. Use when the user says "set up gmail", "connect gmail", "onboard gmail", or when `lib/gmail.py` runs and complains about missing credentials.
---

# Gmail Onboarding Walkthrough

One-time interactive setup that lets EKB ingest scripts read the current teammate's Gmail. Writes `~/.ekb_gmail_credentials.json` and `~/.ekb_gmail_token.json` — both user-local, never in the repo.

## When to use

- First time running anything that touches `lib/gmail.py` on a machine.
- `lib/gmail.py` failed with "No Gmail OAuth credentials found."
- User explicitly says "set up gmail" / "connect my gmail".

## Flow

### Step 1 — Detect current state

Check in order:

1. `~/.ekb_gmail_credentials.json` — new EKB setup.
2. `~/.bd_gmail_credentials.json` — legacy BD setup. If present, offer to symlink/copy to the EKB path so the user can reuse. The `lib/gmail.py` module already falls back to the legacy path, so copying is optional but makes intent explicit.
3. `$GMAIL_CREDENTIALS_PATH` — custom location. If set and exists, done.
4. `~/.ekb_gmail_token.json` — if present along with credentials, the user is already set up; jump to Step 5 (validate).

If (2) matches and (1) doesn't, ask:

> "I see you have existing BD Gmail credentials at `~/.bd_gmail_credentials.json`. Reuse those for EKB, or set up fresh credentials for a clean separation?"

Default: reuse (copy to `~/.ekb_gmail_credentials.json`, same for the token if present).

### Step 2 — Create OAuth credentials in Google Cloud

Only if the user needs to start from scratch:

Tell the user:
> "Gmail API access requires a one-time Google Cloud setup. It takes about 3 minutes."

Walk them through:
1. Open https://console.cloud.google.com/
2. Create (or pick) a project — any name, e.g. "ekb-<your-name>"
3. Navigate to **APIs & Services → Library**, search "Gmail API", **Enable**
4. **APIs & Services → OAuth consent screen** — internal (if Workspace) or external + add themselves as a test user
5. **APIs & Services → Credentials → Create Credentials → OAuth client ID**
   - Application type: **Desktop app**
   - Name: anything (e.g. "ekb-local")
6. Click **Download JSON**, save as `~/.ekb_gmail_credentials.json`

Confirm the file exists:
```bash
ls -la ~/.ekb_gmail_credentials.json
```

### Step 3 — First authentication

Run:
```bash
python3 lib/gmail.py --query "in:inbox" --max 1
```

This triggers `InstalledAppFlow.run_local_server()`, opens a browser, the user grants read-only access, and the token is cached to `~/.ekb_gmail_token.json`.

If the user is on a headless machine, explain that the OAuth flow needs a local browser — they should run this step on their laptop once, then copy `~/.ekb_gmail_token.json` to the headless host.

### Step 4 — Install Python deps if missing

If the first-auth step errors with "Missing Google API libs", run:
```bash
pip install google-api-python-client google-auth-oauthlib
```

Retry Step 3.

### Step 5 — Validate with a real search

```bash
python3 lib/gmail.py --query "in:inbox newer_than:7d" --max 3
```

Should print 3 recent emails' metadata. If yes, setup is done.

### Step 6 — Next steps

Tell the user:
- "✓ Gmail connected. Any team's `fetch-gmail.py` can now import `from lib import gmail`."
- "Scope is readonly. To add send/modify, edit `SCOPES` in `lib/gmail.py` and delete `~/.ekb_gmail_token.json` to force re-auth."
- "To use this on the nightly cron host, copy `~/.ekb_gmail_credentials.json` and `~/.ekb_gmail_token.json` to the same paths on that machine."

## Safety

- The credentials JSON and token are both user-local (`$HOME`) and never in the repo — `.gitignore` also covers the repo-root fallback path `gmail_credentials.json`.
- Scope is `gmail.readonly` only. If a future feature needs send/modify, widen the scope and the user will re-auth once.
- Never print the contents of either JSON file back in-conversation after writing.
