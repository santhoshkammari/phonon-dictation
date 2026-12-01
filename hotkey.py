"""The dictation shortcut: one canonical text form, shared by the app and engine.

Canonical form is lower case, modifiers first and in a fixed order:

    "ctrl+space"   "f9"   "alt+shift+d"   "super+period"

Both the desktop app (which turns a Qt key sequence into this) and the engine
(which turns it into an X11 grab) use this module, so they cannot drift.
"""
from __future__ import annotations

MODIFIERS = ("ctrl", "alt", "shift", "super")

_MODIFIER_ALIASES = {
    "ctrl": "ctrl", "control": "ctrl",
    "alt": "alt", "option": "alt", "opt": "alt",
    "shift": "shift",
    "super": "super", "meta": "super", "win": "super", "windows": "super",
    "cmd": "super", "command": "super",
}

# canonical name -> X11 keysym name
_KEYS = {
    "space": "space", "tab": "Tab", "return": "Return", "escape": "Escape",
    "backspace": "BackSpace", "delete": "Delete", "insert": "Insert",
    "home": "Home", "end": "End", "prior": "Prior", "next": "Next",
    "left": "Left", "right": "Right", "up": "Up", "down": "Down",
    "menu": "Menu", "pause": "Pause", "print": "Print",
    "scroll_lock": "Scroll_Lock", "caps_lock": "Caps_Lock", "num_lock": "Num_Lock",
    "comma": "comma", "period": "period", "slash": "slash",
    "semicolon": "semicolon", "apostrophe": "apostrophe", "grave": "grave",
    "minus": "minus", "equal": "equal", "bracketleft": "bracketleft",
    "bracketright": "bracketright", "backslash": "backslash",
}

_KEY_ALIASES = {
    "enter": "return", "esc": "escape", "del": "delete", "ins": "insert",
    "pageup": "prior", "pgup": "prior", "pagedown": "next", "pgdn": "next",
    "printscreen": "print", "prtsc": "print",
    "scrolllock": "scroll_lock", "capslock": "caps_lock", "numlock": "num_lock",
    ",": "comma", ".": "period", "/": "slash", ";": "semicolon",
    "'": "apostrophe", "`": "grave", "-": "minus", "=": "equal",
    "[": "bracketleft", "]": "bracketright", "\\": "backslash",
}

_LABELS = {
    "space": "Space", "tab": "Tab", "return": "Enter", "escape": "Esc",
    "backspace": "Backspace", "delete": "Delete", "insert": "Insert",
    "home": "Home", "end": "End", "prior": "PageUp", "next": "PageDown",
    "left": "Left", "right": "Right", "up": "Up", "down": "Down",
    "comma": "Comma", "period": "Period", "slash": "Slash",
    "semicolon": "Semicolon", "apostrophe": "Apostrophe", "grave": "Grave",
    "minus": "Minus", "equal": "Equal", "bracketleft": "[",
    "bracketright": "]", "backslash": "Backslash", "menu": "Menu",
    "pause": "Pause", "print": "Print", "scroll_lock": "ScrollLock",
    "caps_lock": "CapsLock", "num_lock": "NumLock",
}

DEFAULT = "ctrl+space"


def _key(token: str) -> str:
    """One key token (already lower case) -> canonical key name."""
    if token in _KEYS:
        return token
    if token in _KEY_ALIASES:
        return _KEY_ALIASES[token]
    if len(token) == 1 and token.isalnum():
        return token
    if token.startswith("f") and token[1:].isdigit() and 1 <= int(token[1:]) <= 24:
        return token
    raise ValueError(f"unknown key: {token!r}")


def normalise(text: str) -> str:
    """'Ctrl + Space' -> 'ctrl+space'. Raises ValueError for anything else."""
    parts = [part.strip().lower() for part in str(text).split("+") if part.strip()]
    if not parts:
        raise ValueError("empty shortcut")
    modifiers = []
    for part in parts[:-1]:
        modifier = _MODIFIER_ALIASES.get(part)
        if modifier is None:
            raise ValueError(f"unknown modifier: {part!r}")
        if modifier not in modifiers:
            modifiers.append(modifier)
    key = _key(parts[-1])
    ordered = [name for name in MODIFIERS if name in modifiers]
    return "+".join(ordered + [key])


def split(text: str) -> tuple[tuple[str, ...], str]:
    """Canonical text -> (modifier names, X11 keysym name)."""
    canonical = normalise(text)
    *modifiers, key = canonical.split("+")
    return tuple(modifiers), _KEYS.get(key, key.upper() if len(key) > 1 else key)


def key_label(key: str) -> str:
    """Canonical key name -> the way a person writes it ('space' -> 'Space')."""
    if key in _LABELS:
        return _LABELS[key]
    if key.startswith("f") and key[1:].isdigit():
        return key.upper()
    return key.upper()


def label(text: str) -> str:
    """'ctrl+space' -> 'Ctrl+Space' for menus and hints."""
    canonical = normalise(text)
    *modifiers, key = canonical.split("+")
    names = [name.capitalize() for name in modifiers]
    names.append(key_label(key))
    return "+".join(names)
