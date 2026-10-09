"""Configuração central: constantes, paths e seleção de dispositivo.

`torch` é importado de forma preguiçosa (lazy), dentro das funções, para que
importar este módulo continue barato em testes/CI que não precisam de GPU.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Modelo e áudio
# ---------------------------------------------------------------------------

MODEL_ID = "freds0/distil-whisper-large-v3-ptbr"
SAMPLE_RATE = 16_000  # 16 kHz mono — exigido pelo Whisper

# Tecla de push-to-talk (segure para gravar). Nomes aceitos: "right ctrl",
# "left ctrl", "ctrl", "right shift", "shift", "right alt", "f9", etc.
# Veja o mapa completo em wisprflow/platform/hotkey.py.
HOTKEY = os.getenv("WISPRFLOW_HOTKEY", "right ctrl")

# Filtros de gravação
MIN_DURATION_S = 0.3  # ignora gravações menores que 300 ms
SILENCE_RMS = 0.005  # ignora áudio sem som detectável

# ---------------------------------------------------------------------------
# Paths de dados
# ---------------------------------------------------------------------------
#
# Resolução não-destrutiva (preserva um dataset/ pessoal já existente):
#   1. $WISPRFLOW_DATA_DIR, se definido
#   2. <raiz-do-repo>/dataset, derivado da localização do pacote (instalação a
#      partir do código-fonte) — INDEPENDENTE do cwd, pois a bandeja e a janela são
#      processos distintos e, lançadas pelo atalho elevado/autostart, rodam fora do
#      repo (cwd = System32). Vem ANTES do ./dataset por isso; validado por
#      pyproject.toml na raiz. Sem isto a janela lia um dataset vazio.
#   3. ./dataset no diretório atual (build congelado ou escolha explícita por execução)
#   4. diretório de dados do usuário do SO (instalação via pip / build congelado)


def _resolve_data_dir() -> Path:
    env = os.getenv("WISPRFLOW_DATA_DIR")
    if env:
        return Path(env).expanduser()
    # Instalação a partir do código-fonte: caminho ESTÁVEL derivado da localização
    # do pacote (config.py vive em <repo>/src/wisprflow/config.py, então parents[2]
    # é a raiz do repo), independente do cwd. O check de pyproject.toml garante que
    # parents[2] é mesmo a raiz do projeto — e não, p.ex., um diretório acima de
    # site-packages que por acaso tenha um 'dataset'. Não vale para o build congelado
    # (o pacote fica dentro do bundle do PyInstaller, não no repo).
    if not getattr(sys, "frozen", False):
        root = Path(__file__).resolve().parents[2]
        if (root / "pyproject.toml").exists() and (root / "dataset").exists():
            return root / "dataset"
    # ./dataset no diretório atual: build congelado (sem o passo acima) ou escolha
    # explícita por execução.
    local = Path.cwd() / "dataset"
    if local.exists():
        return local
    from platformdirs import user_data_dir

    return Path(user_data_dir("wisprflow", "wisprflow"))


DATA_DIR = _resolve_data_dir()

# Os arquivos sob DATA_DIR são do ``wisprflow.datadir.DataDir()``, que relê DATA_DIR a
# cada uso. Os dois atalhos abaixo são legados, fixados na importação (não seguem um
# DATA_DIR trocado depois, como nos testes); restam só para ``model.py`` e
# ``bench/latency_report.py``.
METADATA_FILE = DATA_DIR / "metadata.jsonl"
ADAPTER_DIR = DATA_DIR / "adapter"

# ---------------------------------------------------------------------------
# Seleção de dispositivo (CUDA → XPU → MPS → CPU)
# ---------------------------------------------------------------------------


def get_device() -> str:
    """Retorna o melhor dispositivo disponível.

    Ordem de preferência: NVIDIA (cuda) → Intel Arc/oneAPI (xpu) →
    Apple Metal (mps) → CPU. Force CPU com WISPRFLOW_FORCE_CPU=1.
    """
    if os.getenv("WISPRFLOW_FORCE_CPU") == "1":
        return "cpu"

    import torch

    if torch.cuda.is_available():
        return "cuda"
    if hasattr(torch, "xpu") and torch.xpu.is_available():
        return "xpu"
    mps = getattr(torch.backends, "mps", None)
    if mps is not None and mps.is_available():
        return "mps"
    return "cpu"


def get_dtype(device: str):
    """float16 em GPUs discretas (cuda/xpu); float32 em mps/cpu.

    fp16 no MPS ainda é instável para várias operações do Whisper, então
    usamos float32 por segurança.
    """
    import torch

    return torch.float16 if device in ("cuda", "xpu") else torch.float32


def get_device_name(device: str) -> str:
    """Nome amigável do dispositivo para logs (ex.: nome da GPU)."""
    import torch

    try:
        if device == "cuda":
            return torch.cuda.get_device_name(0)
        if device == "xpu":
            return torch.xpu.get_device_name(0)
    except Exception:
        pass
    return device.upper()
