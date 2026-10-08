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
wisprflow-export-polish # export cru→limpo pairs from metadata.jsonl → JSONL for a polish LoRA
wisprflow-train        # fine-tune LoRA adapter
wisprflow-autostart    # install OS autostart (--remove to uninstall)
wisprflow-launcher     # create clickable shortcut to open the app (--remove); Windows = elevated
```

`wisprflow` needs the keyboard hook permission: **Windows** run as Administrator; **macOS**
grant Accessibility/Input Monitoring; **Linux** use X11.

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

The optional **LLM polish** is **off by default** and configured in the window
(Configurações → Polimento por LLM) or from the tray ("Modo de ditado": Rápido / Com
polimento — same `settings.json`, effective on the next dictation): `settings.polish_enabled`
+ a `polish_provider`:
- `"embedded"` (offline, in-process) — a Hugging Face causal LM loaded **inside the app like
  Whisper** (transformers + torch, reusing `config.get_device()`); `embedded_model` (default
  `Qwen/Qwen2.5-1.5B-Instruct`), **no server, no key**. Implemented in `polish_local.py`.
  Trade-off: full precision = more RAM than a GGUF server. Not blocked by Python 3.14 (uses the
  same torch the Whisper model already runs on).
- `"local"` (offline) — any OpenAI-compatible **server** on the machine (Ollama on `:11434`,
  llama-server on `:8080`) via `local_endpoint` + `local_model`, **no API key**. GGUF = lighter
  on CPU than `"embedded"`.
- `"openrouter"` (cloud, default) — `openrouter_model` (default `google/gemini-3.1-flash-lite`,
  chosen by `bench/`) + `openrouter_api_key` (same `OPENROUTER_API_KEY`, fallback to env/`.env`).

The HTTP providers (`local`/`openrouter`) call the REST API via stdlib `urllib` from `polish.py`
(no `openai`/`requests` in core, so it ships in the frozen `.exe`); `embedded` runs
`model.generate()` in-process. All run between `transcribe()` and paste and **fall back to the
raw text on any failure** — never blocking dictation. Every provider's output also passes
`polish.check_output()` (deterministic, model-independent): empty output, a lost voice command
(`commands.lost_command`) or an output far longer than the dictation (an assistant-style
answer) → raw text. `polish_with_reason()` (both modules) returns `(text, reason)`; the HTTP
timeout is a **total** deadline (the request runs in a thread; socket timeouts alone are
per-operation); the embedded model loads in the background (`polish_local.preload`, at
startup/when enabled) and dictations never wait for it — raw text with reason "carregando
modelo" meanwhile, no retry storm after a failed download. Each dictation records
`model_info` (ASR, device, adapter, and `polish` = mode/provider/model/outcome/reason);
`wisprflow.telemetry` groups them by mode and provider · model for the window and
`bench/latency_report.py`. `embedded`/`local` keep the 100%-offline
mode truly offline; keep polish optional regardless. See memory for model choices
(Qwen2.5-1.5B / Tucano2 / Gemma).

First run downloads ~3 GB (only `model.MODEL_FILES` — the repo also holds ~7 GB of the author's
training leftovers), cached by Hugging Face. `wisprflow.model` sets `HF_HUB_OFFLINE=1` before
importing transformers to avoid rate-limit (429) errors; `is_model_cached()` decides between
`download_model()` (temporarily online — the hub reads the flag at import, so `_online()` also
flips `huggingface_hub.constants`) and loading from cache. `load_progress.LoadProgress` turns
download bytes + load stages into a `status.json` payload that the window renders as a progress bar.

## Architecture

```
src/wisprflow/
├─ config.py        # MODEL_ID, SAMPLE_RATE, HOTKEY, thresholds, data paths,
│                   #   get_device()/get_dtype()/get_device_name(). torch imported lazily.
├─ model.py         # load_model(), transcribe(), warmup() — single shared source
├─ storage.py       # HistoryStore: metadata.jsonl + audio/ under a cross-process lock (portalocker)
├─ telemetry.py     # pure: dictation mode / polish provider·model / outcome (legacy entries too)
├─ load_progress.py # pure: LoadProgress (download bytes + load stages → status payload), tqdm shim
├─ app.py           # WisprApp (tray + hotkey + transcription worker) + main()
├─ icon.py          # mic_image()/write_ico()/write_icns() — single mic glyph (tray + .exe .ico + shortcut)
├─ polish.py        # LLM cleanup via OpenAI-compat HTTP (OpenRouter OR local server, stdlib urllib)
├─ polish_local.py  # "embedded" provider: HF causal LM in-process via transformers (like Whisper)
├─ dictionary.py    # personal dictionary: pure apply_replacements()/vocabulary_terms() + load/save (dictionary.json)
├─ commands.py      # voice commands (fixed set, pure): "novo parágrafo"/"nova linha" inline → \n; "apaga isso"/"desfazer" full-utterance → undo
├─ snippets.py      # snippets: spoken trigger (full utterance) → template text pasted verbatim (snippets.json)
├─ partials.py      # live preview (F1): pure build_window()/tail() for partial transcripts while recording
├─ vad.py           # hands-free VAD (F3): pure Chunker/SegmentAssembler + lazy SileroVad wrapper (silero-vad, CPU)
├─ autostart.py     # OS autostart (schtasks / launchd / XDG)
├─ launcher.py      # clickable shortcut to open the app per OS (Windows .lnk run-as-admin)
├─ platform/        # OS integration (detected via sys.platform; never imports stdlib `platform`)
│  ├─ hotkey.py     # HotkeyListener (pynput) — push-to-talk
│  ├─ clipboard.py  # paste_text() — clipboard + Ctrl/Cmd+V via pynput
│  ├─ terminal.py   # open_terminal() — new terminal window per OS
│  ├─ widget.py     # OrbWidget — floating always-visible orb (state colors, RMS pulse, drag; click = hands-free). Win32 WS_EX_NOACTIVATE so clicks don't steal focus
│  ├─ indicator.py  # RecordingIndicator — Tk "● ouvindo" overlay (fallback when orb_enabled=False)
│  └─ logfile.py    # setup_logging() — redirect stdout/stderr when frozen
└─ training/
   ├─ data_collector.py   # DataCollector → dataset/metadata.jsonl + dataset/audio/*.wav
   ├─ error_analyzer.py   # analyze_errors() — per-word error rates from read_aloud entries
   ├─ adaptive_generator.py # generate_sentences() via OpenRouter; sentence queue helpers
   ├─ read_aloud.py       # guided reading session (records labeled audio, computes WER)
   ├─ selection.py        # training_text() — pure helper: pick human-verified target text
   ├─ polish_dataset.py   # export cru→limpo pairs (ground_truth/polished) → instruct JSONL for polish LoRA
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

