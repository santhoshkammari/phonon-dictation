#!/usr/bin/env bash
# phonon-dictation launcher: starts the dictation engine in the background.
#
#   ./start.sh        start (model loads once, ~45s)
#   ./stop.sh         stop
#   ./start.sh run    foreground, ctrl-c stops
#   ./start.sh status whether it is running
#
#   any extra args are passed to dictate.py, e.g.:
#   ./start.sh run --tap-sec 0.5
#
# Env (read at launch):
#   PHONON_PYTHON     python interpreter with the deps installed
#                     (default: .venv/bin/python when install.sh made one, else python3)
#   PHONON_VENV       venv whose bin/python runs the engine (overrides PHONON_PYTHON)
#   PHONON_PAUSE_SEC / PHONON_FINE_PAUSE_SEC / PHONON_INSERT / PHONON_NO_HUD / PHONON_TAP_SEC
#   PHONON_HOTKEY    dictation shortcut, e.g. ctrl+space (default), f9, alt+shift+d
#   PHONON_LOG        log file (default ~/.cache/phonon-dictation/dictation.log)
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
if [ -n "${PHONON_VENV:-}" ]; then
    PY="$PHONON_VENV/bin/python"
elif [ -n "${PHONON_PYTHON:-}" ]; then
    PY="$PHONON_PYTHON"
elif [ -x "$HERE/.venv/bin/python" ]; then
    PY="$HERE/.venv/bin/python"   # install.sh builds this
else
    PY="python3"
fi
STATE="${XDG_CACHE_HOME:-$HOME/.cache}/phonon-dictation"
PIDFILE="$STATE/engine.pid"
LOG="${PHONON_LOG:-$STATE/dictation.log}"
VERB="${1:-start}"
shift || true

running() { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }

case "$VERB" in
    start)
        mkdir -p "$STATE"
        if running; then
            echo "already running (engine pid $(cat "$PIDFILE"))"
            exit 0
        fi
        : > "$LOG"
        nohup "$PY" "$HERE/dictate.py" "$@" >> "$LOG" 2>&1 &
        echo $! > "$PIDFILE"
        disown
        echo "phonon-dictation started (pid $(cat "$PIDFILE"))"
        echo "model loads in ~45s — then hold (or tap) the dictation shortcut"
        echo "log: $LOG"
        ;;
    run)
        exec "$PY" "$HERE/dictate.py" "$@"
        ;;
    status)
        if running; then
            echo "running (pid $(cat "$PIDFILE"))"
        else
            echo "stopped"; exit 1
        fi
        ;;
    stop)
        echo "use stop.sh" >&2; exit 2
        ;;
    *)
        echo "usage: $0 {start|run|status}" >&2; exit 2
        ;;
esac
