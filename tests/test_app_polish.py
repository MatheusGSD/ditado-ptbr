"""Ligação do polimento no worker (app._process_audio): porta, status, latência e falha.

O despacho por provedor é do provedor de polimento (tests/test_polish_provider.py)
e a decisão sobre o texto, do pipeline (tests/test_pipeline.py); aqui só o que o app
liga e registra. Importar ``wisprflow.app`` puxa ``platform`` → ``pynput`` (igual a
test_hotkey), então pulamos onde não há backend de teclado (CI headless).
"""

import itertools
import threading
import types

import pytest

# exc_type=ImportError: pula em Linux headless (pynput levanta ImportError "platform not
# supported", que o importorskip do pytest ≥8.2 re-levanta sem este parâmetro). Ver test_hotkey.
pytest.importorskip("pynput.keyboard", exc_type=ImportError)

from wisprflow import ipc, polish, settings, snippets  # noqa: E402
from wisprflow.app import WisprApp  # noqa: E402


def _app(saved=None, updated=None):
    app = object.__new__(WisprApp)  # sem __init__ → não cria Recorder/sounddevice
    app._processor = app._model = app._device = None
    app._model_lock = threading.Lock()

    def _save(audio, fields, **kw):
        if saved is not None:
            saved.append(fields)
        return "id-1"

    app._collector = types.SimpleNamespace(
        save=_save,
        update=lambda entry_id, fields: updated.update(fields) if updated is not None else None,
    )
    return app


@pytest.fixture
def worker(monkeypatch):
    """Transcrição fixa, sem dicionário/snippets e colagem espiã; devolve o que foi colado."""
    from wisprflow import app as appmod

    monkeypatch.setattr(appmod.dictionary, "load", lambda: [])
    monkeypatch.setattr(snippets, "load", lambda: [])
    monkeypatch.setattr(WisprApp, "_set_title", lambda self, m: None)
    pasted = []
    monkeypatch.setattr(appmod, "paste_text", pasted.append)

    def transcribed(text):
        monkeypatch.setattr(appmod, "transcribe", lambda *a, **k: text)

    return types.SimpleNamespace(appmod=appmod, pasted=pasted, transcribed=transcribed)


def test_process_audio_texto_vazio_nao_cola(worker):
    worker.transcribed("")
    saved = []
    _app(saved)._process_audio(object())
    assert worker.pasted == [] and saved == []  # vazio/silêncio → não cola nem salva


# --- telemetria de latência (F0) ---


def test_process_audio_captura_latency(monkeypatch, worker):
    """Relógio fake incremental → cada estágio mede exatamente 1 "tick"."""
    worker.transcribed("oi")
    monkeypatch.setattr(settings, "load_settings", lambda: {"polish_enabled": False})
    ticks = itertools.count()  # perf_counter fake: 0.0, 1.0, 2.0, ...
    monkeypatch.setattr(worker.appmod.time, "perf_counter", lambda: float(next(ticks)))
    updated = {}
    _app(updated=updated)._process_audio(object(), t_release=-1.0)

    lat = updated["latency"]  # latência completa, registrada depois da colagem
    # t0=0 → queue = 0-(-1) = 1; transcribe = 1-0 = 1; persist (salvar antes de colar) =
    # 3-2 = 1; paste = 5-4 = 1; total = 5-(-1) = 6 — soltar→colar inclui o salvamento
    assert lat == {"queue": 1.0, "transcribe": 1.0, "persist": 1.0, "paste": 1.0, "total": 6.0}
    assert "polish" not in lat  # polish desligado → estágio ausente
    assert "audio_s" not in lat  # object() não tem len → campo pulado


def test_polimento_chamado_entra_na_latencia_e_publica_o_status(monkeypatch, worker):
    worker.transcribed("cru")
    monkeypatch.setattr(settings, "load_settings", lambda: {"polish_enabled": True})
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg, provider_id="openrouter": "KEY")
    status = []
    monkeypatch.setattr(ipc, "write_status", lambda state, *a, **k: status.append(state))

    class Adapter:
        def generate(self, provider, messages, text):
            status.append("LLM")  # o "polindo" tem que chegar ANTES da chamada
            return "Polido."

    monkeypatch.setitem(polish.ADAPTERS, "openrouter", Adapter())
    saved, updated = [], {}
    _app(saved, updated)._process_audio(object(), t_release=0.0)

    assert worker.pasted == ["Polido."]
    assert status == ["polindo", "LLM"]
    assert saved[0]["polished"] == "Polido."
    assert list(updated["latency"])[:4] == ["queue", "transcribe", "polish", "polish_provider"]
    assert updated["latency"]["polish_provider"] == "openrouter"


def test_polimento_que_levanta_ainda_cola_e_salva_o_cru(monkeypatch, worker):
    """Erro inesperado na porta de polimento não perde o ditado (cai no cru, com o motivo)."""
    worker.transcribed("texto cru")

    def quebra(*a, **k):
        raise RuntimeError("defeito")

    monkeypatch.setattr(polish, "polish_dictation", quebra)
    saved, updated = [], {}
    _app(saved, updated)._process_audio(object())

    assert worker.pasted == ["texto cru"]
    assert saved[0]["transcription"] == "texto cru" and "polished" not in saved[0]
    assert saved[0]["model_info"]["polish"] == {
        "mode": "polimento",
        "outcome": "fallback",
        "reason": "erro: RuntimeError",
    }
    assert "polish" not in updated["latency"]
