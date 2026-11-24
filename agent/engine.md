# The speech engine (fermion-research 0.2.3)

Installed in `/home/ntlpt24/main/lib/python3.12/site-packages/fermion/` (that venv has no pip; inspect the files).

## Model

- `FermionResearch/Phonon-2`, profile `five-value`, backend `phonon2-five-value`.
  The file is `phonon-2.bps.tar.zst` (163.5 MB). It unpacks to `~/.cache/fermion/speech/.../model_phonon2_c4c_int6`
  (`model.fermion` container + `config.json` with the vocabulary).
- Architecture: Parakeet-TDT 0.6B v3 (FastConformer encoder, 24 layers, d=1024, 8× subsampling → 80 ms per frame;
  LSTM prediction net 2×640; TDT joint with durations [0..4]; vocabulary of 8192 + blank). English only.

## CPU load path (`_speech/engine_phonon2_cpu.py::load`)

- Threads: `FERMION_CPU_THREADS`, else `min(cpu_count, 16)`. On this laptop that is 8: i5-1135G7, 4C/8T, no AMX,
  so the bf16 autocast stays off.
- `FERMION_P2_CPU` (default `onedot`): the 264 encoder linears run on a packed int8 GEMM C library
  (`_engine_phonon2_cpu`). `fp32` forces the slow dense path.
- `FERMION_P2_CPU_ENC=c` (default): the whole encoder runs in C when the library exposes it.
- `FERMION_P2_CPU_TDT=c` (default): the greedy TDT decode loop runs in C.
- If a binary that ships for this platform fails to load, the load **fails loudly** (self-test). It does not silently
  fall back to a slower path. `speech.describe()` shows which paths actually loaded.
- The log-mel front end is hand-written in torch (preemph 0.97, n_fft 512, hop 160, win 400, 128 slaney mels,
  normalization per utterance). `transformers` is still imported for the `ParakeetForTDT` graph.

## Decode semantics

- `transcribe_array(audio)` → `(text, ...)`, offline over the whole clip. Clips longer than **35 s** are cut into 25–35 s
  windows at pauses (`_speech/segment.py`) and decoded one window after another. Decoding is deterministic
  (greedy). Hotwords are **not** applied on this decoder.
- The normalization statistics cover the whole utterance, so a re-decode of a growing buffer is not
  incremental. `_speech/live.py` (`fermion listen`) does rolling partials by re-decoding the whole in-flight segment
  every ~0.5 s and cuts a segment after ~0.7 s of silence (energy gate, floor 0.004, ratio 0.18, 30 s cap).
  It is a working reference for streaming.

## Memory

The process measured **~1.2 GB RSS** idle after 8 h (52 threads). The fermion notes say the fp32 path takes 2.5 GB and
packed takes less. torch + transformers are most of the import cost and the resident size.
