#!/usr/bin/env bash
# Install the Phonon Dictation desktop app for this user (no sudo, no engine changes).
#
#   ./install-app.sh
#
# Writes a stable launcher, a desktop entry and the hicolor icons, and links
# ~/.local/bin/phonon-dictation.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APPS="$DATA/applications"
ICONS="$DATA/icons/hicolor"
STATE="$DATA/phonon-dictation"
PY="${PHONON_VENV:+$PHONON_VENV/bin/python}"
PY="${PY:-${PHONON_PYTHON:-python3}}"

if ! "$PY" -c "import PyQt5" >/dev/null 2>&1; then
    echo "warning: $PY cannot import PyQt5; set PHONON_VENV or PHONON_PYTHON" >&2
fi

mkdir -p "$APPS" "$ICONS" "$STATE" "$HOME/.local/bin"

for size in 128 256 512; do
    icon="$HERE/assets/phonon-$size.png"
    if [ ! -f "$icon" ]; then
        "$PY" "$HERE/scripts/make_icons.py" --sizes "$size" >/dev/null
    fi
    install -Dm644 "$icon" "$ICONS/${size}x${size}/apps/phonon-dictation.png"
done

launcher="$STATE/launch.sh"
{
    printf '#!/usr/bin/env bash\n'
    printf 'exec env PHONON_PYTHON=%q %q "$@"\n' "$PY" "$HERE/app.sh"
} > "$launcher"
chmod 755 "$launcher"

desktop="$APPS/phonon-dictation.desktop"
cat > "$desktop" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=Phonon Dictation
GenericName=Voice Dictation
Comment=Local push-to-talk dictation with Ctrl+Space
Exec="$launcher"
Icon=$ICONS/256x256/apps/phonon-dictation.png
Terminal=false
Categories=Utility;
Keywords=dictation;speech;transcription;voice;phonon;whisper;
StartupNotify=true
StartupWMClass=phonon-dictation
EOF
chmod 644 "$desktop"

ln -sfn "$launcher" "$HOME/.local/bin/phonon-dictation"

if command -v desktop-file-validate >/dev/null 2>&1; then
    desktop-file-validate "$desktop" || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$ICONS" >/dev/null 2>&1 || true
fi

echo "installed: $desktop"
echo "launcher:  $HOME/.local/bin/phonon-dictation"
echo "icon:      $ICONS/256x256/apps/phonon-dictation.png"
