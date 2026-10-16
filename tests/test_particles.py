"""Testes do indicador de partículas (wisprflow.particles) — física e rasterização puras."""

import numpy as np
import pytest

from wisprflow import particles
from wisprflow.particles import Appearance, Raster, Swarm

DT = 1 / 30


def _run(swarm, seconds, **feed):
    if feed:
        swarm.feed(**feed)
    for _ in range(round(seconds / DT)):
        swarm.update(DT)


def _radius(swarm):
    live = swarm.mode == 1
    return np.hypot(swarm.x[live], swarm.y[live])


# ------------------------------------------------------------------ aparência


def test_aparencia_padrao_e_das_preferencias():
    assert Appearance() == Appearance.from_settings({})
    app = Appearance.from_settings(
        {
            "indicator_style": "orbitas",
            "indicator_tone": "viva",
            "indicator_dot_size": 1.2,
            "indicator_dot_count": 50,
            "indicator_voice": 0.5,
            "indicator_gravity": 2,
        }
    )
    assert app == Appearance("orbitas", "viva", 1.2, 50, 0.5, 2.0)
    assert app.particles and not Appearance(style="orb").particles


def test_padroes_dentro_das_faixas():
    lo, hi = particles.DOT_SIZE_RANGE
    assert lo <= particles.DEFAULT_DOT_SIZE <= hi
    lo, hi = particles.DOT_COUNT_RANGE
    assert lo <= particles.DEFAULT_DOT_COUNT <= hi
    assert particles.DEFAULT_STYLE in particles.STYLES
    assert particles.DEFAULT_TONE in particles.TONES
    assert set(particles.STYLE_LABELS) == set(particles.STYLES)


# ------------------------------------------------------------------ física


@pytest.mark.parametrize("style", ["gravidade", "orbitas", "membrana"])
def test_captura_junta_os_pontos_na_ancora(style):
    s = Swarm(Appearance(style=style), seed=1)
    assert s.active == 0  # repouso: só a semente
    s.set_state("listening")
    _run(s, 2.0)
    assert s.active == s.n
    assert _radius(s).max() < 40  # todos juntos, perto da âncora
    assert np.all(s.alpha[s.mode == 1] > 0.99)


@pytest.mark.parametrize("style", ["gravidade", "orbitas", "membrana"])
def test_a_voz_espalha_os_pontos(style):
    s = Swarm(Appearance(style=style), seed=2)
    s.set_state("listening")
    _run(s, 2.0)
    quiet = _radius(s).mean()
    _run(s, 1.0, level=0.8, bands=np.full(7, 0.8))
    assert _radius(s).mean() > quiet * 1.15


def test_reacao_a_voz_zero_nao_espalha():
    s = Swarm(Appearance(voice=0.0), seed=3)
    s.set_state("listening")
    _run(s, 2.0)
    quiet = _radius(s).mean()
    _run(s, 1.0, level=0.9, bands=np.full(7, 0.9))
    assert _radius(s).mean() == pytest.approx(quiet, rel=0.15)


@pytest.mark.parametrize("style", ["gravidade", "orbitas", "membrana"])
def test_fim_dispersa_e_para_de_animar(style):
    s = Swarm(Appearance(style=style), seed=4)
    s.set_state("listening")
    _run(s, 1.5)
    s.set_state("idle")
    _run(s, 3.0)
    assert s.active == 0
    assert not s.animating  # parado: não precisa redesenhar


def test_colado_segura_o_quadro_antes_de_dispersar():
    s = Swarm(seed=5)
    s.set_state("listening")
    _run(s, 1.0)
    s.set_state("processing")
    _run(s, 0.3)
    s.set_stage("pasted")
    s.set_state("idle")
    _run(s, particles.PASTED_HOLD_S / 2)
    assert s.state == "processing" and s.active == s.n  # ainda verde, juntos
    _run(s, particles.PASTED_HOLD_S)
    assert s.state == "idle"


def test_nova_captura_reaproveita_quem_estava_saindo():
    s = Swarm(seed=6)
    s.set_state("listening")
    _run(s, 1.0)
    s.set_state("idle")
    _run(s, 0.1)
    assert np.any(s.mode == 2)
    s.set_state("listening")
    _run(s, DT)
    assert not np.any(s.mode == 2)


