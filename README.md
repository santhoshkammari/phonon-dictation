# phonon-dictation

Hold **F9**, speak, release — the words are typed wherever your cursor is.
Tap **F9** for a hands-free session, tap again to transcribe. Press
**Ctrl+Alt+V** to type the latest transcript again.

Fully local push-to-talk dictation for Linux/X11, powered by
[Phonon-2](https://huggingface.co/FermionResearch) (164 MB, English, runs on
CPU). No cloud, no account, no API key — audio never leaves your machine.

## Why

Router-to-cloud dictation apps are heavy, subscription-gated, and stream your
voice to someone else's server. This is the opposite: one process, one small
model, ~10x realtime on a laptop CPU. It is intentionally boring — a single
Python file, two shell scripts, nothing else.

## Requirements

- Linux with **X11**, a working mic
- `xdotool`, `xclip` and `xprop` (`sudo apt install xdotool xclip x11-utils`)
- Python 3 with the deps in `requirements.txt`
- PyQt5 for the status pill (optional — `--no-hud` works without it)

## Install & run

```bash
git clone https://github.com/santhoshkammari/phonon-dictation.git
cd phonon-dictation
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

F9 is **grabbed exclusively** at the X11 level, so other apps don't see it
(fine for a function key). Text is pasted through the clipboard (one key press,
Ctrl+Shift+V in terminals) and your clipboard is put back a second later; if the
clipboard holds an image or files, or the window is xterm, the text is typed with
`xdotool` instead. Transcripts are
stored owner-only under `${XDG_DATA_HOME:-~/.local/share}/phonon-dictation/transcripts/`
and kept for two days; `latest.txt` is the newest one.

While you speak, every pause closes a segment that is transcribed in the
background, so on release only the last few seconds are left. A recording's
raw audio is kept (owner-only) under `.../phonon-dictation/audio/` until its
transcript is saved; if the engine crashes, the next start transcribes and
saves what was left there.

## The status pill

A small dark pill at the top-centre of the screen shows state:

- red dot **Listening…** — recording
- amber dot **Transcribing…** — decoding after release
- green dot **Done** — typed (auto-hides)

Click-through, never takes focus, disappears when the job is done.
Disable with `--no-hud` or `PHONON_NO_HUD=1`.

## Options

| flag | env | default | meaning |
|------|-----|---------|---------|
| `--tap-sec` | `PHONON_TAP_SEC` | `0.4` | press shorter than this = tap |
| `--min-sec` | — | `0.3` | recordings shorter than this are ignored |
| `--pause-sec` | `PHONON_PAUSE_SEC` | `0.6` | quiet this long ends a segment (decoded while you talk) |
| `--insert` | `PHONON_INSERT` | `paste` | `paste` (instant) or `type` (key by key, slow for long text) |
| `--device` | — | default | input device index |
| `--no-hud` | `PHONON_NO_HUD` | off | no status pill |
| — | `PHONON_PYTHON` | `python3` | interpreter used by start.sh |
| — | `PHONON_VENV` | — | venv whose `bin/python` runs the engine |
| — | `PHONON_LOG` | `~/.cache/phonon-dictation/dictation.log` | log file |

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Acknowledgments

- **The Phonon team at Fermion Research** — Phonon-2 and the
  `fermion-research` package make local CPU dictation this good.
- Built with [sounddevice](https://python-sounddevice.readthedocs.io/),
  [PyQt5](https://www.riverbankcomputing.com/software/pyqt/),
  [python-xlib](https://github.com/python-xlib/python-xlib),
  [xdotool](https://github.com/jordansissel/xdotool) and numpy.

## Limits

- X11 only. English. 16 kHz mono mic input.
- While the engine runs, F9 reaches no other application.
- A recording shorter than 0.3 s is ignored.

## License

MIT — see [LICENSE](LICENSE).
