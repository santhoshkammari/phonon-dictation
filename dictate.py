#!/usr/bin/env python3
"""Phonon Dictation — push-to-talk dictation, powered by Phonon-2.

Two ways to use the one key:

  HOLD   hold the shortcut (default Ctrl+Space), speak, release
         the utterance is typed at the cursor.

  TAP    tap the shortcut, speak, tap it again
         the session is one recording, typed at the cursor when it ends.

While you speak, every long pause (--pause-sec) closes a window whose text is
final, and every short pause (--fine-pause-sec) decodes the open window so far
in the background (live_decode.py), so on release only the last second or two
is left to decode. Each session's raw audio is kept in an owner-only .pcm file
until its transcript is saved; files a crash leaves behind are transcribed and
saved on the next start.

A press shorter than --tap-sec (default 0.4s) counts as a tap, longer is a
hold — both work without a mode flag. Everything runs locally on CPU. The
model is FermionResearch/Phonon-2 (164 MB, auto-downloaded on first run),
loaded once per process.

The shortcut (--hotkey, default ctrl+space) is grabbed EXCLUSIVELY at the X11
level, so it never reaches other apps. Typing
uses `xdotool` (X11 only). A small always-on-top pill (listening /
transcribing / done) shows state; disable it with --no-hud.

Run:
    ./start.sh
    ./start.sh run    # foreground, ctrl-c stops
"""
import argparse
import os
import queue
import signal
import sys
import threading
import time

import numpy as np
import sounddevice as sd
from Xlib import X, XK, display as xdisplay
from Xlib.error import ConnectionClosedError

from hotkey import DEFAULT as DEFAULT_HOTKEY, label as hotkey_label, split as split_hotkey
from insert import insert
from speech_models import DEFAULT as DEFAULT_MODEL, MODELS, TRANSCRIBE_CPP, engine_for, model_path
from live_decode import LiveDecoder, TieredSegmenter, audio_directory, pad_short, read_pcm16
from transcripts import (
    load_latest_transcript,
    prune_transcripts,
    save_transcript,
    transcript_directory,
)

SR = 16000
TRANSCRIPT_RETENTION_DAYS = 2

p = argparse.ArgumentParser(description="Push-to-talk dictation (Phonon-2, local CPU)")
p.add_argument("--tap-sec", type=float, default=float(os.environ.get("PHONON_TAP_SEC", 0.4)),
               help="press shorter than this = tap/session; longer = hold (default: 0.4)")
p.add_argument("--min-sec", type=float, default=0.3,
               help="recordings shorter than this are ignored (default: 0.3)")
p.add_argument("--pause-sec", type=float, default=float(os.environ.get("PHONON_PAUSE_SEC", 1.0)),
               help="quiet this long closes a window; its text is final (default: 1.0)")
p.add_argument("--fine-pause-sec", type=float, default=float(os.environ.get("PHONON_FINE_PAUSE_SEC", 0.3)),
               help="quiet this long starts a background decode of the open window (default: 0.3)")
p.add_argument("--insert", choices=["paste", "type"], default=os.environ.get("PHONON_INSERT", "paste"),
               help="paste through the clipboard (instant, clipboard restored) or type key by key (default: paste)")
p.add_argument("--model", default=os.environ.get("PHONON_MODEL", DEFAULT_MODEL),
               help=f"speech model: {', '.join(m.id for m in MODELS)} (default: {DEFAULT_MODEL})")
p.add_argument("--device", type=int, default=None, help="input device index (default: system default)")
p.add_argument("--hotkey", default=os.environ.get("PHONON_HOTKEY", DEFAULT_HOTKEY),
               help="dictation shortcut, e.g. ctrl+space, f9, alt+shift+d (default: ctrl+space)")
p.add_argument("--no-hud", action="store_true",
               default=os.environ.get("PHONON_NO_HUD", "") == "1",
               help="do not show the status pill")
p.add_argument("--serve", action="store_true",
               help="STT service mode: unix socket + in-engine wake word; no hotkey grab, HUD or typing")
p.add_argument("--serve-sock", default=os.environ.get(
                   "PHONON_SERVE_SOCK", os.path.expanduser("~/.cache/phonon-serve.sock")),
               help="AF_UNIX socket path for --serve (default: ~/.cache/phonon-serve.sock)")
