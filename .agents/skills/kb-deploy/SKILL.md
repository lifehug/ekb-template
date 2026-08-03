---
name: kb-deploy
description: Deploy phase of the EKB pipeline — ships the ekb-explorer image to fly.dev from the designated deploy host. Interactive counterpart of cron/deploy.sh (marker-driven unattended path). Verifies deploy repos are clean and synced, confirms with operator, shells out to scripts/deploy.sh, and smoke-checks production. Triggers on "deploy", "ship to fly", "push to production", "kb deploy".
---

# kb-deploy

Interactive wrapper around `scripts/deploy.sh`. Use when the operator wants to deploy the current state of the EKB Explorer to fly.dev with a human-in-the-loop confirmation step.

## Who runs this

**Designated deploy host only.** The image content depends on the host's local checkout: active `teams/<team>/` directories, nested private repos, and the compile-state files used for pending escalations are `COPY`-ed from disk. If this machine does not have `EKB_DEPLOY_HOST=1` or `~/.ekb-deploy-host`, warn the operator and stop.

## Workflow

### 1. Pre-flight

Before calling `scripts/deploy.sh`, verify:

- Operator is on the designated deploy host with every team listed in `config/access.json` `_private_teams` cloned as a nested repo. Absent → stop; the Dockerfile copies all active teams.
- Main + every Git-backed team repo are clean and in sync with their remotes. Use `./kb push` first if there are unpushed commits (the script also checks this, but doing it here lets us surface the issue before running the deploy).
- `flyctl` is installed and authenticated. The script checks this too, but it's cheaper to catch early.

### 2. Show the deploy plan

Show the operator:

- The main repo SHA and each Git-backed team repo SHA that will be deployed.
- Output of `git log -1 --format='%s'` for each — so the operator sees what is shipping.
- Markdown counts for `wiki/`, `shared/`, all teams, and `state/pending`.
- Whether a local Docker daemon is available (→ local build with semantic embeddings) or the script will use Fly's remote builder.

### 3. Shell out to the script

Run `./scripts/deploy.sh` **without** `--yes` — interactive mode. The script handles its own confirmation prompts.

```bash
./scripts/deploy.sh
```

Pass `--remote` if the operator asked for a remote build, `--no-embed` to skip semantic embeddings. Never pass `--yes` from this skill; that's for `cron/deploy.sh` only.

### 4. Post-deploy

The script smoke-checks production automatically. If you need an independent check:

```bash
curl -sS https://your-ekb-app.fly.dev/api/version
```

Expect JSON with `build.main.sha` equal to the SHA just deployed. If not, check `flyctl logs -a etherfuse-knowledge-base`.

## What this skill does NOT do

- Build a new feature into the explorer — that's app code, commit through the normal flow first.
- Skip safety checks. Don't pass `--yes` just because the operator is impatient.
- Deploy from a host that doesn't have all private repos — the image would be missing required finance/executive/AI content or fail to build.

## Cron equivalent

`cron/deploy.sh` is the unattended version. It is guarded by `EKB_DEPLOY_HOST=1` or `~/.ekb-deploy-host` and no-ops unless `cron/.deploy-requested` exists. Compile, synth, fresh, and research jobs write that marker through `cron/request_deploy.sh`; deploy clears it only after `scripts/deploy.sh --yes --skip-logs` succeeds.

## Reference

- `scripts/deploy.sh` — canonical implementation. Flags: `--yes`, `--remote`, `--no-embed`, `--skip-logs`.
- `Dockerfile` — what gets baked into the image (`wiki/`, `shared/`, `config/`, active `teams/<team>/`, `state/compile-ledger.json`, `state/pending/**`).
- `ekb-explorer/README.md` — explorer app details.
- `CLAUDE.md` — deploy section explains the host guard and marker flow.
