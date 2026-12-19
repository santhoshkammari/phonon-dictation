"""Put text at the cursor on X11.

`paste` sets the clipboard and sends one paste key: about 0.04 s for 3,000
characters, where `xdotool type` needs 1-2 s per 1,000 characters on a busy
machine, so typing is only the fallback. The user's clipboard is put back
afterwards. A clipboard holding something that is not text (an image, files)
is still pasted over - it cannot be put back, and writing clobbers it
anyway - and typing is used only for a terminal with no paste key, or when
the paste itself fails.
"""
from __future__ import annotations

import subprocess
import sys
import threading

# Terminals paste with Ctrl+Shift+V; Ctrl+V there is a literal control key.
TERMINALS = {
    "gnome-terminal-server", "gnome-terminal", "xfce4-terminal", "mate-terminal", "konsole",
    "tilix", "terminator", "kitty", "alacritty", "org.wezfurlong.wezterm", "lxterminal",
    "qterminal", "ptyxis", "org.gnome.ptyxis", "org.gnome.console", "kgx", "guake", "tilda",
}
# Terminals without a clipboard paste key: type into them.
TYPE_ONLY = {"xterm", "uxterm", "urxvt", "rxvt", "st", "st-256color"}
TEXT_TARGETS = ("UTF8_STRING", "text/plain;charset=utf-8", "STRING", "TEXT", "text/plain")
RESTORE_AFTER_SEC = 1.0  # apps read the clipboard asynchronously after the key press


def _run(args, timeout=2.0, data=None) -> subprocess.CompletedProcess:
    return subprocess.run(args, input=data, capture_output=True, timeout=timeout, check=False)


def window_classes() -> set[str]:
    """WM_CLASS names of the focused window, lower-cased."""
    window = _run(["xdotool", "getactivewindow"]).stdout.decode().strip()
    if not window:
        return set()
    output = _run(["xprop", "-id", window, "WM_CLASS"]).stdout.decode()
    return {part.strip().strip('"').lower() for part in output.partition("=")[2].split(",") if part.strip()}


def read_clipboard() -> bytes | None:
    """The clipboard's text, b"" when it is empty, None when it holds something other than text."""
    targets = _run(["xclip", "-selection", "clipboard", "-o", "-t", "TARGETS"])
    if targets.returncode != 0:
        return b""
    offered = set(targets.stdout.decode(errors="replace").split())
    target = next((t for t in TEXT_TARGETS if t in offered), None)
    if target is None:
        return None if offered - {"TARGETS", "TIMESTAMP", "MULTIPLE", "SAVE_TARGETS"} else b""
    return _run(["xclip", "-selection", "clipboard", "-o", "-t", target]).stdout


def write_clipboard(data: bytes) -> None:
    # xclip forks a child that serves the selection; it must not inherit our pipes
    process = subprocess.Popen(["xclip", "-selection", "clipboard", "-i"], stdin=subprocess.PIPE,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    process.communicate(data, timeout=2.0)


def paste(text: str) -> bool:
    """Paste text at the cursor; False when it was not attempted (the caller should type)."""
    classes = window_classes()
    if classes & TYPE_ONLY:
        print("no paste key for this terminal, typing instead", file=sys.stderr, flush=True)
        return False
    previous = read_clipboard()
    # previous is None when the clipboard holds an image or files: xclip cannot
    # put it back, and the write below clobbers it regardless, so paste over it
    # instead of falling back to slow character-by-character typing.
    data = text.encode()
    write_clipboard(data)
    key = "ctrl+shift+v" if classes & TERMINALS else "ctrl+v"
    if _run(["xdotool", "key", "--clearmodifiers", key]).returncode != 0:
        print("paste key failed, typing instead", file=sys.stderr, flush=True)
        return False
    if previous:
        threading.Timer(RESTORE_AFTER_SEC, _restore, (previous, data)).start()
    return True


def _restore(previous: bytes, pasted: bytes) -> None:
    try:
        if read_clipboard() == pasted:  # skip if the user copied something meanwhile
            write_clipboard(previous)
    except Exception as error:
        print(f"clipboard restore failed: {error!r}", file=sys.stderr, flush=True)


def type_keys(text: str) -> None:
    subprocess.run(["xdotool", "type", "--clearmodifiers", "--delay", "1", "--", text], timeout=60, check=False)


def insert(text: str, method: str = "paste") -> str:
    """Insert text with `method` (paste or type); returns the method that was used."""
    if method == "paste":
        try:
            if paste(text):
                return "paste"
        except Exception as error:
            print(f"paste failed, typing instead: {error!r}", file=sys.stderr, flush=True)
    type_keys(text)
    return "type"
