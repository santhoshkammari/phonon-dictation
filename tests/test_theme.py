import unittest

import theme


class ThemeTests(unittest.TestCase):
    def test_openchamber_tokens_are_loaded(self):
        required = {"bg-base", "bg-card", "bg-inset", "text-primary", "text-secondary",
                    "text-tertiary", "accent", "accent-bright", "cta-bg", "cta-text",
                    "border", "border-strong", "error", "green"}
        self.assertTrue(required.issubset(theme.TOKENS))
        self.assertEqual(theme.color("bg-base"), "#120f0e")
        self.assertEqual(theme.color("accent"), "#da7c47")

    def test_css_alpha_is_converted_to_qt_order(self):
        self.assertEqual(theme.to_qt("#da7c4733"), "#33da7c47")
        self.assertEqual(theme.to_qt("#dbd7cc14"), "#14dbd7cc")
        self.assertEqual(theme.to_qt("#120f0e"), "#120f0e")
        self.assertEqual(theme.to_qt("#fff"), "#fff")

    def test_stylesheet_is_fully_resolved(self):
        self.assertNotIn("var(--", theme.STYLESHEET)
        self.assertNotIn("__CHECK_ICON__", theme.STYLESHEET)
        self.assertIn(theme.color("accent"), theme.STYLESHEET)
        self.assertIn(str(theme.REPO_DIRECTORY / "assets" / "check.svg"), theme.STYLESHEET)

    def test_icon_assets_exist(self):
        for size in (128, 256, 512):
            self.assertTrue((theme.REPO_DIRECTORY / "assets" / f"phonon-{size}.png").exists())


if __name__ == "__main__":
    unittest.main()
