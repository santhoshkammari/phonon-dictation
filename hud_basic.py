"""Tiny status pill for phonon-dictation — just enough to know it's alive.

A dark capsule at the top-centre of the screen: a colored dot + one short
line of text. States:

    listening    red dot    "Listening…"
    working      amber dot  "Transcribing…"
    done         green dot  "Done"        (auto-hides after ~1.2 s)
    error        red dot    "Failed"      (auto-hides after ~1.5 s)

Click-through, always on top, never takes focus. Qt must run on the calling
thread (dictate.py makes the main thread the Qt thread). All cross-thread
updates go through plain attribute sets + a QTimer, so there are no signals.
"""
from __future__ import annotations

import sys

from PyQt5.QtCore import QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QPainter
from PyQt5.QtWidgets import QApplication, QWidget, QDesktopWidget

WINDOW_W = 170
WINDOW_H = 40
# Below the top bar strip. At the very top edge the pill overlaps a hidden
# GNOME top bar (hidetopbar and friends), which then stays revealed with the
# focused window's name sitting over the pill.
TOP_OFFSET = 60

_STYLES = {
    "listening": ("Listening…", QColor(255, 69, 58)),
    "working": ("Transcribing…", QColor(255, 214, 10)),
    "done": ("Done", QColor(48, 209, 88)),
    "error": ("Failed", QColor(255, 69, 58)),
}


class MiniHud(QWidget):
    """Polling design: workers only set `_pending_state`; the Qt timer applies
    it, so no Qt call ever happens off the Qt thread."""

    def __init__(self):
        super().__init__()
        # X11BypassWindowManagerHint keeps the pill out of the window manager:
        # without it GNOME registers it as a window, pops the dash open on F9
        # and the paste lands in the dash instead of the field being dictated.
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                            | Qt.Tool | Qt.WindowDoesNotAcceptFocus
                            | Qt.X11BypassWindowManagerHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFixedSize(WINDOW_W, WINDOW_H)
        self.setWindowTitle("Dictation")
        self._state = None          # what is shown now (Qt-thread only)
        self._pending_state = None  # set from any thread
        self._hide_deadline = None
        self.reposition()
        self.hide()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._apply)
        self._timer.start(120)

    # ---------------------------------------------------- thread-safe API
    def set_state(self, state: str):
        if state in _STYLES:
            self._pending_state = state

    def _apply(self):
        import time
        now = time.monotonic()
        pending, self._pending_state = self._pending_state, None
        if pending is not None:
            self._state = pending
            self.reposition()
            self.show()
            self._hide_deadline = (now + 1.2) if pending == "done" else \
                                   (now + 1.5) if pending == "error" else None
            self.update()
        elif self._hide_deadline is not None and now >= self._hide_deadline:
            self._hide_deadline = None
            self._state = None
            self.hide()

    def reposition(self):
        geom = QApplication.desktop().screenGeometry()
        try:
            from PyQt5.QtGui import QCursor
            screen = QApplication.screenAt(QCursor.pos())
            if screen is not None:
                geom = screen.geometry()
        except Exception:
            pass
        self.move(geom.x() + (geom.width() - WINDOW_W) // 2, geom.y() + TOP_OFFSET)

    # ------------------------------------------------------------- paint
    def paintEvent(self, _event):
        if self._state is None:
            return
        text, color = _STYLES[self._state]
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        # dark rounded pill
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(28, 28, 30, 235))
        p.drawRoundedRect(QRectF(0, 0, WINDOW_W, WINDOW_H), WINDOW_H / 2.0, WINDOW_H / 2.0)
        # dot
        p.setBrush(color)
        p.drawEllipse(QRectF(16, WINDOW_H / 2 - 6, 12, 12))
        # text
        p.setPen(QColor(240, 240, 245))
        p.setFont(QFont("Sans", 10))
        p.drawText(QRectF(36, 0, WINDOW_W - 44, WINDOW_H), Qt.AlignVCenter | Qt.AlignLeft, text)


def make_hud(enabled: bool):
    """A MiniHud if PyQt5 + a working display are available, else None."""
    if not enabled:
        return None
    try:
        QApplication.instance() or QApplication(sys.argv)
        return MiniHud()
    except Exception as e:  # no DISPLAY (headless), no PyQt5, ...
        print(f"basic HUD disabled: {e}", file=sys.stderr, flush=True)
        return None
