# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Portuguese speech-to-text using `freds0/distil-whisper-large-v3-ptbr`. The main deliverable is `wisprflow_local.py` — a Windows background app that transcribes voice and injects text at the cursor, like Wisprflow. The repo also ships an adaptive training loop (collect → analyze errors → generate phrases → read aloud → fine-tune LoRA adapter). The legacy `transcribe.py` / `test_pipeline.py` / `mic_test.py` are reference implementations using the older wav2vec2 model.

## Running

```powershell
# Main app (requires Administrator on Windows for global hotkey)
python wisprflow_local.py

# Transcribe a file
python transcribe.py audio.wav
python test_pipeline.py audio.wav

# Interactive mic (ENTER to start/stop)
python mic_test.py
```

## Setup

```powershell
pip install -r requirements.txt
```

Adaptive phrase generation calls OpenRouter. Copy `.env.example` to `.env` and set `OPENROUTER_API_KEY` and `OPENROUTER_MODEL` (default `google/gemini-2.0-flash-001`). Without this, only the "Gerar Frases Adaptativas" menu item fails — the main transcription works without it.

First run downloads ~1.5 GB model, cached by Hugging Face. All scripts set `HF_HUB_OFFLINE=1` before importing transformers to avoid rate-limit (429) errors on subsequent runs, with a fallback to online if cache is missing.

To pre-download the model manually (recommended to avoid rate-limits):

```powershell
# Login first (one-time)
huggingface-cli login

# Download via Python (avoids CLI encoding issues on Windows)
python -c "from huggingface_hub import snapshot_download; snapshot_download('freds0/distil-whisper-large-v3-ptbr')"
```

## Architecture

### `wisprflow_local.py` — main app

Four-thread model:

| Thread | Role |
|---|---|
| Main | `pystray` Win32 message loop (blocks) |
| `keyboard` internal | Fires `_on_key_down` / `_on_key_up` callbacks |
| `sounddevice` internal | Runs only during recording; appends frames via callback |
| `TranscriptionWorker` (daemon) | Drains `queue.Queue` → transcribe → paste |

Key constants at the top of the file: `HOTKEY` (default `"right ctrl"`), `MIN_DURATION_S`, `SILENCE_RMS`, `DEVICE` (auto-detects CUDA).

Text injection uses `pyperclip.copy()` + `keyboard.press_and_release("ctrl+v")`. The clipboard is saved before and restored after to avoid clobbering the user's clipboard.

Tray icons are PIL `Image` objects generated in-memory (no `.ico` files).

Tray menu launches three subprocesses in new `cmd /k` consoles: `read_aloud_session.py` (Sessão de Leitura), `finetune.py` (Treinar Modelo), and an in-thread call to `error_analyzer.analyze_errors` + `adaptive_generator.generate_sentences` (Gerar Frases Adaptativas).

Every successful transcription is logged to `dataset/` by `DataCollector` (`data_collector.py`). If `dataset/adapter/adapter_config.json` exists at startup, a PEFT LoRA adapter is loaded on top of the base model.

#### Transcription (Whisper)

`wisprflow_local.py` uses `AutoProcessor` + `AutoModelForSpeechSeq2Seq` (Whisper architecture). Inference via `model.generate()` — not CTC argmax. Model is loaded with `torch.float16` on CUDA, `float32` on CPU. Generates text with automatic punctuation and normal casing (unlike the old wav2vec2 which returned raw uppercase text).

### Reference scripts

- **`transcribe.py`** — loads `Wav2Vec2Processor` + `Wav2Vec2ForCTC` manually, reads audio with librosa, CTC argmax decode. Uses the old model (`jonatasgrosman/wav2vec2-large-xlsr-53-portuguese`).
- **`test_pipeline.py`** — same via `transformers.pipeline("automatic-speech-recognition")`.
- **`mic_test.py`** — ENTER-based interactive mic loop; same low-level transcription as `transcribe.py`.

### Adaptive training pipeline

- **`data_collector.py`** — appends each transcription (audio + text) to `dataset/` for later analysis/training.
- **`error_analyzer.py`** — scans collected data and produces an error summary.
- **`adaptive_generator.py`** — calls OpenRouter (Gemini Flash) with the error summary to produce target phrases for practice.
- **`read_aloud_session.py`** — interactive console session that prompts the user to read generated phrases aloud, recording labeled audio.
- **`finetune.py`** — fine-tunes a LoRA adapter on collected data; output goes to `dataset/adapter/` and is auto-loaded by the main app on next start.

## Key Constraints

- **Sample rate**: 16 kHz mono everywhere — required by both Wav2Vec2 and Whisper.
- **No version pinning** in `requirements.txt`.
- **`wisprflow_local.py` requires Administrator** on Windows for the `keyboard` global hook.
- All user-facing strings are in PT-BR.
- `WisprflowLocal.spec` builds a standalone `.exe` via PyInstaller. `install_autostart.py` and `launch_wisprflow.bat` set up Windows auto-start.
