"""Start, stop and observe the existing dictation engine from the desktop app.

The app never re-implements dictation: it runs the repo's own start.sh/stop.sh
and passes the flags dictate.py already supports. Engine state lives in the
same ~/.cache/phonon-dictation files start.sh uses.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import hotkey
from app_settings import AppSettings


def cache_directory() -> Path:
    cache_home = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return cache_home / "phonon-dictation"


def pid_path() -> Path:
    return cache_directory() / "engine.pid"


def log_path() -> Path:
    return cache_directory() / "dictation.log"


def autostart_path() -> Path:
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config_home / "autostart" / "phonon-dictation.desktop"


@dataclass(frozen=True)
class EngineState:
    running: bool
    pid: int | None
    pid_path: Path
    log_path: Path
    argv: list[str] = field(default_factory=list)


class EngineController:
    """Thin wrapper over the repo's shell scripts; no engine code lives here."""

    def __init__(self, repo_directory: Path, python: str | None = None):
        self.repo_directory = Path(repo_directory)
        if python is None:
            venv = os.environ.get("PHONON_VENV", "").strip()
            python = str(Path(venv) / "bin" / "python") if venv else sys.executable
        self.python = python
        self.start_script = self.repo_directory / "start.sh"
        self.stop_script = self.repo_directory / "stop.sh"

    # --------------------------------------------------------------- state
    def status(self) -> EngineState:
        pid = self._running_pid()
        return EngineState(pid is not None, pid, pid_path(), log_path(),
                           self._argv(pid) if pid is not None else [])

    def running_hotkey(self) -> str:
        """The shortcut the running engine actually holds, or '' when unknown."""
        return self.hotkey_in(self.running_argv())

    @staticmethod
    def hotkey_in(argv: list[str]) -> str:
        if "--hotkey" in argv:
            index = argv.index("--hotkey")
            if index + 1 < len(argv):
                try:
                    return hotkey.label(argv[index + 1])
                except ValueError:
                    return argv[index + 1]
        return hotkey.label(hotkey.DEFAULT) if argv else ""

    def running_argv(self) -> list[str]:
        """The command line of the running engine, empty when it is not up."""
        pid = self._running_pid()
        return self._argv(pid) if pid is not None else []

    @staticmethod
    def _argv(pid: int) -> list[str]:
        try:
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return []
        return [part.decode(errors="replace") for part in raw.split(b"\0") if part]

    def _running_pid(self) -> int | None:
        pid = _read_pid(pid_path())
        if pid is not None and _is_engine(pid, self.repo_directory):
            return pid
        return _find_engine(self.repo_directory)

    # -------------------------------------------------------------- actions
    def start(self, settings: AppSettings) -> tuple[bool, str]:
        if self.status().running:
            return True, "engine is already running"
        command = [str(self.start_script), "start", *settings.engine_args()]
        return self._run(command, "started")

    def stop(self) -> tuple[bool, str]:
        state = self.status()
        if not state.running:
            _remove_pid_file()
            return True, "engine is already stopped"
        ok, message = self._run([str(self.stop_script)], "stopped")
        if not ok:
            return False, message
        _remove_pid_file()
        # stop.sh returns as soon as it sends the signal. Wait for the process
        # to really exit, otherwise a restart looks at a dying engine, decides
        # it is still running and never launches the new one.
        self._wait_for_exit(state.pid)
        return True, message

    def _wait_for_exit(self, pid: int | None, timeout: float = 10.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            alive = pid is not None and Path(f"/proc/{pid}").exists()
            if not alive and self._running_pid() is None:
                return
            time.sleep(0.1)

    def restart(self, settings: AppSettings) -> tuple[bool, str]:
        if self.status().running:
            ok, message = self.stop()
            if not ok:
                return False, message
        return self.start(settings)

    def _run(self, command: list[str], verb: str) -> tuple[bool, str]:
        if not Path(command[0]).exists():
            return False, f"missing launcher: {command[0]}"
        environment = os.environ.copy()
        environment["PHONON_PYTHON"] = self.python
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=20,
                env=environment, cwd=str(self.repo_directory), check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return False, f"could not run {command[0]}: {error}"
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip().splitlines()
            return False, detail[-1] if detail else f"engine action failed (exit {result.returncode})"
        return True, "engine " + verb

    def is_ready(self) -> bool:
        """True once the engine printed its ready line; loading takes ~45 s."""
        return "ready:" in self.tail_log(20)

    def startup_error(self) -> str:
        """The engine's own last words when it could not take the shortcut."""
        for line in reversed(self.tail_log(120).splitlines()):
            line = _ANSI_PATTERN.sub("", line).strip()
            if line.startswith("cannot grab") or line.startswith("cannot use hotkey"):
                return line
        return ""

    # ------------------------------------------------------------------ log
    def tail_log(self, lines: int = 400) -> str:
        path = log_path()
        try:
            with path.open("rb") as log_file:
                log_file.seek(0, os.SEEK_END)
                size = log_file.tell()
                log_file.seek(max(0, size - 96 * 1024))
                data = log_file.read().decode("utf-8", errors="replace")
        except OSError:
            return ""
        return "\n".join(data.splitlines()[-lines:])

    # ------------------------------------------------------------- autostart
    def write_autostart(self, settings: AppSettings) -> Path:
        path = autostart_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        arguments = " ".join(_desktop_quote(part) for part in settings.engine_args())
        executable = _desktop_quote(self.python)
        start_script = _desktop_quote(str(self.start_script))
        content = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Phonon Dictation\n"
            f"Comment=Local push-to-talk dictation (hold {hotkey.label(settings.hotkey)})\n"
            f"Exec=env PHONON_PYTHON={executable} {start_script} start {arguments}\n"
            "Terminal=false\n"
            "NoDisplay=true\n"
            "X-GNOME-Autostart-enabled=true\n"
        )
        path.write_text(content, encoding="utf-8")
        os.chmod(path, 0o600)
        return path

    def remove_autostart(self) -> None:
        autostart_path().unlink(missing_ok=True)


def _read_pid(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _cmdline(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return ""


def _is_engine(pid: int, repo_directory: Path) -> bool:
    return str((repo_directory / "dictate.py").resolve()) in _cmdline(pid)


def _find_engine(repo_directory: Path) -> int | None:
    """Find the engine when it was started without a pid file (manual run)."""
    expected = str((repo_directory / "dictate.py").resolve())
    try:
        entries = os.listdir("/proc")
    except OSError:
        return None
    for entry in entries:
        if not entry.isdigit():
            continue
        if expected in _cmdline(int(entry)):
            return int(entry)
    return None


def _remove_pid_file() -> None:
    pid_path().unlink(missing_ok=True)


_ANSI_PATTERN = re.compile(r"\x1b\[[0-9;]*m")


def _desktop_quote(value: str) -> str:
    if value and not any(character in value for character in ' \t\n"\\$'):
        return value
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")
    return f'"{escaped}"'
