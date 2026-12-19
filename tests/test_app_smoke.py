import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtGui import QKeySequence  # noqa: E402
from PyQt5.QtWidgets import QApplication, QMessageBox  # noqa: E402

import app  # noqa: E402
from transcripts import save_transcript, transcript_directory  # noqa: E402


class AppSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        cls.application.setStyleSheet(app.STYLE)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.patch = mock.patch.dict(os.environ, {
            "XDG_DATA_HOME": str(self.root / "data"),
            "XDG_CONFIG_HOME": str(self.root / "config"),
            "XDG_CACHE_HOME": str(self.root / "cache"),
        })
        self.patch.start()
        directory = transcript_directory()
        self.older = save_transcript(directory, "alpha beta gamma", 2)
        self.newer = save_transcript(directory, "delta epsilon zeta", 2)
        self.window = app.MainWindow()

    def tearDown(self):
        self.window._timer.stop()
        self.window.close()
        self.window.deleteLater()
        self.application.processEvents()
        self.patch.stop()
        self.temporary.cleanup()

    def test_history_starts_with_the_newest_dictation(self):
        page = self.window.history_page

        self.assertEqual(page.list.count(), 2)
        self.assertIn("2 dictations", page.count_label.text())
        self.assertEqual(page.text.toPlainText(), "delta epsilon zeta")

    def test_search_filters_and_no_match_shows_a_placeholder(self):
        page = self.window.history_page

        page.search.setText("alpha")
        self.assertEqual(page.list.count(), 1)
        self.assertEqual(page.text.toPlainText(), "alpha beta gamma")

        page.search.setText("nothing here")
        self.assertEqual(page.list.count(), 1)
        self.assertEqual(page.text.toPlainText(), "")

    def test_copy_puts_the_selected_transcript_on_the_clipboard(self):
        page = self.window.history_page

        page.copy_selected()

        self.assertEqual(QApplication.clipboard().text(), "delta epsilon zeta")

    def test_delete_removes_the_file_and_keeps_latest_consistent(self):
        page = self.window.history_page

        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            page.delete_selected()

        self.assertFalse(self.newer.exists())
        self.assertEqual(page.list.count(), 1)
        self.assertEqual(page.text.toPlainText(), "alpha beta gamma")
        self.assertEqual((transcript_directory() / "latest.txt").read_text().strip(), "alpha beta gamma")

    def test_engine_starting_disables_the_button_until_ready(self):
        window = self.window
        running = mock.Mock(running=True, pid=4242)

        window._starting = True
        window._start_watch = time.monotonic()
        window._set_engine_state(running)

        self.assertEqual(window.engine_label.text(), "Engine starting")
        self.assertEqual(window.engine_button.text(), "Starting…")
        self.assertFalse(window.engine_button.isEnabled())

        window._starting = False
        window._set_engine_state(running)

        self.assertEqual(window.engine_label.text(), "Engine running")
        self.assertEqual(window.engine_button.text(), "Stop")
        self.assertTrue(window.engine_button.isEnabled())

    def test_a_running_engine_with_other_flags_is_called_out(self):
        from pathlib import Path

        from engine_control import EngineState

        window = self.window
        window.settings.hotkey = "f9"
        other = EngineState(True, 4242, Path("/tmp/pid"), Path("/tmp/log"),
                            ["python", "dictate.py", "--model", "phonon-2.5-en",
                             "--hotkey", "ctrl+space"])

        window._set_engine_state(other)

        self.assertIn("another shortcut", window.engine_label.text())
        self.assertIn("Ctrl+Space", window.engine_hint.text())
        self.assertIn("F9", window.engine_hint.text())

        matching = EngineState(True, 4242, Path("/tmp/pid"), Path("/tmp/log"),
                               ["python", "dictate.py", "--hotkey", "f9",
                                "--tap-sec", "0.4", "--pause-sec", "1",
                                "--fine-pause-sec", "0.3", "--insert", "paste",
                                "--hotkey", "f9"])
        window._set_engine_state(matching)
        self.assertEqual(window.engine_label.text(), "Engine running")

    def test_start_runs_the_model_selected_in_settings(self):
        from app_settings import AppSettings

        window = self.window
        page = window.settings_page
        page.model.setCurrentIndex(page.model.findData("cohere-transcribe-2.0-nano"))
        window.controller = mock.Mock()
        window.controller.start.return_value = (True, "engine started")

        window.start_engine()

        started = window.controller.start.call_args[0][0]
        self.assertEqual(started.model, "cohere-transcribe-2.0-nano")
        self.assertEqual(AppSettings.load().model, "cohere-transcribe-2.0-nano")

    def test_restart_runs_the_model_selected_in_settings(self):
        window = self.window
        page = window.settings_page
        page.model.setCurrentIndex(page.model.findData("cohere-transcribe-2.0-nano"))
        window.controller = mock.Mock()
        window.controller.restart.return_value = (True, "engine started")

        window.restart_engine()

        restarted = window.controller.restart.call_args[0][0]
        self.assertEqual(restarted.model, "cohere-transcribe-2.0-nano")

    def test_window_and_icon_load(self):
        self.assertFalse(self.window.windowIcon().isNull())
        self.assertTrue(self.window.windowTitle())

    def test_settings_page_collects_engine_flags(self):
        settings = self.window.settings_page
        self.assertEqual(settings.model.count(), 2)
        settings.model.setCurrentIndex(settings.model.findData("cohere-transcribe-2.0-nano"))
        settings.tap_sec.setValue(0.55)
        settings.hud.setChecked(False)
        settings.device.setValue(2)

        collected = settings.collect()

        self.assertEqual(collected.tap_sec, 0.55)
        self.assertFalse(collected.hud)
        self.assertEqual(collected.device, 2)
        self.assertEqual(collected.hotkey, "ctrl+space")
        self.assertEqual(collected.model, "cohere-transcribe-2.0-nano")
        self.assertIn("cohere-transcribe-2.0-nano", collected.engine_args())

    def test_the_shortcut_is_editable_and_saved(self):
        page = self.window.settings_page
        self.assertEqual(page.hotkey_edit.keySequence().toString(), "Ctrl+Space")

        page.hotkey_edit.setKeySequence(QKeySequence("Alt+Shift+D"))
        page.save(restart=False)

        self.assertEqual(self.window.settings.hotkey, "alt+shift+d")
        self.assertIn("Alt+Shift+D", self.window.shortcut_hint.text())
        self.assertIn("Alt+Shift+D", self.window.about_page.body.text())
        self.assertIn("--hotkey", self.window.settings.engine_args())
        self.assertIn("alt+shift+d", self.window.settings.engine_args())

    def test_an_unusable_shortcut_is_refused(self):
        page = self.window.settings_page
        page.hotkey_edit.setKeySequence(QKeySequence())
        before = self.window.settings.hotkey

        with mock.patch.object(QMessageBox, "warning") as warning:
            page.save(restart=False)

        warning.assert_called_once()
        self.assertEqual(self.window.settings.hotkey, before)


if __name__ == "__main__":
    unittest.main()
