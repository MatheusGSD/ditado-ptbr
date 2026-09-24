"""Integração ponta a ponta do polimento: front (``Api.set_polish``) → ``settings.json``
real → back (``WisprApp._maybe_polish``), **sem mockar o módulo ``settings``**.

Diferente de ``test_app_polish.py`` (que mocka ``settings.load_settings`` p/ isolar só
o dispatch), aqui a UI grava o ``settings.json`` de verdade e o worker o relê. Isso prova
que ligar/desligar/trocar provedor na janela vale no **próximo ditado** cruzando o arquivo
compartilhado: a UI e a bandeja rodam em processos separados, mas ambos passam pelo mesmo
módulo ``settings`` (fonte de verdade única). Só o limite real de rede/modelo é mockado.
"""

import json

import pytest

# exc_type=ImportError: pula em Linux headless (pynput levanta ImportError "platform not
# supported"; o importorskip do pytest ≥8.2 re-levanta sem este parâmetro). Ver test_hotkey.
pytest.importorskip("pynput.keyboard", exc_type=ImportError)

from wisprflow import polish, polish_local, settings  # noqa: E402
from wisprflow.app import WisprApp  # noqa: E402
from wisprflow.ui.api import Api  # noqa: E402


class _Resp:
    """Context manager mínimo imitando a resposta do urlopen (igual test_polish)."""

    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _ok(content: str) -> bytes:
    return json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8")


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """``settings.json``/``status.json`` reais em tmp_path; sem chave de env/.env vazando.

    Redireciona só os PATHS do módulo (não as funções) — ``save_settings``/``load_settings``
    seguem reais. ``chdir`` + ``delenv`` garantem que ``resolve_api_key`` não pegue um ``.env``
    ou variável de ambiente reais do dev (a prioridade é settings, mas isto é determinístico).
    """
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(settings, "STATUS_FILE", tmp_path / "status.json")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _app():
    return object.__new__(WisprApp)  # sem __init__ → não cria Recorder/sounddevice/modelo


# --- toggle OFF: o back relê o que a UI gravou e NEM chama o LLM ---


def test_e2e_toggle_off_nao_chama_llm(isolated, monkeypatch):
    calls = {"n": 0}

    def fake_urlopen(req, timeout=None):
        calls["n"] += 1
        return _Resp(_ok("X"))

    monkeypatch.setattr(polish.urllib.request, "urlopen", fake_urlopen)
    Api().set_polish({"polish_enabled": False})  # UI grava o settings.json real
    assert _app()._maybe_polish("oi cru") == ("oi cru", None)  # back relê: não poliu
    assert calls["n"] == 0  # desligado → nem tocou a rede


# --- toggle ON (openrouter): a UI grava modelo+chave, o back usa EXATAMENTE isso ---


def test_e2e_toggle_on_openrouter_usa_modelo_e_chave_da_ui(isolated, monkeypatch):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["req"] = req
        return _Resp(_ok("Polido."))

    monkeypatch.setattr(polish.urllib.request, "urlopen", fake_urlopen)
    Api().set_polish(
        {
            "polish_enabled": True,
            "polish_provider": "openrouter",
            "openrouter_model": "vendor/x",
            "openrouter_api_key": "sk-test",
        }
    )
    assert _app()._maybe_polish("ãã cru") == ("Polido.", "Polido.")
    req = captured["req"]
    assert req.get_header("Authorization") == "Bearer sk-test"  # chave da UI chegou ao back
    assert json.loads(req.data)["model"] == "vendor/x"  # modelo da UI chegou ao back


# --- liga, depois desliga: o back acompanha A QUENTE (relê a cada chamada, sem reiniciar) ---


def test_e2e_liga_depois_desliga_acompanha_a_quente(isolated, monkeypatch):
    monkeypatch.setattr(
        polish.urllib.request, "urlopen", lambda req, timeout=None: _Resp(_ok("Polido."))
    )
    api = Api()
    api.set_polish(
        {
            "polish_enabled": True,
            "polish_provider": "openrouter",
            "openrouter_model": "m",
            "openrouter_api_key": "sk-test",
        }
    )
    assert _app()._maybe_polish("cru")[0] == "Polido."  # ligado → poliu
    api.set_polish({"polish_enabled": False})  # UI desliga
    assert _app()._maybe_polish("cru") == ("cru", None)  # back já não poliu (sem reiniciar)


# --- troca de provedor (→ local) persiste e dispensa chave ---


def test_e2e_troca_para_local_dispensa_chave(isolated, monkeypatch):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["req"] = req
        return _Resp(_ok("Local."))

    monkeypatch.setattr(polish.urllib.request, "urlopen", fake_urlopen)
    Api().set_polish({"polish_enabled": True, "polish_provider": "local"})
    assert _app()._maybe_polish("cru") == ("Local.", "Local.")
    req = captured["req"]
    assert req.get_header("Authorization") is None  # servidor local não recebe chave
    assert req.full_url == polish.DEFAULT_LOCAL_ENDPOINT  # endpoint local persistido pela UI


# --- provedor embarcado: a UI seleciona, o back roteia p/ polish_local com o modelo escolhido ---


def test_e2e_embedded_roteia_para_polish_local(isolated, monkeypatch):
    visto = {}

    def fake_embedded(text, *, model, **kw):  # limite do MODELO (HF), não do settings
        visto["model"] = model
        return "Embarcado."

    monkeypatch.setattr(
        polish_local, "polish_with_reason", lambda text, **kw: (fake_embedded(text, **kw), None)
    )
    Api().set_polish(
        {"polish_enabled": True, "polish_provider": "embedded", "embedded_model": "Org/Modelo"}
    )
    assert _app()._maybe_polish("cru") == ("Embarcado.", "Embarcado.")
    assert visto["model"] == "Org/Modelo"  # modelo embarcado escolhido na UI chegou ao back
