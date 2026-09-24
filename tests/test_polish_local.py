"""Testes do polimento EMBARCADO (wisprflow.polish_local) — sem baixar modelo.

Foco na garantia que importa: nunca trava o ditado (qualquer falha → texto cru) e o
guard que evita carregar o modelo à toa. A geração real (transformers) é validada ao
vivo, não em teste — mesma política do Whisper (sem download de modelo nos testes).
"""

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

    assert polish_local.guard_output is polish.guard_output


def test_embedded_aceita_terms_sem_quebrar(monkeypatch):
    # terms é repassado a build_messages; aqui garantimos que a assinatura aceita e que o
    # caminho de erro segue degradando ao cru (a injeção em si é coberta em test_polish).
    def boom(model):
        raise RuntimeError("modelo ausente")

    monkeypatch.setattr(polish_local, "_load", boom)
    assert polish_local.polish("oi cru", terms=["Git"]) == "oi cru"
