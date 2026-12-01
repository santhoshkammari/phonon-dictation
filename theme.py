"""OpenChamber design tokens, adapted for Qt.

assets/openchamber-tokens.css is a copy of the OpenChamber theme tokens. Qt
stylesheets have no CSS variables, so the stylesheet below is written against
the token names and resolved from that file at import time. Only the dark
values are used: the app is a dark desktop surface.
"""
from __future__ import annotations

from pathlib import Path
import re

REPO_DIRECTORY = Path(__file__).resolve().parent
TOKENS_PATH = REPO_DIRECTORY / "assets" / "openchamber-tokens.css"

FALLBACK_TOKENS = {
    "font-body": '"Fixel Text", "Cantarell", "Noto Sans", sans-serif',
    "font-mono": '"Cascadia Mono", "DejaVu Sans Mono", monospace',
    "bg-base": "#120f0e",
    "bg-raised": "#171616",
    "bg-surface": "#1b1918",
    "bg-inset": "#0e0c0b",
    "bg-hover": "#221f1e",
    "bg-card": "#161413",
    "text-primary": "#ebe7dd",
    "text-secondary": "#dbd7cc",
    "text-tertiary": "#9a978d",
    "text-muted": "#77746c",
    "text-inverse": "#120f0e",
    "accent": "#da7c47",
    "accent-dim": "#b8653a",
    "accent-bright": "#eb8c57",
    "cta-bg": "#322017",
    "cta-bg-hover": "#3e271b",
    "cta-border": "#da7c4733",
    "cta-text": "#eb8c57",
    "green": "#76ad4f",
    "warning": "#c67f13",
    "error": "#da5b4a",
    "info": "#479fe6",
    "border": "#dbd7cc14",
    "border-strong": "#dbd7cc24",
    "border-dim": "#dbd7cc0a",
    "border-accent": "#da7c474d",
}

_HEX_WITH_ALPHA = re.compile(r"^#([0-9a-fA-F]{6})([0-9a-fA-F]{2})$")
_VARIABLE = re.compile(r"var\(--([a-z0-9-]+)\)")


def load_tokens(path: Path = TOKENS_PATH) -> dict[str, str]:
    tokens = dict(FALLBACK_TOKENS)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return tokens
    # The first :root block is the dark theme; the light one is inside a media query.
    match = re.search(r":root\s*\{(.*?)\}", text, re.S)
    if match is None:
        return tokens
    for name, value in re.findall(r"--([a-z0-9-]+)\s*:\s*([^;]+);", match.group(1)):
        tokens[name.strip()] = value.strip()
    return tokens


TOKENS = load_tokens()


def _selection_token() -> str:
    """OpenChamber's ::selection colour, converted for Qt's #AARRGGBB order."""
    try:
        text = TOKENS_PATH.read_text(encoding="utf-8")
    except OSError:
        return "#40cf6a44"
    match = re.search(r"::selection\s*\{\s*background\s*:\s*([^;}\s]+)", text)
    return to_qt(match.group(1)) if match else "#40cf6a44"


def to_qt(value: str) -> str:
    """CSS writes #RRGGBBAA; Qt stylesheets read #AARRGGBB."""
    match = _HEX_WITH_ALPHA.match(value.strip())
    if match is None:
        return value.strip()
    return "#" + match.group(2) + match.group(1)


def color(name: str) -> str:
    return to_qt(TOKENS[name])


SELECTION = _selection_token()


def _resolve(stylesheet: str) -> str:
    def replace(match: re.Match) -> str:
        value = TOKENS.get(match.group(1))
        return to_qt(value) if value is not None else match.group(0)

    return _VARIABLE.sub(replace, stylesheet)


