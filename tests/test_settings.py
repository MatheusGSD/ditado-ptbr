"""Testes do store de settings e da validação de hotkey — só lógica pura.

Seguem a convenção do repo: nada de modelo, áudio ou GUI. A fixture ``data_dir``
(conftest) aponta o diretório de dados para uma pasta temporária — todos os arquivos.
"""

import json
import multiprocessing as mp

import pytest

import _storage_workers as workers
from wisprflow import settings
from wisprflow.platform import hotkey


def test_defaults_quando_sem_arquivo(data_dir):
    cfg = settings.load_settings()
    assert cfg == dict(settings.DEFAULTS)
    assert cfg["device"] == "auto"


def test_polish_defaults_e_round_trip(data_dir):
    cfg = settings.load_settings()
    assert cfg["polish_enabled"] is False  # offline por padrão
    assert cfg["openrouter_model"] == "google/gemini-3.1-flash-lite"  # default do bench
    assert cfg["openrouter_api_key"] == ""
    settings.save_settings({"polish_enabled": True, "openrouter_api_key": "k"})
    cfg2 = settings.load_settings()
    assert cfg2["polish_enabled"] is True
    assert cfg2["openrouter_api_key"] == "k"


def test_orb_e_vad_defaults_e_round_trip(data_dir):
    cfg = settings.load_settings()
    assert cfg["orb_enabled"] is True  # widget flutuante ligado por padrão
    assert cfg["orb_x"] is None and cfg["orb_y"] is None  # posição = centro-inferior
    assert cfg["vad_threshold"] == 0.5
    assert cfg["vad_min_silence_ms"] == 700
    assert cfg["vad_min_speech_ms"] == 250
    settings.save_settings({"orb_x": 120, "orb_y": 340, "vad_min_silence_ms": 900})
    cfg2 = settings.load_settings()
    assert (cfg2["orb_x"], cfg2["orb_y"]) == (120, 340)
    assert cfg2["vad_min_silence_ms"] == 900


def test_live_preview_default_e_round_trip(data_dir):
    assert settings.load_settings()["live_preview"] is True  # prévia ligada por padrão
    settings.save_settings({"live_preview": False})
    assert settings.load_settings()["live_preview"] is False


def test_save_load_round_trip(data_dir):
    settings.save_settings({"hotkey": "f9", "device": "cpu"})
    cfg = settings.load_settings()
    assert cfg["hotkey"] == "f9"
    assert cfg["device"] == "cpu"
    # chaves não tocadas mantêm o padrão
    assert cfg["microphone"] is None


def test_save_ignora_chaves_desconhecidas(data_dir):
    out = settings.save_settings({"lixo": 123, "device": "xpu"})
    assert "lixo" not in out
    assert out["device"] == "xpu"
    assert "lixo" not in settings.load_settings()


def test_load_tolera_json_corrompido(data_dir):
    (data_dir / "settings.json").write_text("{ não é json", encoding="utf-8")
    assert settings.load_settings() == dict(settings.DEFAULTS)


def test_effective_device(data_dir):
    assert settings.effective_device() is None  # "auto" → None (deixa get_device decidir)
    settings.save_settings({"device": "cuda"})
    assert settings.effective_device() == "cuda"


def test_is_valid_hotkey():
    assert hotkey.is_valid_hotkey("right ctrl")
    assert hotkey.is_valid_hotkey("RIGHT CTRL")  # normaliza caixa/espaços
    assert hotkey.is_valid_hotkey("f9")
    assert hotkey.is_valid_hotkey("a")  # caractere único
    assert hotkey.is_valid_hotkey("ctrl + shift")  # combinação de modificadores
    assert not hotkey.is_valid_hotkey("ctrl + a")  # combo só com modificadores ('a' não é)
    assert not hotkey.is_valid_hotkey("")
    assert not hotkey.is_valid_hotkey("ab")  # mais de um caractere e fora do mapa


# --- A4: só o que difere do padrão fica no arquivo; lock entre bandeja e janela ---


def test_arquivo_guarda_so_o_que_difere_do_padrao(data_dir):
    out = settings.save_settings({"polish_enabled": True, "device": "auto"})
    assert json.loads((data_dir / "settings.json").read_text(encoding="utf-8")) == {
        "polish_enabled": True
    }
    assert out == {**settings.DEFAULTS, "polish_enabled": True}  # devolve o efetivo


def test_valor_da_epoca_nao_congela_o_padrao(data_dir, monkeypatch):
    # Arquivo antigo gravava todas as chaves: um padrão novo nunca chegava ao usuário.
    antigo = dict(settings.DEFAULTS, hotkey="f9")
    (data_dir / "settings.json").write_text(json.dumps(antigo), encoding="utf-8")
    settings.save_settings({"orb_x": 10})  # qualquer gravação limpa os valores padrão
    assert json.loads((data_dir / "settings.json").read_text(encoding="utf-8")) == {
        "hotkey": "f9",
        "orb_x": 10,
    }
    monkeypatch.setitem(settings.DEFAULTS, "openrouter_model", "vendor/modelo-novo")
    assert settings.load_settings()["openrouter_model"] == "vendor/modelo-novo"


def test_voltar_ao_padrao_tira_a_chave_do_arquivo(data_dir):
    settings.save_settings({"live_preview": False})
    settings.save_settings({"live_preview": True})
    assert json.loads((data_dir / "settings.json").read_text(encoding="utf-8")) == {}


def test_arquivo_preso_nao_apaga_as_outras_escolhas(data_dir, monkeypatch):
    settings.save_settings({"hotkey": "f9"})

    def preso(*a, **k):
        raise PermissionError("em uso por outro programa")

    with monkeypatch.context() as m:
        m.setattr(settings, "_read_for_update", preso)
        with pytest.raises(PermissionError):
            settings.save_settings({"orb_x": 10})
    assert settings.load_settings()["hotkey"] == "f9"


def test_dois_processos_gravando_nao_perdem_mudancas(data_dir):
    ctx = mp.get_context("spawn")
    procs = [
        ctx.Process(target=workers.save_settings_many, args=(str(data_dir), key, 60))
        for key in ("orb_x", "orb_y")
    ]
    for proc in procs:
        proc.start()
    for proc in procs:
        proc.join(120)
    assert [proc.exitcode for proc in procs] == [0, 0]
    cfg = settings.load_settings()
    assert (cfg["orb_x"], cfg["orb_y"]) == (60, 60)  # nenhuma gravação apagou a outra
