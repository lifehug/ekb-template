#!/bin/bash
# Deploy the EKB Explorer to fly.dev.
#
# Only the designated deploy host runs this. The image content is built from
# local nested team repos, so deploys must be reproducible from this machine's
# clean, pushed state.
#
# What this script does:
#   1. Verify preconditions (flyctl, auth, private repos present)
#   2. Verify all deploy repos are clean + in sync with their remotes
#   3. Show the commit SHAs being deployed, confirm with user
#   4. flyctl deploy (builds image locally, uses private repos from disk)
#   5. Tail logs for ~30s to confirm the container came up clean
#
# Usage:
#   ./scripts/deploy.sh            # interactive — shows plan, prompts for confirm
#   ./scripts/deploy.sh --yes      # skip confirmation (for automation if ever)
#   ./scripts/deploy.sh --remote   # force remote build (skip Docker check)
#   ./scripts/deploy.sh --no-embed # skip semantic embeddings even on local build
#   ./scripts/deploy.sh --skip-logs  # don't tail post-deploy logs
#
# Build strategy (auto-detected):
#   - Local Docker daemon available       → --local-only + INCLUDE_EMBED=1
#   - No Docker                            → --remote-only + INCLUDE_EMBED=1
# Both build the vector index that `qmd vsearch` needs. INCLUDE_EMBED=1 is the
# default everywhere; `qmd embed` now FAILS the Docker build if it errors (no
# silent BM25-only image). Pass --no-embed only for a deliberate keyword-only
# build — search then relies on server.js's grep fallback (title/tag/body match).

set -e
set -u
set -o pipefail

KB_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TEAMS_DIR="$KB_ROOT/teams"
ACCESS_JSON="$KB_ROOT/config/access.json"
BUILD_INFO_FILE="$KB_ROOT/ekb-explorer/build-info.json"
LIVE_URL="${EKB_DEPLOY_URL:-https://your-ekb-app.fly.dev}"

AUTO_YES=0
SKIP_LOGS=0
FORCE_REMOTE=0
FORCE_NO_EMBED=0
for arg in "$@"; do
    case "$arg" in
        --yes|-y) AUTO_YES=1 ;;
        --skip-logs) SKIP_LOGS=1 ;;
        --remote|--remote-only) FORCE_REMOTE=1 ;;
        --no-embed) FORCE_NO_EMBED=1 ;;
        -h|--help)
            grep '^#' "$0" | head -40 | sed 's/^# \{0,1\}//'
            exit 0
            ;;
    esac
done

# ─── styling ────────────────────────────────────────────────────────────────
_ok()   { printf '  ✓ %s\n' "$1"; }
_warn() { printf '  ⚠ %s\n' "$1" >&2; }
_fail() { printf '  ✗ %s\n' "$1" >&2; exit 1; }
_step() { printf '\n▸ %s\n' "$1"; }

_team_rows() {
    python3 - "$KB_ROOT" <<'PY'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
cfg_path = root / "config" / "access.json"
cfg = json.loads(cfg_path.read_text()) if cfg_path.exists() else {}
teams_dir = root / "teams"
inactive = set(cfg.get("_inactive_teams") or [])
private = set(cfg.get("_private_teams") or [])
tiers = {k: v for k, v in (cfg.get("_team_tiers") or {}).items() if not k.startswith("_")}

actual = set()
if teams_dir.exists():
    actual = {p.name for p in teams_dir.iterdir() if p.is_dir() and not p.name.startswith(".")}

for name in sorted((actual | private) - inactive):
    path = teams_dir / name
    level = tiers.get(name, "general")
    exists = path.is_dir()
    has_git = (path / ".git").is_dir()
    is_private = name in private
    print(f"{name}|{level}|{int(is_private)}|{int(exists)}|{int(has_git)}")
PY
}

_team_dir() {
    printf '%s/teams/%s' "$KB_ROOT" "$1"
}

_repo_head() {
    local dir="$1"
    git -C "$dir" rev-parse --short HEAD
}

_repo_msg() {
    local dir="$1"
    git -C "$dir" log -1 --pretty=format:'%s'
}

_md_count() {
    local dir="$1"
    if [ ! -d "$dir" ]; then
        printf '0'
        return
    fi
    find "$dir" -name '*.md' ! -path '*/.git/*' 2>/dev/null | wc -l | tr -d ' '
}

