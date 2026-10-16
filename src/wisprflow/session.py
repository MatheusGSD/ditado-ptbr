"""Sessão de ditado da bandeja: push-to-talk, mãos-livres, prévia ao vivo e estado do app.

Tudo o que acontece entre o microfone e a fila do worker mora aqui:

- **Exclusão mútua.** O microfone tem um dono por vez: a gravação push-to-talk (PTT) ou a
  sessão mãos-livres. PTT é no-op durante o mãos-livres (inclusive enquanto ele liga ou
  desliga) e o mãos-livres não liga durante uma gravação.
- **Captura.** Cada gravação PTT e cada sessão mãos-livres é uma :class:`Capture`, que vai
  em todo :class:`WorkItem` posto na fila. Ela guarda o fim da última colagem da própria
  captura (espaçamento do mãos-livres): um segmento atrasado de uma sessão anterior
  continua o texto DELA, e uma sessão nova começa sem continuidade.
- **VadLoop** (thread por sessão mãos-livres): chunks de 512 → Silero → ``SegmentAssembler``
  → segmentos na fila. Ligar uma sessão nova espera o VadLoop da anterior drenar
  (≤ ``drain_timeout_s``) antes de zerar o Silero; o loop velho nunca mexe no estado da
  sessão nova.
- **PartialsLoop** (thread por captura, com ``live_preview``): a prévia ao vivo transcreve
  a cauda (≤ 28 s) a cada ~1,5 s e mostra no indicador. Display-only; pula o tick quando o
  modelo está ocupado.
- **Projeção.** Uma função só (:func:`project`) leva o estado da sessão (gravando,
  mãos-livres, fala em andamento, ocupado, erro) ao estado do app publicado para a janela,
  ao estado do orb e ao título estável da bandeja. Mensagens transitórias ("ok: …",
  "erro: …", avisos, progresso do modelo) seguem como eventos explícitos de quem as produz.

Interface (o que o chamador precisa saber):

- ``ptt_press()``/``ptt_release()`` — chamados na thread do atalho; nunca levantam (uma
  exceção ali derrubaria o listener do teclado).
- ``toggle_handsfree()`` — liga/desliga o mãos-livres. BLOQUEIA (carrega o VAD, espera o
  loop anterior, abre o microfone): chamar numa thread própria, nunca na do Tk. Um toggle
  por vez; o concorrente é ignorado (duplo-clique). ``stop_handsfree()`` desliga
  (idempotente; usado ao sair).
- ``next_work()``/``work_done()`` — só a thread do worker: o próximo ditado (bloqueia até
  haver um) e o aviso de que ele terminou. O orb volta ao estado real na hora; o estado do
  app e o título voltam ao repouso após ``grace_s`` (o "ok: …" do worker fica legível).
- ``recording``/``handsfree`` — leitura de qualquer thread.

Adaptadores injetados (os testes passam falsos): ``recorder`` (``app.Recorder``),
``detector`` (``vad.SileroVad``), ``indicator`` (``OrbWidget``/``IndicatorAdapter``),
``work_queue``, a transcrição da prévia (``transcribe``, ``model_lock`` compartilhado com
o worker, ``model_ready``), o microfone escolhido (``microphone``) e os destinos
``publish_status`` (estado do app), ``show_tray`` (título e ícone da bandeja), ``notify``
(balão), ``schedule`` (timers) e ``spawn`` (threads). Nada pesado no import:
torch/sounddevice/pynput ficam nos adaptadores.
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, NamedTuple

import numpy as np

from . import config, ipc, settings, vad
from .platform.widget import resolve_state

# ---------------------------------------------------------------------------
# Prévia ao vivo (lógica pura)
# ---------------------------------------------------------------------------

# Janela máxima da prévia. Abaixo de 30 s para NUNCA cair no caminho long-form
# de model.transcribe (que é mais lento e muda o modo de decodificação).
MAX_WINDOW_S = 28.0

# Tamanho da cauda exibida no indicador (últimos ~70 caracteres da prévia).
TAIL_CHARS = 70


def build_window(
    frames: list,
    *,
    max_s: float = MAX_WINDOW_S,
    sample_rate: int = config.SAMPLE_RATE,
    min_duration_s: float = config.MIN_DURATION_S,
    silence_rms: float = config.SILENCE_RMS,
) -> np.ndarray | None:
    """Monta a janela de áudio da prévia a partir de um snapshot de frames.

    Concatena os frames (shape ``(n, 1)`` do sounddevice → 1-D) e mantém só os
    ÚLTIMOS ``max_s`` segundos. Retorna ``None`` quando não vale transcrever:
    sem frames, áudio mais curto que ``min_duration_s`` ou mais silencioso que
    ``silence_rms`` — os mesmos limiares do ditado final, que aqui também evitam
    alucinação do Whisper sobre silêncio.
    """
    if not frames:
        return None
    audio = np.concatenate(frames, axis=0)
    audio = np.asarray(audio, dtype=np.float32).reshape(-1)
    if len(audio) < int(sample_rate * min_duration_s):
        return None
    max_samples = int(sample_rate * max_s)
    if len(audio) > max_samples:
        audio = audio[-max_samples:]
    if float(np.sqrt(np.mean(audio**2))) < silence_rms:
        return None
    return audio


def tail(text: str, max_chars: int = TAIL_CHARS) -> str:
    """Cauda da prévia para o indicador: últimos ``max_chars``, cortada em palavra.

    Texto curto volta inalterado; truncado ganha prefixo ``…`` e o corte acontece
    numa fronteira de palavra quando possível (o fim da fala é o que interessa).
    """
    text = (text or "").strip()
    if len(text) <= max_chars:
        return text
    cut = text[-(max_chars - 1) :]
    space = cut.find(" ")
    if 0 <= space < len(cut) - 1:
        cut = cut[space + 1 :]
    return "…" + cut


# ---------------------------------------------------------------------------
# Projeção: estado da sessão → estado do app, orb e título da bandeja (pura)
# ---------------------------------------------------------------------------

HANDSFREE_TITLE = "mãos-livres — clique no widget para parar"


@dataclass(frozen=True)
class View:
    """Como o estado da sessão aparece para o usuário (ver :func:`project`)."""

    orb: str  # estado do orb (platform.widget.STATES)
    status: str  # estado do app publicado para a janela (ipc)
    detail: str  # detalhe do erro ("" nos demais estados)
    title: str | None  # título estável da bandeja; None = o erro não troca o título
    tray_recording: bool  # ícone vermelho da bandeja (só na gravação push-to-talk)


def project(
    *,
    recording: bool = False,
    handsfree: bool = False,
    speech_active: bool = False,
    busy: bool = False,
    error: str | None = None,
) -> View:
    """A projeção única do estado da sessão.

    Precedência do orb e do estado do app: erro > gravando/fala em andamento > ocupado
    (ditado na fila ou no worker) > mãos-livres em repouso > aguardando. O título estável
    segue o modo: gravando > mãos-livres > transcrevendo > aguardando.
    """
    orb = resolve_state(
        recording=recording,
        handsfree=handsfree,
        speech_active=speech_active,
        busy=busy,
        error=error is not None,
    )
    if error is not None:
        return View(orb, ipc.ERRO, error, None, recording)
    if recording or speech_active:
        status = ipc.GRAVANDO
    elif busy:
        status = ipc.TRANSCREVENDO
    elif handsfree:
        status = ipc.MAOS_LIVRES
    else:
        status = ipc.AGUARDANDO
    if recording:
        title = "gravando..."
    elif handsfree:
        title = HANDSFREE_TITLE
    elif busy:
        title = "transcrevendo..."
    else:
        title = "aguardando"
    return View(orb, status, "", title, recording)


# ---------------------------------------------------------------------------
# Captura e item de trabalho
# ---------------------------------------------------------------------------


class Capture:
    """Uma gravação push-to-talk ou uma sessão mãos-livres: a identidade de cada ditado.

    Guarda o fim da última colagem bem-sucedida da captura (espaçamento do mãos-livres).
    Só o worker chama :meth:`payload`/:meth:`pasted` — uma thread —, então dispensa lock.
    """

    def __init__(self, *, handsfree: bool) -> None:
        self.handsfree = handsfree
        self.tail: str | None = None  # fim da última colagem desta captura

    def payload(self, final: str) -> str:
        """O que colar para o texto final: no mãos-livres, prefixado pelo separador.

        Sem isto, segmentos consecutivos da sessão grudam ("esperava.O deploy"). O 1º
        segmento da sessão não ganha espaço (``vad.paste_separator``); a gravação
        push-to-talk cola o texto como está.
        """
        if not self.handsfree:
            return final
        return vad.paste_separator(self.tail, final) + final

    def pasted(self, payload: str) -> None:
        """Registra uma colagem BEM-SUCEDIDA: a referência do separador do próximo segmento.

        Um segmento que não colou não pode grudar o espaço do próximo nele — o chamador só
        avisa as colagens que deram certo.
        """
        self.tail = payload

    def __repr__(self) -> str:
        return f"Capture(handsfree={self.handsfree}, tail={self.tail!r})"


class WorkItem(NamedTuple):
    """Um ditado na fila do worker: o áudio, quando a fala acabou e de qual captura veio."""

    audio: Any
    t_release: float  # perf_counter() do fim da fala (tecla solta / segmento fechado)
    capture: Capture


# ---------------------------------------------------------------------------
# Sessão de ditado
# ---------------------------------------------------------------------------

START_ERROR_HOLD_S = 2.0  # VAD indisponível / microfone não abriu: erro visível por isto
ABORT_ERROR_HOLD_S = 3.0  # VAD quebrou no meio da sessão
GRACE_S = 3.0  # carência do título "ok: …" antes de voltar ao repouso
PREVIEW_EVERY_S = 1.5  # intervalo entre os ticks da prévia ao vivo
POLL_S = 0.2  # espera máxima do VadLoop por um bloco (o quanto ele demora a ver o stop)
DRAIN_TIMEOUT_S = 1.0  # sessão nova espera o VadLoop anterior drenar no máximo isto
VAD_MAX_FAILURES = 3  # falhas seguidas do Silero que derrubam a sessão

# Dono do microfone (``DictationSession._mode``).
_IDLE = "livre"
_PTT = "ptt"
_HF_STARTING = "maos-livres ligando"
_HF = "maos-livres"
_HF_STOPPING = "maos-livres desligando"


def _start_timer(delay: float, fn: Callable[[], None]) -> None:
    timer = threading.Timer(delay, fn)
    timer.daemon = True  # nunca segura a saída do app
    timer.start()


def _start_thread(target: Callable[..., None], name: str, *args: Any) -> None:
    threading.Thread(target=target, args=args, daemon=True, name=name).start()


def _no_tray(title: str, recording: bool) -> None:
    pass


def _no_notify(message: str) -> None:
    pass


class _Recording:
    """Uma gravação push-to-talk em andamento."""

    def __init__(self) -> None:
        self.capture = Capture(handsfree=False)
        self.stop = threading.Event()  # encerra a prévia desta gravação


class _HandsfreeRun:
    """Uma sessão mãos-livres: o estado que só ela e o seu VadLoop tocam."""

    def __init__(self, assembler: vad.SegmentAssembler) -> None:
        self.capture = Capture(handsfree=True)
        self.assembler = assembler
        self.chunk_queue: queue.Queue = queue.Queue()  # blocos do microfone
        self.stop = threading.Event()  # encerra o VadLoop (que drena) e a prévia
        self.done = threading.Event()  # o VadLoop terminou: drenou, fez flush, reconciliou
        # A sessão seguinte cansou de esperar o dreno: o loop não usa mais o Silero.
        self.abandoned = threading.Event()
        self.speech_active = False  # entre o "start" e o fechamento do segmento


class DictationSession:
    """A sessão de ditado da bandeja (ver a doc do módulo para a interface completa)."""

    def __init__(
        self,
        *,
        recorder: Any,
        detector: Any,
        indicator: Any,
        work_queue: queue.Queue,
        transcribe: Callable[[np.ndarray], str],
        model_lock: threading.Lock,
        model_ready: Callable[[], bool],
        microphone: Callable[[], Any] = lambda: None,
        publish_status: Callable[[str, str], None] = ipc.write_status,
        show_tray: Callable[[str, bool], None] = _no_tray,
        notify: Callable[[str], None] = _no_notify,
        schedule: Callable[[float, Callable[[], None]], None] = _start_timer,
        spawn: Callable[..., None] = _start_thread,
        preview_every_s: float = PREVIEW_EVERY_S,
        poll_s: float = POLL_S,
        drain_timeout_s: float = DRAIN_TIMEOUT_S,
        grace_s: float = GRACE_S,
    ) -> None:
        self._recorder = recorder
        self._detector = detector
        self._indicator = indicator
        self._queue = work_queue
        self._transcribe = transcribe
        self._model_lock = model_lock
        self._model_ready = model_ready
        self._microphone = microphone
        self._publish_status = publish_status
        self._show_tray = show_tray
        self._notify = notify
        self._schedule = schedule
        self._spawn = spawn
        self._preview_every_s = preview_every_s
        self._poll_s = poll_s
        self._drain_timeout_s = drain_timeout_s
        self._grace_s = grace_s
        # Todo o estado abaixo só muda com ``_lock``; as projeções também saem sob ele,
        # na ordem das mudanças (nada de estado velho publicado por cima do novo).
        self._lock = threading.Lock()
        self._toggle_lock = threading.Lock()  # um toggle do mãos-livres por vez
        self._mode = _IDLE
        self._ptt: _Recording | None = None
        self._hf: _HandsfreeRun | None = None  # sessão mãos-livres ligada
        self._draining: _HandsfreeRun | None = None  # desligada, VadLoop ainda drenando
        self._processing = False  # o worker está com um ditado
        self._error: str | None = None
        self._error_gen = 0
        # Faixas da voz para o indicador; uma por captura (o piso aprende o microfone).
        self._meter = vad.BandMeter()

    # --- Leitura (qualquer thread) ---

    @property
    def recording(self) -> bool:
        """Há uma gravação push-to-talk em andamento."""
        return self._ptt is not None

    @property
    def handsfree(self) -> bool:
        """A sessão mãos-livres está ligada (marca do menu da bandeja)."""
        return self._hf is not None

    # --- Push-to-talk (thread do atalho) ---

    def ptt_press(self) -> None:
        """Tecla do atalho pressionada: começa a gravação. Nunca levanta."""
        with self._lock:
            if self._mode != _IDLE:
                return  # o mãos-livres (ou a troca dele) é dono do microfone
            self._mode = _PTT
            self._error = None  # a ação nova encerra um erro em exibição
            rec = self._ptt = _Recording()
        self._meter = vad.BandMeter()
        try:
            self._recorder.start(device=self._microphone(), on_level=self._push_level)
        except Exception as exc:
            print(f"[gravacao] o microfone não abriu: {exc}", flush=True)
            with self._lock:
                self._ptt = None
                self._mode = _IDLE
            self._fail(f"microfone: {exc}", START_ERROR_HOLD_S)
            self._notify(f"Não foi possível abrir o microfone: {exc}")
            return
        with self._lock:
            self._publish(status=True, title=True)
        # Prévia ao vivo: setting lido FRESCO a cada gravação → o toggle da janela vale na
        # próxima gravação, sem reiniciar.
        if settings.load_settings()["live_preview"] and self._model_ready():
            self._spawn(self._preview_loop, "PartialsLoop", rec.stop, self._recorder.snapshot)

    def ptt_release(self) -> None:
        """Tecla solta: fecha a gravação e põe o ditado na fila. Nunca levanta."""
        # PRIMEIRO o timestamp: é o momento que o usuário percebe como "soltei a tecla" — o
        # custo de parar o stream conta como fila.
        t_release = time.perf_counter()
        with self._lock:
            rec = self._ptt
            if rec is None:
                return
            rec.stop.set()  # a prévia não escreve mais (ela confere o stop sob o lock)
            self._sink(self._indicator.set_text, "")  # limpa o balão da prévia
        try:
            audio = self._recorder.stop()
        except Exception as exc:
            print(f"[gravacao] falha ao fechar o microfone: {exc}", flush=True)
            audio = None
        with self._lock:
            self._ptt = None
            self._mode = _IDLE
            if audio is not None:
                self._queue.put(WorkItem(audio, t_release, rec.capture))
            self._publish(status=True, title=True)

    # --- Mãos-livres (thread própria: o toggle bloqueia) ---

    def toggle_handsfree(self) -> None:
        """Liga/desliga o mãos-livres. Bloqueia: nunca chamar na thread do Tk."""
        if not self._toggle_lock.acquire(blocking=False):
            return  # duplo-clique: o 2º é ignorado enquanto o 1º não termina
        try:
            with self._lock:
                on = self._mode == _HF
            if on:
                self.stop_handsfree()
            else:
                self._start_handsfree()
        finally:
            self._toggle_lock.release()

    def stop_handsfree(self) -> None:
        """Desliga o mãos-livres (idempotente).

        O VadLoop drena o que o microfone já entregou, faz flush da fala em andamento (o
        usuário clicou para parar NO MEIO de uma frase — ela ainda vale) e reconcilia.
        """
        with self._lock:
            run = self._hf
            if run is None or self._mode != _HF:
                return
            self._hf = None  # primeiro: a marca do menu e a projeção saem do mãos-livres
            self._draining = run
            self._mode = _HF_STOPPING  # o microfone ainda é da sessão até fechar
        try:
            self._recorder.stop()  # accumulate=False → o retorno é None mesmo
        except Exception as exc:
            print(f"[maos-livres] falha ao fechar o microfone: {exc}", flush=True)
        run.stop.set()  # com o microfone fechado, o dreno pega até o último bloco
        with self._lock:
            self._mode = _IDLE

    def _start_handsfree(self) -> None:
        with self._lock:
            if self._mode != _IDLE or not self._model_ready():
                return
            self._mode = _HF_STARTING
            self._error = None
            previous = self._draining
        if previous is not None:
            self._wait_drained(previous)
        try:
            self._detector.load()  # lazy; a 1ª vez carrega o modelo (~2 MB, CPU)
            # Fresco: thresholds editáveis sem reiniciar. O esquema de preferências garante
            # cada chave presente e válida (inválida no arquivo = o padrão do vad).
            cfg = settings.load_settings()
            assembler = vad.SegmentAssembler(
                threshold=cfg["vad_threshold"],
                min_silence_ms=cfg["vad_min_silence_ms"],
                min_speech_ms=cfg["vad_min_speech_ms"],
            )
            self._detector.reset()  # o loop anterior já drenou: o Silero é desta sessão
        except Exception as exc:
            print(f"[maos-livres] Silero VAD indisponível: {exc}", flush=True)
            self._start_failed(
                f"mãos-livres indisponível: {exc}", f"Modo mãos-livres indisponível: {exc}"
            )
            return
        run = _HandsfreeRun(assembler)
        self._meter = vad.BandMeter()
        try:
            self._recorder.start(
                device=self._microphone(),
                blocksize=vad.CHUNK,  # o Silero exige chunks exatos de 512 @16 kHz
                chunk_queue=run.chunk_queue,
                accumulate=False,  # sessão longa não pode acumular frames
                on_level=self._push_level,
            )
        except Exception as exc:
            print(f"[maos-livres] o microfone não abriu: {exc}", flush=True)
            self._start_failed(f"microfone: {exc}", f"Não foi possível abrir o microfone: {exc}")
            return
        with self._lock:
            self._hf = run
            self._mode = _HF
            self._publish(status=True, title=True)
        self._spawn(self._vad_loop, "VadLoop", run)
        # Prévia ao vivo também no mãos-livres: o mesmo loop do PTT, com a fala em
        # andamento do assembler como fonte; o stop da sessão encerra os dois loops.
        if cfg["live_preview"]:
            self._spawn(self._preview_loop, "PartialsLoop", run.stop, assembler.snapshot)
        self._notify("Mãos-livres ligado: fale e pause — o texto cola sozinho. Clique para parar.")

    def _start_failed(self, detail: str, notice: str) -> None:
        """O mãos-livres não ligou: o microfone volta a ser livre e o erro aparece."""
        with self._lock:
            self._mode = _IDLE
        self._fail(detail, START_ERROR_HOLD_S)
        self._notify(notice)

    def _wait_drained(self, previous: _HandsfreeRun) -> None:
        """Espera o VadLoop da sessão anterior terminar antes de zerar o Silero.

        Se o prazo estoura, a sessão anterior é abandonada: o loop dela não chama mais o
        Silero nem mexe no estado projetado (o flush dela ainda entra na fila, com a sua
        captura).
        """
        if previous.done.wait(self._drain_timeout_s):
            return
        print("[maos-livres] a sessão anterior não drenou a tempo; seguindo sem ela", flush=True)
        previous.abandoned.set()
        with self._lock:
            if self._draining is previous:
                self._draining = None

    def _vad_loop(self, run: _HandsfreeRun) -> None:
        """Sessão mãos-livres: chunks → prob (Silero, CPU) → assembler → fila do worker.

        Segmento fechado entra no MESMO pipeline do push-to-talk, com ``t_release`` = fim
        da fala → a telemetria F0 mede o mãos-livres de graça.
        """
        chunker = vad.Chunker()
        try:
            failures = 0
            while not run.stop.is_set():
                try:
                    block = run.chunk_queue.get(timeout=self._poll_s)
                except queue.Empty:
                    continue
                for chunk in chunker.push(block):
                    try:
                        prob = self._detector.prob(chunk)
                    except Exception as exc:
                        failures += 1
                        if failures >= VAD_MAX_FAILURES:  # VAD quebrado → aborta com aviso
                            print(f"[maos-livres] VAD falhou {failures}x: {exc}", flush=True)
                            if self._abort(run, str(exc)):
                                return
                        continue
                    failures = 0
                    self._on_vad_event(run, *run.assembler.feed(chunk, prob))
            # Sessão encerrada: drena o que restou e faz flush da fala em andamento.
            while not run.abandoned.is_set():
                try:
                    block = run.chunk_queue.get_nowait()
                except queue.Empty:
                    break
                for chunk in chunker.push(block):
                    if run.abandoned.is_set():
                        break
                    try:
                        prob = self._detector.prob(chunk)
                    except Exception:
                        continue
                    self._on_vad_event(run, *run.assembler.feed(chunk, prob))
            self._close_run(run, run.assembler.flush())
        except Exception as exc:  # bug no loop: a sessão não pode ficar ligada sem ouvir
            print(f"[maos-livres] VadLoop falhou: {exc}", flush=True)
            self._abort(run, str(exc))
        finally:
            with self._lock:
                run.speech_active = False
                if self._draining is run:
                    self._draining = None
            run.done.set()

    def _on_vad_event(self, run: _HandsfreeRun, event: str, audio: Any) -> None:
        if event == "start":
            with self._lock:
                run.speech_active = True
                if self._counts(run):
                    self._publish(status=True)
        elif event == "segment":
            with self._lock:
                self._clear_preview(run)  # a prévia sai de cena; a colagem final assume
                run.speech_active = False
                self._enqueue(audio, time.perf_counter(), run.capture)

    def _close_run(self, run: _HandsfreeRun, audio: Any) -> None:
        """Fim do VadLoop: o flush entra na fila e o estado é reconciliado."""
        with self._lock:
            counts = self._counts(run)
            self._clear_preview(run)  # sessão acabou: some com a prévia pendente
            run.speech_active = False
            if self._draining is run:
                self._draining = None
            if audio is not None:
                self._enqueue(audio, time.perf_counter(), run.capture)
        if counts:  # abandonada: a sessão nova é dona da projeção
            self._settle()

    def _abort(self, run: _HandsfreeRun, detail: str) -> bool:
        """Encerra a sessão por erro (dentro do VadLoop); False se ela já não estava ligada."""
        with self._lock:
            if self._hf is not run:
                return False  # o usuário já desligou: a parada normal segue
            self._clear_preview(run)
            self._hf = None
            self._mode = _HF_STOPPING
            run.speech_active = False
        run.stop.set()  # a prévia desta sessão também para
        try:
            self._recorder.stop()
        except Exception:
            pass
        with self._lock:
            self._mode = _IDLE
        self._fail(f"mãos-livres: {detail}", ABORT_ERROR_HOLD_S)
        self._notify(f"Modo mãos-livres desligado por erro: {detail}")
        return True

    # --- Prévia ao vivo ---

    def _preview_loop(self, stop: threading.Event, snapshot: Callable[[], list]) -> None:
        """Prévia ao vivo: transcreve a cauda do áudio a cada tick e mostra no indicador.

        ``snapshot`` é a fonte de frames — a ÚNICA diferença entre os modos:
        ``Recorder.snapshot`` no push-to-talk (a gravação inteira) e
        ``SegmentAssembler.snapshot`` no mãos-livres (só a fala em andamento; entre falas
        vem vazio → o tick vira no-op e o balão fica como está até o segmento fechar).

        Display-only — nunca toca na fila nem no texto final. Modelo ocupado (ditado
        anterior ou o tick anterior) → pula o tick (``acquire`` não-bloqueante). Sai
        ≤ 1 tick após o ``stop``.
        """
        while not stop.wait(self._preview_every_s):
            window = build_window(snapshot())
            if window is None:
                continue  # curto/silêncio → não alimenta alucinação do Whisper
            if not self._model_lock.acquire(blocking=False):
                continue  # modelo ocupado → pula o tick (degradação graciosa)
            try:
                text = self._transcribe(window)
            except Exception:
                continue  # prévia nunca derruba a gravação
            finally:
                self._model_lock.release()
            # Quem encerra a captura limpa o balão sob este mesmo lock: texto velho nunca
            # reaparece depois do fim.
            with self._lock:
                if stop.is_set():
                    break  # a captura acabou durante a inferência
                if not snapshot():
                    continue  # mãos-livres: o segmento fechou durante a inferência
                if text:
                    self._sink(self._indicator.set_text, tail(text))

    def _push_level(self, block: Any) -> None:
        """Bloco de áudio → nível e faixas da voz no indicador (thread do PortAudio)."""
        samples = np.asarray(block, dtype=np.float32).reshape(-1)
        rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
        self._indicator.set_level(vad.level_from_rms(rms), self._meter.feed(samples))

    # --- Etapas do ditado (thread do worker) ---

    def show_stage(self, stage: str) -> None:
        """Etapa do ditado em processamento no indicador: ``polishing`` ou ``pasted``."""
        self._sink(self._indicator.set_stage, stage)

    # --- Worker ---

    def next_work(self) -> WorkItem:
        """O próximo ditado da fila (bloqueia). Só a thread do worker chama."""
        item = self._queue.get()
        with self._lock:
            self._processing = True
            # Cada item republica o seu estado (não herda o "polindo" do anterior durante
            # backlog) → a janela reflete o item em processamento.
            self._publish(status=True)
        return item

    def work_done(self) -> None:
        """O worker terminou o item de :meth:`next_work` (com ou sem erro)."""
        with self._lock:
            self._processing = False
            # O orb volta ao estado real IMEDIATAMENTE — ficar âmbar por 3 s com o texto
            # já colado lia como "delay estranho".
            self._publish(status=False)
            idle = self._queue.empty()
        self._queue.task_done()
        # O título "ok: …" fica legível pela carência via timer — o worker NUNCA dorme (um
        # sleep fazia o PRÓXIMO ditado esperar na fila; a F0 flagrou fila de 2,8 s).
        if idle:
            self._schedule(self._grace_s, self._settle)

    # --- Projeção (chamar os _publish/_enqueue/_clear_preview com self._lock) ---

    def _publish(self, *, status: bool, title: bool = False) -> None:
        """Projeta o estado atual: o orb sempre; o estado do app e o título sob pedido."""
        view = project(
            recording=self._ptt is not None,
            handsfree=self._hf is not None,
            speech_active=self._speech_active(),
            busy=self._busy(),
            error=self._error,
        )
        self._sink(self._indicator.set_state, view.orb)
        if status:
            self._sink(self._publish_status, view.status, view.detail)
        if title and view.title is not None:
            self._sink(self._show_tray, view.title, view.tray_recording)

    def _settle(self) -> None:
        """Reconcilia: o orb sempre; o estado do app e o título só em repouso.

        Fora do repouso (gravando, fala em andamento, ditado na fila ou no worker, erro)
        quem mudou o estado já publicou — reescrever aqui apagaria o "polindo" do worker.
        """
        with self._lock:
            rest = not (
                self._ptt is not None
                or self._speech_active()
                or self._busy()
                or self._error is not None
            )
            self._publish(status=rest, title=rest)

    def _fail(self, detail: str, hold_s: float) -> None:
        """Erro visível (orb + estado do app) por ``hold_s``; depois volta ao repouso."""
        with self._lock:
            self._error = detail
            self._error_gen += 1
            gen = self._error_gen
            self._publish(status=True)
        self._schedule(hold_s, lambda: self._end_error(gen))

    def _end_error(self, gen: int) -> None:
        with self._lock:
            if gen != self._error_gen or self._error is None:
                return  # outro erro tomou o lugar, ou uma ação nova já o encerrou
            self._error = None
        self._settle()

    def _enqueue(self, audio: Any, t_release: float, capture: Capture) -> None:
        self._queue.put(WorkItem(audio, t_release, capture))
        self._publish(status=True)

    def _counts(self, run: _HandsfreeRun) -> bool:
        """A sessão ``run`` ainda é a do estado projetado (ligada ou drenando)?"""
        return run is self._hf or run is self._draining

    def _clear_preview(self, run: _HandsfreeRun) -> None:
        """Some com a prévia de ``run`` — só se o balão ainda é dela."""
        if self._counts(run) and self._ptt is None:
            self._sink(self._indicator.set_text, "")

    def _speech_active(self) -> bool:
        return any(r is not None and r.speech_active for r in (self._hf, self._draining))

    def _busy(self) -> bool:
        return self._processing or not self._queue.empty()

    @staticmethod
    def _sink(fn: Callable[..., None], *args: Any) -> None:
        """Um destino com problema (bandeja, arquivo de estado) nunca trava a sessão."""
        try:
            fn(*args)
        except Exception as exc:
            print(f"[sessao] falha ao mostrar o estado: {exc}", flush=True)
