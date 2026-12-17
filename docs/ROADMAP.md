# Roadmap

> Plano de execução de 16/09/2026: [Próximos passos imediatos](PLANO_PROXIMOS_PASSOS.md)
> — checklist de confiabilidade, histórico, velocidade, documentação/CI e avaliação de modelos.
> Em 24/09/2026, A0–A4, M1, M4 e a rodada 1 da M2 estavam entregues (ver o plano).

## Feito

- **Confiabilidade do histórico e da entrega (plano, 24/09/2026)** — `storage.py` coordena
  bandeja e janela com lock entre processos (nenhum ditado perdido em edição simultânea); o
  ditado é salvo **antes** de colar e fica recuperável se a colagem falhar ("Tentar colar
  novamente", nunca automático); o Histórico mostra o texto final com as versões original,
  polida e final; a bandeja ganhou **Modo de ditado** (Rápido × Com polimento) e "Copiar
  último ditado"; cada ditado registra modo, modelo e motivo de fallback, e a latência sai
  separada por modo e modelo. Gerador de frases migrado do Gemini 2.0 (aposentado) com teste
  de modelos; `bench/check_models.py` vigia o catálogo do OpenRouter. Bench de polimento no
  corpus fixo: o `gemini-3.1-flash-lite` segue como padrão, e o prompt passou a preservar
  comandos de voz, com guarda determinística contra saída implausível.
- **Reorganização em pacote `src/wisprflow/`** instalável, com entry points.
- **Runtime multiplataforma** (Windows/macOS/Linux) via `wisprflow.platform` (pynput).
- **CPU + GPU** (CUDA/XPU/MPS/CPU) com fallback automático.
- **Empacotamento PyInstaller** já cabeado: `packaging/WisprflowLocal.spec` +
  `scripts/build.py` (onedir, modelo baixado no primeiro uso, `console=False` com log em
  arquivo via `platform.logfile`).
- **Testes + CI + ferramental** (ruff, pytest, GitHub Actions nos 3 SOs).
- **Indicador visual "● ouvindo"** (`src/wisprflow/platform/indicator.py`): overlay Tk
  sem bordas, topmost, semitransparente e pulsante, exibido durante a gravação. Tk roda em
  thread dedicada; `show`/`hide`/`stop` setam flags conciliadas por um poll (thread-safe).
  Ligado à sessão de ditado (`session.py`, via `IndicatorAdapter`). Best-effort: sem
  Tk/display vira no-op.
- **UI v1 "Fundação"** — janela `pywebview` (`src/wisprflow/ui/`) com as três telas ligadas ao
  backend **real**: **Shell** (sidebar + roteamento client-side + barra de status
  `offline · device`), **Configurações** (store `settings.json`/`runtime.json`; atalho aplicado a
  quente, device/modelo no próximo start) e **Histórico** (lê `metadata.jsonl` + áudio; "editar"
  grava `ground_truth` preservando a transcrição → flywheel). Foi **além** do escopo: estado ao
  vivo via `status.json` + `app.lock` (hoje em `ipc.py`), onboarding, painel de privacidade
  (apagar dados), player de áudio e instância única da janela. Ponte `js_api` com fallback a
  modo mock no navegador puro. Roda em Python 3.14 (pywebview 6.2.1 + pythonnet 3.1.0). Sem a
  ponte da UI, o app segue 100% funcional só pelo tray.
- **Push-to-talk validado de ponta a ponta** (segurar atalho → gravar → transcrever → colar),
  incluindo a correção do **AltGr**: em teclados ABNT2/PT-BR a tecla física "Alt direito" é
  reportada como `alt_gr` (não `alt_r`), então `platform/hotkey.py` agora casa **as duas** para
  `"right alt"` (e para o `"alt"` genérico). Regressão coberta em `tests/test_hotkey.py`.
- **Ícone do app (glifo de microfone)** — `src/wisprflow/icon.py` é a **fonte única**:
  `mic_image()` desenha um microfone branco sobre ladrilho arredondado (RGBA, supersampling),
  e `write_ico()`/`write_icns()` exportam multi-resolução. A bandeja deixou de usar o quadrado
  cinza (`app.py` → `mic_image(64, ...)`, azul aguardando / vermelho gravando) e o `.spec` gera
  `packaging/icon.ico` no build (best-effort) e o passa em `icon=` ao `EXE`.
- **Launcher (nível cru)** — `src/wisprflow/launcher.py` + entry point `wisprflow-launcher`
  (`--remove`). No **Windows** cria um `.lnk` na Área de Trabalho + Menu Iniciar apontando para
  `pythonw -m wisprflow` (sem console), com a flag *executar como administrador* gravada direto
  nos bytes do `.lnk` (bit `RunAsUser`); usa `GetFolderPath` (respeita a redireção do OneDrive)
  e o ícone por-usuário. macOS (`.command`) e Linux (`.desktop`, via `XDG_DESKTOP_DIR`) são
  *best-effort*. Validado de ponta a ponta no Windows (COM `WScript.Shell` + patch + releitura);
  testes em `tests/test_icon.py` + `tests/test_launcher.py`.
- **Polimento por LLM (fase 1 / v1.1) — 3 provedores** — limpa a transcrição entre
  `transcribe()` e a colagem; **default OFF** (preserva o modo offline) e **fallback ao texto
  cru** em qualquer falha (sem chave/timeout/HTTP/JSON/OOM). Três provedores, escolhidos na janela
  (Configurações → *Polimento por LLM*):
  - **`openrouter`** (nuvem, default) — `polish.py`, cliente HTTP via `urllib` da stdlib (**sem**
    SDK). Modelo padrão **`google/gemini-3.1-flash-lite`** (escolhido pelo `bench/`: rápido ~1,7 s,
    barato, disciplinado). A chave nunca vai à janela (settings → env → `.env`).
  - **`local`** (offline) — qualquer servidor OpenAI-compatível na máquina (Ollama `:11434`,
    llama-server `:8080`) via `local_endpoint`/`local_model`, **sem chave**; mesmo cliente `urllib`.
  - **`embedded`** (offline, in-process) — `polish_local.py`: modelo HF causal carregado **dentro
    do app** (transformers + torch, no dispositivo escolhido para o Whisper), **sem servidor,
    sem chave**.
    `generate()` limitado por teto de tokens + deadline de parede (não cola polish truncado).
  Prompt com **few-shot** (cru→limpo) ancorando modelos pequenos. O par é capturado em
  `metadata.jsonl` (campo `polished`, **não** vira `ground_truth`) p/ a destilação. UI inteira
  ligada à ponte (`ui/api.py` get/set_polish, com seletor de provedor + campos por provedor).
  Testes em `tests/test_polish*.py` (contrato do provedor, few-shot, fallback).
- **Bench de polimento (dev-tooling, fora do produto)** — `bench/` mede qualidade + latência de
  candidatos com método *gold-corrector* (Gemini 3.1 Pro como referência) sobre transcrições
  reais. Round 1: validou `gemini-3.1-flash-lite` como default da nuvem e mostrou o embarcado
  lento no Arc. Separado do pacote — não vai no `.exe`.
- **Conserto de long-form (Whisper >30s)** — `transcribe()` truncava silenciosamente fala acima de
  ~30 s. Agora ramifica por duração (decodificação sequencial para >30 s; o distil-v3 suporta),
  preservando o ditado longo inteiro. Ver `cb0fda5`.
- **POC Nemotron ASR streaming (medição)** — `bench/nemotron_poc.py` avaliou o STT streaming da
  NVIDIA (0.6B) via sherpa-onnx: **viável** em CPU/Py3.14 (~4× tempo real, int8), mas o Whisper
  vence em qualidade + pontuação. Ganho seria só latência de streaming → **decisão: não trocar**.
- **Enxugamento do bundle empacotado (`excludes`)** — o `.exe` era buildado no ambiente de dev com
  os extras `training`/bench instalados, e o PyInstaller arrastava ~240 MB de dependências que o
  executável (só-ditado) nunca importa. Adicionados ao `.spec` os `excludes`: `librosa`, `numba`,
  `llvmlite`, `datasets`, `pyarrow`, `pandas`, `sklearn`, `onnxruntime`, `jiwer`, `openai`. Rebuild
  fresco: **2.726 → 2.439 MB** (−287 MB), exe 90→73 MB, **`+xpu` mantido**, `peft` intacto (vai pro
  PYZ — 217 refs no TOC; o adapter LoRA segue carregável). O peso restante é **torch + triton
  (~1,5 GB)** = decisão de backend, não mais faxina.
- **Dicionário pessoal (fase 4) — v1** — termos do usuário em `dictionary.json` (DATA_DIR), com dois
  tipos de entrada: mapeamento `de → para` e termo puro (só vocabulário), como o print da Wispr.
  Dois efeitos: (1) **substituição determinística** (`dictionary.apply_replacements` — regex única,
  whole-word `\b`, case-insensitive, longest-first, `to` verbatim) como **último passo antes de
  colar, sempre-ligada e 100% offline**; (2) **injeção dos termos no prompt do polish**
  (`vocabulary_terms` → `polish.build_messages(text, terms)`, ponto único compartilhado por
  HTTP+embarcado) quando o polish está ligado ("spells the way you do"). O `app._process_audio` lê o
  dicionário **fresco a cada transcrição** (edição na janela vale ao vivo) e o replace determinístico
  **não** entra como `polished` (mantém limpo o sinal de destilação). Ponte `ui/api.py`
  get/save_dictionary (valida server-side) + tela **Dicionário** na janela (`ui/web/index.html`,
  nav ligado, lista editável). A rota de **viés na ASR** (`prompt_ids`) seguiu **rejeitada**. Testes:
  `tests/test_dictionary.py` (lógica pura) + cobertura em `test_polish*`/`test_app_polish`/`test_api`.
- **Goal "ditado tempo-real" (F0+F1+F3)** — ver `docs/TEMPO_REAL.md`: telemetria de
  latência por estágio (P50/P95 no Histórico), prévia ao vivo (parciais no balão do
  push-to-talk) e **widget orb + modo mãos-livres** (clique no orb → Silero VAD segmenta
  cada frase → mesmo pipeline; orb com design do Space hf-realtime-voice, pulso pelo RMS,
  WS_EX_NOACTIVATE p/ não roubar foco). F2 (LocalAgreement p/ fala longa) fica gateada
  pelos números da F0.
- **Comandos de voz + Snippets (fase 4, v1)** — `commands.py` (conjunto fixo, puro):
  "novo parágrafo"/"nova linha" inline → quebras (último passo antes do paste; few-shot
  do polish preserva a frase) e "apaga isso"/"apagar isso"/"desfazer" (ditado inteiro) →
  Ctrl+Z no app em foco, sem colar/salvar. `snippets.py` (clone do dicionário):
  `snippets.json` gatilho→texto-modelo; dispara quando o ditado INTEIRO é o gatilho e
  cola verbatim (pula polish e dicionário — texto autoral). Precedência: comando >
  snippet > ditado normal. Tela Snippets na janela (lista editável + card dos comandos)
  via `get_snippets`/`save_snippets`. Testes puros em `test_commands`/`test_snippets`/
  `test_app_commands`.
- **Dicionário pessoal — auto-sugestão (fase 2)** — fecha o ciclo do flywheel: o que o usuário
  corrige no Histórico vira sugestão de dicionário. `dictionary.suggest_from_corrections` (puro)
  alinha os pares `transcription` (cru) → `ground_truth` (corrigido) com `difflib` e extrai os
  trechos substituídos recorrentes (`count >= min_count`, de 1 a `MAX_SUGGESTION_WORDS` palavras —
  termo, não reescrita; preserva caixa p/ nomes próprios), excluindo o que já é mapeamento ou foi
  dispensado. Ponte `ui/api.py` get_dictionary_suggestions/accept_suggestion/dismiss_suggestion
  (dispensados em `dictionary_dismissed.json`) + seção **"Sugestões do seu histórico"** na tela do
  Dicionário (aceitar com 1 clique / dispensar). Testes em `test_dictionary.py` + `test_api.py`.

## Próximos passos

> **→ Goal tempo-real (F0+F1+F3) + Snippets/Comandos de voz v1 ENTREGUES** (ver *Feito*).
> A fila detalhada está no [plano](PLANO_PROXIMOS_PASSOS.md) (A5, M2 local, M3, R1). Em
> aberto aqui: **F2 LocalAgreement** (gateada pela telemetria — em set/2026 são 5 falas
> ≥30 s em 152 ditados; ver TEMPO_REAL.md), o **veredito de latência do polimento local**
> (M2, candidatos locais; a telemetria já separa por modo e modelo) e follow-ups menores
> (parâmetros do VAD na UI, "deixa formal"). O **empacotamento
> `.exe` segue reprioritizado para o FIM** (ver *Empacotamento parkeado* logo abaixo):
> para a audiência atual (1 pessoa) com o `.lnk` "cru" já abrindo o app, o `.exe` não
> entrega valor novo — só volta com um conjunto de features estável + um usuário externo
> real.

### Empacotamento parkeado (reprioritizado para o fim)

O `.exe` **funciona** e foi **enxugado** (ver *Feito* → *Enxugamento do bundle*), mas foi movido para
o fim da fila por decisão de produto: para uma audiência de uma pessoa com o `.lnk` elevado já
funcionando, o `.exe` não entrega valor novo e **envelhece a cada commit** (o `dist/` ainda mora
dentro do OneDrive, re-sincronizando ~2,4 GB a cada build). O peso restante (torch + triton ~1,5 GB)
**não é faxina de dependências** — é a decisão separada de **backend do torch** (CPU universal vs
XPU). Retomar quando: (a) houver feature-set estável para distribuir **e** (b) um usuário externo
para receber. O pipeline já está desriscado (build roda no Py3.14/XPU). Voltam junto: o atalho de
**produto** apontando para o `.exe` + a tarefa agendada elevada sem UAC (ver *Launcher*).

### Ícone do executável (feito; pendência: `.icns` real no macOS)

`packaging/icon.ico` é **gerado no build** a partir de `wisprflow.icon.write_ico` e referenciado
no `.spec` (`icon=ICON_PATH`); não há binário versionado. `write_icns()` existe mas é
*best-effort* e **não testado** (sem macOS local) — validar quando entrar o `BUNDLE` do macOS.

### Empacotamento por SO

- macOS: gerar `.app` (`BUNDLE`) com `Info.plist` declarando uso de microfone e
  acessibilidade; assinatura/notarização para distribuição.
- Linux: AppImage ou pacote `.deb` (opcional).

### Launcher (ícone para abrir o app)

Dois níveis:

- **Cru (atalho do dev install) — FEITO.** `wisprflow-launcher` cria o `.lnk` na Área de
  Trabalho + Menu Iniciar apontando para `pythonw -m wisprflow` (sem console), elevado. Rápido,
  mas depende do Python instalado.
- **Produto (app empacotado) — parkeado (volta com o empacotamento, ver *Empacotamento parkeado*).**
  Atalho para o `.exe` do PyInstaller (ver *Ícone do executável* + *Empacotamento por SO*), pinável
  na taskbar/Menu Iniciar.

> **Correção (17/12/2026):** medido no Windows 11, o hook do `pynput` captura teclas **sem**
> elevação; ela só é necessária para ditar em janelas elevadas. Rodar sem Administrador por
> padrão no launcher e no autostart está pendente (menos privilégio). O texto abaixo é a
> premissa original, que levou ao desenho atual.
>
> **Premissa original:** o launcher precisa abrir **elevado (Administrador)** — sem isso o
> hotkey global não captura as teclas (mesmo motivo do `CLAUDE.md`). Um atalho comum
> reproduz o sintoma "não funciona". No nível cru isso é a flag *run as administrator* no
> `.lnk` (UAC a cada abertura). A alternativa **sem UAC** é um atalho que dispara a tarefa
> agendada elevada (reaproveitando `autostart.py`/`schtasks /rl highest`): além de evitar o
> prompt, roda **same-user**, então também cobre a conta de usuário padrão (em que o UAC eleva
> sob outra conta e não enxerga um install `--user`/editable). Fica para o nível produto.

## Comparação com a Wispr Flow (wisprflow.ai)

Referência de mercado. A comparação abaixo orienta o que priorizar.

### Onde já temos paridade (ou vamos além)

- **Ditado por voz com injeção no cursor** — push-to-talk + colar via Ctrl/Cmd+V.
- **Pontuação e capitalização automáticas** — o Whisper já gera texto pontuado.
- **Multiplataforma desktop** (Windows/macOS/Linux).
- **Indicador visual de gravação** (widget orb com prévia ao vivo; "● ouvindo" como alternativa).
- **AI auto-edits** — polimento opcional por LLM (nuvem, servidor local ou embarcado), com
  fallback ao texto cru e guardas contra saída implausível.
- **Aprendizado adaptativo** — vamos *além* deles: pipeline de fine-tuning LoRA
  (coletar → analisar erros → gerar frases → ler em voz alta → treinar). A Wispr não
  expõe treino do modelo ao usuário.
- **Privacidade / execução local** — roda 100% offline após baixar o modelo; a Wispr é
  cloud-only.

### Lacunas (o que eles fazem e nós não)

| Recurso | Wispr Flow | Nós | Prioridade |
|---|---|---|---|
| **AI auto-edits** (limpar hesitações, reescrever fala em texto polido) | ✅ diferencial central | ✅ opcional (3 provedores; padrão `gemini-3.1-flash-lite`, escolhido por bench) | Feito |
| **Comandos de voz** ("novo parágrafo", "apaga isso", "deixa formal") | ✅ | ✅ v1 (novo parágrafo/nova linha inline + apaga isso→undo; "deixa formal" pendente) | Média |
| **Snippets / atalhos de voz** (frases-modelo por palavra-chave) | ✅ | ✅ (gatilho = ditado inteiro → cola o modelo; tela própria) | Média |
| **Dicionário pessoal** (nomes próprios, jargão) | ✅ aprende sozinho | ✅ manual + auto-sugestão do histórico (replace + vocabulário no polish) | Média |
| **Adaptação de tom** (formal/casual conforme contexto) | ✅ | ❌ | Baixa |
| **Consciência de contexto** (sabe se é Slack, e-mail, código) | ✅ | ❌ | Baixa |
| **100+ idiomas com troca automática** | ✅ | ❌ só PT-BR | Baixa (fora do escopo) |
| **Mobile** (iOS/Android) | ✅ | ❌ só desktop | Baixa |
| **Compliance** (HIPAA, SOC 2) | ✅ | ❌ (irrelevante p/ local) | N/A |

### Maior alavanca: pós-processamento por LLM

O diferencial da Wispr **não é o reconhecimento de fala** — é o que vem **depois**: a
transcrição crua passa por um LLM que remove hesitações ("é...", "tipo..."), corrige
gramática e pontuação. ✅ **Feito** como etapa opcional entre `transcribe()` e a colagem
(ver *Feito*): "ãã então tipo a gente precisa marcar a reunião né pra semana que vem" vira
"Então, a gente precisa marcar a reunião para a semana que vem." — sem trocar as palavras
do falante. Desligável, para preservar o modo 100% offline.

### Achados: modelos para correção/polimento

Não apareceu um checkpoint open source pronto e específico para `ASR cru em PT-BR → texto
polido estilo Wispr Flow`. O caminho tecnicamente mais defensável é usar um LLM instruído
como corretor/polidor e, depois, treinar um LoRA pequeno com pares reais do app
(`transcription` → `ground_truth`/`polished`).

- **Qwen3 Instruct 4B/8B** — melhor candidato pragmático para rodar local: Apache 2.0,
  multilíngue, bom equilíbrio entre qualidade e latência. O relatório cita modelos públicos
  sob Apache 2.0 e suporte a 119 idiomas/dialetos. Fonte: [Qwen3 Technical Report](https://arxiv.org/abs/2505.09388).
- **Tucano 2 Instruct (0.5B–3.7B)** — candidato mais alinhado a português; vale benchmarkar
  contra Qwen/Gemma porque é uma suíte aberta focada em português, com Base/Instruct/Think.
  Fonte: [Tucano 2 Cool](https://arxiv.org/abs/2603.03543).
- **Gemma 3 4B/12B IT** — bom baseline para seguir instruções; foi o primeiro default da ponte
  OpenRouter (`google/gemma-3-4b-it`), hoje na lista de sugestões mas **substituído** por
  `gemini-3.1-flash-lite` como default após o bench. É open-weight/open model, mas não "open
  source" estrito como Apache 2.0 nas versões antigas. Fonte: [Gemma 3 Technical Report](https://arxiv.org/abs/2503.19786).
- **Bode 7B/13B** — fine-tune em português baseado em LLaMA 2; relevante, mas mais antigo e
  pesado para o objetivo de baixa latência. Fonte: [Introducing Bode](https://arxiv.org/abs/2401.02909).
- **TeenyTinyLlama** — PT-BR e Apache 2.0, útil como referência leve/experimental, mas
  provavelmente fraco para polimento robusto de ditado. Fonte: [TeenyTinyLlama](https://arxiv.org/abs/2401.16640).
- **ASR error correction** — a literatura reforça que pós-correção melhora quando treinada
  com pares `saída do ASR → referência correta`; para o Wisprflow, esses pares vêm do histórico
  corrigido pelo usuário e do campo `polished`. Fonte: [ASR Error Correction and Domain Adaptation Using Machine Translation](https://arxiv.org/abs/2003.07692).

Decisão prática: criar um benchmark local fixo com transcrições reais do histórico, medir
qualidade + latência dos candidatos e só então treinar LoRA no melhor. ✅ **Bench construído**
(`bench/`, método gold-corrector); round 1 elegeu `google/gemini-3.1-flash-lite` como default da
nuvem e mostrou o embarcado lento no Arc. O LoRA fica para depois que a captura do par
(áudio→polido) acumular dados.

## Visão de produto / estratégia

**Objetivo**: um app de ditado equivalente à Wispr Flow em recursos, mas com Whisper local
e polimento por LLM (local quando viável, OpenRouter como ponte). O diferencial não é copiar
features — é o que a Wispr **não pode** oferecer sem destruir o próprio modelo de negócio.

### Os dois trunfos

1. **Local + privacidade.** Roda offline, sem assinatura, e os dados nunca saem do PC. A
   Wispr é cloud-only por design. Esse posicionamento é defensável.
2. **Flywheel de destilação.** A saída do LLM (áudio cru → texto polido) vira dado de treino
   para o Whisper/LoRA local. Com o tempo o Whisper já transcreve limpo, a dependência do LLM
   cai → latência e custo caem. É isso que transforma "coleta de dados" em vantagem composta —
   não a coleta genérica.

### Riscos conhecidos

- **Latência do LLM local (risco nº 1).** A Wispr atinge P99 < 700 ms com TensorRT em GPU de
  nuvem. Um LLM no PC do usuário — sobretudo no **Intel Arc XPU**, com suporte imaturo — pode
  levar segundos. Texto que demora a aparecer mata a UX. Validar com spike antes de prometer
  modo offline como padrão.
- **Qualidade em PT-BR de modelos pequenos.** A categoria certa é Gemma 3/3n, Qwen2.5 1.5–3B,
  Llama 3.2 1–3B, mas os menores tendem a ser fracos em português. Pode exigir 3–4B. Decisão
  empírica.
- **Ground truth para fine-tuning.** Ditado normal não fornece o texto correto de graça. A
  fonte de sinal principal é o par (áudio, texto polido pelo LLM) — ver flywheel acima.

### Sequência de fases

1. **Spike de polimento** — ✅ **FEITO** (ver *Feito*). Etapa de limpeza entre `transcribe()`
   e a colagem, com toggle on/off (janela e bandeja). O primeiro default,
   `google/gemma-3-4b-it`, foi substituído por `google/gemini-3.1-flash-lite` após o bench; a
   rodada 1 da M2 (set/2026, corpus de 56 casos) manteve o 3.1 contra o 3.5 Flash-Lite.
2. **Spike de latência local** — ⚙️ **iniciado**: os provedores `embedded` (HF in-process) e
   `local` (servidor) já existem (ver *Feito*), e o `bench/` round 1 mediu o embarcado **lento no
   Arc/XPU**. Falta o veredito formal "local vira padrão ou segue opcional" (M2, candidatos
   locais) — por ora a nuvem (`openrouter`) é o default e o offline é opt-in. Reavaliar com GGUF
   no servidor `local`.
3. **Captura do par (áudio, texto polido)** — ⚙️ **iniciado**: `data_collector.save()` já grava o
   campo `polished` (par áudio→polido). Falta consumir esses pares no treino (decisão de fase 5).
4. **Features de produtividade** — ✅ **Dicionário pessoal v1 FEITO** (ver *Feito*): replace
   determinístico (sempre, offline) + injeção dos termos no prompt do polish (quando ligado),
   espelhando a Wispr Flow; `prompt_ids` na ASR rejeitado. Modelo de dado com dois tipos de entrada
   (termo puro p/ vocabulário + mapeamento `de → para` p/ substituição), como o print deles.
   **Auto-sugestão a partir das correções do Histórico (`ground_truth`) = fase 2 FEITA** (fecha o
   flywheel: correção → sugestão de dicionário). ✅ **Snippets e comandos de voz v1 FEITOS**
   (ver *Feito*); pendente no tema: "deixa formal" (transform via polish) e edição dos
   comandos pelo usuário.
5. **LoRA automática + avaliação** — retreino por usuário com avaliação automática para evitar
   regressão. Operacionalmente pesado; só depois que a fase 3 provar valor.

> Não perseguir "todas as features deles" de uma vez. O auto-edit (fase 1) é ~80% do valor.

### Interface gráfica (UI)

A janela (`pywebview`) já existe: Histórico, Configurações, Dicionário e Snippets (ver
*Feito*). Os módulos de treino ainda abrem um terminal novo (`platform.terminal`). A Wispr
Flow tem uma UI dedicada para configuração e gestão — o objetivo é chegar lá sem depender de
terminal. Inspiração visual: prints da Wispr Flow
(Home/Insights/Dictionary/Snippets/Style/Transforms/Settings) — **descartando toda a casca
de SaaS** deles (Upgrade/"words remaining", time, Cloud Sync, mobile, billing e os Insights
de vaidade); o miolo útil mapeia para as fases 1–5.

**Stack (decidido): web via `pywebview`** — janela nativa + HTML/CSS/JS, backend Python.
Escolhido pensando em produto: a visão de longo prazo admite virar web app / nuvem / mobile,
então o frontend web é reaproveitável. Tk fica só para o orb e o overlay "● ouvindo"; Qt/PySide foi
descartado por amarrar a desktop nativo puro. A UI permanece **opcional** — o app continua
funcional só pelo tray.

Escopo previsto da UI (visão completa):

- **Configurações** — hotkey, dispositivo (CPU/XPU/CUDA/MPS), seleção de modelo, toggle do
  polimento por LLM (local vs OpenRouter) e chave/modelo do OpenRouter.
- **Histórico** — transcrições recentes; base para revisão e para o flywheel de destilação.
- **Polimento (LLM)** — UI da etapa de limpeza da fase 1 (toggle on/off, prompt editável).
- **Dicionário pessoal e snippets** — gerenciar termos e atalhos de voz (ver fases 3–4).
- **Painel de treino** — substituir os itens de menu que abrem terminal por uma tela que
  expõe coleta, leitura guiada, geração de frases e fine-tuning (apenas no build não-frozen).
- **Onboarding** — permissões de SO (microfone, acessibilidade) e primeiro download do modelo.

#### v1 — "Fundação"

Princípio: provar a stack web, matar dor real de hoje e começar a capturar o flywheel —
**sem misturar risco de ML**. Só entram telas cujo backend já existe. Ordem de construção:

1. **Shell** — janela `pywebview`, sidebar, roteamento, abrir pelo menu do tray, barra de
   status (`offline · device`, no lugar do "words remaining" deles). Valida a stack.
2. **Configurações** — primeira tela real; exige um *store* persistente (`settings.json` em
   `DATA_DIR`, já que `config.py` é const/env) + aplicar (hotkey a quente; device/modelo no
   próximo start).
3. **Histórico** — lê o que já é salvo (`dataset/metadata.jsonl` + áudio); porta de entrada
   do flywheel.

Fora do v1 (próximos marcos): **Polimento (LLM)** = v1.1 — ✅ **feito** (card em Configurações
ligado ao `polish.py`; ver *Feito*); **Dicionário/Snippets** (fase 4); **Painel de treino**
(fase 5, substitui o terminal); **Onboarding**. Cortado de vez: Insights de vaidade (wpm,
medidor, heatmap de streak) e toda a casca de assinatura/time/nuvem.

Brief de design detalhado das três telas do v1 + **prompt pronto** para gerar os mockups
(Claude design): [`docs/UI_DESIGN.md`](UI_DESIGN.md).
