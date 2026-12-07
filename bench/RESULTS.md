# Benchmarks: decoding strategies (two-tier branch)

`bench/eval.py`, 2026-11-25. Data: TED-LIUM long-form dev (distil-whisper), first 4 talks cut into
34 dictation sessions of about 60 s at their quietest point (32.7 min, 6,000+ words). WER with Whisper's English
text normalizer. Phonon-2 on the CPU engine, 8 threads, i5-1135G7.

**Latency** is the time from release until the full text is decoded, from a simulated decode timeline: one decoder,
work in arrival order, decode cost = 0.02 s per call + 0.049 s per audio second (fitted from clean runs; the
laptop was too loaded for reliable wall-clock numbers). Decoded texts are real model outputs. **cpu/s** is decoder
busy time per second of audio. Typing (`type p50`, 0.76 s) is the old `xdotool type`; paste makes it ~0.04 s
(see RESULTS-speed.md).

```
python bench/eval.py --data ted-dev --talks 4 --strategy "whole()" "tiered()"
```

## Results

| strategy | what it does | WER | latency p50 | p90 | max | cpu/s |
|---|---|---|---|---|---|---|
| `whole()` | main: decode everything after release | **2.92%** | 2.96 s | 3.24 s | 3.39 s | 0.049 |
| `live()` | first live branch: cut at 0.6 s pauses (min 4 s), decode pieces | 4.12% | 0.34 s | 1.18 s | 1.45 s | 0.051 |
| **`tiered()`** | **this branch**: final cuts at 1 s pauses, speculative decodes at 0.3 s | **3.05%** | **0.17 s** | 0.93 s | 1.34 s | 0.177 |
| `tiered(fine_pause=0.2)` | speculative at 0.2 s | 3.07% | 0.13 s | 0.93 s | 1.46 s | 0.200 |
| `tiered(min_segment_sec=12)` | windows at least 12 s | 3.07% | 0.17 s | 0.93 s | 1.27 s | 0.187 |
| `tiered(pause_sec=0.8)` | final cuts at 0.8 s | 3.23% | 0.18 s | 1.00 s | 1.35 s | 0.167 |
| `tiered(release=full)` | re-decode the whole last window on release | 2.92% | 0.91 s | 1.94 s | 2.64 s | 0.189 |
| `live(min_segment_sec=2)` | | 4.18% | 0.26 s | 1.18 s | 1.45 s | 0.051 |
| `live(min_segment_sec=8)` | | 4.57% | 0.44 s | 1.22 s | 1.40 s | 0.051 |
| `live(min_segment_sec=12)` | | 3.97% | 0.52 s | 1.08 s | 1.30 s | 0.050 |
| `live(min_segment_sec=16)` | | 3.51% | 0.73 s | 1.05 s | 1.37 s | 0.050 |
| `live(min_segment_sec=24)` | | 2.84% | 0.85 s | 1.12 s | 1.46 s | 0.050 |
| `live(pause_sec=0.3)` | | 4.38% | 0.17 s | 0.26 s | 0.32 s | 0.053 |
| `live(pause_sec=1.0)` | | 2.91% | 0.85 s | 1.22 s | 1.46 s | 0.050 |
| `live(gate_ratio=0.08)` | stricter silence gate | 3.02% | 0.57 s | 1.22 s | 1.46 s | 0.051 |
| `live(gate_ratio=0.3)` | looser silence gate | 3.70% | 0.27 s | 1.08 s | 1.48 s | 0.051 |
| `live(max_segment_sec=20)` | | 4.15% | 0.36 s | 0.67 s | 0.94 s | 0.051 |
| `rolling()` | re-decode the open window, commit every 20 s | 3.89% | 0.45 s | 1.18 s | 1.45 s | 0.075 |
| `rolling(commit_sec=28)` | | 3.21% | 0.50 s | 1.30 s | 1.50 s | 0.085 |
| `rolling(pause_sec=0.3)` | | 3.38% | 0.19 s | 0.67 s | 1.19 s | 0.116 |
| `ctxnorm()` | live, mel normalized with 30 s of preceding audio | 3.88% | 0.34 s | 1.18 s | 1.45 s | 0.051 |

## Real model, real time (`bench/compare.py`, wall clock)

