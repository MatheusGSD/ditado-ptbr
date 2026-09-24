# Arquitetura

## Visão geral

O Wisprflow PT-BR é um app de bandeja que faz ditado por voz: push-to-talk (ou mãos-livres)
→ grava → transcreve (Whisper) → polimento opcional por LLM → dicionário e comandos → salva
→ cola o texto no app em foco. Uma janela separada (pywebview) mostra o Histórico e as
Configurações. Um pipeline opcional de treino adaptativo afina o modelo com as palavras que o
usuário mais erra.

## Mapa de módulos

| Módulo | Responsabilidade |
|---|---|
| `wisprflow.config` | Constantes (`MODEL_ID`, `SAMPLE_RATE`, `HOTKEY`, limiares), resolução de paths de dados e **seleção de dispositivo** (`get_device`/`get_dtype`/`get_device_name`). `torch` é importado lazy. |
| `wisprflow.settings` | Preferências em `settings.json` (bandeja × janela), `runtime.json`, `status.json` e locks de instância única. |
| `wisprflow.model` | Carregamento do modelo (com fallback online e adapter PEFT), `transcribe()` e `warmup()`. Fonte única — usado pelo app e pelo treino. |
| `wisprflow.storage` | `HistoryStore`: `metadata.jsonl` + `audio/` sob lock entre processos. Único caminho de leitura e escrita do histórico. |
| `wisprflow.app` | `WisprApp`: bandeja (pystray), atalho global, orb, mãos-livres e o worker do ditado. `main()`. |
| `wisprflow.polish` / `polish_local` | Polimento por LLM: HTTP (OpenRouter ou servidor local) e embarcado (modelo HF no processo). Prompt, guardas de saída e motivo de fallback. |
| `wisprflow.commands` / `snippets` / `dictionary` | Comandos de voz, gatilhos de texto pronto e dicionário pessoal (lógica pura + arquivos em `DATA_DIR`). |
| `wisprflow.partials` / `vad` | Prévia ao vivo e segmentação do mãos-livres (Silero VAD). |
| `wisprflow.telemetry` | Classifica cada ditado por modo, provedor · modelo e desfecho do polimento (puro). |
| `wisprflow.ui` | Janela (pywebview) e a ponte JS↔Python (`ui/api.py`), num processo separado da bandeja. |
| `wisprflow.autostart` / `launcher` / `icon` / `load_progress` | Autostart, atalho clicável, glifo do microfone e progresso do download/carregamento. |
| `wisprflow.platform` | Camada de integração com o SO (ver abaixo). |
| `wisprflow.training` | `data_collector`, `error_analyzer`, `adaptive_generator`, `read_aloud`, `selection`, `polish_dataset`, `finetune`. |

## Seleção de dispositivo

`config.get_device()` escolhe, nesta ordem: **CUDA** (NVIDIA) → **XPU** (Intel Arc/oneAPI)
→ **MPS** (Apple Metal) → **CPU**. Pode ser forçado a CPU com `WISPRFLOW_FORCE_CPU=1` ou pela
escolha salva em Configurações (vale ao reiniciar o app). `get_dtype()` usa `float16` em GPUs
discretas (cuda/xpu) e `float32` em mps/cpu (fp16 no MPS ainda é instável para várias ops do
Whisper).

## Camada de plataforma (`wisprflow.platform`)

Isola tudo que é específico de SO atrás de uma API única. A detecção é por `sys.platform`.

| Submódulo | API | Windows | macOS | Linux |
|---|---|---|---|---|
| `hotkey` | `HotkeyListener` | pynput | pynput (Acessibilidade) | pynput (X11) |
| `clipboard` | `paste_text`, `copy_text`, `send_undo` | Ctrl+V / Ctrl+Z | Cmd+V / Cmd+Z | Ctrl+V (xclip/xsel) |
| `terminal` | `open_terminal` | `cmd /k` | AppleScript/Terminal | emulador detectado |
| `logfile` | `setup_logging` | %LOCALAPPDATA% | ~/Library/Logs | XDG state |
| `widget` | `OrbWidget` | Tk, `WS_EX_NOACTIVATE` (não rouba o foco) | Tk | Tk (X11) |
| `indicator` | `RecordingIndicator` | overlay Tk "● ouvindo" (quando o orb está desligado) | Tk (instável fora da main thread) | Tk (X11) |

O orb e o overlay rodam o Tk numa thread dedicada; os outros threads só setam atributos e a
thread do Tk concilia o estado num poll. É best-effort: sem Tk/display vira no-op e o ditado
segue (a bandeja ainda sinaliza a gravação).

`paste_text` guarda o clipboard, copia, envia o atalho de colar e restaura o anterior —
também quando falha, e só se o clipboard ainda contiver o texto colado (uma cópia feita pelo
usuário no meio fica). A exceção sobe para quem chamou registrar a falha.

As libs pesadas (`pynput`) são importadas lazy, para que importar os módulos não exija um
servidor gráfico (importante em CI headless e ao rodar `python -m`).

## Modelo de threads (app)

