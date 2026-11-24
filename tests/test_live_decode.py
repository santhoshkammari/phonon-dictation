import tempfile
import threading
import unittest
from pathlib import Path

import numpy as np

from live_decode import SR, LiveDecoder, Segmenter, read_pcm16

CHUNK = 1600  # 100 ms, as dictate.py's InputStream


def tone(seconds, amplitude=0.1):
    t = np.arange(int(seconds * SR)) / SR
    return (amplitude * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def quiet(seconds):
    return np.zeros(int(seconds * SR), dtype=np.float32)


def chunked(audio):
    return [audio[i:i + CHUNK] for i in range(0, len(audio), CHUNK)]


def run_segmenter(audio, **kwargs):
    segmenter = Segmenter(**kwargs)
    segments = [s for c in chunked(audio) if (s := segmenter.feed(c)) is not None]
    tail = segmenter.flush()
    return segments + ([tail] if tail is not None else [])


class SegmenterTests(unittest.TestCase):
    def test_cuts_at_pause_and_loses_nothing(self):
        audio = np.concatenate([tone(5), quiet(1), tone(5), quiet(1), tone(2)])
        segments = run_segmenter(audio)
        self.assertEqual(len(segments), 3)
        np.testing.assert_array_equal(np.concatenate(segments), audio)

    def test_short_speech_is_not_cut(self):
        audio = np.concatenate([tone(1), quiet(1), tone(1), quiet(1), tone(1)])
        self.assertEqual(len(run_segmenter(audio, min_segment_sec=6.0)), 1)

    def test_silence_alone_is_not_cut_at_pauses(self):
        self.assertEqual(len(run_segmenter(quiet(10))), 1)

    def test_long_speech_is_capped_at_the_quietest_point(self):
        audio = np.concatenate([tone(20), tone(0.2, 0.02), tone(20)])
        segments = run_segmenter(audio, max_segment_sec=30.0)
        self.assertGreater(len(segments), 1)
        self.assertTrue(all(len(s) <= 30 * SR for s in segments))
        np.testing.assert_array_equal(np.concatenate(segments), audio)
        self.assertAlmostEqual(len(segments[0]) / SR, 20.2, delta=0.11)


class LiveDecoderTests(unittest.TestCase):
    def make(self, audio_dir=None, decode=None):
        done = []
        finished = threading.Event()

        def on_done(session):
            done.append(session)
            finished.set()

        decoder = LiveDecoder(decode or (lambda a: f"{len(a) / SR:.1f}"), on_done, audio_dir=audio_dir)
        return decoder, done, finished

    def feed_all(self, decoder, audio, min_sec=0.0):
        session = decoder.start()
        for c in chunked(audio):
            decoder.feed(session, c)
        decoder.finish(session, min_sec=min_sec)
        return session

    def test_segments_join_in_order(self):
        decoder, done, finished = self.make()
        audio = np.concatenate([tone(5), quiet(1), tone(5), quiet(1), tone(2)])
        self.feed_all(decoder, audio)
        self.assertTrue(finished.wait(5))
        self.assertEqual(done[0].text, "5.6 6.0 2.4")
        self.assertEqual(done[0].errors, [])

    def test_too_short_is_discarded(self):
        decoder, done, finished = self.make()
        self.feed_all(decoder, tone(0.2), min_sec=0.3)
        self.assertTrue(finished.wait(5))
        self.assertTrue(done[0].discarded)
        self.assertEqual(done[0].text, "")

    def test_audio_file_holds_every_sample_and_survives_errors(self):
        def failing(audio):
            raise RuntimeError("boom")

        with tempfile.TemporaryDirectory() as directory:
            decoder, done, finished = self.make(Path(directory), failing)
            audio = np.concatenate([tone(5), quiet(1), tone(2)])
            session = self.feed_all(decoder, audio)
            self.assertTrue(finished.wait(5))
            self.assertEqual(len(done[0].errors), 2)
            self.assertEqual(session.audio_path.stat().st_mode & 0o777, 0o600)
            recorded = read_pcm16(session.audio_path)
            self.assertEqual(len(recorded), len(audio))
            np.testing.assert_allclose(recorded, audio, atol=1e-4)

    def test_tiny_segments_are_padded_before_decode(self):
        lengths = []
        decoder, done, finished = self.make(decode=lambda a: lengths.append(len(a)) or "x")
        self.feed_all(decoder, np.concatenate([tone(5), quiet(0.6), tone(0.1)]))
        self.assertTrue(finished.wait(5))
        self.assertGreaterEqual(min(lengths), SR // 2)

    def test_sessions_complete_in_order(self):
        decoder, done, _ = self.make()
        first = self.feed_all(decoder, tone(3))
        second = self.feed_all(decoder, tone(2))
        for _ in range(50):
            if len(done) == 2:
                break
            threading.Event().wait(0.05)
        self.assertEqual(done, [first, second])


if __name__ == "__main__":
    unittest.main()
