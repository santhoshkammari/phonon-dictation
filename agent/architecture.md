# Architecture (dictate.py)

## Startup order (all at module import; nothing is behind `main()`)

1. argparse (`--tap-sec 0.4`, `--min-sec 0.3`, `--pause-sec 1.0`, `--fine-pause-sec 0.3`, `--insert paste`, `--device`, `--no-hud`; env overrides `PHONON_*`).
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

The shortcut (`--hotkey`, default ctrl+space) is grabbed only after the model has loaded. Before that it still
reaches other apps.

## Threads

| thread | does | touches |
|--------|------|---------|
| main (Qt) | HUD paint, a 120 ms poll of `_pending_state` | hud only |
| PortAudio callback | `on_audio`: if a session is recording, puts `(session, chunk)` on `chunks` (no I/O) | `session` under `state_lock` |
| capture | `chunks.get()` → `live.feed` (append to .pcm, keep the chunk, cut at pauses) or `live.finish` on the `None` sentinel | TieredSegmenter, .pcm file |
| live-decoder | speculative window decodes while recording, the uncovered rest after release; then `session_done` (save, insert, HUD) | the model, transcripts |
| x11_worker | `d.next_event()` loop; reconnects every 2 s when X drops (and finishes the current recording) | calls `hotkey_press/release`, paste |
| recover | transcribes leftover .pcm files from a crash at startup | the model (via `_lock`) |

The mic is **always open**. A chunk is only kept when `session` is set.

## Live decoding (live_decode.py): two-tier

- `Segmenter.feed(chunk)` gets 100 ms chunks. A chunk is quiet if RMS < max(0.004, 0.18 × loudest chunk of the
  segment). Cut when the segment is ≥ min long, has had speech, and has had ≥ pause of quiet. At 30 s it is cut
  after the quietest chunk in the second half. Segments are contiguous, so no audio is lost.
- `TieredSegmenter` runs two Segmenters over the same chunks and returns sample offsets:
  **final** cuts (pause 1.0 s, min 4 s) and **speculative** cuts (pause 0.3 s, min 2 s).
- A session is a list of `Window`s split at final cuts. `window.text` covers `audio[start:covered]`.
  A speculative cut sets `window.wanted`; a final cut closes the window and asks for a decode of all of it.
- `LiveDecoder` has one decode thread and a `Condition`. While recording it decodes the oldest window with a
  request, from the window start to its newest request (older requests are dropped), and replaces the text.
  After `finish()` it stops speculating and decodes, per window, only `audio[covered:end]`, appending the text.
  Then `on_done`. An older released session always goes before the next recording's speculative work.
- Why: seams at short pauses cost accuracy (4.12% WER with 0.6 s cuts vs 2.92% whole); seams only at 1 s pauses
  match whole-clip accuracy. The speculative decodes keep the release tail to ~1-2 s. See findings.md.
- A failed speculative decode is ignored (the release decode covers it); a failed release decode is recorded in
  `session.errors` and the .pcm is kept.
- `Session.audio_path`: `~/.local/share/phonon-dictation/audio/session-*.pcm` (int16, 0600). It is deleted after
  the transcript is saved, or when the session is discarded (< `min_sec`). The chunks are also kept in memory
  (`Session.audio(start, end)`), about 3.8 MB per minute.
- Decoder load: about 18% busy while you speak (8 threads), vs about 5% before.

## Hotkey state machine

```
idle --hotkey down--> start_recording (frames.clear, recording=True, press_t=now, HUD listening)
hotkey up, held >= tap_sec  -> "hold"    -> finish_recording (thread)
hotkey up, held <  tap_sec  -> session_on=True (keep recording, hands-free)
session: hotkey down        -> ignored (already_session)
session: hotkey up          -> session_on=False, "session" -> finish_recording
```

- X auto-repeat sends fake release+press pairs. `is_key_down()` asks `query_keymap` whether the key is really still
  down, and `hotkey_down` drops repeated presses.
- The grabs cover the CapsLock/NumLock variants (`LockMask`, `Mod2Mask`).
- Ctrl+Alt+V types `latest_transcript` with no leading space. `paste_key_down` blocks repeats.
- `finish_recording`: detaches the session and puts the `None` sentinel on `chunks`, so all audio before the release
  is fed first. Sessions shorter than `min_sec` are discarded. Otherwise the window texts are joined with spaces →
  saved → `type_text`. There is no length cap anymore (the old `--max-sec 300` cut kept only the tail).

## Typing (insert.py)

`insert(text, args.insert)`. Default `paste`: put the text on the clipboard with xclip, press Ctrl+V
(Ctrl+Shift+V in terminals, by WM_CLASS via xprop), and put the old clipboard text back 1 s later unless the user
copied something meanwhile. It types with `xdotool type --delay 1` instead when the clipboard holds non-text
(image, files), the window is xterm/urxvt/st, or any paste step fails. Paste is ~0.04 s for 3,000 chars; typing is
0.8-2.4 s per 1,000. A global `_at_bol` adds a leading space between consecutive dictations unless the last text
ended in `\n`.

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