The app's own `LiveDecoder` + `TieredSegmenter`, fed 100 ms chunks at real-time pace, LibriSpeech utterances
joined with 0.8 s gaps. Release -> full text:

| audio | v1 (decode after release) | two-tier | faster |
|---|---|---|---|
| 11.5 s | 0.65 s | 0.06 s | 11.6x |
| 35.5 s | 2.40 s | 0.08 s | 30.0x |
| 65.7 s | 3.12 s | 0.07 s | 42.6x |

Pooled WER over these 261 words: 2.68% v1, 3.07% two-tier (one extra error).

## What the numbers say

- The live branch lost accuracy at its seams: short pauses fall inside sentences. Seams only at pauses of 1 s
  or more (`live(pause_sec=1.0)`: 2.91%) or windows of 24 s or more (2.84%) match whole-clip decoding (2.92%).
  Segment length alone is not monotonic (8 s was worse than 4 s); where the cut falls matters more.
- Those settings leave a long tail at release (0.85 s median). `tiered` keeps the accurate seams and decodes the
  open window in the background at every short pause, so on release only the audio after the last short pause
  is new: 0.17 s median, 17x faster than `whole`, for +0.13 points WER.
- The +0.13 points come from the one seam at the last short pause. `release=full` removes it (2.92%) but brings
  the median back to 0.91 s.
- Cost: the decoder is busy ~18% of the time while you talk (vs ~5%); each short pause re-decodes the open window.
- Fixed-length commits (`rolling`) seam at arbitrary points and lose accuracy. Context normalization helps
  live a little (4.12 -> 3.88%) but does not fix seams.

Not tried yet: splicing the release decode onto the window text with one piece of overlap (`release=overlap`
in exp/context), a minimum amount of new audio per speculative decode (lower CPU), held-out ted-test and
LibriSpeech confirmation.

## The release seam (2026-12-07, `tiered2`)

`tiered2` is `tiered` with word timings, so the release decode can take context and be spliced. Same data
(ted-dev, 4 talks, 34 sessions), same cost model.

```
python bench/eval.py --strategy "whole2()" "tiered2()" "tiered2(release=ctx,ctx=2.0)"
```

| strategy | what it does | WER | latency p50 | p90 | max | cpu/s |
|---|---|---|---|---|---|---|
| `whole2()` | decode everything after release | 2.92% | 2.96 s | 3.24 s | 3.39 s | 0.049 |
| `tiered2()` | the rest after the last speculative decode, decoded alone | 3.05% | 0.17 s | 0.93 s | 1.34 s | 0.177 |
| `tiered2(release=full)` | re-decode the whole last window | 2.91% | 0.93 s | 1.94 s | 2.64 s | 0.189 |
| `tiered2(release=ctx,ctx=1.0)` | the rest + 1 s before the seam, spliced by word start times | 2.92% | 0.22 s | 0.97 s | 1.36 s | 0.178 |
| **`tiered2(release=ctx,ctx=2.0)`** | **the rest + 2 s before the seam (shipped)** | **2.91%** | **0.25 s** | 1.01 s | 1.41 s | 0.179 |
| `tiered2(release=ctx,ctx=4.0)` | the rest + 4 s | 2.91% | 0.35 s | 1.11 s | 1.51 s | 0.180 |
| `tiered2(release=ctx,ctx=2.0,pad=0.25)` | + 0.25 s digital silence before every decode | 3.00% | 0.27 s | 1.04 s | 1.44 s | 0.183 |
| `tiered2(release=ctx,ctx=2.0,shift=0.5)` | final cuts moved 0.5 s back into the pause | 3.86% | 0.26 s | 1.04 s | 1.44 s | 0.174 |

- The whole 0.13-point gap between `tiered` and `whole` was the release seam: the tail decoded cold, mid-phrase,
  with its own mel normalization (in the wild: "without l losing the Speed."). 1-2 s of context closes it.
- The splice point is 0.15 s before the seam, inside the short pause that made the seam, so the two decodes
  agree on which side a word falls.
- Leading digital silence and moving the final cuts into the pause both hurt; not shipped.
- Not tried: greedy TDT is the only decoder on the CPU engine (no beam search); hotwords for names and
  jargon; the Phonon-2.5 English model.
