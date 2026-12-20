"""--serve: expose the engine as an STT service over a unix socket.

The engine already holds the resident model and the one mic stream, so a
separate assistant process can consume speech-to-text without loading a second
model or opening a second mic. Serve mode adds an AF_UNIX SOCK_STREAM server
(newline-delimited JSON) and moves wake-word detection INTO the engine: the
single audio callback feeds the active LiveDecoder session AND runs wake
detection (a port of ws-vision/services/pushtalk/wake.py — openWakeWord's
bundled alexa model at threshold 0.5, Silero VAD for speech/pause, 1.5 s pause
/ 5 s wait / 60 s max / 3 s cooldown, same preprocessor reset).

  armed   ({"cmd":"listen","on":true}): "Alexa" fires -> push {"event":"wake"}
          -> auto-start a recording -> VAD pause (or wait/max) ends it ->
          decode -> push {"event":"transcript"}.
  disarmed: wake prediction is SKIPPED entirely (cheaper than scoring and
          ignoring); the assistant drives recording with start/stop instead.

Protocol (client -> server, one JSON object per line):
  {"cmd":"state"}    -> {"busy": bool, "model": str, "serve": true}
  {"cmd":"start"}    -> {"ok": true}  (or {"ok": false, "error": ...})
  {"cmd":"stop"}     -> {"ok": true}  (transcript event follows when decoded)
  {"cmd":"transcribe","wav_b64": ...} -> {"text": "..."}   (16kHz mono int16 WAV)
  {"cmd":"listen","on": bool} -> {"ok": true, "listen": bool}
Server -> client pushed events (to every connected client):
  {"event":"wake","score": float}
  {"event":"state","stage": "idle"|"listening"|"working"|"done"|"error"}
  {"event":"transcript","text": "..."}

No X11 grab, no HUD, no typing, no pasting. Transcripts are still saved like
the hotkey path. Commands never block the audio callback: decoding runs on
the LiveDecoder thread and under the model's existing _lock.
"""
from __future__ import annotations

import base64
import io
import json
import os
import socket
import sys
import threading
import time
import wave
from pathlib import Path

import numpy as np

SR = 16000
THRESHOLD = 0.5            # alexa_v0.1 score that counts as a wake
SPEECH = 0.5               # Silero VAD mean probability that counts as speech
PAUSE_SEC = 1.5            # silence this long after speech ends a wake recording
WAIT_SEC = 5.0            # no speech at all: end after this long
MAX_SEC = 60.0             # hard cap on a wake recording
COOLDOWN_SEC = 3.0         # after a wake/ignore/end: no new wake
VAD_FRAME = 640             # Silero frame (samples); blocks are carried until whole
LEVEL_HZ = 12              # level events pushed while a recording is open


