"""Testes da integração de comandos de voz + snippets no worker (app._process_audio).

Mesmo preâmbulo de test_app_polish: importar wisprflow.app puxa pynput (pula em CI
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
    """Liga o esqueleto padrão: transcribe fake + coletor/paste espiões.

    ``saved``/``pasted`` são dicts do chamador, mutados pelos espiões.
    """
    monkeypatch.setattr(appmod, "transcribe", lambda *a, **k: transcribed)
    monkeypatch.setattr(WisprApp, "_set_title", lambda self, m: None)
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


def test_snippet_cola_verbatim_pulando_polish_e_dicionario(monkeypatch):
    from wisprflow import app as appmod

    saved, pasted = {}, {}
    app = _wire(monkeypatch, appmod, transcribed="Minha assinatura.", saved=saved, pasted=pasted)
    monkeypatch.setattr(
        snippets,
        "load",
        lambda: [{"trigger": "minha assinatura", "text": "Abraços,\ngit rab"}],
    )
    # polish NUNCA pode ser chamado para snippet
    monkeypatch.setattr(
        WisprApp, "_maybe_polish", lambda *a, **k: pytest.fail("snippet não passa pelo polish")
    )
    # dicionário mapearia "git rab"→"git rebase"; snippet é autoral → intacto
    monkeypatch.setattr(
        appmod.dictionary, "load", lambda: [{"from": "git rab", "to": "git rebase"}]
    )
    app._process_audio(object())
    assert pasted["t"] == "Abraços,\ngit rab"  # verbatim, com \n, sem replace
    assert saved["text"] == "Minha assinatura."  # par cru do Whisper preservado
    assert saved["polished"] is None


def test_precedencia_comando_vence_snippet(monkeypatch):
    from wisprflow import app as appmod

    pasted, undos = {}, []
    app = _wire(monkeypatch, appmod, transcribed="desfazer", saved={}, pasted=pasted)
    monkeypatch.setattr(appmod, "send_undo", lambda: undos.append(1))
    # snippet com gatilho igual ao comando: nunca deve disparar
    monkeypatch.setattr(snippets, "load", lambda: [{"trigger": "desfazer", "text": "PERDEU"}])
    app._process_audio(object())
    assert undos == [1]
    assert pasted == {}


def test_paragrafo_sozinho_cola_quebra_sem_polish(monkeypatch):
    """Gesto natural: dizer só "Parágrafo." → cola \\n\\n direto (sem polish/dicionário)."""
    from wisprflow import app as appmod

    saved, pasted = {}, {}
    app = _wire(monkeypatch, appmod, transcribed="Parágrafo.", saved=saved, pasted=pasted)
    monkeypatch.setattr(
        WisprApp, "_maybe_polish", lambda *a, **k: pytest.fail("comando de texto pula o polish")
    )
    monkeypatch.setattr(snippets, "load", lambda: [])
    app._process_audio(object())
    assert pasted["t"] == "\n\n"
    assert saved["text"] == "Parágrafo."  # par cru preservado


def test_inline_no_fluxo_normal(monkeypatch):
    from wisprflow import app as appmod

    pasted = {}
    app = _wire(
        monkeypatch, appmod, transcribed="hoje novo parágrafo amanhã", saved={}, pasted=pasted
    )
    monkeypatch.setattr(settings, "load_settings", lambda: {"polish_enabled": False})
    monkeypatch.setattr(snippets, "load", lambda: [])
    monkeypatch.setattr(appmod.dictionary, "load", lambda: [])
    app._process_audio(object())
    assert pasted["t"] == "hoje\n\namanhã"


def test_inline_roda_apos_polish_e_dicionario(monkeypatch):
    from wisprflow import app as appmod

    pasted = {}
    app = _wire(monkeypatch, appmod, transcribed="cru", saved={}, pasted=pasted)
    monkeypatch.setattr(snippets, "load", lambda: [])
    monkeypatch.setattr(appmod.dictionary, "load", lambda: [{"from": "sexta", "to": "sexta-feira"}])
    monkeypatch.setattr(
        WisprApp,
        "_maybe_polish",
        lambda self, text, terms=None, lat=None, info=None: ("resumo novo parágrafo sexta", None),
    )
    app._process_audio(object())
    # replace do dicionário aplicado E o comando inline virou quebra dupla
    assert pasted["t"] == "resumo\n\nsexta-feira"


def test_falha_no_snippets_load_nao_derruba_o_ditado(monkeypatch):
    from wisprflow import app as appmod

    pasted = {}
    app = _wire(monkeypatch, appmod, transcribed="um ditado comum", saved={}, pasted=pasted)
    monkeypatch.setattr(settings, "load_settings", lambda: {"polish_enabled": False})
    monkeypatch.setattr(snippets, "load", lambda: 1 / 0)
    monkeypatch.setattr(appmod.dictionary, "load", lambda: [])
    app._process_audio(object())
    assert pasted["t"] == "um ditado comum"  # segue como ditado normal


def test_maos_livres_smart_spacing_entre_segmentos(monkeypatch):
    """Segmentos consecutivos da sessão ganham espaço na COLAGEM; o cru salvo não.

    Sequência real do bug: "esperava." + "O deploy…" colava "esperava.O deploy".
    O comando "Parágrafo." (→ "\\n\\n") não ganha espaço, e o segmento seguinte a
    ele também não (a quebra já separa).
    """
    from wisprflow import app as appmod

    textos = iter(["Primeiro segmento.", "Segundo segmento.", "Parágrafo.", "Terceiro."])
    monkeypatch.setattr(appmod, "transcribe", lambda *a, **k: next(textos))
    monkeypatch.setattr(WisprApp, "_set_title", lambda self, m: None)
    app = _app()
    saved, pasted_all = {}, []

    def _save(audio, text, source=None, polished=None, latency=None, **kw):
        saved.update(text=text)
        return "id-1"

    app._collector = types.SimpleNamespace(save=_save, update=lambda entry_id, fields: None)
    monkeypatch.setattr(appmod, "paste_text", lambda t: pasted_all.append(t))
    monkeypatch.setattr(settings, "load_settings", lambda: {"polish_enabled": False})
    monkeypatch.setattr(snippets, "load", lambda: [])
    monkeypatch.setattr(appmod.dictionary, "load", lambda: [])
    app._handsfree_tail = None  # sessão recém-iniciada

    for _ in range(4):
        app._process_audio(object(), handsfree=True)
    assert pasted_all == ["Primeiro segmento.", " Segundo segmento.", "\n\n", "Terceiro."]
    assert saved["text"] == "Terceiro."  # par cru do flywheel sem o espaço da colagem


def test_falha_no_send_undo_nao_derruba_o_worker(monkeypatch):
    from wisprflow import app as appmod

    saved, pasted = {}, {}
    app = _wire(monkeypatch, appmod, transcribed="apaga isso", saved=saved, pasted=pasted)
    monkeypatch.setattr(appmod, "send_undo", lambda: 1 / 0)
    app._process_audio(object())  # não levanta
    assert pasted == {} and saved == {}  # comando com falha ainda não vira ditado
