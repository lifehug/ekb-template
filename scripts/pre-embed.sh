#!/bin/bash
# ─────────────────────────────────────────────────────────────────────────────
# Pre-embed: build the qmd vector index natively on macOS.
#
# The Dockerfile's indexer stage OOM-kills on 16GB Macs because qmd embed
# loads a 333MB GGUF model + processes ~6000 chunks inside Docker's memory-
# constrained Linux VM. This script runs the same embedding natively on
# macOS where it has full access to unified memory and Apple Silicon.
#
# Output: .pre-embed-cache/qmd/  — the complete qmd cache (model + vectors
# + sqlite DB). The Dockerfile COPYs this into the runtime image, and the
# indexer stage skips embedding (INCLUDE_EMBED=0).
#
# Prerequisites: qmd installed natively (npm install -g @tobilu/qmd)
#
# Usage:
#   ./scripts/pre-embed.sh           # build the index
#   ./scripts/pre-embed.sh --clean   # remove cached index
# ─────────────────────────────────────────────────────────────────────────────

set -e
set -o pipefail

KB_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CACHE_DIR="$KB_ROOT/.pre-embed-cache/qmd"
EMBED_HOME="$(mktemp -d)"
trap 'rm -rf "$EMBED_HOME"' EXIT

_ok()   { printf '  ✓ %s\n' "$1"; }
_fail() { printf '  ✗ %s\n' "$1" >&2; exit 1; }
_step() { printf '\n▸ %s\n' "$1"; }

if [ "${1:-}" = "--clean" ]; then
    rm -rf "$KB_ROOT/.pre-embed-cache"
    echo "Cleaned .pre-embed-cache/"
    exit 0
fi

# ── Preconditions ───────────────────────────────────────────────────────────
_step "Checking preconditions"

command -v qmd >/dev/null 2>&1 || _fail "qmd not installed. Run: npm install -g @tobilu/qmd"
QMD_VERSION=$(qmd --version 2>&1 | head -1)
_ok "qmd installed ($QMD_VERSION)"

[ -d "$KB_ROOT/wiki" ] || _fail "wiki/ not found in $KB_ROOT"
_ok "Content directories present"

# ── Create collections ──────────────────────────────────────────────────────
_step "Creating collections (native)"

# Use a temporary HOME so qmd writes its cache to a clean, controlled location.
# This avoids polluting the user's global qmd state.
export HOME="$EMBED_HOME"

qmd collection add "$KB_ROOT/wiki" "$KB_ROOT/shared" --name ekb-general || true

for team_dir in "$KB_ROOT/teams"/*/; do
    [ -d "$team_dir" ] || continue
    team="$(basename "$team_dir")"
    qmd collection add "$team_dir" --name "ekb-$team" || true
done

qmd update || true
_ok "Collections indexed"

# ── Embed ───────────────────────────────────────────────────────────────────
_step "Embedding vectors (native — this takes a few minutes)"

START_TIME=$(date +%s)
qmd embed
END_TIME=$(date +%s)
ELAPSED=$(( END_TIME - START_TIME ))

_ok "Embedding complete (${ELAPSED}s)"

# ── Stage the cache ─────────────────────────────────────────────────────────
_step "Staging cache"

rm -rf "$CACHE_DIR"
mkdir -p "$CACHE_DIR"
cp -r "$EMBED_HOME/.cache/qmd/"* "$CACHE_DIR/"

CACHE_SIZE=$(du -sh "$CACHE_DIR" | cut -f1)
_ok "Cache staged: $CACHE_DIR ($CACHE_SIZE)"

echo
echo "Pre-embed complete. Deploy with: INCLUDE_EMBED=0"
