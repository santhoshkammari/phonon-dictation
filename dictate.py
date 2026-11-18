#!/usr/bin/env python3
"""Phonon Dictation — F9 push-to-talk dictation, powered by Phonon-2.

Two ways to use the one key:

  HOLD   hold F9, speak, release
         the utterance is transcribed once and typed at the cursor.

  TAP    tap F9, speak, tap F9 again
         the session is one recording; transcribed once and typed at the cursor.

A press shorter than --tap-sec (default 0.4s) counts as a tap, longer is a
hold — both work without a mode flag. Everything runs locally on CPU. The
model is FermionResearch/Phonon-2 (164 MB, auto-downloaded on first run),
loaded once per process.

F9 is grabbed EXCLUSIVELY at the X11 level (never reaches other apps). Typing
uses `xdotool` (X11 only). A small always-on-top pill (listening /
transcribing / done) shows state; disable it with --no-hud.

Run:
    ./start.sh
    ./start.sh run    # foreground, ctrl-c stops
"""
import argparse
import os
import signal
import subprocess
import sys
import threading
import time

import numpy as np
import sounddevice as sd
from Xlib import X, XK, display as xdisplay
from Xlib.error import ConnectionClosedError

from transcripts import (
    load_latest_transcript,
    prune_transcripts,
    save_transcript,
    transcript_directory,
)

SR = 16000
TRANSCRIPT_RETENTION_DAYS = 2

p = argparse.ArgumentParser(description="F9 push-to-talk dictation (Phonon-2, local CPU)")
p.add_argument("--tap-sec", type=float, default=float(os.environ.get("PHONON_TAP_SEC", 0.4)),
               help="press shorter than this = tap/session; longer = hold (default: 0.4)")
p.add_argument("--min-sec", type=float, default=0.3,
               help="recordings shorter than this are ignored (default: 0.3)")
p.add_argument("--max-sec", type=float, default=float(os.environ.get("PHONON_MAX_SEC", 300.0)),
               help="keep only the last N seconds of a recording (default: 300)")
p.add_argument("--device", type=int, default=None, help="input device index (default: system default)")
p.add_argument("--no-hud", action="store_true",
               default=os.environ.get("PHONON_NO_HUD", "") == "1",
               help="do not show the status pill")
args = p.parse_args()

MAX_SAMPLES = int(args.max_sec * SR)

# ------------------------------------------------------------- model load
print("loading phonon-2...", file=sys.stderr, flush=True)
t0 = time.time()
from fermion._speech import backends, fetch
from fermion.transcribe import _resolve

_repo, _key, _pin, _local_dir = _resolve("phonon-2")
_model_dir = _local_dir if _local_dir is not None else fetch.ensure(_repo, _key, _pin)
_kind = backends.resolve("phonon-dictation")
speech = backends.load(_kind, _model_dir, profile=_key, backend=_pin["backend"], quiet=True)
_lock = threading.Lock()  # decode one clip at a time
print(f"phonon-2 ready in {time.time() - t0:.1f}s", file=sys.stderr, flush=True)


def decode(audio: np.ndarray) -> str:
    with _lock:
        return speech.transcribe_array(audio)[0].strip()


# ------------------------------------------------------------- typing
_at_bol = True  # no leading space right after a newline / app start


def type_text(text: str, add_separator: bool = True):
    global _at_bol
    if not text:
        return
    if add_separator and not _at_bol and not text.startswith((" ", "\n")):
        text = " " + text
    _at_bol = text.endswith("\n")
    try:
        subprocess.run(
            ["xdotool", "type", "--clearmodifiers", "--delay", "1", "--", text],
            timeout=60,
            check=False,
        )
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
frames: list[np.ndarray] = []
recording = False
f9_down = False    # auto-repeat presses arrive while held: ignore them
session_on = False  # tap-toggled hands-free session; stops on next tap
press_t = 0.0
latest_transcript = ""
transcript_lock = threading.Lock()


def start_recording():
    global recording, press_t
    with state_lock:
        frames.clear()
        recording = True
        press_t = time.time()
    hud_set_stage("listening")
    print("\n\033[91m● REC\033[0m  speak...", file=sys.stderr, flush=True)


def finish_recording():
    global latest_transcript, recording
    with state_lock:
        audio = np.concatenate(frames) if frames else np.zeros(0, dtype=np.float32)
        recording = False
    audio = audio[-MAX_SAMPLES:]
    secs = len(audio) / SR
    if secs < args.min_sec:
        print("\033[93m…too short, ignored\033[0m", file=sys.stderr, flush=True)
        hud_set_stage("done")
        return
    hud_set_stage("working")
    print(f"\033[94m■ {secs:.1f}s\033[0m  transcribing...", file=sys.stderr, flush=True)
    t = time.time()
    try:
        text = decode(audio)
    except Exception as e:
        print(f"\033[91mtranscription failed: {e}\033[0m", file=sys.stderr, flush=True)
        hud_set_stage("error")
        return
    if not text:
        print("\033[93m…nothing heard\033[0m", file=sys.stderr, flush=True)
        hud_set_stage("done")
        return
    with transcript_lock:
        latest_transcript = text
        try:
            save_transcript(
                transcript_directory(), text, TRANSCRIPT_RETENTION_DAYS
            )
        except OSError as e:
            print(f"could not save transcript: {e}", file=sys.stderr, flush=True)
    print(f"\033[92m>\033[0m {text}", flush=True)
    print(f"  decoded in {time.time() - t:.1f}s", file=sys.stderr, flush=True)
    type_text(text)
    hud_set_stage("done")


