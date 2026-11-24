#!/usr/bin/env python3
"""Previous (decode everything after release) vs live (decode at pauses while speaking).

Both modes see the same clip and call the same decode as dictate.py:
`speech.transcribe_array(audio)[0]`.

  previous  the whole clip is decoded after release; latency = that decode.
  live      the clip is fed in 100 ms chunks AT REAL-TIME PACE through
            live_decode.LiveDecoder (segments decode in the background as
            in the app); latency = release -> full text ready.

Utterances are joined with --gap seconds of silence, a stand-in for a speaker's
pauses. A paced run takes as long as its audio.

    /home/ntlpt24/main/bin/python bench/compare.py
    /home/ntlpt24/main/bin/python bench/compare.py --lengths 10 60 --runs 1 --gap 0.8
"""
import argparse
import json
import statistics
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bench.run import SR, build_clip, load_clips, load_model, normalize, wer  # noqa: E402
from live_decode import LiveDecoder, TieredSegmenter  # noqa: E402

CHUNK = 1600


def run_previous(decode, audio):
    start = time.perf_counter()
    text = decode(audio)
    return time.perf_counter() - start, text


def run_live(decode, audio, pause_sec):
    finished = threading.Event()
    decoder = LiveDecoder(decode, lambda session: finished.set(),
                          segmenter_factory=lambda: TieredSegmenter(pause_sec=pause_sec))
    session = decoder.start()
    start = time.perf_counter()
    for index, offset in enumerate(range(0, len(audio), CHUNK)):
        delay = start + (index + 1) * CHUNK / SR - time.perf_counter()
        if delay > 0:
            time.sleep(delay)
        decoder.feed(session, audio[offset:offset + CHUNK])
    released = time.perf_counter()
    pending = sum(w.covered < (w.end or session.samples) for w in session.windows)
    decoder.finish(session)
    finished.wait()
    return time.perf_counter() - released, session.text, len(session.texts), pending


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--lengths", type=float, nargs="+", default=[5, 10, 20, 30, 60, 120])
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--gap", type=float, default=0.8, help="silence between utterances (default 0.8 s)")
    parser.add_argument("--pause-sec", type=float, default=1.0)
    parser.add_argument("--json")
    args = parser.parse_args()

    clips = load_clips()
    speech = load_model()

    def decode(audio):
        return speech.transcribe_array(audio)[0].strip()

    decode(build_clip(clips, 3)[0])  # warm-up

    header = (f"{'audio':>7} | {'previous':>9} {'WER':>6} | {'live':>7} {'WER':>6} {'segs':>5} {'queued':>6}"
              f" | {'faster':>7}")
    print(header)
    print("-" * len(header))
    rows = []
    for target in args.lengths:
        audio, ref = build_clip(clips, target, gap_sec=args.gap)
        seconds = len(audio) / SR
        previous = [run_previous(decode, audio) for _ in range(args.runs)]
        live = [run_live(decode, audio, args.pause_sec) for _ in range(args.runs)]
        previous_s = statistics.median(p[0] for p in previous)
        live_s = statistics.median(l[0] for l in live)
        row = {"audio_s": seconds, "previous_s": previous_s, "previous_wer": wer(ref, previous[0][1]),
               "live_s": live_s, "live_wer": wer(ref, live[0][1]), "segments": live[0][2],
               "queued_at_release": live[0][3], "ref_words": len(normalize(ref)),
               "previous_text": previous[0][1], "live_text": live[0][1]}
        rows.append(row)
        print(f"{seconds:>6.1f}s | {previous_s:>8.2f}s {row['previous_wer']:>6.1%} | {live_s:>6.2f}s "
              f"{row['live_wer']:>6.1%} {row['segments']:>5} {row['queued_at_release']:>6} | "
              f"{previous_s / live_s:>6.1f}x", flush=True)

    words = sum(r["ref_words"] for r in rows)
    for mode in ("previous", "live"):
        pooled = sum(r[f"{mode}_wer"] * r["ref_words"] for r in rows) / max(1, words)
        print(f"pooled WER {mode}: {pooled:.2%} over {words} words", file=sys.stderr)
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
