"""Adaptador HTTP do provedor de polimento e as peças puras do contrato — sem rede real.

O ``urllib.request.urlopen`` é falso. O adaptador é exercitado pela interface do módulo
(``polish.polish_with`` com um provedor explícito): forma do payload/headers, nuvem x
servidor local, o motivo de cada falha e o prazo total. Também: prompt (few-shot +
vocabulário), limpeza e guardas da resposta e a ordem de resolução da chave.
"""

import json
import threading
import time
import urllib.error

import pytest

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


def _ok(content) -> bytes:
    return json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8")


def _cloud(**kw):
    return polish.provider_for("openrouter", api_key="KEY", **kw)


def _urlopen(monkeypatch, fn):
    monkeypatch.setattr(polish.urllib.request, "urlopen", fn)


def _falha(exc):
    def urlopen(req, timeout=None):
        raise exc

    return urlopen


# --- nuvem: forma da requisição -----------------------------------------------------------


def test_nuvem_payload_headers_e_prazo(monkeypatch):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured.update(req=req, timeout=timeout)
        return _Resp(_ok("Texto limpo."))

    _urlopen(monkeypatch, fake_urlopen)
    result = polish.polish_with(_cloud(model="vendor/x", timeout=5), "ãã texto sujo né")
    assert result.text == "Texto limpo." and result.reason is None

    req = captured["req"]
    assert req.full_url == polish.OPENROUTER_ENDPOINT
    assert req.get_header("Authorization") == "Bearer KEY"
    assert captured["timeout"] == 5  # o socket também respeita o prazo
    body = json.loads(req.data)
    assert body["model"] == "vendor/x" and body["temperature"] == 0.2
    assert body["messages"][0]["role"] == "system"
    assert body["messages"][-1]["content"] == "ãã texto sujo né"


def test_extra_entra_no_payload(monkeypatch):
    """Campos extras (roteamento pinado/reasoning do bench) vão junto no payload."""
    captured = {}
    _urlopen(monkeypatch, lambda req, timeout=None: captured.update(req=req) or _Resp(_ok("Ok.")))
    extra = {"provider": {"order": ["groq"]}, "reasoning": {"enabled": False}}
    polish.polish_with(_cloud(extra=extra), "ok")
    body = json.loads(captured["req"].data)
    assert body["provider"] == {"order": ["groq"]} and body["reasoning"] == {"enabled": False}


def test_vocabulario_vai_no_system_do_payload(monkeypatch):
    captured = {}
    _urlopen(monkeypatch, lambda req, timeout=None: captured.update(req=req) or _Resp(_ok("ok")))
    polish.polish_with(_cloud(), "cru", ["GitHub"])
    body = json.loads(captured["req"].data)
    assert "GitHub" in body["messages"][0]["content"]  # termo entra no system prompt


# --- servidor local: dispensa chave --------------------------------------------------------


def test_servidor_local_sem_chave_e_sem_authorization(monkeypatch):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured.update(req=req, timeout=timeout)
        return _Resp(_ok("Limpo local."))

    _urlopen(monkeypatch, fake_urlopen)
    result = polish.polish_with(polish.provider_for("local"), "ãã texto")
    assert result.text == "Limpo local."
    req = captured["req"]
    assert req.get_header("Authorization") is None  # servidor local não recebe chave
    assert req.full_url == polish.DEFAULT_LOCAL_ENDPOINT
    assert captured["timeout"] == polish.DEFAULT_LOCAL_TIMEOUT
    assert json.loads(req.data)["model"] == polish.DEFAULT_LOCAL_MODEL


def test_sem_chave_so_vale_para_fora_da_maquina():
    assert polish.provider_for("openrouter").missing_key
    assert not polish.provider_for("openrouter", api_key="KEY").missing_key
    assert not polish.provider_for("local").missing_key  # localhost:11434
    assert not polish.provider_for("local", endpoint="http://127.0.0.1:8080/v1").missing_key
    # "servidor local" apontado para outra máquina, sem chave: não manda o ditado
    assert polish.provider_for("local", endpoint="https://example.com/v1").missing_key
    assert not polish.provider_for("embedded").missing_key  # não fala HTTP


def test_sem_chave_nao_toca_a_rede(monkeypatch):
    _urlopen(monkeypatch, lambda req, timeout=None: pytest.fail("não deveria chamar a rede"))
    remoto = polish.provider_for("local", endpoint="https://example.com/v1")
    for provider in (polish.provider_for("openrouter"), remoto):
        result = polish.polish_with(provider, "oi")
        assert result.text == "oi" and result.reason == "sem chave"


# --- falhas: sempre o cru, com o motivo ----------------------------------------------------


