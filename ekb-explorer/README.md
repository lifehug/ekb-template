# EKB Wiki Explorer

Lightweight web UI for browsing the Etherfuse Knowledge Base wiki.

## Setup

```bash
cd ekb-explorer
npm install
npm start
```

Open http://localhost:3000

## What it does

- Browse all wiki pages (companies, concepts, markets, analyses)
- Search via QMD (falls back to text search if QMD isn't available)
- View connection graphs between entities
- Pipeline kanban view of company deal stages
- Renders markdown with tables, wiki links, and contradiction callouts

## Requirements

- Node.js 18+
- Wiki pages in `../wiki/` (run wiki-compile first)
- QMD (optional, for full-text search — falls back to grep without it)

## Access control (RBAC)

Content is tagged by directory into internal content levels. These labels are
for path filtering, QMD collection scoping, compile boundaries, and source
organization:

| Level       | Sources                                                           |
|-------------|-------------------------------------------------------------------|
| `general`   | `wiki/`, `shared/`, `teams/sales/`, unlisted team dirs            |
| `finance`   | `teams/cfo/` (legal, compliance, treasury, CFO wiki)              |
| `tech`      | `teams/cto/`                                                      |
| `marketing` | `teams/cmo/`                                                      |
| `executive` | `teams/ceo/`                                                      |
| `ai`        | `teams/ai/` synthesis findings                                    |

Authenticated users hold grants, not internal content-tier labels:

| Grant       | Visibility                                                        |
|-------------|-------------------------------------------------------------------|
| `general`   | General content only                                              |
| `executive` | General plus every non-general internal content tier              |

Bootstrap grants live in `config/access.json`; the runtime source of truth is
the Firestore `users` collection (doc id = email, field
`levels: ["general", "executive"]`). Old Firestore docs containing legacy
restricted levels such as `finance`, `ai`, `tech`, or `marketing` are
collapsed to `executive` at request time. The in-memory cache TTL is 60s, so
Firestore edits propagate within a minute.

The admin dashboard fetches grant metadata from the server instead of
hard-coding role pills. It intentionally shows only `Executive` as the private
grant. When Firebase is initialized, startup also syncs this registry into
Firestore:

- `accessRoles/{level}` — one active/inactive metadata document per grant
- `metadata/accessRoles` — the ordered grant list used as Firebase-side reference data
- `migrations/2026-06-19-access-role-registry` — migration marker showing the sync ran

`/api/index`, `/api/page/:id`, `/api/search`, and `/api/ask` all filter by the
server-expanded content levels. QMD is indexed as `ekb-general` plus one
collection per active team directory (`ekb-cfo`, `ekb-ceo`, `ekb-ai`, etc.).
The server maps each team collection through `config/access.json` and passes
`-c <collections>` so unauthorized content never enters search results or
Claude's answer context.

## Deployment (fly.dev)

**Only the designated deploy host deploys.** Other machines may ingest and push content, but `cron/deploy.sh` is host-guarded by `EKB_DEPLOY_HOST=1` or `~/.ekb-deploy-host`. The live site updates either when Dave runs:

```bash
./scripts/deploy.sh
```

or when the deploy host's scheduled `cron/deploy.sh` sees `cron/.deploy-requested`, a marker written by compile, synth, fresh, or research jobs after they produce committed output.

The script runs preflight checks (flyctl auth, working tree clean, every Git-backed team repo in sync with its remote, all configured private team repos present), shows the commit SHAs and markdown counts being shipped, prompts for confirmation in interactive mode, deploys, smoke-checks the live build metadata, then tails 30s of logs unless `--skip-logs` is set.

**Build strategy is auto-detected:**

- **Local Docker daemon available → local build with semantic embeddings.** The deploy host builds the image from its filesystem, runs `qmd embed` to generate sqlite-vec embeddings, then pushes the finished image to fly.io.
- **No local Docker or `--remote` → remote build.** fly.io's remote builder builds the image from the uploaded directory. `--no-embed` can skip embeddings explicitly; otherwise the Dockerfile attempts `qmd embed` and the app still has BM25/grep fallback if embedding fails.

Flags: `--remote` (force remote build), `--no-embed` (skip embed even with Docker), `--yes` (skip confirm), `--skip-logs`.

Why centralized: the image is built from the deploy host's local filesystem, including nested private team repos and per-machine compile state. The host guard prevents another laptop from shipping a partial image.

**Under the hood:** the Dockerfile `COPY`s `wiki/`, `shared/`, `config/`, every active `teams/<team>/` directory, and the live-visible state files (`state/compile-ledger.json`, `state/pending/**`) from the build host. `.dockerignore` excludes nested `.git`, staging, and operational files so only content-bearing markdown and escalation review state ship. The RBAC layer in `server.js` then gates who can see what at runtime.

> **If someone else runs `./scripts/deploy.sh` from a machine without the configured private repos cloned**, the script aborts at the preflight check instead of shipping a degraded site.
