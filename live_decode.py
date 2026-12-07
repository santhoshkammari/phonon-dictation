"""Decode a recording while it is still being spoken (two-tier).

Two cut levels run over the microphone stream:

- final cuts at long pauses (1 s by default) split a recording into windows;
  a window's text is decided by decoding the window, so seams fall only where
  the speaker really paused;
- speculative cuts at short pauses (0.3 s) inside the open window trigger a
  background decode of the window so far.

On release, only the audio after the last finished speculative decode is left
to decode, usually the last second or two. That rest is decoded together with
the 2 s before it and spliced onto the earlier text by word timings, so the
tail does not start cold mid-phrase. Measured on 34 one-minute TED dictations:
2.91% WER, the same as decoding the whole recording after release (2.92%), with
a median 0.25 s from release to text (2.96 s before; 3.05% WER and 0.17 s when
the rest was decoded alone).

Nothing is dropped: windows are contiguous slices of the stream, and every
session's raw audio is appended to an owner-only .pcm file that is deleted
only after its transcript has been saved.
"""
from __future__ import annotations

import bisect
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

SR = 16000
RELEASE_CONTEXT_SEC = 2.0  # audio before the release seam decoded again with the rest
SPLICE_SEC = 0.15          # splice this far before the seam: inside the short pause that made it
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


class TieredSegmenter:
    """Final cuts at long pauses, speculative cuts at short pauses, as sample offsets from the start."""

    def __init__(self, pause_sec=1.0, fine_pause_sec=0.3, min_segment_sec=4.0, fine_min_sec=2.0,
                 max_segment_sec=30.0, **gate):
        self._final = Segmenter(pause_sec, min_segment_sec, max_segment_sec, **gate)
        self._fine = Segmenter(fine_pause_sec, fine_min_sec, max_segment_sec, **gate)
        self._final_end = 0
        self._fine_end = 0

    def feed(self, chunk: np.ndarray) -> tuple[int | None, int | None]:
        """(final cut offset or None, speculative cut offset or None) after this chunk."""
        final = self._final.feed(chunk)
        if final is not None:
            self._final_end += len(final)
        fine = self._fine.feed(chunk)
        if fine is not None:
            self._fine_end += len(fine)
        return (self._final_end if final is not None else None,
                self._fine_end if fine is not None else None)


@dataclass
class Window:
    """A stretch of a session between two final cuts; `text` covers audio[start:covered].

    `words` are (word, start_s, end_s) from the session start when the decoder
    gives timings, else None."""

    start: int
    end: int | None = None        # None while it is still being recorded
    covered: int = 0
    text: str = ""
    wanted: int | None = None     # newest speculative (or closing) decode request
    words: list | None = None

    def __post_init__(self):
        self.covered = self.start


@dataclass
class Session:
    """One dictation recording: its audio, its windows, its outcome."""

    audio_path: Path | None = None
    samples: int = 0
    released_at: float = 0.0  # time.time() when the shortcut ended the recording
    windows: list[Window] = field(default_factory=lambda: [Window(0)])
    errors: list[str] = field(default_factory=list)
    discarded: bool = False
    finished: bool = False     # finish() was called: no more audio, decode what is left
    _chunks: list = field(default_factory=list, repr=False)
    _offsets: list = field(default_factory=list, repr=False)  # start sample of each chunk

    @property
    def seconds(self) -> float:
        return self.samples / SR

    @property
    def texts(self) -> list[str]:
        return [window.text for window in self.windows]

    @property
    def text(self) -> str:
        return " ".join(text for text in self.texts if text)

    def add(self, chunk: np.ndarray) -> None:
        self._offsets.append(self.samples)
        self._chunks.append(chunk)
        self.samples += len(chunk)

    def audio(self, start: int, end: int) -> np.ndarray:
        """Samples [start, end) of the recording, copying only the chunks that overlap them."""
        first = max(0, bisect.bisect_right(self._offsets, start) - 1)
        last = bisect.bisect_left(self._offsets, end)
        if first >= last:
            return np.zeros(0, dtype=np.float32)
        base = self._offsets[first]
        return np.concatenate(self._chunks[first:last])[start - base:end - base]

    def delete_audio(self) -> None:
        if self.audio_path is not None:
            self.audio_path.unlink(missing_ok=True)


