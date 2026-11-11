"""Testes da sessão de ditado (wisprflow.session).

Duas camadas:

- **Lógica pura** — a janela e a cauda da prévia ao vivo, a projeção do estado da sessão e
  a captura (espaçamento do mãos-livres).
- **Orquestração** — a sessão inteira dirigida por falsos: um microfone que empurra chunks
  como o callback do PortAudio, um Silero cuja probabilidade é o próprio valor do chunk,
  um indicador, destinos de estado/título/aviso que só registram e timers disparados à mão.
  Nada de áudio, modelo ou Tk; as threads (VadLoop/PartialsLoop) são reais, com intervalos
  de milissegundos e esperas limitadas.
"""

import queue
import threading
import time

import numpy as np
import pytest

from wisprflow import config, ipc, settings, vad
from wisprflow.session import (
    ABORT_ERROR_HOLD_S,
    GRACE_S,
    HANDSFREE_TITLE,
    START_ERROR_HOLD_S,
    Capture,
    DictationSession,
    View,
    build_window,
    project,
    tail,
)

SR = config.SAMPLE_RATE


def _sine(seconds: float, amp: float = 0.1) -> np.ndarray:
    t = np.linspace(0, seconds, int(SR * seconds), endpoint=False, dtype=np.float32)
    return (amp * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)


def test_build_window_vazio():
    assert build_window([]) is None


def test_build_window_curto_demais():
    # abaixo de MIN_DURATION_S → não vale transcrever
    frames = [_sine(config.MIN_DURATION_S / 2)]
    assert build_window(frames) is None


def test_build_window_silencio():
    # longo o bastante, mas silêncio (zeros) → gate de RMS (anti-alucinação)
    frames = [np.zeros((SR, 1), dtype=np.float32)]
    assert build_window(frames) is None


def test_build_window_audio_valido():
    out = build_window([_sine(2.0)])
    assert out is not None
    assert out.ndim == 1
    assert len(out) == SR * 2


def test_build_window_frames_2d_viram_1d():
    # sounddevice entrega frames (n, 1); a janela sai achatada
    frames = [_sine(1.0).reshape(-1, 1), _sine(1.0).reshape(-1, 1)]
    out = build_window(frames)
    assert out is not None
    assert out.ndim == 1
    assert len(out) == SR * 2


def test_build_window_mantem_so_a_cauda():
    # 40 s de áudio → só os ÚLTIMOS 28 s (nunca cai no caminho long-form >30 s)
    audio = _sine(40.0)
    out = build_window([audio])
    assert out is not None
    assert len(out) == int(SR * 28.0)
    np.testing.assert_array_equal(out, audio[-int(SR * 28.0) :])


def test_tail_curto_inalterado():
    assert tail("oi mundo") == "oi mundo"


def test_tail_trunca_em_palavra():
    text = "palavra " * 30  # bem acima do limite
    out = tail(text.strip(), max_chars=20)
    assert out.startswith("…")
    assert len(out) <= 20
    assert text.strip().endswith(out[1:])  # cauda é sufixo do original
    assert not out[1:].startswith(" ")  # corte em fronteira de palavra


def test_tail_vazio_e_none():
    assert tail("") == ""
    assert tail(None) == ""


# ---------------------------------------------------------------- projeção


def test_projecao_repouso_e_gravacao():
    assert project() == View("idle", ipc.AGUARDANDO, "", "aguardando", False)
    assert project(recording=True) == View("listening", ipc.GRAVANDO, "", "gravando...", True)


def test_projecao_maos_livres():
    assert project(handsfree=True) == View("ready", ipc.MAOS_LIVRES, "", HANDSFREE_TITLE, False)
    falando = project(handsfree=True, speech_active=True)
    assert (falando.orb, falando.status) == ("listening", ipc.GRAVANDO)
    ocupado = project(handsfree=True, busy=True)
    assert (ocupado.orb, ocupado.status, ocupado.title) == (
        "processing",
        ipc.TRANSCREVENDO,
        HANDSFREE_TITLE,  # o título segue o modo
    )


