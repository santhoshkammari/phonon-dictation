#!/usr/bin/env python3
"""Benchmark the Phonon-2 decode exactly as dictate.py calls it.

Real read speech (LibriSpeech dummy validation set, 73 clips) is concatenated
into clips of fixed length. Each clip is decoded --runs times after one warm-up.
Reports decode latency, x-realtime, tokens/s, the encoder / TDT-loop split and WER.

    /home/ntlpt24/main/bin/python bench/run.py                # 5..60 s
    /home/ntlpt24/main/bin/python bench/run.py --lengths 10 30 --runs 5
"""
import argparse
import io
import json
import re
import statistics
import sys
import time

import numpy as np

SR = 16000
DATASET = "hf-internal-testing/librispeech_asr_dummy"


def load_clips():
    import pandas as pd
    import soundfile as sf
    from huggingface_hub import hf_hub_download

    path = hf_hub_download(DATASET, "clean/validation-00000-of-00001.parquet", repo_type="dataset")
    clips = []
    for row in pd.read_parquet(path).itertuples():
        audio, rate = sf.read(io.BytesIO(row.audio["bytes"]), dtype="float32")
        assert rate == SR, rate
        clips.append((audio, row.text))
    return clips


def build_clip(clips, seconds, gap_sec=0.3):
    """Join whole utterances (`gap_sec` of silence between) until at least `seconds` of audio; never cut a word.
    The real length is len(audio) / SR, usually a little over the target."""
    gap = np.zeros(int(gap_sec * SR), dtype=np.float32)
    parts, words, total = [], [], 0
    for audio, text in clips:
        if total >= seconds * SR:
            break
        parts += [audio, gap]
        words.append(text)
        total += len(audio) + len(gap)
    return np.concatenate(parts[:-1]), " ".join(words)


def normalize(text):
    return re.sub(r"[^a-z' ]+", " ", text.lower()).split()


def wer(ref, hyp):
    ref, hyp = normalize(ref), normalize(hyp)
    row = list(range(len(hyp) + 1))
    for i, ref_word in enumerate(ref, 1):
        prev, row[0] = row[0], i
        for j, hyp_word in enumerate(hyp, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ref_word != hyp_word))
    return row[-1] / max(1, len(ref))


def load_model():
    from fermion._speech import backends, fetch
    from fermion.transcribe import _resolve

    repo, key, pin, local_dir = _resolve("phonon-2")
    model_dir = local_dir if local_dir is not None else fetch.ensure(repo, key, pin)
    kind = backends.resolve("phonon-dictation-bench")
    return backends.load(kind, model_dir, profile=key, backend=pin["backend"], quiet=True)


def instrument(speech):
    """Wrap the C encoder and C TDT loop so each decode reports its stage times."""
    stages = {"encoder": 0.0, "tdt": 0.0}

    def timed(obj, method, stage):
        original = getattr(obj, method)

        def wrapper(*a, **k):
            start = time.perf_counter()
            try:
                return original(*a, **k)
            finally:
                stages[stage] += time.perf_counter() - start
        setattr(obj, method, wrapper)

    if getattr(speech, "_cenc", None) is not None:
        timed(speech._cenc, "forward", "encoder")
    if getattr(speech, "_ctdt", None) is not None:
        timed(speech._ctdt, "decode", "tdt")
    return stages


def rss_mb():
    for line in open("/proc/self/status"):
        if line.startswith(("VmRSS", "VmHWM")):
            yield line.split()[0].rstrip(":"), int(line.split()[1]) // 1024


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--lengths", type=float, nargs="+", default=[3, 5, 10, 20, 30, 45, 60])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--json", help="also write results here")
    args = parser.parse_args()

    clips = load_clips()
    t0 = time.perf_counter()
    speech = load_model()
    load_s = time.perf_counter() - t0
    info = speech.describe()
    stages = instrument(speech)
    print(f"model load {load_s:.1f}s · {info['runtime']} · {info['threads']} threads · "
          f"{dict(rss_mb())} MB", file=sys.stderr)

    speech.transcribe_array_detailed(build_clip(clips, 3)[0])  # warm-up

    header = f"{'audio':>6} {'latency':>8} {'p_min':>6} {'xRT':>6} {'tok':>5} {'tok/s':>6} {'enc':>6} {'tdt':>6} {'other':>6} {'WER':>6}"
    print(header)
    print("-" * len(header))
    results = []
    for seconds in args.lengths:
        audio, ref = build_clip(clips, seconds)
        seconds = len(audio) / SR
        times, encoder_times, tdt_times = [], [], []
        for _ in range(args.runs):
            stages.update(encoder=0.0, tdt=0.0)
            start = time.perf_counter()
            out = speech.transcribe_array_detailed(audio)
            times.append(time.perf_counter() - start)
            encoder_times.append(stages["encoder"])
            tdt_times.append(stages["tdt"])
        latency = statistics.median(times)
        split = {"encoder": statistics.median(encoder_times), "tdt": statistics.median(tdt_times)}
        tokens = int(getattr(out, "generation_tokens", 0) or 0)
        row = {"audio_s": seconds, "latency_s": latency, "min_s": min(times), "x_realtime": seconds / latency,
               "tokens": tokens, "tokens_per_s": tokens / latency, "encoder_s": split["encoder"],
               "tdt_s": split["tdt"], "other_s": latency - split["encoder"] - split["tdt"],
               "wer": wer(ref, out.text), "ref_words": len(normalize(ref)), "hyp": out.text}
        results.append(row)
        print(f"{seconds:>5.1f}s {latency:>7.2f}s {min(times):>5.2f}s {row['x_realtime']:>5.1f}x {tokens:>5} "
              f"{row['tokens_per_s']:>6.0f} {split['encoder']:>5.2f}s {split['tdt']:>5.2f}s "
              f"{row['other_s']:>5.2f}s {row['wer']:>6.1%}", flush=True)

    total_words = sum(r["ref_words"] for r in results)
    pooled = sum(r["wer"] * r["ref_words"] for r in results) / max(1, total_words)
    print(f"\npooled WER {pooled:.2%} over {total_words} words · peak {dict(rss_mb())} MB", file=sys.stderr)
    if args.json:
        with open(args.json, "w") as fh:
            json.dump({"load_s": load_s, "describe": info, "results": results}, fh, indent=2, default=str)


if __name__ == "__main__":
    main()
