# Proposta: Ditado em tempo real

> Status: **aprovada** (jul/2026) — F0 + F1 + F3 implementadas; F2 **parkeada pelo
> baseline da F0** (jul/2026, 64 ditados reais: nenhuma fala ≥30 s — máx 21,5 s — e
> transcrição P50 0,72 s; o gargalo medido é o polish na nuvem, P50 1,41 s > a própria
> transcrição). Decisões: `live_preview` default ON; parcial só no overlay/orb;
> F3 = widget **orb sempre visível** (clique alterna o mãos-livres; design do Space
> `hf-realtime-voice` — cor por estado, pulso pelo RMS), colagem **por frase** (VAD).
> **Recorte de 24/09/2026** (`bench/latency_report.py`, 152 ditados com telemetria):
> total P50 3,06 s / P95 5,87 s; transcrição P50 0,82 s; polimento P50 1,53 s. Agora há
> **5 falas ≥30 s** (3%): transcrição P50 5,31 s e total P50 7,23 s (máx 11,4 s). Pela
> duração dos `.wav` são 8, 3 delas anteriores à telemetria. A F2 segue parkeada (ver F2).
> Origem: estudo do pipeline de voz em tempo real da Hugging Face + Cerebras
> (jul/2026) e do paper de referência de Whisper em streaming.

## Fontes estudadas

