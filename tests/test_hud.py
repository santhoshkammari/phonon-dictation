import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

import hud_basic  # noqa: E402


class HudTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def test_pill_sits_below_the_top_bar(self):
        # At the very top edge the pill overlaps a hidden GNOME top bar, which
        # then stays revealed on top of the pill.
        self.assertGreaterEqual(hud_basic.TOP_OFFSET, 40)

    def test_pill_never_registers_with_the_window_manager(self):
        hud = hud_basic.MiniHud()
        try:
            self.assertTrue(hud.windowFlags() & Qt.X11BypassWindowManagerHint)
            self.assertTrue(hud.testAttribute(Qt.WA_ShowWithoutActivating))
            self.assertTrue(hud.testAttribute(Qt.WA_TransparentForMouseEvents))
        finally:
            hud.deleteLater()


if __name__ == "__main__":
    unittest.main()
