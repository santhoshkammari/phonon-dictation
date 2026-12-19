"""The speech models the app can start, and how each one loads.

One list feeds the Settings dropdown and the engine, so a model id means the
same thing in both places. Fermion models are fetched by the fermion package;
GGUF models are fetched here and run through transcribe.cpp on the CPU.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

FERMION = "fermion"
TRANSCRIBE_CPP = "transcribe.cpp"


@dataclass(frozen=True)
class SpeechModel:
    id: str
    label: str
    engine: str


MODELS = (
    SpeechModel("phonon-2.5-en", "Phonon-2.5 English · 157 MB (default)", FERMION),
    SpeechModel("cohere-transcribe-2.0-nano", "Cohere Transcribe 2.0 Nano · 504 MB · CPU", TRANSCRIBE_CPP),
)
DEFAULT = MODELS[0].id

#: GGUF files for the transcribe.cpp models: model id -> (Hub repo, file name).
GGUF_FILES = {
    "cohere-transcribe-2.0-nano": (
        "handy-computer/cohere-transcribe-2.0-nano-gguf",
        "cohere-transcribe-2.0-nano-Q8_0.gguf",
    ),
}


def engine_for(model_id: str) -> str:
    for model in MODELS:
        if model.id == model_id:
            return model.engine
    return FERMION          # fermion names its own error for an unknown model


def model_path(model_id: str) -> Path:
    """The local GGUF file, downloaded from the Hub once."""
    repo, filename = GGUF_FILES[model_id]
    cache_home = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    directory = cache_home / "phonon-dictation" / "models"
    path = directory / filename
    if path.exists():
        return path
    from huggingface_hub import hf_hub_download
    return Path(hf_hub_download(repo_id=repo, filename=filename, local_dir=directory))