1. **Blog HF × Cerebras** ([cerebras-gemma4-voice-ai](https://huggingface.co/blog/cerebras-gemma4-voice-ai)) —
   assistente de voz speech-to-speech em cascata: Silero VAD → STT (NVIDIA Parakeet) →
   LLM (Gemma 4 31B na Cerebras) → TTS (Qwen3-TTS). Roda os robôs Reachy Mini. A tese
   central do post é **latência**: sistemas de voz em produção morrem no P95 multi-segundo.
2. **Space `smolagents/hf-realtime-voice`** — frontend WebSocket do mesmo backend
   (`huggingface/speech-to-speech`): mic streamado em frames PCM16 de ~40 ms, deltas de
   transcrição e de áudio voltando incrementalmente, barge-in via VAD do servidor.
3. **Repo `huggingface/speech-to-speech`** — cada estágio numa thread própria ligada por
   filas; **transcrições parciais ao vivo** durante o STT; Silero VAD v5 com
   `min_speech_ms`/`min_silence_ms`/histerese de turno.
4. **Paper "Turning Whisper into Real-Time Transcription System"** (IJCNLP 2023, UFAL
   `whisper_streaming`) — a técnica canônica para streaming com Whisper, que **não é**
   um modelo de streaming: política **LocalAgreement-2**. Re-transcreve um buffer
   crescente a cada ~1 s; o **prefixo comum** entre duas saídas consecutivas é
   "commitado" (estável, pode ser exibido/usado); a cauda instável fica como tentativa.
   O buffer é aparado em fronteiras de sentença para não passar de ~30 s, e o texto já
   commitado entra como prompt/contexto da próxima janela. Latência típica: 1,7–3,3 s
   com large-v2 em GPU — o distil-large-v3 (nosso modelo) é ~6× mais rápido.

## Diagnóstico: o que se aplica a nós

O pipeline deles é um **produto diferente** (assistente de conversa; nós somos ditado).
TTS, loop conversacional, tools (busca/câmera), WebRTC/WebSocket e inferência na Cerebras
**não se aplicam**. Trocar Whisper por Parakeet também não: é forte em inglês/25 línguas
europeias, e o POC do Nemotron (`bench/nemotron_poc.py`) já provou que streaming-STT
alternativo perde do Whisper em qualidade + pontuação em PT-BR.

O que sobra — e é gap real nosso:

| Deles | Nosso estado | Aplicável? |
|---|---|---|
| Transcrição parcial ao vivo enquanto fala | Cego até soltar a tecla | **Sim** (maior valor visível) |
| Obsessão com latência P95, medida | Nunca medimos soltar→colar | **Sim** (fundação, barato) |
| LocalAgreement/commit incremental (paper) | Long-form >30 s decodifica tudo no fim | **Sim** (corta a latência da fala longa) |
| VAD (Silero v5) para delimitar fala | Push-to-talk apenas | **Sim** (modo mãos-livres opcional) |
| Cascata modular em threads+filas | Já temos (worker + filas) | Já coberto |

## Goal proposto

> **"Ditado com feedback ao vivo e latência medida":** o usuário vê o texto surgindo
> enquanto fala, cada ditado registra sua latência por estágio (P50/P95 visíveis), a
> fala longa cola quase instantaneamente ao soltar a tecla, e existe um modo
> mãos-livres opcional — **sem trocar de modelo, sem nuvem e sem regressão no texto
> final**.

Critérios de sucesso:

- **F0**: todo ditado grava `latency` por estágio em `metadata.jsonl`; P50/P95 visíveis.
- **F1**: primeiro texto parcial aparece ≤ 2,5 s após começar a falar; o texto colado
  continua vindo da decodificação do áudio completo (zero risco de qualidade).
- **F2**: soltar→colar para fala de 60 s cai do valor medido na F0 para ≤ ~2 s.
- **F3**: sessão mãos-livres delimita segmentos corretamente (validação manual) e é
  100% opt-in.

## Fases

### F0 — Telemetria de latência (fundação, esforço pequeno)

O post inteiro da Cerebras é sobre P95 — e nós não temos um único número. Tudo o que
vem depois (F2 em especial) precisa de baseline.

- O fim da gravação enfileira `(audio, t_release)` (monotonic) em vez de só `audio`
  (hoje `session.WorkItem`, que também leva a captura).
- `_process_audio` mede: espera na fila, `transcribe`, `polish` (por provedor!),
  dicionário, `paste_text`. Salva como campo `latency` no `metadata.jsonl`
  (via `DataCollector.save`).
- Exibição: P50/P95 agregados na tela Histórico (ou um card em Configurações).
- Bônus imediato: veredito com dados para a pergunta aberta do ROADMAP
  ("latência do polish local vs nuvem").
- Arquivos: `app.py`, `training/data_collector.py`, `ui/api.py` + `ui/web/index.html`;
  hoje a agregação é do `telemetry.summarize` (janela e `bench/latency_report.py`).
- Testes: lógica pura de agregação (P50/P95) + shape do campo salvo.

### F1 — Parciais ao vivo no indicador (o recurso visível)

Durante a gravação, transcrever o buffer acumulado a cada ~1,5 s e mostrar o parcial no
overlay "● ouvindo". **Display-only**: ao soltar a tecla, o fluxo atual (áudio completo →
`transcribe` → polish → dicionário → colar) segue intocado — parciais nunca tocam no
texto final, então não há risco de regressão.

- Nova thread `PartialsLoop` (hoje na sessão de ditado, `session.py`), ativa só durante a
  gravação: snapshot dos frames (append em list é atômico sob o GIL), janela = últimos
  ≤ 28 s (evita o caminho long-form), `transcribe()` sob um `_model_lock` compartilhado
  com o worker.
- **Skip-if-busy**: `acquire(blocking=False)` — se o modelo está ocupado (parcial
  anterior ou transcrição final de um ditado anterior), pula o tick. Degradação
  graciosa em vez de fila.
- `RecordingIndicator` ganha `set_text(str)` no mesmo padrão thread-safe atual
  (atributo string setado por qualquer thread; o poll do Tk concilia). Janela mais
  larga, mostra a cauda do parcial (~últimos 60–80 chars). Best-effort como hoje.
- Setting `live_preview` em Configurações (proposta: **ON por padrão** — é
  display-only; off para poupar bateria/GPU).
- Custo: o encoder do Whisper processa janela padded de 30 s de qualquer forma, então
  cada tick custa ≈ uma transcrição curta normal. No Arc/XPU com warmup isso é
  sub-segundo; a F0 confirma com número.
- Risco: contensão de GPU ao emendar ditados (final do anterior + parciais do novo) —
  o lock + skip-if-busy resolve; pior caso o parcial atrasa um tick.

### F2 — LocalAgreement-2: fala longa cola na hora (o paper de verdade) — ⏸️ PARKEADA

> Veredito do gate (jul/2026, baseline F0 com 64 ditados): **não entra por ora.**
> Nenhuma fala real passou de 30 s (máx 21,5 s); a faixa 10–30 s transcreve em
> P50 1,11 s. O caminho long-form que a F2 aceleraria não é exercitado na prática.
> Reabrir se o uso mudar (ditados longos frequentes no metadata.jsonl). O gargalo
> real medido é o **polish** (P50 1,41 s, maior que a transcrição) — atacado à parte.
>
> Recorte de set/2026: 5 falas ≥30 s em 152 (3%). Quando acontece, a fala longa dói
> (total P50 7,2 s contra 3,1 s no geral), mas ainda é rara, e a maior tem 49,5 s — nada de
> 60–120 s, a faixa-alvo desta fase. **Continua parkeada.** Proposta de reabertura:
> falas ≥30 s passarem de ~10% dos ditados, ou virarem queixa de uso; antes, gravar
> casos de 60–120 s no corpus de avaliação (lacuna registrada em AVALIACAO.md) para
> medir o ganho com A/B de WER.

Hoje a fala >30 s decodifica **tudo** depois de soltar a tecla (caminho long-form
sequencial). Com a política do paper, os parciais da F1 deixam de ser descartáveis:

- A cada tick, comparar com o parcial anterior; o **prefixo comum** vira texto
  commitado. Aparar o buffer de áudio na fronteira do commit (por timestamp) — o
  buffer nunca cresce além de ~30 s.
- Ao soltar a tecla: transcrever **só a cauda** não-commitada e concatenar →
  soltar→colar vira ~1 tick mesmo para 2 min de fala.
- Texto commitado entra como contexto da janela seguinte (mecanismo de prompt do
  Whisper — uso padrão em streaming; distinto do viés de vocabulário via `prompt_ids`
  que rejeitamos no dicionário).
- **Trade-off honesto**: aqui o texto final deixa de ser a decodificação do áudio
  inteiro — a qualidade na emenda pode variar (já vimos artefato de espaço na emenda
  do long-form). Por isso a F2 é **gateada pela F0**: só entra se o baseline mostrar
  que a fala longa dói de verdade, e com comparação A/B (WER contra o caminho
  long-form atual sobre áudios do dataset) antes de virar default.

### F3 — Modo mãos-livres (Silero VAD v5) + widget orb — ✅ IMPLEMENTADA

Modo **opt-in** de sessão contínua, ativado por **clique no widget orb flutuante**
(sempre visível, arrastável, posição persistida) ou pelo menu da bandeja. O Silero VAD
delimita cada fala e cada segmento entra no pipeline existente
(transcrever → polish → dicionário → colar), com a telemetria F0 medindo
"fim da fala → colar" de graça.

- Dependência: `silero-vad` (pip, ~2 MB, MIT, backend torch, modelo no wheel; POC no
  Py3.14: 0,28 ms/chunk = 115× tempo real na CPU). Módulo `wisprflow/vad.py`: lógica
  pura (`Chunker`, `SegmentAssembler`) separada do wrapper lazy (`SileroVad`).
- Parâmetros em settings: `vad_threshold` (0.5), `vad_min_silence_ms` (700),
  `vad_min_speech_ms` (250); lidos frescos a cada sessão.
- **Widget orb** (`platform/widget.py`, design do `DESIGN.md` do Space
  `hf-realtime-voice` — "a cor pertence só à voz"): cinza=parado, verde=sessão
  aguardando fala, ciano=ouvindo (pulsa pelo **RMS real** do mic), âmbar=processando,
  vermelho=erro; a prévia parcial (F1, no PTT e no mãos-livres) vira balão acima do orb. No Windows
  o toplevel recebe `WS_EX_NOACTIVATE|WS_EX_TOOLWINDOW` (clique não rouba o foco da
  janela onde o texto será colado). `orb_enabled=False` volta ao overlay "● ouvindo".
- A sessão **nunca persiste ligada** (colar sozinho fora de sessão é o pior bug);
  push-to-talk e mãos-livres são mutuamente exclusivos por guardas explícitas.
- O gesto do toggle (decisão em aberto nº 4): resolvida — **clique no orb** + item da
  bandeja (nada de duplo-toque de combo).
- Follow-up (jul/2026): ✅ smart spacing entre segmentos — achado do 1º teste real:
  colagens consecutivas da sessão grudavam ("esperava.O deploy"). O item da fila
  carrega a captura (`session.Capture`, com o fim da última colagem dela) e a colagem
  prefixa espaço via `vad.paste_separator` (puro: sem espaço no 1º segmento da sessão,
  após quebra/espaço, ou antes de "\n\n");
  o par cru/polished salvo fica sem o prefixo (flywheel limpo).
- Follow-up (jul/2026): ✅ parciais ao vivo DENTRO do mãos-livres — o mesmo
  loop de prévia do PTT (`DictationSession._preview_loop`), parametrizado pela fonte de
  frames (`Recorder.snapshot` no PTT, `SegmentAssembler.snapshot` no mãos-livres = só a
  fala em andamento);
  mesmo setting `live_preview`, mesmo skip-if-busy no `_model_lock`. O balão limpa
  quando o segmento fecha, com recheque da fonte pós-inferência para o tick
  atrasado não ressuscitar texto velho.

## O que deliberadamente NÃO entra

- **TTS / resposta falada, loop de conversa, tools** — outro produto.
- **WebRTC/WebSocket** — nosso áudio é in-process; não há transporte.
- **Parakeet/Cerebras/nuvem para STT** — PT-BR local é o trunfo; POC Nemotron já
  fechou essa porta com dados.
- **Trocar a arquitetura de threads** — a cascata deles (threads+filas) nós já temos.

## Ordem e relação com o roadmap

F0 → F1 → (F2 condicionada à F0) → F3. A F0+F1 formam o primeiro entregável (a F0 sai
em horas, a F1 é o grosso). Isso passa na frente de "snippets/comandos de voz" (candidato
anterior do ROADMAP) por dois motivos: a F0 responde de graça a pergunta de latência do
polish que já estava aberta, e a F1 é o gap mais visível contra a Wispr Flow real (que
mostra streaming ao vivo).

## Decisões (resolvidas em jul/2026)

1. `live_preview`: **ligado por padrão** (é só exibição; dá para desligar em Configurações).
2. Parcial: **só no indicador** (orb ou overlay), não na janela.
3. F2: **condicionada aos números da F0** — segue parkeada (ver F2).
4. Ativação do mãos-livres: **clique no orb** + item da bandeja (nada de duplo-toque).
