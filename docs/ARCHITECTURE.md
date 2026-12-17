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
| `wisprflow.config` | Constantes (`MODEL_ID`, `SAMPLE_RATE`, `HOTKEY`, limiares), resolução do `DATA_DIR` e **seleção de dispositivo** (`get_device`/`get_dtype`/`get_device_name`). `torch` é importado lazy. |
| `wisprflow.datadir` | `DataDir`: onde fica cada arquivo sob o `DATA_DIR` (resolvido na hora do uso), leitura JSON tolerante e gravação atômica. |
| `wisprflow.settings` | Preferências em `settings.json` (bandeja × janela), cada uma declarada uma vez num esquema (padrão, checagem, segredo). |
| `wisprflow.ipc` | Canal bandeja↔janela: estado do app (`status.json`), retrato do runtime (`runtime.json`), presença (`app.lock`/`window.lock`), comandos para a janela e carimbo de mudança. |
| `wisprflow.model` | Carregador único de modelos HF (`load_pretrained`: cache primeiro, download só se faltar, adapter PEFT) — Whisper, LLM embarcado e treino —, `transcribe()` e `warmup()`. |
| `wisprflow.storage` | `HistoryStore`: `metadata.jsonl` + `audio/` sob lock entre processos. Único caminho de leitura e escrita do histórico. |
| `wisprflow.history` | Entrada do histórico (puro): campos de uma entrada nova, versões e a exibida, base da correção, predicados e transições da entrega. |
| `wisprflow.app` | `WisprApp`: só liga as peças — bandeja (pystray), atalho global, orb, sessão de ditado e o worker. `main()`. |
| `wisprflow.session` | Sessão de ditado: push-to-talk × mãos-livres, VAD, prévia ao vivo e a projeção do estado (estado do app, orb, título da bandeja). |
| `wisprflow.pipeline` | Pipeline de ditado (puro): transcrição crua → desfazer ou texto final. |
| `wisprflow.polish` / `polish_local` | Provedor de polimento: catálogo, contrato único (prompt, guardas de saída, motivos de fallback) e adaptadores — HTTP (OpenRouter ou servidor local) e API da Anthropic (SDK oficial, import adiado) em `polish`, embarcado (modelo HF no processo) em `polish_local`. |
| `wisprflow.commands` / `snippets` / `dictionary` | Comandos de voz, gatilhos de texto pronto e dicionário pessoal (lógica pura + arquivos em `DATA_DIR`). |
| `wisprflow.vad` | Segmentação do mãos-livres (Silero VAD), espaçamento entre segmentos colados, nível e faixas da voz (`BandMeter`) para o indicador. |
| `wisprflow.particles` | Indicador de partículas (puro, numpy): aparência (estilo, cor, ajustes — padrões das preferências `indicator_*`), física das variantes Gravidade/Órbitas/Membrana e rasterização num quadro BGRA pré-multiplicado. |
| `wisprflow.microphones` | Microfone escolhido pelo nome (o índice do PortAudio muda entre execuções): o índice de cada captura, só entre os dispositivos que abrem a 16 kHz, e o seletor da janela. |
| `wisprflow.telemetry` | Agrega a latência dos ditados (puro): por estágio, por modo e do polimento por provedor · modelo, com os desfechos. Usado pela janela e pelo `bench/latency_report.py`. |
| `wisprflow.ui` | Janela (pywebview) e a ponte JS↔Python (`ui/api.py`), num processo separado da bandeja. |
| `wisprflow.autostart` / `launcher` / `icon` / `load_progress` | Autostart, atalho clicável, glifo do microfone e progresso do download/carregamento. |
| `wisprflow.platform` | Camada de integração com o SO (ver abaixo). |
| `wisprflow.training` | `data_collector`, `error_analyzer`, `adaptive_generator`, `read_aloud`, `selection`, `polish_dataset`, `finetune`. |

## Seleção de dispositivo

