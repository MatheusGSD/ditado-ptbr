"""Testes do widget orb (wisprflow.platform.widget) — só lógica pura/flags.

O _run (Tk) nunca roda aqui: como no test_indicator, os métodos públicos antes de
start() só setam atributos, e o ciclo de vida da thread usa um _run stub.
"""

import threading

from wisprflow import particles
from wisprflow.platform.widget import (
    IndicatorAdapter,
    OrbWidget,
    anchor_from_position,
    clamp_position,
    is_click,
    position_from_anchor,
    resolve_state,
)


def test_flags_before_start_are_noops():
    orb = OrbWidget()
    assert orb._thread is None
    orb.set_state("listening")
    assert orb._state == "listening"
    orb.set_text("parcial")
    assert orb._text == "parcial"
    orb.set_level(0.5)
    assert orb._level == 0.5
    orb.stop()
    assert orb._stopping is True
    assert orb._thread is None  # nenhuma thread sem start()


def test_set_state_invalido_ignorado():
    orb = OrbWidget()
    orb.set_state("listening")
    orb.set_state("dançando")  # não existe
    assert orb._state == "listening"


def test_set_state_fora_de_listening_zera_o_nivel():
    orb = OrbWidget()
    orb.set_state("listening")
    orb.set_level(0.8)
    orb.set_state("processing")
    assert orb._level == 0.0


def test_set_level_clampa_e_tolera_lixo():
    orb = OrbWidget()
    orb.set_level(2.0)
    assert orb._level == 1.0
    orb.set_level(-1.0)
    assert orb._level == 0.0
    orb.set_level("x")  # lixo → ignora
    assert orb._level == 0.0


def test_set_text_none_vira_vazio():
    orb = OrbWidget()
    orb.set_text(None)
    assert orb._text == ""


def test_start_idempotente(monkeypatch):
    orb = OrbWidget()
    release = threading.Event()
    monkeypatch.setattr(orb, "_run", lambda: release.wait(2))
    orb.start()
    first = orb._thread
    assert first is not None and first.is_alive()
    orb.start()
    assert orb._thread is first
    release.set()
    first.join(2)
    assert not first.is_alive()


# ------------------------------------------------------------ resolve_state


def test_resolve_state_tabela_verdade():
    assert resolve_state() == "idle"
    assert resolve_state(handsfree=True) == "ready"
    assert resolve_state(busy=True) == "processing"
    assert resolve_state(handsfree=True, busy=True) == "processing"
    assert resolve_state(recording=True, busy=True) == "listening"
    assert resolve_state(handsfree=True, speech_active=True) == "listening"
    # erro vence tudo
    assert resolve_state(recording=True, handsfree=True, busy=True, error=True) == "error"


# --------------------------------------------------- clamp_position / is_click


def test_clamp_position_quatro_bordas():
    sw, sh, w, h = 1920, 1080, 72, 72
    assert clamp_position(-50, 100, w, h, sw, sh) == (0, 100)  # esquerda
    assert clamp_position(5000, 100, w, h, sw, sh) == (sw - w, 100)  # direita
    assert clamp_position(100, -50, w, h, sw, sh) == (100, 0)  # topo
    assert clamp_position(100, 5000, w, h, sw, sh) == (100, sh - h)  # rodapé
    assert clamp_position(300, 400, w, h, sw, sh) == (300, 400)  # válida intocada


def test_is_click():
    assert is_click(5, 5)
    assert is_click(-6, 0)
    assert not is_click(7, 0)
    assert not is_click(0, -10)


# ------------------------------------------------------------ IndicatorAdapter


class _FakeIndicator:
    def __init__(self):
        self.calls = []

    def start(self):
        self.calls.append("start")

    def stop(self):
        self.calls.append("stop")

    def show(self):
        self.calls.append("show")

    def hide(self):
        self.calls.append("hide")

    def set_text(self, t):
        self.calls.append(("text", t))


def test_indicator_adapter_mapeia_estados():
    fake = _FakeIndicator()
    ad = IndicatorAdapter(fake)
    ad.start()
    ad.set_state("listening")  # → show
    ad.set_state("processing")  # → hide
    ad.set_state("idle")  # → hide
    ad.set_text("oi")
    ad.set_level(0.7)  # no-op
    ad.stop()
    assert fake.calls == ["start", "show", "hide", "hide", ("text", "oi"), "stop"]


# ------------------------------------------------------------ aparência, faixas, etapas


def test_set_level_guarda_as_faixas_e_zera_fora_de_listening():
    orb = OrbWidget()
    orb.set_state("listening")
    orb.set_level(0.4, [0.1] * 7)
    assert orb._bands == [0.1] * 7
    orb.set_state("processing")
    assert orb._bands is None and orb._level == 0.0


def test_set_stage_enfileira_so_etapas_validas():
    orb = OrbWidget()
    orb.set_stage("polishing")
    orb.set_stage("pensando")  # não existe
    orb.set_stage("pasted")
    assert orb._take_stages() == ["polishing", "pasted"]
    assert orb._take_stages() == []


def test_set_appearance_troca_ao_vivo_e_ignora_lixo():
    orb = OrbWidget()
    assert orb._appearance == particles.Appearance()
    new = particles.Appearance(style="orb")
    orb.set_appearance(new)
    assert orb._appearance is new
    orb.set_appearance({"style": "orbitas"})  # não é Appearance → ignora
    assert orb._appearance is new


def test_posicao_gravada_e_ancora_ida_e_volta():
    assert anchor_from_position(100, 200) == (136, 236)  # centro do quadro de 72 px
    assert position_from_anchor(136, 236) == (100, 200)
    assert position_from_anchor(*anchor_from_position(-50, 7)) == (-50, 7)


def test_indicator_adapter_ignora_etapa_e_aparencia():
    fake = _FakeIndicator()
    ad = IndicatorAdapter(fake)
    ad.set_level(0.5, [0.2] * 7)
    ad.set_stage("pasted")
    ad.set_appearance(particles.Appearance())
    assert fake.calls == []
