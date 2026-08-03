#!/bin/bash
# Etherfuse KB — Heal All Cron
#
# Runs a full lint/escalation/warning heal loop after the large weekly
# ingest/compile delta. The Python orchestrator is dry-run by default; this
# wrapper is the unattended cron path and therefore runs with --apply.
#
# Suggested schedule, after Sunday ingest and compile finish:
#   30 2 * * 1  /path/to/etherfuse-knowledge/cron/heal_all.sh
#
# Env overrides:
#   EKB_HEAL_ALL_MAX_ROUNDS             default: 2
#   EKB_HEAL_ALL_PHASE_BUDGET_USD       default: 2
#   EKB_HEAL_ALL_LIMIT                  default: 20
#   EKB_HEAL_ALL_NOTIFY                 telegram|summary|none (default: telegram)
#   EKB_HEAL_ALL_LINT_TARGET            raw|wiki|both (default: both)
#   EKB_HEAL_ALL_LINT_TYPE              placement|classify|both (default: placement)
#   EKB_HEAL_ALL_LINT_FULL              0|1 (default: 1)
#   EKB_HEAL_ALL_NO_LLM                 0|1 (default: 0)
#   EKB_HEAL_ALL_ALLOW_REVIEW_NOTES     0|1 (default: 0)
#   EKB_HEAL_ALL_PRESERVE_FULL_CONTEXT  0|1 (default: 0)
#   EKB_HEAL_ALL_RESTORE_DELETED_SOURCES 0|1 (default: 0)
#   EKB_HEAL_ALL_STRICT                 0|1 (default: 0)

set -e
set -o pipefail

KB_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$KB_DIR"
LOG_FILE="$KB_DIR/cron/heal_all.log"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}

PYTHON_BIN="$KB_DIR/.venv/bin/python3"
if [ ! -x "$PYTHON_BIN" ]; then
    PYTHON_BIN="python3"
fi

MAX_ROUNDS="${EKB_HEAL_ALL_MAX_ROUNDS:-2}"
BUDGET="${EKB_HEAL_ALL_PHASE_BUDGET_USD:-2}"
LIMIT="${EKB_HEAL_ALL_LIMIT:-20}"
NOTIFY="${EKB_HEAL_ALL_NOTIFY:-telegram}"
LINT_TARGET="${EKB_HEAL_ALL_LINT_TARGET:-both}"
LINT_TYPE="${EKB_HEAL_ALL_LINT_TYPE:-placement}"
LINT_FULL="${EKB_HEAL_ALL_LINT_FULL:-1}"
NO_LLM="${EKB_HEAL_ALL_NO_LLM:-0}"
ALLOW_REVIEW_NOTES="${EKB_HEAL_ALL_ALLOW_REVIEW_NOTES:-0}"
PRESERVE_FULL_CONTEXT="${EKB_HEAL_ALL_PRESERVE_FULL_CONTEXT:-0}"
RESTORE_DELETED_SOURCES="${EKB_HEAL_ALL_RESTORE_DELETED_SOURCES:-0}"
STRICT="${EKB_HEAL_ALL_STRICT:-0}"

ARGS=(
    --apply
    --max-rounds "$MAX_ROUNDS"
    --phase-budget-usd "$BUDGET"
    --limit "$LIMIT"
    --notify "$NOTIFY"
    --lint-target "$LINT_TARGET"
    --lint-type "$LINT_TYPE"
)

if [ "$LINT_FULL" = "0" ]; then
    ARGS+=(--no-full-lint)
fi
if [ "$NO_LLM" = "1" ]; then
    ARGS+=(--no-llm)
fi
if [ "$ALLOW_REVIEW_NOTES" = "1" ]; then
    ARGS+=(--allow-review-notes)
fi
if [ "$PRESERVE_FULL_CONTEXT" = "1" ]; then
    ARGS+=(--preserve-full-context)
fi
if [ "$RESTORE_DELETED_SOURCES" = "1" ]; then
    ARGS+=(--restore-deleted-sources)
fi
if [ "$STRICT" = "1" ]; then
    ARGS+=(--strict)
fi

# Shares the compile/synth lock because heal reads and may promote pending pages.
LOCK_DIR="$KB_DIR/cron/.compile.lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    log "Another compile/synth/heal run holds the lock ($LOCK_DIR) — exiting."
    exit 0
fi
trap 'rmdir "$LOCK_DIR"' EXIT

log "=== Heal all starting — rounds=$MAX_ROUNDS limit=$LIMIT lint=$LINT_TARGET/$LINT_TYPE ==="

log "Pulling all repos..."
python3 "$KB_DIR/kb" pull 2>&1 | tee -a "$LOG_FILE"

log "Running heal_all.py..."
"$PYTHON_BIN" "$KB_DIR/scripts/heal_all.py" "${ARGS[@]}" 2>&1 | tee -a "$LOG_FILE"

log "Committing + pushing (heal output)..."
python3 "$KB_DIR/kb" commit 2>&1 | tee -a "$LOG_FILE"

# Phase: Distill feedback into compile memory
# Runs after heal so it can read the resolved warnings from this cycle.
log "Running distill_feedback.py..."
"$PYTHON_BIN" "$KB_DIR/scripts/distill_feedback.py" \
    --apply 2>&1 | tee -a "$LOG_FILE" || true

# Phase: Routing learner (generates proposals for review)
log "Running routing_learner.py..."
"$PYTHON_BIN" "$KB_DIR/scripts/routing_learner.py" \
    --apply 2>&1 | tee -a "$LOG_FILE" || true

# Commit any memory/routing changes from distill + learner
log "Committing + pushing (distill + routing)..."
python3 "$KB_DIR/kb" commit 2>&1 | tee -a "$LOG_FILE"

bash "$KB_DIR/cron/request_deploy.sh" "heal-all" 2>&1 | tee -a "$LOG_FILE" || true

log "=== Heal all complete ==="
