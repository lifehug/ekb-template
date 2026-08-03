#!/bin/bash
# Mark the live EKB site stale so the designated deploy host's deploy cron
# ships the latest committed content on its next run.

set -e
set -u

KB_DIR="$(cd "$(dirname "$0")/.." && pwd)"
MARKER="$KB_DIR/cron/.deploy-requested"
REASON="${1:-unspecified}"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1"
}

if [ "${EKB_DEPLOY_HOST:-0}" != "1" ] && [ ! -f "$HOME/.ekb-deploy-host" ]; then
    log "Deploy not requested: this is not the designated deploy host."
    exit 0
fi

{
    echo "requested_at=$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
    echo "reason=$REASON"
    echo "host=$(hostname)"
} > "$MARKER"

log "Deploy requested ($REASON)."