def test_projecao_ocupado_e_gravando_vence_o_worker():
    assert project(busy=True) == View(
        "processing", ipc.TRANSCREVENDO, "", "transcrevendo...", False
    )
    assert project(recording=True, busy=True).status == ipc.GRAVANDO


def test_projecao_erro_vence_tudo_e_nao_troca_o_titulo():
    view = project(recording=True, handsfree=True, busy=True, error="microfone: sumiu")
    assert view == View("error", ipc.ERRO, "microfone: sumiu", None, True)


# ---------------------------------------------------------------- captura


def test_captura_ptt_cola_como_esta():
    cap = Capture(handsfree=False)
    cap.pasted("Um.")
    assert cap.payload("Dois.") == "Dois."


def test_captura_maos_livres_encadeia_so_a_propria_sessao():
    velha, nova = Capture(handsfree=True), Capture(handsfree=True)
    assert velha.payload("Primeiro.") == "Primeiro."  # 1º segmento: sem espaço
    velha.pasted("Primeiro.")
    assert nova.payload("Novo.") == "Novo."  # sessão nova começa sem continuidade
    assert velha.payload("Atrasado.") == " Atrasado."  # o atrasado continua a sua


# ---------------------------------------------------------------- falsos

SPEECH_1 = 0.7  # chunk de fala da 1ª sessão (o Silero falso devolve o próprio valor)
SPEECH_2 = 0.8  # ... da 2ª sessão — o log do Silero mostra de quem foi cada chamada
FAST_VAD = {"vad_min_silence_ms": 64, "vad_min_speech_ms": 32}  # 2 chunks de silêncio fecham


def _chunk(value: float) -> np.ndarray:
    return np.full(vad.CHUNK, value, dtype=np.float32)


def wait_for(cond, timeout: float = 3.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.002)
    raise AssertionError("a condição não aconteceu a tempo")


class FakeRecorder:
    """Microfone falso: ``push`` faz o papel do callback do PortAudio."""

    def __init__(self):
        self.audio = None  # o que stop() devolve (o áudio do PTT)
        self.frames = []  # o que snapshot() devolve (fonte da prévia do PTT)
        self.starts = []
        self.stops = 0
        self.fail = None
        self.chunk_queue = None
        self.on_level = None

    def start(
        self, device=None, *, blocksize=None, chunk_queue=None, accumulate=True, on_level=None
    ):
        if self.fail:
            raise self.fail
        self.starts.append({"device": device, "blocksize": blocksize, "accumulate": accumulate})
        self.chunk_queue, self.on_level = chunk_queue, on_level

    def stop(self):
        self.stops += 1
        self.chunk_queue = None
        return self.audio

    def snapshot(self):
        return list(self.frames)

    def push(self, *blocks):
        for block in blocks:
            self.chunk_queue.put(block)


class FakeDetector:
    """Silero falso: a probabilidade é o valor do chunk; trava/atrasa/falha sob encomenda."""

    def __init__(self):
        self.log = []
        self.fail_load = None
        self.fail_prob = None
        self.slow = 0.0
        self.held = set()  # valores cujo prob() espera o gate (Silero travado)
        self.gate = threading.Event()
        self.waiting = False
        self.load_gate = None
        self.loading = False

    def load(self):
        self.loading = True
        if self.load_gate is not None:
            self.load_gate.wait(3)
        if self.fail_load:
            raise self.fail_load
        self.log.append("load")

    def reset(self):
        self.log.append("reset")

    def prob(self, chunk):
        value = round(float(chunk[0]), 3)
        self.log.append(("prob", value))
        if value in self.held:
            self.waiting = True
            self.gate.wait(3)
        if self.slow:
            time.sleep(self.slow)
        if self.fail_prob:
            raise self.fail_prob
        return value

    def hold(self, value):
        self.held.add(value)

    def release(self):
        self.gate.set()
        if self.load_gate is not None:
            self.load_gate.set()


