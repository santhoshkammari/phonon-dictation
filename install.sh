#!/usr/bin/env bash
# Install phonon-dictation for the current user.
#
#   ./install.sh
#
# Checks the system packages, finds (or builds) a Python with the deps, then
# installs the desktop entry, icon and launcher. No sudo, no engine changes.
# If you already have a Python with the deps, point at it and the venv step is
# skipped:  PHONON_PYTHON=/path/to/python ./install.sh
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
VENV="$HERE/.venv"
say() { printf '%s\n' "$*"; }
fail() { printf 'error: %s\n' "$*" >&2; exit 1; }

# ------------------------------------------------------------- system check
missing=()
for command in xdotool xclip xprop; do
    command -v "$command" >/dev/null 2>&1 || missing+=("$command")
done
libraries="$(ldconfig -p 2>/dev/null || true)"
case "$libraries" in
    *libportaudio*) ;;
    *) missing+=("libportaudio2") ;;
esac

if [ "${#missing[@]}" -gt 0 ]; then
    packages=()
    for name in "${missing[@]}"; do
        case "$name" in
            xprop) packages+=("x11-utils") ;;
            *) packages+=("$name") ;;
        esac
    done
    say "Missing system packages: ${missing[*]}"
    say "Install them first (Ubuntu/Debian):"
    say "  sudo apt install ${packages[*]}"
    exit 1
fi

# ------------------------------------------------------------ python + deps
has_deps() {
    "$1" -c 'import PyQt5, numpy, sounddevice, Xlib, fermion' >/dev/null 2>&1
}

PYTHON=""
if [ -n "${PHONON_PYTHON:-}" ]; then
    has_deps "$PHONON_PYTHON" || fail "PHONON_PYTHON=$PHONON_PYTHON cannot import the deps"
    PYTHON="$PHONON_PYTHON"
elif [ -x "$VENV/bin/python" ] && has_deps "$VENV/bin/python"; then
    PYTHON="$VENV/bin/python"
elif has_deps "$(command -v python3 || echo python3)"; then
    PYTHON="$(command -v python3)"
else
    say "Setting up .venv (the model and torch download once, a few hundred MB)..."
    python3 -m venv "$VENV" || fail "could not create .venv; install python3-venv"
    "$VENV/bin/python" -m pip install --upgrade pip
    # Dictation runs on the CPU: take the small CPU torch wheel instead of the
    # multi-GB CUDA stack the default index pulls in. requirements.txt is happy
    # with it already installed.
    if ! "$VENV/bin/python" -m pip install torch --index-url https://download.pytorch.org/whl/cpu; then
        say "note: CPU torch wheel unavailable, falling back to the default index"
    fi
    "$VENV/bin/python" -m pip install -r "$HERE/requirements.txt"
    PYTHON="$VENV/bin/python"
fi

say "python: $PYTHON"
PHONON_PYTHON="$PYTHON" "$HERE/install-app.sh"

say ""
say "Installed. Open \"Phonon Dictation\" from your app menu, or run:"
say "  phonon-dictation"
say ""
say "The first engine start downloads the 164 MB Phonon-2 model, then hold Ctrl+Space."
