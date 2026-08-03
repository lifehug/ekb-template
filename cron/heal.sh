#!/bin/bash
# Etherfuse KB — Heal Cron
#
# Repairs pending judge escalations through scripts/heal.py, then commits any
# accepted changes. The Python script is dry-run by default; this wrapper is the
# unattended loop and therefore runs with --apply --promote-accepted.
#
# Suggested schedule, after compile/synth have finished:
#   45 3 * * *  /path/to/etherfuse-knowledge/cron/heal.sh escalation
#
# Env overrides:
#   EKB_HEAL_STRATEGY    safe|citations|frontmatter|missing|llm|all (default: safe)
#   EKB_HEAL_BUDGET_USD  model budget per run (default: 2)
#   EKB_HEAL_LIMIT       max pending pages per run (default: 20)
#   EKB_HEAL_NOTIFY      telegram|summary|none (default: telegram)
#   EKB_HEAL_SUMMARY_ONLY 0|1 (default: 1)

set -e

KB_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$KB_DIR"   # model_router resolves .env relative to cwd
LOG_FILE="$KB_DIR/cron/heal.log"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}

TARGET="${1:-escalation}"
STRATEGY="${EKB_HEAL_STRATEGY:-safe}"
BUDGET="${EKB_HEAL_BUDGET_USD:-2}"
LIMIT="${EKB_HEAL_LIMIT:-20}"
NOTIFY="${EKB_HEAL_NOTIFY:-telegram}"
SUMMARY_ONLY="${EKB_HEAL_SUMMARY_ONLY:-1}"
HEAL_EXTRA_ARGS=()
if [ "$NOTIFY" != "none" ] && [ -n "$NOTIFY" ]; then
    HEAL_EXTRA_ARGS+=(--notify "$NOTIFY")
fi
if [ "$SUMMARY_ONLY" = "1" ]; then
    HEAL_EXTRA_ARGS+=(--summary-only)
fi

# Shares the compile/synth lock because heal reads and may promote pending pages.
LOCK_DIR="$KB_DIR/cron/.compile.lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    log "Another compile/synth/heal run holds the lock ($LOCK_DIR) — exiting."
    exit 0
fi
trap 'rmdir "$LOCK_DIR"' EXIT

log "=== Heal starting — target=$TARGET strategy=$STRATEGY limit=$LIMIT ==="

log "Pulling all repos..."
python3 "$KB_DIR/kb" pull 2>&1 | tee -a "$LOG_FILE"

log "Running heal.py..."
python3 "$KB_DIR/scripts/heal.py" "$TARGET" \
    --strategy "$STRATEGY" \
    --budget-usd "$BUDGET" \
    --limit "$LIMIT" \
    --apply \
    --promote-accepted \
    "${HEAL_EXTRA_ARGS[@]}" 2>&1 | tee -a "$LOG_FILE"

log "Committing + pushing..."
python3 "$KB_DIR/kb" commit 2>&1 | tee -a "$LOG_FILE"

bash "$KB_DIR/cron/request_deploy.sh" "heal-$TARGET" 2>&1 | tee -a "$LOG_FILE" || true

log "=== Heal complete ==="
