"""Contrato do provedor de polimento (``wisprflow.polish``), testado na interface do módulo.

Um adaptador falso entra no lugar dos reais (``polish.ADAPTERS``) — o segundo lado da
costura: o que vale aqui vale para todo provedor. Cobre o contrato (espaços, texto
vazio, nunca levantar, limpeza e guardas da resposta, motivos, "sem chave", info /
latência / desfecho), a porta do ditado lendo as Configurações reais (``data_dir``), a
resolução do provedor, o catálogo e o aviso de Configurações (re)lidas (pré-carga).
Os adaptadores reais têm testes próprios (test_polish.py: HTTP; test_polish_local.py:
embarcado).
"""

import urllib.error

import pytest

from wisprflow import polish, polish_local, settings


class FakeAdapter:
    """Adaptador falso: devolve ``reply`` (ou levanta ``error``) e guarda as chamadas."""

    def __init__(self, reply="Limpo.", error=None, log=None):
        self.reply, self.error, self.log = reply, error, log
        self.calls, self.prepared, self.preloaded = [], [], []

    def generate(self, provider, messages, text):
        if self.log is not None:
            self.log.append("generate")
        self.calls.append({"provider": provider, "messages": messages, "text": text})
        if self.error is not None:
            raise self.error
        return self.reply

    def prepare(self, provider):
        self.prepared.append(provider)

    def preload(self, provider):
        self.preloaded.append(provider)
        return True


@pytest.fixture
def fake(monkeypatch):
    """O mesmo adaptador falso para todos os provedores do catálogo."""
    adapter = FakeAdapter()
    for pid in polish.PROVIDERS:
        monkeypatch.setitem(polish.ADAPTERS, pid, adapter)
    return adapter


@pytest.fixture
def prefs(data_dir, monkeypatch):
    """Configurações reais em ``tmp_path``, sem chave vinda do ambiente ou de um ``.env``."""
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.chdir(data_dir)
    return settings.save_settings


class Starts:
    """Gancho ``on_llm_start`` que conta as chamadas (e registra a ordem em ``log``)."""

    def __init__(self, log=None):
        self.n, self.log = 0, log

    def __call__(self):
        self.n += 1
        if self.log is not None:
            self.log.append("start")


LOCAL = polish.provider_for("local")  # HTTP sem chave na própria máquina: sempre tentado


def _info(provider, **desfecho):
    """``model_info["polish"]`` esperado com polimento ligado."""
    return {"mode": "polimento", "provider": provider.id, "model": provider.model, **desfecho}


# --- contrato: entrada ----------------------------------------------------------------------


def test_transcricao_chega_sem_espacos_nas_pontas(fake):
    result = polish.polish_with(LOCAL, "  oi cru \n")
    call = fake.calls[0]
    assert call["text"] == "oi cru"
    assert call["messages"][-1] == {"role": "user", "content": "oi cru"}
    assert result.text == "Limpo."


@pytest.mark.parametrize("vazio", ["", "   ", None])
def test_transcricao_vazia_nao_chama_ninguem(fake, vazio):
    result = polish.polish_with(LOCAL, vazio)
    assert result == ("", {**_info(LOCAL), "outcome": "unchanged"}, {})
    assert fake.calls == []


def test_vocabulario_vai_para_as_mensagens(fake):
    polish.polish_with(LOCAL, "cru", ["Git", "Matheus"])
    system = fake.calls[0]["messages"][0]
    assert system["role"] == "system" and "Git" in system["content"]
    assert "Matheus" in system["content"]


# --- contrato: "sem chave" decidido uma vez ----------------------------------------------------


def test_nuvem_sem_chave_nem_chama_o_adaptador(fake):
    provider = polish.provider_for("openrouter", model="m")
    result = polish.polish_with(provider, " oi ")
    assert result == ("oi", _info(provider, outcome="fallback", reason="sem chave"), {})
    assert fake.calls == []  # sem latência: nenhum modelo chamado
    remoto = polish.provider_for("local", endpoint="https://example.com/v1/chat/completions")
    assert polish.polish_with(remoto, "oi").reason == "sem chave"  # "local" fora da máquina
    assert fake.calls == []


