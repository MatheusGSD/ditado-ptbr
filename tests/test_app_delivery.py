"""Entrega do ditado (A2): salvar antes de colar, registrar o resultado, nunca perder o texto.

Mesmo preâmbulo de test_app_commands: instância crua de ``WisprApp`` (sem __init__), com
transcrição, colagem, histórico e avisos substituídos por espiões — sem teclado,
clipboard ou disco de verdade.
"""

import sys
import threading
import types

import pytest

pytest.importorskip("pynput.keyboard", exc_type=ImportError)

from wisprflow import history, ipc, polish, settings, snippets, storage  # noqa: E402
from wisprflow.app import PENDING_SAVE_TIMEOUT_S, WisprApp  # noqa: E402
from wisprflow.session import Capture, WorkItem  # noqa: E402


class _Collector:
    """Coletor falso que registra a ordem das chamadas; falhas sob encomenda."""

    def __init__(self, events, *, save_fails=0, update_fails=False):
        self.events = events
        self.saves = []
        self.updates = []
        self._save_fails = save_fails
        self._update_fails = update_fails
        self.store = types.SimpleNamespace(mark_interrupted=lambda: 0)

    def save(self, audio, fields, **kw):
        self.events.append("save")
        self.saves.append({**fields, **kw})
        if self._save_fails:
            self._save_fails -= 1
            raise storage.StorageBusy("ocupado")
        return "id-1"

    def update(self, entry_id, fields):
        self.events.append("update")
        if self._update_fails:
            raise storage.StorageError("disco cheio")
        self.updates.append((entry_id, fields))


@pytest.fixture
def pipe(monkeypatch):
    """App com o fluxo normal (sem polish/dicionário/snippet) e espiões ligados."""
    from wisprflow import app as appmod

    events, notes, titles, copied = [], [], [], []
    monkeypatch.setattr(settings, "load_settings", lambda: {"polish_enabled": False})
    monkeypatch.setattr(snippets, "load", lambda: [])
    monkeypatch.setattr(appmod.dictionary, "load", lambda: [])
    monkeypatch.setattr(WisprApp, "_notify", lambda self, msg: notes.append(msg))
    monkeypatch.setattr(WisprApp, "_set_title", lambda self, msg: titles.append(msg))
    monkeypatch.setattr(appmod, "copy_text", lambda text: copied.append(text) or True)

    def make(texts, *, paste_fails=False, **collector_kw):
        seq = iter(texts)
        monkeypatch.setattr(appmod, "transcribe", lambda *a, **k: next(seq))

        def paste(text):
            events.append(("paste", text))
            if paste_fails:
                raise RuntimeError("OpenClipboard falhou")

        monkeypatch.setattr(appmod, "paste_text", paste)
        app = object.__new__(WisprApp)
        app._processor = app._model = app._device = None
        app._model_lock = threading.Lock()
        app._last_result = None
        app._collector = _Collector(events, **collector_kw)
        return app

    return types.SimpleNamespace(
        make=make, events=events, notes=notes, titles=titles, copied=copied
    )


def test_salva_pendente_antes_de_colar_e_atualiza_a_mesma_entrada(pipe):
    app = pipe.make(["um ditado comum"])
    app._process_audio(object(), t_release=0.0)

    assert pipe.events == ["save", ("paste", "um ditado comum"), "update"]
    saved = app._collector.saves[0]
    assert saved["final_text"] == "um ditado comum"
    assert saved["delivery"]["state"] == history.DELIVERY_PENDING
    assert saved["timeout"] == PENDING_SAVE_TIMEOUT_S  # prazo curto antes da colagem
    entry_id, fields = app._collector.updates[0]
    assert entry_id == "id-1"
    assert fields["delivery"]["state"] == history.DELIVERY_SENT
    assert fields["delivery"]["attempts"] == 1
    assert "persist" in fields["latency"] and "total" in fields["latency"]
    assert pipe.notes == []  # sucesso não gera aviso


