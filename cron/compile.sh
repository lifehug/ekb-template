#!/bin/bash
# Etherfuse KB — Compile Cron
# Runs on the dedicated compile machine, after teammate ingest and the advisory
# lint/report cron have finished. Compile does not read or block on lint.
#
# Pipeline stages:
#   1. Pull all repos (main + cfo + ceo + ai).
#   2. Wiki compile (scripts/wiki_compile.py <mode>).
#   3. Rebuild routing table (scripts/build_routing_table.py).
#   4. Commit + push across all repos (kb commit).
#
# Modes (see docs/compile-architecture.md). Pass as $1 or via EKB_COMPILE_MODE:
#   delta   (default) new/changed sources of EVERY tier (general + cfo + ceo),
#           capped at --delta-cap docs (150 oldest-first)
#   walk    budgeted maintenance tick over existing pages (general + private
#           wikis) — capped at --walk-cap pages (40)
#   full    rare unfiltered rebuild + archive sweeps + theses
# Every mode has a hard $10 dollar stop (--budget-usd / EKB_COMPILE_BUDGET_USD to
# change), e.g. `compile.sh walk --budget-usd 2`. Work-item caps are the primary
# bound; the dollar budget is the circuit breaker.
# Synthesis is a SEPARATE stage — cron/synth.sh, scheduled after this.
#
# Auto-iteration (delta only):
#   When --delta-cap exceeds EKB_DELTA_ITERATE_THRESHOLD (default 400), compile
#   automatically loops in capped iterations of that threshold size. Each iteration
#   completes fully (extract → write → ledger update → commit) before the next
#   starts, guaranteeing ledger progress even if the total cap is very large.
#   Override threshold: EKB_DELTA_ITERATE_THRESHOLD=N
#
# Setup:
#   crontab -e
#   30 2 * * *  /path/to/etherfuse-knowledge/cron/compile.sh delta
#   0  3 * * *  /path/to/etherfuse-knowledge/cron/compile.sh walk
#   30 3 * * *  /path/to/etherfuse-knowledge/cron/synth.sh

set -e
set -o pipefail

KB_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$KB_DIR"   # model_router resolves .env relative to cwd — cron starts in $HOME
LOG_FILE="$KB_DIR/cron/compile.log"
LOG_MAX_BYTES="${EKB_COMPILE_LOG_MAX_BYTES:-5242880}"  # 5 MiB
LOG_ROTATIONS="${EKB_COMPILE_LOG_ROTATIONS:-5}"
MODE="${1:-${EKB_COMPILE_MODE:-delta}}"
shift 2>/dev/null || true

rotate_log() {
    case "$LOG_MAX_BYTES" in
        ''|*[!0-9]*) return 0 ;;
    esac
    case "$LOG_ROTATIONS" in
        ''|*[!0-9]*) LOG_ROTATIONS=5 ;;
    esac
    if [ "$LOG_MAX_BYTES" -le 0 ] || [ "$LOG_ROTATIONS" -le 0 ]; then
        return 0
    fi
    if [ ! -f "$LOG_FILE" ]; then
        return 0
    fi

    size=$(wc -c < "$LOG_FILE" 2>/dev/null || echo 0)
    if [ "$size" -le "$LOG_MAX_BYTES" ]; then
        return 0
    fi

    i=$((LOG_ROTATIONS - 1))
    while [ "$i" -ge 1 ]; do
        if [ -f "$LOG_FILE.$i" ]; then
            mv "$LOG_FILE.$i" "$LOG_FILE.$((i + 1))"
        fi
        i=$((i - 1))
    done
    mv "$LOG_FILE" "$LOG_FILE.1"
    : > "$LOG_FILE"
}

rotate_log

# Validate mode names before forwarding to wiki_compile.py
case "$MODE" in
    delta|walk|full) ;;
    *)
        echo "ERROR: unknown compile mode '$MODE' (expected: delta, walk, full)" | tee -a "$LOG_FILE"
        exit 2
        ;;
esac

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}

PYTHON_BIN="$KB_DIR/.venv/bin/python3"
if [ ! -x "$PYTHON_BIN" ]; then
    PYTHON_BIN="python3"
