import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from speech_models import (DEFAULT, FERMION, GGUF_FILES, MODELS, TRANSCRIBE_CPP,
                           engine_for, model_path)


class SpeechModelTests(unittest.TestCase):
    def test_the_default_is_listed(self):
        self.assertIn(DEFAULT, [model.id for model in MODELS])

    def test_each_model_names_its_engine(self):
        self.assertEqual(engine_for(DEFAULT), FERMION)
        self.assertEqual(engine_for("cohere-transcribe-2.0-nano"), TRANSCRIBE_CPP)

    def test_an_unknown_model_falls_back_to_fermion(self):
        self.assertEqual(engine_for("not-a-model"), FERMION)

    def test_every_transcribe_cpp_model_has_a_gguf_file(self):
        for model in MODELS:
            if model.engine == TRANSCRIBE_CPP:
                self.assertIn(model.id, GGUF_FILES)

    def test_a_cached_gguf_is_used_without_the_hub(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            cache = Path(temporary_directory)
            _, filename = GGUF_FILES["cohere-transcribe-2.0-nano"]
            cached = cache / "phonon-dictation" / "models" / filename
            cached.parent.mkdir(parents=True)
            cached.write_bytes(b"gguf")
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(cache)}):
                with mock.patch("huggingface_hub.hf_hub_download") as download:
                    self.assertEqual(model_path("cohere-transcribe-2.0-nano"), cached)
            download.assert_not_called()


if __name__ == "__main__":
    unittest.main()
