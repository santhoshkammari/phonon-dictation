#!/usr/bin/env bash
# stop the phonon-dictation engine
set -euo pipefail

STATE="${XDG_CACHE_HOME:-$HOME/.cache}/phonon-dictation"
PIDFILE="$STATE/engine.pid"
HERE="$(cd "$(dirname "$0")" && pwd)"

if [ -f "$PIDFILE" ]; then
    PID="$(cat "$PIDFILE")"
    if kill -0 "$PID" 2>/dev/null; then
        kill "$PID"
        echo "stopped (pid $PID)"
    fi
    rm -f "$PIDFILE"
fi
# fallback sweep in case the pidfile went missing or is stale
pkill -f "$HERE/dictate.py" 2>/dev/null || true
echo "stopped"
