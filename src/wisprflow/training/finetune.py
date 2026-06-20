"""Fine-tuning adaptativo do Whisper com LoRA/PEFT.

Uso:
    wisprflow-train
    wisprflow-train --epochs 5 --batch-size 2

O adapter resultante vai para ``<DATA_DIR>/adapter/`` e é carregado
automaticamente pelo app na próxima inicialização.
"""

from __future__ import annotations

import os

os.environ.setdefault("HF_HUB_OFFLINE", "1")

import argparse
import json
from dataclasses import dataclass
from typing import Any

import numpy as np
import soundfile as sf
import torch
from datasets import Dataset
from jiwer import wer as compute_wer
from peft import LoraConfig, PeftModel, get_peft_model
from transformers import (
    AutoModelForSpeechSeq2Seq,
    AutoProcessor,
    Seq2SeqTrainer,
    Seq2SeqTrainingArguments,
)

from .. import config
from .selection import training_text

MIN_ENTRIES = 10


# ---------------------------------------------------------------------------
# Data collator
# ---------------------------------------------------------------------------


@dataclass
class _DataCollator:
    processor: Any
    decoder_start_token_id: int

    def __call__(self, features: list[dict[str, Any]]) -> dict[str, torch.Tensor]:
        input_features = [{"input_features": f["input_features"]} for f in features]
        batch = self.processor.feature_extractor.pad(input_features, return_tensors="pt")

        label_features = [{"input_ids": f["labels"]} for f in features]
        labels_batch = self.processor.tokenizer.pad(label_features, return_tensors="pt")
        labels = labels_batch["input_ids"].masked_fill(labels_batch.attention_mask.ne(1), -100)
        # Remove o decoder_start_token se vier pré-pendido
        if (labels[:, 0] == self.decoder_start_token_id).all().cpu().item():
            labels = labels[:, 1:]

        batch["labels"] = labels
        return batch


# ---------------------------------------------------------------------------
# Dataset
# ---------------------------------------------------------------------------


