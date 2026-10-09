"""Carregamento de modelos da Hugging Face e inferência do Whisper.

UM carregador (``load_pretrained``) para todo modelo HF do app — o Whisper do ditado
(``load_model``, também usado pelo treino e pelos benches) e o LLM do polimento
embarcado (``wisprflow.polish_local``): cache primeiro, download com a rede ligada só
durante a busca, progresso opcional, device/dtype do ``config`` e adapter PEFT.
"""

from __future__ import annotations

import os

os.environ.setdefault("HF_HUB_OFFLINE", "1")  # evita rate-limit (429) usando o cache

import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np

from . import config
from .datadir import DataDir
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

# Tipos de modelo que o carregador conhece → (pré-processador, modelo) do transformers.
ModelKind = Literal["speech-seq2seq", "causal-lm"]
_KINDS: dict[str, tuple[str, str]] = {
    "speech-seq2seq": ("AutoProcessor", "AutoModelForSpeechSeq2Seq"),  # Whisper (ASR)
    "causal-lm": ("AutoTokenizer", "AutoModelForCausalLM"),  # LLM do polimento embarcado
}


@dataclass(frozen=True)
class LoadedModel:
    """Modelo pronto para inferência: em ``eval()`` e já no ``device``.

    ``preprocessor`` é o ``AutoProcessor`` (Whisper) ou o ``AutoTokenizer`` (LLM);
    ``adapter`` diz se um adapter PEFT foi aplicado por cima do modelo base. Desempacota
    como ``(preprocessor, model, device)`` — a forma de sempre do ``load_model``.
    """

    preprocessor: Any
    model: Any
    device: str
    adapter: bool = False

    def __iter__(self) -> Iterator[Any]:
        return iter((self.preprocessor, self.model, self.device))


def is_model_cached(model_id: str | None = None) -> bool:
    """True se os arquivos essenciais do Whisper já estão no cache do Hugging Face.

    Só um aviso antecipado ("baixando" × "carregando"); quem decide se baixa é o
    ``load_pretrained``, tentando o cache de fato.
    """
    from huggingface_hub import try_to_load_from_cache

    model_id = model_id or config.MODEL_ID
    try:
        return all(
            isinstance(try_to_load_from_cache(model_id, name), str) for name in _REQUIRED_FILES
        )
    except Exception:
        return False


# Seções online abertas agora (downloads em threads distintas) e o estado a restaurar.
_online_lock = threading.Lock()
_online_depth = 0
_online_saved: tuple[str | None, bool] = (None, True)


@contextmanager
def _online():
    """Liga o acesso à rede temporariamente (o processo roda com HF_HUB_OFFLINE=1).

    O ``huggingface_hub`` lê a variável uma única vez, ao ser importado — mudar só
    ``os.environ`` depois não tem efeito. Por isso atualiza também a constante, e
    restaura as duas ao sair, mesmo em erro. Seções sobrepostas (um download em outra
    thread) dividem a mesma janela online: só a última a sair restaura o modo offline.
    """
    import huggingface_hub.constants as hf_constants

    global _online_depth, _online_saved
    with _online_lock:
        if _online_depth == 0:
            _online_saved = (os.environ.get("HF_HUB_OFFLINE"), hf_constants.HF_HUB_OFFLINE)
            os.environ["HF_HUB_OFFLINE"] = "0"
            hf_constants.HF_HUB_OFFLINE = False
        _online_depth += 1
    try:
        yield
    finally:
        with _online_lock:
            _online_depth -= 1
            if _online_depth == 0:
                prev_env, prev_const = _online_saved
                hf_constants.HF_HUB_OFFLINE = prev_const
                if prev_env is None:
                    os.environ.pop("HF_HUB_OFFLINE", None)
                else:
                    os.environ["HF_HUB_OFFLINE"] = prev_env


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