args = p.parse_args()

try:
    HOTKEY_MODIFIERS, HOTKEY_KEYSYM = split_hotkey(args.hotkey)
    HOTKEY_LABEL = hotkey_label(args.hotkey)
except ValueError as error:
    p.error(f"invalid --hotkey {args.hotkey!r}: {error}")

# ------------------------------------------------------------- model load
print(f"loading {args.model}...", file=sys.stderr, flush=True)
t0 = time.time()
_lock = threading.Lock()  # decode one clip at a time

if engine_for(args.model) == TRANSCRIBE_CPP:
    import transcribe_cpp

    # CPU, not auto: on this laptop the Intel iGPU path is 15x slower.
    _gguf = transcribe_cpp.Model(str(model_path(args.model)), backend="cpu")
    _session = _gguf.session()

    def _run(audio: np.ndarray):
        return _session.run(np.asarray(audio, dtype=np.float32),
                            language="en", timestamps="word")

    def decode_text(audio: np.ndarray) -> str:
        with _lock:
            return _run(audio).text.strip()

    def decode(audio: np.ndarray):
        with _lock:
            result = _run(audio)
        if not result.words:
            return result.text.strip()
        return [(w.text, w.t0_ms / 1000, w.t1_ms / 1000) for w in result.words]
else:
    from fermion._speech import backends, fetch
    from fermion.transcribe import _resolve

    _repo, _key, _pin, _local_dir = _resolve(args.model)
    _model_dir = _local_dir if _local_dir is not None else fetch.ensure(_repo, _key, _pin)
    _kind = backends.resolve("phonon-dictation")
    speech = backends.load(_kind, _model_dir, profile=_key, backend=_pin["backend"], quiet=True)

    def decode_text(audio: np.ndarray) -> str:
        with _lock:
            return speech.transcribe_array(audio)[0].strip()

    def decode(audio: np.ndarray):
        """[(word, start_s, end_s)] so the live decoder can splice its release decode; the text if untimed."""
        with _lock:
            transcript = speech.transcribe_array_detailed(audio)
        # The installed fermion has segments (dicts: text/start/end), not the
        # older timed words: use segment timings, and never assume a field
        # this version may not have.
        timed = []
        for seg in getattr(transcript, "segments", None) or []:
            if isinstance(seg, dict):
                text, start, end = seg.get("text"), seg.get("start"), seg.get("end")
            else:
                text = getattr(seg, "text", None)
                start, end = getattr(seg, "start", None), getattr(seg, "end", None)
            if text and start is not None and end is not None:
                timed.append((text, start, end))
        return timed or transcript.text.strip()

print(f"{args.model} ready in {time.time() - t0:.1f}s", file=sys.stderr, flush=True)


# ------------------------------------------------------------- typing
_at_bol = True  # no leading space right after a newline / app start


def type_text(text: str, add_separator: bool = True):
    global _at_bol
    if not text:
        return
    if args.serve:
        return  # serve mode never types or pastes
    if add_separator and not _at_bol and not text.startswith((" ", "\n")):
        text = " " + text
    _at_bol = text.endswith("\n")
    try:
        insert(text, args.insert)
    except Exception as e:
        print(f"typing failed: {e}", file=sys.stderr, flush=True)


# ------------------------------------------------------------- HUD
hud = None  # set in main; hud_set_stage is a no-op until then


def hud_set_stage(state: str):
    if hud is not None:
        try:
            hud.set_state(state)
        except Exception as e:
            print(f"HUD error: {e}", file=sys.stderr, flush=True)


# ------------------------------------------------------- recording state
state_lock = threading.Lock()
session = None      # the LiveDecoder session being recorded, or None
chunks: queue.Queue = queue.Queue()  # (session, chunk | None) from the audio callback to the capture thread
hotkey_down = False    # auto-repeat presses arrive while held: ignore them
session_on = False  # tap-toggled hands-free session; stops on next tap
serve_server = None  # serve.ServeServer in --serve mode; None otherwise
press_t = 0.0
latest_transcript = ""
transcript_lock = threading.Lock()


