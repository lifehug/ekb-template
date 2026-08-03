---
name: kb-deploy
description: Deploy phase of the EKB pipeline — ships the ekb-explorer image to fly.dev. Interactive counterpart of cron/deploy.sh (unattended path). Verifies both git repos are clean and synced, confirms with operator, shells out to scripts/deploy.sh, tails logs post-deploy. Dave-only; multiple machines deploying simultaneously would race because teams/cfo/ is COPY-ed from local disk. Triggers on "deploy", "ship to fly", "push to production", "kb deploy".
---

# kb-deploy

Interactive wrapper around `scripts/deploy.sh`. Use when the operator (Dave) wants to deploy the current state of the EKB Explorer to fly.dev with a human-in-the-loop confirmation step.

## Who runs this

**Dave only.** The cron path (`cron/deploy.sh`) is intentionally not scheduled by default — see `CLAUDE.md` for the reason: multiple machines deploying simultaneously would race, and the image content depends on which host runs the build (`teams/cfo/` and `teams/ceo/` are `COPY`-ed from local disk). If someone else invokes this skill, warn them and stop.

## Workflow

### 1. Pre-flight

Before calling `scripts/deploy.sh`, verify:

- Operator is on a machine that has both private repos cloned (`teams/cfo/.git` and `teams/ceo/.git`). Absent → stop; deploys from a host without them would ship a degraded image.
- All three repos are clean and in sync with their remotes. Use `./kb push` first if there are unpushed commits (the script also checks this, but doing it here lets us surface the issue before running the deploy).
- `flyctl` is installed and authenticated. The script checks this too, but it's cheaper to catch early.

### 2. Show the deploy plan

Show the operator:

- The three commit SHAs that will be deployed: `git -C . rev-parse --short HEAD`, `git -C teams/cfo rev-parse --short HEAD`, `git -C teams/ceo rev-parse --short HEAD`.
- Output of `git log -1 --format='%s'` for each — so the operator sees *what* is shipping.
- Whether Docker Desktop is running (→ local build with semantic embeddings) or not (→ remote build, keyword search only).

### 3. Shell out to the script

Run `./scripts/deploy.sh` **without** `--yes` — interactive mode. The script handles its own confirmation prompts.

```bash
./scripts/deploy.sh
```

Pass `--remote` if the operator asked for a remote build, `--no-embed` to skip semantic embeddings. Never pass `--yes` from this skill; that's for `cron/deploy.sh` only.

### 4. Post-deploy

The script tails logs for ~30s by default. If it reported success, confirm the app responds:

```bash
curl -sS -o /dev/null -w "%{http_code}\n" https://your-ekb-app.fly.dev/
```

Expect `200`. If not, check `flyctl logs -a etherfuse-knowledge`.

## What this skill does NOT do

- Build a new feature into the explorer — that's app code, commit through the normal flow first.
- Skip safety checks. Don't pass `--yes` just because the operator is impatient.
- Deploy from a host that doesn't have both private repos — the image would be missing finance/executive content.

## Cron equivalent

`cron/deploy.sh` is the unattended version. It runs `./scripts/deploy.sh --yes --skip-logs` and is guarded by an `EKB_DEPLOY_HOST=1` env check (or a marker file) so only the designated host ever runs it. Not scheduled by default.

## Reference

- `scripts/deploy.sh` — canonical implementation. Flags: `--yes`, `--remote`, `--no-embed`, `--skip-logs`.
- `Dockerfile` — what gets baked into the image (wiki/, shared/, config/, teams/cfo/, teams/ceo/).
- `ekb-explorer/README.md` — explorer app details.
- `CLAUDE.md` — deploy section explains why this is manual.
