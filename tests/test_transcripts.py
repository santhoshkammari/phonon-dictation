import os
import tempfile
import time
import unittest
from datetime import timezone
from pathlib import Path

from transcripts import (
    clear_transcripts,
    delete_transcript,
    list_transcripts,
    load_latest_transcript,
    prune_transcripts,
    save_transcript,
)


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

    def test_list_is_newest_first_and_skips_latest(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            first = save_transcript(directory, "alpha beta", 2)
            second = save_transcript(directory, "gamma delta", 2)

            transcripts = list_transcripts(directory)

            self.assertEqual([transcript.path for transcript in transcripts], [second, first])
            self.assertEqual([transcript.text for transcript in transcripts], ["gamma delta", "alpha beta"])
            self.assertEqual(transcripts[0].words, 2)
            self.assertEqual(transcripts[0].characters, len("gamma delta"))
            self.assertEqual(transcripts[0].created_at.tzinfo, timezone.utc)

    def test_list_search_is_case_insensitive(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            save_transcript(directory, "Ship the Release today", 2)
            save_transcript(directory, "something else", 2)

            self.assertEqual(len(list_transcripts(directory, "release")), 1)
            self.assertEqual(len(list_transcripts(directory, "  RELEASE  ")), 1)
            self.assertEqual(list_transcripts(directory, "missing"), [])

    def test_delete_keeps_latest_pointing_at_newest_remaining(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            older = save_transcript(directory, "older words", 2)
            newer = save_transcript(directory, "newer words", 2)
            self.assertEqual(load_latest_transcript(directory), "newer words")

            delete_transcript(newer, directory)

            self.assertFalse(newer.exists())
            self.assertEqual(load_latest_transcript(directory), "older words")
            self.assertEqual([transcript.path for transcript in list_transcripts(directory)], [older])

    def test_delete_last_transcript_removes_latest(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            only = save_transcript(directory, "only words", 2)

            delete_transcript(only, directory)

            self.assertEqual(list_transcripts(directory), [])
            self.assertFalse((directory / "latest.txt").exists())

    def test_clear_removes_every_transcript(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            save_transcript(directory, "one", 2)
            save_transcript(directory, "two", 2)

            self.assertEqual(clear_transcripts(directory), 3)  # two dictations + latest.txt
            self.assertEqual(list_transcripts(directory), [])
            self.assertFalse((directory / "latest.txt").exists())

    def test_transcript_files_are_owner_only(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            transcript_path = save_transcript(
                Path(temporary_directory), "private words", 2
            )

            self.assertEqual(transcript_path.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
