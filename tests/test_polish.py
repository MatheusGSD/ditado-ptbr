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
    monkeypatch.setattr(
        polish.urllib.request, "urlopen", lambda req, timeout=None: _Resp(b"nao e json")
    )
    assert polish.polish("oi cru", api_key="KEY") == "oi cru"


def test_polish_resposta_sem_choices_devolve_cru(monkeypatch):
    monkeypatch.setattr(
        polish.urllib.request, "urlopen", lambda req, timeout=None: _Resp(json.dumps({}).encode())
    )
    assert polish.polish("oi cru", api_key="KEY") == "oi cru"


def test_polish_resposta_vazia_devolve_cru(monkeypatch):
    monkeypatch.setattr(
        polish.urllib.request, "urlopen", lambda req, timeout=None: _Resp(_ok("   "))
    )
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


# --- modo local (servidor OpenAI-compatível): dispensa chave ---


def test_polish_local_sem_chave_funciona(monkeypatch):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["req"] = req
        return _Resp(_ok("Limpo local."))

    monkeypatch.setattr(polish.urllib.request, "urlopen", fake_urlopen)
    out = polish.polish(
        "ãã texto",
        model="qwen2.5:1.5b-instruct",
        api_key=None,
        endpoint=polish.DEFAULT_LOCAL_ENDPOINT,
    )
    assert out == "Limpo local."
    req = captured["req"]
    assert req.get_header("Authorization") is None  # servidor local não recebe chave
    assert req.full_url == polish.DEFAULT_LOCAL_ENDPOINT


def test_polish_local_falha_devolve_cru(monkeypatch):
    def boom(req, timeout=None):
        raise OSError("conn refused")

    monkeypatch.setattr(polish.urllib.request, "urlopen", boom)
    assert polish.polish("oi cru", endpoint=polish.DEFAULT_LOCAL_ENDPOINT) == "oi cru"


def test_polish_nuvem_sem_chave_nao_chama(monkeypatch):
    calls = {"n": 0}

    def counting(req, timeout=None):
        calls["n"] += 1
        return _Resp(_ok("x"))

    monkeypatch.setattr(polish.urllib.request, "urlopen", counting)
    # endpoint remoto (padrão) + sem chave → não chama a rede
    assert polish.polish("oi", api_key=None) == "oi"
    assert calls["n"] == 0


def test_is_local_endpoint():
    assert polish._is_local_endpoint("http://localhost:11434/v1/chat/completions")
    assert polish._is_local_endpoint("http://127.0.0.1:8080/v1/chat/completions")
    assert not polish._is_local_endpoint(polish.OPENROUTER_ENDPOINT)
    assert not polish._is_local_endpoint("https://example.com/v1")


# --- prompt: few-shot + saneamento de saída ---


def test_build_messages_few_shot_e_texto_no_fim():
    msgs = polish.build_messages("meu texto cru")
    assert msgs[0]["role"] == "system"
    assert msgs[-1] == {"role": "user", "content": "meu texto cru"}  # último turno = texto real
    assert any(m["role"] == "assistant" for m in msgs)  # tem exemplos few-shot no meio
    assert len(msgs) >= 4


def test_few_shot_preserva_comando_inline_novo_paragrafo():
    """O exemplo ancora o LLM a NÃO comer "novo parágrafo" (vira \\n depois do polish)."""
    msgs = polish.build_messages("qualquer texto")
    pares = [
        (msgs[i]["content"], msgs[i + 1]["content"])
        for i in range(1, len(msgs) - 1, 2)
        if msgs[i]["role"] == "user" and msgs[i + 1]["role"] == "assistant"
    ]
    assert any("novo parágrafo" in cru and "novo parágrafo" in limpo for cru, limpo in pares)


def test_clean_output_tira_think_e_aspas():
    assert polish.clean_output("<think>deixa eu ver</think>Texto limpo.") == "Texto limpo."
    assert polish.clean_output('"Texto limpo."') == "Texto limpo."
    assert polish.clean_output("“Texto limpo.”") == "Texto limpo."
    assert polish.clean_output("Texto sem nada") == "Texto sem nada"


def test_polish_aplica_clean_output(monkeypatch):
    monkeypatch.setattr(
        polish.urllib.request,
        "urlopen",
        lambda req, timeout=None: _Resp(_ok("<think>hmm</think>Limpo.")),
    )
    assert polish.polish("cru", api_key="KEY") == "Limpo."  # think removido na saída


# --- vocabulário do dicionário injetado no prompt ---


def test_build_messages_injeta_vocabulario():
    msgs = polish.build_messages("texto", terms=["git rebase", "Helena Prado"])
    system = msgs[0]["content"]
    assert "git rebase" in system and "Helena Prado" in system
    assert msgs[0]["role"] == "system"
    assert msgs[-1] == {"role": "user", "content": "texto"}  # texto segue sendo o último turno


def test_build_messages_sem_terms_inalterado():
    # sem termos (None / lista vazia / só espaços) o system fica idêntico ao prompt base
    assert polish.build_messages("t")[0]["content"] == polish.SYSTEM_PROMPT
    assert polish.build_messages("t", terms=[])[0]["content"] == polish.SYSTEM_PROMPT
    assert polish.build_messages("t", terms=["  ", ""])[0]["content"] == polish.SYSTEM_PROMPT