class FakeIndicator:
    def __init__(self):
        self.states, self.texts, self.levels, self.bands, self.stages = [], [], [], [], []

    @property
    def state(self):
        return self.states[-1] if self.states else None

    def set_state(self, state):
        self.states.append(state)

    def set_text(self, text):
        self.texts.append(text)

    def set_level(self, level, bands=None):
        self.levels.append(level)
        self.bands.append(bands)

    def set_stage(self, stage):
        self.stages.append(stage)


class FakeTimers:
    """``schedule`` falso: guarda os timers; o teste os dispara com ``fire``."""

    def __init__(self):
        self.pending = []
        self.delays = []

    def __call__(self, delay, fn):
        self.delays.append(delay)
        self.pending.append(fn)

    def fire(self):
        pending, self.pending = self.pending, []
        for fn in pending:
            fn()


class Harness:
    def __init__(self, monkeypatch, *, cfg=None, model_ready=True, transcribe=None, **overrides):
        prefs = {**settings.defaults(), "live_preview": False, **FAST_VAD, **(cfg or {})}
        monkeypatch.setattr(settings, "load_settings", lambda: dict(prefs))
        self.recorder = FakeRecorder()
        self.detector = FakeDetector()
        self.indicator = FakeIndicator()
        self.queue = queue.Queue()
        self.model_lock = threading.Lock()
        self.timers = FakeTimers()
        self.statuses, self.trays, self.notes, self.threads = [], [], [], []
        kwargs = {
            "recorder": self.recorder,
            "detector": self.detector,
            "indicator": self.indicator,
            "work_queue": self.queue,
            "transcribe": transcribe or (lambda audio: "texto da prévia"),
            "model_lock": self.model_lock,
            "model_ready": lambda: model_ready,
            "microphone": lambda: 7,
            "publish_status": lambda state, detail="": self.statuses.append((state, detail)),
            "show_tray": lambda title, recording: self.trays.append((title, recording)),
            "notify": self.notes.append,
            "schedule": self.timers,
            "spawn": self._spawn,
            "preview_every_s": 0.005,
            "poll_s": 0.005,
            **overrides,
        }
        self.session = DictationSession(**kwargs)

    def _spawn(self, target, name, *args):
        thread = threading.Thread(target=target, args=args, daemon=True, name=name)
        self.threads.append(thread)
        thread.start()

    def join(self):
        for thread in self.threads:
            thread.join(timeout=3)
            assert not thread.is_alive(), thread.name


@pytest.fixture
def harness(monkeypatch):
    made = []

    def make(**kwargs):
        made.append(Harness(monkeypatch, **kwargs))
        return made[-1]

    yield make
    for h in made:  # nenhuma thread sobra para o próximo teste
        h.detector.release()
        h.session.ptt_release()
        h.session.stop_handsfree()
        h.join()


# ---------------------------------------------------------------- push-to-talk


def test_ptt_grava_e_enfileira_com_a_captura(harness):
    h = harness()
    h.recorder.audio = np.ones(SR, dtype=np.float32)
    h.session.ptt_press()
    assert h.recorder.starts == [{"device": 7, "blocksize": None, "accumulate": True}]
    assert h.session.recording
    assert h.indicator.state == "listening"
    assert h.statuses[-1] == (ipc.GRAVANDO, "")
    assert h.trays[-1] == ("gravando...", True)

    h.session.ptt_release()
    assert not h.session.recording
    assert h.indicator.texts[-1] == ""  # balão da prévia limpo
    assert h.indicator.state == "processing"
    assert h.statuses[-1] == (ipc.TRANSCREVENDO, "")
    assert h.trays[-1] == ("transcrevendo...", False)
    item = h.queue.get_nowait()
    assert item.audio is h.recorder.audio
    assert item.capture.handsfree is False
    assert isinstance(item.t_release, float)


