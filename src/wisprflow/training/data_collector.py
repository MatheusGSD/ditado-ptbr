"""Coleta e armazena pares (áudio, transcrição) para fine-tuning adaptativo.

Grava pelo ``wisprflow.storage``: lock entre a bandeja e a janela, WAV e linha do
mesmo ditado juntos, IDs sem colisão entre processos.
"""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from .. import config, storage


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
        text: str,
        source: str = "free",  # "free" | "read_aloud"
        ground_truth: str | None = None,  # apenas em read_aloud
        wer: float | None = None,
        polished: str | None = None,  # saída do polimento por LLM (flywheel)
        latency: dict | None = None,  # medição por estágio do ditado (ver app._process_audio)
        sample_rate: int = config.SAMPLE_RATE,
        *,
        final_text: str | None = None,  # o que foi para a colagem (A2), sem o espaço de emenda
        paste_payload: str | None = None,  # texto exato colado, quando difere do final
        delivery: dict | None = None,  # estado da colagem (storage.delivery_record)
        model_info: dict | None = None,  # ASR/dispositivo/adapter + modo e desfecho do polish
        timeout: float | None = None,  # espera máxima pelo lock do histórico
    ) -> str:
        """Salva par (áudio, texto) e retorna o ID do registro."""
        entry_id = storage.new_entry_id()
        meta = {
            "id": entry_id,
            "audio": f"audio/{entry_id}.wav",
            "transcription": text,
            "source": source,
            "timestamp": time.time(),
        }
        if ground_truth is not None:
            meta["ground_truth"] = ground_truth
        if wer is not None:
            meta["wer"] = wer
        # Texto polido pelo LLM (par áudio→polido para destilação futura). NÃO é
        # ground_truth (não-verificado por humano), só captura — ver training/selection.py.
        if polished is not None:
            meta["polished"] = polished
        # Latência por estágio (segundos): total/queue/transcribe/polish/paste/audio_s.
        # Telemetria do ditado — leitores do JSONL usam .get(), campo opcional é seguro.
        if latency is not None:
            meta["latency"] = dict(latency)
        # Resultado entregue (A2): recuperável se a colagem falhar. Não é rótulo de treino —
        # final_text inclui dicionário/snippet/comandos; o treino segue em selection.py.
        if final_text is not None:
            meta["final_text"] = final_text
        if paste_payload is not None and paste_payload != final_text:
            meta["paste_payload"] = paste_payload
        if delivery is not None:
            meta["delivery"] = dict(delivery)
        if model_info is not None:
            meta["model_info"] = dict(model_info)

        self.store.append(meta, audio=audio, sample_rate=sample_rate, timeout=timeout)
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
            "free": sum(1 for e in all_entries if e.get("source") == "free"),
            "read_aloud": sum(1 for e in all_entries if e.get("source") == "read_aloud"),
        }
