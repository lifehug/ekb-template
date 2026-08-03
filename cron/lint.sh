#!/bin/bash
# Etherfuse KB — Lint Cron
# Standalone advisory lint pass — run after ingest and before compile.
# Findings write wiki/placement-lint.md and notify Dave, but never block
# later cron stages. Treat the report as a morning review queue.
#
# Default schedule (Dave's machine):
#   Daily:   placement lint on raw sources, last 24h window → Telegram
#   Weekly:  full placement + classify on raw+wiki → Telegram
#
# Suggested crontab:
#   # Daily placement lint after 1:00 AM ingest and before 2:30 AM compile
#   0 2 * * 1-6 LINT_TARGET=raw LINT_TYPE=placement /path/to/etherfuse-knowledge/cron/lint.sh
#   # Weekly deep lint after ingest and before compile
#   0 2 * * 0   LINT_TARGET=both LINT_TYPE=both LINT_FULL=1 /path/to/etherfuse-knowledge/cron/lint.sh
#
# Env overrides:
#   LINT_TARGET   raw|wiki|both       (default: raw)
#   LINT_TYPE     placement|classify|both  (default: placement)
#   LINT_FULL     1                   (default: off — 24h window)
#   LINT_NOTIFY   telegram|summary    (default: summary)
#   LINT_HEAL     0|1                 (default: 1 — placement routing feedback)
#   LINT_HEAL_APPLY 0|1               (default: 0 — analyze/recommend only)

set -e

KB_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOG_FILE="$KB_DIR/cron/lint.log"

# Use the venv Python (has all dependencies)
PYTHON="$KB_DIR/.venv/bin/python3"
if [ ! -x "$PYTHON" ]; then
    PYTHON=python3
fi

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}

TARGET="${LINT_TARGET:-raw}"
TYPE="${LINT_TYPE:-placement}"
# Default: summary (stdout only). Per-flag Telegram messages are replaced by the
# consolidated warnings digest sent at the end of cron/compile.sh.
NOTIFY="${LINT_NOTIFY:-summary}"

LINT_ARGS="--target $TARGET --type $TYPE --notify $NOTIFY"
if [ "${LINT_FULL:-0}" = "1" ]; then
    LINT_ARGS="$LINT_ARGS --full"
fi

log "=== Lint starting — target=$TARGET type=$TYPE full=${LINT_FULL:-0} ==="

$PYTHON "$KB_DIR/scripts/lint.py" $LINT_ARGS 2>&1 | tee -a "$LOG_FILE" || true

# Heal runs separately via ekb.heal cron at 4 AM — not called from lint.

log "=== Lint complete ==="