class LiveDecoder:
    """One background thread that decodes speculative prefixes while recording and the rest on release.

    `decode(audio)` returns the text, or a list of (word, start_s, end_s) with
    times from the start of `audio`; with timings, the release decode of an
    already covered window takes `release_context_sec` of audio before its seam
    and is spliced by word start times. It is called only from this thread, so
    the model never runs two decodes at once. Work goes to the oldest session first: a released
    session is finished before the next recording's speculative decodes. Within
    a session the oldest window with a request goes first, and only its newest
    request is decoded. `on_done(session)` runs on this thread after the
    session's last decode; sessions complete in the order they were finished.
    """

    def __init__(self, decode, on_done, audio_dir: Path | None = None, segmenter_factory=TieredSegmenter,
                 release_context_sec: float = RELEASE_CONTEXT_SEC, splice_sec: float = SPLICE_SEC):
        self._decode = decode
        self._context = int(release_context_sec * SR)
        self._splice = splice_sec
        self._on_done = on_done
        self._audio_dir = audio_dir
        self._segmenter_factory = segmenter_factory
        self._sessions: list[Session] = []
        self._feeds: dict[int, tuple] = {}
        self._cond = threading.Condition()
        threading.Thread(target=self._run, name="live-decoder", daemon=True).start()

    # ----------------------------------------------------- capture side
    def start(self) -> Session:
        audio_path, audio_file = None, None
        if self._audio_dir is not None:
            self._audio_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, name = _private_tempfile(self._audio_dir)
            audio_path = Path(name)
            audio_file = os.fdopen(fd, "wb")
        session = Session(audio_path=audio_path)
        self._feeds[id(session)] = (self._segmenter_factory(), audio_file)
        with self._cond:
            self._sessions.append(session)
        return session

    def feed(self, session: Session, chunk: np.ndarray) -> None:
        segmenter, audio_file = self._feeds[id(session)]
        if audio_file is not None:
            audio_file.write(_to_pcm16(chunk))
            audio_file.flush()
        final, fine = segmenter.feed(chunk)
        with self._cond:
            session.add(chunk)
            window = session.windows[-1]
            if final is not None:
                window.end = final
                window.wanted = final
                session.windows.append(Window(final))
            elif fine is not None and fine > window.start:
                window.wanted = fine
            self._cond.notify()

    def finish(self, session: Session, min_sec: float = 0.0) -> None:
        _, audio_file = self._feeds.pop(id(session))
        if audio_file is not None:
            audio_file.close()
        with self._cond:
            if session.seconds < min_sec:
                session.discarded = True
            last = session.windows[-1]
            last.end = session.samples
            if last.end == last.start and len(session.windows) > 1:
                session.windows.pop()
            session.finished = True
            self._cond.notify()

    # ------------------------------------------------------ decode side
    def _next_job(self):
        """(session, window, start, end, mode) to decode, (session, None, ...) to complete, or None.

        mode: "replace" (a decode from the window start), "append" (the uncovered rest alone) or
        "splice" (the rest plus context before the seam, joined by word timings)."""
        for session in self._sessions:
            if session.finished:
                if not session.discarded:
                    for window in session.windows:
                        if window.covered < window.end:
                            window.wanted = None
                            if (window.covered > window.start and window.words is not None
                                    and self._context > 0):
                                start = max(window.start, window.covered - self._context)
                                return session, window, start, window.end, "splice"
                            return session, window, window.covered, window.end, "append"
                return session, None, 0, 0, None
            for window in session.windows:
                if window.wanted is not None and window.wanted > window.covered:
                    end, window.wanted = window.wanted, None
                    return session, window, window.start, end, "replace"
            return None  # an unfinished session blocks newer ones
        return None

    def _run(self):
        while True:
            with self._cond:
                job = self._next_job()
                while job is None:
                    self._cond.wait()
                    job = self._next_job()
                session, window, start, end, mode = job
                if window is None:
                    self._sessions.remove(session)
                else:
                    audio = session.audio(start, end)
            if window is None:
                self._complete(session)
                continue
            try:
                text, words = _result(self._decode(pad_short(audio)), start / SR)
            except Exception as error:  # the audio file stays; a later decode may still cover this
                if mode != "replace":
                    with self._cond:
                        session.errors.append(f"{type(error).__name__}: {error}")
                        window.covered = end
                continue
            with self._cond:
                if mode == "replace":   # a decode of the window from its start up to `end`
                    if end > window.covered:
                        window.text, window.words, window.covered = text, words, end
                elif mode == "splice" and words is not None:
                    cut = window.covered / SR - self._splice
                    window.words = ([w for w in window.words if w[1] < cut]
                                    + [w for w in words if w[1] >= cut])
                    window.text = " ".join(w[0] for w in window.words)
                    window.covered = end
                else:                   # the uncovered rest, appended
                    window.text = f"{window.text} {text}".strip()
                    window.words = window.words + words if window.words is not None and words is not None else None
                    window.covered = end

    def _complete(self, session: Session):
        try:
            self._on_done(session)
        except Exception as error:
            print(f"live decoder: on_done failed: {error!r}", flush=True)


def _result(decoded, offset_s: float):
    """(text, words with times from the session start, or None) from what `decode` returned."""
    if isinstance(decoded, str):
        return decoded.strip(), None
    words = [(str(w).strip(), s + offset_s, e + offset_s) for w, s, e in decoded if str(w).strip()]
    return " ".join(w[0] for w in words), words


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