class ServeServer:
    """The AF_UNIX service. Built by dictate.py's --serve branch; every hook
    into the engine (start/stop/decode/audio block) is a callback given here,
    so serve.py knows nothing about hotkeys, HUDs or typing."""

    def __init__(self, sock_path, model_id, decode_text,
                 start_recording, finish_recording, is_recording):
        self.sock_path = os.path.expanduser(sock_path)
        self.model_id = model_id
        self.decode_text = decode_text
        self.start_recording = start_recording
        self.finish_recording = finish_recording
        self.is_recording = is_recording

        self._clients: list[socket.socket] = []
        self._send_lock = threading.Lock()
        self._stage = "idle"
        self._stage_lock = threading.Lock()
        self._decodes = 0
        self._decode_lock = threading.Lock()

        # wake state (audio-callback side)
        self._listen = False
        self._wake_model = None      # openwakeword.Model, loaded on first arm
        self._vad = None             # openwakeword.VAD (Silero)
        self._vad_carry = np.zeros(0, dtype=np.int16)
        self._utterance_open = False  # a VAD-watched recording is open (wake or capture)
        self._last_level = 0.0
        self._started = 0.0
        self._heard_at = 0.0
        self._spoke = False
        self._cool_until = 0.0

    # ------------------------------------------------------------- lifecycle
    def start(self):
        Path(self.sock_path).parent.mkdir(parents=True, exist_ok=True)
        Path(self.sock_path).unlink(missing_ok=True)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(self.sock_path)
        srv.listen(8)
        threading.Thread(target=self._accept_loop, args=(srv,),
                         name="serve-accept", daemon=True).start()
        print(f"serve: listening on {self.sock_path}", file=sys.stderr, flush=True)

    def _accept_loop(self, srv):
        while True:
            try:
                conn, _ = srv.accept()
            except OSError as e:
                print(f"serve: accept failed: {e!r}", file=sys.stderr, flush=True)
                return
            threading.Thread(target=self._client_reader, args=(conn,),
                            name="serve-client", daemon=True).start()

    def _client_reader(self, conn):
        """Read one client's commands until it disconnects; never crash the server."""
        conn.settimeout(None)
        with self._send_lock:
            self._clients.append(conn)
        buf = b""
        try:
            while True:
                data = conn.recv(65536)
                if not data:
                    break
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if line.strip():
                        self._handle_command(conn, line)
        except OSError:
            pass
        except Exception as e:
            print(f"serve: client error: {e!r}", file=sys.stderr, flush=True)
        finally:
            with self._send_lock:
                if conn in self._clients:
                    self._clients.remove(conn)
            try:
                conn.close()
            except OSError:
                pass

    def _send(self, conn, obj):
        line = (json.dumps(obj) + "\n").encode()
        try:
            with self._send_lock:
                conn.sendall(line)
        except OSError:
            with self._send_lock:
                if conn in self._clients:
                    self._clients.remove(conn)
            try:
                conn.close()
            except OSError:
                pass

    def _push(self, obj):
        line = (json.dumps(obj) + "\n").encode()
        dead = []
        with self._send_lock:
            for conn in self._clients:
                try:
                    conn.sendall(line)
                except OSError:
                    dead.append(conn)
            for conn in dead:
                if conn in self._clients:
                    self._clients.remove(conn)
                try:
                    conn.close()
                except OSError:
                    pass

    def stage(self, name):
        """Push a stage change when it differs from the last pushed stage."""
        with self._stage_lock:
            if name == self._stage:
                return
            self._stage = name
        self._push({"event": "state", "stage": name})

    def busy(self):
        with self._decode_lock:
            decoding = self._decodes > 0
        return self.is_recording() or decoding

    # --------------------------------------------------------------- commands
    def _handle_command(self, conn, line):
        try:
            msg = json.loads(line)
            cmd = msg.get("cmd")
        except (ValueError, AttributeError):
            self._send(conn, {"ok": False, "error": "invalid JSON"})
            return
        try:
            if cmd == "state":
                self._send(conn, {"busy": self.busy(), "model": self.model_id, "serve": True})
            elif cmd == "start":
                self._cmd_start(conn)
            elif cmd == "stop":
                self._cmd_stop(conn)
            elif cmd == "transcribe":
                self._cmd_transcribe(conn, msg)
            elif cmd == "listen":
                self._cmd_listen(conn, bool(msg.get("on")))
            elif cmd == "capture":
                self._cmd_capture(conn)
            else:
                self._send(conn, {"ok": False, "error": f"unknown cmd {cmd!r}"})
        except Exception as e:
            self._send(conn, {"ok": False, "error": f"{type(e).__name__}: {e}"})

    def _cmd_start(self, conn):
        if self.is_recording() or self._utterance_open:
            self._send(conn, {"ok": False, "error": "already recording"})
            return
        self.start_recording()
        self.stage("listening")
        self._send(conn, {"ok": True})

    def _cmd_capture(self, conn):
        """A VAD-watched recording started by the client (hotkey pop)."""
        if self.is_recording() or self._utterance_open:
            self._send(conn, {"ok": False, "error": "already recording"})
            return
        if self._vad is None:           # first capture before any wake arming
            self._load_wake()
        self._begin_utterance(time.time())
        self.start_recording()
        self.stage("listening")
        self._send(conn, {"ok": True})

    def _cmd_stop(self, conn):
        if not self.is_recording():
            self._send(conn, {"ok": False, "error": "not recording"})
            return
        self._utterance_open = False   # client ends it early: no VAD watch after this
        self.finish_recording()   # decode happens on the LiveDecoder thread
        self.stage("working")
        self._send(conn, {"ok": True})

    def _cmd_listen(self, conn, on):
        self._listen = on
        if on and self._wake_model is None:
            # load off the command path; failures surface as a state error
            threading.Thread(target=self._load_wake, name="serve-wake-load", daemon=True).start()
        self._send(conn, {"ok": True, "listen": on})

    def _cmd_transcribe(self, conn, msg):
        def work():
            try:
                raw = base64.b64decode(msg.get("wav_b64", ""), validate=True)
                audio = wav_to_float32(raw)
                with self._decode_lock:
                    self._decodes += 1
                try:
                    text = self.decode_text(audio)
                finally:
                    with self._decode_lock:
                        self._decodes -= 1
                self._send(conn, {"text": text})
            except Exception as e:
                self._send(conn, {"ok": False, "error": f"{type(e).__name__}: {e}"})
        threading.Thread(target=work, name="serve-transcribe", daemon=True).start()

    # ------------------------------------------------------------ wake word
    def _load_wake(self):
        try:
            import openwakeword
            model_path = (Path(openwakeword.__file__).parent
                          / "resources/models/alexa_v0.1.onnx")
            self._wake_model = openwakeword.Model(wakeword_model_paths=[str(model_path)])
            self._vad = openwakeword.VAD()
            print("serve: wake word armed (alexa)", file=sys.stderr, flush=True)
        except Exception as e:
            print(f"serve: wake model load failed: {e!r}", file=sys.stderr, flush=True)
            self.stage("error")

    def _flush(self):
        """Reset the preprocessor to its initial state, not just model.reset().

        model.reset() only clears prediction_buffer; the preprocessor buffers still
        hold the last ~1s of audio (the "Alexa" utterance), so the next predict()
        re-scores it at 0.9-1.0. Restore the __init__ state of AudioFeatures.
        """
        if self._wake_model is None:
            return
        try:
            pp = self._wake_model.preprocessor
            pp.raw_data_buffer.clear()
            pp.melspectrogram_buffer = np.ones((76, 32))
            pp.feature_buffer = pp._get_embeddings(np.zeros(160000).astype(np.int16))
            pp.accumulated_samples = 0
            self._wake_model.reset()
        except Exception as error:      # never kill the sounddevice callback
            print(f"serve: wake flush failed: {error}", file=sys.stderr, flush=True)

    def on_audio_block(self, block):
        """One float32 mono block (16 kHz) from the engine's audio callback.

        Feeds nothing itself — dictate.py's callback feeds the LiveDecoder
        session; this only runs wake detection. Never raises (it lives in the
        audio callback)."""
        try:
            now = time.time()
            pcm = (np.clip(block, -1.0, 1.0) * 32767).astype(np.int16)
            if self.is_recording():
                self._push_level(block, now)
            if self._utterance_open:
                self._watch_utterance(pcm, now)
                return
            if not self._listen or self._wake_model is None:
                return  # disarmed: skip prediction entirely (documented above)
            try:
                score = max(self._wake_model.predict(pcm).values())
            except Exception as error:  # never kill the sounddevice callback
                print(f"serve: wake predict failed: {error}", file=sys.stderr, flush=True)
                return
            if now < self._cool_until:
                return                  # predict() above already advanced the buffers
            if score <= THRESHOLD:
                return
            self._flush()               # one utterance, one decision
            self._cool_until = now + COOLDOWN_SEC
            if self.is_recording() or self._utterance_open:
                print(f"serve: wake {score:.2f} ignored, busy", file=sys.stderr, flush=True)
                return
            self._push({"event": "wake", "score": round(float(score), 3)})
            self._begin_utterance(now)
            threading.Thread(target=self._start_wake_recording,
                             name="serve-wake-start", daemon=True).start()
        except Exception as e:
            print(f"serve: audio hook error: {e!r}", file=sys.stderr, flush=True)

    def _begin_utterance(self, now):
        """One VAD-watched recording: shared by the wake word and capture."""
        self._spoke = False
        self._utterance_open = True
        self._started = self._heard_at = now

    def _push_level(self, block, now):
        """Mic level for the HUD's dot scope, throttled; never blocks long."""
        if now - self._last_level < 1.0 / LEVEL_HZ:
            return
        self._last_level = now
        rms = float(np.sqrt(np.mean(np.square(block)))) if len(block) else 0.0
        self._push({"event": "level", "level": round(min(1.0, rms * 4.0), 3)})

    def _start_wake_recording(self):
        if self.is_recording():         # someone grabbed the mic in the meantime
            self._utterance_open = False
            return
        self.start_recording()
        self.stage("listening")

    def _watch_utterance(self, pcm, now):
        """VAD end-of-speech watch on a wake-armed recording (runs in the callback)."""
        if not self.is_recording():
            # The start thread may not have opened the recording yet: only
            # give the watch up once that has had its moment.
            if now - self._started > 0.5:
                self._utterance_open = False
            return
        if self._vad is None:           # wake model failed to load: no auto-end
            return
        loud = self._vad_predict(pcm) > SPEECH
        if loud:
            self._spoke, self._heard_at = True, now
        if ((self._spoke and now - self._heard_at > PAUSE_SEC)
                or (not self._spoke and now - self._started > WAIT_SEC)
                or now - self._started > MAX_SEC):
            self._utterance_open = False
            self._flush()               # the "Alexa" window must not re-fire
            self._cool_until = time.time() + COOLDOWN_SEC
            self.finish_recording()     # decode + session_done push the transcript

    def _vad_predict(self, pcm):
        """Mean Silero score; blocks are carried until they are whole VAD_FRAME multiples."""
        if self._vad_carry.size:
            pcm = np.concatenate((self._vad_carry, pcm))
        n = len(pcm) - len(pcm) % VAD_FRAME
        self._vad_carry = pcm[n:].copy()
        return float(self._vad.predict(pcm[:n], frame_size=VAD_FRAME))

    # --------------------------------------------------- hooks from dictate.py
    def wrap_decode(self, decode):
        """Wrap the LiveDecoder's decode so busy() sees in-flight decodes."""
        def wrapped(audio):
            with self._decode_lock:
                self._decodes += 1
            try:
                return decode(audio)
            finally:
                with self._decode_lock:
                    self._decodes -= 1
        return wrapped

    def session_finished(self, text, error=""):
        """Called from session_done on the LiveDecoder thread.

        Engine-initiated recordings always push their final text, empty or not
        (the assistant side keys on the event, room noise decodes to "")."""
        if error:
            self.stage("error")
            return
        self._push({"event": "transcript", "text": text})
        self.stage("done")


def wav_to_float32(raw: bytes) -> np.ndarray:
    """Decode a 16kHz mono int16 WAV into float32 [-1, 1] for the model."""
    with wave.open(io.BytesIO(raw), "rb") as wav:
        if wav.getsampwidth() != 2:
            raise ValueError(f"WAV must be 16-bit int, got {wav.getsampwidth() * 8}-bit")
        channels, framerate = wav.getnchannels(), wav.getframerate()
        if framerate != SR:
            raise ValueError(f"WAV must be {SR} Hz, got {framerate} Hz")
        frames = wav.readframes(wav.getnframes())
    audio = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32767
    if channels > 1:
        audio = audio[: len(audio) // channels * channels].reshape(-1, channels).mean(axis=1)
    return audio