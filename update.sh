#!/usr/bin/env bash
# update.sh — Update this checkout on the Pi to the latest main.
#
# Usage (on the Pi):  bash update.sh
#
# Also restarts cydxp-bridge, the service behind the CYD display. It imports
# this repo's phase code once at startup, so without a restart the display
# keeps showing modes from the old version. The controller itself needs no
# restart: cron starts it fresh on every tick.

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KEEPALIVE="${KEEPALIVE:-$HOME/CYDxp-dashboard/backend/deploy/keepalive.sh}"
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8081/v1/health}"
BRIDGE_PATTERN='^[^ ]*python3 -m cydxp_bridge$'

# In a function so bash reads the whole file before git replaces it.
main() {
    cd "$REPO_DIR"
    if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
        echo "ERROR: this checkout has local changes, not updating:" >&2
        git status --short --untracked-files=no >&2
        exit 1
    fi

    git fetch origin main
    git reset --hard origin/main

    if [ ! -f "$KEEPALIVE" ]; then
        echo "cydxp-bridge is not installed here, nothing to restart."
        return
    fi

    echo "Restarting cydxp-bridge..."
    pkill -u "$(id -u)" -f "$BRIDGE_PATTERN" || true
    for _ in $(seq 10); do
        pgrep -u "$(id -u)" -f "$BRIDGE_PATTERN" >/dev/null || break
        sleep 1
    done
    if pgrep -u "$(id -u)" -f "$BRIDGE_PATTERN" >/dev/null; then
        echo "ERROR: the old cydxp-bridge did not stop." >&2
        exit 1
    fi
    bash "$KEEPALIVE" </dev/null >/dev/null 2>&1

    for _ in $(seq 10); do
        if curl -fsS -m 2 "$HEALTH_URL" 2>/dev/null; then
            echo
            echo "Done: controller updated, cydxp-bridge restarted and healthy."
            return
        fi
        sleep 1
    done
    echo "ERROR: cydxp-bridge did not come back, see ~/.local/state/cydxp-bridge/stdout.log" >&2
    exit 1
}

main "$@"; exit