# --- contrato: resposta -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("resposta", "texto", "desfecho"),
    [
        ("Polido.", "Polido.", {"outcome": "changed"}),
        ("cru", "cru", {"outcome": "unchanged"}),  # inalterado de verdade ≠ falha
        ('<think>hmm</think>"Polido."', "Polido.", {"outcome": "changed"}),  # limpeza
        ("  ", "cru", {"outcome": "fallback", "reason": "resposta vazia"}),
        (None, "cru", {"outcome": "fallback", "reason": "resposta vazia"}),
        ("x" * 200, "cru", {"outcome": "fallback", "reason": "saída desproporcional"}),
        (123, "cru", {"outcome": "fallback", "reason": "erro: TypeError"}),  # nem é texto
    ],
)
def test_resposta_passa_pela_limpeza_e_pelas_guardas(fake, resposta, texto, desfecho):
    fake.reply = resposta
    text, info, latency = polish.polish_with(LOCAL, "cru")
    assert text == texto
    assert info == _info(LOCAL, **desfecho)
    assert list(latency) == ["polish", "polish_provider"]  # ordem gravada no histórico
    assert isinstance(latency["polish"], float) and latency["polish_provider"] == "local"


def test_comando_de_voz_perdido_volta_ao_cru(fake):
    fake.reply = "O relatório fica na pasta."  # comeu o "apaga isso" (conteúdo, não ação)
    result = polish.polish_with(LOCAL, "o relatório fica na pasta apaga isso")
    assert result.text == "o relatório fica na pasta apaga isso"
    assert result.reason == "comando de voz perdido"


# --- contrato: falhas do adaptador viram motivo, nunca exceção --------------------------------


@pytest.mark.parametrize(
    ("erro", "motivo"),
    [
        (polish.DeadlineExceeded("lento"), "prazo total"),
        (polish.UnexpectedResponse("sem choices"), "resposta inesperada"),
        (urllib.error.HTTPError("u", 503, "x", None, None), "HTTP 503"),
        (urllib.error.URLError(ConnectionRefusedError("recusada")), "sem conexão"),
        (TimeoutError("socket"), "tempo esgotado"),
        (RuntimeError("OOM"), "erro: RuntimeError"),
    ],
)
def test_falha_do_adaptador_devolve_o_cru_com_o_motivo(fake, erro, motivo):
    fake.error = erro
    text, info, latency = polish.polish_with(LOCAL, " texto cru ")
    assert text == "texto cru"
    assert info == _info(LOCAL, outcome="fallback", reason=motivo)
    assert latency["polish_provider"] == "local"  # o adaptador foi chamado


@pytest.mark.parametrize(
    ("loading", "motivo"), [(True, "carregando modelo"), (False, "modelo indisponível")]
)
def test_modelo_nao_pronto_devolve_o_cru_sem_latencia(fake, loading, motivo):
    # Nenhum LLM rodou: sem latência de polimento (não entra no P50 como ~0 s).
    fake.error = polish.NotReady(loading=loading)
    text, info, latency = polish.polish_with(LOCAL, " texto cru ")
    assert text == "texto cru"
    assert info == _info(LOCAL, outcome="fallback", reason=motivo)
    assert latency == {}


def test_motivos_usam_o_vocabulario_unico(fake):
    for erro in (polish.DeadlineExceeded(), polish.NotReady(True), polish.NotReady(False)):
        fake.error = erro
        assert polish.polish_with(LOCAL, "cru").reason in polish.REASONS


def test_adaptador_desconhecido_nao_levanta():
    provider = polish.Provider(id="inexistente", model="m", timeout=1.0)
    assert polish.polish_with(provider, "cru").reason == "erro: KeyError"


def test_resultado_desempacota_como_a_porta_do_pipeline(fake):
    result = polish.polish_with(LOCAL, "cru")
    text, info, latency = result
    assert (text, info, latency) == (result.text, result.info, result.latency)
    assert result.reason is None


def test_explicito_nao_le_as_configuracoes(fake, monkeypatch):
    monkeypatch.setattr(settings, "load_settings", lambda: pytest.fail("leu as Configurações"))
    provider = polish.provider_for("embedded", model="Org/M", device="cpu")
    assert polish.polish_with(provider, "cru").text == "Limpo."
    polish.prepare(provider)
    assert fake.prepared == [provider]  # carga bloqueante do bench, pelo adaptador


# --- porta do ditado (Configurações do momento) ------------------------------------------------


def test_desligado_nao_chama_o_adaptador(fake, prefs):
    starts = Starts()
    assert polish.polish_dictation(" oi ", on_llm_start=starts) == (" oi ", {"mode": "rapido"}, {})
    assert fake.calls == [] and starts.n == 0  # sem "polindo" quando nada vai ser polido


