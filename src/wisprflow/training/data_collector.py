"""Coleta e armazena pares (áudio, transcrição) para fine-tuning adaptativo."""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from .. import config


class DataCollector:
    def __init__(self, dataset_dir: str | Path | None = None):
        self.dataset_dir = Path(dataset_dir) if dataset_dir is not None else config.DATA_DIR
        self.audio_dir = self.dataset_dir / "audio"
        self.metadata_file = self.dataset_dir / "metadata.jsonl"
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
    ) -> str:
        """Salva par (áudio, texto) e retorna o ID do registro."""
        entry_id = f"{int(time.time() * 1000)}"
        audio_path = self.audio_dir / f"{entry_id}.wav"

        sf.write(str(audio_path), audio.astype(np.float32), sample_rate)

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

        with open(self.metadata_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(meta, ensure_ascii=False) + "\n")

        return entry_id

    def load_all(self) -> list:
        if not self.metadata_file.exists():
            return []
        entries = []
        with open(self.metadata_file, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    entries.append(json.loads(line))
        return entries

    def count(self) -> dict:
        all_entries = self.load_all()
        return {
            "total": len(all_entries),
            "free": sum(1 for e in all_entries if e.get("source") == "free"),
            "read_aloud": sum(1 for e in all_entries if e.get("source") == "read_aloud"),
        }
