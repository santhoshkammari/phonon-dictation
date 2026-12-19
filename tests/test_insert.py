import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import insert  # noqa: E402


def done(stdout=b"", code=0):
    return subprocess.CompletedProcess([], code, stdout, b"")


class FakeX:
    """Answers the xdotool/xprop/xclip calls insert.py makes."""

    def __init__(self, wm_class, targets, clipboard=b""):
        self.wm_class, self.targets, self.clipboard = wm_class, targets, clipboard
        self.keys, self.typed, self.writes = [], [], []

    def run(self, args, **_):
        if args[:2] == ["xdotool", "getactivewindow"]:
            return done(b"123\n")
        if args[0] == "xprop":
            return done(f'WM_CLASS(STRING) = "{self.wm_class}", "{self.wm_class.title()}"\n'.encode())
        if args[0] == "xclip" and "TARGETS" in args:
            return done(" ".join(self.targets).encode(), 0 if self.targets else 1)
        if args[0] == "xclip":
            return done(self.clipboard)
        if args[:2] == ["xdotool", "key"]:
            self.keys.append(args[-1])
            return done()
        if args[:2] == ["xdotool", "type"]:
            self.typed.append(args[-1])
            return done()
        raise AssertionError(args)

    def write(self, data):
        self.writes.append(data)
        self.clipboard = data


class InsertTest(unittest.TestCase):
    def go(self, fake, text="hello world"):
        with mock.patch.object(insert, "_run", fake.run), \
                mock.patch.object(insert.subprocess, "run", fake.run), \
                mock.patch.object(insert, "write_clipboard", fake.write), \
                mock.patch.object(insert.threading, "Timer") as timer:
            method = insert.insert(text)
            if timer.called:
                _, _, (previous, pasted) = timer.call_args[0]
                insert._restore(previous, pasted)
        return method

    def test_pastes_with_ctrl_v_and_restores_clipboard(self):
        fake = FakeX("google-chrome", ["TARGETS", "UTF8_STRING"], b"copied before")
        self.assertEqual(self.go(fake), "paste")
        self.assertEqual(fake.keys, ["ctrl+v"])
        self.assertEqual(fake.writes, [b"hello world", b"copied before"])

    def test_terminal_uses_ctrl_shift_v(self):
        fake = FakeX("gnome-terminal-server", ["UTF8_STRING"], b"x")
        self.go(fake)
        self.assertEqual(fake.keys, ["ctrl+shift+v"])

    def test_image_on_clipboard_is_pasted_over_without_restore(self):
        # An image cannot be put back and the write clobbers it anyway, so the
        # text is pasted instead of being typed character by character.
        fake = FakeX("sublime_text", ["TARGETS", "image/png"])
        self.assertEqual(self.go(fake), "paste")
        self.assertEqual(fake.keys, ["ctrl+v"])
        self.assertEqual(fake.writes, [b"hello world"])
        self.assertEqual(fake.typed, [])

    def test_xterm_is_typed(self):
        fake = FakeX("xterm", ["UTF8_STRING"], b"x")
        self.assertEqual(self.go(fake), "type")

    def test_empty_clipboard_pastes_without_restore(self):
        fake = FakeX("sublime_text", [])
        self.assertEqual(self.go(fake), "paste")
        self.assertEqual(fake.writes, [b"hello world"])

    def test_restore_skipped_when_user_copied_meanwhile(self):
        fake = FakeX("sublime_text", ["UTF8_STRING"], b"old")
        with mock.patch.object(insert, "_run", fake.run), \
                mock.patch.object(insert, "write_clipboard", fake.write):
            fake.clipboard = b"user copied this"
            insert._restore(b"old", b"hello world")
        self.assertEqual(fake.writes, [])

    def test_paste_error_falls_back_to_typing(self):
        fake = FakeX("sublime_text", ["UTF8_STRING"], b"x")

        def broken(_):
            raise OSError("xclip missing")
        fake.write = broken
        self.assertEqual(self.go(fake), "type")
        self.assertEqual(fake.typed, ["hello world"])


if __name__ == "__main__":
    unittest.main()