def test_ligado_sem_chave_registra_sem_chave(fake, prefs):
    prefs({"polish_enabled": True, "openrouter_model": "m"})
    starts = Starts()
    text, info, latency = polish.polish_dictation("oi", on_llm_start=starts)
    assert (text, latency) == ("oi", {})
    assert info == {
        "mode": "polimento",
        "provider": "openrouter",
        "model": "m",
        "outcome": "fallback",
        "reason": "sem chave",
    }
    assert fake.calls == [] and starts.n == 0


def test_aviso_de_inicio_vem_antes_do_adaptador(prefs, monkeypatch):
    log = []
    monkeypatch.setitem(polish.ADAPTERS, "local", FakeAdapter(log=log))
    prefs({"polish_enabled": True, "polish_provider": "local"})
    starts = Starts(log)
    assert polish.polish_dictation("cru", on_llm_start=starts).text == "Limpo."
    assert log == ["start", "generate"] and starts.n == 1


def test_aviso_de_inicio_com_defeito_nao_impede_o_polimento(fake, prefs):
    prefs({"polish_enabled": True, "polish_provider": "local"})

    def quebra():
        raise OSError("status.json preso")

    assert polish.polish_dictation("cru", on_llm_start=quebra).text == "Limpo."


def test_porta_usa_o_provedor_escolhido(fake, prefs):
    prefs({"polish_enabled": True, "polish_provider": "local", "local_model": "qwen3:1.7b"})
    text, info, latency = polish.polish_dictation("cru", ["Git"])
    provider = fake.calls[0]["provider"]
    assert provider == polish.provider_for("local", model="qwen3:1.7b")
    assert info == _info(provider, outcome="changed") and text == "Limpo."
    assert latency["polish_provider"] == "local"
    assert "Git" in fake.calls[0]["messages"][0]["content"]


def test_troca_de_modo_vale_na_proxima_chamada(fake, prefs):
    prefs({"polish_enabled": True, "polish_provider": "local"})
    assert polish.polish_dictation("cru").text == "Limpo."
    prefs({"polish_enabled": False})  # a bandeja desliga o polimento entre dois ditados
    assert polish.polish_dictation("cru") == ("cru", {"mode": "rapido"}, {})


# --- resolução do provedor a partir das Configurações -----------------------------------------


def test_sem_escolhas_usa_os_padroes(prefs):
    assert polish.current() == polish.provider_for("openrouter")  # sem chave no ambiente
    assert polish.current(provider_id="local") == polish.provider_for("local")
    assert polish.current(provider_id="embedded") == polish.provider_for("embedded")


def test_escolhas_do_usuario(prefs):
    prefs(
        {
            "openrouter_model": "vendor/x",
            "openrouter_api_key": " sk-ui ",
            "local_endpoint": "http://127.0.0.1:8080/v1/chat/completions",
            "local_model": "qwen3:1.7b",
            "embedded_model": "Org/M",
            "device": "cpu",
        }
    )
    cloud = polish.current()
    assert (cloud.model, cloud.api_key) == ("vendor/x", "sk-ui")
    assert cloud.timeout == polish.DEFAULT_TIMEOUT
    local = polish.current(provider_id="local")
    assert local.endpoint == "http://127.0.0.1:8080/v1/chat/completions"
    assert (local.model, local.api_key) == ("qwen3:1.7b", None)
    embedded = polish.current(provider_id="embedded")
    assert (embedded.model, embedded.device) == ("Org/M", "cpu")  # mesmo device do Whisper
    assert embedded.timeout == polish_local.DEFAULT_EMBEDDED_TIMEOUT_S


def test_chave_do_ambiente_quando_a_janela_nao_tem(prefs, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "env-key")
    assert polish.current().api_key == "env-key"


def test_dispositivo_automatico_fica_a_cargo_do_carregador(prefs):
    prefs({"polish_provider": "embedded", "device": "auto"})
    assert polish.current().device is None  # None → config.get_device(), como o Whisper


@pytest.mark.parametrize("valor", ["", "   ", None])
def test_texto_vazio_nas_configuracoes_e_o_padrao(prefs, valor):
    prefs({"openrouter_model": valor, "local_endpoint": valor, "local_model": valor})
    assert polish.current().model == polish.DEFAULT_MODEL
    local = polish.current(provider_id="local")
    assert (local.endpoint, local.model) == (
        polish.DEFAULT_LOCAL_ENDPOINT,
        polish.DEFAULT_LOCAL_MODEL,
    )


