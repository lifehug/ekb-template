#!/bin/bash
# Etherfuse KB — Universal Ingest Cron
# Runs at 1:00 AM Mon–Sat on each teammate's machine.
#
# Reads KB_TEAM and PERSON_ID from .env (written during `kb onboard`).
# Reads sources.yaml (also written during `kb onboard`) for which sources
# to pull and each source's lookback window / filters.
#
# What this does:
#   1. Pull latest from GitHub (main repo + private repo if present)
#   2. Run python3 -m lib.ingest --cron
#      (loads sources.yaml, runs each enabled fetcher, applies redaction,
#       classifies each artifact, writes the best destination, and only
#       uses the team inbox when routing fails or classification is disabled)
#   3. Commit + push all repos
#
# What this does NOT do:
#   - Wiki compile (Dave's machine handles at 2:30 AM via cron/compile.sh)
#   - Deploy (manual — Dave only, via /kb-deploy or cron/deploy.sh on the
#     designated deploy host)
#   - QMD reindex (compile step handles that)
#   - Volatile data refresh (Dave's machine handles that via /kb-fresh)
#
# Setup: `kb onboard` writes KB_TEAM, PERSON_ID to .env + sources.yaml, then:
#   crontab -e
#   0 1 * * 1-6 /path/to/etherfuse-knowledge/cron/ingest.sh

set -e

KB_DIR="$(cd "$(dirname "$0")/.." && pwd)"
NOTIFY="${EKB_NOTIFY:-print}"  # print|telegram; override via env or --notify flag
for arg in "$@"; do
    case $arg in
        --notify=*) NOTIFY="${arg#--notify=}" ;;
        --notify) shift; NOTIFY="$1" ;;
    esac
done
LOG_FILE="$KB_DIR/cron/ingest.log"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}

# Load .env (must contain KB_TEAM and PERSON_ID)
if [ -f "$KB_DIR/.env" ]; then
    set -a
    source "$KB_DIR/.env"
    set +a
fi

if [ -z "$KB_TEAM" ]; then
    log "ERROR: KB_TEAM not set in .env. Run 'kb onboard' first."
    exit 1
fi

if [ -z "$PERSON_ID" ]; then
    log "ERROR: PERSON_ID not set in .env. Run 'kb onboard' first."
    exit 1
fi

TEAM_DIR="$KB_DIR/teams/$KB_TEAM"

log "=== Ingest starting — team=$KB_TEAM person=$PERSON_ID ==="

# 1. Pull latest (main repo)
log "Pulling main repo..."
git -C "$KB_DIR" stash 2>&1 | tee -a "$LOG_FILE" || true
git -C "$KB_DIR" pull --rebase 2>&1 | tee -a "$LOG_FILE"
git -C "$KB_DIR" stash pop 2>&1 | tee -a "$LOG_FILE" || true

# Pull private repo if this team has one (teams/cfo/, teams/ceo/, etc.)
if [ -d "$TEAM_DIR/.git" ]; then
    log "Pulling $KB_TEAM private repo..."
    git -C "$TEAM_DIR" stash 2>&1 | tee -a "$LOG_FILE" || true
    git -C "$TEAM_DIR" pull --rebase 2>&1 | tee -a "$LOG_FILE"
    git -C "$TEAM_DIR" stash pop 2>&1 | tee -a "$LOG_FILE" || true
fi

# 2. Run unified ingest (reads sources.yaml, writes best-effort routes)
log "Running lib.ingest --cron..."
(cd "$KB_DIR" && python3 -m lib.ingest --cron 2>&1) | tee -a "$LOG_FILE"

# 3. Commit + push main repo if changed
if [ -n "$(git -C "$KB_DIR" status --porcelain)" ]; then
    log "Committing main repo..."
    git -C "$KB_DIR" add -A
    git -C "$KB_DIR" commit -m "ingest($PERSON_ID): $(date '+%Y-%m-%d')" 2>&1 | tee -a "$LOG_FILE"
    git -C "$KB_DIR" pull --rebase 2>&1 | tee -a "$LOG_FILE" || true
    git -C "$KB_DIR" push 2>&1 | tee -a "$LOG_FILE"
else
    log "No changes in main repo."
fi

# 4. Commit + push private repo if changed
if [ -d "$TEAM_DIR/.git" ]; then
    if [ -n "$(git -C "$TEAM_DIR" status --porcelain)" ]; then
        log "Committing $KB_TEAM private repo..."
        git -C "$TEAM_DIR" add -A
        git -C "$TEAM_DIR" commit -m "ingest($PERSON_ID): $(date '+%Y-%m-%d')" 2>&1 | tee -a "$LOG_FILE"
        git -C "$TEAM_DIR" pull --rebase 2>&1 | tee -a "$LOG_FILE" || true
        git -C "$TEAM_DIR" push 2>&1 | tee -a "$LOG_FILE"
    else
        log "No changes in $KB_TEAM private repo."
    fi
fi

log "=== Ingest complete — team=$KB_TEAM ==="

# Notify
if [ "$NOTIFY" = "telegram" ]; then
    python3 "$KB_DIR/scripts/ingest_notify.py" --telegram 2>&1 | tee -a "$LOG_FILE" || true
else
    python3 "$KB_DIR/scripts/ingest_notify.py" 2>&1
fi
