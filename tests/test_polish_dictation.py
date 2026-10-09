"""Porta de polimento do ditado (``polish.polish_dictation``) — sem rede, teclado ou modelo.

O ``settings.load_settings`` é substituído para escolher modo/provedor; os provedores
(``polish.polish_with_reason``, ``polish_local.polish_with_reason``) ou o ``urlopen`` são
falsos. Cobre o despacho por provedor, o desfecho registrado em ``info``, a latência só
com LLM chamado e o gancho ``on_llm_start`` (status "polindo" do app).
"""

import urllib.error

import pytest

from wisprflow import polish, polish_local, settings


def _cfg(monkeypatch, **cfg):
    monkeypatch.setattr(settings, "load_settings", lambda: dict(cfg))


def _provider(monkeypatch, module, answer=None, seen=None):
    """Troca o ``polish_with_reason`` de ``module`` por um falso que guarda os kwargs."""

    def fake(text, **kw):
        if seen is not None:
            seen.update(kw, text=text)
        return answer if answer is not None else ("Limpo.", None)

    monkeypatch.setattr(module, "polish_with_reason", fake)


def _never(*a, **k):
    pytest.fail("não deveria chamar este provedor")


class Starts:
    """Gancho ``on_llm_start`` que conta as chamadas."""

    def __init__(self):
        self.n = 0

    def __call__(self):
        self.n += 1


# --- desligado / sem chave: nenhum LLM chamado ------------------------------------------


def test_desligado_nao_chama_llm_e_registra_so_o_modo(monkeypatch):
    _cfg(monkeypatch, polish_enabled=False)
    monkeypatch.setattr(polish, "polish_with_reason", _never)
    starts = Starts()
    assert polish.polish_dictation("oi", on_llm_start=starts) == ("oi", {"mode": "rapido"}, {})
    assert starts.n == 0  # sem "polindo" quando nada vai ser polido


def test_nuvem_sem_chave_e_fallback_sem_chamar_o_llm(monkeypatch):
    _cfg(monkeypatch, polish_enabled=True, openrouter_model="m")
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg: None)
    monkeypatch.setattr(polish, "polish_with_reason", _never)
    starts = Starts()
    text, info, latency = polish.polish_dictation("oi", on_llm_start=starts)
    assert text == "oi"
    assert info == {
        "mode": "polimento",
        "provider": "openrouter",
        "model": "m",
        "outcome": "fallback",
        "reason": "sem chave",
    }
    assert latency == {} and starts.n == 0


# --- desfecho e latência com o LLM chamado -----------------------------------------------


@pytest.mark.parametrize(
    ("resposta", "desfecho"),
    [
        (("Polido.", None), {"outcome": "changed"}),
        (("cru", None), {"outcome": "unchanged"}),  # inalterado de verdade ≠ falha
        (("cru", "prazo total"), {"outcome": "fallback", "reason": "prazo total"}),
    ],
)
def test_desfecho_distingue_inalterado_de_falha(monkeypatch, resposta, desfecho):
    _cfg(monkeypatch, polish_enabled=True, openrouter_model="m")
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg: "KEY")
    _provider(monkeypatch, polish, answer=resposta)
    starts = Starts()
    text, info, latency = polish.polish_dictation("cru", on_llm_start=starts)
    assert text == resposta[0]
    assert info == {"mode": "polimento", "provider": "openrouter", "model": "m", **desfecho}
    assert list(latency) == ["polish", "polish_provider"]  # ordem gravada no histórico
    assert isinstance(latency["polish"], float) and latency["polish_provider"] == "openrouter"
    assert starts.n == 1  # "polindo" exatamente quando o LLM vai ser chamado


def test_nuvem_usa_modelo_padrao_chave_e_prazo(monkeypatch):
    _cfg(monkeypatch, polish_enabled=True)
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg: "KEY")
    seen = {}
    _provider(monkeypatch, polish, seen=seen)
    polish.polish_dictation("cru")
    assert seen["model"] == polish.DEFAULT_MODEL
    assert seen["api_key"] == "KEY"
    assert seen["endpoint"] == polish.OPENROUTER_ENDPOINT
    assert seen["timeout"] == polish.DEFAULT_TIMEOUT


# --- provedores ---------------------------------------------------------------------------


