"""Carregamento e inferência do modelo Whisper.

Módulo compartilhado pelo app de ditado (`wisprflow.app`) e pelo pipeline de
treino (`wisprflow.training`), eliminando a rotina de carregamento duplicada.
"""

from __future__ import annotations

import os

os.environ.setdefault("HF_HUB_OFFLINE", "1")  # evita rate-limit (429) usando o cache

from contextlib import contextmanager
from pathlib import Path

import numpy as np

from . import config
from .load_progress import LoadProgress, make_tqdm

# Só o necessário para inferência. O repositório do modelo também traz sobras do
# treino do autor (``model_1.safetensors`` = professor large-v3, ~6 GB, e
# ``optimizer.bin``, ~1 GB) que o transformers nunca lê — baixar tudo triplicava
# o download da 1ª execução.
MODEL_FILES: list[str] = ["*.json", "*.txt", "model.safetensors"]
_REQUIRED_FILES = (
    "config.json",
    "preprocessor_config.json",
    "tokenizer_config.json",
    "model.safetensors",
)


def is_model_cached(model_id: str | None = None) -> bool:
    """True se os arquivos essenciais do modelo já estão no cache do Hugging Face."""
    from huggingface_hub import try_to_load_from_cache

    model_id = model_id or config.MODEL_ID
    try:
        return all(
            isinstance(try_to_load_from_cache(model_id, name), str) for name in _REQUIRED_FILES
        )
    except Exception:
        return False


@contextmanager
def _online():
    """Liga o acesso à rede temporariamente (o módulo roda com HF_HUB_OFFLINE=1).

    O ``huggingface_hub`` lê a variável uma única vez, ao ser importado — mudar só
    ``os.environ`` depois não tem efeito. Por isso atualiza também a constante.
    """
    import huggingface_hub.constants as hf_constants

    prev_env = os.environ.get("HF_HUB_OFFLINE")
    prev_const = hf_constants.HF_HUB_OFFLINE
    os.environ["HF_HUB_OFFLINE"] = "0"
    hf_constants.HF_HUB_OFFLINE = False
    try:
        yield
    finally:
        hf_constants.HF_HUB_OFFLINE = prev_const
        if prev_env is None:
            os.environ.pop("HF_HUB_OFFLINE", None)
        else:
            os.environ["HF_HUB_OFFLINE"] = prev_env


def download_model(progress: LoadProgress | None = None, model_id: str | None = None) -> None:
    """Baixa (ou completa) o modelo no cache, reportando bytes ao ``progress``."""
    from huggingface_hub import snapshot_download

    print("Cache não encontrado, baixando modelo (~3 GB)...", flush=True)
    tqdm_class = make_tqdm(progress.download, unit="B") if progress else None
    with _online():
        snapshot_download(
            model_id or config.MODEL_ID, allow_patterns=MODEL_FILES, tqdm_class=tqdm_class
        )


@contextmanager
def _weights_progress(progress: LoadProgress | None):
    """Liga o loop "Loading weights" do transformers à barra de progresso.

    O transformers 5 itera os tensores com ``core_model_loading.tqdm`` sem expor
    um parâmetro para trocá-lo; substituímos o nome só durante o carregamento. Se
    a versão instalada não tiver esse ponto, a etapa apenas avança sem granulação.
    """
    try:
        import transformers.core_model_loading as cml
    except Exception:
        cml = None
    original = getattr(cml, "tqdm", None)
    if progress is None or original is None:
        yield
        return

    def on_update(done, total):
        if total:
            progress.stage_progress("weights", done / total)

    cml.tqdm = make_tqdm(on_update)
    try:
        yield
    finally:
        cml.tqdm = original


def load_model(
    adapter_dir: str | Path | None = None,
    device: str | None = None,
    progress: LoadProgress | None = None,
):
    """Carrega processor + modelo, com download na 1ª vez e adapter PEFT opcional.

    Carrega do cache local (HF_HUB_OFFLINE=1). Se o modelo ainda não estiver no
    cache — ou o cache estiver incompleto/corrompido — baixa só os arquivos de
    inferência (~3 GB) e tenta de novo. Se houver um adapter LoRA em
    ``adapter_dir``, ele é aplicado sobre o modelo base. ``progress`` (opcional)
    recebe o avanço do download e de cada etapa do carregamento.

    Retorna ``(processor, model, device)``.
    """

    def stage(name: str, frac: float = 0.0) -> None:
        if progress is not None:
            progress.stage_progress(name, frac)

    stage("libs")  # importar torch+transformers leva segundos no 1º uso
    import torch  # noqa: F401  (garante torch carregado antes do transformers)
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

    if device is None:
        device = config.get_device()
    dtype = config.get_dtype(device)
    adapter_dir = Path(adapter_dir) if adapter_dir is not None else config.ADAPTER_DIR

    def _from_pretrained():
        stage("processor")
        processor = AutoProcessor.from_pretrained(config.MODEL_ID)
        stage("weights")
        with _weights_progress(progress):
            model = AutoModelForSpeechSeq2Seq.from_pretrained(config.MODEL_ID, dtype=dtype)
        return processor, model

    downloaded = False
    if not is_model_cached():
        download_model(progress)
        downloaded = True
    try:
        processor, model = _from_pretrained()
    except Exception:
        if downloaded:
            raise
        download_model(progress)  # cache incompleto: completa o que faltar
        processor, model = _from_pretrained()

    stage("device")
    model.eval()
    model = model.to(device)

    if (adapter_dir / "adapter_config.json").exists():
        stage("adapter")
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