`config.get_device()` escolhe, nesta ordem: **CUDA** (NVIDIA) → **XPU** (Intel Arc/oneAPI)
→ **MPS** (Apple Metal) → **CPU**. Pode ser forçado a CPU com `WISPRFLOW_FORCE_CPU=1` ou pela
escolha salva em Configurações (vale ao reiniciar o app; a mesma escolha vale para o modelo
embarcado do polimento). `get_dtype()` usa `float16` em GPUs discretas (cuda/xpu) e `float32`
em mps/cpu (fp16 no MPS ainda é instável para várias ops do Whisper).

## Camada de plataforma (`wisprflow.platform`)

Isola tudo que é específico de SO atrás de uma API única. A detecção é por `sys.platform`.

| Submódulo | API | Windows | macOS | Linux |
|---|---|---|---|---|
| `hotkey` | `HotkeyListener` | pynput | pynput (Acessibilidade) | pynput (X11) |
| `clipboard` | `paste_text`, `copy_text`, `send_undo` | Ctrl+V / Ctrl+Z | Cmd+V / Cmd+Z | Ctrl+V (xclip/xsel) |
| `terminal` | `open_terminal` | `cmd /k` | AppleScript/Terminal | emulador detectado |
| `logfile` | `setup_logging` | %LOCALAPPDATA% | ~/Library/Logs | XDG state |
| `widget` | `OrbWidget` | Tk em janela em camadas (alfa por pixel, DPI por thread), `WS_EX_NOACTIVATE`; orb clássico ou partículas | Tk, só o orb clássico | Tk (X11), só o orb clássico |
| `indicator` | `RecordingIndicator` | overlay Tk "● ouvindo" (quando o orb está desligado) | Tk (instável fora da main thread) | Tk (X11) |

O orb e o overlay rodam o Tk numa thread dedicada; os outros threads só setam atributos e a
thread do Tk concilia o estado num poll. É best-effort: sem Tk/display vira no-op e o ditado
segue (a bandeja ainda sinaliza a gravação).

O indicador recebe da sessão o estado, o nível e as faixas da voz de cada bloco de áudio e as
etapas do ditado (polindo, colado); a física e o desenho das partículas são do `particles`, e o
`widget` só exibe o quadro. Parado em repouso, nada é redesenhado. A alça em volta da âncora
tem alfa 1/255: recebe clique e arraste sem aparecer, e o resto transparente deixa o clique
passar para o app de baixo.

`paste_text` guarda o clipboard, copia, envia o atalho de colar e restaura o anterior —
também quando falha, e só se o clipboard ainda contiver o texto colado (uma cópia feita pelo
usuário no meio fica). A exceção sobe para quem chamou registrar a falha.

As libs pesadas (`pynput`) são importadas lazy, para que importar os módulos não exija um
servidor gráfico (importante em CI headless e ao rodar `python -m`).

## Modelo de threads (app)

| Thread | Papel |
|---|---|
| Main | Loop de mensagens da bandeja (`pystray.Icon.run()`) — bloqueia |
| Listener do pynput | Dispara `ptt_press` / `ptt_release` da sessão de ditado (no-op durante o mãos-livres) |
| Stream do sounddevice | Roda durante a gravação ou a sessão mãos-livres |
| `TranscriptionWorker` (daemon) | Pega o próximo ditado da sessão → transcreve → pipeline de ditado → **salva → cola → registra a entrega** |
| `PartialsLoop` (daemon, por captura) | Prévia ao vivo: transcreve a cauda do áudio a cada ~1,5 s (só exibição) |
| `VadLoop` (daemon) | Mãos-livres: Silero VAD fecha cada frase e a põe na mesma fila |
| `SettingsWatch` (daemon) | Observa o `settings.json` (carimbo de mudança): atalho a quente, microfone na próxima gravação, pré-carga do polimento embarcado, marca do menu |
| Tk (orb ou overlay) | Indicador flutuante; clique no orb liga/desliga o mãos-livres |

A prévia, o VAD e a exclusão mútua entre push-to-talk e mãos-livres são da sessão de ditado
(`session.py`); `session.project()` é a projeção única do estado da sessão no estado do app,
no orb e no título da bandeja.

## Ditado, histórico e entrega

Quem decide o texto é o pipeline de ditado (`pipeline.run`, puro); o
`WisprApp._process_audio` transcreve, lê o dicionário e os snippets a cada ditado e executa os
efeitos. A primeira regra que casa encerra (comando de voz > comando de texto > snippet > ditado
normal):

