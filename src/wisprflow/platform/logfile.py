"""Redireciona stdout/stderr para um arquivo de log quando empacotado.

Executáveis gerados pelo PyInstaller com ``console=False`` engolem os ``print``;
nesse caso (``sys.frozen``) escrevemos num arquivo de log no diretório padrão do
SO. Rodando normalmente (a partir do Python), não fazemos nada.
"""

from __future__ import annotations

import sys
from pathlib import Path


def setup_logging(app_name: str = "wisprflow") -> Path | None:
    """Quando ``frozen``, envia stdout/stderr para ``<log-dir>/<app>.log``.

    Retorna o caminho do log, ou ``None`` quando rodando fora de um executável.
    """
    if not getattr(sys, "frozen", False):
        return None

    from platformdirs import user_log_dir

    log_dir = Path(user_log_dir(app_name, app_name))
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{app_name}.log"

    handle = open(log_path, "a", encoding="utf-8", buffering=1)
    sys.stdout = handle
    sys.stderr = handle
    return log_path