def paste_latest_transcript():
    with transcript_lock:
        text = latest_transcript
    if not text:
        print("no saved transcript yet", file=sys.stderr, flush=True)
        return
    type_text(text, add_separator=False)


def hotkey_press():
    global f9_down, session_on
    if f9_down:
        return
    f9_down = True
    with state_lock:
        already_session = session_on
    if already_session:
        return  # second tap: release decides
    start_recording()


def hotkey_release():
    global f9_down, session_on
    f9_down = False
    held_for = time.time() - press_t
    with state_lock:
        if session_on:
            session_on = False
            kind = "session"
        elif held_for >= args.tap_sec:
            kind = "hold"
        else:
            session_on = True
            print("  (hands-free session on — tap F9 again to transcribe)",
                  file=sys.stderr, flush=True)
            return
    print(f"  ({kind})", file=sys.stderr, flush=True)
    threading.Thread(target=finish_recording, daemon=True).start()


# --------------------------------------------------------------- hotkey
def grab_f9(d):
    """Grab F9 so it reaches nobody else."""
    keycode = d.keysym_to_keycode(XK.XK_F9)
    errors = []
    for extra in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask):
        d.screen().root.grab_key(keycode, extra, True,
                                 X.GrabModeAsync, X.GrabModeAsync,
                                 onerror=lambda e, *a: errors.append(e))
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


def handle_x_event(d, ev, f9_keycode, paste_keycode, paste_key_down):
    if ev.type == X.KeyPress:
        if ev.detail == paste_keycode:
            if not paste_key_down:
                paste_latest_transcript()
            return True
        if ev.detail == f9_keycode:
            hotkey_press()
        return paste_key_down

    if ev.type != X.KeyRelease:
        return paste_key_down
    if ev.detail == paste_keycode:
        return is_key_down(d, paste_keycode)
    if ev.detail != f9_keycode or is_key_down(d, f9_keycode):
        return paste_key_down

    hotkey_release()
    return paste_key_down


def connect_x11_hotkeys():
    d = xdisplay.Display()
    f9_keycode, errors = grab_f9(d)
    if errors:
        print("cannot grab F9: another app owns the shortcut",
              file=sys.stderr, flush=True)
        os._exit(1)

    paste_keycode, paste_errors = grab_paste_latest(d)
    if paste_errors:
        print("Ctrl+Alt+V unavailable: another app owns the shortcut",
              file=sys.stderr, flush=True)
        paste_keycode = None

    shortcuts = "hold F9 to dictate"
    if paste_keycode is not None:
        shortcuts += "; Ctrl+Alt+V types the latest transcript"
    print(f"ready: {shortcuts}", file=sys.stderr, flush=True)
    return d, f9_keycode, paste_keycode


def x11_worker():
    """Grab the dictation and replay shortcuts until killed."""
    global recording, session_on
    while True:
        try:
            d, f9_keycode, paste_keycode = connect_x11_hotkeys()
            paste_key_down = False
            while True:
                ev = d.next_event()
                paste_key_down = handle_x_event(
                    d, ev, f9_keycode, paste_keycode, paste_key_down
                )
        except (ConnectionClosedError, OSError, EOFError) as e:
            print(f"X connection lost ({e}); reconnecting...", file=sys.stderr, flush=True)
            with state_lock:
                session_on = False
                recording = False
            hud_set_stage("error")
            time.sleep(2)
        except Exception as e:
            print(f"hotkey error: {e!r}", file=sys.stderr, flush=True)
            with state_lock:
                session_on = False
                recording = False
            hud_set_stage("error")
            time.sleep(2)


def on_audio(indata, frame_count, time_info, status):
    if status:
        print(f"[audio {status}]", file=sys.stderr, flush=True)
    chunk = indata[:, 0].copy()
    with state_lock:
        if recording:
            frames.append(chunk)
            # cap memory on very long hands-free sessions: keep only the tail
            total = sum(len(f) for f in frames)
            while total > MAX_SAMPLES and len(frames) > 1:
                total -= len(frames[0])
                frames.pop(0)


print(f"""
  \033[1mphonon dictation ready\033[0m
    hold F9    speak, release to transcribe & type
    tap  F9    start a hands-free session, tap F9 again to transcribe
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
if not args.no_hud:
    from hud_basic import make_hud
    try:
        from PyQt5.QtWidgets import QApplication
        _app = QApplication(sys.argv)
        _app.setApplicationName("phonon-dictation")
        hud = make_hud(True)
    except Exception as e:  # no DISPLAY (headless), no PyQt5, ...
        print(f"basic HUD disabled: {e}", file=sys.stderr, flush=True)
        hud, _app = None, None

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