1. **Comando de ditado inteiro** ("apaga isso", "desfazer") → Ctrl+Z e fim: não cola nem salva.
2. **Comando de texto** ("Parágrafo." sozinho) ou **snippet** → texto pronto, sem polimento
   nem dicionário.
3. **Ditado normal** → polimento (se ligado) → substituição do dicionário → comandos inline
   ("novo parágrafo" → quebra).
4. **Salva** o ditado com `delivery.state = "pending"` (espera no máximo 1 s pelo lock; se não
   der, cola assim mesmo e salva depois) → **cola** → **atualiza a mesma entrada** para
   `sent` ou `failed`. Na partida seguinte, `pending` que sobrou de um processo morto vira
   `unknown`. Nada é recolado sozinho; a janela oferece "Tentar colar novamente" só nas
   entradas `failed`/`unknown`.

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

As regras de uma entrada — versões e a exibida, base da correção, predicados (leitura guiada,
recolável, rótulo de treino, par de correção) e transições da entrega — ficam em `history.py`
(puro): bandeja, janela, treino e bench perguntam a ele, e o JS da janela só pinta o que a ponte
manda. A janela exibe a correção humana, senão o `final_text`, senão o polido, senão o cru; o
painel de versões mostra os disponíveis. Corrigir parte da transcrição original — nunca do texto
polido — porque o `ground_truth` treina o ASR e alimenta as sugestões do dicionário. A leitura
guiada não aparece no Histórico.

## Bandeja e janela

São processos separados que só conversam por arquivos no `DATA_DIR`, lidos e gravados pelo
`ipc`: o estado do app (`status.json`), o dispositivo do último início (`runtime.json`), a
presença (`app.lock`/`window.lock`, com o PID) e os comandos para a janela. A bandeja está viva
quando o `app.lock` tem um PID vivo — a mesma regra vale para a instância única e para o estado
do app: sem bandeja viva, ou com um `status.json` de outro PID, a janela mostra "parado". O
rótulo e a cor de cada estado vêm prontos do Python (`ipc.DISPLAY`); o repouso só diz "offline"
enquanto o texto dos ditados não sai da máquina (`polish.destination`; com o polimento na nuvem,
"online" e o rodapé do Histórico diz para onde vai). Quem faz polling compara o
carimbo de mudança (`ipc.change_token`) em vez de reler o arquivo.

## Preferências

Cada preferência é declarada uma vez no esquema do `settings` (padrão, checagem e se é
segredo); um valor gravado inválido vale como o padrão. `settings.save_settings()` checa o pedido
inteiro antes de tocar no arquivo (valor inválido → `InvalidPreference` com a chave, nada
gravado) e relê e grava o `settings.json` sob lock entre processos (`settings.lock`) — a bandeja
(modo de ditado, posição do orb) e a janela gravam o mesmo arquivo. Só valores diferentes do
padrão ficam gravados, para que um padrão novo chegue a quem nunca escolheu outro. As chaves de
API (OpenRouter e Anthropic, segredos) nunca vão para a janela. Atalho, microfone e a aparência
do indicador (estilo, cor, pontos, reação à voz, gravidade) valem a quente; dispositivo,
liga/desliga do widget flutuante e adapter, ao reiniciar o app; modo de ditado e polimento, no
próximo ditado.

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
alvo de treino (`history.training_label`).

## Paths de dados

`config` resolve `DATA_DIR` de forma não-destrutiva: `$WISPRFLOW_DATA_DIR` → `<repo>/dataset`
(instalação a partir do código, derivado do `__file__`, independente do cwd) → `./dataset` no
cwd (build congelado ou escolha explícita) → diretório de dados do usuário do SO
(`platformdirs`). O passo do repositório vem antes do cwd para que a bandeja e a janela —
processos separados, que podem ser abertos fora do repositório (um atalho elevado roda com cwd
em `System32`) — enxerguem a mesma pasta. Onde cada arquivo fica sob ele é do `datadir.DataDir()`, montado na
hora do uso (trocar o `config.DATA_DIR` redireciona todos — é o que a fixture `data_dir` dos
testes faz).