def _load_dataset(hard_only: bool = True) -> Dataset:
    metadata_file = config.METADATA_FILE
    if not metadata_file.exists():
        raise FileNotFoundError(f"metadata.jsonl não encontrado em {config.DATA_DIR}")

    records = []
    with open(metadata_file, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            entry = json.loads(line)
            # Pares verificados por humano: leitura guiada OU ditado livre
            # corrigido no Histórico (ambos têm ground_truth).
            text = training_text(entry, hard_only=hard_only)
            if not text:
                continue
            rel = entry.get("audio")
            if not rel:
                continue
            audio_path = config.DATA_DIR / rel
            if not audio_path.exists():
                continue
            records.append({"audio_path": str(audio_path), "text": text})

    if len(records) < MIN_ENTRIES:
        raise ValueError(
            f"Apenas {len(records)} entradas válidas (mínimo: {MIN_ENTRIES}). "
            "Faça sessões de leitura guiada ou corrija transcrições no Histórico antes de treinar."
        )

    print(f"Dataset: {len(records)} entradas carregadas.")
    return Dataset.from_list(records)


def _prepare_features(batch: dict, processor) -> dict:
    audio, sr = sf.read(batch["audio_path"])
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    audio = audio.astype(np.float32)

    if sr != config.SAMPLE_RATE:
        import librosa

        audio = librosa.resample(audio, orig_sr=sr, target_sr=config.SAMPLE_RATE)

    inputs = processor(audio, sampling_rate=config.SAMPLE_RATE)
    batch["input_features"] = inputs.input_features[0]
    batch["labels"] = processor.tokenizer(batch["text"]).input_ids
    return batch


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def _make_compute_metrics(processor):
    def compute_metrics(pred):
        pred_ids = pred.predictions
        label_ids = pred.label_ids

        if isinstance(pred_ids, tuple):
            pred_ids = pred_ids[0]
        if pred_ids.ndim == 3:
            pred_ids = np.argmax(pred_ids, axis=-1)

        label_ids = label_ids.copy()
        label_ids[label_ids == -100] = processor.tokenizer.pad_token_id

        pred_str = processor.batch_decode(pred_ids, skip_special_tokens=True)
        label_str = processor.batch_decode(label_ids, skip_special_tokens=True)

        return {"wer": compute_wer(label_str, pred_str)}

    return compute_metrics


# ---------------------------------------------------------------------------
# Fine-tuning principal
# ---------------------------------------------------------------------------


def run_finetune(epochs: int = 3, batch_size: int = 4):
    print("=" * 50)
    print("  Fine-tuning Adaptativo Whisper + LoRA")
    print("=" * 50 + "\n")

    device = config.get_device()
    # Treino em fp32; a precisão mista é controlada pelo Trainer via fp16=(cuda),
    # que faz AMP sobre pesos fp32. Carregar pesos fp16 fora do caminho de AMP
    # (como ocorreria em XPU, onde get_dtype retorna float16) causa instabilidade
    # numérica no treino.
    dtype = torch.float32
    adapter_dir = config.ADAPTER_DIR

    print(f"Dispositivo: {device}")
    print("Carregando modelo base...", flush=True)

    try:
        processor = AutoProcessor.from_pretrained(config.MODEL_ID)
        model = AutoModelForSpeechSeq2Seq.from_pretrained(config.MODEL_ID, dtype=dtype)
    except Exception:
        os.environ["HF_HUB_OFFLINE"] = "0"
        print("Cache não encontrado, baixando modelo...", flush=True)
        processor = AutoProcessor.from_pretrained(config.MODEL_ID)
        model = AutoModelForSpeechSeq2Seq.from_pretrained(config.MODEL_ID, dtype=dtype)

    model = model.to(device)

    # Configurações necessárias para fine-tuning
    model.config.forced_decoder_ids = None
    model.config.suppress_tokens = []
    model.config.use_cache = False
    processor.tokenizer.set_prefix_tokens(language="portuguese", task="transcribe")

    # Aplica LoRA (ou continua treinando adapter existente)
    if (adapter_dir / "adapter_config.json").exists():
        print("Carregando adapter existente para continuar treinamento...", flush=True)
        model = PeftModel.from_pretrained(model, str(adapter_dir), is_trainable=True)
    else:
        lora_config = LoraConfig(
            r=8,
            lora_alpha=32,
            target_modules=["q_proj", "v_proj"],
            lora_dropout=0.05,
            bias="none",
        )
        model = get_peft_model(model, lora_config)

    model.print_trainable_parameters()

    # Prepara dataset
    print("\nPreparando dataset...", flush=True)
    raw = _load_dataset(hard_only=True)
    dataset = raw.map(
        lambda b: _prepare_features(b, processor),
        remove_columns=["audio_path", "text"],
    )

    if len(dataset) >= 20:
        split = dataset.train_test_split(test_size=0.1, seed=42)
        train_ds, eval_ds = split["train"], split["test"]
    else:
        train_ds = eval_ds = dataset

    print(f"Treino: {len(train_ds)} | Validação: {len(eval_ds)}\n")

    collator = _DataCollator(
        processor=processor,
        decoder_start_token_id=model.config.decoder_start_token_id,
    )

    adapter_dir.mkdir(parents=True, exist_ok=True)
    training_args = Seq2SeqTrainingArguments(
        output_dir=str(adapter_dir),
        per_device_train_batch_size=batch_size,
        per_device_eval_batch_size=batch_size,
        gradient_accumulation_steps=2,
        learning_rate=1e-3,
        warmup_steps=max(5, len(train_ds) // 4),
        num_train_epochs=epochs,
        eval_strategy="epoch",
        save_strategy="epoch",
        load_best_model_at_end=True,
        metric_for_best_model="wer",
        greater_is_better=False,
        fp16=(device == "cuda"),
        predict_with_generate=True,
        generation_max_length=225,
        logging_steps=5,
        report_to="none",
        push_to_hub=False,
    )

    trainer = Seq2SeqTrainer(
        model=model,
        args=training_args,
        train_dataset=train_ds,
        eval_dataset=eval_ds,
        data_collator=collator,
        compute_metrics=_make_compute_metrics(processor),
        processing_class=processor.feature_extractor,
    )

    print("Iniciando treinamento...\n", flush=True)
    trainer.train()

    # Salva apenas o adapter LoRA (não o modelo completo ~1.5 GB)
    model.save_pretrained(str(adapter_dir))
    print(f"\nAdapter salvo em: {adapter_dir}")
    print("Reinicie o Wisprflow para usar o modelo personalizado.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Fine-tuning adaptativo Whisper + LoRA")
    parser.add_argument("--epochs", type=int, default=3, help="Épocas de treinamento")
    parser.add_argument("--batch-size", type=int, default=4, help="Tamanho do batch")
    args = parser.parse_args()
    run_finetune(epochs=args.epochs, batch_size=args.batch_size)


if __name__ == "__main__":
    main()