def start_recording():
    global session, press_t
    new_session = live.start()
    with state_lock:
        session = new_session
        press_t = time.time()
    hud_set_stage("listening")
    print("\n\033[91m● REC\033[0m  speak...", file=sys.stderr, flush=True)


def finish_recording():
    """Stop recording; the capture thread then flushes the tail and the decoder finishes."""
    global session
    with state_lock:
        finished, session = session, None
    if finished is None:
        return
    finished.released_at = time.time()
    hud_set_stage("working")
    if serve_server is not None:
        serve_server.stage("working")
    chunks.put((finished, None))


def capture_worker():
    """Feed audio to the live decoder off the audio callback (file writes, segmenting)."""
    while True:
        target, chunk = chunks.get()
        try:
            if chunk is None:
                print(f"\033[94m■ {target.seconds:.1f}s\033[0m  finishing...", file=sys.stderr, flush=True)
                live.finish(target, min_sec=args.min_sec)
            else:
                live.feed(target, chunk)
        except Exception as e:
            print(f"capture error: {e!r}", file=sys.stderr, flush=True)


def session_done(done):
    """Runs on the decoder thread once every segment of `done` is decoded."""
    global latest_transcript
    if done.discarded:
        print("\033[93m…too short, ignored\033[0m", file=sys.stderr, flush=True)
        done.delete_audio()
        hud_set_stage("done")
        if serve_server is not None:
            serve_server.stage("done")
        return
    text = done.text
    print(f"  {len(done.texts)} segment(s), ready {time.time() - done.released_at:.2f}s after release",
          file=sys.stderr, flush=True)
    saved = True
    if text:
        with transcript_lock:
            latest_transcript = text
            try:
                save_transcript(transcript_directory(), text, TRANSCRIPT_RETENTION_DAYS)
            except OSError as e:
                saved = False
                print(f"could not save transcript: {e}", file=sys.stderr, flush=True)
        print(f"\033[92m>\033[0m {text}", flush=True)
        type_text(text)
    else:
        print("\033[93m…nothing heard\033[0m", file=sys.stderr, flush=True)
    if done.errors:
        print(f"\033[91mtranscription failed: {done.errors}; audio kept at {done.audio_path}\033[0m",
              file=sys.stderr, flush=True)
        hud_set_stage("error")
        if serve_server is not None:
            serve_server.stage("error")
        return
    if saved:
        done.delete_audio()
    hud_set_stage("done")
    if serve_server is not None:
        serve_server.session_finished(text)


def recover_audio(paths):
    """Transcribe sessions a crash left behind; save them as transcripts, do not type them."""
    for path in paths:
        try:
            text = decode_text(pad_short(read_pcm16(path))) if path.stat().st_size else ""
            if text:
                save_transcript(transcript_directory(), text, TRANSCRIPT_RETENTION_DAYS)
            path.unlink()
            print(f"recovered {path.name}: {text[:60]!r}", file=sys.stderr, flush=True)
        except Exception as e:
            print(f"could not recover {path}: {e!r}", file=sys.stderr, flush=True)


def paste_latest_transcript():
    with transcript_lock:
        text = latest_transcript
    if not text:
        print("no saved transcript yet", file=sys.stderr, flush=True)
        return
    type_text(text, add_separator=False)


def hotkey_press():
    global hotkey_down
    if hotkey_down:
        return
    hotkey_down = True
    with state_lock:
        already_session = session_on
    if already_session:
        return  # second tap: release decides
    start_recording()


def hotkey_release():
    global hotkey_down, session_on
    hotkey_down = False
    held_for = time.time() - press_t
    with state_lock:
        if session_on:
            session_on = False
            kind = "session"
        elif held_for >= args.tap_sec:
            kind = "hold"
        else:
            session_on = True
            print(f"  (hands-free session on — tap {HOTKEY_LABEL} again to transcribe)",
                  file=sys.stderr, flush=True)
            return
    print(f"  ({kind})", file=sys.stderr, flush=True)
    finish_recording()


# --------------------------------------------------------------- hotkey
_MODIFIER_MASKS = {
    "ctrl": X.ControlMask,
    "alt": X.Mod1Mask,
    "shift": X.ShiftMask,
    "super": X.Mod4Mask,
}


