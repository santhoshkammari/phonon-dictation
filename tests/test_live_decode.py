import tempfile
import threading
import unittest
from pathlib import Path

import numpy as np

import time

from live_decode import SR, LiveDecoder, Segmenter, TieredSegmenter, read_pcm16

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


class TieredSegmenterTests(unittest.TestCase):
    def cuts(self, audio):
        segmenter = TieredSegmenter()
        finals, fines = [], []
        for c in chunked(audio):
            final, fine = segmenter.feed(c)
            if final is not None:
                finals.append(final / SR)
            if fine is not None:
                fines.append(fine / SR)
        return finals, fines

    def test_short_pauses_are_speculative_long_pauses_final(self):
        audio = np.concatenate([tone(3), quiet(0.4), tone(3), quiet(1.2), tone(3)])
        finals, fines = self.cuts(audio)
        self.assertEqual(finals, [7.4])           # 3 + 0.4 + 3 + 1.0 s of quiet
        self.assertEqual(fines[0], 3.3)           # 0.3 s into the short pause
        self.assertNotIn(3.3, finals)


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
        # windows close after 1.0 s of quiet; a window's text may be prefix + tail when the decoder lags
        self.assertEqual([round(sum(float(x) for x in t.split()), 1) for t in done[0].texts], [6.0, 6.0, 2.0])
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

    def test_release_decodes_only_what_speculative_decodes_missed(self):
        calls = []

        def decode(audio):
            calls.append(len(audio) / SR)
            return f"{len(audio) / SR:.1f}"

        decoder, done, finished = self.make(decode=decode)
        session = decoder.start()
        audio = np.concatenate([tone(3), quiet(0.4), tone(3), quiet(0.4), tone(1)])
        for c in chunked(audio):
            decoder.feed(session, c)
            time.sleep(0.002)  # let the background decodes keep up, as they do in real time
        for _ in range(100):
            if session.windows[0].covered >= int(6.7 * SR):
                break
            time.sleep(0.01)
        before = len(calls)
        decoder.finish(session)
        self.assertTrue(finished.wait(5))
        self.assertEqual(len(calls) - before, 1)
        self.assertLessEqual(calls[-1], 1.5)       # only the tail after the last short pause
        self.assertEqual(calls[before - 1], 6.7)   # the last speculative decode covered 0..6.7 s
        self.assertEqual(done[0].text, "6.7 1.1")  # 0.1 s of the pause + 1 s of speech

    def test_release_decodes_context_before_the_seam_and_splices_by_word_times(self):
        rng = np.random.default_rng(0)

        def speech(seconds):
            return (rng.normal(0, 0.05, int(seconds * SR))).astype(np.float32)

        audio = np.concatenate([speech(3), quiet(0.4), speech(3), quiet(0.4), speech(1)])
        offsets = {audio[i:i + CHUNK].tobytes(): i for i in range(0, len(audio), CHUNK)}
        calls = []

        def decode(clip):
            start = offsets[clip[:CHUNK].tobytes()] / SR
            calls.append((start, len(clip) / SR))
            # a word every 0.5 s of the session, timed from the clip start
            first = int(np.ceil(start * 2 - 1e-9))
            return [(f"w{k / 2:g}", k / 2 - start, k / 2 - start + 0.2)
                    for k in range(first, int((start + len(clip) / SR) * 2 + 1e-9) + 1)
                    if k / 2 < start + len(clip) / SR]

        decoder, done, finished = self.make(decode=decode)
        session = decoder.start()
        for c in chunked(audio):
            decoder.feed(session, c)
            time.sleep(0.002)
        for _ in range(100):
            if session.windows[0].covered >= int(6.7 * SR):
                break
            time.sleep(0.01)
        decoder.finish(session)
        self.assertTrue(finished.wait(5))
        start, seconds = calls[-1]
        self.assertAlmostEqual(start, 4.7)               # 2 s before the seam at 6.7 s
        self.assertAlmostEqual(seconds, 3.1)             # the context + the rest
        self.assertEqual(done[0].text, " ".join(f"w{k / 2:g}" for k in range(16)))  # each word once, in order

    def test_closed_window_text_comes_from_one_decode_of_the_window(self):
        decoder, done, finished = self.make()
        session = decoder.start()
        audio = np.concatenate([tone(3), quiet(0.4), tone(3), quiet(1.2), tone(2)])
        for c in chunked(audio):
            decoder.feed(session, c)
            time.sleep(0.002)
        time.sleep(0.2)
        decoder.finish(session)
        self.assertTrue(finished.wait(5))
        self.assertEqual(session.texts[0], "7.4")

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
