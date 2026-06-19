# Roadmap

## Feito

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
  Integrado em `WisprApp._start_recording`/`_stop_recording`/`_quit`. Best-effort: sem
  Tk/display vira no-op.

## Próximos passos

### Ícone do executável

Gerar `packaging/icon.ico` (e `.icns` no macOS) a partir do PIL (microfone simples
256×256, multi-resolução) e referenciar no `.spec` (`icon=...`).

### Empacotamento por SO

- macOS: gerar `.app` (`BUNDLE`) com `Info.plist` declarando uso de microfone e
  acessibilidade; assinatura/notarização para distribuição.
- Linux: AppImage ou pacote `.deb` (opcional).

## Comparação com a Wispr Flow (wisprflow.ai)

Referência de mercado. A comparação abaixo orienta o que priorizar.

### Onde já temos paridade (ou vamos além)

- **Ditado por voz com injeção no cursor** — push-to-talk + colar via Ctrl/Cmd+V.
- **Pontuação e capitalização automáticas** — o Whisper já gera texto pontuado.
- **Multiplataforma desktop** (Windows/macOS/Linux).
- **Indicador visual de gravação** ("● ouvindo").
- **Aprendizado adaptativo** — vamos *além* deles: pipeline de fine-tuning LoRA
  (coletar → analisar erros → gerar frases → ler em voz alta → treinar). A Wispr não
  expõe treino do modelo ao usuário.
- **Privacidade / execução local** — roda 100% offline após baixar o modelo; a Wispr é
  cloud-only.

### Lacunas (o que eles fazem e nós não)

| Recurso | Wispr Flow | Nós | Prioridade |
|---|---|---|---|
| **AI auto-edits** (limpar hesitações, reescrever fala em texto polido) | ✅ diferencial central | ❌ transcrição literal | **Alta** |
| **Comandos de voz** ("novo parágrafo", "apaga isso", "deixa formal") | ✅ | ❌ | Média |
| **Snippets / atalhos de voz** (frases-modelo por palavra-chave) | ✅ | ❌ | Média |
| **Dicionário pessoal automático** (nomes próprios, jargão) | ✅ aprende sozinho | ⚠️ só via fine-tuning manual | Média |
| **Adaptação de tom** (formal/casual conforme contexto) | ✅ | ❌ | Baixa |
| **Consciência de contexto** (sabe se é Slack, e-mail, código) | ✅ | ❌ | Baixa |
| **100+ idiomas com troca automática** | ✅ | ❌ só PT-BR | Baixa (fora do escopo) |
| **Mobile** (iOS/Android) | ✅ | ❌ só desktop | Baixa |
| **Compliance** (HIPAA, SOC 2) | ✅ | ❌ (irrelevante p/ local) | N/A |

### Maior alavanca: pós-processamento por LLM

O diferencial da Wispr **não é o reconhecimento de fala** — é o que vem **depois**: a
transcrição crua passa por um LLM que remove hesitações ("é...", "tipo..."), corrige
gramática e reformata. "ãã então manda pro joão que a reunião foi cancelada" vira
"Avise o João que a reunião foi cancelada."

Já temos a peça: `training/adaptive_generator.py` fala com OpenRouter. Dá para reaproveitar
essa integração e inserir uma etapa opcional de **polimento** entre `model.transcribe()` e
`platform.clipboard.paste_text()` em `app.py`. Provavelmente o recurso de maior impacto e
menor esforço a adicionar. Deve ser opcional/desligável para preservar o modo 100% offline.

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

1. **Spike de polimento** — etapa de limpeza via OpenRouter entre `transcribe()` e
   `paste_text()`, com toggle on/off. Mede qualidade em PT-BR. (Maior impacto, menor esforço.)
2. **Spike de latência** — modelo pequeno local (Gemma/Qwen) no XPU. Decide se "local" é
   padrão ou opcional.
3. **Captura do par (áudio, texto polido)** — reaproveitar `training/data_collector.py` para
   alimentar o flywheel de destilação.
4. **Features de produtividade** — comandos de voz ("novo parágrafo", "apaga isso"), snippets,
   dicionário pessoal automático.
5. **LoRA automática + avaliação** — retreino por usuário com avaliação automática para evitar
   regressão. Operacionalmente pesado; só depois que a fase 3 provar valor.

> Não perseguir "todas as features deles" de uma vez. O auto-edit (fase 1) é ~80% do valor.

### Interface gráfica (UI)

Hoje o app é tray-only (`pystray`) e dispara os módulos de treino abrindo um terminal novo
(`platform.terminal`). A Wispr Flow tem uma UI dedicada — vamos criar uma também, para
configuração e gestão, sem depender de terminal.

Escopo previsto da UI:

- **Configurações** — hotkey, dispositivo (CPU/XPU/CUDA/MPS), seleção de modelo, toggle do
  polimento por LLM (local vs OpenRouter) e chave/modelo do OpenRouter.
- **Dicionário pessoal e snippets** — gerenciar termos e atalhos de voz (ver fases 3–4).
- **Histórico** — transcrições recentes; base para revisão e para o flywheel de destilação.
- **Painel de treino** — substituir os itens de menu que abrem terminal por uma tela que
  expõe coleta, leitura guiada, geração de frases e fine-tuning (apenas no build não-frozen).
- **Onboarding** — permissões de SO (microfone, acessibilidade) e primeiro download do modelo.

Decisão de stack em aberto (Tk já é dependência via indicador; alternativas: Qt/PySide,
webview). A UI deve permanecer opcional — o app continua funcional só pelo tray.
