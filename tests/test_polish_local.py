"""Testes do polimento EMBARCADO (wisprflow.polish_local) — sem baixar modelo.

Foco na garantia que importa: nunca trava o ditado (qualquer falha → texto cru) e o
guard que evita carregar o modelo à toa. A geração real (transformers) é validada ao
vivo, não em teste — mesma política do Whisper (sem download de modelo nos testes).
"""

import threading
import time

import pytest

from wisprflow import polish_local


def test_embedded_vazio_nao_carrega(monkeypatch):
    chamadas = {"n": 0}

    def fake_load(model):
        chamadas["n"] += 1
        return None, None, "cpu"

    monkeypatch.setattr(polish_local, "_load", fake_load)
    assert polish_local.polish("") == ""
    assert polish_local.polish("   ") == ""
    assert chamadas["n"] == 0  # texto vazio → nem tenta carregar o modelo


def test_embedded_falha_no_load_devolve_cru(monkeypatch):
    def boom(model):
        raise RuntimeError("modelo ausente")

    monkeypatch.setattr(polish_local, "_load", boom)
    assert polish_local.polish("oi cru") == "oi cru"  # degrada ao cru, não levanta


def test_embedded_defaults_expostos():
    # A UI e o app dependem destes símbolos públicos.
    assert polish_local.DEFAULT_EMBEDDED_MODEL
    assert polish_local.DEFAULT_EMBEDDED_MODEL in polish_local.SUGGESTED_EMBEDDED_MODELS


def test_embedded_compartilha_build_messages():
    # A injeção do vocabulário do dicionário acontece num único ponto (polish.build_messages),
    # reusado pelo embarcado — então testá-la em test_polish cobre os dois provedores.
    from wisprflow import polish

    assert polish_local.build_messages is polish.build_messages


def test_embedded_usa_as_mesmas_guardas_da_saida():
    from wisprflow import polish

    assert polish_local.check_output is polish.check_output


def test_embedded_aceita_terms_sem_quebrar(monkeypatch):
    # terms é repassado a build_messages; aqui garantimos que a assinatura aceita e que o
    # caminho de erro segue degradando ao cru (a injeção em si é coberta em test_polish).
    def boom(model):
        raise RuntimeError("modelo ausente")

    monkeypatch.setattr(polish_local, "_load", boom)
    assert polish_local.polish("oi cru", terms=["Git"]) == "oi cru"


# --- A4: pré-carga em segundo plano (o ditado nunca espera o carregamento) ---


@pytest.fixture
def estado_limpo(monkeypatch):
    """Isola o estado do módulo (modelo ativo, pré-cargas e falhas) de outros testes."""
    monkeypatch.setattr(polish_local, "_state", {})
    monkeypatch.setattr(polish_local, "_preloading", set())
    monkeypatch.setattr(polish_local, "_preload_failures", {})


def _espera(cond, segundos=5.0):
    fim = time.monotonic() + segundos
    while not cond() and time.monotonic() < fim:
        time.sleep(0.01)
    return cond()


def test_sem_esperar_o_carregamento_segue_com_o_cru(monkeypatch, estado_limpo):
    solta, chamadas = threading.Event(), []

    def load_lento(model):
        chamadas.append(model)
        solta.wait(5)
        polish_local._state.update(id=model)  # "carregado"

    monkeypatch.setattr(polish_local, "_load", load_lento)
    t0 = time.monotonic()
    out = polish_local.polish_with_reason("oi cru", model="Org/M", wait_load=False)
    assert out == ("oi cru", "carregando modelo")
    assert time.monotonic() - t0 < 1  # não esperou o modelo
    # ditado seguinte, ainda carregando: mesma resposta e nenhuma carga nova
    out = polish_local.polish_with_reason("de novo", model="Org/M", wait_load=False)
    assert out == ("de novo", "carregando modelo")
    solta.set()
    assert _espera(lambda: polish_local.is_loaded("Org/M"))
    assert chamadas == ["Org/M"]


def test_falha_recente_nao_recomeca_a_cada_ditado(monkeypatch, estado_limpo):
    chamadas = []

    def load_quebrado(model):
        chamadas.append(model)
        raise OSError("sem rede para baixar o modelo")

    monkeypatch.setattr(polish_local, "_load", load_quebrado)
    assert polish_local.preload("Org/M") is True
    assert _espera(lambda: "Org/M" not in polish_local._preloading)
    out = polish_local.polish_with_reason("oi cru", model="Org/M", wait_load=False)
    assert out == ("oi cru", "modelo indisponível")
    assert chamadas == ["Org/M"]  # dentro do intervalo: não tentou baixar de novo

    monkeypatch.setattr(polish_local, "_RETRY_AFTER_S", 0.0)  # passado o intervalo, tenta
    assert polish_local.preload("Org/M") is True
    assert _espera(lambda: len(chamadas) == 2)


def test_modelo_pronto_nao_pre_carrega(monkeypatch, estado_limpo):
    polish_local._state.update(id="Org/M")
    monkeypatch.setattr(polish_local, "_load", lambda model: pytest.fail("já carregado"))
    assert polish_local.preload("Org/M") is False