def hotkey_mask(modifiers):
    """('ctrl', 'shift') -> ControlMask | ShiftMask"""
    mask = 0
    for name in modifiers:
        mask |= _MODIFIER_MASKS[name]
    return mask


def grab_hotkey(d, modifiers, keysym_name):
    """Grab the dictation shortcut so it reaches nobody else.

    The same grab is made for Caps Lock and Num Lock variants, so the
    shortcut still works with either lock on.
    """
    keysym = XK.string_to_keysym(keysym_name)
    if not keysym:
        raise ValueError(f"unknown X11 keysym: {keysym_name!r}")
    keycode = d.keysym_to_keycode(keysym)
    if not keycode:
        raise ValueError(f"keysym {keysym_name!r} has no keycode on this keyboard")
    errors = []
    modifiers_mask = hotkey_mask(modifiers)
    for lock_mask in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask):
        d.screen().root.grab_key(keycode, modifiers_mask | lock_mask, True,
                                 X.GrabModeAsync, X.GrabModeAsync,
                                 onerror=lambda e, *a: errors.append(e))
    d.sync()
    if errors:
        for lock_mask in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask):
            d.screen().root.ungrab_key(keycode, modifiers_mask | lock_mask)
        d.sync()
    return keycode, errors


def grab_paste_latest(d):
    """Grab Ctrl+Alt+V, including Caps Lock and Num Lock variants."""
    keycode = d.keysym_to_keycode(XK.XK_v)
    errors = []
    modifiers = X.ControlMask | X.Mod1Mask
    for lock_mask in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask):
        d.screen().root.grab_key(
            keycode,
            modifiers | lock_mask,
            True,
            X.GrabModeAsync,
            X.GrabModeAsync,
            onerror=lambda e, *a: errors.append(e),
        )
    d.sync()
    if errors:
        for lock_mask in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask):
            d.screen().root.ungrab_key(keycode, modifiers | lock_mask)
        d.sync()
    return keycode, errors


