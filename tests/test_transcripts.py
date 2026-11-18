import os
import tempfile
import time
import unittest
from pathlib import Path

from transcripts import load_latest_transcript, prune_transcripts, save_transcript


class TranscriptStoreTests(unittest.TestCase):
    def test_save_and_latest(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            first_path = save_transcript(directory, "first words", 2)
            second_path = save_transcript(directory, "second words", 2)

            self.assertNotEqual(first_path, second_path)
            self.assertEqual(first_path.read_text(encoding="utf-8"), "first words\n")
            self.assertEqual(second_path.read_text(encoding="utf-8"), "second words\n")
            self.assertEqual(load_latest_transcript(directory), "second words")

    def test_prune_expired_text(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            expired_path = directory / "expired.txt"
            recent_path = directory / "recent.txt"
            unrelated_path = directory / "audio.wav"
            for path in (expired_path, recent_path, unrelated_path):
                path.write_text("data", encoding="utf-8")
            old_time = time.time() - (3 * 24 * 60 * 60)
            expired_path.touch()
            os.utime(expired_path, (old_time, old_time))

            prune_transcripts(directory, 2)

            self.assertFalse(expired_path.exists())
            self.assertTrue(recent_path.exists())
            self.assertTrue(unrelated_path.exists())

    def test_transcript_files_are_owner_only(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            transcript_path = save_transcript(
                Path(temporary_directory), "private words", 2
            )

            self.assertEqual(transcript_path.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
