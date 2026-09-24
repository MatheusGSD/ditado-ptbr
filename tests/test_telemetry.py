"""Classificação dos ditados na telemetria (``wisprflow.telemetry``) — lógica pura."""

from wisprflow import telemetry


def _novo(**polish):
    return {"latency": {"total": 2.0, "polish": 1.0}, "model_info": {"polish": polish}}


def test_ditado_novo_usa_o_registro_do_app():
    e = _novo(mode="polimento", provider="openrouter", model="g/m", outcome="changed")
    assert telemetry.dictation_mode(e) == "polimento"
    assert telemetry.polish_key(e) == "openrouter · g/m"
    assert telemetry.polish_outcome(e) == "changed"


def test_fallback_traz_o_motivo():
    e = _novo(mode="polimento", provider="local", model="q", outcome="fallback", reason="HTTP 500")
    assert telemetry.polish_outcome(e) == "fallback: HTTP 500"


def test_rapido_e_direto_nao_contam_como_polimento():
    assert telemetry.polish_key(_novo(mode="rapido")) is None
    assert telemetry.dictation_mode({"model_info": {"polish": {"mode": "direto"}}}) == "direto"


def test_registro_antigo_deduz_o_modo_e_nao_inventa_modelo():
    antigo = {"latency": {"total": 3.0, "polish": 1.5, "polish_provider": "openrouter"}}
    assert telemetry.dictation_mode(antigo) == "polimento"
    assert telemetry.polish_key(antigo) == "openrouter · modelo não registrado"
    assert telemetry.polish_outcome(antigo) is None
    assert telemetry.dictation_mode({"latency": {"total": 1.0}}) == "rapido"
    assert telemetry.dictation_mode({}) == "rapido"


def test_campos_malformados_nao_quebram():
    e = {"model_info": "x", "latency": ["y"]}
    assert telemetry.dictation_mode(e) == "rapido"
    assert telemetry.polish_key(e) is None
    assert telemetry.polish_outcome(e) is None
