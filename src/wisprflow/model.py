"""Carregamento e inferência do modelo Whisper.

Módulo compartilhado pelo app de ditado (`wisprflow.app`) e pelo pipeline de
treino (`wisprflow.training`), eliminando a rotina de carregamento duplicada.
"""

from __future__ import annotations

import os

os.environ.setdefault("HF_HUB_OFFLINE", "1")  # evita rate-limit (429) usando o cache

from pathlib import Path

import numpy as np

from . import config


def load_model(adapter_dir: str | Path | None = None, device: str | None = None):
    """Carrega processor + modelo, com fallback online e adapter PEFT opcional.

    Tenta carregar do cache local (HF_HUB_OFFLINE=1); se não encontrar, baixa
    o modelo (~1.5 GB). Se houver um adapter LoRA em `adapter_dir`, ele é
    aplicado sobre o modelo base.

    Retorna ``(processor, model, device)``.
    """
    import torch  # noqa: F401  (garante torch carregado antes do transformers)
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

    if device is None:
        device = config.get_device()
    dtype = config.get_dtype(device)
    adapter_dir = Path(adapter_dir) if adapter_dir is not None else config.ADAPTER_DIR

    def _from_pretrained():
        processor = AutoProcessor.from_pretrained(config.MODEL_ID)
        model = AutoModelForSpeechSeq2Seq.from_pretrained(config.MODEL_ID, dtype=dtype)
        return processor, model

    try:
        processor, model = _from_pretrained()
    except Exception:
        os.environ["HF_HUB_OFFLINE"] = "0"
        print("Cache não encontrado, baixando modelo (~1.5 GB)...", flush=True)
        processor, model = _from_pretrained()

    model.eval()
    model = model.to(device)

    if (adapter_dir / "adapter_config.json").exists():
        try:
            from peft import PeftModel

            model = PeftModel.from_pretrained(model, str(adapter_dir))
            print("Adapter pessoal carregado.", flush=True)
        except Exception as exc:
            print(f"Adapter encontrado mas não carregado: {exc}", flush=True)

    return processor, model, device


def transcribe(
    audio: np.ndarray,
    processor,
    model,
    device: str,
    *,
    min_duration_s: float | None = None,
    silence_rms: float | None = None,
) -> str | None:
    """Transcreve áudio (float32 mono 16 kHz) para texto.

    Retorna ``None`` se o áudio for mais curto que ``min_duration_s`` ou mais
    silencioso que ``silence_rms`` (ambos opcionais), ou se a transcrição for
    vazia. Os filtros só são aplicados quando os limiares são informados.
    """
    import torch

    if min_duration_s is not None and len(audio) < int(config.SAMPLE_RATE * min_duration_s):
        return None
    if silence_rms is not None and float(np.sqrt(np.mean(audio**2))) < silence_rms:
        return None

    # Whisper processa janelas de 30s. Para fala mais longa (push-to-talk longo), o
    # feature extractor truncaria em 30s SILENCIOSAMENTE — descartando o resto. Acima
    # de 30s usamos o algoritmo long-form sequencial (truncation=False + attention_mask
    # + return_timestamps=True), oficialmente suportado pelo distil-large-v3 e que roda
    # com o adapter PEFT (generate faz proxy ao modelo base). Áudio curto segue o caminho
    # rápido atual (sem timestamps) — zero regressão na maioria dos ditados.
    if len(audio) > config.SAMPLE_RATE * 30:
        print(
            f"Fala longa (~{len(audio) // config.SAMPLE_RATE}s): transcrição long-form.", flush=True
        )
        inputs = processor(
            audio,
            sampling_rate=config.SAMPLE_RATE,
            return_tensors="pt",
            truncation=False,
            padding="longest",
            return_attention_mask=True,
        )
        gen_kwargs = {
            "attention_mask": inputs.attention_mask.to(device),
            "return_timestamps": True,
        }
    else:
        inputs = processor(audio, sampling_rate=config.SAMPLE_RATE, return_tensors="pt")
        gen_kwargs = {}

    input_features = inputs.input_features.to(device, dtype=model.dtype)
    with torch.no_grad():
        generated_ids = model.generate(
            input_features,
            language="portuguese",
            task="transcribe",
            **gen_kwargs,
        )
    text = processor.batch_decode(generated_ids, skip_special_tokens=True)[0].strip()
    return text or None


def warmup(processor, model, device: str) -> None:
    """Roda uma inferência dummy para compilar kernels da GPU antes do uso real.

    Sem isto, a primeira transcrição após iniciar o app fica lenta (compilação
    de kernels sob demanda, alocação e autotuning), em especial no XPU.
    """
    import torch

    print("Aquecendo o modelo (warmup)...", flush=True)
    try:
        t = np.linspace(0, 1, config.SAMPLE_RATE, endpoint=False, dtype=np.float32)
        dummy = (0.02 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)
        transcribe(dummy, processor, model, device)
        if device == "xpu":
            torch.xpu.synchronize()
        elif device == "cuda":
            torch.cuda.synchronize()
    except Exception as exc:
        print(f"Warmup falhou (seguindo mesmo assim): {exc}", flush=True)
