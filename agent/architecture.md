# Architecture (dictate.py)

## Startup order (all at module import; nothing is behind `main()`)

1. argparse (`--tap-sec 0.4`, `--min-sec 0.3`, `--pause-sec 0.6`, `--device`, `--no-hud`; env overrides `PHONON_*`).
2. **Model load (blocking, ~45 s cold).** `fermion.transcribe._resolve("phonon-2")` → `fetch.ensure` (download/unpack
   into `~/.cache/fermion/speech`) → `backends.resolve` → `"cpu"` on Linux → `backends.load(...)`. These are
   **private fermion APIs** (`_speech`, `_resolve`), so a fermion upgrade can break them.
3. Prune old transcripts and load `latest.txt` into `latest_transcript` (used by Ctrl+Alt+V).
4. Make a `QApplication` and a `MiniHud`, unless `--no-hud` is set or there is no display.
5. Create the `LiveDecoder` (decoder thread). Start the `capture_worker` thread. List leftover
   `audio/session-*.pcm` files and transcribe them on a `recover` thread (saved as transcripts, not typed).
   Start the `x11_worker` daemon thread. It grabs the keys and runs the event loop.
6. Open `sd.InputStream(16 kHz, mono, float32, blocksize=1600 = 100 ms)` → `on_audio` callback.
7. The main thread runs `_app.exec_()` (Qt), with a 250 ms no-op QTimer so SIGINT/SIGTERM handlers still run.
   Without the HUD it runs a `sleep` loop instead.

F9 is grabbed only after the model has loaded. Before that, F9 still reaches other apps.

## Threads

| thread | does | touches |
|--------|------|---------|
| main (Qt) | HUD paint, a 120 ms poll of `_pending_state` | hud only |
| PortAudio callback | `on_audio`: if a session is recording, puts `(session, chunk)` on `chunks` (no I/O) | `session` under `state_lock` |
| capture | `chunks.get()` → `live.feed` (append to .pcm, segment at pauses) or `live.finish` on the `None` sentinel | Segmenter, .pcm file |
| live-decoder | decodes queued segments FIFO with `decode()`; at a session's end calls `session_done` (save, type, HUD) | the model, transcripts |
| x11_worker | `d.next_event()` loop; reconnects every 2 s when X drops (and finishes the current recording) | calls `hotkey_press/release`, paste |
| recover | transcribes leftover .pcm files from a crash at startup | the model (via `_lock`) |

The mic is **always open**. A chunk is only kept when `session` is set.

## Live decoding (live_decode.py)

- `Segmenter.feed(chunk)` gets 100 ms chunks. A chunk is quiet if RMS < max(0.004, 0.18 × loudest chunk of the
  segment). Cut when the segment is ≥ 4 s long, has had speech, and has had ≥ `pause_sec` (0.6 s) of quiet.
  At 30 s it is cut after the quietest chunk in the second half. Segments are contiguous (concatenated, they
  equal the input), so no audio is lost.
- `LiveDecoder`: one decode thread, a FIFO of `(session, segment | END)`. Typing happens on that thread, so
  sessions are typed in the order they ended. A segment error is recorded; the rest still decode; the .pcm is kept.
- `Session.audio_path`: `~/.local/share/phonon-dictation/audio/session-*.pcm` (int16, 0600). It is deleted after
  the transcript is saved, or when the session is discarded (< `min_sec`).
- On release: the capture thread flushes the tail as a last segment, so latency ≈ decode of the tail
  (plus any segment still queued).

## F9 state machine

```
idle --F9 down--> start_recording (frames.clear, recording=True, press_t=now, HUD listening)
F9 up, held >= tap_sec  -> "hold"    -> finish_recording (thread)
F9 up, held <  tap_sec  -> session_on=True (keep recording, hands-free)
session: F9 down        -> ignored (already_session)
session: F9 up          -> session_on=False, "session" -> finish_recording
```

- X auto-repeat sends fake release+press pairs. `is_key_down()` asks `query_keymap` whether the key is really still
  down, and `f9_down` drops repeated presses.
- The grabs cover the CapsLock/NumLock variants (`LockMask`, `Mod2Mask`).
- Ctrl+Alt+V types `latest_transcript` with no leading space. `paste_key_down` blocks repeats.
- `finish_recording`: detaches the session and puts the `None` sentinel on `chunks`, so all audio before the release
  is fed first. Sessions shorter than `min_sec` are discarded. Otherwise the segment texts are joined with spaces →
  saved → `type_text`. There is no length cap anymore (the old `--max-sec 300` cut kept only the tail).

## Typing

`xdotool type --clearmodifiers --delay 1 -- text`. Keystrokes are simulated one by one (no clipboard). A global
`_at_bol` adds a leading space between consecutive dictations unless the last text ended in `\n`. It never looks at the
real cursor context. The subprocess timeout is 60 s.

## HUD (hud_basic.py)

170×40 pill at the top-centre of the screen under the cursor. Flags: frameless, stays on top, Tool,
DoesNotAcceptFocus, translucent, transparent to mouse events. States: listening (red), working (amber),
done (green, hides after 1.2 s), error (red "Failed", hides after 1.5 s). Thread safety: workers only set
`_pending_state`; Qt applies it in a timer. There are no signals.

## Transcripts (transcripts.py)

Dir: `${XDG_DATA_HOME:-~/.local/share}/phonon-dictation/transcripts/` (0700). Each save writes
`<UTC-iso>-<time_ns>.txt` plus `latest.txt` (both 0600, written as temp file → fsync → `os.replace`), then prunes
files by mtime older than 2 days. The glob `*.txt` matches `latest.txt` too, so the last transcript is gone after
2 idle days.
