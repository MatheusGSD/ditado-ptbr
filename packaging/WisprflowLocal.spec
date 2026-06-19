# -*- mode: python ; coding: utf-8 -*-
"""Spec do PyInstaller para o Wisprflow Local.

Build (a partir da raiz do repositório, com o pacote instalado):

    pip install -e .[build]
    pyinstaller packaging/WisprflowLocal.spec --clean --noconfirm
    # ou: python scripts/build.py

O modelo (~1.5 GB) NÃO é embutido — é baixado no primeiro uso e cacheado pelo
Hugging Face. Mantém-se o modo onedir (COLLECT): startup mais rápido que onefile
e evita re-extrair o torch a cada execução.

Escopo: o executável é SOMENTE DITADO. O pipeline de treino (read_aloud/finetune/
adaptive_generator) não é empacotado — `app._run_tray` esconde esses itens da bandeja
quando frozen, então não é preciso listar seus submódulos/deps em hiddenimports.
"""

import os

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

_SRC = os.path.join(SPECPATH, "..", "src")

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
    "platformdirs",
    "tkinter",  # overlay "● ouvindo" (importado lazy em platform/indicator.py)
    "wisprflow",
    "wisprflow.app",
    "wisprflow.config",
    "wisprflow.model",
    "wisprflow.platform",
    "wisprflow.platform.clipboard",
    "wisprflow.platform.hotkey",
    "wisprflow.platform.indicator",
    "wisprflow.platform.terminal",
    "wisprflow.platform.logfile",
    "wisprflow.training.data_collector",
]

datas = collect_data_files("transformers") + collect_data_files("sounddevice")
binaries = collect_dynamic_libs("sounddevice")

a = Analysis(
    ["run_wisprflow.py"],
    pathex=[_SRC],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["matplotlib", "pytest", "tensorflow", "IPython"],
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
