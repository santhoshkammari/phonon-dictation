#!/usr/bin/env python3
"""Phonon Dictation desktop app.

A front end for the existing local engine: searchable history, settings,
engine control and logs. It reads the same transcript folder the engine
writes, and starts the same start.sh with the flags dictate.py already
accepts. Dictation and decoding are untouched.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import os
from pathlib import Path
import re
import sys
import time

from PyQt5.QtCore import QRect, QSize, Qt, QTimer, QUrl
from PyQt5.QtGui import (QColor, QDesktopServices, QFont, QIcon, QKeySequence,
                         QPainter, QPalette, QPixmap)
from PyQt5.QtWidgets import (
    QAbstractItemView, QAbstractSpinBox, QApplication, QButtonGroup, QCheckBox,
    QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QKeySequenceEdit, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QShortcut, QSpinBox,
    QSplitter,
    QStackedWidget, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

import hotkey
from app_settings import AppSettings
from speech_models import MODELS
from engine_control import EngineController, EngineState, autostart_path
from theme import SELECTION, STYLESHEET, color as theme_color
from transcripts import (
    clear_transcripts,
    delete_transcript,
    list_transcripts,
    transcript_directory,
)

STYLE = STYLESHEET

APP_VERSION = "2.1.1"
RETENTION_DAYS = 2
REPO_DIRECTORY = Path(__file__).resolve().parent
PROJECT_URL = "https://github.com/santhoshkammari/phonon-dictation"
HEX_URL = "https://github.com/anomalyco/hex"

ANSI_PATTERN = re.compile(r"\x1b\[[0-9;]*m")


def qt_hotkey_text(canonical: str) -> str:
    """Canonical text -> Qt portable text ('super+comma' -> 'Meta+Comma')."""
    canonical = hotkey.normalise(canonical)
    *modifiers, key = canonical.split("+")
    names = [{"super": "Meta"}.get(name, name.capitalize()) for name in modifiers]
    names.append(hotkey.key_label(key))
    return "+".join(names)


def canonical_hotkey(qt_text: str) -> str:
    """Qt portable text -> canonical text. Raises ValueError when unusable."""
    if "," in qt_text:
        raise ValueError("a sequence of keys is not a dictation shortcut")
    return hotkey.normalise(qt_text)


def local_time(value: datetime) -> datetime:
    return value.astimezone()


def day_text(value: datetime) -> str:
    moment = local_time(value)
    today = datetime.now().date()
    if moment.date() == today:
        return "Today"
    if moment.date() == today - timedelta(days=1):
        return "Yesterday"
    return moment.strftime("%a %d %b %Y")


def clock_text(value: datetime) -> str:
    return local_time(value).strftime("%H:%M")


def preview_text(text: str, limit: int = 150) -> str:
    flattened = " ".join(text.split())
    if len(flattened) <= limit:
        return flattened
    return flattened[:limit - 1].rstrip() + "…"


def strip_ansi(text: str) -> str:
    return ANSI_PATTERN.sub("", text)


def app_icon() -> QIcon:
    for size in (256, 512, 128):
        asset = REPO_DIRECTORY / "assets" / f"phonon-{size}.png"
        if asset.exists():
            return QIcon(str(asset))
    pixmap = QPixmap(128, 128)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(theme_color("bg-card")))
    painter.drawRoundedRect(4, 4, 120, 120, 28, 28)
    painter.setBrush(QColor(theme_color("accent")))
    for x, y, width, height in ((26, 44, 12, 40), (43, 32, 12, 64), (60, 22, 12, 84),
                                (77, 36, 12, 56), (94, 48, 12, 32)):
        painter.drawRoundedRect(x, y, width, height, 6, 6)
    painter.end()
    return QIcon(pixmap)


class Section(QFrame):
    """A titled card used by the settings page."""

    def __init__(self, title: str, description: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(6)
        heading = QLabel(title)
        heading.setObjectName("cardTitle")
        layout.addWidget(heading)
        if description:
            note = QLabel(description)
            note.setObjectName("muted")
            note.setWordWrap(True)
            layout.addWidget(note)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 12, 0, 0)
        self.body.setSpacing(10)
        layout.addLayout(self.body)


class TranscriptDelegate(QStyledItemDelegate):
    """A two-line row drawn from the theme tokens; shadcn-style quiet list."""

    def paint(self, painter: QPainter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        row = option.rect.adjusted(4, 3, -4, -3)
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)

        if selected:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(SELECTION))
            painter.drawRoundedRect(row, 8, 8)
        elif hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(theme_color("bg-hover")))
            painter.drawRoundedRect(row, 8, 8)

        entry = index.data(Qt.UserRole + 1)
        if entry is None:
            painter.setFont(QFont(option.font))
            painter.setPen(QColor(theme_color("text-muted")))
            painter.drawText(row.adjusted(14, 0, -14, 0),
                             Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap,
                             index.data(Qt.DisplayRole) or "")
            painter.restore()
            return

        inner = row.adjusted(12, 8, -12, -8)
        meta_rect = QRect(inner.left(), inner.top(), inner.width(), 18)
        preview_rect = QRect(inner.left(), inner.top() + 20, inner.width(), 20)

        meta_font = QFont(option.font)
        meta_font.setPointSizeF(max(7.5, option.font.pointSizeF() - 2.5))
        painter.setFont(meta_font)
        painter.setPen(QColor(theme_color("text-tertiary")))
        meta = (f"{day_text(entry.created_at)}  ·  {clock_text(entry.created_at)}"
                f"  ·  {entry.words} words")
        painter.drawText(meta_rect, Qt.AlignLeft | Qt.AlignVCenter, meta)

        painter.setFont(QFont(option.font))
        painter.setPen(QColor(theme_color("text-primary") if selected
                              else theme_color("text-secondary")))
        preview = painter.fontMetrics().elidedText(
            preview_text(entry.text, 400), Qt.ElideRight, preview_rect.width()
        )
        painter.drawText(preview_rect, Qt.AlignLeft | Qt.AlignVCenter, preview)

        if selected:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(theme_color("accent")))
            painter.drawRoundedRect(QRect(row.left() + 4, row.top() + 14, 2,
                                          row.height() - 28), 1, 1)
        painter.restore()

    def sizeHint(self, option, index):
        return QSize(0, 64)


class HistoryPage(QWidget):
    """Searchable view over the transcript folder the engine already writes."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.entries = []
        self.shown = []
        self.hotkey_text = hotkey.label(hotkey.DEFAULT)
        self._build()
        self.refresh()

    # ----------------------------------------------------------- structure
    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 26, 28, 22)
        outer.setSpacing(16)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        eyebrow = QLabel("LIBRARY")
        eyebrow.setObjectName("eyebrow")
        title = QLabel("History")
        title.setObjectName("pageTitle")
        self.count_label = QLabel("")
        self.count_label.setObjectName("muted")
        titles.addWidget(eyebrow)
        titles.addWidget(title)
        titles.addWidget(self.count_label)
        header.addLayout(titles)
        header.addStretch(1)
        self.export_button = QPushButton("Export all…")
        self.export_button.setObjectName("ghost")
        self.export_button.clicked.connect(self.export_all)
        header.addWidget(self.export_button)
        outer.addLayout(header)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search dictations by text or date…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _text: self.apply_filter())
        outer.addWidget(self.search)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(14)
        outer.addWidget(splitter, 1)

        self.list = QListWidget()
        self.list.setObjectName("transcriptList")
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setMouseTracking(True)
        self.list.setItemDelegate(TranscriptDelegate(self.list))
        self.list.currentItemChanged.connect(self._selection_changed)
        self.list.itemDoubleClicked.connect(lambda _item: self.copy_selected())
        splitter.addWidget(self.list)

        detail = QFrame()
        detail.setObjectName("card")
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(18, 16, 18, 16)
        detail_layout.setSpacing(10)

        meta_row = QHBoxLayout()
        meta_text = QVBoxLayout()
        meta_text.setSpacing(2)
        self.meta_title = QLabel("Transcript")
        self.meta_title.setObjectName("cardTitle")
        self.meta_line = QLabel("No dictation selected")
        self.meta_line.setObjectName("muted")
        meta_text.addWidget(self.meta_title)
        meta_text.addWidget(self.meta_line)
        meta_row.addLayout(meta_text)
        meta_row.addStretch(1)
        self.copy_button = QPushButton("Copy")
        self.copy_button.setObjectName("primary")
        self.copy_button.clicked.connect(self.copy_selected)
        self.delete_button = QPushButton("Delete")
        self.delete_button.setObjectName("danger")
        self.delete_button.clicked.connect(self.delete_selected)
        meta_row.addWidget(self.copy_button)
        meta_row.addWidget(self.delete_button)
        detail_layout.addLayout(meta_row)

        self.text = QPlainTextEdit()
        self.text.setObjectName("detailText")
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.text.setPlaceholderText("Select a dictation on the left to read it here.")
        detail_layout.addWidget(self.text, 1)

        splitter.addWidget(detail)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([380, 560])

        self._update_actions(None)

    # --------------------------------------------------------------- data
    def refresh(self):
        selection = self.selected_entry()
        selected_path = selection.path if selection is not None else None
        scroll = self.list.verticalScrollBar().value()

        self.entries = list_transcripts(transcript_directory())
        self.apply_filter(selected_path=selected_path, scroll=scroll)
        words = sum(entry.words for entry in self.entries)
        plural = "" if len(self.entries) == 1 else "s"
        self.count_label.setText(f"{len(self.entries)} dictation{plural} · {words:,} words")

    def apply_filter(self, selected_path: Path | None = None, scroll: int | None = None):
        if selected_path is None:
            selection = self.selected_entry()
            selected_path = selection.path if selection is not None else None
        needle = self.search.text().strip().casefold()
        if needle:
            self.shown = [
                entry for entry in self.entries
                if needle in entry.text.casefold()
                or needle in day_text(entry.created_at).casefold()
                or needle in clock_text(entry.created_at).casefold()
                or needle in entry.created_at.astimezone().strftime("%Y-%m-%d").casefold()
            ]
        else:
            self.shown = list(self.entries)

        self.list.blockSignals(True)
        self.list.clear()
        selected_item = None
        for entry in self.shown:
            item = QListWidgetItem(
                f"{day_text(entry.created_at)} · {clock_text(entry.created_at)}"
                f"   ·   {entry.words} words\n{preview_text(entry.text)}"
            )
            item.setData(Qt.UserRole, str(entry.path))
            item.setData(Qt.UserRole + 1, entry)
            item.setSizeHint(QSize(0, 64))
            item.setToolTip(entry.text[:800])
            self.list.addItem(item)
            if selected_path is not None and entry.path == selected_path:
                selected_item = item
        if selected_item is None and self.shown:
            selected_item = self.list.item(0)
        if selected_item is not None:
            self.list.setCurrentItem(selected_item)
        if not self.shown:
            placeholder = QListWidgetItem(
                "No dictations match your search." if needle
                else f"No dictations yet — hold {self.hotkey_text} in any app and speak."
            )
            placeholder.setFlags(Qt.NoItemFlags)
            placeholder.setSizeHint(QSize(0, 76))
            self.list.addItem(placeholder)
        self.list.blockSignals(False)

        if scroll is not None:
            self.list.verticalScrollBar().setValue(scroll)
        self._selection_changed(self.list.currentItem(), None)

    def selected_entry(self):
        item = self.list.currentItem()
        if item is None:
            return None
        stored_path = item.data(Qt.UserRole)
        if not stored_path:
            return None
        path = Path(stored_path)
        return next((entry for entry in self.entries if entry.path == path), None)

    def _selection_changed(self, current, _previous):
        entry = self.selected_entry() if current is not None else None
        if entry is None:
            self.meta_line.setText("No dictation selected" if not self.shown
                                   else "Select a dictation to read it")
            self.text.setPlainText("")
            self._update_actions(None)
            return
        self.meta_line.setText(
            f"{day_text(entry.created_at)} {clock_text(entry.created_at)}"
            f"  ·  {entry.words:,} words  ·  {entry.characters:,} characters"
        )
        self.text.setPlainText(entry.text)
        self._update_actions(entry)

    def _update_actions(self, entry):
        has_entry = entry is not None
        self.copy_button.setEnabled(has_entry)
        self.delete_button.setEnabled(has_entry)

    # ------------------------------------------------------------ actions
    def copy_selected(self):
        entry = self.selected_entry()
        if entry is None:
            return
        QApplication.clipboard().setText(entry.text)
        self.copy_button.setText("Copied")
        QTimer.singleShot(1400, lambda: self.copy_button.setText("Copy"))
        self.status("Copied the transcript to the clipboard")

    def delete_selected(self):
        entry = self.selected_entry()
        if entry is None:
            return
        answer = QMessageBox.question(
            self, "Delete dictation",
            "Delete this dictation? This removes the saved file, not just the view.",
            QMessageBox.Cancel | QMessageBox.Yes, QMessageBox.Cancel,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            delete_transcript(entry.path, transcript_directory())
        except OSError as error:
            QMessageBox.warning(self, "Could not delete", str(error))
            return
        self.status("Dictation deleted")
        self.refresh()
        self.changed()

    def export_all(self):
        if not self.entries:
            QMessageBox.information(self, "Nothing to export", "There are no saved dictations yet.")
            return
        default_name = Path.home() / f"phonon-dictations-{datetime.now():%Y-%m-%d}.txt"
        path, _filter = QFileDialog.getSaveFileName(
            self, "Export dictations", str(default_name), "Text files (*.txt);;All files (*)"
        )
        if not path:
            return
        lines = []
        for entry in sorted(self.entries, key=lambda item: item.created_at):
            lines.append(f"[{local_time(entry.created_at):%Y-%m-%d %H:%M}]")
            lines.append(entry.text)
            lines.append("")
        try:
            destination = Path(path)
            destination.write_text("\n".join(lines), encoding="utf-8")
            os.chmod(destination, 0o600)
        except OSError as error:
            QMessageBox.warning(self, "Could not export", str(error))
            return
        self.status(f"Exported {len(self.entries)} dictations")

    def clear_all(self):
        if not self.entries:
            QMessageBox.information(self, "Nothing to clear", "History is already empty.")
            return
        answer = QMessageBox.warning(
            self, "Clear history",
            "Delete every saved dictation?\n\n"
            "This removes the files from the transcript folder. The engine keeps "
            "its current clipboard text until it restarts.",
            QMessageBox.Cancel | QMessageBox.Yes, QMessageBox.Cancel,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            removed = clear_transcripts(transcript_directory())
        except OSError as error:
            QMessageBox.warning(self, "Could not clear history", str(error))
            return
        print(f"cleared {removed} history files", file=sys.stderr, flush=True)
        self.status("History cleared")
        self.refresh()
        self.changed()

    def status(self, message: str):
        window = self.window()
        if isinstance(window, MainWindow):
            window.statusBar().showMessage(message, 4500)

    def changed(self):
        window = self.window()
        if isinstance(window, MainWindow):
            window.refresh_soon()


class SettingsPage(QWidget):
    """Launch options, startup and storage. Values reach the engine as flags."""

    def __init__(self, main: "MainWindow"):
        super().__init__()
        self.main = main
        self._build()
        self.load_from(main.settings)

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 26, 28, 22)
        outer.setSpacing(14)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        eyebrow = QLabel("PREFERENCES")
        eyebrow.setObjectName("eyebrow")
        title = QLabel("Settings")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Applied the next time the app starts the engine. "
                          "Dictation and decoding are unchanged.")
        subtitle.setObjectName("muted")
        subtitle.setWordWrap(True)
        self.saved_label = QLabel("")
        self.saved_label.setObjectName("muted")
        titles.addWidget(eyebrow)
        titles.addWidget(title)
        titles.addWidget(subtitle)
        titles.addWidget(self.saved_label)
        header.addLayout(titles)
        header.addStretch(1)
        save = QPushButton("Save")
        save.setObjectName("primary")
        save.clicked.connect(lambda: self.save(restart=False))
        save_restart = QPushButton("Save and restart engine")
        save_restart.setObjectName("ghost")
        save_restart.clicked.connect(lambda: self.save(restart=True))
        header.addWidget(save, 0, Qt.AlignTop)
        header.addWidget(save_restart, 0, Qt.AlignTop)
        outer.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll, 1)

        container = QWidget()
        container.setObjectName("settingsBody")
        column = QVBoxLayout(container)
        column.setContentsMargins(0, 4, 8, 4)
        column.setSpacing(16)
        scroll.setWidget(container)

        column.addWidget(self._build_dictation_card())
        column.addWidget(self._build_startup_card())
        column.addWidget(self._build_storage_card())
        column.addWidget(self._build_engine_card())
        column.addStretch(1)

    def _build_dictation_card(self) -> Section:
        card = Section(
            "Dictation",
            "The same flags start.sh already understands. Short pauses drive the "
            "background preview decode; long pauses make text final.",
        )
        self.tap_sec = _seconds(0.4, 0.2, 1.5, 0.05)
        self.pause_sec = _seconds(1.0, 0.5, 5.0, 0.1)
        self.fine_pause_sec = _seconds(0.3, 0.1, 2.0, 0.05)
        self.insert = QComboBox()
        self.insert.addItem("Paste through the clipboard (instant)", "paste")
        self.insert.addItem("Type key by key (slow, for odd apps)", "type")
        self.hud = QCheckBox("Show the status pill while dictating")
        self.hotkey_edit = QKeySequenceEdit()
        self.hotkey_edit.setFixedWidth(210)
        reset_hotkey = QPushButton("Default")
        reset_hotkey.setObjectName("ghost")
        reset_hotkey.setToolTip(f"Use the default shortcut ({hotkey.label(hotkey.DEFAULT)})")
        reset_hotkey.clicked.connect(self._reset_hotkey)
        self.hotkey_box = QWidget()
        hotkey_layout = QHBoxLayout(self.hotkey_box)
        hotkey_layout.setContentsMargins(0, 0, 0, 0)
        hotkey_layout.setSpacing(8)
        hotkey_layout.addWidget(self.hotkey_edit)
        hotkey_layout.addWidget(reset_hotkey)
        hotkey_layout.addStretch(1)
        self.device = QSpinBox()
        self.device.setRange(-1, 32)
        self.device.setSpecialValueText("System default")
        self.device.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.device.setFixedWidth(150)
        self.model = QComboBox()
        for model in MODELS:
            self.model.addItem(model.label, model.id)

        rows = (
            ("Speech model", self.model,
             "Downloaded once on first start. Cohere Nano runs on the CPU "
             "through transcribe.cpp."),
            ("Dictation shortcut", self.hotkey_box,
         "Click the field and press any key, with Ctrl, Alt, Shift or Super if you "
         "like. The engine applies it when it next starts."),
        ("Tap threshold", self.tap_sec, "A press shorter than this starts a hands-free session."),
            ("Final pause", self.pause_sec, "Quiet this long closes a window; its text is final."),
            ("Preview pause", self.fine_pause_sec, "Quiet this long triggers a background decode."),
            ("Insert method", self.insert, "Where the text lands at the cursor."),
            ("Status pill", self.hud, "A small overlay under the top bar while you dictate."),
            ("Input device", self.device, "Microphone index; -1 means the system default."),
        )
        for label_text, widget, hint in rows:
            row = QHBoxLayout()
            row.setSpacing(16)
            label = QLabel(label_text)
            label.setFixedWidth(150)
            label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            right = QVBoxLayout()
            right.setSpacing(3)
            right.addWidget(widget, 0, Qt.AlignLeft)
            note = QLabel(hint)
            note.setObjectName("muted")
            note.setWordWrap(True)
            right.addWidget(note)
            row.addWidget(label, 0, Qt.AlignTop)
            row.addLayout(right, 1)
            card.body.addLayout(row)
        self.model.setMinimumWidth(300)
        self.tap_sec.setFixedWidth(120)
        self.pause_sec.setFixedWidth(120)
        self.fine_pause_sec.setFixedWidth(120)
        self.insert.setMinimumWidth(300)
        return card

    def _build_startup_card(self) -> Section:
        card = Section("Startup", "Keep dictation available without opening this app.")
        self.autostart = QCheckBox("Start the dictation engine when I log in")
        self.autostart.setChecked(autostart_path().exists())
        self.autostart.toggled.connect(self._toggle_autostart)
        card.body.addWidget(self.autostart)
        note = QLabel("Writes ~/.config/autostart/phonon-dictation.desktop and runs the same start.sh.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        card.body.addWidget(note)
        return card

    def _build_storage_card(self) -> Section:
        card = Section(
            "Storage",
            f"One place for every dictation: the engine and this app read the same folder, "
            f"kept for {RETENTION_DAYS} days. Nothing is duplicated.",
        )
        self.directory_label = QLabel(str(transcript_directory()))
        self.directory_label.setObjectName("muted")
        self.directory_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.directory_label.setWordWrap(True)
        card.body.addWidget(self.directory_label)

        buttons = QHBoxLayout()
        open_folder = QPushButton("Open folder")
        open_folder.setObjectName("ghost")
        open_folder.clicked.connect(self.open_folder)
        export = QPushButton("Export all…")
        export.setObjectName("ghost")
        export.clicked.connect(lambda: self.main.history_page.export_all())
        clear = QPushButton("Clear history…")
        clear.setObjectName("danger")
        clear.clicked.connect(lambda: self.main.history_page.clear_all())
        buttons.addWidget(open_folder)
        buttons.addWidget(export)
        buttons.addWidget(clear)
        buttons.addStretch(1)
        card.body.addLayout(buttons)
        return card

    def _build_engine_card(self) -> Section:
        card = Section("Engine", "The local Phonon process; the shortcut belongs to it while it runs.")
        self.engine_status = QLabel("Checking…")
        self.engine_status.setWordWrap(True)
        card.body.addWidget(self.engine_status)

        buttons = QHBoxLayout()
        self.start_button = QPushButton("Start engine")
        self.start_button.setObjectName("primary")
        self.start_button.clicked.connect(self.main.start_engine)
        self.stop_button = QPushButton("Stop engine")
        self.stop_button.setObjectName("ghost")
        self.stop_button.clicked.connect(self.main.stop_engine)
        restart = QPushButton("Restart")
        restart.setObjectName("ghost")
        restart.clicked.connect(self.main.restart_engine)
        buttons.addWidget(self.start_button)
        buttons.addWidget(self.stop_button)
        buttons.addWidget(restart)
        buttons.addStretch(1)
        card.body.addLayout(buttons)
        return card

    # --------------------------------------------------------------- state
    def load_from(self, settings: AppSettings):
        self.hotkey_edit.setKeySequence(QKeySequence(qt_hotkey_text(settings.hotkey)))
        model_index = self.model.findData(settings.model)
        self.model.setCurrentIndex(max(0, model_index))
        self.tap_sec.setValue(settings.tap_sec)
        self.pause_sec.setValue(settings.pause_sec)
        self.fine_pause_sec.setValue(settings.fine_pause_sec)
        index = self.insert.findData(settings.insert)
        self.insert.setCurrentIndex(max(0, index))
        self.hud.setChecked(settings.hud)
        self.device.setValue(settings.device if settings.device is not None else -1)

    def collect(self) -> AppSettings:
        device = self.device.value()
        return AppSettings(
            model=self.model.currentData(),
            tap_sec=self.tap_sec.value(),
            pause_sec=self.pause_sec.value(),
            fine_pause_sec=self.fine_pause_sec.value(),
            insert=self.insert.currentData(),
            hud=self.hud.isChecked(),
            device=None if device < 0 else device,
            hotkey=self._hotkey_text() or self.main.settings.hotkey,
        )

    def _hotkey_text(self) -> str | None:
        """The field as canonical text, or None when it cannot be used."""
        qt_text = self.hotkey_edit.keySequence().toString(QKeySequence.PortableText)
        try:
            return canonical_hotkey(qt_text)
        except ValueError:
            return None

    def _reset_hotkey(self):
        self.hotkey_edit.setKeySequence(
            QKeySequence(qt_hotkey_text(hotkey.DEFAULT))
        )

    def pending(self) -> "AppSettings | None":
        """What the page shows now, or None when the shortcut cannot be used."""
        if self._hotkey_text() is None:
            self._warn_about_hotkey()
            return None
        return self.collect()

    def _warn_about_hotkey(self):
        QMessageBox.warning(
            self, "That shortcut cannot be used",
            "Press one key, on its own or with Ctrl, Alt, Shift or Super. "
            "Click the shortcut field and try again.",
        )
        self.hotkey_edit.setFocus()

    def save(self, restart: bool):
        settings = self.pending()
        if settings is None:
            return
        previous = self.main.settings
        shortcut_changed = settings.hotkey != previous.hotkey
        try:
            settings.save()
            if self.autostart.isChecked():
                self.main.controller.write_autostart(settings)
        except OSError as error:
            QMessageBox.warning(self, "Could not save settings", str(error))
            return
        self.main.settings = settings
        self.main.apply_hotkey()
        self.saved_label.setText("Saved — restart the engine to apply")
        QTimer.singleShot(3000, lambda: self.saved_label.setText(""))
        if restart:
            self.main.restart_engine()
        elif shortcut_changed and self.main.controller.status().running:
            # Saving alone cannot move the X11 grab: say which key the engine
            # still holds, so it is obvious why the new one does nothing.
            current = self.main.controller.running_hotkey() or "the old shortcut"
            self.main.statusBar().showMessage(
                f"{hotkey.label(settings.hotkey)} saved — the engine still uses "
                f"{current}; press Restart", 9000
            )
        else:
            self.main.statusBar().showMessage("Settings saved", 3500)

    def _toggle_autostart(self, enabled: bool):
        settings = self.collect()
        try:
            settings.save()
            self.main.settings = settings
            if enabled:
                self.main.controller.write_autostart(settings)
            else:
                self.main.controller.remove_autostart()
        except OSError as error:
            QMessageBox.warning(self, "Could not change startup", str(error))
            self.autostart.blockSignals(True)
            self.autostart.setChecked(not enabled)
            self.autostart.blockSignals(False)
            return
        message = "Engine will start at login" if enabled else "Engine will no longer start at login"
        self.main.statusBar().showMessage(message, 4000)

    def set_engine_state(self, state: EngineState):
        if state.running:
            self.engine_status.setText(
                f"Running (pid {state.pid}) · {state.log_path}"
            )
        else:
            self.engine_status.setText(
                f"Stopped. Start it to give {hotkey.label(self.main.settings.hotkey)} "
                "to dictation."
            )
        self.start_button.setEnabled(not state.running)
        self.stop_button.setEnabled(state.running)

    def open_folder(self):
        directory = transcript_directory()
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))


