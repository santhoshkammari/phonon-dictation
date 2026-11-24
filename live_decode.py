"""Decode a recording while it is still being spoken.

The microphone stream is cut into segments at pauses. Each finished segment is
decoded on a background thread while the speaker keeps talking, so on release
only the last segment is left to decode.

Nothing is dropped: segments are contiguous slices of the stream (the quiet
stays inside them), and every session's raw audio is appended to an owner-only
.pcm file that is deleted only after its transcript has been saved.
"""
from __future__ import annotations

import os
import queue
import threading
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

SR = 16000
MIN_DECODE_SAMPLES = SR // 2  # the C encoder fails (rc=-1) on clips under ~0.1 s; pad short ones with silence


def pad_short(audio: np.ndarray) -> np.ndarray:
    if len(audio) >= MIN_DECODE_SAMPLES:
        return audio
    return np.concatenate([audio, np.zeros(MIN_DECODE_SAMPLES - len(audio), dtype=np.float32)])


class Segmenter:
    """Cut a stream of small chunks into contiguous segments at pauses.

    A chunk is quiet when its RMS is below max(noise_floor, gate_ratio * loudest
    chunk of this segment). A segment is cut once it is at least
    `min_segment_sec` long, has had speech, and ends in `pause_sec` of quiet.
    At `max_segment_sec` it is cut after its quietest chunk in the second half.
    """

    def __init__(self, pause_sec=0.6, min_segment_sec=4.0, max_segment_sec=30.0,
                 noise_floor=0.004, gate_ratio=0.18):
        self.pause_samples = int(pause_sec * SR)
        self.min_samples = int(min_segment_sec * SR)
        self.max_samples = int(max_segment_sec * SR)
        self.noise_floor = noise_floor
        self.gate_ratio = gate_ratio
        self._reset([], [])

    def _reset(self, chunks, levels):
        self._chunks = chunks
        self._levels = levels
        self._samples = sum(len(chunk) for chunk in chunks)
        self._loudest = max(levels, default=0.0)
        self._quiet_samples = 0

    def feed(self, chunk: np.ndarray) -> np.ndarray | None:
        """Add one chunk; return a finished segment when one is cut."""
        level = float(np.sqrt(np.mean(np.square(chunk)))) if len(chunk) else 0.0
        self._chunks.append(chunk)
        self._levels.append(level)
        self._samples += len(chunk)
        self._loudest = max(self._loudest, level)

        threshold = max(self.noise_floor, self.gate_ratio * self._loudest)
        self._quiet_samples = self._quiet_samples + len(chunk) if level < threshold else 0

        had_speech = self._loudest >= self.noise_floor
        if (had_speech and self._samples >= self.min_samples
                and self._quiet_samples >= self.pause_samples):
            return self._cut(len(self._chunks))
        if self._samples >= self.max_samples:
            return self._cut(self._quietest_cut())
        return None

    def flush(self) -> np.ndarray | None:
        """The unfinished tail, or None when nothing is buffered."""
        if not self._chunks:
            return None
        return self._cut(len(self._chunks))

    def _quietest_cut(self) -> int:
        start = len(self._levels) // 2
        quietest = start + int(np.argmin(self._levels[start:]))
        return quietest + 1

    def _cut(self, end: int) -> np.ndarray:
        segment = np.concatenate(self._chunks[:end])
        self._reset(self._chunks[end:], self._levels[end:])
        return segment


@dataclass
class Session:
    """One F9 recording: its audio file, its decoded segments, its outcome."""

    audio_path: Path | None = None
    samples: int = 0
    released_at: float = 0.0  # time.time() when F9 ended the recording
    texts: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    discarded: bool = False

    @property
    def seconds(self) -> float:
        return self.samples / SR

    @property
    def text(self) -> str:
        return " ".join(text for text in self.texts if text)

    def delete_audio(self) -> None:
        if self.audio_path is not None:
            self.audio_path.unlink(missing_ok=True)


class LiveDecoder:
    """One background thread that decodes segments in arrival order.

    `decode(audio) -> str` is called only from this thread, so the model never
    runs two decodes at once. `on_done(session)` runs on this thread after the
    session's last segment; sessions complete in the order they were finished.
    """

    _END = object()

    def __init__(self, decode, on_done, audio_dir: Path | None = None, segmenter_factory=Segmenter):
        self._decode = decode
        self._on_done = on_done
        self._audio_dir = audio_dir
        self._segmenter_factory = segmenter_factory
        self._queue: queue.Queue = queue.Queue()
        self._feeds: dict[int, tuple] = {}
        threading.Thread(target=self._run, name="live-decoder", daemon=True).start()

    # ----------------------------------------------------- capture side
    def start(self) -> Session:
        audio_path = None
        if self._audio_dir is not None:
            self._audio_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, name = _private_tempfile(self._audio_dir)
            audio_path = Path(name)
            audio_file = os.fdopen(fd, "wb")
        else:
            audio_file = None
        session = Session(audio_path=audio_path)
        self._feeds[id(session)] = (self._segmenter_factory(), audio_file)
        return session

    def feed(self, session: Session, chunk: np.ndarray) -> None:
        segmenter, audio_file = self._feeds[id(session)]
        session.samples += len(chunk)
        if audio_file is not None:
            audio_file.write(_to_pcm16(chunk))
            audio_file.flush()
        segment = segmenter.feed(chunk)
        if segment is not None:
            self._queue.put((session, segment))

    def finish(self, session: Session, min_sec: float = 0.0) -> None:
        segmenter, audio_file = self._feeds.pop(id(session))
        if audio_file is not None:
            audio_file.close()
        if session.seconds < min_sec:
            session.discarded = True
        else:
            tail = segmenter.flush()
            if tail is not None:
                self._queue.put((session, tail))
        self._queue.put((session, self._END))

    # ------------------------------------------------------ decode side
    def _run(self):
        while True:
            session, item = self._queue.get()
            if item is self._END:
                self._complete(session)
                continue
            if session.discarded:
                continue
            try:
                session.texts.append(self._decode(pad_short(item)).strip())
            except Exception as error:  # keep decoding the rest; the audio file stays
                session.errors.append(f"{type(error).__name__}: {error}")

    def _complete(self, session: Session):
        try:
            self._on_done(session)
        except Exception as error:
            print(f"live decoder: on_done failed: {error!r}", flush=True)


def _private_tempfile(directory: Path):
    import tempfile
    fd, name = tempfile.mkstemp(dir=directory, prefix="session-", suffix=".pcm")
    os.fchmod(fd, 0o600)
    return fd, name


def _to_pcm16(chunk: np.ndarray) -> bytes:
    return (np.clip(chunk, -1.0, 1.0) * 32767).astype("<i2").tobytes()


def read_pcm16(path: Path) -> np.ndarray:
    return np.frombuffer(path.read_bytes(), dtype="<i2").astype(np.float32) / 32767


def audio_directory() -> Path:
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return data_home / "phonon-dictation" / "audio"
