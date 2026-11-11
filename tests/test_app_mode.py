"""Modo de ditado (A4) no app: o modo vale no próximo item da fila, registro em
``model_info`` e a bandeja.

O desfecho do polimento por provedor é testado no próprio provedor de polimento
(tests/test_polish_provider.py). Instância crua de ``WisprApp`` (sem __init__),
provedores e colagem substituídos — sem rede, teclado ou modelo. O ``settings.json`` é
redirecionado para ``tmp_path`` onde a gravação importa.
"""

import threading
import types

import pytest

pytest.importorskip("pynput.keyboard", exc_type=ImportError)

from wisprflow import ipc, polish, settings, snippets  # noqa: E402
from wisprflow.app import WisprApp  # noqa: E402


class _Polidor:
    """Adaptador de polimento falso: sempre "Polido."."""

    def generate(self, provider, messages, text):
        return "Polido."


def _app():
    app = object.__new__(WisprApp)
    app._processor = app._model = app._device = None
    app._model_lock = threading.Lock()
    app._last_result = None
    return app


@pytest.fixture
def quiet(monkeypatch):
    """Sem avisos nem status reais; devolve a lista de avisos."""
    notes = []
    monkeypatch.setattr(WisprApp, "_notify", lambda self, msg: notes.append(msg))
    monkeypatch.setattr(WisprApp, "_set_title", lambda self, msg: None)
    monkeypatch.setattr(ipc, "write_status", lambda *a, **k: None)
    return notes


# --- alternância vale no próximo item, com o que estiver na fila ------------------------


def test_troca_de_modo_vale_no_proximo_item_da_fila(monkeypatch, quiet):
    from wisprflow import app as appmod

    modos = iter([True, False])  # a bandeja desliga o polimento entre os dois ditados
    monkeypatch.setattr(settings, "load_settings", lambda: {"polish_enabled": next(modos, False)})
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg, provider_id="openrouter": "KEY")
    monkeypatch.setitem(polish.ADAPTERS, "openrouter", _Polidor())
    monkeypatch.setattr(appmod, "transcribe", lambda *a, **k: "cru")
    monkeypatch.setattr(appmod.dictionary, "load", lambda: [])
    monkeypatch.setattr(snippets, "load", lambda: [])
    pasted, saved = [], []
    monkeypatch.setattr(appmod, "paste_text", pasted.append)
    app = _app()
    app._asr_info = {"asr": "whisper-x", "device": "cpu", "adapter": False}
    app._collector = types.SimpleNamespace(
        save=lambda audio, fields, **kw: saved.append(fields) or "id",
        update=lambda entry_id, fields: None,
    )
    app._process_audio(object())
    app._process_audio(object())

    assert pasted == ["Polido.", "cru"]
    assert saved[0]["model_info"] == {
        "asr": "whisper-x",
        "device": "cpu",
        "adapter": False,
        "polish": {
            "mode": "polimento",
            "provider": "openrouter",
            "model": polish.DEFAULT_MODEL,
            "outcome": "changed",
        },
    }
    assert saved[1]["model_info"]["polish"] == {"mode": "rapido"}


# --- bandeja: "Modo de ditado" ------------------------------------------------------------


def test_bandeja_liga_e_desliga_o_polimento(data_dir, monkeypatch, quiet):
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg, provider_id="openrouter": "KEY")
    app = _app()
    app._menu_mode_polish(None, None)
    assert settings.load_settings()["polish_enabled"] is True
    assert quiet[-1] == "Com polimento (OpenRouter) a partir do próximo ditado."
    assert app._polish_enabled() is True

    app._menu_mode_fast(None, None)
    assert settings.load_settings()["polish_enabled"] is False
    assert quiet[-1] == "Modo rápido: sem polimento a partir do próximo ditado."


def test_bandeja_avisa_quando_falta_a_chave(data_dir, monkeypatch, quiet):
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg, provider_id="openrouter": None)
    _app()._menu_mode_polish(None, None)
    assert "falta a chave do OpenRouter" in quiet[-1]


def test_rotulo_do_provedor_e_estado_do_menu(data_dir):
    settings.save_settings({"polish_enabled": True, "polish_provider": "local"})
    app = _app()
    assert app._polish_label() == "servidor local"
    assert WisprApp._polish_menu_state(settings.load_settings()) == (True, "local")
    # Provedor desconhecido no arquivo (outra versão do app, edição à mão): vale o padrão.
    (data_dir / "settings.json").write_text(
        '{"polish_enabled": true, "polish_provider": "foo"}', encoding="utf-8"
    )
    assert app._polish_label() == "OpenRouter"
    assert WisprApp._polish_menu_state(settings.load_settings()) == (True, "openrouter")


@pytest.mark.parametrize(
    "erro",
    [
        settings.InvalidPreference("polish_enabled", "Valor inválido para 'polish_enabled'."),
        TimeoutError("preferências ocupadas por outro processo"),
    ],
)
def test_bandeja_segue_de_pe_quando_a_gravacao_e_recusada(data_dir, monkeypatch, quiet, erro):
    def recusa(partial):
        raise erro

    monkeypatch.setattr(settings, "save_settings", recusa)
    app = _app()
    app._menu_mode_polish(None, None)  # modo de ditado: avisa e segue
    assert quiet[-1] == "Não foi possível trocar o modo de ditado."
    app._save_orb_position(10, 20)  # fim do arraste do orb: só o log, sem exceção no Tk
    assert not (data_dir / "settings.json").exists()


def test_servidor_local_dispensa_a_chave(data_dir, monkeypatch, quiet):
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg, provider_id="openrouter": None)
    settings.save_settings({"polish_provider": "local"})
    _app()._menu_mode_polish(None, None)
    assert quiet[-1] == "Com polimento (servidor local) a partir do próximo ditado."


def test_copiar_ultimo_ditado_sem_ditado_avisa(quiet):
    _app()._menu_copy_last(None, None)
    assert quiet == ["Nenhum ditado desde que o app abriu."]
