# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Cross-platform Portuguese speech-to-text using `freds0/distil-whisper-large-v3-ptbr`. The
main deliverable is the `wisprflow` app — a background dictation tool (Windows/macOS/Linux)
that transcribes voice and injects text at the cursor, like Wisprflow. The repo also ships
an adaptive training loop (collect → analyze errors → generate phrases → read aloud →
fine-tune LoRA adapter).

The project is an installable Python package under `src/wisprflow/`. Domain terms (ditado,
captura, entrega, bandeja, janela…) are defined in `GLOSSARY.md`; use them as defined there.

## Running

```bash
pip install -e .[training,dev]   # editable install with training + dev extras

wisprflow              # main app (tray)  — or: python -m wisprflow
wisprflow-read-aloud   # guided reading session (collect labeled audio)
wisprflow-generate     # generate adaptive phrases (OpenRouter)
wisprflow-export-polish # export cru→limpo pairs from metadata.jsonl → JSONL for a polish LoRA
wisprflow-train        # fine-tune LoRA adapter
wisprflow-autostart    # install OS autostart (--remove to uninstall; --admin: Windows, elevated)
wisprflow-launcher     # create clickable shortcut to open the app (--remove; --admin: Windows, elevated)
```

`wisprflow` needs the keyboard hook permission: **macOS** grant Accessibility/Input
Monitoring; **Linux** use X11. On **Windows** it works without elevation; Administrator is only
needed to dictate into elevated windows (measured 2026-12-17).

Tests: `python -m pytest`; lint: `python -m ruff check .` + `python -m ruff format --check .`.
In a git worktree, run tests as `PYTHONPATH=src python -m pytest` — the editable install points
at the main checkout's `src`, so plain pytest would test the wrong code.

## Setup notes

Adaptive phrase generation calls OpenRouter. Copy `.env.example` to `.env` and set
`OPENROUTER_API_KEY`; `OPENROUTER_MODEL` is optional (default `adaptive_generator.DEFAULT_MODEL`
= `google/gemini-3.5-flash-lite`, picked by `bench/eval_generator.py`; an explicit retired ID
like `google/gemini-2.0-flash-001` is still honored but warns — the `.env` is never rewritten).
Responses are validated before entering the queue (target word, length, symbols, terminal
punctuation — read-aloud WER is computed with punctuation); failures raise `GenerationError`
(not `ValueError`, which callers read as "missing key"). Without the key, only
`wisprflow-generate` (and the tray "Gerar Frases Adaptativas") fails — transcription works
regardless. Models keep being released and retired: `python bench/check_models.py` checks every
cloud model ID in use (code defaults, UI suggestions, settings, `.env`, benches) against the public
OpenRouter catalog; re-run the relevant bench before changing a default.

The optional **LLM polish** is **off by default**, toggled in the window (Configurações →
Polimento por LLM) or the tray ("Modo de ditado"), effective on the next dictation. `polish.py`
is the only module that knows providers (`polish.CATALOG`):
- `"embedded"` (offline) — HF causal LM **inside the app like Whisper** (same loader and device
  choice; adapter `polish_local.py`), no server/key; full precision = more RAM than GGUF.
- `"local"` (offline) — OpenAI-compatible server on the machine (Ollama `:11434`, llama-server
  `:8080`), no key; GGUF = lighter on CPU.
- `"openrouter"` (cloud, default) — `google/gemini-3.1-flash-lite` (chosen by `bench/`); key
  from settings → `OPENROUTER_API_KEY` env → `.env`.
- `"anthropic"` (cloud) — `claude-haiku-5-5` straight on the Anthropic API through the official
  SDK (`anthropic`: thousands of modules, so it is imported in the background and dictations
  never wait for it — raw text with "carregando modelo", like the embedded model; the preload
  also opens the connection with a free Models API call); its own key: settings →
  `ANTHROPIC_API_KEY` env → `.env`. Request shape lives in `polish.anthropic_params`
  (adaptive thinking at `effort: low`, picked by the corpus bench — with thinking disabled the
  model answered a question-shaped dictation as an assistant; no `temperature` — Haiku 5.5
  rejects non-default sampling); a refusal or a reply cut at `max_tokens` pastes the raw text.

**One contract for every provider**, enforced once in `polish._polish` (adapters in
`polish.ADAPTERS` only talk to the model): polish never raises nor blocks dictation — any
failure pastes the raw text with a reason from the single vocabulary `polish.REASONS`; every
output passes `check_output()` (empty, a lost voice command, far longer than the dictation,
or mostly made of words the dictation did not have = an assistant-style answer → raw). HTTP uses stdlib `urllib` (ships in the frozen `.exe`)
under a **total** deadline (the request runs in a thread — `polish._within_deadline`, shared
with the Anthropic adapter). The embedded model preloads in the
background (`polish.preferences_loaded`) and dictations never wait for it: raw text with reason
"carregando modelo", no polish latency recorded, no retry storm after a failed load. Each
dictation records `model_info` (ASR, device, adapter, polish mode/provider/model/outcome/
reason), aggregated only by `telemetry.summarize()` (window footer, `bench/latency_report.py`).
Keep polish optional; `embedded`/`local` keep the offline mode truly offline. See memory for
model choices (Qwen2.5-1.5B / Tucano2 / Gemma).