_fetch_with_retries() {
    local url="$1" out="$2" label="$3"
    local attempt=1
    while [ "$attempt" -le 8 ]; do
        if curl -fsSL "$url" -o "$out"; then
            return 0
        fi
        _warn "$label not ready yet (attempt $attempt/8)"
        sleep 5
        attempt=$((attempt + 1))
    done
    return 1
}

_smoke_check() {
    local expected_sha="$1"
    local tmp_home tmp_version
    tmp_home="$(mktemp)"
    tmp_version="$(mktemp)"

    _step "Post-deploy smoke check"
    _fetch_with_retries "$LIVE_URL/" "$tmp_home" "homepage" || _fail "live homepage did not respond: $LIVE_URL/"
    grep -q "Etherfuse Knowledge Base" "$tmp_home" || _fail "live homepage did not look like EKB Explorer"

    _fetch_with_retries "$LIVE_URL/api/version" "$tmp_version" "version endpoint" || _fail "live version endpoint did not respond"
    python3 - "$tmp_version" "$expected_sha" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1]))
expected = sys.argv[2]
build = data.get("build") or {}
actual = (build.get("main") or {}).get("sha")
if actual != expected:
    raise SystemExit(f"live main sha mismatch: expected {expected}, got {actual}")
counts = build.get("counts") or {}
teams = build.get("teams") or []
print(
    "  ✓ live build metadata matches "
    f"{actual}; teams={len([t for t in teams if t.get('exists')])}; "
    f"teamMd={counts.get('teamMd', 0)}; "
    f"pendingEscalations={counts.get('pendingEscalations', 0)}"
)
PY
    _ok "live homepage smoke check passed"
    rm -f "$tmp_home" "$tmp_version"
}

# ─── 1. Preconditions ──────────────────────────────────────────────────────
_step "Checking preconditions"

command -v flyctl >/dev/null 2>&1 || _fail "flyctl not installed. Install: https://fly.io/docs/flyctl/install/"
_ok "flyctl installed"

flyctl auth whoami >/dev/null 2>&1 || _fail "flyctl not authenticated. Run: flyctl auth login"
FLY_USER=$(flyctl auth whoami 2>/dev/null | head -1)
_ok "flyctl authenticated ($FLY_USER)"

TEAM_ROWS="$(_team_rows)"
if [ -z "$TEAM_ROWS" ]; then
    _fail "no team directories found under $TEAMS_DIR"
fi

printf '%s\n' "$TEAM_ROWS" | while IFS='|' read -r team level is_private exists has_git; do
    dir="$(_team_dir "$team")"
    if [ "$is_private" = "1" ]; then
        if [ "$exists" != "1" ] || [ "$has_git" != "1" ]; then
            _fail "$team private repo not cloned on this machine.
  Expected nested repo at: $dir
  Deploy is host-specific and Docker COPYs all active team directories;
  refusing to ship a degraded or build-broken image."
        fi
        _ok "$team private repo cloned ($dir)"
    elif [ "$exists" = "1" ]; then
        _ok "$team team directory present ($dir, level=$level)"
    fi
done

# ─── 2. Repo hygiene ───────────────────────────────────────────────────────
_step "Checking git state"

_check_repo_clean() {
    local dir="$1" label="$2"
    if [ -n "$(git -C "$dir" status --porcelain)" ]; then
        echo
        git -C "$dir" status --short
        _fail "[$label] working tree is not clean. Commit or stash before deploying."
    fi
    _ok "[$label] working tree clean"
}

_check_repo_in_sync() {
    local dir="$1" label="$2"
    git -C "$dir" fetch --quiet origin
    local ahead behind
    ahead=$(git -C "$dir" rev-list --count '@{u}..HEAD' 2>/dev/null || echo "?")
    behind=$(git -C "$dir" rev-list --count 'HEAD..@{u}' 2>/dev/null || echo "?")
    if [ "$ahead" != "0" ]; then
        _fail "[$label] $ahead local commit(s) not pushed to origin. Run: git -C $dir push"
    fi
    if [ "$behind" != "0" ]; then
        _fail "[$label] $behind commit(s) behind origin. Run: git -C $dir pull --rebase"
    fi
    _ok "[$label] in sync with origin/main"
}

_check_repo_clean "$KB_ROOT" "main"
_check_repo_in_sync "$KB_ROOT" "main"
printf '%s\n' "$TEAM_ROWS" | while IFS='|' read -r team level is_private exists has_git; do
    if [ "$exists" = "1" ] && [ "$has_git" = "1" ]; then
        _check_repo_clean "$(_team_dir "$team")" "$team-private"
        _check_repo_in_sync "$(_team_dir "$team")" "$team-private"
    fi
