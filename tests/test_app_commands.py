"""Ligação do worker (app._process_audio) com o pipeline de ditado: desfazer, colagem e
leitura do dicionário pessoal/snippets.

Precedência, ordem e textos verbatim são do pipeline (tests/test_pipeline.py, puro); aqui
só o que o app faz com o resultado. Importar wisprflow.app puxa pynput (pula em CI
headless) e a instância é crua (object.__new__) com tudo pesado monkeypatchado.
"""

import threading
import types

import pytest

pytest.importorskip("pynput.keyboard", exc_type=ImportError)

from wisprflow import settings, snippets  # noqa: E402
from wisprflow.app import WisprApp  # noqa: E402


def _app():
    app = object.__new__(WisprApp)  # sem __init__ → não cria Recorder/sounddevice
    app._processor = app._model = app._device = None
    app._model_lock = threading.Lock()
    return app


def _wire(monkeypatch, appmod, *, transcribed, saved, pasted):
    """Liga o esqueleto padrão: transcribe fake + coletor/paste espiões, sem polimento.

    ``saved``/``pasted`` são dicts do chamador, mutados pelos espiões. Dicionário pessoal
    e snippets começam vazios (o teste troca quando precisa).
    """
    monkeypatch.setattr(appmod, "transcribe", lambda *a, **k: transcribed)
    monkeypatch.setattr(WisprApp, "_set_title", lambda self, m: None)
    monkeypatch.setattr(settings, "load_settings", lambda: {"polish_enabled": False})
    monkeypatch.setattr(snippets, "load", lambda: [])
    monkeypatch.setattr(appmod.dictionary, "load", lambda: [])
    app = _app()

    def _save(audio, text, source=None, polished=None, latency=None, **kw):
        saved.update(text=text, polished=polished, final_text=kw.get("final_text"))
        return "id-1"

    app._collector = types.SimpleNamespace(save=_save, update=lambda entry_id, fields: None)
    monkeypatch.setattr(appmod, "paste_text", lambda t: pasted.update(t=t))
    return app


def test_comando_inteiro_envia_undo_sem_colar_nem_salvar(monkeypatch):
    from wisprflow import app as appmod

    saved, pasted, undos = {}, {}, []
    app = _wire(monkeypatch, appmod, transcribed="Apaga isso.", saved=saved, pasted=pasted)
    monkeypatch.setattr(appmod, "send_undo", lambda: undos.append(1))
    app._process_audio(object())
    assert undos == [1]  # desfazer enviado exatamente 1x
    assert pasted == {}  # nada colado
    assert saved == {}  # nada salvo (ação, não conteúdo)


def test_falha_no_send_undo_nao_derruba_o_worker(monkeypatch):
    from wisprflow import app as appmod

    saved, pasted = {}, {}
    app = _wire(monkeypatch, appmod, transcribed="apaga isso", saved=saved, pasted=pasted)
    monkeypatch.setattr(appmod, "send_undo", lambda: 1 / 0)
    app._process_audio(object())  # não levanta
    assert pasted == {} and saved == {}  # comando com falha ainda não vira ditado


def test_dicionario_e_snippets_lidos_na_hora_chegam_ao_pipeline(monkeypatch):
    from wisprflow import app as appmod

    pasted = {}
    app = _wire(monkeypatch, appmod, transcribed="fiz git rab", saved={}, pasted=pasted)
    entries = [{"from": "git rab", "to": "git rebase"}]
    monkeypatch.setattr(appmod.dictionary, "load", lambda: entries)
    app._process_audio(object())
    assert pasted["t"] == "fiz git rebase"

    entries.clear()  # edição na janela vale no próximo ditado
    monkeypatch.setattr(snippets, "load", lambda: [{"trigger": "fiz git rab", "text": "Att."}])
    app._process_audio(object())
    assert pasted["t"] == "Att."


@pytest.mark.parametrize("quebrado", ["snippets", "dicionario"])
def test_falha_ao_ler_dicionario_ou_snippets_nao_derruba_o_ditado(monkeypatch, quebrado):
    from wisprflow import app as appmod

    saved, pasted = {}, {}
    app = _wire(monkeypatch, appmod, transcribed="um ditado comum", saved=saved, pasted=pasted)
    alvo = snippets if quebrado == "snippets" else appmod.dictionary
    monkeypatch.setattr(alvo, "load", lambda: 1 / 0)
    app._process_audio(object())
    assert pasted["t"] == "um ditado comum"  # segue como ditado normal
    assert saved["text"] == "um ditado comum"


def test_maos_livres_smart_spacing_entre_segmentos(monkeypatch):
    """Segmentos consecutivos da sessão ganham espaço na COLAGEM; o cru salvo não.

    Sequência real do bug: "esperava." + "O deploy…" colava "esperava.O deploy".
    O comando "Parágrafo." (→ "\\n\\n") não ganha espaço, e o segmento seguinte a
    ele também não (a quebra já separa).
    """
    from wisprflow import app as appmod

    saved, pasted_all = {}, []
    app = _wire(monkeypatch, appmod, transcribed="", saved=saved, pasted={})
    textos = iter(["Primeiro segmento.", "Segundo segmento.", "Parágrafo.", "Terceiro."])
    monkeypatch.setattr(appmod, "transcribe", lambda *a, **k: next(textos))
    monkeypatch.setattr(appmod, "paste_text", lambda t: pasted_all.append(t))
    app._handsfree_tail = None  # sessão recém-iniciada

    for _ in range(4):
        app._process_audio(object(), handsfree=True)
    assert pasted_all == ["Primeiro segmento.", " Segundo segmento.", "\n\n", "Terceiro."]
    assert saved["text"] == "Terceiro."  # par cru do flywheel sem o espaço da colagem
