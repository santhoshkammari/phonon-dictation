#!/usr/bin/env bash
# Launch the Phonon Dictation desktop app.
# Picks the first interpreter that can import PyQt5: an explicit PHONON_VENV or
# PHONON_PYTHON, the repo's .venv, then python3.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

candidates=()
if [ -n "${PHONON_VENV:-}" ]; then
    candidates+=("$PHONON_VENV/bin/python")
fi
if [ -n "${PHONON_PYTHON:-}" ]; then
    candidates+=("$PHONON_PYTHON")
fi
if [ -x "$HERE/.venv/bin/python" ]; then
    candidates+=("$HERE/.venv/bin/python")
fi
candidates+=("python3")

for candidate in "${candidates[@]}"; do
    if "$candidate" -c "import PyQt5" >/dev/null 2>&1; then
        exec "$candidate" "$HERE/app.py" "$@"
    fi
done

echo "phonon-dictation: no Python with PyQt5 found." >&2
echo "  point PHONON_VENV at the venv, or: pip install -r requirements.txt" >&2
exit 1
