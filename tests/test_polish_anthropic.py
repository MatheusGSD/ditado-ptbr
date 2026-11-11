"""Adaptador da Anthropic do polimento (``polish.ADAPTERS["anthropic"]``), sem rede.

Um cliente falso entra no lugar do SDK (``polish._anthropic_client``); as exceções são as
do SDK de verdade, montadas à mão. Cobre o pedido (``anthropic_params``), a leitura da
resposta (``anthropic_reply``), os motivos de falha no vocabulário único, a chave própria
do provedor, o destino do texto e a ponte da janela. O contrato comum a todo provedor
está em test_polish_provider.py.
"""

import threading
import time
import types

import anthropic
import httpx2
import pytest

from wisprflow import polish, settings
from wisprflow.ui.api import Api

_REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def _response(text="Limpo.", stop_reason="end_turn", thinking=False):
    """Resposta de ``messages.create`` reduzida ao que o adaptador lê."""
    content = [types.SimpleNamespace(type="text", text=text)]
    if thinking:  # com raciocínio ligado a resposta começa por um bloco ``thinking``
        content.insert(0, types.SimpleNamespace(type="thinking", thinking=""))
    return types.SimpleNamespace(stop_reason=stop_reason, content=content)


class FakeClient:
    """Cliente falso do SDK: guarda os pedidos e devolve ``reply`` (ou levanta ``error``)."""

    def __init__(self, reply=None, error=None, delay=0.0):
        self.reply, self.error, self.delay = reply or _response(), error, delay
        self.requests, self.timeouts = [], []
        self.messages = types.SimpleNamespace(create=self._create)

    def with_options(self, *, timeout):
        self.timeouts.append(timeout)
        return self

    def _create(self, **params):
        self.requests.append(params)
        time.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return self.reply


ADAPTER = polish.ADAPTERS["anthropic"]


@pytest.fixture
def client(monkeypatch):
    """Cliente falso no lugar do SDK, com o adaptador já pronto (SDK "carregado")."""
    fake = FakeClient()
    monkeypatch.setattr(polish, "_anthropic_client", lambda api_key: fake)
    monkeypatch.setattr(ADAPTER, "_ready", True)
    return fake


@pytest.fixture
def unloaded(monkeypatch):
    """Adaptador como numa partida do app: SDK ainda não carregado."""
    for name, value in (("_ready", False), ("_loading", False), ("_failed_at", None)):
        monkeypatch.setattr(ADAPTER, name, value)
    return ADAPTER


@pytest.fixture
def prefs(data_dir, monkeypatch):
    """Configurações reais em ``tmp_path``, sem chave vinda do ambiente ou de um ``.env``."""
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.chdir(data_dir)
    return settings.save_settings


HAIKU = polish.provider_for("anthropic", api_key="sk-ant-x")


# --- o pedido ---------------------------------------------------------------------------------


def test_pedido_separa_o_system_e_termina_no_ditado():
    params = polish.anthropic_params(HAIKU, polish.build_messages("oi cru", ["Matheus"]))
    assert params["model"] == polish.DEFAULT_ANTHROPIC_MODEL == "claude-haiku-5-5"
    assert params["system"].startswith(polish.SYSTEM_PROMPT) and "Matheus" in params["system"]
    roles = [turn["role"] for turn in params["messages"]]
    assert "system" not in roles and roles[0] == "user"
    assert all(a != b for a, b in zip(roles, roles[1:], strict=False))  # alterna user/assistant
    assert params["messages"][-1] == {"role": "user", "content": "oi cru"}  # sem prefill
    assert params["max_tokens"] == polish.ANTHROPIC_MAX_TOKENS


def test_pedido_sem_temperatura_e_com_raciocinio_adaptativo_de_esforco_baixo():
    params = polish.anthropic_params(HAIKU, polish.build_messages("oi"))
    # O Haiku 5.5 recusa (400) temperature/top_p/top_k fora do padrão.
    assert not {"temperature", "top_p", "top_k"} & set(params)
    # Escolha do bench do corpus: desligado, o modelo respondeu como assistente.
    assert params["thinking"] == {"type": "adaptive"}
    assert params["output_config"] == {"effort": "low"}


def test_extra_sobrescreve_o_padrao_do_pedido():
    extra = {"thinking": {"type": "disabled"}, "output_config": {"effort": "medium"}}
    provider = polish.provider_for("anthropic", api_key="k", extra=extra)
    params = polish.anthropic_params(provider, polish.build_messages("oi"))
    assert params["thinking"] == {"type": "disabled"}
    assert params["output_config"] == {"effort": "medium"}


# --- a resposta -------------------------------------------------------------------------------


def test_resposta_le_os_blocos_pelo_tipo():
    assert polish.anthropic_reply(_response("Polido.", thinking=True)) == "Polido."


