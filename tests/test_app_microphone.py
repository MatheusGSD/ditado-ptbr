"""Microfone da captura na bandeja: o nome escolhido vira o índice do momento.

Instância crua de ``WisprApp`` (sem __init__) e a lista de dispositivos substituída —
sem áudio. A resolução nome → índice é do ``microphones`` (tests/test_microphones.py).
"""

import pytest

pytest.importorskip("pynput.keyboard", exc_type=ImportError)

from wisprflow import microphones  # noqa: E402
from wisprflow.app import WisprApp  # noqa: E402

DEVICES = [
    {"name": "Microfone interno", "max_input_channels": 1},
    {"name": "Headset USB", "max_input_channels": 1},
]


@pytest.fixture
def app(monkeypatch):
    app = object.__new__(WisprApp)
    app._mic, app._mic_warned = None, None
    app.notes = []
    monkeypatch.setattr(WisprApp, "_notify", lambda self, msg: self.notes.append(msg))
    monkeypatch.setattr(microphones, "query", lambda: list(app.devices))
    app.devices = DEVICES
    return app


def test_auto_detectar_nem_consulta_a_lista(app, monkeypatch):
    monkeypatch.setattr(microphones, "query", lambda: pytest.fail("consultou a lista"))
    assert app._capture_device() is None


def test_nome_abre_o_indice_atual(app):
    app._mic = "Headset USB"
    assert app._capture_device() == 1
    app.devices = DEVICES[1:]  # o microfone interno sumiu: a lista renumerou
    assert app._capture_device() == 0
    assert app.notes == []


def test_microfone_que_sumiu_usa_o_padrao_e_avisa_uma_vez(app):
    app._mic = "Yeti Nano"
    assert app._capture_device() is None
    assert app._capture_device() is None
    assert app.notes == ["Microfone “Yeti Nano” indisponível. Usando o padrão do sistema."]
    app._mic = "#outro"  # outra escolha que também não existe: avisa de novo
    app._capture_device()
    assert len(app.notes) == 2
