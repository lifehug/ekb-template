#!/bin/bash
# Etherfuse KB — Deploy Cron
# Unattended counterpart of the /kb-deploy skill.
#
# Only run on the designated deploy host — multiple machines deploying
# simultaneously would race, and the image content depends on which host
# runs the build (teams/cfo/, teams/ceo/, and teams/ai/ are COPY-ed from local disk).
# See CLAUDE.md for the full reasoning.
#
# Gate: requires EKB_DEPLOY_HOST=1 in the environment, or a marker file
# at ~/.ekb-deploy-host. This prevents an accidental crontab entry on
# a non-deploy machine from shipping a degraded image.
#
# Setup (on the deploy host only):
#   touch ~/.ekb-deploy-host
#   launchd/crontab runs this after compile+synth. Upstream jobs call
#   cron/request_deploy.sh; this script no-ops when no marker is present.

set -e
set -o pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

KB_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOG_FILE="$KB_DIR/cron/deploy.log"
REQUEST_MARKER="$KB_DIR/cron/.deploy-requested"
FORCE=0

for arg in "$@"; do
    case "$arg" in
        --force) FORCE=1 ;;
        -h|--help)
            sed -n '1,28p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
    esac
done

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}

# Host guard
if [ "${EKB_DEPLOY_HOST:-0}" != "1" ] && [ ! -f "$HOME/.ekb-deploy-host" ]; then
    log "ERROR: not the designated deploy host (no EKB_DEPLOY_HOST=1 or ~/.ekb-deploy-host). Refusing to deploy."
    exit 1
fi

if [ "$FORCE" -ne 1 ] && [ ! -f "$REQUEST_MARKER" ]; then
    log "No deploy requested ($REQUEST_MARKER missing) — exiting."
    exit 0
fi

log "=== Deploy starting ==="
if [ -f "$REQUEST_MARKER" ]; then
    log "Deploy request: $(tr '\n' ' ' < "$REQUEST_MARKER")"
elif [ "$FORCE" -eq 1 ]; then
    log "Deploy forced via --force."
fi

# flyctl does not always honor Docker CLI contexts. When Docker is provided by
# Colima, export the raw socket so local deploy builds can reach the daemon.
if [ -z "${DOCKER_HOST:-}" ] && command -v docker >/dev/null 2>&1; then
    DOCKER_CONTEXT_HOST="$(docker context inspect "$(docker context show)" --format '{{ .Endpoints.docker.Host }}' 2>/dev/null || true)"
    if [ -n "$DOCKER_CONTEXT_HOST" ]; then
        export DOCKER_HOST="$DOCKER_CONTEXT_HOST"
        log "Using Docker host from context: $DOCKER_HOST"
    fi
fi

# Pull latest from all repos before deploying
log "Pulling latest..."
python3 "$KB_DIR/kb" pull 2>&1 | tee -a "$LOG_FILE"

# Shell out to the canonical deploy script. --yes skips confirmation;
# --skip-logs avoids tailing in cron.
if ! bash "$KB_DIR/scripts/deploy.sh" --yes --skip-logs 2>&1 | tee -a "$LOG_FILE"; then
    log "ERROR: deploy failed."
    exit 1
fi

rm -f "$REQUEST_MARKER"
log "=== Deploy complete ==="