def test_cada_gravacao_e_uma_captura_nova(harness):
    h = harness()
    h.recorder.audio = np.ones(SR, dtype=np.float32)
    for _ in range(2):
        h.session.ptt_press()
        h.session.ptt_release()
    first, second = h.queue.get_nowait(), h.queue.get_nowait()
    assert first.capture is not second.capture


def test_ptt_sem_audio_volta_a_aguardar(harness):
    h = harness()
    h.session.ptt_press()
    h.session.ptt_release()
    assert h.queue.empty()
    assert h.indicator.state == "idle"
    assert h.statuses[-1] == (ipc.AGUARDANDO, "")
    assert h.trays[-1] == ("aguardando", False)


def test_ptt_microfone_que_nao_abre_nao_levanta_e_mostra_erro(harness):
    h = harness()
    h.recorder.fail = OSError("dispositivo sumiu")
    h.session.ptt_press()  # não levanta: o pynput derrubaria o listener do atalho
    assert not h.session.recording
    assert h.indicator.state == "error"
    assert h.statuses[-1] == (ipc.ERRO, "microfone: dispositivo sumiu")
    assert h.notes == ["Não foi possível abrir o microfone: dispositivo sumiu"]
    h.session.ptt_release()  # a tecla solta depois: no-op
    assert h.queue.empty()

    assert h.timers.delays == [START_ERROR_HOLD_S]
    h.timers.fire()  # fim da exibição do erro
    assert h.indicator.state == "idle"
    assert h.statuses[-1] == (ipc.AGUARDANDO, "")
    h.recorder.fail = None
    h.session.ptt_press()
    assert h.session.recording  # o atalho segue vivo


def test_acao_nova_encerra_o_erro_em_exibicao(harness):
    h = harness()
    h.recorder.fail = OSError("x")
    h.session.ptt_press()
    h.recorder.fail = None
    h.session.ptt_press()
    assert h.indicator.state == "listening"
    assert h.statuses[-1] == (ipc.GRAVANDO, "")
    published = len(h.statuses)
    h.timers.fire()  # o timer do erro antigo não apaga a gravação
    assert h.indicator.state == "listening"
    assert len(h.statuses) == published


def test_nivel_do_microfone_pulsa_o_orb(harness):
    h = harness()
    h.session.ptt_press()
    h.recorder.on_level(np.full((512, 1), 0.12, dtype=np.float32))  # bloco do PortAudio
    assert h.indicator.levels == [pytest.approx(vad.level_from_rms(0.12), abs=1e-6)]
    assert len(h.indicator.bands[0]) == 7  # faixas da voz para as partículas


def test_cada_captura_comeca_com_um_medidor_de_faixas_novo(harness):
    h = harness()
    h.session.ptt_press()
    first = h.session._meter
    h.session.ptt_release()
    h.session.ptt_press()
    assert h.session._meter is not first  # o piso de ruído aprende cada captura


def test_etapas_do_ditado_vao_para_o_indicador(harness):
    h = harness()
    h.session.show_stage("polishing")
    h.session.show_stage("pasted")
    assert h.indicator.stages == ["polishing", "pasted"]


# ---------------------------------------------------------------- exclusão mútua


def test_ptt_e_no_op_durante_o_maos_livres(harness):
    h = harness()
    h.session.toggle_handsfree()
    assert h.session.handsfree
    h.session.ptt_press()
    assert not h.session.recording
    assert len(h.recorder.starts) == 1  # só o stream do mãos-livres


def test_maos_livres_nao_liga_durante_a_gravacao(harness):
    h = harness()
    h.session.ptt_press()
    h.session.toggle_handsfree()
    assert not h.session.handsfree
    assert h.detector.log == []
    assert len(h.recorder.starts) == 1