def test_polish_envia_vocabulario_no_payload(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        polish.urllib.request,
        "urlopen",
        lambda req, timeout=None: captured.update(req=req) or _Resp(_ok("ok")),
    )
    polish.polish("cru", api_key="KEY", terms=["GitHub"])
    body = json.loads(captured["req"].data)
    assert "GitHub" in body["messages"][0]["content"]  # termo entra no system prompt


# --- guardas da saída (valem para todos os provedores) ---


def test_few_shot_preserva_apaga_isso_no_fim_da_fala():
    """No meio do ditado "apaga isso" é conteúdo (só a fala inteira vira desfazer)."""
    msgs = polish.build_messages("qualquer texto")
    pares = [(msgs[i]["content"], msgs[i + 1]["content"]) for i in range(1, len(msgs) - 1, 2)]
    assert any("apaga isso" in cru and "Apaga isso" in limpo for cru, limpo in pares)


def test_guard_aceita_edicao_normal():
    assert polish.guard_output("ãã então tipo o deploy é sexta né", "O deploy é sexta.") == (
        "O deploy é sexta."
    )


def test_guard_comando_de_voz_perdido_volta_ao_cru():
    # visto no bench (3.1 Flash-Lite): o LLM executou o "apague isso" dito no fim da fala
    raw = "Teste 1, 2, 3. Apague isso."
    assert polish.guard_output(raw, "Teste 1, 2, 3.") == raw
    raw = "segue o resumo novo parágrafo a reunião é sexta"
    assert polish.guard_output(raw, "Segue o resumo. A reunião é sexta.") == raw
    assert polish.guard_output(raw, "Segue o resumo novo parágrafo a reunião é sexta.") == (
        "Segue o resumo novo parágrafo a reunião é sexta."
    )
    # converter a frase na quebra tem o mesmo efeito final (apply_inline) — não é perda
    assert polish.guard_output(raw, "Segue o resumo.\n\nA reunião é sexta.") == (
        "Segue o resumo.\n\nA reunião é sexta."
    )


def test_guard_saida_desproporcional_volta_ao_cru():
    # visto no bench: "Novo parágrafo." sozinho virou uma resposta de assistente
    resposta = "(O texto não foi fornecido para edição nesta interação; aguardo a próxima entrada.)"
    assert polish.guard_output("Ok.", resposta) == "Ok."
    assert polish.guard_output("Ok.", "Ok, combinado.") == "Ok, combinado."  # folga p/ curtos


def test_guard_saida_vazia_volta_ao_cru():
    assert polish.guard_output("oi cru", "") == "oi cru"


def test_polish_aplica_a_guarda(monkeypatch):
    monkeypatch.setattr(
        polish.urllib.request,
        "urlopen",
        lambda req, timeout=None: _Resp(_ok("Testando 1, 2, 3.")),
    )
    raw = "Testando 1, 2, 3, apague isso."
    assert polish.polish(raw, api_key="KEY") == raw


# --- A4: motivo do fallback e prazo total ---


def _falha(exc):
    def urlopen(req, timeout=None):
        raise exc

    return urlopen


def test_motivos_distinguem_falha_de_texto_inalterado(monkeypatch):
    import urllib.error

    casos = [
        (_falha(urllib.error.HTTPError("u", 401, "x", None, None)), "HTTP 401"),
        (_falha(urllib.error.HTTPError("u", 500, "x", None, None)), "HTTP 500"),
        (_falha(TimeoutError("timed out")), "tempo esgotado"),
        (_falha(urllib.error.URLError(TimeoutError("timed out"))), "tempo esgotado"),
        (_falha(urllib.error.URLError(ConnectionRefusedError("recusada"))), "sem conexão"),
        (lambda req, timeout=None: _Resp(b"<html>"), "resposta inesperada"),
        (lambda req, timeout=None: _Resp(_ok("")), "resposta vazia"),
    ]
    for urlopen, motivo in casos:
        monkeypatch.setattr(polish.urllib.request, "urlopen", urlopen)
        assert polish.polish_with_reason("oi cru", api_key="KEY") == ("oi cru", motivo)

    monkeypatch.setattr(
        polish.urllib.request, "urlopen", lambda req, timeout=None: _Resp(_ok("oi cru"))
    )
    assert polish.polish_with_reason("oi cru", api_key="KEY") == ("oi cru", None)  # inalterado
    assert polish.polish_with_reason("oi", api_key=None) == ("oi", "sem chave")


def test_prazo_total_vale_mesmo_com_o_socket_parado(monkeypatch):
    import threading
    import time

    solta = threading.Event()

    def lento(req, timeout=None):  # resolução de nome/servidor travado: o socket não expira
        solta.wait(5)
        return _Resp(_ok("Tarde demais."))

    monkeypatch.setattr(polish.urllib.request, "urlopen", lento)
    t0 = time.monotonic()
    out = polish.polish_with_reason("oi cru", api_key="KEY", timeout=0.2)
    assert out == ("oi cru", "prazo total")
    assert time.monotonic() - t0 < 1.5  # o ditado não esperou a chamada
    solta.set()  # a thread abandonada termina sozinha
