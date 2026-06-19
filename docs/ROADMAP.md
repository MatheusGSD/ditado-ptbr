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