def test_ptt_e_toggle_concorrente_sao_no_op_enquanto_o_maos_livres_liga(harness):
    """Enquanto o VAD carrega, o microfone já é do mãos-livres (antes: dois streams)."""
    h = harness()
    h.detector.load_gate = threading.Event()
    toggler = threading.Thread(target=h.session.toggle_handsfree)
    toggler.start()
    wait_for(lambda: h.detector.loading)
    h.session.ptt_press()
    assert not h.session.recording
    h.session.toggle_handsfree()  # duplo-clique: ignorado
    h.detector.load_gate.set()
    toggler.join(3)
    assert h.session.handsfree
    assert len(h.recorder.starts) == 1


# ---------------------------------------------------------------- mãos-livres


def test_maos_livres_liga_com_o_vad_e_projeta_o_repouso(harness):
    h = harness()
    h.session.toggle_handsfree()
    assert h.session.handsfree
    assert h.detector.log == ["load", "reset"]
    assert h.recorder.starts == [{"device": 7, "blocksize": vad.CHUNK, "accumulate": False}]
    assert h.indicator.state == "ready"
    assert h.statuses[-1] == (ipc.MAOS_LIVRES, "")
    assert h.trays[-1] == (HANDSFREE_TITLE, False)
    assert h.notes == [
        "Mãos-livres ligado: fale e pause — o texto cola sozinho. Clique para parar."
    ]
    assert [t.name for t in h.threads] == ["VadLoop"]  # live_preview desligado


def test_maos_livres_sem_modelo_e_no_op(harness):
    h = harness(model_ready=False)
    h.session.toggle_handsfree()
    assert not h.session.handsfree
    assert h.detector.log == [] and h.statuses == []


def test_limiar_do_vad_vem_das_configuracoes_da_sessao(harness):
    h = harness(cfg={"vad_threshold": 0.75})
    h.session.toggle_handsfree()
    h.recorder.push(_chunk(SPEECH_1), _chunk(SPEECH_1))  # 0,7 < 0,75: não é fala
    wait_for(lambda: h.detector.log.count(("prob", SPEECH_1)) == 2)
    assert h.indicator.state == "ready"
    h.recorder.push(_chunk(SPEECH_2))  # 0,8: é
    wait_for(lambda: h.indicator.state == "listening")


def test_segmentos_vao_para_a_fila_com_a_captura_da_sessao(harness):
    h = harness()
    h.session.toggle_handsfree()
    h.recorder.push(_chunk(SPEECH_1), _chunk(SPEECH_1))
    wait_for(lambda: h.indicator.state == "listening")
    assert h.statuses[-1] == (ipc.GRAVANDO, "")
    h.recorder.push(_chunk(0), _chunk(0))  # 64 ms de silêncio fecham o segmento
    wait_for(lambda: h.statuses[-1] == (ipc.TRANSCREVENDO, ""))
    assert h.indicator.state == "processing"
    assert h.indicator.texts[-1] == ""  # a prévia sai de cena
    h.recorder.push(_chunk(SPEECH_1), _chunk(0), _chunk(0))
    first, second = h.queue.get(timeout=3), h.queue.get(timeout=3)
    assert first.capture.handsfree
    assert first.capture is second.capture  # a mesma sessão continua o próprio texto


def test_parar_no_meio_da_fala_faz_flush_e_volta_ao_repouso(harness):
    h = harness()
    h.session.toggle_handsfree()
    h.recorder.push(_chunk(SPEECH_1), _chunk(SPEECH_1))
    wait_for(lambda: h.indicator.state == "listening")
    h.session.toggle_handsfree()  # desliga no meio da frase
    assert not h.session.handsfree
    assert h.recorder.stops == 1
    h.join()  # o VadLoop drenou, fez flush e reconciliou
    assert h.queue.qsize() == 1  # a frase interrompida ainda vale
    assert h.indicator.state == "processing"
    assert h.statuses[-1] == (ipc.TRANSCREVENDO, "")
    assert h.indicator.texts[-1] == ""

    item = h.session.next_work()  # o worker pega o flush
    assert item.capture.handsfree
    h.session.work_done()
    assert h.indicator.state == "idle"
    h.timers.fire()  # carência do título
    assert h.statuses[-1] == (ipc.AGUARDANDO, "")
    assert h.trays[-1] == ("aguardando", False)