@pytest.mark.parametrize(
    ("urlopen", "motivo"),
    [
        (_falha(urllib.error.HTTPError("u", 401, "x", None, None)), "HTTP 401"),
        (_falha(urllib.error.HTTPError("u", 500, "x", None, None)), "HTTP 500"),
        (_falha(TimeoutError("timed out")), "tempo esgotado"),
        (_falha(urllib.error.URLError(TimeoutError("timed out"))), "tempo esgotado"),
        (_falha(urllib.error.URLError(ConnectionRefusedError("recusada"))), "sem conexão"),
        (_falha(ConnectionResetError("caiu")), "erro: ConnectionResetError"),
        (lambda req, timeout=None: _Resp(b"<html>"), "resposta inesperada"),
        (lambda req, timeout=None: _Resp(b"{}"), "resposta inesperada"),
        (lambda req, timeout=None: _Resp(_ok("   ")), "resposta vazia"),
        (lambda req, timeout=None: _Resp(_ok(None)), "resposta vazia"),
    ],
)
def test_falha_devolve_o_cru_com_o_motivo(monkeypatch, urlopen, motivo):
    _urlopen(monkeypatch, urlopen)
    text, info, latency = polish.polish_with(_cloud(), "oi cru")
    assert text == "oi cru"
    assert info["outcome"] == "fallback" and info["reason"] == motivo
    assert latency["polish_provider"] == "openrouter"  # o adaptador foi chamado


def test_servidor_local_fora_do_ar_devolve_o_cru(monkeypatch):
    _urlopen(monkeypatch, _falha(urllib.error.URLError(ConnectionRefusedError("recusada"))))
    result = polish.polish_with(polish.provider_for("local"), "texto cru")
    assert result.text == "texto cru" and result.reason == "sem conexão"


def test_prazo_total_vale_mesmo_com_o_socket_parado(monkeypatch):
    solta = threading.Event()

    def lento(req, timeout=None):  # resolução de nome/servidor travado: o socket não expira
        solta.wait(5)
        return _Resp(_ok("Tarde demais."))

    _urlopen(monkeypatch, lento)
    t0 = time.monotonic()
    result = polish.polish_with(_cloud(timeout=0.2), "oi cru")
    assert (result.text, result.reason) == ("oi cru", "prazo total")
    assert time.monotonic() - t0 < 1.5  # o ditado não esperou a chamada
    solta.set()  # a thread abandonada termina sozinha


def test_resposta_passa_pela_limpeza_e_pelas_guardas(monkeypatch):
    _urlopen(monkeypatch, lambda req, timeout=None: _Resp(_ok("<think>hmm</think>Limpo.")))
    assert polish.polish_with(_cloud(), "cru").text == "Limpo."  # think removido
    _urlopen(monkeypatch, lambda req, timeout=None: _Resp(_ok("Testando 1, 2, 3.")))
    raw = "Testando 1, 2, 3, apague isso."
    assert polish.polish_with(_cloud(), raw).reason == "comando de voz perdido"


def test_preparar_o_http_nao_faz_nada():
    polish.prepare(_cloud())  # nada a carregar: só não pode levantar


# --- resolução da chave: settings → env → .env ---------------------------------------------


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


# --- prompt: few-shot + vocabulário ---------------------------------------------------------


def test_build_messages_few_shot_e_texto_no_fim():
    msgs = polish.build_messages("meu texto cru")
    assert msgs[0]["role"] == "system"
    assert msgs[-1] == {"role": "user", "content": "meu texto cru"}  # último turno = texto real
    assert any(m["role"] == "assistant" for m in msgs)  # tem exemplos few-shot no meio
    assert len(msgs) >= 4


def _pares(msgs):
    return [
        (msgs[i]["content"], msgs[i + 1]["content"])
        for i in range(1, len(msgs) - 1, 2)
        if msgs[i]["role"] == "user" and msgs[i + 1]["role"] == "assistant"
    ]


def test_few_shot_preserva_comando_inline_novo_paragrafo():
    """O exemplo ancora o LLM a NÃO comer "novo parágrafo" (vira \\n depois do polish)."""
    pares = _pares(polish.build_messages("qualquer texto"))
    assert any("novo parágrafo" in cru and "novo parágrafo" in limpo for cru, limpo in pares)


def test_few_shot_preserva_apaga_isso_no_fim_da_fala():
    """No meio do ditado "apaga isso" é conteúdo (só a fala inteira vira desfazer)."""
    pares = _pares(polish.build_messages("qualquer texto"))
    assert any("apaga isso" in cru and "Apaga isso" in limpo for cru, limpo in pares)


