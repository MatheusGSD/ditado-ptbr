"""Testes do glue de polimento no worker (app.WisprApp._maybe_polish).

Importar ``wisprflow.app`` puxa ``platform`` → ``pynput`` (igual a test_hotkey), então
pulamos onde não há backend de teclado (CI headless). ``_maybe_polish`` não usa
``self``, então testamos numa instância crua (``object.__new__``) sem áudio/modelo.
"""

import pytest

# exc_type=ImportError: pula em Linux headless (pynput levanta ImportError "platform not
# supported", que o importorskip do pytest ≥8.2 re-levanta sem este parâmetro). Ver test_hotkey.
pytest.importorskip("pynput.keyboard", exc_type=ImportError)

from wisprflow import polish, polish_local, settings  # noqa: E402
from wisprflow.app import WisprApp  # noqa: E402


def _app():
    return object.__new__(WisprApp)  # sem __init__ → não cria Recorder/sounddevice


def test_maybe_polish_off_nao_chama_llm(monkeypatch):
    monkeypatch.setattr(settings, "load_settings", lambda: {"polish_enabled": False})
    chamadas = []
    monkeypatch.setattr(polish, "polish", lambda *a, **k: chamadas.append(1) or "X")
    assert _app()._maybe_polish("oi") == ("oi", None)
    assert chamadas == []  # desligado → nem chama o LLM


def test_maybe_polish_sem_chave(monkeypatch):
    monkeypatch.setattr(settings, "load_settings", lambda: {"polish_enabled": True})
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg: None)
    assert _app()._maybe_polish("oi") == ("oi", None)


def test_maybe_polish_mudou_cola_e_captura(monkeypatch):
    monkeypatch.setattr(
        settings, "load_settings", lambda: {"polish_enabled": True, "openrouter_model": "m"}
    )
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg: "KEY")
    monkeypatch.setattr(polish, "polish", lambda text, **k: "Polido.")
    monkeypatch.setattr(settings, "write_status", lambda *a, **k: None)
    assert _app()._maybe_polish("cru") == ("Polido.", "Polido.")


def test_maybe_polish_inalterado_nao_captura(monkeypatch):
    monkeypatch.setattr(settings, "load_settings", lambda: {"polish_enabled": True})
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg: "KEY")
    monkeypatch.setattr(polish, "polish", lambda text, **k: text)  # devolve igual
    monkeypatch.setattr(settings, "write_status", lambda *a, **k: None)
    assert _app()._maybe_polish("igual") == ("igual", None)


def test_maybe_polish_embedded_usa_polish_local(monkeypatch):
    """provider=embedded → roteia p/ polish_local.polish com o embedded_model."""
    monkeypatch.setattr(
        settings,
        "load_settings",
        lambda: {"polish_enabled": True, "polish_provider": "embedded", "embedded_model": "MOD"},
    )
    monkeypatch.setattr(settings, "write_status", lambda *a, **k: None)
    cap = {}
    monkeypatch.setattr(polish_local, "polish", lambda text, **k: cap.update(k) or "Limpo.")
    # se o branch embedded chamasse o provider de nuvem, isto estouraria o teste:
    monkeypatch.setattr(
        polish, "polish", lambda *a, **k: pytest.fail("não deveria usar polish HTTP")
    )
    assert _app()._maybe_polish("cru") == ("Limpo.", "Limpo.")
    assert cap.get("model") == "MOD"


def test_maybe_polish_local_segue_sem_chave(monkeypatch):
    """provider=local → endpoint/model/timeout locais, api_key=None, SEM exigir chave."""
    monkeypatch.setattr(
        settings, "load_settings", lambda: {"polish_enabled": True, "polish_provider": "local"}
    )
    monkeypatch.setattr(settings, "write_status", lambda *a, **k: None)

    def _no_key(cfg):  # local não deve nem consultar a chave
        pytest.fail("provider local não deve exigir/consultar API key")

    monkeypatch.setattr(polish, "resolve_api_key", _no_key)
    cap = {}
    monkeypatch.setattr(polish, "polish", lambda text, **k: cap.update(k) or "Limpo.")
    assert _app()._maybe_polish("cru") == ("Limpo.", "Limpo.")
    assert cap["api_key"] is None
    assert cap["endpoint"] == polish.DEFAULT_LOCAL_ENDPOINT
    assert cap["model"] == polish.DEFAULT_LOCAL_MODEL
    assert cap["timeout"] == polish.DEFAULT_LOCAL_TIMEOUT
