# Arquitetura

## Visão geral

O Wisprflow PT-BR é um app de bandeja que faz ditado por voz: push-to-talk → grava →
transcreve (Whisper) → cola o texto no app em foco. Um pipeline opcional de treino
adaptativo afina o modelo com as palavras que o usuário mais erra.

## Mapa de módulos

| Módulo | Responsabilidade |
|---|---|
| `wisprflow.config` | Constantes (`MODEL_ID`, `SAMPLE_RATE`, `HOTKEY`, limiares), resolução de paths de dados e **seleção de dispositivo** (`get_device`/`get_dtype`/`get_device_name`). `torch` é importado lazy. |
| `wisprflow.model` | Carregamento do modelo (com fallback online e adapter PEFT), `transcribe()` e `warmup()`. Fonte única — usado pelo app e pelo treino. |
| `wisprflow.app` | `WisprApp`: bandeja (pystray), atalho global e worker de transcrição. `main()`. |
| `wisprflow.autostart` | Instala/remove o autostart por SO. |
| `wisprflow.platform` | Camada de integração com o SO (ver abaixo). |
| `wisprflow.training` | `data_collector`, `error_analyzer`, `adaptive_generator`, `read_aloud`, `finetune`. |

## Seleção de dispositivo

`config.get_device()` escolhe, nesta ordem: **CUDA** (NVIDIA) → **XPU** (Intel Arc/oneAPI)
→ **MPS** (Apple Metal) → **CPU**. Pode ser forçado a CPU com `WISPRFLOW_FORCE_CPU=1`.
`get_dtype()` usa `float16` em GPUs discretas (cuda/xpu) e `float32` em mps/cpu (fp16 no
MPS ainda é instável para várias ops do Whisper).

## Camada de plataforma (`wisprflow.platform`)

Isola tudo que é específico de SO atrás de uma API única. A detecção é por `sys.platform`.

| Submódulo | API | Windows | macOS | Linux |
|---|---|---|---|---|
| `hotkey` | `HotkeyListener` | pynput | pynput (Acessibilidade) | pynput (X11) |
| `clipboard` | `paste_text` | Ctrl+V | Cmd+V | Ctrl+V (xclip/xsel) |
| `terminal` | `open_terminal` | `cmd /k` | AppleScript/Terminal | emulador detectado |
| `logfile` | `setup_logging` | %LOCALAPPDATA% | ~/Library/Logs | XDG state |
| `indicator` | `RecordingIndicator` | Tk overlay | Tk (instável fora da main thread) | Tk (X11) |

O `RecordingIndicator` (overlay "● ouvindo") roda o Tk numa thread dedicada; `show`/`hide`/
`stop` só setam flags e a thread do Tk concilia o estado/anima num poll — assim só ela toca
em widgets. É best-effort: sem Tk/display vira no-op e o ditado segue (a bandeja ainda
sinaliza a gravação).

As libs pesadas (`pynput`) são importadas lazy, para que importar os módulos não exija um
servidor gráfico (importante em CI headless e ao rodar `python -m`).

## Modelo de threads (app)

| Thread | Papel |
|---|---|
| Main | Loop de mensagens da bandeja (`pystray.Icon.run()`) — bloqueia |
| Listener do pynput | Dispara `_start_recording` / `_stop_recording` |
| Stream do sounddevice | Roda só durante a gravação; acumula frames via callback |
| `TranscriptionWorker` (daemon) | Drena a `queue.Queue` → `transcribe` → `paste_text` → salva no dataset |

Ao soltar a tecla, o áudio acumulado vai para a fila; o worker transcreve fora da thread de
UI e cola o resultado. Cada transcrição bem-sucedida é gravada por `DataCollector`.

## Fluxo de dados (treino adaptativo)

```
uso livre / leitura guiada
        │  (DataCollector.save → dataset/metadata.jsonl + dataset/audio/*.wav)
        ▼
error_analyzer.analyze_errors  →  palavras com maior taxa de erro
        │
        ▼
adaptive_generator.generate_sentences (OpenRouter)  →  dataset/sentences_queue.json
        │
        ▼
read_aloud.run_session  →  grava leituras rotuladas (source="read_aloud", ground_truth, wer)
        │
        ▼
finetune.run_finetune  →  adapter LoRA em dataset/adapter/  →  carregado pelo app no próximo start
```

## Paths de dados

`config` resolve `DATA_DIR` de forma não-destrutiva: `$WISPRFLOW_DATA_DIR` → `./dataset`
(se existir no cwd) → diretório de dados do usuário do SO (`platformdirs`). Isso preserva um
`dataset/` pessoal já existente ao rodar a partir do repositório.
