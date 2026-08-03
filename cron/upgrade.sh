#!/bin/bash
# Etherfuse KB — upgrade cron (trust-upgrade research engine)
# Walks low-trust, high-importance wiki pages, hunts corroborating sources, and
# deposits them to shared/research/ so the next compile can raise their trust.
# Run on the research/compile machine BEFORE the compile delta so deposited
# corroboration propagates the same night.

set -e

KB_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$KB_DIR"
LOG_FILE="$KB_DIR/cron/upgrade.log"

# launchd strips most of the user PATH; ensure bun/qmd + model router deps resolve.
export PATH="$HOME/.bun/bin:$HOME/bin:/usr/local/bin:/opt/homebrew/bin:$PATH"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}

# Shares the compile lockfile — upgrade writes source files that compile reads.
LOCK_DIR="$KB_DIR/cron/.compile.lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    log "Another compile/synth/research/fresh/upgrade run holds the lock ($LOCK_DIR) — exiting."
    exit 0
fi
trap 'rmdir "$LOCK_DIR"' EXIT

if [ -f "$KB_DIR/.env" ]; then
    set -a
    source "$KB_DIR/.env"
    set +a
fi

LIMIT="${EKB_UPGRADE_LIMIT:-3}"

log "=== upgrade cron starting (limit=$LIMIT) ==="
python3 "$KB_DIR/scripts/upgrade.py" --auto --limit "$LIMIT" 2>&1 | tee -a "$LOG_FILE"

if git status --porcelain -- shared/research | grep -q .; then
    log "Committing upgrade deposits..."
    git add shared/research
    git commit -m "kb upgrade — trust corroboration $(date '+%Y-%m-%d %H:%M')" 2>&1 | tee -a "$LOG_FILE"
    git push 2>&1 | tee -a "$LOG_FILE"
    if command -v qmd >/dev/null 2>&1; then
        log "Reindexing QMD..."
        (qmd update && qmd embed) 2>&1 | tee -a "$LOG_FILE" || log "QMD reindex failed (non-fatal)"
    fi
    bash "$KB_DIR/cron/request_deploy.sh" "upgrade" 2>&1 | tee -a "$LOG_FILE" || true
else
    log "No upgrade deposits to commit"
fi

log "=== upgrade cron complete ==="