fi

# ---------------------------------------------------------------------------
# Auto-iteration threshold (delta only)
# When --delta-cap exceeds this, loop in capped iterations so each one
# completes fully and credits the ledger before the next starts.
# ---------------------------------------------------------------------------
ITERATE_THRESHOLD="${EKB_DELTA_ITERATE_THRESHOLD:-400}"

# Parse --delta-cap from args; rebuild passthrough without it
DELTA_CAP_REQUESTED=""
PASSTHROUGH_ARGS=()
SKIP_NEXT=false
for arg in "$@"; do
    if $SKIP_NEXT; then
        DELTA_CAP_REQUESTED="$arg"
        SKIP_NEXT=false
        continue
    fi
    if [ "$arg" = "--delta-cap" ]; then
        SKIP_NEXT=true
        continue
    fi
    PASSTHROUGH_ARGS+=("$arg")
done

# Helper: count uncompiled sources
uncompiled_count() {
    "$PYTHON_BIN" -c "
import json, sys
sys.path.insert(0, '$KB_DIR/scripts')
from lib.sources import iter_source_files
from pathlib import Path
try:
    ledger = json.load(open('$KB_DIR/state/compile-ledger.json'))
    known = set(ledger.get('sources', {}).keys())
except: known = set()
total = sum(1 for _ in iter_source_files(Path('$KB_DIR')))
print(total - len(known))
" 2>/dev/null || echo "0"
}

# Determine if auto-iteration applies
SHOULD_ITERATE=false
if [ "$MODE" = "delta" ] && [ -n "$DELTA_CAP_REQUESTED" ]; then
    if [ "$DELTA_CAP_REQUESTED" -gt "$ITERATE_THRESHOLD" ] 2>/dev/null; then
        SHOULD_ITERATE=true
    fi
