import json
import os
import tempfile
import unittest
from pathlib import Path

from app_settings import AppSettings, MODELS


class AppSettingsTests(unittest.TestCase):
    def test_defaults_match_the_engine_defaults(self):
        settings = AppSettings()
        self.assertEqual(settings.tap_sec, 0.4)
        self.assertEqual(settings.pause_sec, 1.0)
        self.assertEqual(settings.fine_pause_sec, 0.3)
        self.assertEqual(settings.insert, "paste")
        self.assertTrue(settings.hud)
        self.assertIsNone(settings.device)
        self.assertEqual(settings.hotkey, "ctrl+space")
        self.assertEqual(settings.model, "phonon-2.5-en")

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "nested" / "app.json"
            saved = AppSettings(model="phonon-2.5-en", tap_sec=0.6, pause_sec=1.4,
                                fine_pause_sec=0.5, insert="type", hud=False, device=3)
            saved.save(path)

            loaded = AppSettings.load(path)

            self.assertEqual(loaded, saved)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(json.loads(path.read_text())["insert"], "type")

    def test_bad_values_are_ignored_or_clamped(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "app.json"
            path.write_text(json.dumps({
                "tap_sec": 99, "pause_sec": "nope", "fine_pause_sec": 0,
                "insert": "telepathy", "hud": 0, "device": -4,
                "hotkey": "hyper+banana", "model": "telepathy", "unknown": "ignored",
            }), encoding="utf-8")

            settings = AppSettings.load(path)

            self.assertEqual(settings.tap_sec, 1.5)
            self.assertEqual(settings.pause_sec, 1.0)
            self.assertEqual(settings.fine_pause_sec, 0.1)
            self.assertEqual(settings.insert, "paste")
            self.assertFalse(settings.hud)
            self.assertIsNone(settings.device)
            self.assertEqual(settings.hotkey, "ctrl+space")
            self.assertEqual(settings.model, "phonon-2.5-en")

    def test_every_listed_model_survives_a_round_trip(self):
        for model in MODELS:
            self.assertEqual(AppSettings(model=model.id).model, model.id)

    def test_missing_or_broken_file_gives_defaults(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            self.assertEqual(AppSettings.load(directory / "missing.json"), AppSettings())
            (directory / "broken.json").write_text("{not json", encoding="utf-8")
            self.assertEqual(AppSettings.load(directory / "broken.json"), AppSettings())

    def test_engine_args_cover_every_ui_choice(self):
        settings = AppSettings(tap_sec=0.5, pause_sec=1.2, fine_pause_sec=0.4,
                               insert="type", hud=False, device=2,
                               hotkey="alt+shift+d")
        args = settings.engine_args()

        self.assertEqual(args, [
            "--model", "phonon-2.5-en",
            "--tap-sec", "0.5", "--pause-sec", "1.2", "--fine-pause-sec", "0.4",
            "--insert", "type", "--hotkey", "alt+shift+d",
            "--no-hud", "--device", "2",
        ])
        self.assertNotIn("--no-hud", AppSettings(hud=True).engine_args())

    def test_a_saved_shortcut_is_normalised(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "app.json"
            path.write_text(json.dumps({"hotkey": "Ctrl + Shift + Space"}), encoding="utf-8")
            self.assertEqual(AppSettings.load(path).hotkey, "ctrl+shift+space")


if __name__ == "__main__":
    unittest.main()
