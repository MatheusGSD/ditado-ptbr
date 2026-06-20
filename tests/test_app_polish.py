"""Testes do glue de polimento no worker (app.WisprApp._maybe_polish).

Importar ``wisprflow.app`` puxa ``platform`` → ``pynput`` (igual a test_hotkey), então
pulamos onde não há backend de teclado (CI headless). ``_maybe_polish`` não usa
``self``, então testamos numa instância crua (``object.__new__``) sem áudio/modelo.
"""

import pytest

pytest.importorskip("pynput.keyboard")

from wisprflow import polish, settings  # noqa: E402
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
