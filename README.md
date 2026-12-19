<div align="center">

# phonon-dictation

**Push-to-talk dictation for Linux, fully on your CPU.**\
Hold a key, speak, release — the words land at your cursor.

[![Release](https://img.shields.io/github/v/release/santhoshkammari/phonon-dictation?sort=semver&color=c2703f&label=release)](https://github.com/santhoshkammari/phonon-dictation/releases)
[![Downloads](https://img.shields.io/github/downloads/santhoshkammari/phonon-dictation/total?color=c2703f)](https://github.com/santhoshkammari/phonon-dictation/releases)
[![Stars](https://img.shields.io/github/stars/santhoshkammari/phonon-dictation?color=c2703f)](https://github.com/santhoshkammari/phonon-dictation/stargazers)
[![License](https://img.shields.io/github/license/santhoshkammari/phonon-dictation)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Linux%20%2F%20X11-2f81f7)](#requirements)
[![Python](https://img.shields.io/badge/python-3.10%2B-2f81f7)](#requirements)
[![Tests](https://img.shields.io/badge/tests-70%20passing-3fb950)](#tests)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-c2703f)](#contributing)

</div>

---

## Speed

<img src="docs/speed.svg" width="100%" alt="Median delay from releasing the key to the text: 2.96 s in v1, 0.25 s in v2">

v2 decodes while you speak, so releasing the key leaves only the last second
or two to finish. Measured on 34 one-minute dictations cut from TED talks
(33 min, Whisper-normalized WER), Phonon-2 on 8 CPU threads of an i5-1135G7:

| | v1 | v2 |
|---|---|---|
| word error rate | 2.92% | 2.91% |
| release → text decoded, median | 2.96 s | **0.25 s** |
| release → text decoded, 90th percentile | 3.24 s | 1.01 s |
| putting 1,000 characters on screen | 0.8-2.4 s (typed) | **~0.02 s** (pasted) |
| decoder busy while you speak | ~5% | ~18% |

The model runs at ~45 ms of compute per second of audio (~22× realtime);
loading takes 35-45 s and ~1.2 GB of RAM. English only, no GPU, no cloud, no
account, no API key.

How it got there (hill-climb, full tables in `bench/RESULTS.md` and
`bench/RESULTS-speed.md`):

| step | WER | median wait |
|---|---|---|
| v1: decode the whole recording after release | 2.92% | 2.96 s |
| decode pieces cut at 0.6 s pauses while speaking | 4.12% | 0.34 s |
| cut only at 1 s pauses (seams between sentences) | 2.91% | 0.85 s |
| two-tier: final cuts at 1 s, background decodes at 0.3 s pauses | 3.05% | 0.17 s |
| + clipboard paste instead of typing | same | text visible ~1 s sooner per 1,000 chars |
| + release tail decoded with the 2 s before it, spliced by word timings | 2.91% | 0.25 s |

Short pauses fall inside sentences, and cutting there costs accuracy; long
pauses are safe. Two-tier keeps the safe cuts and re-decodes the unfinished
part at every short pause, so on release only the last second or two is new.
That last piece used to be decoded on its own, starting cold mid-phrase: the
one seam cost 0.13 points (a stray capital, a clipped word). It is now decoded
together with the 2 s before it and spliced onto the earlier text by word
timings, which brings WER back to whole-recording level for 0.08 s.
Reproduce with `python bench/eval.py --strategy "whole2()" "tiered2()" "tiered2(release=ctx,ctx=2.0)"`.

With the real app code fed in real time (`bench/compare.py`), the text was
ready 0.06-0.08 s after release for 11-66 s recordings, against 0.65-3.12 s
in v1.

## Speech models

Two models are offered in Settings, both running on the CPU. Phonon-2.5
English is the default; Cohere Transcribe 2.0 Nano is the accuracy-first
option.

| | Phonon-2.5 English | Cohere Transcribe 2.0 Nano |
|---|---|---|
| default | **yes** | no |
| download | 170 MB | 504 MB (Q8_0 GGUF) |
| runtime | fermion | transcribe.cpp |
| license | CC-BY-4.0 | Apache-2.0 |
| accuracy: Open ASR Leaderboard English avg (9 sets) | 7.05% WER | **5.77% WER** |
| speed: seconds of audio per second of compute | **14-23x** | 4.4-6.0x |
| model load | 1.6 s | 0.2 s |
| peak RAM | 0.9-1.0 GB | 0.7-0.9 GB |

Speed and memory measured on the same laptop as the numbers above
(i5-1135G7, 8 threads), on `samples/fleurs-en.wav` (10.6 s) and
`dots.wav` (35.3 s), two runs each after a warm-up. Accuracy is the
leaderboard's 9-set English short-form average (AMI, Earnings22,
GigaSpeech, SPGISpeech, URGENT24, Monsoon, VoxPopuli, + 2 private sets),
so the two rows are directly comparable.

The trade is clear: Cohere Nano makes ~18% fewer errors, Phonon-2.5 English
is ~3.5x faster. On clean speech both returned the same text on the two
sample clips. Phonon's own model card quotes 4.82% WER, but on 7 sets that
include LibriSpeech - a different and easier basis than the leaderboard
average, so it is not comparable to the numbers above.

Cohere Nano is pinned to the CPU backend: on this laptop's Intel iGPU
(Vulkan) it ran ~15x slower than the CPU. It returns word timestamps, so
the live decoder splices its release decode the same way it does for
fermion.

## Screenshots

<p align="center">
  <img src="docs/history.png" width="49%" alt="History: searchable transcripts with copy, delete and export">
  <img src="docs/settings.png" width="49%" alt="Settings: dictation shortcut, pauses, insert method, status pill, microphone">
</p>

<p align="center"><sub><b>History</b> — every dictation, searchable · <b>Settings</b> — shortcut, pauses, paste or type</sub></p>

## Why another dictation app

Cloud dictation apps are heavy, subscription-gated, and stream your voice to
someone else's server. This is the opposite: one 170 MB model, local decoding
on the CPU, and the text is on screen about 0.2 s after you let go. The engine
is intentionally boring — a few Python files and two shell scripts. The
desktop app is a front end over the same files, not a second engine.

- **Your voice stays here** — audio never leaves the machine, and there is no
  telemetry.
- **Any key can be the dictation key** — default **Ctrl+Space**, change it in
  Settings to a single key or any Ctrl/Alt/Shift/Super combination.
- **Tap or hold** — hold to talk, release to type; a quick tap starts a
  hands-free session that the next tap finishes.
- **Nothing to maintain** — no daemon config, no model server, no API keys.
  `install.sh` and one local model.

## Desktop app

The app reads the same transcript folder the engine writes and launches the
same `start.sh`; dictation and decoding are untouched.

- **History** — every saved dictation, searchable by text or date, with copy,
  delete and export. It refreshes while the engine is dictating.
- **Engine** — start, stop and restart the local engine, see its pid, and
  read the live log without opening a terminal. Starting shows
  "Starting the engine…" and cannot be stopped by a second click.
- **Settings** — dictation shortcut (default Ctrl+Space), tap threshold,
  pause length, preview pause, paste vs type, status pill, microphone, speech
  model, and launch at login. These are the flags `dictate.py` already
  accepts; the app just passes them to `start.sh`.
- **One store** — nothing is copied into a second database. The engine and
  the app share `~/.local/share/phonon-dictation/transcripts/`.

The warm charcoal and copper theme comes from OpenChamber's design tokens.

## Install

```bash
git clone https://github.com/santhoshkammari/phonon-dictation.git
cd phonon-dictation
./install.sh
```

Or download **`phonon-dictation-2.1.1.tar.gz`** from the
[latest release](https://github.com/santhoshkammari/phonon-dictation/releases/latest),
unpack it, and run `./install.sh` in that folder.

That is the whole install. `install.sh` checks the system packages, builds
`.venv` with the Python deps the first time, and installs the app menu entry
and icon for your user — no sudo. It takes the CPU torch wheel, since
dictation never needs a GPU. Then launch **Phonon Dictation** from the app
menu (or run `phonon-dictation`) and press **Start**. The first engine start
downloads the 170 MB Phonon-2.5 English model, once (picking Cohere
Transcribe 2.0 Nano in Settings downloads its 504 MB GGUF instead).

Already have a Python with the deps? Skip the venv:

```bash
PHONON_PYTHON=/path/to/python ./install.sh
```

The lower-level pieces are there too: `./install-app.sh` only writes the
desktop entry, icon and `~/.local/bin/phonon-dictation` link (honouring
`PHONON_VENV` or `PHONON_PYTHON`), and `./app.sh` launches the app straight
from the repo. Closing the app does not stop the engine; that is deliberate.

### Requirements

- Linux with **X11**, a working mic
- `xdotool`, `xclip`, `xprop` and PortAudio
  (`sudo apt install xdotool xclip x11-utils libportaudio2 python3-venv`)
- Python 3.10+ with the deps in `requirements.txt` (`install.sh` handles this)
- PyQt5 for the status pill and the desktop app (the engine still runs with
  `--no-hud` without it)

## Use it

Hold **Ctrl+Space**, speak, release. Tap it for a hands-free session; tap
again to finish. Press **Ctrl+Alt+V** to type the latest transcript again.

The shortcut is **grabbed exclusively** at the X11 level, so other apps don't
see it. You can change it to any single key plus modifiers in Settings, or
with `--hotkey` / `PHONON_HOTKEY`:

```bash
./start.sh start --hotkey f9
./start.sh start --hotkey alt+shift+d
```

Text is pasted through the clipboard (one key press, Ctrl+Shift+V in
terminals) and your clipboard is put back a second later; if the clipboard
holds an image or files, or the window is xterm, the text is typed with
`xdotool` instead. Transcripts are stored owner-only under
`${XDG_DATA_HOME:-~/.local/share}/phonon-dictation/transcripts/` and kept for
two days; `latest.txt` is the newest one.

A recording's raw audio is kept (owner-only) under
`.../phonon-dictation/audio/` until its transcript is saved; if the engine
crashes, the next start transcribes and saves what was left there.

### The status pill

A small dark pill under the top bar shows state:

- red dot **Listening…** — recording
- amber dot **Transcribing…** — finishing the last second after release
- green dot **Done** — typed (auto-hides)

Click-through, never takes focus, disappears when the job is done.
Disable with `--no-hud` or `PHONON_NO_HUD=1`.

The pill is override-redirect and sits just under the top bar: it never
registers with the window manager, so the shortcut cannot open the dash or
take the paste.

## Run the engine without the app

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

./start.sh          # background; model loads in ~45s (auto-downloads once)
./start.sh status
./stop.sh
./start.sh run      # foreground, ctrl-c stops
```

The first run downloads the Phonon-2.5 English model (170 MB); after that
it works offline.

Logs go to `~/.cache/phonon-dictation/dictation.log`, the pid to
`~/.cache/phonon-dictation/engine.pid`.

### Options

| flag | env | default | meaning |
|------|-----|---------|---------|
| `--hotkey` | `PHONON_HOTKEY` | `ctrl+space` | dictation shortcut: `f9`, `ctrl+space`, `alt+shift+d`, `super+period` |
| `--tap-sec` | `PHONON_TAP_SEC` | `0.4` | press shorter than this = tap |
| `--min-sec` | — | `0.3` | recordings shorter than this are ignored |
| `--pause-sec` | `PHONON_PAUSE_SEC` | `1.0` | quiet this long closes a window; its text is final |
| `--fine-pause-sec` | `PHONON_FINE_PAUSE_SEC` | `0.3` | quiet this long decodes the open window in the background |
| `--insert` | `PHONON_INSERT` | `paste` | `paste` (instant) or `type` (key by key, slow for long text) |
| `--device` | — | default | input device index |
| `--no-hud` | `PHONON_NO_HUD` | off | no status pill |
| — | `PHONON_PYTHON` | `python3` | interpreter used by start.sh |
| — | `PHONON_VENV` | — | venv whose `bin/python` runs the engine |
| — | `PHONON_LOG` | `~/.cache/phonon-dictation/dictation.log` | log file |

The desktop app's own settings live in `~/.config/phonon-dictation/app.json`.

## How it works

The engine keeps a microphone stream open, grabs the shortcut and
`Ctrl+Alt+V`, and feeds 16 kHz audio to a two-tier segmenter. Short pauses
(0.3 s) start a background decode of the open window; long pauses (1 s) make
the text final; on release only the last second or two is decoded. The
decoder is [Phonon-2](https://huggingface.co/FermionResearch) through
`fermion-research`. Transcripts are plain text files in one folder, so the
app, the engine and `grep` all see the same thing.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

60 tests: the hotkey parser, settings and launch flags, the engine
controller, the status pill's X11 attributes, and headless Qt smoke tests of
the window. The Qt tests need PyQt5 and run with
`QT_QPA_PLATFORM=offscreen`.

## Contributing

Issues and pull requests are welcome — especially X11 quirks on other
desktops, keyboard layouts and languages.

- Keep the engine and decoder behaviour intact; the app is a front end.
- Run the test suite before opening a PR.
- For a UI change, include a screenshot.

## Limits

- X11 only. English. 16 kHz mono mic input.
- While the engine runs, the shortcut reaches no other application.
- A recording shorter than 0.3 s is ignored.
- The desktop app reads two days of history; the engine owns that retention.

## Acknowledgments

- **The Phonon team at Fermion Research** — Phonon-2 and the
  `fermion-research` package make local CPU dictation this good.
- **[Hex](https://github.com/anomalyco/hex)** (MIT) — the desktop shape
  (history, settings, engine control) is inspired by it. Hex is not used
  directly because it does not run Phonon-2.
- **OpenChamber** — the desktop app's warm charcoal, copper and
  hairline-border theme comes from the OpenChamber design tokens; see
  `assets/openchamber-tokens.css`.
- Built with [sounddevice](https://python-sounddevice.readthedocs.io/),
  [PyQt5](https://www.riverbankcomputing.com/software/pyqt/),
  [python-xlib](https://github.com/python-xlib/python-xlib),
  [xdotool](https://github.com/jordansissel/xdotool) and numpy.

## License

MIT — see [LICENSE](LICENSE).
