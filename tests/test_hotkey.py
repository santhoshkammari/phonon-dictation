import unittest

import hotkey


class HotkeyTests(unittest.TestCase):
    def test_the_default_is_ctrl_space(self):
        self.assertEqual(hotkey.DEFAULT, "ctrl+space")
        self.assertEqual(hotkey.normalise("Ctrl + Space"), "ctrl+space")
        self.assertEqual(hotkey.label(hotkey.DEFAULT), "Ctrl+Space")

    def test_any_single_key_works(self):
        cases = {
            "f9": ("F9", ((), "F9")),
            "alt+shift+d": ("Alt+Shift+D", (("alt", "shift"), "d")),
            "Meta+Comma": ("Super+Comma", (("super",), "comma")),
            "ctrl+.": ("Ctrl+Period", (("ctrl",), "period")),
            "shift+Return": ("Shift+Enter", (("shift",), "Return")),
        }
        for text, (expected_label, expected_split) in cases.items():
            with self.subTest(text=text):
                self.assertEqual(hotkey.label(text), expected_label)
                self.assertEqual(hotkey.split(text), expected_split)

    def test_modifier_order_is_fixed(self):
        self.assertEqual(hotkey.normalise("shift+super+alt+ctrl+k"), "ctrl+alt+shift+super+k")

    def test_qt_style_text_is_accepted(self):
        self.assertEqual(hotkey.normalise("Ctrl+Backspace"), "ctrl+backspace")
        self.assertEqual(hotkey.normalise("PgUp"), "prior")
        self.assertEqual(hotkey.normalise("Del"), "delete")

    def test_unusable_shortcuts_are_rejected(self):
        for text in ("", "ctrl+", "hyper+x", "ctrl+nosuchkey", "ctrl+k, ctrl+c"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    hotkey.normalise(text)


if __name__ == "__main__":
    unittest.main()
