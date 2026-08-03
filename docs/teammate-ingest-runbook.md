# EKB Teammate Ingest — Setup Runbook

Your job is simple: **push your content into the KB**. A dedicated compile machine
handles turning that content into wiki pages. You just need ingest running — either
as a nightly cron or as an on-demand skill inside Claude Code.

> **Commissioning via an AI agent:** open a Claude Code / Codex session and say:
> *"Set up ingest on this machine by following docs/teammate-ingest-runbook.md.
> Stop and ask me for credentials when you reach them. Run the verification step
> and show me the result before installing the cron."*

---

## What ingest does

Every night (or on demand), ingest pulls from your connected sources — Gmail,
Slack, Fireflies, Linear, Attio — classifies each artifact, and routes it into
the right place in the KB (`teams/<your-team>/docs/`). The compile machine picks
it up during its 2:30 AM run and turns it into wiki pages. Your content is in the
wiki the same night.

You never run compile. You never run deploy. Ingest is the whole job.

---

## Prerequisites

- Git and Python 3.10+
- SSH key added to GitHub (or HTTPS + PAT with repo read/write access)
- API keys for the sources you want to capture (see step 2)

---

## 1. Clone the repo

```bash
git clone git@github.com:etherfuse/etherfuse-knowledge.git ~/ekb
cd ~/ekb
```

If you have Finance access (CFO team), also clone the private repo:
```bash
git clone git@github.com:lifehug/etherfuse-knowledge-cfo.git teams/cfo
```

---

## 2. Run `./kb onboard`

This is the only setup command. It interactively configures everything:

```bash
./kb onboard
```

It will ask for:
- Your name, person ID, email, role, and team
- Which sources to capture (Gmail, Slack, Fireflies, Linear, Attio, Telegram)
- API keys for each enabled source

At the end it writes:
- `.env` — your credentials + `KB_TEAM` + `PERSON_ID`
- `sources.yaml` — your ingest config (gitignored, machine-local)

And offers to install the nightly cron line:
```
0 1 * * 1-6  /path/to/ekb/cron/ingest.sh
```

**Accept the cron prompt** unless you prefer to run ingest manually (see step 4b).

### API keys you'll need

| Source | Key / Auth |
|--------|-----------|
| Gmail | OAuth — see step 3 |
| Slack | `SLACK_USER_TOKEN` — xoxp- token, needs `search:read` scope |
| Fireflies | `FIREFLIES_API_KEY` — from app.fireflies.ai → Settings → API |
| Linear | `LINEAR_API_KEY` — from linear.app → Settings → API |
| Attio | `ATTIO_API_KEY` — from attio.com → Settings → API keys |

Only add keys for sources you actually use. Unused sources can stay disabled.

---

## 3. Finish Gmail OAuth (if enabled)

Gmail uses OAuth — `kb onboard` skips the key prompt. Complete it once:

```bash
/setup-gmail
```

Run this inside a Claude Code session (`claude` from the repo root). It walks
you through the Google Cloud credentials flow and caches your token at
`~/.ekb_gmail_token.json`.

If you don't have a Claude Code session handy, run directly:
```bash
cd ~/ekb && python3 -m lib.ingest --source gmail --since 1d
```
It will open a browser OAuth flow on first run.

---

## 4. Choose: cron or skill

### 4a. Nightly cron (recommended — set and forget)

If you accepted the cron prompt in step 2, you're done. Verify it's installed:

```bash
crontab -l | grep ingest
```

You should see:
```
0 1 * * 1-6  /Users/<you>/ekb/cron/ingest.sh
```

Your ingest runs at 1:00 AM Mon–Sat, pushes to git, and the compile machine
picks it up at 2:30 AM. Your content is in the wiki by morning.

**Timing contract:** your ingest must finish and push by ~2:15 AM. The default
window is fine for most machines. If your machine sleeps overnight, nothing is
lost — your content just rides the next night's compile.

### 4b. On-demand skill (Claude Code)

If you prefer to run ingest manually when you have something to capture:

```bash
cd ~/ekb && claude
```

Then use the slash command:
```
/kb-ingest
```

This pulls recent artifacts from all your enabled sources, classifies them,
and routes them into the KB. Run it whenever you want — after a big meeting,
at end of day, or before a compile if you want something included tonight.

To trigger a compile of your new content immediately (without waiting for the
nightly run):
```
/kb-ingest        ← pull fresh
/kb-commit        ← push to git
```
Then message whoever manages the compile machine to run
`python3 scripts/wiki_compile.py focus <entity>` from the repo root for the
specific existing wiki page you updated. If the entity is brand new, ask them
to run `python3 scripts/wiki_compile.py delta` instead so extraction can create
the page.

---

## 5. Verify ingest works

```bash
cd ~/ekb && python3 -m lib.ingest --dry-run
```

This shows what would be pulled and where it would route — writes nothing.
If it runs without errors, you're set up correctly.

For a real test (writes files, ~$0):
```bash
python3 -m lib.ingest --source fireflies --since 2d
```

Check what landed:
```bash
ls teams/<your-team>/docs/inbox/
```

Then commit:
```bash
./kb commit
```

---

## 6. Update `sources.yaml` for nightly cadence

`kb onboard` may have set `since: 7d` for your sources. Change these to `since: 2d`
so nightly runs only re-pull a 2-day lookback instead of 7:

```bash
# Edit ~/ekb/sources.yaml and change all `since: 7d` → `since: 2d`
sed -i 's/since: 7d/since: 2d/g' ~/ekb/sources.yaml
```

This avoids re-fetching + re-classifying stale artifacts every night
(harmless to the KB but wastes API calls).

---

## That's it

You're done. From here:

- **Cron path:** nothing to do — your content pushes automatically each night
- **Skill path:** run `/kb-ingest` whenever you have something to capture

The compile machine handles everything else. Your wiki pages will appear at
`wiki/entities/` and `wiki/concepts/` after the nightly compile.

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| `lib.ingest` errors on a source | Check `.env` has the right key; re-run `./kb onboard` to fix |
| Gmail auth failed | Run `/setup-gmail` or `python3 -m lib.ingest --source gmail --since 1d` (triggers browser OAuth) |
| Cron not pushing | Check `cron/ingest.log` for errors; confirm SSH key has push access |
| Content not showing in wiki | Check compile machine ran (`tail ~/ekb/cron/compile.log`); your content may be in next night's batch |
| `./kb commit` fails | Run `./kb pull` first to sync, then retry |
