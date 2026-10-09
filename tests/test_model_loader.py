"""Testes do carregador único de modelos HF (``wisprflow.model.load_pretrained``).

O Hub e os pesos são externos de verdade: aqui ``torch``/``transformers``/``peft`` são
módulos falsos e o "cache" é um conjunto em memória — nada é baixado. O
``from_pretrained`` falso segue a regra do transformers real: fora do cache, só baixa se
a CONSTANTE de modo offline do ``huggingface_hub`` estiver desligada
(``is_offline_mode()`` lê a constante fixada na importação, não o ``os.environ``).
"""

import os
import sys
import time
import types

import huggingface_hub
import huggingface_hub.constants as hf_constants
import pytest

from wisprflow import config, model, polish, polish_local
from wisprflow.load_progress import LoadProgress


class FakeHub:
    """Cache local + rede falsos; registra cada busca com o modo offline em vigor."""

    def __init__(self):
        self.cached: set[str] = set()
        self.network = True
        self.fetches: list[tuple[str, bool]] = []  # (model_id, offline?) de cada busca
        self.snapshots: list[dict] = []

    def fetch(self, model_id):
        offline = hf_constants.HF_HUB_OFFLINE
        self.fetches.append((model_id, offline))
        if model_id in self.cached:
            return
        if offline:
            raise OSError(f"{model_id} fora do cache e modo offline ligado")
        if not self.network:
            raise OSError("sem rede")
        self.cached.add(model_id)

    def snapshot_download(self, repo_id, allow_patterns=None, tqdm_class=None, **kw):
        self.snapshots.append(
            {
                "repo_id": repo_id,
                "allow_patterns": allow_patterns,
                "offline": hf_constants.HF_HUB_OFFLINE,
            }
        )
        if tqdm_class is not None:
            with tqdm_class(unit="B", total=100) as bar:
                bar.update(100)
        self.fetch(repo_id)


class FakeModel:
    def __init__(self, kind, model_id, dtype):
        self.kind, self.model_id, self.dtype = kind, model_id, dtype
        self.evaluated = False
        self.device = None

    def eval(self):
        self.evaluated = True
        return self

    def to(self, device):
        self.device = device
        return self


def _auto(hub, kind, make):
    class Auto:
        @classmethod
        def from_pretrained(cls, model_id, **kw):
            hub.fetch(model_id)
            return make(kind, model_id, **kw)

    Auto.__name__ = kind
    return Auto


def _preprocessor(kind, model_id):
    return types.SimpleNamespace(kind=kind, model_id=model_id)


def _model(kind, model_id, dtype=None):
    return FakeModel(kind, model_id, dtype)


@pytest.fixture
def hub(monkeypatch):
    """Processo do app: hub já importado com HF_HUB_OFFLINE=1, cache vazio, rede ok."""
    hub = FakeHub()
    torch = types.ModuleType("torch")
    torch.float16, torch.float32 = "fp16", "fp32"
    tf = types.ModuleType("transformers")
    tf.AutoProcessor = _auto(hub, "AutoProcessor", _preprocessor)
    tf.AutoTokenizer = _auto(hub, "AutoTokenizer", _preprocessor)
    tf.AutoModelForSpeechSeq2Seq = _auto(hub, "AutoModelForSpeechSeq2Seq", _model)
    tf.AutoModelForCausalLM = _auto(hub, "AutoModelForCausalLM", _model)
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "transformers", tf)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", hub.snapshot_download)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr(hf_constants, "HF_HUB_OFFLINE", True)
    monkeypatch.setenv("WISPRFLOW_FORCE_CPU", "1")
    return hub


@pytest.fixture
def peft(monkeypatch):
    fake = types.ModuleType("peft")

    class PeftModel:
        def __init__(self, base, path):
            self.base, self.path = base, path

        @classmethod
        def from_pretrained(cls, base, path):
            return cls(base, path)

    fake.PeftModel = PeftModel
    monkeypatch.setitem(sys.modules, "peft", fake)
    return fake


def _offline_restaurado() -> bool:
    return hf_constants.HF_HUB_OFFLINE is True and os.environ.get("HF_HUB_OFFLINE") == "1"


def _com_adapter(tmp_path):
    (tmp_path / "adapter_config.json").write_text("{}", encoding="utf-8")
    return tmp_path


# --- cache primeiro; download com a rede ligada só durante a busca ----------------------


def test_cache_quente_carrega_sem_ligar_a_rede(hub):
    hub.cached.add("Org/LLM")
    loaded = model.load_pretrained("Org/LLM", "causal-lm", device="cpu")
    assert loaded.preprocessor.kind == "AutoTokenizer"
    assert loaded.model.kind == "AutoModelForCausalLM"
    assert loaded.model.dtype == "fp32"  # config.get_dtype("cpu")
    assert loaded.model.evaluated and loaded.model.device == "cpu"
    assert loaded.device == "cpu" and loaded.adapter is False
    assert hub.fetches and all(offline for _, offline in hub.fetches)
    assert hub.snapshots == []