First run downloads ~3 GB (only `model.MODEL_FILES` — the repo also holds ~7 GB of the author's
training leftovers). `wisprflow.model` sets `HF_HUB_OFFLINE=1` before importing transformers to
avoid rate-limit (429) errors. `model.load_pretrained()` is the one HF loader (Whisper, embedded
polish LLM, fine-tuning): cache first; on failure it downloads inside `_online()` — which flips
the env var **and** `huggingface_hub.constants` (read at import) and restores both — and
retries once. `is_model_cached()` is only a startup hint. `load_progress.LoadProgress` turns
download bytes + load stages into the window's progress bar.

## Architecture

```
src/wisprflow/
├─ config.py        # MODEL_ID, SAMPLE_RATE, HOTKEY, thresholds, DATA_DIR resolution,
│                   #   get_device()/get_dtype()/get_device_name(). torch imported lazily.
├─ datadir.py       # DataDir (every file under DATA_DIR) + tolerant read_json / atomic write_json
├─ settings.py      # preferences only (settings.json): per-key schema Pref(default, check, secret)
├─ ipc.py           # canal bandeja↔janela: estado do app, runtime, presence locks, window commands
├─ model.py         # load_pretrained() (single HF loader); Whisper load_model()/transcribe()/warmup()
├─ load_progress.py # pure: LoadProgress (download bytes + load stages → progress payload), tqdm shim
├─ app.py           # WisprApp: only wires tray, hotkey, orb, session and worker + main()
├─ session.py       # DictationSession: PTT × mãos-livres, VadLoop, live preview, project() of state
├─ pipeline.py      # pure pipeline de ditado: run(raw, …) → Undo | FinalText
├─ polish.py        # provedor de polimento: catalog, single contract, HTTP adapter, pipeline port
├─ polish_local.py  # embedded adapter: HF causal LM in-process (one active model, background preload)
├─ history.py       # pure entrada do histórico: new-entry fields, view(), predicates, entrega
├─ storage.py       # HistoryStore: metadata.jsonl + audio/ under a cross-process lock (portalocker)
├─ telemetry.py     # pure: summarize() — latency by stage, mode, provedor · modelo, outcome
├─ dictionary.py    # personal dictionary: pure replace/vocabulary/suggestions + load/save
├─ commands.py      # voice commands (fixed set, pure; owns normalize_utterance) · snippets.py
├─ vad.py           # mãos-livres VAD: pure Chunker/SegmentAssembler/paste_separator + lazy SileroVad; BandMeter (voice bands)
├─ particles.py     # indicador de partículas (pure, numpy): Appearance (indicator_* defaults), Swarm physics, Raster → BGRA
├─ microphones.py   # mic chosen by NAME (PortAudio index renumbers): pure resolve/options + query (usable @16 kHz)
├─ icon.py          # mic_image()/write_ico()/write_icns() — single mic glyph (tray + .exe .ico + shortcut)
├─ autostart.py     # OS autostart (Startup .lnk, or elevated task with --admin / launchd / XDG) · launcher.py: shortcut (.lnk; never elevated by default)
├─ ui/              # janela process: window.py (pywebview), api.py (JS bridge), web/index.html
├─ platform/        # OS integration (detected via sys.platform; never imports stdlib `platform`)
│  ├─ hotkey.py     # HotkeyListener (pynput) — push-to-talk
│  ├─ clipboard.py  # paste_text()/copy_text()/send_undo() — clipboard + Ctrl/Cmd+V via pynput
│  ├─ terminal.py   # open_terminal() — new terminal window per OS
│  ├─ widget.py     # OrbWidget — the indicador: orb clássico or particles (drag; click = mãos-livres). Windows: layered window (per-pixel alpha, thread DPI), WS_EX_NOACTIVATE; elsewhere orb only
│  ├─ indicator.py  # RecordingIndicator — Tk "● ouvindo" overlay (fallback when orb_enabled=False)
│  └─ logfile.py    # setup_logging() — redirect stdout/stderr when frozen
└─ training/
   ├─ data_collector.py   # DataCollector.save(audio, fields) → HistoryStore (fields built by history)
   ├─ error_analyzer.py   # analyze_errors() — per-word error rates (training label vs transcription)
   ├─ adaptive_generator.py # generate_sentences() via OpenRouter; sentence queue helpers
   ├─ read_aloud.py       # leitura guiada session (records labeled audio, computes WER)
   ├─ selection.py        # training_text() — ASR target = history.training_label
   ├─ polish_dataset.py   # export cru→limpo pairs (ground_truth/polished) → instruct JSONL for polish LoRA
   └─ finetune.py         # LoRA/PEFT fine-tuning → DATA_DIR/adapter/ (auto-loaded next start)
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

### Pipeline de ditado

`pipeline.run()` (pure, never raises) decides what a transcrição crua becomes;
`app._process_audio` transcribes, reads `dictionary.json`/`snippets.json` **fresh per
dictation** (window edits apply live), passes `polish.polish_dictation` as the polish port and
performs the effects. First match wins:
1. **Comando de voz** as the whole utterance ("apaga isso", "desfazer"…) → `Undo`: Ctrl+Z /
   Cmd+Z via `platform.clipboard.send_undo`, **without pasting or saving**.
2. Whole-utterance text command ("Parágrafo." alone → `\n\n`) → pasted verbatim.
3. **Snippet** (whole utterance equals a trigger, via `commands.normalize_utterance`) → the
   template **verbatim, skipping polish and dictionary** (authored text, not Whisper output).
4. **Ditado normal** → polish (dictionary `vocabulary_terms()` in the prompt) →
   `dictionary.apply_replacements()` (single regex, whole-word, case-insensitive,
   longest-first; always on, offline) → `commands.apply_inline()` ("novo parágrafo"/"nova
   linha" → `\n\n`/`\n`, **last step before paste**).

A failing step keeps the previous text (a port exception → raw, reason `erro: <tipo>`).
`polished` is set only when the LLM changed the text — the dictionary replace is deterministic
and reapplied each run, so it stays out of `polished` (clean distillation signal). Inline
commands, and "apaga isso" amid other words (content), survive polish verbatim (few-shot +
`check_output`). `dictionary.suggest_from_corrections()` turns recurring
`history.correction_pair`s into one-click dictionary suggestions.

### Sessão de ditado and threads

`session.DictationSession` owns everything between the microphone and the worker queue;
PTT and mãos-livres exclude each other (one mic owner). Each PTT recording or mãos-livres
session is a `Capture`, carried by every `WorkItem`. `session.project()` is the single mapping
from session state to estado do app, orb and tray title.

| Thread | Role |
|---|---|
| Main | `pystray` message loop (blocks) |
| pynput Listener | `session.ptt_press`/`ptt_release` (never raise: an exception kills the listener) |
| sounddevice | During PTT (appends frames) or mãos-livres (chunk queue, blocksize=512, accumulate=False) |
| `TranscriptionWorker` (daemon) | `session.next_work()` → transcribe → `pipeline.run` → **save (`delivery` pending) → paste → update the same entry (`sent`/`failed`)**, with per-stage `latency` (`persist` = the pre-paste save, included in `total`). A paste exception never loses the dictation nor kills the worker. Mãos-livres spacing: `Capture.payload` prefixes `vad.paste_separator` against that capture's own last successful paste; only the pasted text gets it (`paste_payload`) |
| `PartialsLoop` (daemon, per capture) | Live preview: transcribes the ≤28 s tail every ~1.5 s under `_model_lock` (skip-if-busy); display-only |
| `VadLoop` (daemon, per mãos-livres session) | 512-sample chunks → Silero → `SegmentAssembler` → segments into the same queue |
| `SettingsWatch` (daemon) | `ipc.change_token(settings.json)` ~1 s: hotkey hot-swap (not mid-recording), mic, indicator appearance, `polish.preferences_loaded`, menu marks |
| `OrbWidget` Tk (or `RecordingIndicator` when `orb_enabled=False`) | Floating indicador (orb clássico or particles; gets state, voice level + bands per audio block, and stages polishing/pasted via `session.show_stage`); click toggles mãos-livres (`toggle_handsfree()` blocks → spawned thread, never the Tk one) |

Text injection: `platform.clipboard.paste_text()` saves the clipboard, copies, sends
Ctrl+V (Cmd+V on macOS) via pynput, restores (also on failure, and only if the clipboard still
holds our text — a copy the user made meanwhile is kept); it raises on failure so the caller
records it. Tray icons are in-memory PIL images. Tray menu launches training modules in a new
terminal via `platform.terminal.open_terminal`. On Windows pystray only redraws the menu after
its own actions or `icon.update_menu()`: dynamic check marks refresh via `WisprApp._refresh_menu`
(settings watcher, mãos-livres toggle); avoid `enabled=` callables that depend on other state.

### Bandeja ↔ janela

Separate processes that talk only through files in DATA_DIR, whose meaning only `ipc` knows
(`status.json` estado do app, `runtime.json`, `app.lock`/`window.lock` presence by PID,
`window_cmd.json`). Liveness is one rule: the bandeja is alive when `app.lock` holds a live
PID; otherwise — or while `status.json` comes from another PID — the window shows "parado"
(never published). `ipc.DISPLAY` labels each state; the JS only paints. Idle reads "offline"
only while no dictation text leaves the machine (`polish.destination`; cloud polish → "online"
and the Histórico footer names where the text goes). Pollers compare
`ipc.change_token(path)` instead of re-reading.

### Settings (`settings.json`)

`settings.py` holds preferences only, each declared once in `_SCHEMA` as `Pref(default, check,
secret)`; defaults owned elsewhere are referenced (`vad.DEFAULT_*`; polish choices `""` =
catalog default). An invalid stored value reads as the default. `save_settings()` validates the
whole partial first (`InvalidPreference` names the key; nothing written), then read-merge-writes
under a cross-process lock (`settings.lock`, tray × window) storing **only non-defaults** (a new
default reaches users who never chose otherwise); a locked/unreadable file fails the save rather
than wiping choices. Secrets (`openrouter_api_key`, `anthropic_api_key`) never reach the
window; only `Api.set_polish` changes a key. Hotkey/mic/indicator appearance apply live,
polish next dictation, device and `orb_enabled` on restart.

## Data paths

`config` resolves `DATA_DIR` non-destructively: `$WISPRFLOW_DATA_DIR` → `<repo>/dataset`
(source install, derived from the package location via `__file__`, cwd-independent, validated
by `pyproject.toml` at the root) → `./dataset` in cwd (frozen build or explicit per-run choice)
→ OS user-data dir (`platformdirs`). The repo-source step comes before `./dataset` so the tray
and window (separate processes, possibly launched with another cwd, e.g. System32 from an elevated shortcut)
agree on one directory. `datadir.DataDir()` is the one place that knows where each file lives
under it; stores build it **at use time, never at import**, so swapping `config.DATA_DIR`
redirects them all (the `data_dir` fixture in `tests/conftest.py`). JSON goes through
`datadir.read_json` (missing/locked/corrupt → empty) and `write_json` (atomic). If
`adapter/adapter_config.json` exists at startup, a PEFT adapter is loaded on top of Whisper.

**History storage:** all `metadata.jsonl` I/O goes through `storage.HistoryStore` (tray,
window, training readers, bench). One exclusive lock (`DATA_DIR/metadata.lock`; portalocker has
no shared lock on Windows without pywin32) for reads and writes; each operation re-reads inside
the lock. Rewrites: unique temp + fsync + `os.replace` with retry (OneDrive/antivirus hold files
open); untouched lines stay byte-identical (the real file is CRLF). Unreadable lines are
skipped, reported (`Snapshot.invalid`) and kept verbatim. WAV + line are written under the same
lock (`delete_all` never races a save). New IDs are `<ms>-<8 hex>` (legacy numeric IDs remain
valid; IDs are always compared as strings). `training_entries()` excludes the eval corpus
(`DATA_DIR/eval/corpus_v*.jsonl`, docs/AVALIACAO.md).
**Entrada do histórico:** pure `history.py` owns every rule decided by looking at one entry
(new-entry fields, versions, correction base, predicates, entrega transitions); tray, window,
training and bench ask it instead of reading fields — the window's JS only paints.
**Delivery (A2):** new dictations store `final_text` (what was pasted; never a training label)
and `delivery` = `{state, attempts, at, error?}`. The tray saves `pending` with a 1 s lock
deadline (`PENDING_SAVE_TIMEOUT_S`; on failure it pastes anyway and saves after), and at startup
`mark_interrupted()` turns leftover `pending` into `unknown`. Only failed/unknown entries get
"Tentar colar novamente" (`Api.retry_paste`, explicit click only); the tray has "Copiar último
ditado" (in-memory last result, works even if the save failed).
**History display (A3):** versions run Original → Polido → Final → Correção, equal neighbors
merged, shown = the furthest present (presence checks, no `strip`: a `"\n\n"` final is
content). Editing always starts from the previous correction or the original transcription,
never the polished text — `ground_truth` is the ASR training label and the source of
dictionary suggestions. Leitura guiada is hidden from the Histórico and not editable.

## Packaging

`packaging/WisprflowLocal.spec` + `scripts/build.py` build a standalone executable via
PyInstaller (`pip install -e .[build]; python scripts/build.py`). onedir; model NOT bundled
(downloaded on first use). `console=False` → logs go to a file via `platform.logfile`.

The packaged app is **dictation-only**: `app._build_icon` gates the training menu items behind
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

## Agent skills

### Issue tracker

GitHub Issues on `MatheusGSD/ditado-ptbr`, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` + `docs/adr/` at the repo root (created lazily by `/domain-modeling`). See `docs/agents/domain.md`.