def test_stop_handsfree_e_idempotente(harness):
    h = harness()
    h.session.stop_handsfree()
    assert h.recorder.stops == 0
    h.session.toggle_handsfree()
    h.session.stop_handsfree()
    h.session.stop_handsfree()
    assert h.recorder.stops == 1


def test_sessao_nova_tem_captura_nova_e_o_atrasado_segue_a_antiga(harness):
    """Bug A: o fim da última colagem era um campo único do app, zerado pela sessão nova
    na thread do toggle — o segmento atrasado da sessão anterior colava sem espaço."""
    h = harness()
    h.session.toggle_handsfree()
    h.recorder.push(_chunk(SPEECH_1), _chunk(0), _chunk(0))
    first = h.queue.get(timeout=3)
    first.capture.pasted("Primeiro.")  # o worker colou o 1º segmento
    h.recorder.push(_chunk(SPEECH_1))
    wait_for(lambda: h.indicator.state == "listening")
    h.session.toggle_handsfree()  # para no meio da fala: o flush fica na fila...
    h.session.toggle_handsfree()  # ...e a sessão nova liga antes de o worker pegá-lo
    late = h.queue.get(timeout=3)
    h.recorder.push(_chunk(SPEECH_2), _chunk(0), _chunk(0))
    new = h.queue.get(timeout=3)

    assert late.capture is first.capture
    assert new.capture is not first.capture
    assert new.capture.payload("Novo.") == "Novo."  # sessão nova: sem continuidade
    assert late.capture.payload("Atrasado.") == " Atrasado."  # o atrasado continua a sua


def test_sessao_nova_espera_o_loop_anterior_drenar_antes_de_zerar_o_silero(harness):
    """Bug B: parar → ligar rápido zerava o Silero com o VadLoop velho ainda drenando."""
    h = harness()
    h.session.toggle_handsfree()
    h.recorder.push(_chunk(SPEECH_1))
    wait_for(lambda: h.indicator.state == "listening")
    h.detector.slow = 0.02  # Silero lento: o dreno da 1ª sessão leva ~100 ms
    h.recorder.push(*[_chunk(SPEECH_1)] * 5)
    h.session.toggle_handsfree()  # desliga com blocos ainda na fila
    h.session.toggle_handsfree()  # liga de novo na hora
    assert h.session.handsfree

    log = h.detector.log
    resets = [i for i, entry in enumerate(log) if entry == "reset"]
    probs_1 = [i for i, entry in enumerate(log) if entry == ("prob", SPEECH_1)]
    assert len(resets) == 2
    assert len(probs_1) == 6  # o dreno processou tudo o que o microfone entregou
    assert max(probs_1) < resets[1]  # e só depois o Silero foi zerado para a sessão nova
    flush = h.queue.get_nowait()  # a frase interrompida entrou, com a captura dela
    h.detector.slow = 0.0
    h.recorder.push(_chunk(SPEECH_2), _chunk(0), _chunk(0))
    assert h.queue.get(timeout=3).capture is not flush.capture