fi
# Sunday: auto-cap may also exceed threshold
if [ "$MODE" = "delta" ] && [ "$(date +%u)" = "7" ] && [ -z "$DELTA_CAP_REQUESTED" ]; then
    AUTO_CAP=$("$PYTHON_BIN" -c "
import json, sys
sys.path.insert(0, '$KB_DIR/scripts')
from lib.sources import iter_source_files
from pathlib import Path
try:
    ledger = json.load(open('$KB_DIR/state/compile-ledger.json'))
    known = set(ledger.get('sources', {}).keys())
except: known = set()
total = sum(1 for _ in iter_source_files(Path('$KB_DIR')))
print(max(150, total - len(known)))
" 2>/dev/null || echo "")
    if [ -n "$AUTO_CAP" ] && [ "$AUTO_CAP" -gt "$ITERATE_THRESHOLD" ] 2>/dev/null; then
        log "Sunday auto-cap: $AUTO_CAP sources — exceeds iterate threshold ($ITERATE_THRESHOLD), will loop"
        SHOULD_ITERATE=true
        DELTA_CAP_REQUESTED="$AUTO_CAP"
    elif [ -n "$AUTO_CAP" ] && [ "$AUTO_CAP" -gt 150 ] 2>/dev/null; then
        log "Sunday auto-cap: $AUTO_CAP unregistered sources (vs default 150)"
        PASSTHROUGH_ARGS+=("--delta-cap" "$AUTO_CAP")
    fi
fi

# Lockfile — compile and synth share it so runs never overlap.
LOCK_DIR="$KB_DIR/cron/.compile.lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    log "Another compile/synth run holds the lock ($LOCK_DIR) — exiting."
    exit 0
fi
trap 'rmdir "$LOCK_DIR"' EXIT

log "=== Compile starting (mode=$MODE) ==="

# Abort if conflict markers present
if grep -rq '^<<<<<<< ' "$KB_DIR/scripts/wiki_compile.py" 2>/dev/null; then
    log "ERROR: wiki_compile.py has unresolved merge conflicts — aborting compile."
    exit 1
fi

if $SHOULD_ITERATE; then
    # ---------------------------------------------------------------------------
    # AUTO-ITERATION MODE
    # Loop in chunks of ITERATE_THRESHOLD until all sources compiled or MAX_ITER.
    # Each iteration: pull → compile(cap=THRESHOLD) → routing → commit
    # Post-loop: distill, routing_learner, notify (once at the end).
    # ---------------------------------------------------------------------------
    MAX_ITER=50
    ITER=0
    log "Auto-iteration mode: cap=$DELTA_CAP_REQUESTED threshold=$ITERATE_THRESHOLD"

    while true; do
        REMAINING=$(uncompiled_count)
        if [ "$REMAINING" -le 0 ]; then
            log "All sources compiled — iteration loop complete."
            break
        fi
        if [ "$ITER" -ge "$MAX_ITER" ]; then
            log "Reached max iterations ($MAX_ITER) — stopping. $REMAINING sources remain."
            break
        fi
        ITER=$((ITER + 1))
        log "--- Iteration $ITER: $REMAINING sources remaining ---"

        log "Pulling all repos..."
        python3 "$KB_DIR/kb" pull 2>&1 | tee -a "$LOG_FILE"

        log "Running wiki_compile.py delta (cap=$ITERATE_THRESHOLD)..."
        "$PYTHON_BIN" "$KB_DIR/scripts/wiki_compile.py" delta \
            --delta-cap "$ITERATE_THRESHOLD" \
            "${PASSTHROUGH_ARGS[@]}" 2>&1 | tee -a "$LOG_FILE"

        log "Building routing table..."
        "$PYTHON_BIN" "$KB_DIR/scripts/build_routing_table.py" 2>&1 | tee -a "$LOG_FILE" || true

        log "Committing + pushing (iteration $ITER)..."
        python3 "$KB_DIR/kb" commit 2>&1 | tee -a "$LOG_FILE"
    done

else
    # ---------------------------------------------------------------------------
    # NORMAL SINGLE-RUN MODE
    # ---------------------------------------------------------------------------
    log "Pulling all repos..."
    python3 "$KB_DIR/kb" pull 2>&1 | tee -a "$LOG_FILE"

    log "Running wiki_compile.py $MODE ..."
    "$PYTHON_BIN" "$KB_DIR/scripts/wiki_compile.py" "$MODE" \
        ${DELTA_CAP_REQUESTED:+--delta-cap "$DELTA_CAP_REQUESTED"} \
        "${PASSTHROUGH_ARGS[@]}" 2>&1 | tee -a "$LOG_FILE"

    log "Building routing table..."
    "$PYTHON_BIN" "$KB_DIR/scripts/build_routing_table.py" 2>&1 | tee -a "$LOG_FILE" || true

    log "Committing + pushing..."
    python3 "$KB_DIR/kb" commit 2>&1 | tee -a "$LOG_FILE"
fi

# 5. Distill feedback into compile memory
log "Running distill_feedback.py..."
"$PYTHON_BIN" "$KB_DIR/scripts/distill_feedback.py" \
    --apply 2>&1 | tee -a "$LOG_FILE" || true

# 6. Routing learner (generates/updates proposals)
log "Running routing_learner.py..."
"$PYTHON_BIN" "$KB_DIR/scripts/routing_learner.py" \
    --apply 2>&1 | tee -a "$LOG_FILE" || true

# Commit any memory/routing changes
log "Committing + pushing (distill + routing)..."
python3 "$KB_DIR/kb" commit 2>&1 | tee -a "$LOG_FILE"

log "=== Compile complete ==="

bash "$KB_DIR/cron/request_deploy.sh" "compile:$MODE" 2>&1 | tee -a "$LOG_FILE" || true

# Compile summary notification — best-effort ("what changed")
python3 "$KB_DIR/scripts/compile_notify.py" --telegram 2>&1 | tee -a "$LOG_FILE" || true

# Consolidated warnings digest — one Telegram message with counts across lint,
# citations, trust, and escalations ("what needs review"). Telegram-only, no Slack.
# Replaces the per-item judge_notify and per-flag lint Telegram messages.
"$PYTHON_BIN" "$KB_DIR/scripts/warnings_notify.py" --telegram 2>&1 | tee -a "$LOG_FILE" || true