def test_texto_ditado_nao_vai_para_o_log_do_executavel(pipe, monkeypatch, capsys):
    """No executável o stdout é um arquivo de log, fora do alcance do "Apagar tudo"."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    app = pipe.make(["minha senha é banana"])
    app._process_audio(object())

    assert ("paste", "minha senha é banana") in pipe.events  # o ditado segue normal
    out = capsys.readouterr().out
    assert "banana" not in out
    assert "20 caracteres" in out


def test_falha_na_colagem_fica_salva_como_failed_e_avisa(pipe):
    app = pipe.make(["texto importante"], paste_fails=True)
    app._process_audio(object())  # não levanta: o worker segue vivo

    fields = app._collector.updates[0][1]
    assert fields["delivery"]["state"] == history.DELIVERY_FAILED
    assert "OpenClipboard" in fields["delivery"]["error"]
    assert pipe.notes == ["Texto salvo. Não foi possível colar."]
    assert pipe.copied == []  # o texto está no histórico; o clipboard do usuário fica
    assert app._last_result == "texto importante"


def test_colagem_que_falhou_nao_vira_referencia_do_espacamento(pipe):
    app = pipe.make(["Primeiro.", "Segundo."], paste_fails=True)
    sessao = Capture(handsfree=True)
    app._process_audio(object(), capture=sessao)
    app._process_audio(object(), capture=sessao)

    pastes = [e[1] for e in pipe.events if isinstance(e, tuple)]
    assert pastes == ["Primeiro.", "Segundo."]  # sem espaço grudado num envio que falhou
    assert sessao.tail is None


def test_espacamento_do_maos_livres_so_no_texto_colado(pipe):
    app = pipe.make(["Primeiro.", "Segundo."])
    sessao = Capture(handsfree=True)
    app._process_audio(object(), capture=sessao)
    app._process_audio(object(), capture=sessao)

    assert [e[1] for e in pipe.events if isinstance(e, tuple)] == ["Primeiro.", " Segundo."]
    segundo = app._collector.saves[1]
    assert segundo["final_text"] == "Segundo."
    assert segundo["paste_payload"] == " Segundo."


def test_segmento_atrasado_segue_o_fim_da_propria_sessao(pipe):
    """Bug A: a sessão nova zerava um fim de colagem único, e o segmento atrasado da
    sessão anterior (ainda na fila) colava grudado no texto dela."""
    app = pipe.make(["Primeiro.", "Novo.", "Atrasado."])
    velha, nova = Capture(handsfree=True), Capture(handsfree=True)
    app._process_audio(object(), capture=velha)
    app._process_audio(object(), capture=nova)  # a sessão nova liga e já cola
    app._process_audio(object(), capture=velha)  # o atrasado da velha sai da fila

    pastes = [e[1] for e in pipe.events if isinstance(e, tuple)]
    assert pastes == ["Primeiro.", "Novo.", " Atrasado."]


def test_gravacao_push_to_talk_cola_sem_espacamento(pipe):
    app = pipe.make(["Um.", "Dois."])
    gravacao = Capture(handsfree=False)
    app._process_audio(object(), capture=gravacao)
    app._process_audio(object(), capture=gravacao)

    assert [e[1] for e in pipe.events if isinstance(e, tuple)] == ["Um.", "Dois."]


def test_lock_ocupado_antes_da_colagem_salva_depois(pipe):
    app = pipe.make(["ditado"], save_fails=1)
    app._process_audio(object())

    assert pipe.events == ["save", ("paste", "ditado"), "save"]
    depois = app._collector.saves[1]
    assert depois["delivery"]["state"] == history.DELIVERY_SENT
    assert "timeout" not in depois  # a segunda tentativa usa a espera normal
    assert pipe.notes == []


def test_colou_mas_nao_salvou_avisa_sem_dizer_salvo(pipe):
    app = pipe.make(["ditado"], save_fails=2)
    app._process_audio(object())

    assert pipe.notes == ["Texto colado, mas não foi possível salvá-lo no Histórico."]
    assert app._last_result == "ditado"  # ainda acessível pela bandeja


def test_nem_colou_nem_salvou_usa_a_area_de_transferencia(pipe):
    app = pipe.make(["ditado precioso"], paste_fails=True, save_fails=2)
    app._process_audio(object())

    assert pipe.copied == ["ditado precioso"]
    assert len(pipe.notes) == 1
    assert "salvo" not in pipe.notes[0].replace("salvar", "")  # nunca afirma "salvo"
    assert "área de transferência" in pipe.notes[0]


def test_falha_ao_registrar_a_entrega_nao_derruba_o_worker(pipe):
    app = pipe.make(["ditado"], update_fails=True)
    app._process_audio(object())  # a entrada fica "pending" → "unknown" na próxima partida

    assert pipe.events == ["save", ("paste", "ditado"), "update"]
    assert pipe.notes == []  # colou e o texto está salvo


def test_snippet_tambem_passa_pela_entrega(pipe, monkeypatch):
    app = pipe.make(["Minha assinatura."])
    monkeypatch.setattr(snippets, "load", lambda: [{"trigger": "minha assinatura", "text": "Att."}])
    app._process_audio(object())

    assert app._collector.saves[0]["final_text"] == "Att."
    assert app._collector.saves[0]["transcription"] == "Minha assinatura."  # cru preservado


def test_paragrafo_sozinho_salva_a_quebra_como_final(pipe):
    app = pipe.make(["Parágrafo."])
    app._process_audio(object())

    saved = app._collector.saves[0]
    assert saved["final_text"] == "\n\n"  # o que foi colado
    assert saved["transcription"] == "Parágrafo."  # o cru segue sendo o do Whisper


def test_final_reflete_polish_dicionario_e_comandos_inline(pipe, monkeypatch):
    from wisprflow import app as appmod

    app = pipe.make(["fiz git rab novo parágrafo amanhã tem mais"])
    monkeypatch.setattr(
        appmod.dictionary, "load", lambda: [{"from": "git rab", "to": "git rebase"}]
    )
    info = {"mode": "polimento", "provider": "x", "model": "m", "outcome": "changed"}
    monkeypatch.setattr(
        polish,
        "polish_dictation",
        lambda text, terms, **kw: ("Fiz git rab novo parágrafo amanhã tem mais.", info, {}),
    )
    app._process_audio(object())

    saved = app._collector.saves[0]
    assert saved["transcription"] == "fiz git rab novo parágrafo amanhã tem mais"  # cru
    assert saved["polished"] == "Fiz git rab novo parágrafo amanhã tem mais."  # só o LLM
    assert saved["final_text"] == "Fiz git rebase\n\namanhã tem mais."  # dicionário + inline
    assert saved["model_info"]["polish"] == info


def test_partida_marca_colagens_interrompidas(pipe):
    app = pipe.make([])
    chamadas = []
    app._collector.store = types.SimpleNamespace(mark_interrupted=lambda: chamadas.append(1) or 2)
    app._mark_interrupted()
    assert chamadas == [1]

    def boom():
        raise storage.StorageBusy("ocupado")

    app._collector.store = types.SimpleNamespace(mark_interrupted=boom)
    app._mark_interrupted()  # nunca impede a partida


def test_copiar_ultimo_ditado_da_bandeja(pipe):
    app = pipe.make([])
    app._menu_copy_last(None, None)  # nada ditado ainda: só avisa
    assert pipe.copied == []
    assert pipe.notes == ["Nenhum ditado desde que o app abriu."]

    app._last_result = "último texto"
    app._menu_copy_last(None, None)
    assert pipe.copied == ["último texto"]
    assert pipe.notes[-1] == "Último ditado copiado."


class _StopWorker(BaseException):
    """Encerra o loop infinito do worker no teste."""


class _Session:
    """Sessão de ditado falsa: entrega os itens e registra o fim de cada um."""

    def __init__(self, items):
        self._items = list(items)
        self.done = 0

    def next_work(self):
        if not self._items:
            raise _StopWorker
        return self._items.pop(0)

    def work_done(self):
        self.done += 1


def test_worker_entrega_a_captura_e_avisa_o_fim_mesmo_com_erro(pipe, monkeypatch):
    from wisprflow import app as appmod

    app = pipe.make([])
    statuses = []
    monkeypatch.setattr(appmod.ipc, "write_status", lambda *a: statuses.append(a))
    sessao = Capture(handsfree=True)
    app._session = _Session([WorkItem("a1", 1.0, sessao), WorkItem("a2", 2.0, sessao)])
    calls = []

    def process(audio, t_release=None, *, capture=None):
        calls.append((audio, t_release, capture))
        if audio == "a2":
            raise RuntimeError("modelo caiu")

    app._process_audio = process
    with pytest.raises(_StopWorker):
        app._worker_loop()

    assert calls == [("a1", 1.0, sessao), ("a2", 2.0, sessao)]
    assert app._session.done == 2  # o fim de cada item, inclusive o que falhou
    assert pipe.titles == ["erro: modelo caiu"]
    assert statuses == [(ipc.ERRO, "modelo caiu")]


def test_bandeja_mostra_o_titulo_e_o_icone_da_gravacao(pipe):
    from wisprflow import app as appmod

    app = pipe.make([])
    app._icon = types.SimpleNamespace(icon=appmod.ICON_IDLE)
    app._show_tray("gravando...", True)
    assert app._icon.icon is appmod.ICON_RECORDING
    assert pipe.titles[-1] == "gravando..."
    app._show_tray("transcrevendo...", False)
    assert app._icon.icon is appmod.ICON_IDLE
    assert pipe.titles[-1] == "transcrevendo..."
