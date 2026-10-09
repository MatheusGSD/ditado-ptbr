# -*- mode: python ; coding: utf-8 -*-
"""Spec do PyInstaller para o Wisprflow Local.

Build (a partir da raiz do repositório, com o pacote instalado):

    pip install -e .[build]
    pyinstaller packaging/WisprflowLocal.spec --clean --noconfirm
    # ou: python scripts/build.py

O modelo (~3 GB) NÃO é embutido — é baixado no primeiro uso e cacheado pelo
Hugging Face. Mantém-se o modo onedir (COLLECT): startup mais rápido que onefile
e evita re-extrair o torch a cada execução.

Escopo: o executável é SOMENTE DITADO. O pipeline de treino (read_aloud/finetune/
adaptive_generator) não é empacotado — `app._build_icon` esconde esses itens da bandeja
quando frozen, então não é preciso listar seus submódulos/deps em hiddenimports.
"""

import os
import sys

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)

_SRC = os.path.join(SPECPATH, "..", "src")

# Ícone do executável: gerado no build a partir do glifo de microfone (fonte única
# em wisprflow.icon), então não há binário versionado em packaging/. Best-effort —
# se o Pillow/import falhar, o build segue com o ícone padrão do PyInstaller.
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)
ICON_PATH = os.path.join(SPECPATH, "icon.ico")
try:
    from wisprflow.icon import write_ico

    write_ico(ICON_PATH)
    print(f"[spec] icone gerado: {ICON_PATH}")
except Exception as exc:  # pragma: no cover - build-time best-effort
    print(f"[spec] aviso: nao foi possivel gerar o icone ({exc}); seguindo sem icon=")
    ICON_PATH = None

hiddenimports = [
    "transformers",
    "transformers.models.whisper",
    "tokenizers",
    "safetensors",
    "regex",
    "peft",
    "sounddevice",
    "_sounddevice_data",
    "pynput",
    "pynput.keyboard",
    "pyperclip",  # importado lazy em platform/clipboard.py (cola no cursor)
    "soundfile",  # importado lazy em ui/api.py (player "ouvir" do Histórico)
    "platformdirs",
    "tkinter",  # orb/overlay flutuante (importado lazy em platform/widget.py|indicator.py)
    "silero_vad",  # VAD do modo mãos-livres (import lazy em wisprflow/vad.py) — NÃO validado no build (parkeado)
    "wisprflow",
    "wisprflow.app",
    "wisprflow.icon",  # glifo de microfone da bandeja (importado por app.py)
    "wisprflow.pipeline",  # pipeline de ditado: comando > snippet > polimento/dicionário/inline
    "wisprflow.polish",  # polimento por LLM (porta do pipeline, importado por app.py)
    "wisprflow.config",
    "wisprflow.datadir",  # onde ficam os arquivos do DATA_DIR + leitura/gravação de JSON
    "wisprflow.settings",
    "wisprflow.ipc",  # canal bandeja↔janela: estado do app, runtime, locks, comandos
    "wisprflow.autostart",  # importado lazy em ui/api.py (autostart toggle)
    "wisprflow.model",
    "wisprflow.vad",  # segmentação de fala do mãos-livres
    "wisprflow.session",  # sessão de ditado: PTT, mãos-livres, prévia ao vivo, estado do app
    "wisprflow.platform",
    "wisprflow.platform.clipboard",
    "wisprflow.platform.hotkey",
    "wisprflow.platform.indicator",
    "wisprflow.platform.widget",  # orb flutuante (clique = mãos-livres)
    "wisprflow.platform.terminal",
    "wisprflow.platform.logfile",
    "wisprflow.training.data_collector",
    "wisprflow.storage",  # histórico com lock entre bandeja e janela
    "wisprflow.history",  # regras da entrada do histórico (versões, entrega), puras
    "wisprflow.telemetry",  # modo/modelo/desfecho do polimento (import lazy em ui/api.py)
    "portalocker",  # lock de arquivo do histórico (wheel puro; sem pywin32, só lock exclusivo)
    # Janela do app (Histórico/Configurações) — núcleo de ditado, vai no build.
    "wisprflow.ui",
    "wisprflow.ui.window",
    "wisprflow.ui.api",  # ponte JS↔Python, importada lazy em window.open_window
]

# Backends de GUI do pywebview (no Windows: winforms/edgechromium via pythonnet).
# Se faltar algum backend no build, confira se o runtime de GUI correspondente
# (ex.: WebView2 / pythonnet) está instalado no ambiente de empacotamento.
hiddenimports += collect_submodules("webview")

datas = collect_data_files("transformers") + collect_data_files("sounddevice")
datas += collect_data_files("webview")
# Modelo JIT do Silero VAD (~2 MB) vem dentro do wheel — precisa ir junto.
datas += collect_data_files("silero_vad")
# Mockup web da UI (arquivo único, offline) → extraído em wisprflow/ui/web/.
datas += [
    (os.path.join(_SRC, "wisprflow", "ui", "web", "index.html"), "wisprflow/ui/web"),
]
binaries = collect_dynamic_libs("sounddevice") + collect_dynamic_libs("soundfile")

a = Analysis(
    ["run_wisprflow.py"],
    pathex=[_SRC],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Dev/plotting/tensorflow — não usados pelo ditado.
        "matplotlib",
        "pytest",
        "tensorflow",
        "IPython",
        # Vazamentos dos extras `training`/bench presentes no ambiente de build: o
        # executável é SÓ DITADO, então nada disto é importado em runtime. Cortados
        # para enxugar o bundle SEM trocar o backend do torch (+xpu é mantido; o
        # triton, que vem do stack +xpu, fica para a decisão separada de torch/triton).
        "librosa",  # áudio do dataset (treino) — o app usa sounddevice/soundfile
        "numba",  # só via librosa
        "llvmlite",  # só via numba (~102 MB)
        "datasets",  # pipeline de treino
        "pyarrow",  # só via datasets (~79 MB)
        "pandas",  # só via datasets/treino
        "sklearn",  # métrica/transitiva de treino (~12 MB)
        "onnxruntime",  # POC Nemotron (bench) — fora do produto (~31 MB)
        "jiwer",  # WER (treino/bench)
        "openai",  # adaptive_generator (treino); o polish usa urllib, não o SDK
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="WisprflowLocal",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON_PATH,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="WisprflowLocal",
)
