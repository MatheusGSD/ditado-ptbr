"""Modo de ditado (A4): alternância rápida, registro do desfecho do polimento e bandeja.

Instância crua de ``WisprApp`` (sem __init__), provedores e colagem substituídos — sem
rede, teclado ou modelo. O ``settings.json`` é redirecionado para ``tmp_path`` onde a
gravação importa.
"""

import threading
import types
import urllib.error

import pytest

pytest.importorskip("pynput.keyboard", exc_type=ImportError)

from wisprflow import polish, settings, snippets  # noqa: E402
from wisprflow.app import WisprApp  # noqa: E402


def _app():
    app = object.__new__(WisprApp)
    app._processor = app._model = app._device = None
    app._model_lock = threading.Lock()
    app._handsfree_tail = None
    app._last_result = None
    return app


@pytest.fixture
def quiet(monkeypatch):
    """Sem avisos nem status reais; devolve a lista de avisos."""
    notes = []
    monkeypatch.setattr(WisprApp, "_notify", lambda self, msg: notes.append(msg))
    monkeypatch.setattr(WisprApp, "_set_title", lambda self, msg: None)
    monkeypatch.setattr(settings, "write_status", lambda *a, **k: None)
    return notes


def _cfg(monkeypatch, **cfg):
    monkeypatch.setattr(settings, "load_settings", lambda: dict(cfg))


# --- desfecho do polimento --------------------------------------------------------------


def test_modo_rapido_registra_so_o_modo(monkeypatch, quiet):
    _cfg(monkeypatch, polish_enabled=False)
    info = {}
    assert _app()._maybe_polish("oi", info=info) == ("oi", None)
    assert info == {"mode": "rapido"}


def test_sem_chave_e_fallback_com_motivo(monkeypatch, quiet):
    _cfg(monkeypatch, polish_enabled=True, openrouter_model="m")
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg: None)
    info = {}
    assert _app()._maybe_polish("oi", info=info) == ("oi", None)
    assert info == {
        "mode": "polimento",
        "provider": "openrouter",
        "model": "m",
        "outcome": "fallback",
        "reason": "sem chave",
    }


@pytest.mark.parametrize(
    ("resposta", "desfecho"),
    [
        (("Polido.", None), {"outcome": "changed"}),
        (("cru", None), {"outcome": "unchanged"}),  # inalterado de verdade ≠ falha
        (("cru", "prazo total"), {"outcome": "fallback", "reason": "prazo total"}),
    ],
)
def test_desfecho_distingue_inalterado_de_falha(monkeypatch, quiet, resposta, desfecho):
    _cfg(monkeypatch, polish_enabled=True, openrouter_model="m")
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg: "KEY")
    monkeypatch.setattr(polish, "polish_with_reason", lambda text, **k: resposta)
    info, lat = {}, {}
    _app()._maybe_polish("cru", lat=lat, info=info)
    assert info == {"mode": "polimento", "provider": "openrouter", "model": "m", **desfecho}
    assert lat["polish_provider"] == "openrouter"


def test_servidor_local_fora_do_ar_cola_o_cru(monkeypatch, quiet):
    # Offline de verdade: o provedor "local" sem servidor rodando → cru, com o motivo.
    _cfg(monkeypatch, polish_enabled=True, polish_provider="local")

    def recusa(req, timeout=None):
        raise urllib.error.URLError(ConnectionRefusedError("recusada"))

    monkeypatch.setattr(polish.urllib.request, "urlopen", recusa)
    info = {}
    assert _app()._maybe_polish("texto cru", info=info) == ("texto cru", None)
    assert info["outcome"] == "fallback" and info["reason"] == "sem conexão"


def test_erro_do_provedor_cola_o_cru(monkeypatch, quiet):
    _cfg(monkeypatch, polish_enabled=True)
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg: "KEY")

    def erro(req, timeout=None):
        raise urllib.error.HTTPError("u", 503, "indisponível", None, None)

    monkeypatch.setattr(polish.urllib.request, "urlopen", erro)
    info = {}
    assert _app()._maybe_polish("texto cru", info=info) == ("texto cru", None)
    assert info["reason"] == "HTTP 503"


# --- alternância vale no próximo item, com o que estiver na fila ------------------------


