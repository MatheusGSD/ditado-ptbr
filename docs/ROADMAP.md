# Roadmap

## Feito

- **Reorganização em pacote `src/wisprflow/`** instalável, com entry points.
- **Runtime multiplataforma** (Windows/macOS/Linux) via `wisprflow.platform` (pynput).
- **CPU + GPU** (CUDA/XPU/MPS/CPU) com fallback automático.
- **Empacotamento PyInstaller** já cabeado: `packaging/WisprflowLocal.spec` +
  `scripts/build.py` (onedir, modelo baixado no primeiro uso, `console=False` com log em
  arquivo via `platform.logfile`).
- **Testes + CI + ferramental** (ruff, pytest, GitHub Actions nos 3 SOs).

## Próximos passos

### Indicador visual de gravação (overlay "● ouvindo")

Janela pequena, sem bordas, `topmost`, semitransparente, exibida só durante a gravação —
estilo Wisprflow. Mostrada/oculta em `WisprApp._start_recording` / `_stop_recording`
(`src/wisprflow/app.py`).

- Novo módulo `src/wisprflow/platform/indicator.py` com classe `RecordingIndicator`
  rodando Tk em thread própria (Tk é multiplataforma e vem na stdlib).
- Janela ~120×40 px, fundo vermelho-escuro, texto "● ouvindo", ponto pulsante
  (`after(500, ...)`), `overrideredirect(True)`, `-alpha 0.85`, inferior-central.
- API thread-safe: `show()`, `hide()`, `stop()` (via `after(0, ...)`).
- Integração: `_indicator.show()`/`.hide()` junto da troca de ícone da bandeja, e
  `.stop()` no `_quit`. Esconder também em erro no worker.

### Ícone do executável

Gerar `packaging/icon.ico` (e `.icns` no macOS) a partir do PIL (microfone simples
256×256, multi-resolução) e referenciar no `.spec` (`icon=...`).

### Empacotamento por SO

- macOS: gerar `.app` (`BUNDLE`) com `Info.plist` declarando uso de microfone e
  acessibilidade; assinatura/notarização para distribuição.
- Linux: AppImage ou pacote `.deb` (opcional).
