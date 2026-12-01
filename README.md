# phonon-dictation

Hold **Ctrl+Space**, speak, release — the words are typed wherever your
cursor is. Tap it for a hands-free session, tap again to transcribe. Press
**Ctrl+Alt+V** to type the latest transcript again. The shortcut is yours to
change: any single key, with Ctrl, Alt, Shift or Super, in Settings. There is
also a small desktop app for history, settings and engine control.

Fully local push-to-talk dictation for Linux/X11, powered by
[Phonon-2](https://huggingface.co/FermionResearch) (164 MB, English, runs on
CPU). No cloud, no account, no API key — audio never leaves your machine.

## Why

Router-to-cloud dictation apps are heavy, subscription-gated, and stream your
voice to someone else's server. This is the opposite: one small model, ~20x
realtime on a laptop CPU, and the text lands about 0.2 s after you let go.
The engine is intentionally boring: a few Python files and two shell
scripts. The desktop app is a front end over the same files, not a second
engine.

## Desktop app

<img src="docs/app.png" width="100%" alt="Phonon Dictation history window">

The app reads the same transcript folder the engine writes and launches the
same `start.sh`; dictation and decoding are untouched.

- **History** — every saved dictation, searchable by text or date, with copy,
  delete and export. It refreshes while the engine is dictating.
- **Engine** — start, stop and restart the local engine, see its pid, and
  read the live log without opening a terminal.
- **Settings** — dictation shortcut (default Ctrl+Space), tap threshold,
  pause length, preview pause, paste vs type, status pill, microphone, and
  launch at login. These are the flags `dictate.py` already accepts; the app
  just passes them to `start.sh`.
- **One store** — nothing is copied into a second database. The engine and
  the app share `~/.local/share/phonon-dictation/transcripts/`.

## Quick start

```bash
git clone https://github.com/santhoshkammari/phonon-dictation.git
cd phonon-dictation
./install.sh
```

That is the whole install. `install.sh` checks the system packages, builds
`.venv` with the Python deps the first time, and installs the app menu entry
and icon for your user - no sudo. It takes the CPU torch wheel, since
dictation never needs a GPU. Then launch **Phonon Dictation** from the app
menu (or run `phonon-dictation`) and press **Start**. The first engine start
downloads the 164 MB Phonon-2 model, once.

Already have a Python with the deps? Skip the venv:

```bash
PHONON_PYTHON=/path/to/python ./install.sh
```

The lower-level pieces are there too: `./install-app.sh` only writes the
desktop entry, icon and `~/.local/bin/phonon-dictation` link (honouring
`PHONON_VENV` or `PHONON_PYTHON`), and `./app.sh` launches the app straight
from the repo. Closing the app does not stop the engine; that is deliberate.

## Requirements

- Linux with **X11**, a working mic
- `xdotool`, `xclip`, `xprop` and PortAudio
  (`sudo apt install xdotool xclip x11-utils libportaudio2 python3-venv`)
- Python 3 with the deps in `requirements.txt` (`install.sh` handles this)
- PyQt5 for the status pill and the desktop app (the engine still runs with
  `--no-hud` without it)

## Run the engine without the app

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

