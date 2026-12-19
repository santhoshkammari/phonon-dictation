"""Preferences for the Phonon desktop app.

The app only chooses how the existing engine is launched (dictate.py already
accepts these flags); it never changes the engine or the decoder. Stored as a
small JSON file under the XDG config directory.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
import json
import math
import os
from pathlib import Path
import tempfile

import hotkey

# Speech models dictate.py accepts; the app only passes the name through.
MODELS = (
    ("phonon-2", "Phonon-2 · English, 164 MB (default)"),
    ("phonon-2.5-en", "Phonon-2.5 English"),
    ("phonon-2.5", "Phonon-2.5 · 25 languages"),
    ("phonon-nano", "Phonon Nano · 8.4 MB · Apple silicon only"),
)


def config_directory() -> Path:
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config_home / "phonon-dictation"


def settings_path() -> Path:
    return config_directory() / "app.json"


@dataclass
class AppSettings:
    """Engine launch options, mirroring dictate.py's flags."""

    model: str = "phonon-2"        # any id in MODELS
    tap_sec: float = 0.4
    pause_sec: float = 1.0
    fine_pause_sec: float = 0.3
    insert: str = "paste"          # paste | type
    hud: bool = True
    device: int | None = None      # None = system default
    hotkey: str = hotkey.DEFAULT   # any single key plus modifiers, e.g. ctrl+space

    def engine_args(self) -> list[str]:
        args = [
            "--model", self.model,
            "--tap-sec", f"{self.tap_sec:g}",
            "--pause-sec", f"{self.pause_sec:g}",
            "--fine-pause-sec", f"{self.fine_pause_sec:g}",
            "--insert", self.insert,
            "--hotkey", self.hotkey,
        ]
        if not self.hud:
            args.append("--no-hud")
        if self.device is not None:
            args.extend(["--device", str(self.device)])
        return args

    def save(self, path: Path | None = None) -> Path:
        path = Path(path) if path is not None else settings_path()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        payload = json.dumps(self.as_dict(), indent=2) + "\n"
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent, prefix=".app-",
                delete=False,
            ) as settings_file:
                temporary_path = Path(settings_file.name)
                os.chmod(temporary_path, 0o600)
                settings_file.write(payload)
                settings_file.flush()
                os.fsync(settings_file.fileno())
            os.replace(temporary_path, path)
        finally:
            if temporary_path is not None and temporary_path.exists():
                temporary_path.unlink()
        return path

    def as_dict(self) -> dict:
        return {
            "model": self.model,
            "tap_sec": self.tap_sec,
            "pause_sec": self.pause_sec,
            "fine_pause_sec": self.fine_pause_sec,
            "insert": self.insert,
            "hud": self.hud,
            "device": self.device,
            "hotkey": self.hotkey,
        }

    @classmethod
    def load(cls, path: Path | None = None) -> "AppSettings":
        path = Path(path) if path is not None else settings_path()
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(stored, dict):
            return cls()
        settings = cls()
        for field in fields(cls):
            if field.name not in stored:
                continue
            if field.name == "device":
                try:
                    number = int(stored[field.name])
                except (TypeError, ValueError):
                    continue
                settings.device = number if number >= 0 else None
                continue
            try:
                value = _coerce(field.name, stored[field.name])
            except (TypeError, ValueError):
                continue
            if value is not None:
                setattr(settings, field.name, value)
        return settings


def _coerce(name: str, value):
    if name == "model":
        return value if value in {model for model, _ in MODELS} else None
    if name in ("tap_sec", "pause_sec", "fine_pause_sec"):
        number = float(value)
        if not math.isfinite(number):
            return None
        low, high = (0.2, 1.5) if name == "tap_sec" else (0.1, 5.0)
        return min(high, max(low, number))
    if name == "insert":
        return value if value in ("paste", "type") else None
    if name == "hotkey":
        try:
            return hotkey.normalise(value)
        except (TypeError, ValueError):
            return None
    if name == "hud":
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in (0, 1):
            return bool(value)
        return None
    return value
