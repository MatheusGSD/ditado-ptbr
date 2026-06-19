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