def is_key_down(d, keycode):
    """Auto-repeat makes X send fake release+press pairs; ask the server
    whether the key is really still down."""
    return bool(d.query_keymap()[keycode // 8] & (1 << (keycode % 8)))


def handle_x_event(d, ev, hotkey_keycode, paste_keycode, paste_key_down):
    if ev.type == X.KeyPress:
        if ev.detail == paste_keycode:
            if not paste_key_down:
                paste_latest_transcript()
            return True
        if ev.detail == hotkey_keycode:
            hotkey_press()
        return paste_key_down

    if ev.type != X.KeyRelease:
        return paste_key_down
    if ev.detail == paste_keycode:
        return is_key_down(d, paste_keycode)
    if ev.detail != hotkey_keycode or is_key_down(d, hotkey_keycode):
        return paste_key_down

    hotkey_release()
    return paste_key_down


def connect_x11_hotkeys():
    d = xdisplay.Display()
    try:
        hotkey_keycode, errors = grab_hotkey(d, HOTKEY_MODIFIERS, HOTKEY_KEYSYM)
    except ValueError as e:
        print(f"cannot use hotkey {HOTKEY_LABEL}: {e}", file=sys.stderr, flush=True)
        os._exit(1)
    if errors:
        print(f"cannot grab {HOTKEY_LABEL}: another app owns the shortcut",
              file=sys.stderr, flush=True)
        os._exit(1)

    paste_keycode, paste_errors = grab_paste_latest(d)
    if paste_errors:
        print("Ctrl+Alt+V unavailable: another app owns the shortcut",
              file=sys.stderr, flush=True)
        paste_keycode = None

    shortcuts = f"hold {HOTKEY_LABEL} to dictate"
    if paste_keycode is not None:
        shortcuts += "; Ctrl+Alt+V types the latest transcript"
    print(f"ready: {shortcuts}", file=sys.stderr, flush=True)
    return d, hotkey_keycode, paste_keycode


def x11_worker():
    """Grab the dictation and replay shortcuts until killed."""
    global session_on
    while True:
        try:
            d, hotkey_keycode, paste_keycode = connect_x11_hotkeys()
            paste_key_down = False
            while True:
                ev = d.next_event()
                paste_key_down = handle_x_event(
                    d, ev, hotkey_keycode, paste_keycode, paste_key_down
                )
        except (ConnectionClosedError, OSError, EOFError) as e:
            print(f"X connection lost ({e}); reconnecting...", file=sys.stderr, flush=True)
            with state_lock:
                session_on = False
            finish_recording()  # keep what was recorded
            hud_set_stage("error")
            time.sleep(2)
        except Exception as e:
            print(f"hotkey error: {e!r}", file=sys.stderr, flush=True)
            with state_lock:
                session_on = False
            finish_recording()  # keep what was recorded
            hud_set_stage("error")
            time.sleep(2)


def on_audio(indata, frame_count, time_info, status):
    if status:
        print(f"[audio {status}]", file=sys.stderr, flush=True)
    with state_lock:
        target = session
    if target is not None:
        chunks.put((target, indata[:, 0].copy()))
    if serve_server is not None:
        serve_server.on_audio_block(indata[:, 0])


if args.serve:
    print(f"""
  \033[1mphonon serve ready\033[0m
    model {args.model}, socket {args.serve_sock}
    one mic stream, no hotkey/HUD/typing; wake word via listen command
  ctrl-c to quit
""", file=sys.stderr, flush=True)
else:
    print(f"""
  \033[1mphonon dictation ready\033[0m
    hold {HOTKEY_LABEL}    speak, release to transcribe & type
    tap  {HOTKEY_LABEL}    start a hands-free session, tap again to transcribe
    Ctrl+Alt+V type the latest saved transcript
    speak into any text field (X11){'   [HUD off]' if args.no_hud else ''}
  ctrl-c to quit
""", file=sys.stderr, flush=True)

_transcript_dir = transcript_directory()
try:
    prune_transcripts(_transcript_dir, TRANSCRIPT_RETENTION_DAYS)
    latest_transcript = load_latest_transcript(_transcript_dir)
except OSError as e:
    print(f"could not load saved transcripts: {e}", file=sys.stderr, flush=True)

hud = None
_app = None
if not args.no_hud and not args.serve:
    from hud_basic import make_hud
    try:
        from PyQt5.QtWidgets import QApplication
        _app = QApplication(sys.argv)
        _app.setApplicationName("phonon-dictation")
        hud = make_hud(True)
    except Exception as e:  # no DISPLAY (headless), no PyQt5, ...
        print(f"basic HUD disabled: {e}", file=sys.stderr, flush=True)
        hud, _app = None, None

if args.serve:
    from serve import ServeServer
    serve_server = ServeServer(
        args.serve_sock, args.model,
        decode_text=decode_text,
        start_recording=start_recording,
        finish_recording=finish_recording,
        is_recording=lambda: session is not None,
    )
    serve_server.start()

_decode_for_live = decode if serve_server is None else serve_server.wrap_decode(decode)
live = LiveDecoder(
    _decode_for_live, session_done, audio_dir=audio_directory(),
    segmenter_factory=lambda: TieredSegmenter(pause_sec=args.pause_sec, fine_pause_sec=args.fine_pause_sec),
)
threading.Thread(target=capture_worker, name="capture", daemon=True).start()
# listed before the shortcut is grabbed, so a new session's file is never mistaken for a leftover
_leftovers = sorted(audio_directory().glob("session-*.pcm"))
threading.Thread(target=recover_audio, args=(_leftovers,), name="recover", daemon=True).start()
if not args.serve:
    threading.Thread(target=x11_worker, daemon=True).start()

try:
    with sd.InputStream(samplerate=SR, channels=1, dtype="float32",
                        blocksize=1600, device=args.device, callback=on_audio):
        if _app is not None:
            # Qt owns the main thread; a 250ms timer keeps Python's signal
            # handlers reachable so ctrl-c still works.
            from PyQt5.QtCore import QTimer
            _tick = QTimer()
            _tick.timeout.connect(lambda: None)
            _tick.start(250)
            signal.signal(signal.SIGINT, lambda *_: _app.quit())
            signal.signal(signal.SIGTERM, lambda *_: _app.quit())
            _app.exec_()
        else:
            try:
                while True:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                pass
    print("\nstopped.", file=sys.stderr, flush=True)
except KeyboardInterrupt:
    print("\nstopped.", file=sys.stderr, flush=True)
