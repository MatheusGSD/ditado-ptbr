"""Pipeline de ditado (``wisprflow.pipeline``): precedência, ordem e degradação — puro.

Sem app, teclado, modelo nem arquivos: as listas do dicionário pessoal e dos snippets
são literais e o polimento é uma porta falsa que registra o que recebeu. Roda em
qualquer SO (inclusive no CI headless, onde os testes de ``app`` são pulados).
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from wisprflow import commands, dictionary, pipeline, snippets


class Port:
    """Porta de polimento falsa: devolve ``(texto, info, latência)`` e guarda as chamadas."""

    def __init__(self, text=None, info=None, latency=None):
        self.calls = []
        self._text, self._info, self._latency = text, info, latency

    def __call__(self, raw, terms):
        self.calls.append((raw, terms))
        text = raw if self._text is None else self._text
        return text, dict(self._info or {"mode": "rapido"}), dict(self._latency or {})


def _run(raw, *, dic=(), snips=(), port=None):
    return pipeline.run(
        raw,
        dictionary_entries=list(dic),
        snippet_entries=list(snips),
        polish_port=port or Port(),
    )


def _boom(*a, **k):
    raise RuntimeError("defeito")


# --- precedência: comando de voz > snippet > ditado normal ------------------------------


@pytest.mark.parametrize("raw", ["Apaga isso.", "apagar isso", "Desfazer!"])
def test_comando_inteiro_vira_desfazer_sem_polimento(raw):
    port = Port()
    assert _run(raw, port=port) == pipeline.Undo()
    assert port.calls == []  # ação, não conteúdo: nunca chega ao polimento


def test_comando_vence_snippet_com_o_mesmo_gatilho():
    snips = [{"trigger": "desfazer", "text": "PERDEU"}]
    assert isinstance(_run("desfazer", snips=snips), pipeline.Undo)


def test_comando_de_texto_cola_verbatim_sem_polimento_nem_dicionario():
    port = Port()
    dic = [{"from": "parágrafo", "to": "PARÁGRAFO"}]
    result = _run("Parágrafo.", dic=dic, port=port)
    assert result == pipeline.FinalText("\n\n", None, {"mode": "direto"}, {})
    assert port.calls == []


def test_comando_de_texto_vence_snippet():
    snips = [{"trigger": "parágrafo", "text": "PERDEU"}]
    assert _run("Parágrafo.", snips=snips).text == "\n\n"


def test_snippet_cola_verbatim_pulando_polimento_e_dicionario():
    port = Port()
    snips = [{"trigger": "minha assinatura", "text": "Abraços,\ngit rab"}]
    dic = [{"from": "git rab", "to": "git rebase"}]  # snippet é do usuário: fica intacto
    result = _run("Minha assinatura.", dic=dic, snips=snips, port=port)
    assert result == pipeline.FinalText("Abraços,\ngit rab", None, {"mode": "direto"}, {})
    assert port.calls == []


def test_comando_inline_no_snippet_tambem_fica_verbatim():
    snips = [{"trigger": "rodapé", "text": "linha um novo parágrafo linha dois"}]
    assert _run("Rodapé.", snips=snips).text == "linha um novo parágrafo linha dois"


# --- ditado normal: polimento → dicionário pessoal → comandos inline --------------------


def test_porta_recebe_a_transcricao_crua_e_o_vocabulario():
    port = Port()
    dic = [{"from": "git rab", "to": "git rebase"}, {"from": "", "to": "Matheus"}]
    _run("fiz git rab hoje", dic=dic, port=port)
    assert port.calls == [("fiz git rab hoje", ["git rebase", "Matheus"])]


def test_sem_dicionario_a_porta_recebe_termos_vazios():
    port = Port()
    _run("um ditado comum", port=port)
    assert port.calls == [("um ditado comum", [])]


def test_dicionario_substitui_depois_do_polimento():
    # O polimento devolve "git rab" e o dicionário (autoridade offline) corrige por último.
    port = Port(text="Fiz git rab hoje.", info={"mode": "polimento", "outcome": "changed"})
    result = _run("fiz git rab hoje", dic=[{"from": "git rab", "to": "git rebase"}], port=port)
    assert result.text == "Fiz git rebase hoje."
    assert result.polished == "Fiz git rab hoje."  # só o LLM: o replace não é "polido"


def test_comandos_inline_sao_o_ultimo_passo():
    # O dicionário produz "nova linha": só vira quebra se o inline rodar depois dele.
    dic = [{"from": "pula", "to": "nova linha"}]
    port = Port(text="resumo novo parágrafo sexta pula fim")
    result = _run("cru", dic=dic + [{"from": "sexta", "to": "sexta-feira"}], port=port)
    assert result.text == "resumo\n\nsexta-feira\nfim"


def test_inline_sem_polimento():
    assert _run("hoje novo parágrafo amanhã").text == "hoje\n\namanhã"


def test_polido_so_quando_o_llm_mudou_o_texto():
    assert _run("igual", port=Port(text="igual")).polished is None
    assert _run("cru", port=Port(text="Polido.")).polished == "Polido."


def test_info_e_latencia_do_polimento_passam_adiante():
    info = {"mode": "polimento", "provider": "openrouter", "model": "m", "outcome": "changed"}
    latency = {"polish": 0.5, "polish_provider": "openrouter"}
    result = _run("cru", port=Port(text="Polido.", info=info, latency=latency))
    assert result.polish_info == info
    assert list(result.latency.items()) == [("polish", 0.5), ("polish_provider", "openrouter")]


def test_sem_llm_chamado_nao_ha_latencia_de_polimento():
    result = _run("cru", port=Port(info={"mode": "rapido"}))
    assert result == pipeline.FinalText("cru", None, {"mode": "rapido"}, {})


# --- nunca levanta: cada passo com defeito volta ao texto do passo anterior --------------


def test_porta_que_levanta_segue_com_o_cru_e_registra_o_erro():
    def port(raw, terms):
        raise ConnectionResetError("sumiu")

    result = pipeline.run(
        "fiz git rab novo parágrafo fim",
        dictionary_entries=[{"from": "git rab", "to": "git rebase"}],
        snippet_entries=[],
        polish_port=port,
    )
    assert result.text == "fiz git rebase\n\nfim"  # dicionário e inline seguem valendo
    assert result.polished is None
    assert result.polish_info == {
        "mode": "polimento",
        "outcome": "fallback",
        "reason": "erro: ConnectionResetError",
    }
    assert result.latency == {}


def test_porta_que_devolve_algo_que_nao_e_texto_vale_como_erro():
    result = pipeline.run(
        "cru", dictionary_entries=[], snippet_entries=[], polish_port=lambda raw, terms: None
    )
    assert result.text == "cru"
    assert result.polish_info["reason"] == "erro: TypeError"


def test_falha_no_match_de_snippet_segue_como_ditado_normal(monkeypatch):
    monkeypatch.setattr(snippets, "match", _boom)
    port = Port()
    assert _run("um ditado comum", port=port).text == "um ditado comum"
    assert len(port.calls) == 1


def test_falha_no_match_de_comando_segue_como_ditado(monkeypatch):
    monkeypatch.setattr(commands, "match_full_command", _boom)
    monkeypatch.setattr(commands, "match_full_text", _boom)
    assert _run("apaga isso").text == "apaga isso"


def test_falha_no_vocabulario_polir_sem_termos(monkeypatch):
    monkeypatch.setattr(dictionary, "vocabulary_terms", _boom)
    port = Port()
    result = _run("fiz git rab", dic=[{"from": "git rab", "to": "git rebase"}], port=port)
    assert port.calls == [("fiz git rab", [])]
    assert result.text == "fiz git rebase"  # a substituição segue valendo


def test_falha_na_substituicao_ainda_aplica_o_inline(monkeypatch):
    monkeypatch.setattr(dictionary, "apply_replacements", _boom)
    port = Port(text="Polido novo parágrafo fim.")
    result = _run("cru", dic=[{"from": "fim", "to": "FIM"}], port=port)
    assert result.text == "Polido\n\nfim."
    assert result.polished == "Polido novo parágrafo fim."


def test_falha_no_inline_cola_o_texto_do_dicionario(monkeypatch):
    monkeypatch.setattr(commands, "apply_inline", _boom)
    result = _run("fiz git rab novo parágrafo", dic=[{"from": "git rab", "to": "git rebase"}])
    assert result.text == "fiz git rebase novo parágrafo"


# --- pureza: nada de app, Configurações, teclado ou torch -------------------------------


def test_importar_o_pipeline_nao_puxa_app_settings_nem_dependencias_pesadas():
    proibidos = [
        "wisprflow.app",
        "wisprflow.settings",
        "wisprflow.polish",
        "pynput",
        "pystray",
        "sounddevice",
        "torch",
    ]
    code = (
        "import sys, wisprflow.pipeline; "
        f"print(','.join(m for m in {proibidos!r} if m in sys.modules))"
    )
    src = str(Path(pipeline.__file__).resolve().parents[1])  # o mesmo wisprflow deste teste
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([src, os.environ.get("PYTHONPATH", "")])}
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == ""
