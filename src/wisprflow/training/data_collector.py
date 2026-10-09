"""Coleta e armazena pares (áudio, transcrição) para fine-tuning adaptativo.

Grava pelo ``wisprflow.storage``: lock entre a bandeja e a janela, WAV e linha do
mesmo ditado juntos, IDs sem colisão entre processos. Os campos de cada entrada do
histórico (e a ordem deles no ``metadata.jsonl``) vêm do ``wisprflow.history``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import numpy as np

from .. import config, history, storage


class DataCollector:
    def __init__(self, dataset_dir: str | Path | None = None):
        self.store = storage.HistoryStore(dataset_dir)
        self.dataset_dir = self.store.data_dir
        self.audio_dir = self.store.audio_dir
        self.metadata_file = self.store.metadata_file
        self.audio_dir.mkdir(parents=True, exist_ok=True)

    def save(
        self,
        audio: np.ndarray,
        fields: Mapping,
        *,
        sample_rate: int = config.SAMPLE_RATE,
        timeout: float | None = None,  # espera máxima pelo lock do histórico
    ) -> str:
        """Salva uma entrada nova com o áudio dela e devolve o ID.

        ``fields`` vem do ``history`` (``Dictation.entry`` ou ``guided_reading_entry``),
        já na ordem do ``metadata.jsonl``; aqui só entram o ID e o caminho do áudio, na
        frente.
        """
        entry_id = storage.new_entry_id()
        entry = {"id": entry_id, "audio": f"audio/{entry_id}.wav", **fields}
        self.store.append(entry, audio=audio, sample_rate=sample_rate, timeout=timeout)
        return entry_id

    def update(self, entry_id: str, fields: dict) -> dict:
        """Mescla ``fields`` num ditado já salvo (ex.: o resultado da colagem)."""
        return self.store.update(entry_id, fields)

    def load_all(self) -> list:
        return self.store.snapshot().entries

    def count(self) -> dict:
        all_entries = self.load_all()
        return {
            "total": len(all_entries),
            "free": sum(1 for e in all_entries if e.get("source") == history.SOURCE_DICTATION),
            "read_aloud": sum(1 for e in all_entries if history.is_guided_reading(e)),
        }
