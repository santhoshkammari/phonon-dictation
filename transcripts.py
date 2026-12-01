"""Owner-only transcript files for Phonon Dictation."""
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import tempfile
import time

_NAME_PATTERN = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2})-(\d{2})-(\d{2})(?:\.(\d+))?Z-\d+\.txt$"
)


@dataclass(frozen=True)
class Transcript:
    """One saved dictation, read from the shared transcript directory."""

    path: Path
    created_at: datetime  # UTC, so the caller decides how to localise it
    text: str

    @property
    def words(self) -> int:
        return len(self.text.split())

    @property
    def characters(self) -> int:
        return len(self.text)


def transcript_directory() -> Path:
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return data_home / "phonon-dictation" / "transcripts"


def save_transcript(directory: Path, text: str, retention_days: int) -> Path:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory.chmod(0o700)
    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S.%fZ")
    created = f"{created}-{time.time_ns()}"
    transcript_path = directory / f"{created}.txt"
    _write_private_file(transcript_path, text)
    _replace_latest(directory, text)
    prune_transcripts(directory, retention_days)
    return transcript_path


def load_latest_transcript(directory: Path) -> str:
    latest_path = directory / "latest.txt"
    if not latest_path.exists():
        return ""
    return latest_path.read_text(encoding="utf-8").rstrip("\n")


def prune_transcripts(directory: Path, retention_days: int) -> None:
    if not directory.exists():
        return
    cutoff = time.time() - retention_days * 24 * 60 * 60
    for transcript_path in directory.glob("*.txt"):
        if transcript_path.stat().st_mtime >= cutoff:
            continue
        transcript_path.unlink()


def list_transcripts(directory: Path, query: str = "") -> list[Transcript]:
    """Saved dictations, newest first. `latest.txt` is a copy, not an entry."""
    if not directory.exists():
        return []
    needle = query.strip().casefold()
    transcripts = []
    for transcript_path in directory.glob("*.txt"):
        if transcript_path.name == "latest.txt" or not transcript_path.is_file():
            continue
        try:
            text = transcript_path.read_text(encoding="utf-8").rstrip("\n")
            created_at = _created_at(transcript_path)
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        if needle and needle not in text.casefold():
            continue
        transcripts.append(Transcript(transcript_path, created_at, text))
    transcripts.sort(key=lambda transcript: (transcript.created_at, transcript.path.name), reverse=True)
    return transcripts


def delete_transcript(path: Path, directory: Path | None = None) -> None:
    """Remove one dictation and keep `latest.txt` pointing at the newest one left."""
    path = Path(path)
    directory = Path(directory) if directory is not None else path.parent
    path.unlink(missing_ok=True)
    remaining = list_transcripts(directory)
    if remaining:
        _replace_latest(directory, remaining[0].text)
    else:
        (directory / "latest.txt").unlink(missing_ok=True)


def clear_transcripts(directory: Path) -> int:
    """Remove every saved dictation, including `latest.txt`; returns how many files went."""
    if not directory.exists():
        return 0
    removed = 0
    for transcript_path in directory.glob("*.txt"):
        try:
            transcript_path.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def _created_at(path: Path) -> datetime:
    match = _NAME_PATTERN.match(path.name)
    if match is None:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    year, month, day, hour, minute, second, fraction = match.groups()
    microsecond = int((fraction or "0").ljust(6, "0")[:6])
    return datetime(year=int(year), month=int(month), day=int(day), hour=int(hour),
                    minute=int(minute), second=int(second), microsecond=microsecond,
                    tzinfo=timezone.utc)


def _write_private_file(path: Path, text: str) -> None:
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".transcript-",
            delete=False,
        ) as transcript_file:
            temporary_path = Path(transcript_file.name)
            os.chmod(temporary_path, 0o600)
            transcript_file.write(text)
            transcript_file.write("\n")
            transcript_file.flush()
            os.fsync(transcript_file.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def _replace_latest(directory: Path, text: str) -> None:
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=directory,
            prefix=".latest-",
            delete=False,
        ) as latest_file:
            temporary_path = Path(latest_file.name)
            os.chmod(temporary_path, 0o600)
            latest_file.write(text)
            latest_file.write("\n")
            latest_file.flush()
            os.fsync(latest_file.fileno())
        os.replace(temporary_path, directory / "latest.txt")
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()