@pytest.mark.parametrize(
    ("stop_reason", "motivo"),
    [("refusal", "recusado pelo modelo"), ("max_tokens", "resposta cortada")],
)
def test_recusa_e_resposta_cortada_nao_viram_texto(client, stop_reason, motivo):
    client.reply = _response("Metade do dita", stop_reason=stop_reason)
    result = polish.polish_with(HAIKU, "cru")
    assert result.text == "cru" and result.reason == motivo
    assert motivo in polish.REASONS


# --- pelo contrato ----------------------------------------------------------------------------


def test_polimento_chama_a_api_com_o_prazo_do_provedor(client):
    text, info, latency = polish.polish_with(HAIKU, " oi cru ", ["Git"])
    assert text == "Limpo."
    assert info == {
        "mode": "polimento",
        "provider": "anthropic",
        "model": "claude-haiku-5-5",
        "outcome": "changed",
    }
    assert latency["polish_provider"] == "anthropic"
    assert client.timeouts == [HAIKU.timeout]
    (request,) = client.requests
    assert request["messages"][-1]["content"] == "oi cru" and "Git" in request["system"]


def test_sem_chave_nem_chama_a_api(client):
    result = polish.polish_with(polish.provider_for("anthropic"), "oi")
    assert result == (
        "oi",
        {
            "mode": "polimento",
            "provider": "anthropic",
            "model": "claude-haiku-5-5",
            "outcome": "fallback",
            "reason": "sem chave",
        },
        {},
    )
    assert client.requests == []


@pytest.mark.parametrize(
    ("erro", "motivo"),
    [
        (anthropic.APITimeoutError(request=_REQUEST), "tempo esgotado"),
        (anthropic.APIConnectionError(request=_REQUEST), "sem conexão"),
        (
            anthropic.AuthenticationError(
                "chave inválida", response=httpx2.Response(401, request=_REQUEST), body=None
            ),
            "HTTP 401",
        ),
        (
            anthropic.RateLimitError(
                "devagar", response=httpx2.Response(429, request=_REQUEST), body=None
            ),
            "HTTP 429",
        ),
        (RuntimeError("defeito"), "erro: RuntimeError"),
    ],
)
def test_falha_do_sdk_vira_motivo_e_cola_o_cru(client, erro, motivo):
    client.error = erro
    result = polish.polish_with(HAIKU, "cru")
    assert result.text == "cru" and result.reason == motivo
    assert result.latency["polish_provider"] == "anthropic"  # a API foi chamada


def test_prazo_total_nao_espera_a_chamada_terminar(client):
    client.delay = 0.5
    provider = polish.provider_for("anthropic", api_key="k", timeout=0.05)
    started = time.perf_counter()
    result = polish.polish_with(provider, "cru")
    assert result.text == "cru" and result.reason == "prazo total"
    assert time.perf_counter() - started < 0.4


# --- chave, Configurações e destino -----------------------------------------------------------


def test_cada_provedor_na_nuvem_tem_a_propria_chave(prefs, monkeypatch):
    prefs({"openrouter_api_key": "sk-or-x"})
    assert polish.current(provider_id="anthropic").missing_key  # a do OpenRouter não serve
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-env")
    assert polish.current(provider_id="anthropic").api_key == "sk-ant-env"
    prefs({"anthropic_api_key": "sk-ant-janela"})  # a da janela vem antes do ambiente
    assert polish.current(provider_id="anthropic").api_key == "sk-ant-janela"
    assert polish.current(provider_id="openrouter").api_key == "sk-or-x"
    assert polish.resolve_api_key({}, "local") is None  # provedor sem chave


