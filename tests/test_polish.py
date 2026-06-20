"""Testes do polimento por LLM (wisprflow.polish) — sem rede real.

O ``urllib.request.urlopen`` é mockado. Foco: degradação graciosa (sempre devolve
o texto cru em falha), forma do payload/headers, e a ordem de resolução da chave.
"""

import json

from wisprflow import polish


class _Resp:
    """Context manager mínimo imitando a resposta do urlopen."""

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


# --- caminho feliz + forma da requisição ---


def test_polish_sucesso_e_payload(monkeypatch):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["req"] = req
        captured["timeout"] = timeout
        return _Resp(_ok("Texto limpo."))

    monkeypatch.setattr(polish.urllib.request, "urlopen", fake_urlopen)
    out = polish.polish("ãã texto sujo né", model="vendor/x", api_key="KEY", timeout=5)
    assert out == "Texto limpo."

    req = captured["req"]
    assert req.get_header("Authorization") == "Bearer KEY"
    assert captured["timeout"] == 5
    body = json.loads(req.data)
    assert body["model"] == "vendor/x"
    assert body["messages"][0]["role"] == "system"
    assert body["messages"][-1]["content"] == "ãã texto sujo né"


# --- degradação graciosa: qualquer problema → texto cru ---


def test_polish_excecao_devolve_cru(monkeypatch):
    def boom(req, timeout=None):
        raise OSError("timeout")

    monkeypatch.setattr(polish.urllib.request, "urlopen", boom)
    assert polish.polish("oi cru", api_key="KEY") == "oi cru"


def test_polish_json_invalido_devolve_cru(monkeypatch):
    monkeypatch.setattr(polish.urllib.request, "urlopen", lambda req, timeout=None: _Resp(b"nao e json"))
    assert polish.polish("oi cru", api_key="KEY") == "oi cru"


def test_polish_resposta_sem_choices_devolve_cru(monkeypatch):
    monkeypatch.setattr(
        polish.urllib.request, "urlopen", lambda req, timeout=None: _Resp(json.dumps({}).encode())
    )
    assert polish.polish("oi cru", api_key="KEY") == "oi cru"


def test_polish_resposta_vazia_devolve_cru(monkeypatch):
    monkeypatch.setattr(polish.urllib.request, "urlopen", lambda req, timeout=None: _Resp(_ok("   ")))
    assert polish.polish("oi cru", api_key="KEY") == "oi cru"


# --- guarda: sem texto ou sem chave NÃO chama a rede ---


def test_polish_sem_chamada_quando_vazio_ou_sem_chave(monkeypatch):
    calls = {"n": 0}

    def counting(req, timeout=None):
        calls["n"] += 1
        return _Resp(_ok("x"))

    monkeypatch.setattr(polish.urllib.request, "urlopen", counting)
    assert polish.polish("", api_key="KEY") == ""
    assert polish.polish("   ", api_key="KEY") == ""
    assert polish.polish("oi", api_key=None) == "oi"
    assert polish.polish("oi", api_key="") == "oi"
    assert calls["n"] == 0


# --- resolução da chave: settings → env → .env ---


def test_resolve_key_settings_tem_prioridade(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "env-key")
    assert polish.resolve_api_key({"openrouter_api_key": "set-key"}) == "set-key"


def test_resolve_key_env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # sem .env aqui
    monkeypatch.setenv("OPENROUTER_API_KEY", "env-key")
    assert polish.resolve_api_key({}) == "env-key"
    assert polish.resolve_api_key(None) == "env-key"


def test_resolve_key_dotenv(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text('OPENROUTER_API_KEY="dotenv-key"\n', encoding="utf-8")
    assert polish.resolve_api_key({}) == "dotenv-key"


def test_resolve_key_none(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)  # sem .env, sem env var
    assert polish.resolve_api_key({}) is None


def test_resolve_key_dotenv_comentario_inline(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("OPENROUTER_API_KEY=abc123  # minha chave\n", encoding="utf-8")
    assert polish.resolve_api_key({}) == "abc123"  # comentário inline não vaza p/ a chave


def test_resolve_key_dotenv_export_e_espacos(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("export OPENROUTER_API_KEY = xyz\n", encoding="utf-8")
    assert polish.resolve_api_key({}) == "xyz"


def test_resolve_key_dotenv_bom(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_bytes("﻿OPENROUTER_API_KEY=withbom\n".encode())
    assert polish.resolve_api_key({}) == "withbom"