./start.sh          # background; model loads in ~45s (auto-downloads once)
./start.sh status
./stop.sh
./start.sh run      # foreground, ctrl-c stops
```

The first run downloads the Phonon-2 model (164 MB) into the Hugging Face
cache; after that it works offline.

Logs go to `~/.cache/phonon-dictation/dictation.log`, the pid to
`~/.cache/phonon-dictation/engine.pid`.

The shortcut is **grabbed exclusively** at the X11 level, so other apps don't see it
(fine for a function key). Text is pasted through the clipboard (one key press,
Ctrl+Shift+V in terminals) and your clipboard is put back a second later; if the
clipboard holds an image or files, or the window is xterm, the text is typed with
`xdotool` instead. Transcripts are
stored owner-only under `${XDG_DATA_HOME:-~/.local/share}/phonon-dictation/transcripts/`
and kept for two days; `latest.txt` is the newest one.

While you speak, the audio is decoded in the background: every short pause
(0.3 s) decodes what you have said so far, and every long pause (1 s) fixes the
text up to that point. On release only the last second or two is left, so the
text appears about 0.2 s after you let go (median, 60 s dictations; it used to
take ~3 s). A recording's
raw audio is kept (owner-only) under `.../phonon-dictation/audio/` until its
transcript is saved; if the engine crashes, the next start transcribes and
saves what was left there.

## Speed and accuracy

v2 (this version) decodes while you speak and pastes the result. v1 (branch `v1`)
decoded everything after release and typed it key by key. Measured on 34
one-minute dictations cut from TED talks (33 min, Whisper-normalized WER),
Phonon-2 on 8 CPU threads of an i5-1135G7:

| | v1 | v2 |
|---|---|---|
| word error rate | 2.92% | 3.05% |
| release → text decoded, median | 2.96 s | **0.17 s** |
| release → text decoded, 90th percentile | 3.24 s | 0.93 s |
| putting 1,000 characters on screen | 0.8-2.4 s (typed) | **~0.02 s** (pasted) |
| decoder busy while you speak | ~5% | ~18% |

The model runs at ~45 ms of compute per second of audio (~22x realtime);
loading takes 35-45 s and ~1.2 GB of RAM.

How we got there (hill-climb, full tables in `bench/RESULTS.md` and
`bench/RESULTS-speed.md`):

| step | WER | median wait |
|---|---|---|
| v1: decode the whole recording after release | 2.92% | 2.96 s |
| decode pieces cut at 0.6 s pauses while speaking | 4.12% | 0.34 s |
| cut only at 1 s pauses (seams between sentences) | 2.91% | 0.85 s |
| two-tier: final cuts at 1 s, background decodes at 0.3 s pauses | 3.05% | 0.17 s |
| + clipboard paste instead of typing | same | text visible ~1 s sooner per 1,000 chars |

Short pauses fall inside sentences, and cutting there costs accuracy; long
pauses are safe. Two-tier keeps the safe cuts and re-decodes the unfinished
part at every short pause, so on release only the last second or two is new.
Reproduce with `python bench/eval.py --strategy "whole()" "tiered()"`.

With the real app code fed in real time (`bench/compare.py`), the text was
ready 0.06-0.08 s after release for 11-66 s recordings, against 0.65-3.12 s
in v1.

## The status pill

A small dark pill at the top-centre of the screen shows state:

- red dot **Listening…** — recording
- amber dot **Transcribing…** — finishing the last second after release
- green dot **Done** — typed (auto-hides)

Click-through, never takes focus, disappears when the job is done.
Disable with `--no-hud` or `PHONON_NO_HUD=1`.

The pill is override-redirect and sits just under the top bar: it never
registers with the window manager, so the shortcut cannot open the dash or
take the paste.

## Options

| flag | env | default | meaning |
|------|-----|---------|---------|
| `--tap-sec` | `PHONON_TAP_SEC` | `0.4` | press shorter than this = tap |
| `--min-sec` | — | `0.3` | recordings shorter than this are ignored |
| `--pause-sec` | `PHONON_PAUSE_SEC` | `1.0` | quiet this long closes a window; its text is final |
| `--fine-pause-sec` | `PHONON_FINE_PAUSE_SEC` | `0.3` | quiet this long decodes the open window in the background |
| `--insert` | `PHONON_INSERT` | `paste` | `paste` (instant) or `type` (key by key, slow for long text) |
| `--hotkey` | `PHONON_HOTKEY` | `ctrl+space` | dictation shortcut: `f9`, `ctrl+space`, `alt+shift+d`, `super+period` |
| `--device` | — | default | input device index |
| `--no-hud` | `PHONON_NO_HUD` | off | no status pill |
| — | `PHONON_PYTHON` | `python3` | interpreter used by start.sh |
| — | `PHONON_VENV` | — | venv whose `bin/python` runs the engine |
| — | `PHONON_LOG` | `~/.cache/phonon-dictation/dictation.log` | log file |

The desktop app's own settings live in `~/.config/phonon-dictation/app.json`.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The app's Qt tests run headless (`QT_QPA_PLATFORM=offscreen`), so PyQt5 is
needed for the suite.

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

## Limits

- X11 only. English. 16 kHz mono mic input.
- While the engine runs, the shortcut reaches no other application.
- A recording shorter than 0.3 s is ignored.
- The desktop app reads two days of history; the engine owns that retention.

## License

MIT — see [LICENSE](LICENSE).