done

# ─── 3. Deployment plan ────────────────────────────────────────────────────
_step "Deployment plan"
MAIN_SHA=$(git -C "$KB_ROOT" rev-parse --short HEAD)
MAIN_MSG=$(git -C "$KB_ROOT" log -1 --pretty=format:'%s')

cat <<EOT
  Main repo  ($MAIN_SHA): $MAIN_MSG
EOT

printf '%s\n' "$TEAM_ROWS" | while IFS='|' read -r team level is_private exists has_git; do
    [ "$exists" = "1" ] || continue
    dir="$(_team_dir "$team")"
    count="$(_md_count "$dir")"
    if [ "$has_git" = "1" ]; then
        printf '  Team %-8s level=%-9s (%s): %s [%s md]\n' "$team" "$level" "$(_repo_head "$dir")" "$(_repo_msg "$dir")" "$count"
    else
        printf '  Team %-8s level=%-9s (main repo): [%s md]\n' "$team" "$level" "$count"
    fi
done

cat <<EOT

The build host will COPY every active teams/<team>/ directory present here
at its current clean, pushed state into the Docker image. The image will include:
  - wiki/               ($(find "$KB_ROOT/wiki" -name '*.md' 2>/dev/null | wc -l | tr -d ' ') files)
  - shared/             ($(find "$KB_ROOT/shared" -name '*.md' 2>/dev/null | wc -l | tr -d ' ') files)
  - teams/              ($(find "$TEAMS_DIR" -name '*.md' ! -path '*/.git/*' 2>/dev/null | wc -l | tr -d ' ') files)
  - state/pending/      ($(find "$KB_ROOT/state/pending" -name '*.md' 2>/dev/null | wc -l | tr -d ' ') pending escalation files)
  - config/             (incl. access.json, routing.md)
EOT

if [ "$AUTO_YES" -ne 1 ]; then
    echo
    read -r -p "  Proceed with flyctl deploy? [y/N]: " CONFIRM
    case "$CONFIRM" in
        y|Y|yes|YES) ;;
        *) echo "  cancelled."; exit 0 ;;
    esac
fi

_write_build_info() {
    python3 - "$KB_ROOT" "$BUILD_INFO_FILE" <<'PY'
import json
import socket
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

root = Path(sys.argv[1])
out = Path(sys.argv[2])

def git(dir_path, *args):
    return subprocess.check_output(["git", "-C", str(dir_path), *args], text=True).strip()

def count_md(path):
    if not path.exists():
        return 0
    return sum(1 for p in path.rglob("*.md") if ".git" not in p.parts)

def team_rows():
    cfg_path = root / "config" / "access.json"
    cfg = json.loads(cfg_path.read_text()) if cfg_path.exists() else {}
    teams_dir = root / "teams"
    inactive = set(cfg.get("_inactive_teams") or [])
    private = set(cfg.get("_private_teams") or [])
    tiers = {k: v for k, v in (cfg.get("_team_tiers") or {}).items() if not k.startswith("_")}
    actual = {p.name for p in teams_dir.iterdir() if p.is_dir() and not p.name.startswith(".")} if teams_dir.exists() else set()
    for name in sorted((actual | private) - inactive):
        path = teams_dir / name
        exists = path.is_dir()
        has_git = (path / ".git").is_dir()
        item = {
            "name": name,
            "level": tiers.get(name, "general"),
            "private": name in private,
            "exists": exists,
            "hasGit": has_git,
            "mdCount": count_md(path),
        }
        if has_git:
            item["sha"] = git(path, "rev-parse", "--short", "HEAD")
            item["subject"] = git(path, "log", "-1", "--pretty=format:%s")
        yield item

info = {
    "deployedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    "host": socket.gethostname(),
    "main": {
        "sha": git(root, "rev-parse", "--short", "HEAD"),
        "subject": git(root, "log", "-1", "--pretty=format:%s"),
    },
    "teams": list(team_rows()),
    "counts": {
        "wikiMd": count_md(root / "wiki"),
        "sharedMd": count_md(root / "shared"),
        "teamMd": count_md(root / "teams"),
        "pendingEscalations": count_md(root / "state" / "pending"),
    },
}
out.write_text(json.dumps(info, indent=2, sort_keys=True) + "\n")
PY
}