class LogPage(QWidget):
    def __init__(self, main: "MainWindow"):
        super().__init__()
        self.main = main
        self._build()

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 26, 28, 22)
        outer.setSpacing(14)

        eyebrow = QLabel("DIAGNOSTICS")
        eyebrow.setObjectName("eyebrow")
        outer.addWidget(eyebrow)
        title = QLabel("Engine log")
        title.setObjectName("pageTitle")
        outer.addWidget(title)
        self.path_label = QLabel("")
        self.path_label.setObjectName("muted")
        self.path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.path_label.setWordWrap(True)
        outer.addWidget(self.path_label)

        toolbar = QHBoxLayout()
        refresh = QPushButton("Refresh")
        refresh.setObjectName("ghost")
        refresh.clicked.connect(self.refresh)
        open_log = QPushButton("Open log file")
        open_log.setObjectName("ghost")
        open_log.clicked.connect(self.open_log)
        copy = QPushButton("Copy")
        copy.setObjectName("ghost")
        copy.clicked.connect(self.copy_log)
        toolbar.addWidget(refresh)
        toolbar.addWidget(open_log)
        toolbar.addWidget(copy)
        toolbar.addStretch(1)
        outer.addLayout(toolbar)

        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        font = self.text.font()
        font.setFamily("Monospace")
        font.setPointSize(9)
        self.text.setFont(font)
        outer.addWidget(self.text, 1)

    def refresh(self):
        self.path_label.setText(str(self.main.controller.status().log_path))
        content = strip_ansi(self.main.controller.tail_log(700)).strip()
        display = content or "No engine log yet. Start the engine to create one."
        if display == self.text.toPlainText():
            return
        scrollbar = self.text.verticalScrollBar()
        at_bottom = scrollbar.value() >= scrollbar.maximum() - 4
        self.text.setPlainText(display)
        if at_bottom:
            scrollbar.setValue(scrollbar.maximum())

    def open_log(self):
        path = self.main.controller.status().log_path
        if path.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:
            QMessageBox.information(self, "No log yet",
                                    "The engine has not been started from this app or start.sh yet.")

    def copy_log(self):
        QApplication.clipboard().setText(self.text.toPlainText())
        self.main.statusBar().showMessage("Log copied", 3000)