@pytest.mark.parametrize("valor", ["", "foo", None, ["embedded"]])
def test_provedor_desconhecido_vira_o_padrao(valor):
    assert polish.current({"polish_provider": valor}).id == polish.DEFAULT_PROVIDER


# --- para onde o texto sai (privacidade na janela) ---------------------------------------------


@pytest.mark.parametrize(
    ("escolhas", "destino"),
    [
        ({"polish_enabled": False}, ""),  # desligado: nada sai, nem com a nuvem escolhida
        ({"polish_enabled": True}, "OpenRouter"),  # o padrão é a nuvem, mesmo sem chave
        ({"polish_enabled": True, "polish_provider": "embedded"}, ""),
        ({"polish_enabled": True, "polish_provider": "local"}, ""),  # localhost
        (
            {
                "polish_enabled": True,
                "polish_provider": "local",
                "local_endpoint": "http://192.168.0.5:11434/v1/chat/completions",
            },
            "192.168.0.5",
        ),
    ],
)
def test_destino_do_texto_dos_ditados(prefs, escolhas, destino):
    prefs(escolhas)
    assert polish.destination() == destino


def test_sai_da_maquina_so_http_para_fora():
    assert polish.provider_for("openrouter").leaves_machine
    assert not polish.provider_for("local").leaves_machine
    assert polish.provider_for("local", endpoint="http://10.0.0.2:8080/v1").leaves_machine
    assert not polish.provider_for("embedded").leaves_machine


# --- catálogo ---------------------------------------------------------------------------------


def test_catalogo_ids_rotulos_e_padroes():
    assert set(polish.PROVIDERS) == {"embedded", "local", "openrouter", "anthropic"}
    assert polish.DEFAULT_PROVIDER in polish.PROVIDERS
    assert {pid: info.label for pid, info in polish.CATALOG.items()} == {
        "embedded": "modelo embarcado",
        "local": "servidor local",
        "openrouter": "OpenRouter",
        "anthropic": "Anthropic",
    }
    for pid, info in polish.CATALOG.items():
        assert info.id == pid and info.timeout > 0
        assert info.default_model in info.suggested_models  # o padrão aparece na lista
        assert pid in polish.ADAPTERS  # todo provedor tem adaptador
    assert polish.CATALOG["openrouter"].endpoint == polish.OPENROUTER_ENDPOINT
    assert polish.CATALOG["local"].endpoint == polish.DEFAULT_LOCAL_ENDPOINT
    assert polish.CATALOG["anthropic"].endpoint == polish.ANTHROPIC_ENDPOINT
    assert polish.CATALOG["embedded"].endpoint == ""  # não fala HTTP


def test_provedor_explicito_usa_o_catalogo_no_que_falta():
    provider = polish.provider_for("openrouter", api_key="k", timeout=120)
    assert provider.model == polish.DEFAULT_MODEL and provider.timeout == 120
    assert provider.endpoint == polish.OPENROUTER_ENDPOINT and provider.label == "OpenRouter"
    embedded = polish.provider_for("embedded", max_new_tokens=1024)
    assert embedded.endpoint == "" and embedded.max_new_tokens == 1024
    with pytest.raises(ValueError):
        polish.provider_for("foo")


# --- Configurações (re)lidas: pré-carga em segundo plano ---------------------------------------


def test_pre_carga_so_com_o_polimento_ligado(fake, prefs):
    polish.preferences_loaded()  # desligado: nada sobe
    assert fake.preloaded == []
    prefs({"polish_enabled": True, "polish_provider": "embedded", "embedded_model": "Org/M"})
    polish.preferences_loaded()
    assert fake.preloaded == [polish.current()]  # o provedor escolhido, já resolvido


def test_pre_carga_com_as_configuracoes_ja_lidas(fake):
    cfg = {"polish_enabled": True, "polish_provider": "embedded", "embedded_model": "Org/M"}
    polish.preferences_loaded(cfg)
    assert [p.model for p in fake.preloaded] == ["Org/M"]


def test_pre_carga_nunca_levanta(monkeypatch):
    class Quebra(FakeAdapter):
        def preload(self, provider):
            raise RuntimeError("sem RAM")

    monkeypatch.setitem(polish.ADAPTERS, "embedded", Quebra())
    polish.preferences_loaded({"polish_enabled": True, "polish_provider": "embedded"})