_write_build_info
trap 'rm -f "$BUILD_INFO_FILE"' EXIT

# ─── 4. Pre-embed (native) ──────────────────────────────────────────────────
# Run qmd embed natively on macOS where it has full access to unified memory.
# This avoids the OOM kills that happen when embedding inside Docker's
# memory-constrained VM. The pre-built index is COPYed into the Docker image.
if [ "$FORCE_NO_EMBED" -ne 1 ]; then
    _step "Pre-embedding vector index (native macOS)"
    if command -v qmd >/dev/null 2>&1; then
        if bash "$KB_ROOT/scripts/pre-embed.sh"; then
            _ok "Pre-embed complete — Docker will skip in-container embedding"
            # Force INCLUDE_EMBED=0 since we pre-embedded
            FORCE_NO_EMBED=2  # sentinel: pre-embedded (not user --no-embed)
        else
            _warn "Pre-embed failed — Docker will attempt in-container embedding"
        fi
    else
        _warn "qmd not installed natively — Docker will attempt in-container embedding"
    fi
fi

# Ensure .pre-embed-cache/qmd/ exists (even if empty) so Dockerfile COPY doesn't fail
mkdir -p "$KB_ROOT/.pre-embed-cache/qmd"

# ─── 5. Deploy ──────────────────────────────────────────────────────────────
_step "Choosing build strategy"
# Prefer local builds when Docker is available — laptop is much faster than
# fly's remote builder and can handle the qmd embed step (semantic search).
# Fall back to remote build if Docker isn't running, with a note about the
# semantic-search tradeoff.
USE_LOCAL=0
if [ "$FORCE_REMOTE" -eq 1 ]; then
    _ok "remote build (forced via --remote)"
elif docker info >/dev/null 2>&1; then
    USE_LOCAL=1
    _ok "local build (Docker daemon available)"
else
    _warn "Docker daemon not available — using remote build"
    _ok "Semantic embeddings enabled (remote build may be slower)"
fi

_step "Running flyctl deploy"
cd "$KB_ROOT"
if [ "$USE_LOCAL" -eq 1 ]; then
    # Local build with full semantic embeddings. Dockerfile's INCLUDE_EMBED=1
    # triggers qmd embed, which runs comfortably on a laptop (~1-2 min for
    # ~900 chunks) but timed out on fly's remote builder.
    if [ "$FORCE_NO_EMBED" -eq 1 ]; then
        _warn "--no-embed set: skipping semantic embeddings"
        flyctl deploy --local-only --build-arg INCLUDE_EMBED=0
    elif [ "$FORCE_NO_EMBED" -eq 2 ]; then
        _ok "Using pre-embedded index (skipping Docker embed)"
        flyctl deploy --local-only --build-arg INCLUDE_EMBED=0
    else
        flyctl deploy --local-only --build-arg INCLUDE_EMBED=1
    fi
else
    if [ "$FORCE_NO_EMBED" -eq 1 ]; then
        _warn "--no-embed set: skipping semantic embeddings"
        flyctl deploy --remote-only --build-arg INCLUDE_EMBED=0
    elif [ "$FORCE_NO_EMBED" -eq 2 ]; then
        _ok "Using pre-embedded index (skipping Docker embed)"
        flyctl deploy --remote-only --build-arg INCLUDE_EMBED=0
    else
        flyctl deploy --remote-only --build-arg INCLUDE_EMBED=1
    fi
fi

# Clean up pre-embed cache after successful deploy
rm -rf "$KB_ROOT/.pre-embed-cache"

_smoke_check "$MAIN_SHA"

# ─── 5. Post-deploy logs ────────────────────────────────────────────────────
if [ "$SKIP_LOGS" -eq 1 ]; then
    exit 0
fi
_step "Tailing logs for 30s (Ctrl-C to stop early)"
# Stream logs with a bounded timeout so the script always returns.
( flyctl logs 2>&1 & LOGS_PID=$!; sleep 30; kill "$LOGS_PID" 2>/dev/null; wait "$LOGS_PID" 2>/dev/null ) | head -100

echo
_ok "Deploy complete."
echo "  Live site: $(flyctl info --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("Hostname","(unknown)"))' 2>/dev/null)"
echo "  View logs any time: flyctl logs"
echo "  Roll back:          flyctl releases, then flyctl image-show --image <prev>"