| Thread | Papel |
|---|---|
| Main | Loop de mensagens da bandeja (`pystray.Icon.run()`) — bloqueia |
| Listener do pynput | Dispara `_start_recording` / `_stop_recording` (no-op durante o mãos-livres) |
| Stream do sounddevice | Roda durante a gravação ou a sessão mãos-livres |
| `TranscriptionWorker` (daemon) | Drena a fila → transcreve → polimento → dicionário → comandos → **salva → cola → registra a entrega** |
| `PartialsLoop` (daemon) | Prévia ao vivo: transcreve a cauda do áudio a cada ~1,5 s (só exibição) |
| `VadLoop` (daemon) | Mãos-livres: Silero VAD fecha cada frase e a põe na mesma fila |
| `SettingsWatch` (daemon) | Relê o `settings.json`: atalho a quente, microfone na próxima gravação, marca do menu |
| Tk (orb ou overlay) | Indicador flutuante; clique no orb liga/desliga o mãos-livres |

## Ditado, histórico e entrega

Ordem em `WisprApp._process_audio` (precedência: comando > snippet > ditado normal):

1. **Comando de ditado inteiro** ("apaga isso", "desfazer") → Ctrl+Z e fim: não cola nem salva.
2. **Comando de texto** ("Parágrafo." sozinho) ou **snippet** → texto pronto, sem polimento
   nem dicionário.
3. **Ditado normal** → polimento (se ligado) → substituição do dicionário → comandos inline
   ("novo parágrafo" → quebra).
4. **Salva** o ditado com `delivery.state = "pending"` (espera no máximo 1 s pelo lock; se não
   der, cola assim mesmo e salva depois) → **cola** → **atualiza a mesma entrada** para
   `sent` ou `failed`. Na partida seguinte, `pending` que sobrou de um processo morto vira
   `unknown`. Nada é recolado sozinho; a janela oferece "Tentar colar novamente".

O `metadata.jsonl` tem uma linha por ditado. Campos (os antigos podem faltar):

| Campo | Significado |
|---|---|
| `transcription` | Saída crua do Whisper |
| `polished` | Saída do LLM, só quando mudou o texto; não é rótulo de treino |
| `final_text` | O que foi para a colagem (depois de polimento, dicionário, snippet ou comandos) |
| `paste_payload` | Texto exato colado, quando difere do final (espaço de emenda do mãos-livres) |
| `ground_truth` | Correção feita pelo usuário no Histórico — o único rótulo humano |
| `delivery` | `{state, attempts, at, error?}`: `pending`, `sent`, `failed` ou `unknown` |
| `model_info` | ASR, dispositivo, adapter e o polimento (modo, provedor, modelo, desfecho, motivo) |
| `latency` | Segundos por estágio: `queue`, `transcribe`, `polish`, `persist`, `paste`, `total` |

`storage.HistoryStore` faz toda leitura e escrita sob um lock exclusivo entre processos
(`metadata.lock`, portalocker), relendo o arquivo dentro dele; regravações usam temporário
único + fsync + `os.replace` com novas tentativas, e linhas não tocadas saem byte a byte
iguais. Linha ilegível é pulada, informada e preservada.

A janela exibe a correção humana, senão o `final_text`, senão o polido, senão o cru; o painel
de versões mostra os disponíveis. Corrigir parte da transcrição original — nunca do texto
polido — porque o `ground_truth` treina o ASR e alimenta as sugestões do dicionário.

## Preferências

`settings.save_settings()` relê e grava o `settings.json` sob lock entre processos
(`settings.lock`) — a bandeja (modo de ditado, posição do orb) e a janela gravam o mesmo
arquivo. Só valores diferentes do padrão ficam gravados, para que um padrão novo chegue a quem
nunca escolheu outro. Atalho e microfone valem a quente; dispositivo, orb e adapter, ao
reiniciar o app; modo de ditado e polimento, no próximo ditado.

## Fluxo de dados (treino adaptativo)

```
uso livre / leitura guiada
        │  (DataCollector.save → HistoryStore → metadata.jsonl + audio/*.wav)
        ▼
error_analyzer.analyze_errors  →  palavras com maior taxa de erro
        │
        ▼
adaptive_generator.generate_sentences (OpenRouter)  →  sentences_queue.json
        │
        ▼
read_aloud.run_session  →  grava leituras rotuladas (source="read_aloud", ground_truth, wer)
        │
        ▼
finetune.run_finetune  →  adapter LoRA em adapter/  →  carregado pelo app no próximo start
```

Os leitores de treino usam `HistoryStore.training_entries()`, que exclui os casos do corpus de
avaliação (`eval/corpus_v*.jsonl`, ver [AVALIACAO.md](AVALIACAO.md)). Só `ground_truth` vira
alvo de treino (`training/selection.py`).

## Paths de dados

`config` resolve `DATA_DIR` de forma não-destrutiva: `$WISPRFLOW_DATA_DIR` → `<repo>/dataset`
(instalação a partir do código, derivado do `__file__`, independente do cwd) → `./dataset` no
cwd (build congelado ou escolha explícita) → diretório de dados do usuário do SO
(`platformdirs`). O passo do repositório vem antes do cwd para que a bandeja e a janela —
processos separados, abertos pelo atalho elevado ou pelo autostart com cwd em `System32` —
enxerguem a mesma pasta.