### Personal dictionary

`wisprflow.dictionary` (PT-BR feature, "jeito Wispr") stores user terms in `dictionary.json`
(DATA_DIR) as a list of two entry types: `{"from":"git rab","to":"git rebase"}` (mapping) and
`{"from":"","to":"Helena Prado"}` (vocab-only). Two effects, wired in `app._process_audio`,
which reads the dict **fresh per transcription** (window edits apply live): (1) `vocabulary_terms()`
→ injected into the polish prompt via `polish.build_messages(text, terms)` (shared by HTTP and
embedded providers), only when polish is on; (2) `apply_replacements()` (pure, single regex,
whole-word, case-insensitive, longest-first, `to` verbatim) runs as the **last step before paste**,
always-on and 100% offline. The deterministic replace is reapplied each run, so it is NOT saved as
`polished` (keeps the distillation signal clean). UI tab + bridge: `ui/api.py`
get/save_dictionary (sanitizes server-side) ↔ the Dicionário screen in `ui/web/index.html`.
**Phase 2 (auto-suggest):** `suggest_from_corrections()` (pure — difflib over
`transcription`→`ground_truth` history pairs) surfaces recurring corrections as one-click
dictionary entries; bridge `get_dictionary_suggestions`/`accept_suggestion`/`dismiss_suggestion`
(dismissed pairs tracked in `dictionary_dismissed.json`), shown as a "Sugestões" section on the
Dicionário screen.

### Voice commands & snippets

`wisprflow.commands` (fixed set, pure, zero project deps — owner of `normalize_utterance`):
inline "novo parágrafo"/"nova linha" become `\n\n`/`\n` via `apply_inline()` (**last step
before paste**, after polish+dictionary; polish few-shot examples keep the phrase, and
"apaga isso" said along with other words, which is content, verbatim);
full-utterance "apaga isso"/"apagar isso"/"desfazer" → `match_full_command()` → 
`platform.clipboard.send_undo()` (Ctrl+Z / Cmd+Z), short-circuiting `_process_audio`
**without pasting or saving** (action, not content). `wisprflow.snippets` (user data,
dictionary.py clone): `snippets.json` list of `{trigger, text}`; fires when the **whole
utterance** equals the trigger (via `normalize_utterance`) → pastes the template
**verbatim, skipping polish and dictionary** (the text is authored, not Whisper output);
the raw pair is still saved for the flywheel. Precedence: command > snippet > normal
dictation. Both read fresh per dictation (window edits apply live); UI = Snippets screen
(editable list + static voice-command card), bridge `get_snippets`/`save_snippets`.

