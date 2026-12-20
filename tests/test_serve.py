"""serve.ServeServer: the VAD-watched capture/wake cycle, without a mic.

The engine hooks (start/finish/is_recording) and the wake/VAD models are
fakes; on_audio_block and _watch_utterance get synthetic 16 kHz blocks and
synthetic timestamps, so the end-of-speech logic runs in milliseconds.
"""
import json
import time
import unittest

import numpy as np

from serve import ServeServer, PAUSE_SEC, WAIT_SEC, SPEECH


class FakeConn:
    def __init__(self):
        self.lines = []

    def sendall(self, data):
        self.lines.extend(json.loads(line) for line in data.decode().splitlines())

    @property
    def last(self):
        return self.lines[-1] if self.lines else {}


class FakeVad:
    def __init__(self, loud=0.0):
        self.loud = loud

    def predict(self, pcm, frame_size=640):
        return self.loud


class FakeWake:
    """Just enough of openwakeword.Model for the wake branch."""

    def __init__(self, score):
        self.score = score

    def predict(self, pcm):
        return {"alexa_v0.1": self.score}

    def reset(self):
        pass


class Harness:
    def __init__(self):
        self.recording = False
        self.started = 0
        self.finished = 0
        self.server = ServeServer(
            "/tmp/opencode/never-used.sock", "fake-model",
            decode_text=lambda audio: "decoded",
            start_recording=self.start,
            finish_recording=self.finish,
            is_recording=lambda: self.recording,
        )
        self.conn = FakeConn()
        self.server._vad = FakeVad(0.0)

    def start(self):
        self.recording = True
        self.started += 1

    def finish(self):
        self.recording = False
        self.finished += 1
        self.server.session_finished("done text")


def speech_block(n=1600):
    t = np.arange(n) / 16000
    return (0.5 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def quiet_block(n=1600):
    return np.zeros(n, dtype=np.float32)


class ServeCaptureTest(unittest.TestCase):
    def test_capture_starts_a_recording(self):
        h = Harness()
        h.server._cmd_capture(h.conn)
        self.assertTrue(h.conn.last.get("ok"))
        self.assertEqual(h.started, 1)
        self.assertTrue(h.server._utterance_open)

    def test_capture_refused_while_recording(self):
        h = Harness()
        h.recording = True
        h.server._cmd_capture(h.conn)
        self.assertFalse(h.conn.last.get("ok"))
        self.assertEqual(h.started, 0)

    def test_vad_pause_ends_the_utterance(self):
        h = Harness()
        h.server._cmd_capture(h.conn)
        h.server._vad = FakeVad(0.9)          # speech
        h.server._watch_utterance(np.zeros(1600, dtype=np.int16), 10.0)
        self.assertTrue(h.server._spoke)
        h.server._vad = FakeVad(0.0)          # silence, but not long enough yet
        h.server._watch_utterance(np.zeros(1600, dtype=np.int16), 10.0 + PAUSE_SEC / 2)
        self.assertEqual(h.finished, 0)
        h.server._watch_utterance(np.zeros(1600, dtype=np.int16),
                                  10.0 + PAUSE_SEC + 0.1)
        self.assertEqual(h.finished, 1)
        self.assertFalse(h.server._utterance_open)

    def test_no_speech_ends_after_wait(self):
        h = Harness()
        h.server._cmd_capture(h.conn)
        h.server._started = 100.0
        h.server._watch_utterance(np.zeros(1600, dtype=np.int16), 100.0 + WAIT_SEC + 1.0)
        self.assertEqual(h.finished, 1)

    def test_watch_gives_up_when_recording_never_starts(self):
        h = Harness()
        h.server._utterance_open = True
        h.server._started = 100.0
        h.server._watch_utterance(np.zeros(1600, dtype=np.int16), 100.1)
        self.assertTrue(h.server._utterance_open)   # grace period
        h.server._watch_utterance(np.zeros(1600, dtype=np.int16), 101.0)
        self.assertFalse(h.server._utterance_open)

    def test_wake_event_starts_the_same_cycle(self):
        h = Harness()
        h.server._listen = True
        h.server._wake_model = FakeWake(0.9)
        h.server._vad = FakeVad(0.0)
        h.server.on_audio_block(speech_block())
        for _ in range(50):
            if h.recording:
                break
            time.sleep(0.01)
        self.assertTrue(h.server._utterance_open)
        self.assertEqual(h.started, 1)

    def test_level_events_are_pushed_and_throttled(self):
        h = Harness()
        h.recording = True
        h.server._push_level(speech_block(), 1.0)
        h.server._push_level(speech_block(), 1.0)      # same instant: throttled
        h.server._push_level(speech_block(), 1.2)
        levels = [m for m in h.conn.lines if m.get("event") == "level"]
        self.assertEqual(levels, [])                   # no clients registered
        # Register the fake connection as a client and try again.
        h.server._clients.append(h.conn)
        h.server._push_level(speech_block(), 2.0)
        levels = [m for m in h.conn.lines if m.get("event") == "level"]
        self.assertEqual(len(levels), 1)
        self.assertGreater(levels[0]["level"], 0.1)


if __name__ == "__main__":
    unittest.main()
