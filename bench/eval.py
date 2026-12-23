#!/usr/bin/env python3
"""Accuracy + release-latency evaluation of decode strategies on realistic dictation sessions.

Data (downloaded once into the Hugging Face cache):
  ted-dev   TED-LIUM long-form validation, 8 talks, 94 min (spontaneous speech, real pauses)
  ted-test  TED-LIUM long-form test, 11 talks, 148 min (held out: confirm winners only)
  ls-clean  LibriSpeech test-clean, utterances of one chapter joined with 0.8 s gaps

Each talk/chapter is split into dictation sessions of about --session-sec seconds, cut at
the quietest 100 ms near the target. A strategy turns one session into text; the
hypothesis of a talk is the join of its sessions; WER uses Whisper's English normalizer.

Latency is simulated on the real timeline: a live segment can only start decoding when
it has been spoken (its cut time) and after the previous decode finished; decode times are
measured once and cached (sqlite, keyed by audio hash + decode variant + threads), so
sweeps re-use them. Release latency = when the last decode finishes - end of speech.
Typing is reported separately (xdotool --delay 1 ~0.77 ms per char, measured).

    python bench/eval.py --data ted-dev --talks 4 --strategy whole live
    python bench/eval.py --strategy "live(min_segment_sec=8)" "live(pause_sec=0.4)"
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sqlite3
import statistics
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SR = 16000
CHUNK = 1600
TYPE_SEC_PER_CHAR = 0.00077
CACHE = Path(os.environ.get("PHONON_BENCH_CACHE", Path.home() / ".cache/phonon-bench/decode.sqlite"))
TED = ("distil-whisper/tedlium-long-form", {
    "ted-dev": "data/validation-00000-of-00001-9ed099229d0cbe10.parquet",
    "ted-test": "data/test-00000-of-00001-7a1bb92f62e929b8.parquet"})
LS = ("openslr/librispeech_asr", "all/test.clean/0000.parquet")


# ------------------------------------------------------------------ data
@dataclass
class Talk:
    name: str
    reference: str
    sessions: list[np.ndarray] = field(default_factory=list)


def _download(repo, filename):
    from huggingface_hub import hf_hub_download
    return hf_hub_download(repo, filename, repo_type="dataset")


def _read(audio_bytes):
    import soundfile as sf
    audio, rate = sf.read(io.BytesIO(audio_bytes), dtype="float32")
    assert rate == SR, rate
    return audio if audio.ndim == 1 else audio.mean(axis=1)


def split_sessions(audio, session_sec, search_sec=10.0):
    """Cut at the quietest 100 ms chunk within +-search_sec of every session_sec mark."""
    sessions, start = [], 0
    while len(audio) - start > (session_sec + search_sec) * SR:
        lo = start + int((session_sec - search_sec) * SR)
        hi = start + int((session_sec + search_sec) * SR)
        window = audio[lo:hi]
        frames = window[: len(window) // CHUNK * CHUNK].reshape(-1, CHUNK)
        cut = lo + int(np.argmin(np.sqrt(np.mean(frames ** 2, axis=1)))) * CHUNK + CHUNK // 2
        sessions.append(audio[start:cut])
        start = cut
    sessions.append(audio[start:])
    return sessions


def load_data(name, talks, session_sec):
    import pyarrow.parquet as pq
    if name.startswith("ted"):
        rows = pq.read_table(_download(TED[0], TED[1][name])).to_pylist()
        rows = [r for r in rows if len(r["text"].split()) > 100][:talks]
        return [Talk(r["audio"]["path"].replace("-merged.wav", ""), r["text"],
                     split_sessions(_read(r["audio"]["bytes"]), session_sec)) for r in rows]
    if name == "ls-clean":
        table = pq.read_table(_download(*LS), columns=["audio", "text", "chapter_id", "id"]).to_pylist()
        chapters: dict[int, list] = {}
        for row in sorted(table, key=lambda r: r["id"]):
            chapters.setdefault(row["chapter_id"], []).append(row)
        result, gap = [], np.zeros(int(0.8 * SR), dtype=np.float32)
        for chapter_id, rows in list(chapters.items())[:talks]:
            parts = []
            for row in rows:
                parts += [_read(row["audio"]["bytes"]), gap]
            audio = np.concatenate(parts[:-1])
            result.append(Talk(f"ls-{chapter_id}", " ".join(r["text"] for r in rows),
                               split_sessions(audio, session_sec)))
        return result
    raise SystemExit(f"unknown data {name}")


# ------------------------------------------------------------- scoring
_NORMALIZER = None


def normalize(text):
    global _NORMALIZER
    if _NORMALIZER is None:
        from huggingface_hub import hf_hub_download
        from transformers.models.whisper.english_normalizer import EnglishTextNormalizer
        mapping = json.loads(Path(hf_hub_download("openai/whisper-tiny", "normalizer.json")).read_text())
        _NORMALIZER = EnglishTextNormalizer(mapping)
    text = re.sub(r"<unk>|\{[^}]*\}", " ", text)
    return _NORMALIZER(text).split()


def edit_distance(ref, hyp):
    row = list(range(len(hyp) + 1))
    for i, ref_word in enumerate(ref, 1):
        prev, row[0] = row[0], i
        for j, hyp_word in enumerate(hyp, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ref_word != hyp_word))
    return row[-1]


# --------------------------------------------------------------- model
# Decode cost on an idle i5-1135G7 at 8 threads, fitted from clean whole/live runs on ted-dev
# (0.049 s per audio second for 60 s sessions, 0.051 for ~10 s pieces => ~0.02 s per call).
# The laptop is shared, so wall-clock decode times swing 2-4x with load; the simulated clock uses this
# model unless --wall is given. Texts (and WER) never depend on it, except through which re-decodes finish.
COST_PER_CALL = 0.02
COST_PER_SEC = 0.049


class Decoder:
    """Cached decodes. variant names the decode method so cached results never mix."""

    def __init__(self, threads=None, wall=False):
        self.wall = wall
        self.threads = threads
        self._speech = None
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(CACHE)
        self._db.execute("create table if not exists d (key text primary key, text text, seconds real)")
        self.fresh = 0

    @property
    def speech(self):
        if self._speech is None:
            if self.threads:
                os.environ["FERMION_CPU_THREADS"] = str(self.threads)
            from bench.run import load_model
            self._speech = load_model()
            self._speech.transcribe_array(np.zeros(SR * 3, dtype=np.float32) + 1e-3)  # warm-up
            self.threads = self._speech.describe()["threads"]
        return self._speech

    def key(self, audio, variant):
        digest = hashlib.sha1(np.ascontiguousarray(audio, dtype=np.float32).tobytes()).hexdigest()
        model = os.environ.get("PHONON_MODEL", "phonon-2")
        prefix = "" if model == "phonon-2" else f"{model}|"   # phonon-2 keeps its old cache keys
        return f"{prefix}{variant}|t{self.threads or os.cpu_count()}|{digest}"

    def decode(self, audio, variant="plain", run=None):
        """(text, seconds). `run(speech, audio) -> text` implements non-plain variants."""
        key = self.key(audio, variant)
        hit = self._db.execute("select text, seconds from d where key=?", (key,)).fetchone()
        if hit:
            return hit[0], self.cost(audio, hit[1])
        speech = self.speech
        start = time.perf_counter()
        text = (run(speech, audio) if run else speech.transcribe_array(audio)[0]).strip()
        seconds = time.perf_counter() - start
        self._db.execute("insert or replace into d values (?,?,?)", (key, text, seconds))
        self._db.commit()
        self.fresh += 1
        return text, self.cost(audio, seconds)

    def cost(self, audio, measured):
        return measured if self.wall else COST_PER_CALL + COST_PER_SEC * len(audio) / SR

    def decode_words(self, audio, pad=0.0):
        """([(word, start_s, end_s)], seconds) with `pad` s of digital silence in front; times count from audio[0]."""
        self._db.execute("create table if not exists w (key text primary key, words text, seconds real)")
        audio = np.ascontiguousarray(audio, dtype=np.float32)
        key = self.key(audio, f"words-pad{pad:g}")
        padded = np.concatenate([np.zeros(int(pad * SR), dtype=np.float32), audio]) if pad else audio
        hit = self._db.execute("select words, seconds from w where key=?", (key,)).fetchone()
        if hit:
            return [tuple(w) for w in json.loads(hit[0])], self.cost(padded, hit[1])
        speech = self.speech
        start = time.perf_counter()
        transcript = speech.transcribe_array_detailed(padded)
        seconds = time.perf_counter() - start
        words = [(w["text"].strip(), w["start"] - pad, w["end"] - pad) for w in transcript.words if w["text"].strip()]
        if not transcript.timed:
            raise RuntimeError("engine produced no word timings")
        self._db.execute("insert or replace into w values (?,?,?)", (key, json.dumps(words), seconds))
        self._db.commit()
        self.fresh += 1
        return words, self.cost(padded, seconds)


# ----------------------------------------------------------- strategies
@dataclass
class Result:
    text: str
    latency: float      # release -> last decode finished
    cpu: float          # decode seconds spent on this session
    segments: int = 1
    typed_after_release: int = 0  # characters still to type after release


def whole(decoder, audio):
    """Previous app: decode the whole recording after release (fermion windows > 35 s)."""
    text, seconds = decoder.decode(audio)
    return Result(text, seconds, seconds, 1, len(text))


def simulate(jobs, release):
    """jobs: [(ready_time, seconds)] in FIFO order -> finish time of the last job."""
    free = 0.0
    for ready, seconds in jobs:
        free = max(free, ready) + seconds
    return max(free, release)


def live(decoder, audio, **params):
    """Current branch: Segmenter cuts at pauses, segments decode FIFO while speaking."""
    from live_decode import Segmenter, pad_short
    segmenter = Segmenter(**params)
    segments, fed = [], 0
    for offset in range(0, len(audio), CHUNK):
        chunk = audio[offset:offset + CHUNK]
        fed += len(chunk)
        segment = segmenter.feed(chunk)
        if segment is not None:
            segments.append((segment, fed / SR))
    tail = segmenter.flush()
    if tail is not None:
        segments.append((tail, fed / SR))
    decoded = [(decoder.decode(pad_short(segment)), ready) for segment, ready in segments]
    release = len(audio) / SR
    finish = simulate([(ready, seconds) for (_, seconds), ready in decoded], release)
    texts = [text for (text, _), _ in decoded]
    return Result(" ".join(t for t in texts if t), finish - release, sum(s for (_, s), _ in decoded),
                  len(segments), len(" ".join(t for t in texts if t)))


def cut_pieces(audio, **params):
    """[(start, end)] sample ranges from the Segmenter; a piece is ready at end / SR (the tail at release)."""
    from live_decode import Segmenter
    segmenter = Segmenter(**params)
    pieces, start, fed = [], 0, 0
    for offset in range(0, len(audio), CHUNK):
        chunk = audio[offset:offset + CHUNK]
        fed += len(chunk)
        segment = segmenter.feed(chunk)
        if segment is not None:
            pieces.append((start, start + len(segment)))
            start += len(segment)
    if start < len(audio):
        pieces.append((start, len(audio)))
    return pieces


def _context_norm_run(context):
    """Decode with the log-mel normalized by the stats of context + clip (fermion's front end otherwise)."""
    def run(speech, audio):
        import torch
        from fermion._speech.engine_phonon2_cpu import HOP, LOG_GUARD, N_FFT, PREEMPH, WIN

        def log_mel(wave):
            full = np.concatenate([context, np.asarray(wave, dtype=np.float32)])
            x = torch.as_tensor(full)[None]
            x = torch.cat([x[:, :1], x[:, 1:] - PREEMPH * x[:, :-1]], dim=1)
            st = torch.stft(x, N_FFT, hop_length=HOP, win_length=WIN, window=speech._window,
                            return_complex=True, pad_mode="constant")
            mag = torch.view_as_real(st)
            mag = torch.sqrt(mag.pow(2).sum(-1)).pow(2)
            mel = torch.log(speech._melf @ mag + LOG_GUARD).permute(0, 2, 1)
            n = mel.shape[1]
            mean = mel.mean(1, keepdim=True)
            var = ((mel - mean) ** 2).sum(1) / (n - 1)
            mel = (mel - mean) / (torch.sqrt(var).unsqueeze(1) + 1e-5)
            frames = 1 + len(wave) // HOP
            return mel[:, -frames:], torch.ones((1, frames), dtype=torch.long)

        speech._log_mel = log_mel
        try:
            return speech.transcribe_array(audio)[0]
        finally:
            del speech._log_mel
    return run


def ctxnorm(decoder, audio, context_sec=30.0, **params):
    """Live pieces, each normalized with the stats of up to context_sec of audio before it."""
    from live_decode import pad_short
    texts, jobs, cpu = [], [], 0.0
    for start, end in cut_pieces(audio, **params):
        context = audio[max(0, start - int(context_sec * SR)):start]
        context = context[len(context) % 160:]
        piece = pad_short(audio[start:end])
        if len(context):
            digest = hashlib.sha1(context.tobytes()).hexdigest()[:12]
            text, seconds = decoder.decode(piece, f"ctxnorm:{digest}", _context_norm_run(context))
        else:
            text, seconds = decoder.decode(piece)
        texts.append(text)
        jobs.append((end / SR, seconds))
        cpu += seconds
    release = len(audio) / SR
    text = " ".join(t for t in texts if t)
    return Result(text, simulate(jobs, release) - release, cpu, len(jobs), len(text))


def rolling(decoder, audio, commit_sec=20.0, max_window_sec=35.0, release="suffix", **params):
    """Fine pieces from the Segmenter; a window commits once it reaches commit_sec."""
    pieces = cut_pieces(audio, **params)
    windows, current = [], []
    for index, (start, end) in enumerate(pieces):
        if current and (end - pieces[current[0]][0]) / SR > max_window_sec:
            windows.append(current)
            current = []
        current.append(index)
        if (end - pieces[current[0]][0]) / SR >= commit_sec:
            windows.append(current)
            current = []
    if current:
        windows.append(current)
    return progressive(decoder, audio, pieces, windows, release)


def tiered(decoder, audio, release="suffix", fine_pause=0.3, fine_min=2.0, **coarse):
    """Coarse segments (cut only at long pauses) are the committed windows; fine cuts at short pauses
    inside them trigger speculative prefix decodes, so at release only the last fine piece is new."""
    coarse.setdefault("pause_sec", 1.0)
    coarse_ends = [end for _, end in cut_pieces(audio, **coarse)]
    fine_ends = [end for _, end in cut_pieces(audio, pause_sec=fine_pause, min_segment_sec=fine_min)]
    ends = sorted(set(coarse_ends) | set(fine_ends))
    pieces, start = [], 0
    for end in ends:
        pieces.append((start, end))
        start = end
    windows, current, boundaries = [], [], set(coarse_ends)
    for index, (_, end) in enumerate(pieces):
        current.append(index)
        if end in boundaries:
            windows.append(current)
            current = []
    if current:
        windows.append(current)
    return progressive(decoder, audio, pieces, windows, release)


def progressive(decoder, audio, pieces, windows, release="suffix"):
    """Re-decode each open window's prefix (pieces 0..k) whenever a piece ends and the decoder is free;
    the newest request per window wins, older windows first. At release, decode what no finished prefix
    decode covers: only the uncovered suffix (release=suffix), or the whole last window (full)."""
    from live_decode import pad_short
    window_of = {piece: w for w, members in enumerate(windows) for piece in members}

    def clip(w, first, last):
        return pad_short(audio[pieces[windows[w][first]][0]:pieces[windows[w][last]][1]])

    release_t = len(audio) / SR
    requests = [(pieces[i][1] / SR, window_of[i], windows[window_of[i]].index(i)) for i in range(len(pieces) - 1)]
    done: dict[int, tuple[int, str]] = {}
    pending: dict[int, int] = {}
    free, cursor, cpu = 0.0, 0, 0.0
    while True:
        while cursor < len(requests) and requests[cursor][0] <= free:
            _, w, k = requests[cursor]
            pending[w] = k
            cursor += 1
        if not pending:
            if cursor == len(requests):
                break
            free = requests[cursor][0]
            continue
        if free >= release_t:
            break
        w = min(pending)
        k = pending.pop(w)
        text, seconds = decoder.decode(clip(w, 0, k))
        done[w] = (k, text)
        free += seconds
        cpu += seconds
    texts = []
    free = max(free, release_t)
    for w, members in enumerate(windows):
        covered, text = done.get(w, (-1, ""))
        last = len(members) - 1
        if covered < last:
            if release == "full" and w == len(windows) - 1:
                text, seconds = decoder.decode(clip(w, 0, last))
            else:
                suffix, seconds = decoder.decode(clip(w, covered + 1, last))
                text = f"{text} {suffix}".strip()
            free += seconds
            cpu += seconds
        texts.append(text)
    text = " ".join(t for t in texts if t)
    return Result(text, free - release_t, cpu, len(pieces), len(text))


def whole2(decoder, audio, pad=0.0):
    """whole() through the timed decode, optionally with leading silence."""
    words, seconds = decoder.decode_words(audio, pad)
    text = " ".join(t for t, _, _ in words)
    return Result(text, seconds, seconds, 1, len(text))


def tiered2(decoder, audio, pad=0.0, release="suffix", ctx=2.0, splice=0.15, shift=0.0,
            fine_pause=0.3, fine_min=2.0, **coarse):
    """tiered() with word timings, so the release seam can be decoded with context and spliced.

    pad      seconds of digital silence in front of every decode
    release  suffix: decode only the uncovered rest (tiered default)
             full:   re-decode the whole last window
             ctx:    decode the rest plus `ctx` s of audio before it; keep the prefix's words that start
                     before (seam - splice) and the new decode's words that start after it
    shift    move each final cut `shift` s back into its pause, so the next window starts in silence
    """
    coarse.setdefault("pause_sec", 1.0)
    shift_n = int(shift * SR)
    raw_coarse = [end for _, end in cut_pieces(audio, **coarse)]
    coarse_ends = [end - shift_n if end < len(audio) else end for end in raw_coarse]
    ready_at = {end - shift_n: end / SR for end in raw_coarse}
    fine_ends = [end for _, end in cut_pieces(audio, pause_sec=fine_pause, min_segment_sec=fine_min)]
    ends = sorted(set(coarse_ends) | set(fine_ends))
    pieces, start = [], 0
    for end in ends:
        if end > start:
            pieces.append((start, end))
            start = end
    windows, current, boundaries = [], [], set(coarse_ends)
    for index, (_, end) in enumerate(pieces):
        current.append(index)
        if end in boundaries:
            windows.append(current)
            current = []
    if current:
        windows.append(current)

    window_of = {piece: w for w, members in enumerate(windows) for piece in members}
    release_t = len(audio) / SR

    def span(w, first, last):
        return pieces[windows[w][first]][0], pieces[windows[w][last]][1]

    def words_of(lo, hi):
        from live_decode import pad_short
        return decoder.decode_words(pad_short(audio[lo:hi]), pad)

    requests = sorted((ready_at.get(pieces[i][1], pieces[i][1] / SR), window_of[i], windows[window_of[i]].index(i))
                      for i in range(len(pieces) - 1))
    done: dict[int, tuple[int, list]] = {}
    pending: dict[int, int] = {}
    free, cursor, cpu = 0.0, 0, 0.0
    while True:
        while cursor < len(requests) and requests[cursor][0] <= free:
            _, w, k = requests[cursor]
            pending[w] = k
            cursor += 1
        if not pending:
            if cursor == len(requests):
                break
            free = requests[cursor][0]
            continue
        if free >= release_t:
            break
        w = min(pending)
        k = pending.pop(w)
        lo, hi = span(w, 0, k)
        words, seconds = words_of(lo, hi)
        done[w] = (k, words)
        free += seconds
        cpu += seconds

    texts = []
    free = max(free, release_t)
    for w, members in enumerate(windows):
        covered, words = done.get(w, (-1, []))
        last = len(members) - 1
        w_lo, w_hi = span(w, 0, last)
        if covered < last:
            seam = pieces[members[covered + 1]][0]
            if release == "full" or covered < 0:
                words, seconds = words_of(w_lo, w_hi)
            elif release == "ctx":
                lo = max(w_lo, seam - int(ctx * SR))
                new, seconds = words_of(lo, w_hi)
                cut = (seam - w_lo) / SR - splice
                words = ([x for x in words if x[1] < cut]
                         + [(t, s + (lo - w_lo) / SR, e + (lo - w_lo) / SR) for t, s, e in new
                            if s + (lo - w_lo) / SR >= cut])
            else:
                new, seconds = words_of(seam, w_hi)
                words = words + [(t, s + (seam - w_lo) / SR, e) for t, s, e in new]
            free += seconds
            cpu += seconds
        texts.append(" ".join(t for t, _, _ in words))
    text = " ".join(t for t in texts if t)
    return Result(text, free - release_t, cpu, len(pieces), len(text))


STRATEGIES = {"whole": whole, "live": live, "ctxnorm": ctxnorm, "rolling": rolling, "tiered": tiered,
              "tiered2": tiered2, "whole2": whole2}


def parse_strategy(spec):
    match = re.fullmatch(r"(\w+)(?:\((.*)\))?", spec)
    name, arg_text = match.group(1), match.group(2) or ""
    kwargs = {}
    for item in filter(None, (a.strip() for a in arg_text.split(","))):
        key, value = item.split("=")
        kwargs[key] = json.loads(value) if value[:1] in "[{\"" else (
            value if re.fullmatch(r"[a-z_]+", value) and value not in ("true", "false") else json.loads(value))
    return name, kwargs


# ------------------------------------------------------------------ main
def evaluate(decoder, talks, spec):
    name, kwargs = parse_strategy(spec)
    function = STRATEGIES[name]
    errors = words = 0
    latencies, cpu, audio_seconds, segments, chars = [], 0.0, 0.0, 0, []
    for talk in talks:
        results = [function(decoder, session, **kwargs) for session in talk.sessions]
        reference = normalize(talk.reference)
        errors += edit_distance(reference, normalize(" ".join(r.text for r in results)))
        words += len(reference)
        latencies += [r.latency for r in results]
        chars += [r.typed_after_release for r in results]
        cpu += sum(r.cpu for r in results)
        audio_seconds += sum(len(s) / SR for s in talk.sessions)
        segments += sum(r.segments for r in results)
    latencies.sort()
    return {"strategy": spec, "wer": errors / words, "words": words, "sessions": len(latencies),
            "lat_p50": statistics.median(latencies), "lat_p90": latencies[int(0.9 * (len(latencies) - 1))],
            "lat_max": latencies[-1], "type_p50": statistics.median(chars) * TYPE_SEC_PER_CHAR,
            "cpu_per_audio_s": cpu / audio_seconds, "seg_per_min": segments / (audio_seconds / 60)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="ted-dev", choices=["ted-dev", "ted-test", "ls-clean"])
    parser.add_argument("--talks", type=int, default=4)
    parser.add_argument("--session-sec", type=float, default=60.0)
    parser.add_argument("--threads", type=int)
    parser.add_argument("--wall", action="store_true", help="simulate with measured decode times, not the cost model")
    parser.add_argument("--strategy", nargs="+", default=["whole", "live"])
    parser.add_argument("--json", help="append results (one json per line)")
    args = parser.parse_args()

    talks = load_data(args.data, args.talks, args.session_sec)
    total = sum(len(s) for t in talks for s in t.sessions) / SR
    print(f"{args.data}: {len(talks)} talks, {sum(len(t.sessions) for t in talks)} sessions, "
          f"{total / 60:.1f} min, session ~{args.session_sec:.0f}s", file=sys.stderr)
    decoder = Decoder(args.threads, args.wall)
    header = (f"{'strategy':<52} {'WER':>6} {'lat p50':>8} {'p90':>6} {'max':>6} {'type p50':>8} "
              f"{'cpu/s':>6} {'seg/min':>7}")
    print(header)
    print("-" * len(header))
    for spec in args.strategy:
        start = time.perf_counter()
        row = evaluate(decoder, talks, spec)
        row.update(data=args.data, talks=args.talks, session_sec=args.session_sec,
                   threads=decoder.threads, wall=time.perf_counter() - start)
        print(f"{spec:<52} {row['wer']:>6.2%} {row['lat_p50']:>7.2f}s {row['lat_p90']:>5.2f}s "
              f"{row['lat_max']:>5.2f}s {row['type_p50']:>7.2f}s {row['cpu_per_audio_s']:>6.3f} "
              f"{row['seg_per_min']:>7.1f}", flush=True)
        if args.json:
            with open(args.json, "a") as fh:
                fh.write(json.dumps(row) + "\n")


if __name__ == "__main__":
    main()