def test_chave_do_env_file(prefs, data_dir):
    (data_dir / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-arquivo\n", encoding="utf-8")
    assert polish.resolve_api_key({}, "anthropic") == "sk-ant-arquivo"
    assert polish.resolve_api_key({}) is None  # a do OpenRouter continua ausente


def test_configuracoes_escolhem_o_provedor_e_o_modelo(prefs):
    cfg = prefs({"polish_enabled": True, "polish_provider": "Anthropic"})
    provider = polish.current(cfg)
    assert (provider.id, provider.model, provider.label) == (
        "anthropic",
        "claude-haiku-5-5",
        "Anthropic",
    )
    assert provider.leaves_machine and provider.missing_key
    assert polish.destination(cfg) == "Anthropic"  # a janela não promete "offline"
    cfg = prefs({"anthropic_model": "claude-sonnet-5-5"})
    assert polish.current(cfg).model == "claude-sonnet-5-5"
    # Igual ao padrão do catálogo = "" no arquivo: um padrão novo chega a quem não escolheu.
    assert prefs({"anthropic_model": "claude-haiku-5-5"})["anthropic_model"] == ""


def test_porta_do_ditado_usa_a_anthropic_escolhida(prefs, client):
    prefs({"polish_enabled": True, "polish_provider": "anthropic", "anthropic_api_key": "k"})
    result = polish.polish_dictation("oi cru")
    assert result.text == "Limpo." and result.info["provider"] == "anthropic"


# --- pré-carga --------------------------------------------------------------------------------


def _wait(condition, timeout=2.0):
    deadline = time.perf_counter() + timeout
    while not condition() and time.perf_counter() < deadline:
        time.sleep(0.01)
    return condition()


def test_pre_carga_sobe_o_sdk_uma_vez_e_abre_a_conexao(unloaded, monkeypatch):
    warmed = []
    fake = FakeClient()
    fake.models = types.SimpleNamespace(retrieve=warmed.append)
    monkeypatch.setattr(polish, "_anthropic_client", lambda api_key: fake)
    assert unloaded.preload(polish.provider_for("anthropic")) is False  # sem chave: nada a fazer
    assert unloaded.preload(HAIKU) is True
    assert _wait(lambda: unloaded._ready and not unloaded._loading)
    assert warmed == ["claude-haiku-5-5"]  # consulta ao modelo: sem tokens, sem texto do usuário
    assert fake.requests == []  # nenhum pedido de polimento
    assert unloaded.preload(HAIKU) is False  # já pronto


def test_falha_no_aquecimento_nao_impede_o_polimento(unloaded, monkeypatch):
    def offline(model):
        raise anthropic.APIConnectionError(request=_REQUEST)

    fake = FakeClient()
    fake.models = types.SimpleNamespace(retrieve=offline)
    monkeypatch.setattr(polish, "_anthropic_client", lambda api_key: fake)
    unloaded.prepare(HAIKU)
    assert polish.polish_with(HAIKU, "cru").text == "Limpo."


def test_ditado_nao_espera_o_sdk_carregar(unloaded, monkeypatch):
    release = threading.Event()
    fake = FakeClient()
    fake.models = types.SimpleNamespace(retrieve=lambda model: None)

    def slow_import(api_key):
        release.wait(2)  # o import do SDK pode levar dezenas de segundos
        return fake

    monkeypatch.setattr(polish, "_anthropic_client", slow_import)
    started = time.perf_counter()
    result = polish.polish_with(HAIKU, "cru")  # o 1º ditado dispara a carga e segue
    assert time.perf_counter() - started < 0.5
    assert result.text == "cru" and result.reason == "carregando modelo"
    assert result.latency == {}  # nenhum LLM rodou: não entra na latência do polimento
    assert polish.polish_with(HAIKU, "cru").reason == "carregando modelo"  # ainda subindo
    release.set()
    assert _wait(lambda: unloaded._ready and not unloaded._loading)
    assert polish.polish_with(HAIKU, "cru").text == "Limpo."


def test_sdk_que_nao_carrega_nao_e_tentado_a_cada_ditado(unloaded, monkeypatch):
    attempts = []

    def broken(api_key):
        attempts.append(api_key)
        raise ImportError("sem o pacote anthropic")

    monkeypatch.setattr(polish, "_anthropic_client", broken)
    assert polish.polish_with(HAIKU, "cru").reason == "carregando modelo"
    assert _wait(lambda: unloaded._failed_at is not None and not unloaded._loading)
    for _ in range(3):
        result = polish.polish_with(HAIKU, "cru")
        assert result.text == "cru" and result.reason == "modelo indisponível"
    assert len(attempts) == 1  # sem tempestade de novas tentativas
    monkeypatch.setattr(unloaded, "_failed_at", time.monotonic() - unloaded.RETRY_AFTER_S - 1)
    assert unloaded.preload(HAIKU) is True  # passado o intervalo, tenta de novo
    assert _wait(lambda: len(attempts) == 2 and not unloaded._loading)


# --- janela -----------------------------------------------------------------------------------


def test_janela_grava_a_chave_e_nunca_a_devolve(prefs):
    api = Api()
    p = api.get_polish()
    assert p["anthropic_key_set"] is False and p["anthropic_model"] == "claude-haiku-5-5"
    assert p["anthropic_models"] == list(polish.CATALOG["anthropic"].suggested_models)
    r = api.set_polish({"polish_provider": "anthropic", "anthropic_api_key": "sk-ant-secreta"})
    assert r["provider"] == "anthropic" and r["anthropic_key_set"] is True
    assert r["key_set"] is False  # a chave do OpenRouter é outra
    assert "sk-ant-secreta" not in repr(r)
    assert "anthropic_api_key" not in api.get_settings()
    # O JS devolvendo o que leu não apaga o segredo; apagar é pedido explícito.
    assert api.save_settings({"anthropic_api_key": "", "device": "cpu"})["ok"] is True
    assert settings.load_settings()["anthropic_api_key"] == "sk-ant-secreta"
    assert api.set_polish({"anthropic_api_key": ""})["anthropic_key_set"] is False
