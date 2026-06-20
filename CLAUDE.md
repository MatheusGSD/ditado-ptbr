# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Cross-platform Portuguese speech-to-text using `freds0/distil-whisper-large-v3-ptbr`. The
main deliverable is the `wisprflow` app — a background dictation tool (Windows/macOS/Linux)
that transcribes voice and injects text at the cursor, like Wisprflow. The repo also ships
an adaptive training loop (collect → analyze errors → generate phrases → read aloud →
fine-tune LoRA adapter).

The project is an installable Python package under `src/wisprflow/`.

## Running

```bash
pip install -e .[training,dev]   # editable install with training + dev extras

wisprflow              # main app (tray)  — or: python -m wisprflow
wisprflow-read-aloud   # guided reading session (collect labeled audio)
wisprflow-generate     # generate adaptive phrases (OpenRouter)
wisprflow-train        # fine-tune LoRA adapter
wisprflow-autostart    # install OS autostart (--remove to uninstall)
wisprflow-launcher     # create clickable shortcut to open the app (--remove); Windows = elevated
```

`wisprflow` needs the keyboard hook permission: **Windows** run as Administrator; **macOS**
grant Accessibility/Input Monitoring; **Linux** use X11.

## Setup notes

Adaptive phrase generation calls OpenRouter. Copy `.env.example` to `.env` and set
`OPENROUTER_API_KEY` and `OPENROUTER_MODEL` (default `google/gemini-2.0-flash-001`). Without
it, only `wisprflow-generate` (and the tray "Gerar Frases Adaptativas") fails — transcription
works regardless.

The optional **LLM polish** (`polish.py`) also uses OpenRouter (same `OPENROUTER_API_KEY`),
but is **off by default** and configured in the window (Configurações → Polimento por LLM):
`settings.polish_enabled` / `openrouter_model` (default `google/gemma-3-4b-it`) /
`openrouter_api_key`. It calls the REST API via stdlib `urllib` (no `openai`/`requests` in
core, so it ships in the frozen `.exe`), runs between `transcribe()` and paste, and **falls
back to the raw text on any failure** — never blocking dictation. Keep it optional to preserve
the 100%-offline mode.

First run downloads ~1.5 GB model, cached by Hugging Face. `wisprflow.model` sets
`HF_HUB_OFFLINE=1` before importing transformers to avoid rate-limit (429) errors, with a
fallback to online if the cache is missing.

## Architecture

```
src/wisprflow/
├─ config.py        # MODEL_ID, SAMPLE_RATE, HOTKEY, thresholds, data paths,
│                   #   get_device()/get_dtype()/get_device_name(). torch imported lazily.
├─ model.py         # load_model(), transcribe(), warmup() — single shared source
├─ app.py           # WisprApp (tray + hotkey + transcription worker) + main()
├─ icon.py          # mic_image()/write_ico()/write_icns() — single mic glyph (tray + .exe .ico + shortcut)
├─ polish.py        # optional LLM cleanup of the transcript (OpenRouter via stdlib urllib)
├─ autostart.py     # OS autostart (schtasks / launchd / XDG)
├─ launcher.py      # clickable shortcut to open the app per OS (Windows .lnk run-as-admin)
├─ platform/        # OS integration (detected via sys.platform; never imports stdlib `platform`)
│  ├─ hotkey.py     # HotkeyListener (pynput) — push-to-talk
│  ├─ clipboard.py  # paste_text() — clipboard + Ctrl/Cmd+V via pynput
│  ├─ terminal.py   # open_terminal() — new terminal window per OS
│  ├─ indicator.py  # RecordingIndicator — Tk "● ouvindo" overlay (own thread, best-effort)
│  └─ logfile.py    # setup_logging() — redirect stdout/stderr when frozen
└─ training/
   ├─ data_collector.py   # DataCollector → dataset/metadata.jsonl + dataset/audio/*.wav
   ├─ error_analyzer.py   # analyze_errors() — per-word error rates from read_aloud entries
   ├─ adaptive_generator.py # generate_sentences() via OpenRouter; sentence queue helpers
   ├─ read_aloud.py       # guided reading session (records labeled audio, computes WER)
   └─ finetune.py         # LoRA/PEFT fine-tuning → dataset/adapter/ (auto-loaded next start)
```

Detailed docs: `docs/ARCHITECTURE.md`, `docs/PLATFORMS.md`, `docs/CONTRIBUTING.md`,
`docs/ROADMAP.md`.

### Device selection

`config.get_device()` picks CUDA → XPU (Intel Arc) → MPS (Apple) → CPU; force CPU with
`WISPRFLOW_FORCE_CPU=1`. `get_dtype()` uses float16 on cuda/xpu, float32 on mps/cpu.

### Transcription (Whisper)

`wisprflow.model` uses `AutoProcessor` + `AutoModelForSpeechSeq2Seq` (Whisper). Inference via
`model.generate(language="portuguese", task="transcribe")`. Generates text with punctuation
and normal casing.

### Threads (app)

| Thread | Role |
|---|---|
| Main | `pystray` message loop (blocks) |
| pynput Listener | Fires `_start_recording` / `_stop_recording` |
| sounddevice | Runs only during recording; appends frames |
| `TranscriptionWorker` (daemon) | Drains `queue.Queue` → transcribe → paste → save |

Text injection: `platform.clipboard.paste_text()` saves the clipboard, copies, sends
Ctrl+V (Cmd+V on macOS) via pynput, restores. Tray icons are in-memory PIL images. Tray
menu launches training modules in a new terminal via `platform.terminal.open_terminal`.

## Data paths

`config` resolves `DATA_DIR` non-destructively: `$WISPRFLOW_DATA_DIR` → `./dataset` (if it
exists in cwd) → OS user-data dir (`platformdirs`). Audio + metadata + LoRA adapter +
sentence queue all live under it. If `dataset/adapter/adapter_config.json` exists at startup,
a PEFT adapter is loaded on top of the base model.

## Packaging

`packaging/WisprflowLocal.spec` + `scripts/build.py` build a standalone executable via
PyInstaller (`pip install -e .[build]; python scripts/build.py`). onedir; model NOT bundled
(downloaded on first use). `console=False` → logs go to a file via `platform.logfile`.

The packaged app is **dictation-only**: `app._run_tray` gates the training menu items behind
`not getattr(sys, "frozen", False)`, and the spec does not bundle the training submodules/deps.
The training pipeline runs only from a pip install via the `wisprflow-*` console scripts.

## Key Constraints

- **Sample rate**: 16 kHz mono everywhere — required by Whisper.
- **Dependencies** live in `pyproject.toml` (no version pinning). `requirements.txt` only
  points to it. Core = dictation app; `training`/`dev`/`build` are extras.
- **OS-specific code** stays in `wisprflow/platform/`.
- **Lazy heavy imports**: `torch` (in `config`/`model`) and `pynput` (in `platform`) are
  imported inside functions so module import stays cheap and CI/headless-safe.
- All user-facing strings are in PT-BR.
- Tests cover pure logic only — no model download, no audio devices.