_QSS = """
QWidget {
    background: var(--bg-base);
    color: var(--text-secondary);
    font-family: var(--font-body);
    font-size: 13px;
}
QLabel { background: transparent; }
QWidget#root { background: var(--bg-base); }
QWidget#sidebar { background: var(--bg-card); border-right: 1px solid var(--border); }

QLabel#brand {
    color: var(--text-primary);
    font-size: 20px;
    font-weight: 600;
    letter-spacing: -0.5px;
}
QLabel#brandSub {
    color: var(--accent);
    font-family: var(--font-mono);
    font-size: 9px;
    font-weight: 500;
    letter-spacing: 2.4px;
}
QLabel#eyebrow {
    color: var(--text-tertiary);
    font-family: var(--font-mono);
    font-size: 10px;
    font-weight: 500;
    letter-spacing: 2px;
}
QLabel#pageTitle {
    color: var(--text-primary);
    font-size: 25px;
    font-weight: 600;
    letter-spacing: -0.6px;
}
QLabel#muted { color: var(--text-tertiary); }
QLabel#cardTitle { color: var(--text-primary); font-size: 14px; font-weight: 600; }
QLabel#engineLabel { color: var(--text-primary); font-size: 13px; font-weight: 600; }

QFrame#card {
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: 12px;
}
QFrame#engineCard {
    background: var(--bg-surface);
    border: 1px solid var(--border);
    border-radius: 10px;
}

QPushButton {
    background: var(--bg-surface);
    color: var(--text-secondary);
    border: 1px solid var(--border-strong);
    border-radius: 9px;
    padding: 6px 12px;
    font-weight: 500;
}
QPushButton:hover { background: var(--bg-hover); color: var(--text-primary); }
QPushButton:pressed { background: var(--bg-inset); }
QPushButton:disabled {
    color: var(--text-muted);
    background: var(--bg-card);
    border-color: var(--border-dim);
}

QPushButton#navButton {
    text-align: left;
    padding: 8px 12px;
    border: none;
    border-left: 2px solid transparent;
    border-radius: 6px;
    color: var(--text-tertiary);
    background: transparent;
    font-weight: 500;
}
QPushButton#navButton:hover {
    background: var(--bg-hover);
    color: var(--text-secondary);
}
QPushButton#navButton:checked {
    background: var(--bg-surface);
    color: var(--text-primary);
    border-left: 2px solid var(--accent);
}

QPushButton#primary {
    background: var(--cta-bg);
    color: var(--cta-text);
    border: 1px solid var(--cta-border);
    font-weight: 600;
}
QPushButton#primary:hover {
    background: var(--cta-bg-hover);
    color: var(--accent-bright);
}
QPushButton#primary:disabled {
    background: var(--bg-surface);
    color: var(--text-muted);
    border-color: var(--border-dim);
}

QPushButton#ghost {
    background: var(--bg-surface);
    color: var(--text-secondary);
    border: 1px solid var(--border-strong);
}
QPushButton#ghost:hover { background: var(--bg-hover); color: var(--text-primary); }

QPushButton#danger {
    background: transparent;
    color: var(--error);
    border: 1px solid var(--border-strong);
}
QPushButton#danger:hover { background: var(--bg-hover); border-color: var(--border-accent); }
QPushButton#danger:disabled { color: var(--text-muted); border-color: var(--border-dim); }

QLineEdit {
    background: var(--bg-inset);
    color: var(--text-primary);
    border: 1px solid var(--border-strong);
    border-radius: 8px;
    padding: 8px 11px;
    selection-background-color: var(--selection);
}
QLineEdit:focus { border-color: var(--border-accent); }
QLineEdit::placeholder { color: var(--text-muted); }

QListWidget {
    background: var(--bg-inset);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 4px;
    outline: 0;
}
QListWidget::item { border: none; }

QPlainTextEdit {
    background: var(--bg-inset);
    color: var(--text-secondary);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px;
    selection-background-color: var(--selection);
}

QComboBox, QSpinBox, QDoubleSpinBox {
    background: var(--bg-inset);
    color: var(--text-primary);
    border: 1px solid var(--border-strong);
    border-radius: 8px;
    padding: 6px 9px;
    min-height: 18px;
}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: var(--border-accent); }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView {
    background: var(--bg-raised);
    color: var(--text-primary);
    border: 1px solid var(--border-strong);
    border-radius: 8px;
    padding: 4px;
    selection-background-color: var(--bg-hover);
    selection-color: var(--text-primary);
    outline: 0;
}

QCheckBox { spacing: 8px; color: var(--text-secondary); background: transparent; }
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid var(--border-strong);
    border-radius: 4px;
    background: var(--bg-inset);
}
QCheckBox::indicator:hover { border-color: var(--border-accent); }
QCheckBox::indicator:checked {
    background: var(--accent);
    border-color: var(--accent);
    image: url(__CHECK_ICON__);
}

QScrollArea { background: transparent; border: none; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: var(--bg-hover); min-height: 28px; border-radius: 5px; }
QScrollBar::handle:vertical:hover { background: var(--border-strong); }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: var(--bg-hover); min-width: 28px; border-radius: 5px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }

QStatusBar {
    background: var(--bg-card);
    color: var(--text-muted);
    border-top: 1px solid var(--border);
}
QStatusBar::item { border: none; }
QSplitter::handle { background: var(--bg-base); }
QToolTip {
    background: var(--bg-raised);
    color: var(--text-primary);
    border: 1px solid var(--border-strong);
    padding: 5px;
}
"""

STYLESHEET = _resolve(_QSS.replace("var(--selection)", SELECTION)).replace(
    "__CHECK_ICON__", '"' + str(REPO_DIRECTORY / "assets" / "check.svg") + '"'
)