def load_pretrained(
    model_id: str,
    kind: ModelKind,
    *,
    device: str | None = None,
    progress: LoadProgress | None = None,
    files: Sequence[str] | None = None,
    adapter_dir: str | Path | None = None,
    dtype: Any = None,
) -> LoadedModel:
    """Carrega pré-processador + modelo da Hugging Face, pronto para inferência.

    Cache primeiro: o processo roda offline (``HF_HUB_OFFLINE=1``, contra rate-limit).
    Se o cache não basta (vazio, incompleto ou corrompido), baixa com a rede ligada só
    durante a busca e tenta UMA vez mais; se falhar de novo, lança. O modo offline
    volta ao sair, mesmo em erro. Com ``files``, o download é
    ``snapshot_download(allow_patterns=files)``, com bytes reportados ao ``progress``;
    sem, o próprio ``from_pretrained`` busca o que precisar (sem bytes no progresso).

    ``kind``: ``"speech-seq2seq"`` (Whisper) ou ``"causal-lm"`` (LLM). ``device``
    padrão = ``config.get_device()``; ``dtype`` padrão = ``config.get_dtype(device)`` (o
    treino pede ``torch.float32`` mesmo onde a inferência usa float16). Se
    ``adapter_dir`` tiver um ``adapter_config.json``, aplica o adapter PEFT por cima —
    falhar nisso só avisa e segue com o modelo base (``adapter=False``). ``progress``
    (opcional) recebe as etapas libs → processor → weights → device → adapter.
    """
    if kind not in _KINDS:
        raise ValueError(f"tipo de modelo desconhecido: {kind!r}")

    def stage(name: str, frac: float = 0.0) -> None:
        if progress is not None:
            progress.stage_progress(name, frac)

    stage("libs")  # importar torch+transformers leva segundos no 1º uso
    import torch  # noqa: F401  (garante torch carregado antes do transformers)
    import transformers

    preprocessor_name, model_name = _KINDS[kind]
    preprocessor_cls = getattr(transformers, preprocessor_name)
    model_cls = getattr(transformers, model_name)
    if device is None:
        device = config.get_device()
    if dtype is None:
        dtype = config.get_dtype(device)

    def from_pretrained():
        stage("processor")
        preprocessor = preprocessor_cls.from_pretrained(model_id)
        stage("weights")
        with _weights_progress(progress):
            model = model_cls.from_pretrained(model_id, dtype=dtype)
        return preprocessor, model

    try:
        preprocessor, model = from_pretrained()
    except Exception as exc:  # fora do cache (ou cache quebrado): baixa e tenta de novo
        print(f"{model_id} indisponível no cache ({type(exc).__name__}); baixando...", flush=True)
        if files is None:
            with _online():  # o from_pretrained baixa o que faltar
                preprocessor, model = from_pretrained()
        else:
            from huggingface_hub import snapshot_download

            tqdm_class = make_tqdm(progress.download, unit="B") if progress else None
            with _online():
                snapshot_download(model_id, allow_patterns=list(files), tqdm_class=tqdm_class)
            preprocessor, model = from_pretrained()

    stage("device")
    model.eval()
    model = model.to(device)

    adapter = False
    if adapter_dir is not None and (Path(adapter_dir) / "adapter_config.json").exists():
        stage("adapter")
        try:
            from peft import PeftModel

            model = PeftModel.from_pretrained(model, str(adapter_dir))
            adapter = True
            print("Adapter pessoal carregado.", flush=True)
        except Exception as exc:
            print(f"Adapter encontrado mas não carregado: {exc}", flush=True)

    return LoadedModel(preprocessor, model, device, adapter)


def load_model(
    adapter_dir: str | Path | None = None,
    device: str | None = None,
    progress: LoadProgress | None = None,
) -> LoadedModel:
    """Carrega o Whisper (``config.MODEL_ID``) via ``load_pretrained``.

    Na 1ª vez baixa só os arquivos de inferência (``MODEL_FILES``, ~3 GB). Aplica o
    adapter LoRA pessoal de ``adapter_dir`` (padrão ``DataDir().adapter_dir``), se houver.
    Desempacota como ``(processor, model, device)``; ``.adapter`` diz se o adapter entrou.
    """
    return load_pretrained(
        config.MODEL_ID,
        "speech-seq2seq",
        device=device,
        progress=progress,
        files=MODEL_FILES,
        adapter_dir=adapter_dir if adapter_dir is not None else DataDir().adapter_dir,
    )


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
