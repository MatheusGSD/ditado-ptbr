# Plano: Executável + Indicador visual "ouvindo"

## Decisões

- **Modelo (~1.5 GB):** baixado no primeiro uso (cache HF do usuário). Executável fica em ~500 MB.
- **Indicador visual:** barra inferior-central com "● ouvindo" pulsante (estilo Wisprflow).
- **Distribuição:** PyInstaller `onedir` + `.bat` launcher que eleva para admin.

---

## Parte 1 — Indicador visual de gravação (overlay)

Janela Tkinter pequena, sem bordas, `topmost`, semitransparente, exibida apenas durante a gravação. Mostrada/oculta pelos handlers `_on_key_down`/`_on_key_up` já existentes em `wisprflow_local.py:239` e `:248`.

### Novo módulo `recording_indicator.py`

- Classe `RecordingIndicator` que roda Tk em thread própria (cria `Tk()` lazy).
- Janela 120×40 px, fundo vermelho-escuro, texto "● ouvindo".
- `wm_attributes("-topmost", True)`, `overrideredirect(True)`, `-alpha 0.85`.
- Posicionada na parte inferior-central da tela primária.
- Ponto vermelho pulsando (alfa oscila 0.6 ↔ 1.0) via `after(500, ...)` enquanto visível.
- API: `show()`, `hide()`, `stop()` — todas thread-safe via `after(0, ...)`.

### Integração em `wisprflow_local.py`

- `__init__`: `self._indicator = RecordingIndicator()`.
- `_on_key_down` (linha 244): `self._indicator.show()` junto da troca de ícone tray.
- `_on_key_up` (linha 253): `self._indicator.hide()`.
- `_quit`: `self._indicator.stop()` antes do `icon.stop()`.
- Esconder também em caso de erro no worker.

**Por que Tk e não Qt:** já vem no Python stdlib (zero dep nova, executável menor).

---

## Parte 2 — Empacotamento PyInstaller

O `.spec` atual está vazio demais — vai quebrar ao empacotar `transformers`/`torch`/`sounddevice`.

### Reescrever `WisprflowLocal.spec`

- **`hiddenimports`:** `transformers`, `transformers.models.whisper`, `tokenizers`, `safetensors`, `regex`, `peft`, `sounddevice`, `_sounddevice_data`.
- **`datas`:** `collect_data_files("transformers")`, `collect_data_files("sounddevice")`, `.env.example`.
- **`binaries`:** `collect_dynamic_libs("sounddevice")` — portaudio DLL.
- **`excludes`:** `matplotlib`, `pytest`, `tensorflow`, `IPython` (manter `tkinter`, necessário para o overlay).
- **Modelo NÃO embutido** — download via HF cache no primeiro uso.
- `icon='icon.ico'`, `console=False`.
- Manter `onedir` (atual `COLLECT`): startup mais rápido que `onefile`, evita re-extrair torch a cada execução.

### `icon.ico` (novo)

Gerar uma vez via script auxiliar a partir de PIL (microfone simples 256×256 → multi-res .ico).

### `launch_wisprflow.bat` (atualizar)

Relançar como admin via PowerShell `Start-Process -Verb RunAs` apontando para `dist\WisprflowLocal\WisprflowLocal.exe`.

### Logs

Redirecionar stdout/stderr para `%LOCALAPPDATA%\WisprflowLocal\wisprflow.log` no início do `wisprflow_local.py` (já que `console=False` engole prints).

### Build

```powershell
pip install pyinstaller
pyinstaller WisprflowLocal.spec --clean --noconfirm
# saída: dist\WisprflowLocal\WisprflowLocal.exe
```

Primeiro start: pede admin → baixa modelo (~1.5 GB) → tray fica cinza → segurar Right Ctrl exibe a barra "● ouvindo" no rodapé.

---

## Ordem de execução

1. Criar `recording_indicator.py` e plugar em 3 pontos de `wisprflow_local.py`.
2. Testar com `python wisprflow_local.py` (verificar overlay aparece/some + não trava Tk em thread).
3. Gerar `icon.ico`.
4. Reescrever `.spec` e empacotar.
5. Testar `dist\WisprflowLocal\WisprflowLocal.exe` em máquina limpa.
