# Desktop Setup — EKB with Claude Code

Set up the Etherfuse Knowledge Base on your machine so you can read, search, contribute content, and run the nightly ingest.

## Prerequisites

- Git
- Python 3.11+
- [Bun](https://bun.sh) (`curl -fsSL https://bun.sh/install | bash`) — for QMD
- [Claude Code](https://claude.ai/code) installed and authenticated

## 1. Clone the Repo

```bash
cd ~/Workspace  # or wherever you keep repos
git clone git@github.com:etherfuse/etherfuse-knowledge.git
cd etherfuse-knowledge
```

**If you have Finance access** (CFO team), also clone the private repo:
```bash
git clone git@github.com:lifehug/etherfuse-knowledge-cfo.git teams/cfo
```

**If you have Executive access** (CEO team):
```bash
git clone git@github.com:lifehug/etherfuse-knowledge-ceo.git teams/ceo
```

## 2. Run `./kb onboard`

This is the main setup path — it creates everything else.

```bash
./kb onboard
```

It will ask for:
- Your name, person ID, email, role, team
- What you want captured (→ `teams/<team>/information.md`)
- What you never want stored (→ `teams/<team>/exclude.md`)
- Which ingest sources you use (Gmail, Slack, Telegram, Fireflies, Linear, Attio)
- API keys for each enabled source (writes to `.env`)

At the end it writes:
- `.env` with your credentials + `KB_TEAM` + `PERSON_ID`
- `sources.yaml` (gitignored) with your ingest config
- `teams/<team>/{information,exclude}.md`

And offers to install the nightly ingest cron line (`0 1 * * 1-6 <repo>/cron/ingest.sh`).

## 3. Finish Gmail OAuth (if enabled)

Gmail uses OAuth — the key prompt during `kb onboard` skips it. To complete:

```
/setup-gmail
```

(run this inside a Claude Code session). That skill walks you through Google Cloud credentials + first-auth flow and caches your token at `~/.ekb_gmail_token.json`.

## 4. Install QMD

QMD is the local search engine:

```bash
bun install -g https://github.com/tobi/qmd
```

## 5. Register QMD Collections

Only add collections you have access to (see CLAUDE.md access matrix):

**Everyone:**
```bash
qmd collection add ~/Workspace/etherfuse-knowledge/shared --name ekb-shared
qmd collection add ~/Workspace/etherfuse-knowledge/wiki --name ekb-wiki
```

**If you have Finance access:**
```bash
qmd collection add ~/Workspace/etherfuse-knowledge/teams/cfo --name ekb-cfo
```

**If you have Executive access:**
```bash
qmd collection add ~/Workspace/etherfuse-knowledge/teams/ceo --name ekb-ceo
```

**Generate embeddings:**
```bash
qmd embed
```

Takes 1–2 minutes. Re-run when content changes significantly (or let the nightly compile handle it).

## 6. Open in Claude Code

```bash
cd ~/Workspace/etherfuse-knowledge
claude
```

Claude Code reads the project's `CLAUDE.md` and `.claude/settings.json` automatically. Available slash commands:

| Command | What it does |
|---------|-------------|
| `/kb-ingest` | Interactive ingest — pull fresh, classify, route, or promote cron inbox |
| `/kb-compile [entity]` | Compile wiki pages (on-demand or full nightly) |
| `/kb-deploy` | Ship to fly.dev (Dave only) |
| `/kb-add` | Add content with proper routing |
| `/kb-research <q>` | Produce a research brief |
| `/kb-commit` | Commit + push across main + available private repos |
| `/team add/edit/delete/doctor` | Manage team lifecycle and validate access/source config |
| `/kb-lint` | Review placement lint flags |
| `/kb-fresh` | Run Fresh, the volatile-data research engine for yields, rates, and TVL |

## 7. Verify It Works

```bash
# Search works
qmd query "what is our custody model" -n 3

# Ingest dry-run (no writes)
python3 -m lib.ingest --dry-run

# Single-source ingest
python3 -m lib.ingest --source fireflies --since 1d
```

If all three succeed, you're set up. The last command will actually write a few files to `teams/<your-team>/docs/inbox/fireflies/` — commit or discard as you like.

## Troubleshooting

| Problem | Fix |
|---------|-----|
| `qmd: command not found` | Install via bun (step 4), restart terminal |
| `qmd query` returns nothing | Run `qmd embed` to generate embeddings |
| `lib.ingest` errors on a source | Check `.env` has the required API keys (see `sources.yaml.example` notes) |
| Gmail fetcher says "auth failed" | Run `/setup-gmail` to complete OAuth |
| `./kb commit` fails with push error | Run `./kb pull` first, then `./kb commit` |
| Collections not found | Re-run `qmd collection add` commands from step 5 |

## Daily Workflow

1. `cd ~/Workspace/etherfuse-knowledge && claude`
2. `/kb-ingest` to promote last night's inbox or pull fresh targeted artifacts
3. Ask questions — Claude searches QMD first
4. Add content — `/kb-add` or let Claude route it
5. `/kb-commit` when ready to share
