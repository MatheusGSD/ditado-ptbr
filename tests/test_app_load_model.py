"""Carregamento do Whisper no app: o ``model_info`` de cada ditado diz se o adapter
pessoal entrou pelo que o carregador informa — não pelo nome da classe do modelo.

Instância crua de ``WisprApp`` (sem __init__); carregador, warmup e status substituídos —
sem modelo, rede ou teclado.
"""

import pytest

pytest.importorskip("pynput.keyboard", exc_type=ImportError)

from wisprflow import app as appmod  # noqa: E402
from wisprflow import config, settings  # noqa: E402
from wisprflow.app import WisprApp  # noqa: E402
from wisprflow.model import LoadedModel  # noqa: E402


class PeftParecido:
    """Nome começa com "Peft", mas nenhum adapter foi aplicado."""


@pytest.mark.parametrize("adapter", [True, False])
def test_model_info_segue_o_adapter_informado_pelo_carregador(monkeypatch, adapter):
    loaded = LoadedModel("proc", PeftParecido(), "cpu", adapter=adapter)
    pedidos = []
    monkeypatch.setattr(appmod, "load_model", lambda **kw: pedidos.append(kw) or loaded)
    monkeypatch.setattr(appmod, "warmup", lambda *a: None)
    monkeypatch.setattr(settings, "effective_device", lambda: "cpu")
    monkeypatch.setattr(settings, "write_status", lambda *a, **k: None)
    monkeypatch.setattr(settings, "write_runtime", lambda *a, **k: None)
    monkeypatch.setattr(WisprApp, "_set_title", lambda self, msg: None)
    app = object.__new__(WisprApp)
    app._hotkey_name = "ctrl"

    app._load_model()

    assert pedidos[0]["device"] == "cpu"
    assert (app._processor, app._model, app._device) == ("proc", loaded.model, "cpu")
    assert app._asr_info == {"asr": config.MODEL_ID, "device": "cpu", "adapter": adapter}
