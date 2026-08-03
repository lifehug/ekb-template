#!/bin/bash
# compile-loop.sh — run delta in capped iterations until all sources are compiled.
# Each iteration completes fully (extract → write → ledger update) before the next.
#
# Usage:
#   bash cron/compile-loop.sh [--cap N] [--budget-usd N] [--max-iterations N]
#
# Defaults: cap=400, budget-usd=30, max-iterations=20

set -o pipefail

KB_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$KB_DIR"
LOG_FILE="$KB_DIR/cron/compile-loop.log"

PYTHON_BIN="$KB_DIR/.venv/bin/python3"
if [ ! -x "$PYTHON_BIN" ]; then PYTHON_BIN="python3"; fi

CAP=400
BUDGET=30
MAX_ITER=20

while [[ $# -gt 0 ]]; do
    case "$1" in
        --cap) CAP="$2"; shift 2 ;;
        --budget-usd) BUDGET="$2"; shift 2 ;;
        --max-iterations) MAX_ITER="$2"; shift 2 ;;
        *) shift ;;
    esac
done

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}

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
" 2>/dev/null
}

log "=== Compile loop starting — cap=$CAP budget=\$$BUDGET max_iterations=$MAX_ITER ==="

REMAINING=$(uncompiled_count)
log "Uncompiled sources at start: $REMAINING"

ITER=0
while [ "$REMAINING" -gt 0 ] && [ "$ITER" -lt "$MAX_ITER" ]; do
    ITER=$((ITER + 1))
    log "--- Iteration $ITER/$MAX_ITER — $REMAINING sources remaining ---"

    bash "$KB_DIR/cron/compile.sh" delta --delta-cap "$CAP" --budget-usd "$BUDGET" 2>&1 | tee -a "$LOG_FILE"
    EXIT_CODE=${PIPESTATUS[0]}

    if [ "$EXIT_CODE" -ne 0 ]; then
        log "WARNING: compile.sh exited with code $EXIT_CODE — continuing anyway"
    fi

    REMAINING=$(uncompiled_count)
    log "Iteration $ITER complete — $REMAINING sources still uncompiled"
done

if [ "$REMAINING" -eq 0 ]; then
    log "=== All sources compiled! ==="
else
    log "=== Loop finished — $REMAINING sources remain (hit max_iterations=$MAX_ITER or error) ==="
fi
