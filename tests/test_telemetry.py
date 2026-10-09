"""Agregação da telemetria dos ditados (``wisprflow.telemetry``) — lógica pura."""

import pytest

from wisprflow.telemetry import STAGES, Distribution, summarize


def _novo(total=2.0, polish=1.0, **info):
    """Ditado com o registro do app (``model_info.polish``)."""
    return {"latency": {"total": total, "polish": polish}, "model_info": {"polish": info}}


# --- percentis ---


def test_percentil_por_interpolacao_linear():
    assert Distribution.of([2.0, 1.0]).p50 == 1.5
    d = Distribution.of([3.0, 1.0, 2.0])
    assert (d.count, d.p50, d.max) == (3, 2.0, 3.0)
    d = Distribution.of([float(i) for i in range(1, 22)])  # posições exatas
    assert (d.p50, d.p95) == (11.0, 20.0)
    assert Distribution.of([1.0, 2.0, 3.0, 5.0]).p95 == pytest.approx(4.7)


def test_uma_amostra_e_todos_os_percentis():
    d = Distribution.of([3])
    assert (d.count, d.p50, d.p95, d.max) == (1, 3.0, 3.0, 3.0)


def test_so_numeros_contam_e_sem_numero_nao_ha_distribuicao():
    assert Distribution.of([1.0, "x", None, 3]).count == 2
    assert Distribution.of([]) is None
    assert Distribution.of(["x", None]) is None


# --- resumo do histórico ---


def test_historico_sem_telemetria():
    s = summarize([{"transcription": "antiga"}])
    assert s.count == 0
    assert (s.stages, s.modes, s.polish_models, s.polish_outcomes) == ({}, {}, {}, {})
    assert s.audio is None


def test_estagios_na_ordem_do_pipeline_e_so_com_dados():
    s = summarize(
        [
            {"latency": {"total": 2.0, "transcribe": 1.0, "audio_s": 4.0}},
            {"latency": {"total": 4.0, "transcribe": 3.0, "paste": 0.2}},
            {"transcription": "sem latency"},
        ]
    )
    assert s.count == 2
    assert list(s.stages) == ["transcribe", "paste", "total"]
    assert list(s.stages) == [st for st in STAGES if st in s.stages]
    assert (s.stages["total"].count, s.stages["total"].p50) == (2, 3.0)
    assert s.stages["paste"].count == 1
    assert (s.audio.count, s.audio.p50) == (1, 4.0)


def test_modos_e_modelos_nao_se_misturam():
    s = summarize(
        [
            {"latency": {"total": 1.0}, "model_info": {"polish": {"mode": "rapido"}}},
            _novo(3.0, 1.5, mode="polimento", provider="openrouter", model="a", outcome="changed"),
            _novo(2.0, 0.5, mode="polimento", provider="openrouter", model="b"),
            _novo(5.0, 4.0, mode="polimento", provider="openrouter", model="a"),
            _novo(0.4, None, mode="direto"),  # snippet: colado verbatim
        ]
    )
    assert {m: d.count for m, d in s.modes.items()} == {"direto": 1, "polimento": 3, "rapido": 1}
    assert s.modes["polimento"].p50 == 3.0
    assert list(s.polish_models) == ["openrouter · a", "openrouter · b"]  # ordem alfabética
    a = s.polish_models["openrouter · a"]
    assert (a.count, a.p50, a.max) == (2, 2.75, 4.0)


def test_registro_antigo_deduz_o_modo_e_nao_inventa_modelo():
    antigo = {"latency": {"total": 3.0, "polish": 1.5, "polish_provider": "openrouter"}}
    s = summarize([antigo, {"latency": {"total": 1.0}}])
    assert {m: d.count for m, d in s.modes.items()} == {"polimento": 1, "rapido": 1}
    assert list(s.polish_models) == ["openrouter · modelo não registrado"]
    assert s.polish_outcomes == {}


def test_polimento_desligado_nao_conta_como_modelo():
    rapido = _novo(mode="rapido", provider="openrouter", model="a")
    sem_tempo = _novo(polish="x", mode="polimento", provider="local", model="q")
    s = summarize([rapido, sem_tempo])
    assert s.polish_models == {}


def test_desfechos_trazem_o_motivo_do_fallback():
    s = summarize(
        [
            _novo(mode="polimento", provider="o", model="m", outcome="changed"),
            _novo(mode="polimento", provider="o", model="m", outcome="unchanged"),
            _novo(mode="polimento", provider="o", model="m", outcome="fallback", reason="HTTP 500"),
            _novo(mode="polimento", provider="o", model="m", outcome="fallback", reason="HTTP 500"),
            _novo(mode="polimento", provider="o", model="m", outcome="fallback"),
        ]
    )
    assert s.polish_outcomes == {
        "changed": 1,
        "fallback: HTTP 500": 2,
        "fallback: sem motivo": 1,
        "unchanged": 1,
    }


def test_campos_malformados_nao_quebram():
    s = summarize(
        [
            "lixo",
            {"model_info": "x", "latency": ["y"]},
            {"model_info": "x", "latency": {"total": "rápido", "polish_provider": "o"}},
            {"model_info": {"polish": "x"}, "latency": {"total": 1.0}},
        ]
    )
    assert s.count == 2  # só as com ``latency`` em dicionário
    assert {m: d.count for m, d in s.modes.items()} == {"rapido": 1}
    assert (s.polish_models, s.polish_outcomes) == ({}, {})
