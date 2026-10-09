"""Testes da detecção de cache e do modo online temporário (sem baixar nada)."""

import os

import huggingface_hub
import huggingface_hub.constants as hf_constants
import pytest

from wisprflow import model


def test_is_model_cached_exige_todos_os_arquivos(monkeypatch):
    presentes = {"config.json", "preprocessor_config.json", "tokenizer_config.json"}

    def fake(repo_id, filename, **kw):
        return f"/cache/{filename}" if filename in presentes else None

    monkeypatch.setattr(huggingface_hub, "try_to_load_from_cache", fake)
    assert model.is_model_cached("x/y") is False  # falta model.safetensors
    presentes.add("model.safetensors")
    assert model.is_model_cached("x/y") is True


def test_online_liga_rede_e_restaura(monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr(hf_constants, "HF_HUB_OFFLINE", True)
    with model._online():
        # a constante lida pelo hub precisa mudar — só o env não basta
        assert hf_constants.is_offline_mode() is False
        assert os.environ["HF_HUB_OFFLINE"] == "0"
    assert hf_constants.HF_HUB_OFFLINE is True
    assert os.environ["HF_HUB_OFFLINE"] == "1"


def test_online_restaura_mesmo_quando_o_download_falha(monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr(hf_constants, "HF_HUB_OFFLINE", True)
    with pytest.raises(OSError), model._online():
        raise OSError("queda de rede")
    assert hf_constants.HF_HUB_OFFLINE is True
    assert os.environ["HF_HUB_OFFLINE"] == "1"


def test_online_sobreposto_so_volta_ao_offline_quando_o_ultimo_sai(monkeypatch):
    """Dois downloads em threads distintas: o 1º a terminar não desliga a rede do outro."""
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr(hf_constants, "HF_HUB_OFFLINE", True)
    a, b = model._online(), model._online()
    a.__enter__()
    b.__enter__()
    a.__exit__(None, None, None)
    assert hf_constants.is_offline_mode() is False  # o outro download segue online
    b.__exit__(None, None, None)
    assert hf_constants.HF_HUB_OFFLINE is True
    assert os.environ["HF_HUB_OFFLINE"] == "1"


def test_model_files_nao_baixa_sobras_de_treino():
    from fnmatch import fnmatch

    def baixa(name):
        return any(fnmatch(name, p) for p in model.MODEL_FILES)

    assert baixa("model.safetensors") and baixa("config.json") and baixa("merges.txt")
    assert not baixa("model_1.safetensors")
    assert not baixa("optimizer.bin")