def test_local_segue_sem_chave(monkeypatch):
    """provider=local → endpoint/modelo/prazo locais, api_key=None, SEM consultar a chave."""
    _cfg(monkeypatch, polish_enabled=True, polish_provider="local")
    monkeypatch.setattr(polish, "resolve_api_key", _never)
    seen = {}
    _provider(monkeypatch, polish, seen=seen)
    text, info, latency = polish.polish_dictation("cru")
    assert text == "Limpo." and info["provider"] == "local"
    assert latency["polish_provider"] == "local"
    assert seen["api_key"] is None
    assert seen["endpoint"] == polish.DEFAULT_LOCAL_ENDPOINT
    assert seen["model"] == polish.DEFAULT_LOCAL_MODEL
    assert seen["timeout"] == polish.DEFAULT_LOCAL_TIMEOUT


def test_servidor_local_fora_do_ar_devolve_o_cru(monkeypatch):
    # Offline de verdade: o provedor "local" sem servidor rodando → cru, com o motivo.
    _cfg(monkeypatch, polish_enabled=True, polish_provider="local")

    def recusa(req, timeout=None):
        raise urllib.error.URLError(ConnectionRefusedError("recusada"))

    monkeypatch.setattr(polish.urllib.request, "urlopen", recusa)
    text, info, _ = polish.polish_dictation("texto cru")
    assert text == "texto cru"
    assert info["outcome"] == "fallback" and info["reason"] == "sem conexão"


def test_erro_http_do_provedor_devolve_o_cru(monkeypatch):
    _cfg(monkeypatch, polish_enabled=True)
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg: "KEY")

    def erro(req, timeout=None):
        raise urllib.error.HTTPError("u", 503, "indisponível", None, None)

    monkeypatch.setattr(polish.urllib.request, "urlopen", erro)
    text, info, _ = polish.polish_dictation("texto cru")
    assert text == "texto cru" and info["reason"] == "HTTP 503"


def test_embarcado_usa_polish_local_sem_esperar_o_carregamento(monkeypatch):
    _cfg(monkeypatch, polish_enabled=True, polish_provider="embedded", embedded_model="Org/M")
    monkeypatch.setattr(polish, "polish_with_reason", _never)  # nada de HTTP
    seen = {}
    _provider(monkeypatch, polish_local, answer=("cru", "carregando modelo"), seen=seen)
    starts = Starts()
    text, info, latency = polish.polish_dictation("cru", on_llm_start=starts)
    assert text == "cru"
    assert seen["wait_load"] is False and seen["model"] == "Org/M"
    assert info == {
        "mode": "polimento",
        "provider": "embedded",
        "model": "Org/M",
        "outcome": "fallback",
        "reason": "carregando modelo",
    }
    assert latency["polish_provider"] == "embedded" and starts.n == 1


def test_embarcado_usa_o_modelo_padrao(monkeypatch):
    _cfg(monkeypatch, polish_enabled=True, polish_provider="embedded")
    seen = {}
    _provider(monkeypatch, polish_local, seen=seen)
    assert polish.polish_dictation("cru")[0] == "Limpo."
    assert seen["model"] == polish_local.DEFAULT_EMBEDDED_MODEL


# --- vocabulário do dicionário pessoal chega ao provedor -----------------------------------


@pytest.mark.parametrize(
    ("cfg", "module"),
    [
        ({"polish_enabled": True}, polish),
        ({"polish_enabled": True, "polish_provider": "local"}, polish),
        ({"polish_enabled": True, "polish_provider": "embedded"}, polish_local),
    ],
)
def test_termos_chegam_ao_provedor(monkeypatch, cfg, module):
    _cfg(monkeypatch, **cfg)
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg: "KEY")
    seen = {}
    _provider(monkeypatch, module, seen=seen)
    polish.polish_dictation("cru", ["Git", "Matheus"])
    assert seen["terms"] == ["Git", "Matheus"] and seen["text"] == "cru"


# --- Configurações relidas a cada ditado ---------------------------------------------------


def test_troca_de_modo_vale_na_proxima_chamada(monkeypatch):
    modos = iter([True, False])  # a bandeja desliga o polimento entre dois ditados
    monkeypatch.setattr(settings, "load_settings", lambda: {"polish_enabled": next(modos)})
    monkeypatch.setattr(polish, "resolve_api_key", lambda cfg: "KEY")
    _provider(monkeypatch, polish, answer=("Polido.", None))
    assert polish.polish_dictation("cru")[0] == "Polido."
    assert polish.polish_dictation("cru") == ("cru", {"mode": "rapido"}, {})
