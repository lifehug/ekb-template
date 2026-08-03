#!/bin/bash
# Etherfuse KB — Research Cron (research/compile machine)
# Processes BOTH research queues: the committed team queue
# (shared/research/queue.yaml — anyone adds + pushes) and the per-machine
# queue (research-queue.yaml, gitignored). For each question it runs a live
# web pass (model_router "search" role), stores raw context + a synthesized
# brief, and commits results.
#
# Schedule BEFORE the nightly compile delta so fresh briefs are compiled the
# same night:
#   45 1 * * * /path/to/etherfuse-knowledge/cron/research.sh
#
# To queue research from any machine: add an item to shared/research/queue.yaml
# and push. For interactive research with full MCP access (Drive, Fireflies,
# PDFs), use /kb-research in Claude Code instead.

set -e

KB_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$KB_DIR"   # model_router resolves .env relative to cwd — cron starts in $HOME

# Ensure bun/qmd is on PATH (launchd strips most of the user PATH)
export PATH="$HOME/.bun/bin:$HOME/bin:/usr/local/bin:/opt/homebrew/bin:$PATH"

# Use the venv Python (has openai, anthropic, etc. — system python3 lacks these)
PYTHON="$KB_DIR/.venv/bin/python3"
if [ ! -x "$PYTHON" ]; then
    PYTHON=python3  # fallback
fi
LOG_FILE="$KB_DIR/cron/research.log"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}

# Shares the compile lockfile — research writes raw sources + briefs that
# compile reads, so runs must never overlap on the same host.
LOCK_DIR="$KB_DIR/cron/.compile.lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    log "Another compile/synth/research run holds the lock ($LOCK_DIR) — exiting."
    exit 0
fi
trap 'rmdir "$LOCK_DIR"' EXIT

# Load .env
if [ -f "$KB_DIR/.env" ]; then
    set -a
    source "$KB_DIR/.env"
    set +a
fi

log "=== Research cron starting ==="

# 1. Pull all repos — the team queue arrives via other people's pushes
log "Pulling all repos..."
$PYTHON "$KB_DIR/kb" pull 2>&1 | tee -a "$LOG_FILE"

# 2. Count pending items across both queues
QUEUE_COUNT=$($PYTHON - << 'EOF' 2>/dev/null || echo "0"
import yaml
from pathlib import Path
total = 0
for f in ("shared/research/queue.yaml", "research-queue.yaml"):
    p = Path(f)
    if p.exists():
        data = yaml.safe_load(p.read_text()) or {}
        total += len(data.get("queue") or [])
print(total)
EOF
)

if [ "$QUEUE_COUNT" = "0" ]; then
    log "Both queues empty — nothing to process"
    exit 0
fi

log "Processing $QUEUE_COUNT queued research items..."

# 3. Run research pipeline (handles both queues)
# --max-items 1: process one item per nightly run (deep research, no rush)
$PYTHON "$KB_DIR/scripts/research.py" --queue --max-items 1 2>&1 | tee -a "$LOG_FILE"

# 4. Commit + push — kb commit covers nested private repos too (tiered briefs)
log "Committing research outputs..."
$PYTHON "$KB_DIR/kb" commit 2>&1 | tee -a "$LOG_FILE"

# 5. Reindex QMD so new raw context files are searchable
log "Reindexing QMD..."
(qmd update && qmd embed) 2>&1 | tee -a "$LOG_FILE" || log "QMD reindex failed (non-fatal)"

log "=== Research cron complete ==="

# 6. Notify via Telegram + Slack
log "Notifying..."
$PYTHON "$KB_DIR/scripts/research_notify.py" --telegram 2>&1 | tee -a "$LOG_FILE" || true

bash "$KB_DIR/cron/request_deploy.sh" "research" 2>&1 | tee -a "$LOG_FILE" || true