def test_loop_anterior_travado_e_abandonado_sem_mexer_na_sessao_nova(harness):
    """Bug B: o loop velho zerava ``speech_active`` e reconciliava por cima da sessão nova."""
    h = harness(drain_timeout_s=0.05)
    h.session.toggle_handsfree()
    h.detector.hold(SPEECH_1)  # o Silero trava nos chunks da 1ª sessão
    h.recorder.push(_chunk(SPEECH_1), _chunk(SPEECH_1))
    wait_for(lambda: h.detector.waiting)
    h.session.toggle_handsfree()  # desliga: o loop 1 não consegue drenar
    h.session.toggle_handsfree()  # liga: espera o prazo e segue sem ele
    assert h.session.handsfree
    assert h.indicator.state == "ready"
    h.recorder.push(_chunk(SPEECH_2))
    wait_for(lambda: h.indicator.state == "listening")  # a 2ª sessão está ouvindo
    texts = list(h.indicator.texts)

    h.detector.release()  # o loop 1 destrava...
    h.threads[0].join(3)
    assert not h.threads[0].is_alive()
    # ...não chama mais o Silero (o 2º chunk da 1ª sessão fica sem prob)...
    assert h.detector.log.count(("prob", SPEECH_1)) == 1
    # ...e não mexe na sessão nova: segue ouvindo, sem limpar o balão.
    assert h.indicator.state == "listening"
    assert h.statuses[-1] == (ipc.GRAVANDO, "")
    assert h.indicator.texts == texts
    assert h.queue.get_nowait().capture.handsfree  # o flush dela entrou na fila mesmo assim


def test_vad_quebrado_derruba_a_sessao_com_erro_visivel(harness):
    h = harness(cfg={"live_preview": True})
    h.session.toggle_handsfree()
    h.detector.fail_prob = RuntimeError("silero quebrou")
    h.recorder.push(*[_chunk(SPEECH_1)] * 3)
    wait_for(lambda: not h.session.handsfree)
    h.join()  # o VadLoop e a prévia da sessão terminaram
    assert h.recorder.stops == 1
    assert h.indicator.state == "error"
    assert h.statuses[-1] == (ipc.ERRO, "mãos-livres: silero quebrou")
    assert h.notes[-1] == "Modo mãos-livres desligado por erro: silero quebrou"
    assert h.timers.delays == [ABORT_ERROR_HOLD_S]
    h.timers.fire()
    assert h.indicator.state == "idle"
    assert h.statuses[-1] == (ipc.AGUARDANDO, "")
    assert h.trays[-1] == ("aguardando", False)


def test_vad_indisponivel_avisa_e_libera_o_microfone(harness):
    h = harness()
    h.detector.fail_load = ImportError("sem silero")
    h.session.toggle_handsfree()
    assert not h.session.handsfree
    assert h.recorder.starts == []
    assert h.indicator.state == "error"
    assert h.statuses[-1] == (ipc.ERRO, "mãos-livres indisponível: sem silero")
    assert h.notes == ["Modo mãos-livres indisponível: sem silero"]
    h.timers.fire()
    assert h.statuses[-1] == (ipc.AGUARDANDO, "")
    h.session.ptt_press()
    assert h.session.recording  # o push-to-talk segue valendo


def test_microfone_que_nao_abre_no_maos_livres(harness):
    h = harness()
    h.recorder.fail = OSError("ocupado")
    h.session.toggle_handsfree()
    assert not h.session.handsfree
    assert h.threads == []
    assert h.statuses[-1] == (ipc.ERRO, "microfone: ocupado")
    assert h.notes == ["Não foi possível abrir o microfone: ocupado"]
    h.recorder.fail = None
    h.session.toggle_handsfree()
    assert h.session.handsfree


# ---------------------------------------------------------------- prévia ao vivo


def test_previa_do_ptt_mostra_a_cauda_e_some_ao_soltar(harness):
    h = harness(cfg={"live_preview": True}, transcribe=lambda audio: "olá mundo")
    h.recorder.frames = [_sine(1.0)]
    h.session.ptt_press()
    wait_for(lambda: "olá mundo" in h.indicator.texts)
    h.session.ptt_release()
    h.join()
    assert h.indicator.texts[-1] == ""
    assert [t.name for t in h.threads] == ["PartialsLoop"]


def test_previa_desligada_nao_sobe_o_loop(harness):
    h = harness(cfg={"live_preview": False})
    h.recorder.frames = [_sine(1.0)]
    h.session.ptt_press()
    h.session.ptt_release()
    assert h.threads == []