class AboutPage(QWidget):
    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 26, 28, 22)
        outer.setSpacing(14)

        eyebrow = QLabel("COLOPHON")
        eyebrow.setObjectName("eyebrow")
        outer.addWidget(eyebrow)
        title = QLabel("About")
        title.setObjectName("pageTitle")
        outer.addWidget(title)

        muted_color = theme_color("text-tertiary")
        self.body = QLabel()
        self.body.setWordWrap(True)
        self.body.setOpenExternalLinks(True)
        self.body.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.set_hotkey(hotkey.label(hotkey.DEFAULT))
        outer.addWidget(self.body)
        outer.addStretch(1)

    def set_hotkey(self, shortcut: str):
        muted_color = theme_color("text-tertiary")
        self.body.setText(
            "<p style='font-size:14px;'>Local dictation, with a proper window.</p>"
            f"<p>Hold <b>{shortcut}</b> and speak; release and the words are pasted where "
            f"your cursor is. Tap <b>{shortcut}</b> for a hands-free session, tap again "
            "to finish. <b>Ctrl+Alt+V</b> pastes the latest transcript again. Change the "
            "shortcut in Settings.</p>"
            "<p><b>The engine and decoder are untouched.</b> This app reads the same "
            "transcript folder the engine writes and runs the same start.sh. "
            "Audio never leaves this machine; the model runs locally on your CPU.</p>"
            f"<p style='color:{muted_color};'>History lives in "
            "<span style='font-family:monospace;'>~/.local/share/phonon-dictation/transcripts</span>, "
            "kept for " + str(RETENTION_DAYS) + " days. Settings live in "
            "<span style='font-family:monospace;'>~/.config/phonon-dictation/app.json</span>.</p>"
            "<p>The desktop shape borrows from "
            f"<a href='{HEX_URL}'>Hex</a> (MIT), and the warm charcoal and copper "
            "theme from OpenChamber's design tokens. More about this project on "
            f"<a href='{PROJECT_URL}'>GitHub</a>.</p>"
            f"<p style='color:{muted_color};'>Version {APP_VERSION} · MIT</p>"
        )


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = AppSettings.load()
        self.controller = EngineController(REPO_DIRECTORY)
        self._engine_state: EngineState | None = None
        self._starting = False
        self._start_watch = 0.0
        self._history_signature = None
        self._build()
        self._set_engine_state(self.controller.status())
        self._history_signature = self._signature()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.poll)
        self._timer.start(2000)

    def _build(self):
        self.setWindowTitle("Phonon Dictation")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(900, 620)
        screen = QApplication.primaryScreen()
        if screen is not None:
            geometry = screen.availableGeometry()
            self.resize(min(1120, max(900, geometry.width() - 120)),
                        min(780, max(620, geometry.height() - 120)))
            self.move(geometry.center().x() - self.width() // 2,
                      geometry.center().y() - self.height() // 2)

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        layout.addWidget(self._build_sidebar())

        self.stack = QStackedWidget()
        self.history_page = HistoryPage()
        self.settings_page = SettingsPage(self)
        self.log_page = LogPage(self)
        self.about_page = AboutPage()
        for page in (self.history_page, self.settings_page, self.log_page, self.about_page):
            self.stack.addWidget(page)
        self.stack.currentChanged.connect(self._page_changed)
        layout.addWidget(self.stack, 1)

        self.statusBar().showMessage("Ready", 3000)
        self.shortcut_hint = QLabel()
        self.shortcut_hint.setObjectName("muted")
        hint_box = QWidget()
        hint_layout = QHBoxLayout(hint_box)
        hint_layout.setContentsMargins(0, 0, 14, 0)
        hint_layout.setSpacing(0)
        hint_layout.addWidget(self.shortcut_hint)
        self.statusBar().addPermanentWidget(hint_box)
        self._shortcuts()
        self.apply_hotkey()

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(232)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(16, 22, 16, 18)
        layout.setSpacing(6)

        brand = QLabel("Phonon")
        brand.setObjectName("brand")
        sub = QLabel("LOCAL DICTATION")
        sub.setObjectName("brandSub")
        layout.addWidget(brand)
        layout.addWidget(sub)
        layout.addSpacing(20)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons = []
        for index, label in enumerate(("History", "Settings", "Engine log", "About")):
            button = QPushButton(label)
            button.setObjectName("navButton")
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, page=index: self.stack.setCurrentIndex(page))
            self.nav_group.addButton(button, index)
            self.nav_buttons.append(button)
            layout.addWidget(button)
        self.nav_buttons[0].setChecked(True)
        layout.addStretch(1)

        card = QFrame()
        card.setObjectName("engineCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(12, 12, 12, 12)
        card_layout.setSpacing(6)

        status_row = QHBoxLayout()
        self.status_dot = QLabel()
        self.status_dot.setFixedSize(8, 8)
        self.status_dot.setStyleSheet(
            f"background:{theme_color('text-muted')}; border-radius:4px;"
        )
        self.engine_label = QLabel("Engine stopped")
        self.engine_label.setObjectName("engineLabel")
        status_row.addWidget(self.status_dot)
        status_row.addWidget(self.engine_label)
        status_row.addStretch(1)
        card_layout.addLayout(status_row)

        self.engine_hint = QLabel("Start it to dictate")
        self.engine_hint.setObjectName("muted")
        self.engine_hint.setWordWrap(True)
        card_layout.addWidget(self.engine_hint)

        self.engine_button = QPushButton("Start")
        self.engine_button.setObjectName("ghost")
        self.engine_button.clicked.connect(self.toggle_engine)
        card_layout.addWidget(self.engine_button)
        layout.addWidget(card)
        return sidebar

    def apply_hotkey(self):
        """Keep every hint in step with the saved shortcut."""
        shortcut = hotkey.label(self.settings.hotkey)
        self.shortcut_hint.setText(
            f"{shortcut} holds or taps to dictate   ·   Ctrl+Alt+V pastes the latest"
        )
        self.history_page.hotkey_text = shortcut
        self.about_page.set_hotkey(shortcut)
        self._set_engine_state(self._engine_state or self.controller.status())

    def _shortcuts(self):
        for index in range(4):
            shortcut = QShortcut(QKeySequence(f"Ctrl+{index + 1}"), self)
            shortcut.activated.connect(lambda page=index: self.show_page(page))
        search = QShortcut(QKeySequence("Ctrl+F"), self)
        search.activated.connect(self.focus_search)

    def show_page(self, index: int):
        self.stack.setCurrentIndex(index)
        self.nav_buttons[index].setChecked(True)

    def focus_search(self):
        self.show_page(0)
        self.history_page.search.setFocus()
        self.history_page.search.selectAll()

    def _page_changed(self, index: int):
        if index == 2:
            self.log_page.refresh()
        elif index == 1:
            self.settings_page.set_engine_state(self._engine_state or self.controller.status())
        elif index == 0:
            self.history_page.refresh()

    # ------------------------------------------------------------- engine
    def _settings_applied(self, state: EngineState) -> bool:
        """True when the running engine was launched with the saved flags."""
        if not state.running:
            return True
        argv = getattr(state, "argv", None)
        if not isinstance(argv, list) or not argv:
            return True
        return all(flag in argv for flag in self.settings.engine_args())

    def _set_engine_state(self, state: EngineState):
        self._engine_state = state
        running = state.running
        starting = running and self._starting
        shortcut = hotkey.label(self.settings.hotkey)
        argv = getattr(state, "argv", None)
        engine_shortcut = (self.controller.hotkey_in(argv)
                           if running and isinstance(argv, list) else "")
        stale_shortcut = bool(engine_shortcut) and engine_shortcut != shortcut
        if starting:
            tint, label = theme_color("accent"), "Engine starting"
            hint = f"Loading Phonon-2 — about 45 s. {shortcut} works when this turns green."
            button, enabled = "Starting…", False
        elif stale_shortcut:
            # The engine holds another key: Settings says one thing and the
            # keyboard does another. Name both, so the fix is obvious.
            tint, label = theme_color("accent"), "Engine holds another shortcut"
            hint = (f"It is using {engine_shortcut}. Restart the engine to dictate "
                    f"with {shortcut}.")
            button, enabled = "Stop", True
        elif running:
            tint, label = theme_color("green"), "Engine running"
            hint = f"Hold or tap {shortcut} · pid {state.pid}"
            if not self._settings_applied(state):
                hint += " — restart to apply the other saved settings"
            button, enabled = "Stop", True
        else:
            tint, label = theme_color("text-muted"), "Engine stopped"
            hint = f"Start it to dictate with {shortcut}"
            button, enabled = "Start", True
        self.status_dot.setStyleSheet(f"background:{tint}; border-radius:4px;")
        self.engine_label.setText(label)
        self.engine_hint.setText(hint)
        self.engine_button.setText(button)
        self.engine_button.setEnabled(enabled)
        if hasattr(self, "settings_page"):
            self.settings_page.set_engine_state(state)

    def toggle_engine(self):
        if self._engine_state is not None and self._engine_state.running:
            self.stop_engine()
        else:
            self.start_engine()

    def _pending_settings(self) -> AppSettings | None:
        """The settings shown now, saved first so Start runs what is selected."""
        page = getattr(self, "settings_page", None)
        if page is None:
            return self.settings
        settings = page.pending()
        if settings is None:
            return None
        if settings != self.settings:
            try:
                settings.save()
            except OSError as error:
                QMessageBox.warning(self, "Could not save settings", str(error))
                return None
            self.settings = settings
            self.apply_hotkey()
        return settings

    def start_engine(self):
        settings = self._pending_settings()
        if settings is None:
            return
        self.engine_button.setEnabled(False)
        self.statusBar().showMessage("Starting the engine…")
        QApplication.processEvents()
        ok, message = self.controller.start(settings)
        self._starting = ok
        self._start_watch = time.monotonic()
        if not ok:
            self.engine_button.setEnabled(True)
            QMessageBox.warning(self, "Could not start the engine", message)
        self.statusBar().showMessage(message, 5000)
        QTimer.singleShot(400, self.poll)
        QTimer.singleShot(1800, self._confirm_started)

    def stop_engine(self):
        self.engine_button.setEnabled(False)
        QApplication.processEvents()
        ok, message = self.controller.stop()
        self._starting = False
        self.engine_button.setEnabled(True)
        if not ok:
            QMessageBox.warning(self, "Could not stop the engine", message)
        self.statusBar().showMessage(message, 5000)
        QTimer.singleShot(400, self.poll)

    def restart_engine(self):
        settings = self._pending_settings()
        if settings is None:
            return
        self.engine_button.setEnabled(False)
        self.statusBar().showMessage("Restarting the engine…")
        QApplication.processEvents()
        ok, message = self.controller.restart(settings)
        self._starting = ok
        self._start_watch = time.monotonic()
        if not ok:
            self.engine_button.setEnabled(True)
            QMessageBox.warning(self, "Could not restart the engine", message)
        self.statusBar().showMessage(message, 5000)
        QTimer.singleShot(400, self.poll)
        QTimer.singleShot(1800, self._confirm_started)

    def _confirm_started(self):
        """start.sh returns at once; catch an engine that died on the hotkey grab."""
        state = self.controller.status()
        self._set_engine_state(state)
        if not state.running:
            reason = self.controller.startup_error()
            self.statusBar().showMessage(
                reason or "The engine exited during startup — see Engine log", 12000
            )
            if reason:
                QMessageBox.warning(
                    self, "The shortcut could not be used",
                    f"The engine could not take the dictation shortcut.\n\n{reason}\n\n"
                    "Choose another shortcut in Settings, or close the app that owns "
                    "this one, then start the engine again.",
                )

    # --------------------------------------------------------------- poll
    def _signature(self):
        directory = transcript_directory()
        try:
            files = list(directory.glob("*.txt"))
            newest = max((path.stat().st_mtime_ns for path in files), default=0)
            return (directory.stat().st_mtime_ns, len(files), newest)
        except OSError:
            return None

    def poll(self):
        try:
            state = self.controller.status()
            if state.running and self._starting:
                if self.controller.is_ready():
                    self._starting = False
                    self.statusBar().showMessage(
                        f"Engine ready — hold or tap {hotkey.label(self.settings.hotkey)}", 6000
                    )
                elif time.monotonic() - self._start_watch > 150:
                    self._starting = False
                    self.statusBar().showMessage(
                        "The engine has not reported ready — see Engine log", 9000
                    )
            elif not state.running:
                self._starting = False
            self._set_engine_state(state)
        except Exception as error:  # keep the window usable if /proc is odd
            print(f"engine status failed: {error!r}", file=sys.stderr, flush=True)
        signature = self._signature()
        if signature != self._history_signature:
            self._history_signature = signature
            self.history_page.refresh()
        if self.stack.currentWidget() is self.log_page:
            self.log_page.refresh()

    def refresh_soon(self):
        """Note that the page already refreshed itself, so the poll does not repeat it."""
        self._history_signature = self._signature()


def _seconds(value: float, low: float, high: float, step: float) -> QDoubleSpinBox:
    spin = QDoubleSpinBox()
    spin.setRange(low, high)
    spin.setSingleStep(step)
    spin.setDecimals(2)
    spin.setSuffix(" s")
    spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
    spin.setValue(value)
    return spin


def main() -> int:
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    application = QApplication(sys.argv)
    application.setStyle("Fusion")
    application.setApplicationName("phonon-dictation")
    application.setApplicationDisplayName("Phonon Dictation")
    application.setDesktopFileName("phonon-dictation")
    application.setWindowIcon(app_icon())
    palette = application.palette()
    palette.setColor(QPalette.Link, QColor(theme_color("accent")))
    palette.setColor(QPalette.LinkVisited, QColor(theme_color("accent-dim")))
    palette.setColor(QPalette.Highlight, QColor(SELECTION))
    palette.setColor(QPalette.HighlightedText, QColor(theme_color("text-primary")))
    application.setPalette(palette)
    application.setStyleSheet(STYLE)
    window = MainWindow()
    window.show()
    return application.exec_()


if __name__ == "__main__":
    sys.exit(main())
