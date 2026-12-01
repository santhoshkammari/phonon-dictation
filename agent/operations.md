# Operations on this laptop

- Session: X11 (GNOME). Python: `/home/ntlpt24/main/bin/python` (3.12, has fermion 0.2.3, torch, PyQt5).
- **Autostart:** `~/.config/autostart/phonon-dictation.desktop`
  `Exec=env PHONON_VENV=/home/ntlpt24/main .../phonon-dictation/start.sh start`, delay 8 s.
  (Its `Comment=` is written from the saved shortcut, default Ctrl+Space.)
- Control: `./start.sh` (bg) · `./start.sh status` · `./stop.sh` · `./start.sh run` (fg). For the same venv:
  `PHONON_VENV=/home/ntlpt24/main ./start.sh ...`.
- `start.sh start` **truncates** the log (`: > "$LOG"`), so the previous run's log is lost on restart.
- `stop.sh` kills the pid from the pidfile, then runs `pkill -f "$HERE/dictate.py"`.
- State: pid `~/.cache/phonon-dictation/engine.pid`, log `~/.cache/phonon-dictation/dictation.log`
  (ANSI-colored; each utterance logs `■ Ns transcribing...`, `> text`, `decoded in Xs`).
- Transcripts: `~/.local/share/phonon-dictation/transcripts/` (contains private dictation, so don't paste it anywhere).
- The engine owns the shortcut (`--hotkey`, default ctrl+space) while it runs. To test a new build, stop the
  live engine first, or the grab fails (`cannot grab Ctrl+Space` → exit 1).
- Tests: `/home/ntlpt24/main/bin/python -m unittest discover -s tests -v` (transcripts only; dictate.py has
  import-time side effects: it loads the model and grabs keys, so it cannot be imported in tests as written).
- Remote: `github.com/santhoshkammari/phonon-dictation` (public, MIT). `main` = v2 (two-tier + paste); branch `v1` and tag `v1.0` = the first release `d4c24f2`.