def test_previa_pula_o_tick_com_o_modelo_ocupado(harness):
    calls = []
    h = harness(cfg={"live_preview": True}, transcribe=lambda audio: calls.append(1) or "oi")
    h.recorder.frames = [_sine(1.0)]
    with h.model_lock:  # o worker está transcrevendo um ditado
        h.session.ptt_press()
        time.sleep(0.05)  # ~10 ticks
        assert calls == []
    wait_for(lambda: calls)


def test_previa_atrasada_nao_ressuscita_texto_depois_do_fim(harness):
    entered, go = threading.Event(), threading.Event()

    def slow(audio):
        entered.set()
        go.wait(3)
        return "texto velho"

    h = harness(cfg={"live_preview": True}, transcribe=slow)
    h.recorder.frames = [_sine(1.0)]
    h.session.ptt_press()
    assert entered.wait(3)  # a prévia está no meio da inferência
    h.session.ptt_release()  # a gravação acaba antes dela
    go.set()
    h.join()
    assert "texto velho" not in h.indicator.texts


def test_previa_do_maos_livres_nao_volta_depois_do_segmento_fechar(harness):
    entered, go = threading.Event(), threading.Event()

    def slow(audio):
        entered.set()
        go.wait(3)
        return "texto velho"

    h = harness(cfg={"live_preview": True}, transcribe=slow)
    h.session.toggle_handsfree()
    h.recorder.push(*[_chunk(SPEECH_1)] * 12)  # > 0,3 s de fala: a prévia transcreve
    assert entered.wait(3)
    h.recorder.push(_chunk(0), _chunk(0))  # o segmento fecha durante a inferência
    h.queue.get(timeout=3)
    go.set()
    h.session.stop_handsfree()
    h.join()
    assert "texto velho" not in h.indicator.texts


# ---------------------------------------------------------------- worker


def test_worker_ocupado_e_carencia_do_titulo(harness):
    h = harness()
    h.recorder.audio = np.ones(SR, dtype=np.float32)
    h.session.ptt_press()
    h.session.ptt_release()
    h.session.next_work()
    assert h.indicator.state == "processing"
    assert h.statuses[-1] == (ipc.TRANSCREVENDO, "")
    h.session.work_done()
    assert h.indicator.state == "idle"  # o orb volta na hora
    assert h.statuses[-1] == (ipc.TRANSCREVENDO, "")  # o "ok: …" do worker fica legível
    assert h.timers.delays == [GRACE_S]
    h.timers.fire()
    assert h.statuses[-1] == (ipc.AGUARDANDO, "")
    assert h.trays[-1] == ("aguardando", False)


def test_worker_com_fila_nao_agenda_a_carencia(harness):
    h = harness()
    h.recorder.audio = np.ones(SR, dtype=np.float32)
    for _ in range(2):
        h.session.ptt_press()
        h.session.ptt_release()
    h.session.next_work()
    h.session.work_done()
    assert h.indicator.state == "processing"  # ainda há um ditado na fila
    assert h.timers.delays == []


def test_worker_durante_a_gravacao_nao_apaga_o_gravando(harness):
    h = harness()
    h.recorder.audio = np.ones(SR, dtype=np.float32)
    h.session.ptt_press()
    h.session.ptt_release()
    h.session.ptt_press()  # o usuário já grava o próximo
    h.session.next_work()
    assert h.indicator.state == "listening"
    assert h.statuses[-1] == (ipc.GRAVANDO, "")
    h.session.work_done()
    h.timers.fire()
    assert h.indicator.state == "listening"
    assert h.statuses[-1] == (ipc.GRAVANDO, "")


def test_destino_com_falha_nao_trava_a_sessao(harness):
    def broken(*args):
        raise RuntimeError("bandeja fora do ar")

    h = harness(show_tray=broken, publish_status=broken)
    h.recorder.audio = np.ones(SR, dtype=np.float32)
    h.session.ptt_press()
    h.session.ptt_release()
    assert h.queue.qsize() == 1
    assert h.indicator.state == "processing"