| Thread | Role |
|---|---|
| Main | `pystray` message loop (blocks) |
| pynput Listener | Fires `_start_recording` / `_stop_recording` (no-op during hands-free) |
| sounddevice | Runs during PTT recording or hands-free session; PTT appends frames, hands-free feeds a chunk queue (blocksize=512, accumulate=False) |
| `TranscriptionWorker` (daemon) | Drains `queue.Queue` of `(audio, t_release, handsfree)` → transcribe → polish → dictionary → **save (`delivery` pending) → paste → update the same entry (`sent`/`failed`)** (with per-stage `latency` telemetry; `persist` = the pre-paste save, included in `total`). A paste exception never loses the dictation nor kills the worker; nothing is re-pasted without a user click. Hands-free items get smart spacing on paste (`vad.paste_separator`): consecutive segments would otherwise glue ("esperava.O deploy"); only the pasted text gets the prefix (`paste_payload`), the saved raw/polished pair stays clean |
| `PartialsLoop` (daemon, per PTT recording or hands-free session) | Live preview: transcribes the ≤28 s buffer tail every ~1.5 s under `_model_lock` (skip-if-busy); display-only. Frame source is a callable: `Recorder.snapshot` (PTT) or `SegmentAssembler.snapshot` (hands-free = in-progress speech only) |
| `VadLoop` (daemon, per hands-free session) | 512-sample chunks → Silero prob → `SegmentAssembler` → speech segments into the same work queue |
| `OrbWidget` Tk (or `RecordingIndicator` when `orb_enabled=False`) | Floating indicator; orb click toggles hands-free (Tk-thread callbacks only spawn/flag) |

Text injection: `platform.clipboard.paste_text()` saves the clipboard, copies, sends
Ctrl+V (Cmd+V on macOS) via pynput, restores (also on failure, and only if the clipboard still
holds our text — a copy the user made meanwhile is kept); it raises on failure so the caller
records it. Tray icons are in-memory PIL images. Tray menu launches training modules in a new
terminal via `platform.terminal.open_terminal`. On Windows pystray only redraws the menu after
its own actions or `icon.update_menu()`: dynamic check marks refresh via `WisprApp._refresh_menu`
(settings watcher, hands-free toggle); avoid `enabled=` callables that depend on other state.

**Settings (`settings.json`):** `save_settings()` is a read-merge-write under a cross-process
lock (`settings.lock`, tray × window), unique temp + retry, and stores **only values that differ
from `DEFAULTS`** (a new default reaches users who never chose otherwise; old files lose their
frozen defaults on the next save). A locked/unreadable file makes the save fail rather than
wipe other choices.

## Data paths

`config` resolves `DATA_DIR` non-destructively: `$WISPRFLOW_DATA_DIR` → `<repo>/dataset`
(source install, derived from the package location via `__file__`, cwd-independent, validated
by `pyproject.toml` at the root) → `./dataset` in cwd (frozen build or explicit per-run choice)
→ OS user-data dir (`platformdirs`). The repo-source step comes before `./dataset` so the tray
and window (separate processes, launched from the elevated shortcut/autostart with cwd=System32)
agree on one directory. Audio + metadata + LoRA adapter + sentence queue + personal dictionary (`dictionary.json`) + snippets (`snippets.json`) all live under it. If
`dataset/adapter/adapter_config.json` exists at startup, a PEFT adapter is loaded on top of the
base model.

**History storage:** every read/write of `metadata.jsonl` goes through `storage.HistoryStore`
(tray, window, training readers, bench) — never open the file directly. One exclusive lock
(`DATA_DIR/metadata.lock`; portalocker has no shared lock on Windows without pywin32) for reads
and writes; each operation re-reads inside the lock. Rewrites: unique temp + fsync +
`os.replace` with retry (OneDrive/antivirus hold files open); untouched lines stay byte-identical
(the real file is CRLF). Unreadable lines are skipped, reported (`Snapshot.invalid`) and kept
verbatim. WAV + line are written under the same lock (`delete_all` never races a save). New IDs
are `<ms>-<8 hex>` (legacy numeric IDs remain valid; IDs are always compared as strings).
`training_entries()` excludes the eval corpus (`DATA_DIR/eval/corpus_v*.jsonl`, docs/AVALIACAO.md).
**Delivery (A2):** new dictations store `final_text` (what was pasted, after polish/dictionary/
snippet/commands; never a training label) and `delivery` = `{state, attempts, at, error?}` with
`storage.DELIVERY_*` states. The tray saves `pending` with a 1 s lock deadline
(`PENDING_SAVE_TIMEOUT_S`; on failure it pastes anyway and saves after), and at startup
`mark_interrupted()` turns leftover `pending` into `unknown`. The window shows failed/unknown
entries with "Tentar colar novamente" (`Api.retry_paste`, explicit click only); the tray has
"Copiar último ditado" (in-memory last result, works even if the save failed).
**History display (A3):** `ui/api.py` shows ground_truth > final_text > polished > transcription
(presence checks, no `strip`: a `"\n\n"` final is content) plus a "versões" panel (Original/
Polido/Final/Correção, equal neighbors merged). Editing always starts from the original
transcription (or the previous correction), never the polished text — `ground_truth` is the
ASR training label and the source of dictionary suggestions.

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

GitHub Issues on `MatheusGSD/wisprflow-ptbr`, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` + `docs/adr/` at the repo root (created lazily by `/domain-modeling`). See `docs/agents/domain.md`.
