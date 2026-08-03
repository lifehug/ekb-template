#!/bin/bash
# Etherfuse KB — Synthesize Cron (its own pipeline stage, downstream of compile)
#
# Runs budgeted neighborhood probes (scripts/synthesize.py): Opus extended
# thinking over one entity's neighborhood at a time, writing only genuinely
# new connections to teams/ai/synthesis/ (ai tier — CEO+CFO only).
#
# Budget: $4/run default (pass --budget-usd to change). Pausing this cron
# never affects wiki freshness — synthesis only reads what compile wrote.
#
# Setup (after the nightly delta + walk):
#   30 3 * * *  /path/to/etherfuse-knowledge/cron/synth.sh

set -e

KB_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$KB_DIR"   # model_router resolves .env relative to cwd — cron starts in $HOME
LOG_FILE="$KB_DIR/cron/synth.log"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}

# Shares the compile lock — synthesis reads what compile writes.
LOCK_DIR="$KB_DIR/cron/.compile.lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    log "Another compile/synth run holds the lock ($LOCK_DIR) — exiting."
    exit 0
fi
trap 'rmdir "$LOCK_DIR"' EXIT

log "=== Synthesize starting ==="

# 1. Pull all repos (needs latest compiled wiki + private tiers)
log "Pulling all repos..."
python3 "$KB_DIR/kb" pull 2>&1 | tee -a "$LOG_FILE"

# 2. Neighborhood probes
log "Running synthesize.py $*..."
python3 "$KB_DIR/scripts/synthesize.py" "$@" 2>&1 | tee -a "$LOG_FILE"

# 3. Commit + push (synthesis output lands in the private teams/ai repo)
log "Committing + pushing..."
python3 "$KB_DIR/kb" commit 2>&1 | tee -a "$LOG_FILE"

log "=== Synthesize complete ==="

# Synthesis page notification — send new pages to Telegram
python3 "$KB_DIR/scripts/synth_notify.py" --telegram 2>&1 | tee -a "$LOG_FILE" || true

bash "$KB_DIR/cron/request_deploy.sh" "synth" 2>&1 | tee -a "$LOG_FILE" || true