def test_quantidade_e_estilo_mudam_ao_vivo():
    s = Swarm(Appearance(dot_count=40), seed=7)
    s.set_state("listening")
    _run(s, 1.0)
    s.configure(Appearance(dot_count=80, style="membrana"))
    assert s.n == 80
    _run(s, 2.0)
    assert s.active == 80  # os novos também chegaram
    s.configure(Appearance(dot_count=30, style="orbitas"))
    assert s.n == 30 and s.active == 30


def test_estado_desconhecido_e_ignorado():
    s = Swarm(seed=8)
    s.set_state("dançando")
    s.set_stage("pensando")
    _run(s, 0.5)
    assert s.state == "idle" and s.active == 0


# ------------------------------------------------------------------ cor


def _mean_rgb(swarm):
    return swarm.frame().rgb[:-5].mean(axis=0)  # sem a semente


def test_tom_neutro_puxa_para_o_neutro_e_o_vivo_mantem_a_cor():
    neutral = np.array(particles.PALETTE["neutral"])
    cyan = np.array(particles.PALETTE["listening"])
    for tone, near in (("neutra", neutral), ("viva", cyan)):
        s = Swarm(Appearance(tone=tone), seed=9)
        s.set_state("listening")
        _run(s, 1.5)
        assert np.abs(_mean_rgb(s) - near).max() < 25, tone


def test_erro_continua_avermelhado_no_tom_neutro():
    s = Swarm(Appearance(tone="neutra"), seed=10)
    s.set_state("listening")
    _run(s, 1.0)
    s.set_state("error")
    _run(s, 1.0)
    r, g, b = s.frame().rgb[:-5].mean(axis=0)
    assert r > g + 40 and r > b + 40


def test_semente_aparece_so_em_repouso():
    s = Swarm(seed=11)
    _run(s, 0.5)
    assert len(s.frame().x) == 5  # só a semente
    s.set_state("listening")
    _run(s, 2.0)
    assert len(s.frame().x) == s.n  # a semente sumiu


# ------------------------------------------------------------------ rasterização


def _alpha_at(raster, lx, ly):
    c = raster.size / 2
    return raster.buf[round(c + ly * raster.scale), round(c + lx * raster.scale), 3]


def test_raster_desenha_ponto_e_a_alca_invisivel():
    r = Raster(200, 1.0)
    frame = particles.Frame(
        x=np.array([30.0]),
        y=np.array([0.0]),
        r=np.array([3.0]),
        rgb=np.array([[255.0, 255.0, 255.0]]),
        a=np.array([1.0]),
        glow=0.0,
        ring=0.0,
    )
    buf = r.draw(frame)
    assert buf.shape == (200, 200, 4) and buf.dtype == np.uint8
    assert _alpha_at(r, 30, 0) > 240  # o ponto
    assert _alpha_at(r, 0, 0) == 1  # a alça: clicável, invisível
    assert _alpha_at(r, -80, -80) == 0  # longe: transparente (clique atravessa)
    assert np.all(buf[..., :3] <= buf[..., 3:4])  # pré-multiplicado


def test_raster_limpa_o_quadro_anterior():
    r = Raster(200, 1.0)
    dot = dict(
        r=np.array([3.0]), rgb=np.array([[255.0, 0, 0]]), a=np.array([1.0]), glow=0.0, ring=0.0
    )
    r.draw(particles.Frame(x=np.array([60.0]), y=np.array([60.0]), **dot))
    assert _alpha_at(r, 60, 60) > 0
    r.draw(particles.Frame(x=np.array([-60.0]), y=np.array([-60.0]), **dot))
    assert _alpha_at(r, 60, 60) == 0
    assert _alpha_at(r, -60, -60) > 0


def test_raster_respeita_a_escala():
    r = Raster(400, 2.0)
    frame = particles.Frame(
        x=np.array([40.0]),
        y=np.array([0.0]),
        r=np.array([2.0]),
        rgb=np.array([[255.0, 255.0, 255.0]]),
        a=np.array([1.0]),
        glow=0.0,
        ring=0.0,
    )
    r.draw(frame)
    assert r.buf[200, 280, 3] > 240  # 40 px lógicos = 80 px físicos do centro


def test_quadro_completo_cabe_no_raster():
    s = Swarm(Appearance(tone="viva"), seed=12)
    r = Raster(round(2 * particles.REACH), 1.0)
    s.set_state("listening")
    _run(s, 1.0, level=1.0, bands=np.ones(7))
    buf = r.draw(s.frame())
    assert buf[..., 3].max() > 200
