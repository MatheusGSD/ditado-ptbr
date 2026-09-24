"""Alvos dos testes de concorrência entre processos (``tests/test_storage.py``).

Ficam num módulo próprio porque o ``multiprocessing`` com ``spawn`` reimporta a função
no processo filho. O pytest não coleta este arquivo (o nome não começa com ``test_``).
"""

import numpy as np

from wisprflow import storage

AUDIO = np.zeros(160, dtype=np.float32)


def hold_lock(data_dir, locked, release):
    """Segura o lock do histórico até o processo pai liberar."""
    with storage.HistoryStore(data_dir).locked():
        locked.set()
        release.wait(30)


def append_many(data_dir, n, prefix, started=None, progress=None, fixed_time=None):
    """Acrescenta ``n`` ditados com áudio; avisa no 1º (``started``) e no 10º (``progress``)."""
    if fixed_time is not None:  # todos os IDs no mesmo milissegundo
        storage.time.time = lambda: fixed_time
    store = storage.HistoryStore(data_dir, timeout=30)
    for i in range(n):
        store.append({"transcription": f"{prefix}-{i}", "source": "free"}, audio=AUDIO)
        if i == 0 and started is not None:
            started.set()
        if i == 9 and progress is not None:
            progress.set()


def save_settings_many(data_dir, key, n):
    """Grava ``key`` = 1..n no settings.json de ``data_dir`` (a bandeja e a janela, na A4)."""
    from pathlib import Path

    from wisprflow import settings

    settings.SETTINGS_FILE = Path(data_dir) / "settings.json"
    settings.SETTINGS_LOCK = Path(data_dir) / "settings.lock"
    for i in range(n):
        settings.save_settings({key: i + 1})
