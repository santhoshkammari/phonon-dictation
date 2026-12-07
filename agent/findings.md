# Findings for the optimized version (2026-11-25)

## Measured from the live log (i5-1135G7, 8 threads)

| audio | decode after release | realtime factor |
|-------|----------------------|-----------------|
| 49.2 s | 2.3 s | ~21× |
| 135.2 s | 10.6 s | ~13× |
| 223.2 s | 13.1 s | ~17× |

Cold start is ~45 s (imports + model). Idle RSS is ~1.2 GB.

## Baseline benchmark (`bench/run.py`, 2026-11-25, LibriSpeech dummy read speech, warm, median of 5)

Rerun with `python bench/run.py --runs 5`. Stop nothing; the idle live engine barely competes.

| audio | latency | x-realtime | tokens | tok/s | encoder | TDT loop | WER |
|-------|---------|------------|--------|-------|---------|----------|-----|
| 5.9 s | 0.26 s | 23× | 32 | 125 | 0.21 s | 0.04 s | 0% |
| 11.0 s | 0.46 s | 24× | 53 | 114 | 0.39 s | 0.06 s | 0% |
| 23.8 s | 1.02 s | 23× | 114 | 112 | 0.90 s | 0.10 s | 0% |
| 34.0 s | 1.62 s | 21× | 159 | 98 | 1.46 s | 0.13 s | 0% |
| 63.7 s | 2.90 s | 22× | 299 | 103 | 2.59 s | 0.25 s | 4.6% |

Pooled WER is 2.8% (505 words). Model load is 33–40 s. Bench process RSS is ~2.0–2.2 GB.
- The cost is linear, ~45 ms of decode per second of audio. **The encoder takes ~89%**, the TDT loop ~9%, mel and the rest ~2%.
- tokens/s is not the bottleneck: decode time follows audio length, not output length.
- Clips over 35 s are decoded in 25–35 s windows (the 63.7 s row runs two windows).
- The first decode after load is ~2× slower (warm-up). The bench discards it.
- In the live app, decode times are a bit slower than the bench (135 s → 10.6 s, ~13×). Typing via xdotool comes on top of that.

## Where the time and cost go

1. **Release latency grows with the length of the utterance.** All decoding starts only after F9 is released. Long
   hands-free sessions (which the user does use: 2–4 minutes) wait 10+ s. The biggest lever: decode finished
   segments *during* recording (cut at pauses, as `fermion/_speech/live.py` does). Then the release only decodes the
   last few seconds.
2. **Typing is slow and fragile.** `xdotool type --delay 1` sends one keystroke per character, so 2,000 chars take
   seconds. Modifiers held at that moment, non-ASCII text and keyboard-layout quirks can corrupt it. Options: a
   clipboard paste (save and restore the clipboard), or typing in chunks.
3. **Startup is ~45 s** of torch/transformers import and model build. F9 is dead until then.
4. **Memory is ~1.2 GB** held all day for a key that is used now and then.
5. The mic stream is always open (privacy indicator, CPU wakeups). The callback also runs
   `sum(len(f) for f in frames)` on every 100 ms chunk, which is O(n) and trivial today.

## Code-structure issues

- dictate.py does all its work at module level with globals, so nothing is testable apart from transcripts.py.
- It uses private fermion APIs (`fermion._speech.backends/fetch`, `fermion.transcribe._resolve`). Pin the version or
  wrap the calls.
- `f9_down` is mutated without a lock (only the X thread touches it, so it is fine in practice).
- `_at_bol` spacing does not know the real cursor context: after a manual newline or a click elsewhere, you get a
  stray leading space.
- If a new recording finishes while an earlier decode is still running, the two queue on `_lock`, and their typing
  order follows lock acquisition. Lock acquisition is not guaranteed FIFO.
- `prune_transcripts` deletes `latest.txt` after 2 idle days (the glob matches it).
- start.sh truncates the log on every start. The autostart comment says F8.

## Not supported today

Wayland (it needs X11 grabs and xdotool), languages other than English, hotword biasing (not on the CPU decoder),
punctuation/casing control (the model outputs them), and live partial text in the HUD.

## Live decoding vs previous (`bench/compare.py`, 2026-11-25, 0.8 s pauses between utterances, real-time paced)

| audio | previous (after release) | live (after release) | segments | faster |
|-------|--------------------------|----------------------|----------|--------|
| 5.9 s | 0.69 s | 0.43 s | 1 | 1.6× |
| 11.5 s | 0.64 s | 0.31 s | 2 | 2.0× |
| 24.8 s | 1.67 s | 0.19 s | 4 | 8.6× |
| 35.5 s | 2.41 s | 0.24 s | 6 | 10.2× |
| 65.7 s | 4.11 s | 0.56 s | 10 | 7.4× |
| 123.4 s | 7.99 s | 0.85 s | 18 | 9.4× |

Pooled WER: previous 3.63%, live 4.29% (606 words; 4 words differ). The differences: a doubled "and" at one cut,
"slap on/in the back", "fact as/factor as", and "any/and the". Each segment has less context and its own
mel normalization. Lever: raise `min_segment_sec` (4 s now) to give each segment more context. The tail at
release stays short. No segment was still queued at release, so the decoder keeps up with speech.

## Strategy sweep and two-tier (2026-11-25, `bench/eval.py`, full table in bench/RESULTS.md)

34 one-minute TED dictations, simulated release latency with a fitted decode-cost model:
whole 2.92% WER / 2.96 s median; first live branch 4.12% / 0.34 s; **two-tier 3.05% / 0.17 s**; with the release tail decoded with 2 s of context and spliced by word timings,
**2.91% / 0.25 s** (shipped, 2026-12-07; bench/RESULTS.md).
Accuracy depends on where the seams fall: cut only at ≥1 s pauses. Typing became the bottleneck after that;
clipboard paste fixes it (bench/RESULTS-speed.md). The laptop is shared and often loaded (load 15, swap full):
never trust single wall-clock timings; use the cost model or repeat runs.
