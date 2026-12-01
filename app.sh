#!/usr/bin/env bash
# Launch the Phonon Dictation desktop app with the same interpreter as the engine.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
if [ -n "${PHONON_VENV:-}" ]; then
    PY="$PHONON_VENV/bin/python"
else
    PY="${PHONON_PYTHON:-python3}"
fi
exec "$PY" "$HERE/app.py" "$@"
