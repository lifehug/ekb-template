#!/bin/bash
# Etherfuse KB — Fresh Cron (volatile-data research engine)
# Runs on the research/compile machine before compile delta so updated market
# facts propagate to wiki pages the same night.

set -e

KB_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$KB_DIR"
LOG_FILE="$KB_DIR/cron/fresh.log"

# Ensure bun/qmd is on PATH (launchd strips most of the user PATH)
export PATH="$HOME/.bun/bin:$HOME/bin:/usr/local/bin:/opt/homebrew/bin:$PATH"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}

# Shares the compile lockfile — fresh writes source files that compile reads.
LOCK_DIR="$KB_DIR/cron/.compile.lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    log "Another compile/synth/research/fresh run holds the lock ($LOCK_DIR) — exiting."
    exit 0
fi
trap 'rmdir "$LOCK_DIR"' EXIT

if [ -f "$KB_DIR/.env" ]; then
    set -a
    source "$KB_DIR/.env"
    set +a
fi

log "=== Fresh cron starting ==="
FRESH_CHANGED=0

log "Running fresh research engine..."
python3 "$KB_DIR/scripts/fresh.py" --auto 2>&1 | tee -a "$LOG_FILE"

if git status --porcelain -- shared/volatile.md shared/volatile-refresh.log shared/research | grep -q .; then
    log "Committing fresh outputs..."
    git add shared/volatile.md shared/volatile-refresh.log shared/research
    git commit -m "kb fresh — volatile data update $(date '+%Y-%m-%d %H:%M')" 2>&1 | tee -a "$LOG_FILE"
    git push 2>&1 | tee -a "$LOG_FILE"
    FRESH_CHANGED=1
else
    log "No fresh changes to commit"
fi

if command -v qmd >/dev/null 2>&1; then
    log "Reindexing QMD..."
    python3 - <<'PY' 2>&1 | tee -a "$LOG_FILE" || log "QMD reindex failed (non-fatal)"
import subprocess
import sys

for cmd in (["qmd", "update"], ["qmd", "embed"]):
    try:
        result = subprocess.run(cmd, timeout=120)
    except subprocess.TimeoutExpired:
        print(f"{' '.join(cmd)} timed out after 120s", file=sys.stderr)
        sys.exit(1)
    if result.returncode != 0:
        sys.exit(result.returncode)
PY
else
    log "QMD not installed — skipping reindex"
fi

log "=== Fresh cron complete ==="

if [ "$FRESH_CHANGED" = "1" ]; then
    bash "$KB_DIR/cron/request_deploy.sh" "fresh" 2>&1 | tee -a "$LOG_FILE" || true
fi
