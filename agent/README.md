# agent/ — notes for coding agents

The README is written for people. This folder holds what an agent needs before it changes the code.
The code is the source of truth. If a note here disagrees with the code, trust the code and fix the note.

| file | read it when |
|------|--------------|
| [architecture.md](architecture.md) | changing dictate.py: threads, the hotkey state machine, the data flow |
| [engine.md](engine.md) | touching the model or decode speed: what `fermion` really does |
| [operations.md](operations.md) | running, restarting, autostart, logs, paths on this laptop |
| [findings.md](findings.md) | planning the optimized version: measured numbers, quirks, levers |

## Summary

One Python process (`dictate.py`) loads Phonon-2 (a five-value-quantized Parakeet-TDT 0.6B,
164 MB download) through the `fermion-research` package. It runs on the CPU only. The process
keeps a microphone stream open the whole time and grabs the shortcut (default Ctrl+Space) and Ctrl+Alt+V
exclusively on X11.
Hold the shortcut and the audio is decoded in the background while you talk (two-tier: final cuts at 1 s pauses,
speculative decodes at 0.3 s pauses). Release it and only the last second or two is left to decode. The text is
pasted at the cursor through the clipboard (restored afterwards). A tap starts a hands-free session that ends on the
next tap. A PyQt5 pill shows listening / transcribing / done. Each transcript is saved as an
owner-only file and kept for 2 days.

## Files

```
dictate.py         ~440 lines. Everything runs at module level: args, model load, hotkeys, audio, capture, Qt loop
live_decode.py     Segmenter, TieredSegmenter, LiveDecoder (two-tier background decoding, .pcm safety copy)
insert.py          paste via clipboard (restored) or type with xdotool
hud_basic.py       MiniHud: frameless, click-through Qt pill; other threads set state, a 120 ms QTimer applies it
transcripts.py     save/load/prune transcripts (atomic temp+replace writes, 0600 files, 0700 dir)
start.sh / stop.sh pidfile launcher (nohup), `run` = foreground, `status`
bench/run.py       speed/WER benchmark of the exact decode call (baseline in findings.md)
bench/compare.py   previous (decode after release) vs live (two-tier), the real LiveDecoder paced in real time
bench/eval.py      WER + simulated release latency on TED/LibriSpeech dictation sessions (strategy sweeps)
bench/RESULTS.md   benchmark tables for every strategy tried
tests/             unittest: transcripts.py + live_decode.py (mock decode) (`python3 -m unittest discover -s tests -v`)
requirements.txt   torch, sounddevice, numpy, python-xlib, PyQt5, fermion-research>=0.2
```
