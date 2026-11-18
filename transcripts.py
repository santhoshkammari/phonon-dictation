"""Owner-only transcript files for Phonon Dictation."""
from datetime import datetime, timezone
import os
from pathlib import Path
import tempfile
import time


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