def test_troca_de_modo_vale_no_proximo_item_da_fila(monkeypatch, quiet):
    from wisprflow import app as appmod

    modos = iter([True, False])  # a bandeja desliga o polimento entre os dois ditados
    monkeypatch.setattr(settings, "load_settings", lambda: {"polish_enabled": next(modos, False)})
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg: "KEY")
    monkeypatch.setattr(polish, "polish_with_reason", lambda text, **k: ("Polido.", None))
    monkeypatch.setattr(appmod, "transcribe", lambda *a, **k: "cru")
    monkeypatch.setattr(appmod.dictionary, "load", lambda: [])
    monkeypatch.setattr(snippets, "load", lambda: [])
    pasted, saved = [], []
    monkeypatch.setattr(appmod, "paste_text", pasted.append)
    app = _app()
    app._asr_info = {"asr": "whisper-x", "device": "cpu", "adapter": False}
    app._collector = types.SimpleNamespace(
        save=lambda audio, text, **kw: saved.append(kw) or "id",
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


def test_snippet_registra_modo_direto(monkeypatch, quiet):
    from wisprflow import app as appmod

    monkeypatch.setattr(appmod, "transcribe", lambda *a, **k: "Minha assinatura.")
    monkeypatch.setattr(snippets, "load", lambda: [{"trigger": "minha assinatura", "text": "Att."}])
    monkeypatch.setattr(appmod, "paste_text", lambda t: None)
    saved = []
    app = _app()
    app._collector = types.SimpleNamespace(
        save=lambda audio, text, **kw: saved.append(kw) or "id",
        update=lambda entry_id, fields: None,
    )
    app._process_audio(object())
    assert saved[0]["model_info"] == {"polish": {"mode": "direto"}}  # sem ASR carregado


# --- bandeja: "Modo de ditado" ------------------------------------------------------------


def _redirect(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(settings, "SETTINGS_LOCK", tmp_path / "settings.lock")


def test_bandeja_liga_e_desliga_o_polimento(tmp_path, monkeypatch, quiet):
    _redirect(tmp_path, monkeypatch)
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg: "KEY")
    app = _app()
    app._menu_mode_polish(None, None)
    assert settings.load_settings()["polish_enabled"] is True
    assert quiet[-1] == "Com polimento (OpenRouter) a partir do próximo ditado."
    assert app._polish_enabled() is True

    app._menu_mode_fast(None, None)
    assert settings.load_settings()["polish_enabled"] is False
    assert quiet[-1] == "Modo rápido: sem polimento a partir do próximo ditado."


def test_bandeja_avisa_quando_falta_a_chave(tmp_path, monkeypatch, quiet):
    _redirect(tmp_path, monkeypatch)
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg: None)
    _app()._menu_mode_polish(None, None)
    assert "falta a chave do OpenRouter" in quiet[-1]


def test_rotulo_do_provedor_e_estado_do_menu(tmp_path, monkeypatch):
    _redirect(tmp_path, monkeypatch)
    settings.save_settings({"polish_enabled": True, "polish_provider": "local"})
    app = _app()
    assert app._polish_label() == "servidor local"
    assert WisprApp._polish_menu_state(settings.load_settings()) == (True, "local")


def test_embarcado_nao_espera_o_modelo_carregar(monkeypatch, quiet):
    from wisprflow import polish_local

    _cfg(monkeypatch, polish_enabled=True, polish_provider="embedded", embedded_model="Org/M")
    visto = {}

    def fake(text, **kw):
        visto.update(kw)
        return text, "carregando modelo"

    monkeypatch.setattr(polish_local, "polish_with_reason", fake)
    info = {}
    assert _app()._maybe_polish("cru", info=info) == ("cru", None)
    assert visto["wait_load"] is False and visto["model"] == "Org/M"
    assert info["outcome"] == "fallback" and info["reason"] == "carregando modelo"


def test_pre_carga_so_com_o_embarcado_ligado(monkeypatch):
    from wisprflow import polish_local

    pedidos = []
    monkeypatch.setattr(polish_local, "preload", lambda model: pedidos.append(model) or True)
    WisprApp._preload_polish({"polish_enabled": False, "polish_provider": "embedded"})
    WisprApp._preload_polish({"polish_enabled": True, "polish_provider": "openrouter"})
    assert pedidos == []
    WisprApp._preload_polish({"polish_enabled": True, "polish_provider": "embedded"})
    assert pedidos == [polish_local.DEFAULT_EMBEDDED_MODEL]

    def quebra(model):
        raise RuntimeError("x")

    monkeypatch.setattr(polish_local, "preload", quebra)
    WisprApp._preload_polish({"polish_enabled": True, "polish_provider": "embedded"})  # não sobe


def test_copiar_ultimo_ditado_sem_ditado_avisa(quiet):
    _app()._menu_copy_last(None, None)
    assert quiet == ["Nenhum ditado desde que o app abriu."]