def test_dtype_explicito_vale_sobre_o_do_dispositivo(hub):
    # O treino carrega em fp32 mesmo onde a inferência usaria float16 (XPU/CUDA).
    hub.cached.add("Org/LLM")
    loaded = model.load_pretrained("Org/LLM", "causal-lm", device="cpu", dtype="fp32-treino")
    assert loaded.model.dtype == "fp32-treino"


def test_llm_fora_do_cache_baixa_com_a_rede_ligada_e_volta_ao_offline(hub):
    loaded = model.load_pretrained("Org/LLM", "causal-lm")
    assert loaded.model.model_id == "Org/LLM" and loaded.device == "cpu"
    assert ("Org/LLM", False) in hub.fetches  # a busca que baixou viu a rede ligada
    assert hub.snapshots == []  # sem ``files``: o from_pretrained busca o que precisar
    assert _offline_restaurado()


def test_download_que_falha_lanca_e_volta_ao_offline(hub):
    hub.network = False
    with pytest.raises(OSError, match="sem rede"):
        model.load_pretrained("Org/LLM", "causal-lm", device="cpu")
    assert _offline_restaurado()


def test_tipo_desconhecido_falha_antes_de_carregar(hub):
    with pytest.raises(ValueError):
        model.load_pretrained("Org/X", "vision")
    assert hub.fetches == []


# --- Whisper: só os arquivos de inferência, com progresso do download -------------------


def test_whisper_fora_do_cache_baixa_so_os_arquivos_de_inferencia(hub, tmp_path):
    out = []
    progress = LoadProgress(out.append, min_interval=0)
    processor, mdl, device = model.load_model(adapter_dir=tmp_path, progress=progress)
    assert hub.snapshots == [
        {"repo_id": config.MODEL_ID, "allow_patterns": model.MODEL_FILES, "offline": False}
    ]
    assert processor.kind == "AutoProcessor" and mdl.kind == "AutoModelForSpeechSeq2Seq"
    assert device == "cpu" and mdl.device == "cpu"
    assert any(p["phase"] == "download" and p.get("bytes_total") == 100 for p in out)
    assert [p["stage"] for p in out][-1] == "device"  # pronto, sem adapter
    assert _offline_restaurado()


def test_cache_quebrado_mesmo_apos_o_download_lanca_sem_baixar_de_novo(hub, monkeypatch):
    tf = sys.modules["transformers"]

    def corrompido(cls, model_id, **kw):
        raise OSError("model.safetensors corrompido")

    monkeypatch.setattr(tf.AutoModelForSpeechSeq2Seq, "from_pretrained", classmethod(corrompido))
    with pytest.raises(OSError, match="corrompido"):
        model.load_model(device="cpu")
    assert len(hub.snapshots) == 1
    assert _offline_restaurado()


# --- adapter PEFT: o chamador sabe se entrou, sem olhar o nome da classe ----------------


def test_adapter_aplicado_e_informado(hub, peft, tmp_path):
    hub.cached.add(config.MODEL_ID)
    loaded = model.load_model(adapter_dir=_com_adapter(tmp_path), device="cpu")
    assert loaded.adapter is True
    assert isinstance(loaded.model, peft.PeftModel)
    assert loaded.model.base.device == "cpu"  # adapter por cima do base já no device


def test_adapter_que_nao_carrega_segue_com_o_modelo_base(hub, peft, monkeypatch, tmp_path):
    hub.cached.add(config.MODEL_ID)

    def quebra(base, path):
        raise ValueError("adapter de outro modelo")

    monkeypatch.setattr(peft.PeftModel, "from_pretrained", staticmethod(quebra))
    loaded = model.load_model(adapter_dir=_com_adapter(tmp_path), device="cpu")
    assert loaded.adapter is False
    assert isinstance(loaded.model, FakeModel)


def test_sem_adapter_no_diretorio(hub, tmp_path):
    hub.cached.add(config.MODEL_ID)
    assert model.load_model(adapter_dir=tmp_path, device="cpu").adapter is False


# --- polimento embarcado: mesmo carregador ----------------------------------------------


def _espera(cond, segundos=5.0):
    fim = time.monotonic() + segundos
    while not cond() and time.monotonic() < fim:
        time.sleep(0.01)
    return cond()


def test_pre_carga_do_embarcado_baixa_na_primeira_tentativa(hub, monkeypatch):
    """Antes, só o env mudava: o hub seguia offline e o download falhava a cada 60 s."""
    monkeypatch.setattr(polish_local, "_state", {})
    monkeypatch.setattr(polish_local, "_preloading", set())
    monkeypatch.setattr(polish_local, "_preload_failures", {})
    assert polish_local.preload(polish.provider_for("embedded", model="Org/LLM")) is True
    assert _espera(lambda: "Org/LLM" not in polish_local._preloading)
    assert polish_local.is_loaded("Org/LLM")
    assert polish_local._preload_failures == {}
    assert ("Org/LLM", False) in hub.fetches
    assert _offline_restaurado()
    tokenizer, mdl, device = polish_local._load("Org/LLM")  # já em memória: nada novo
    assert tokenizer.kind == "AutoTokenizer" and mdl.kind == "AutoModelForCausalLM"
    assert device == "cpu" and mdl.device == "cpu"