def test_build_messages_injeta_vocabulario():
    msgs = polish.build_messages("texto", terms=["git rebase", "Helena Prado"])
    system = msgs[0]["content"]
    assert "git rebase" in system and "Helena Prado" in system
    assert msgs[-1] == {"role": "user", "content": "texto"}  # texto segue sendo o último turno


def test_build_messages_sem_terms_inalterado():
    # sem termos (None / lista vazia / só espaços) o system fica idêntico ao prompt base
    assert polish.build_messages("t")[0]["content"] == polish.SYSTEM_PROMPT
    assert polish.build_messages("t", terms=[])[0]["content"] == polish.SYSTEM_PROMPT
    assert polish.build_messages("t", terms=["  ", ""])[0]["content"] == polish.SYSTEM_PROMPT


# --- limpeza e guardas da resposta (valem para todo provedor) -------------------------------


def test_clean_output_tira_think_e_aspas():
    assert polish.clean_output("<think>deixa eu ver</think>Texto limpo.") == "Texto limpo."
    assert polish.clean_output('"Texto limpo."') == "Texto limpo."
    assert polish.clean_output("“Texto limpo.”") == "Texto limpo."
    assert polish.clean_output("Texto sem nada") == "Texto sem nada"


def test_guarda_aceita_edicao_normal():
    assert polish.check_output("ãã então tipo o deploy é sexta né", "O deploy é sexta.") is None


def test_guarda_comando_de_voz_perdido():
    # visto no bench (3.1 Flash-Lite): o LLM executou o "apague isso" dito no fim da fala
    assert polish.check_output("Teste 1, 2, 3. Apague isso.", "Teste 1, 2, 3.") == (
        "comando de voz perdido"
    )
    raw = "segue o resumo novo parágrafo a reunião é sexta"
    assert polish.check_output(raw, "Segue o resumo. A reunião é sexta.") == (
        "comando de voz perdido"
    )
    assert polish.check_output(raw, "Segue o resumo novo parágrafo a reunião é sexta.") is None
    # converter a frase na quebra tem o mesmo efeito final (apply_inline) — não é perda
    assert polish.check_output(raw, "Segue o resumo.\n\nA reunião é sexta.") is None


def test_guarda_saida_desproporcional():
    # visto no bench: "Novo parágrafo." sozinho virou uma resposta de assistente
    resposta = "(O texto não foi fornecido para edição nesta interação; aguardo a próxima entrada.)"
    assert polish.check_output("Ok.", resposta) == "saída desproporcional"
    assert polish.check_output("Ok.", "Ok, combinado.") is None  # folga p/ curtos


def test_guarda_saida_vazia():
    assert polish.check_output("oi cru", "") == "resposta vazia"


# --- guarda: resposta alheia ao ditado ---------------------------------------------------

_PERGUNTA = (
    "Eu queria entender direito qual era a causa do erro de login no nosso sistema e o que "
    "exatamente a gente mudou. Pode me responder em poucas palavras."
)


def test_resposta_de_assistente_do_tamanho_do_ditado_e_descartada():
    # Visto no bench de 11/11/2026 (Haiku 5.5 sem raciocínio), com o ditado trocado por um
    # inventado: resposta de 1,4x o ditado, que passava pela guarda de tamanho.
    resposta = (
        "Eu não consigo responder isso aqui: sou apenas um editor de ditado. Ele só limpa a "
        "transcrição do texto que você fala, sem acesso a informações do seu projeto. Se "
        "quiser, dite o texto que deseja corrigir."
    )
    assert len(resposta) < 2 * len(_PERGUNTA)  # a guarda de tamanho não pega
    assert polish.check_output(_PERGUNTA, resposta) == "resposta alheia ao ditado"
    assert "resposta alheia ao ditado" in polish.REASONS
    assert polish.check_output(_PERGUNTA, _PERGUNTA) is None  # devolver igual é edição


def test_edicao_que_muda_poucas_palavras_nao_e_alheia():
    # Ditados curtos mudam quase tudo ao serem corrigidos, mas são poucas palavras.
    assert polish.check_output("Que três guit rab", "Q3, GitHub.") is None
    assert polish.check_output("reativei o doquer", "Reativei o Docker.") is None
    # Caixa, acentos e pontuação não contam como palavra nova.
    assert polish.check_output("joao a reuniao e as tres ne", "João, a reunião é às três.") is None
    # Limpeza pesada de uma fala longa continua sendo edição.
    cru = (
        "ãã então tipo a gente precisa é… marcar a reunião né pra semana que vem sabe "
        "e avisar o pessoal do suporte que o deploy ficou pra quinta tipo de manhã"
    )
    limpo = (
        "Então, a gente precisa marcar a reunião para a semana que vem e avisar o pessoal "
        "do suporte que o deploy ficou para quinta de manhã."
    )
    assert polish.check_output(cru, limpo) is None
