"""Wisprflow Local — ditado por voz multiplataforma (PT-BR).

Segure a tecla de atalho (padrão: Right Ctrl) para gravar, solte para transcrever
e colar o texto onde o cursor estiver. Roda em Windows, macOS e Linux.

Permissões:
  - Windows: nenhuma. Como Administrador, o atalho e a colagem alcançam também as
    janelas elevadas.
  - macOS: conceda Acessibilidade/Input Monitoring ao terminal/app em
    Ajustes do Sistema → Privacidade e Segurança.
  - Linux: requer X11 (Wayland tem suporte limitado a hook global).

Modelo de threads:
  - Main: loop de mensagens da bandeja (pystray) — bloqueia.
  - Listener do pynput: dispara início/fim da gravação.
  - Stream do sounddevice: roda durante a gravação (PTT) ou a sessão mãos-livres.
  - TranscriptionWorker (daemon): consome a fila → transcreve → salva → cola → registra
    a entrega (o ditado fica no Histórico mesmo se a colagem falhar).
  - PartialsLoop (prévia ao vivo) e VadLoop (mãos-livres): threads da sessão de ditado
    (wisprflow.session), que também projeta o estado do app, o orb e o título.
  - OrbWidget Tk (orb clássico ou partículas; RecordingIndicator se orb_enabled=False):
    clique no orb alterna o mãos-livres.

O WisprApp só liga as peças: atalho/orb/menu → sessão de ditado; worker → pipeline de
ditado e entrega.
"""

from __future__ import annotations

import atexit
import queue
import sys
import threading
import time

import numpy as np
import pystray
import sounddevice as sd

from . import (
    config,
    dictionary,
    history,
    ipc,
    microphones,
    particles,
    pipeline,
    polish,
    session,
    settings,
    snippets,
    vad,
)
from .datadir import DataDir
from .icon import TILE_IDLE, TILE_RECORDING, mic_image
from .load_progress import LoadProgress
from .model import is_model_cached, load_model, transcribe, warmup
from .platform import (
    HotkeyListener,
    IndicatorAdapter,
    OrbWidget,
    RecordingIndicator,
    copy_text,
    open_terminal,
    paste_text,
    send_undo,
    setup_logging,
)
from .platform.hotkey import is_valid_hotkey
from .training.data_collector import DataCollector
from .ui import launch_window

# ---------------------------------------------------------------------------
# Ícones da bandeja (glifo de microfone gerado em memória, ver wisprflow.icon)
# ---------------------------------------------------------------------------

ICON_IDLE = mic_image(64, tile=TILE_IDLE)  # microfone azul = aguardando
ICON_RECORDING = mic_image(64, tile=TILE_RECORDING)  # microfone vermelho = gravando

# Espera máxima pelo lock do histórico no salvamento ANTES da colagem. A janela segura o
# lock por milissegundos; se passar disso, cola assim mesmo e salva depois.
PENDING_SAVE_TIMEOUT_S = 1.0

# ---------------------------------------------------------------------------
# Recorder
# ---------------------------------------------------------------------------


def _hotkey_help() -> str:
    """O que fazer quando o atalho global não liga, no sistema em que o app está (sem ponto
    final: a janela acrescenta o dela).

    No Windows não é falta de privilégio: o hook funciona sem Administrador.
    """
    if sys.platform.startswith("win"):
        return "Feche e abra o app. Se continuar, escolha outro atalho em Configurações"
    if sys.platform == "darwin":
        return "Conceda permissão de Acessibilidade e Monitoramento de Entrada ao app"
    return "É preciso uma sessão X11 (o Wayland não é suportado)"


class Recorder:
    """Gerencia o ciclo de vida do InputStream e acumula frames de áudio.

    Os kwargs de ``start`` são opt-in do modo mãos-livres — os defaults preservam o
    comportamento do push-to-talk byte a byte: ``accumulate=True`` acumula frames p/
    transcrever no fim; ``chunk_queue`` recebe cada bloco (p/ o VAD; com
    ``blocksize=512`` o PortAudio entrega blocos exatos, exigência do Silero);
    ``accumulate=False`` é OBRIGATÓRIO em sessão longa (1 h ≈ 230 MB se acumulasse);
    ``on_level`` recebe cada bloco de áudio (nível e faixas da voz no indicador — o
    callback roda na thread de áudio do PortAudio, então o handler deve ser rápido).
    """

    def __init__(self):
        self._frames: list = []
        self._stream = None
        self._chunk_queue = None
        self._accumulate = True
        self._on_level = None

    def start(
        self, device=None, *, blocksize=None, chunk_queue=None, accumulate=True, on_level=None
    ) -> None:
        self._frames = []
        self._chunk_queue = chunk_queue
        self._accumulate = accumulate
        self._on_level = on_level
        self._stream = sd.InputStream(
            samplerate=config.SAMPLE_RATE,
            channels=1,
            dtype="float32",
            device=device,  # None = microfone padrão do SO; senão índice escolhido
            blocksize=blocksize or 0,  # 0 = variável (default do PortAudio)
            callback=self._callback,
        )
        self._stream.start()

    def stop(self) -> np.ndarray | None:
        if self._stream is None:
            return None
        self._stream.stop()
        self._stream.close()
        self._stream = None
        self._chunk_queue = None
        self._on_level = None
        if not self._frames:
            return None
        return np.concatenate(self._frames, axis=0).squeeze()

    def snapshot(self) -> list:
        """Cópia rasa dos frames acumulados (p/ os parciais, sem parar o stream).

        A lista só recebe appends durante a gravação, então ``list(...)`` de outra
        thread é seguro sob o GIL.
        """
        return list(self._frames)

    def _callback(self, indata, frames, time_info, status):
        if self._accumulate:
            self._frames.append(indata.copy())
        q = self._chunk_queue
        if q is not None:
            try:
                q.put_nowait(indata.copy().reshape(-1))
            except Exception:
                pass  # o callback do PortAudio nunca pode levantar
        cb = self._on_level
        if cb is not None:
            try:
                cb(indata)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Aplicação
# ---------------------------------------------------------------------------


class WisprApp:
    def __init__(self):
        self._processor = None
        self._model = None
        self._device = None
        self._icon = None
        self._hotkey: HotkeyListener | None = None
        self._collector = DataCollector()
        # Serializa o uso do modelo entre a transcrição final (worker) e a prévia
        # ao vivo (PartialsLoop). O worker adquire BLOQUEANTE; a prévia tenta sem
        # bloquear e pula o tick se ocupado.
        self._model_lock = threading.Lock()
        # Resultado do último ditado, em memória: "Copiar último ditado" na bandeja
        # (acesso ao texto mesmo quando nem a colagem nem o histórico funcionaram).
        self._last_result: str | None = None
        # Preferências do usuário (atalho/dispositivo) — fonte de verdade
        # compartilhada com a janela de Configurações.
        self._settings = settings.load_settings()
        self._hotkey_name = self._settings["hotkey"]  # o esquema garante (padrão: config.HOTKEY)
        self._mic = self._settings.get("microphone")  # nome (ou índice legado); None = auto
        self._mic_warned = None  # a escolha que sumiu e já foi avisada (avisa uma vez)
        # Indicador flutuante: orb clássico ou partículas (default; a aparência vem das
        # preferências e muda ao vivo) ou o overlay antigo "● ouvindo" (orb_enabled=False).
        # Todos falam o mesmo duck-type (set_state/set_text/set_level/...).
        self._appearance = particles.Appearance.from_settings(self._settings)
        if self._settings.get("orb_enabled", True):
            ox, oy = self._settings.get("orb_x"), self._settings.get("orb_y")
            self._indicator = OrbWidget(
                on_click=self._on_orb_click,
                on_move=self._save_orb_position,
                position=(ox, oy) if ox is not None and oy is not None else None,
                appearance=self._appearance,
            )
        else:
            self._indicator = IndicatorAdapter(RecordingIndicator())
        # Sessão de ditado: PTT, mãos-livres, prévia ao vivo e o estado do app (orb,
        # status.json, título) — tudo entre o microfone e a fila do worker.
        self._session = session.DictationSession(
            recorder=Recorder(),
            detector=vad.SileroVad(),  # lazy: só carrega na 1ª sessão mãos-livres
            indicator=self._indicator,
            work_queue=queue.Queue(),
            transcribe=lambda audio: transcribe(audio, self._processor, self._model, self._device),
            model_lock=self._model_lock,
            model_ready=lambda: self._model is not None,
            microphone=self._capture_device,  # o watcher troca a quente; vale na próxima captura
            show_tray=self._show_tray,
            notify=self._notify,
        )

    def run(self) -> None:
        # O ícone da bandeja sobe ANTES do carregamento do modelo (que leva
        # dezenas de segundos). Sem isso, lançado via atalho/pythonw — sem
        # console — o usuário não tem nenhum sinal de que o app subiu e acha que
        # "nada aconteceu". A inicialização pesada roda no callback `setup` do
        # pystray, que executa numa thread própria depois que o ícone já está
        # visível. Ver _on_ready.
        self._build_icon()
        self._icon.run(setup=self._on_ready)  # bloqueia a thread principal

    def _on_ready(self, icon) -> None:
        """Inicialização pesada, já com o ícone da bandeja visível."""
        icon.visible = True
        # Início manual (atalho/terminal) abre a janela junto com a bandeja —
        # só o ícone no tray (às vezes escondido no overflow do Windows) lê como
        # "não abriu nada". No autostart o app deve subir quieto, então ele
        # passa --sem-janela (ver autostart._launch_argv).
        if "--sem-janela" not in sys.argv:
            launch_window()
        if is_model_cached():
            self._set_title("carregando modelo...")
            self._notify("Carregando modelo... (pode levar alguns segundos)")
        else:
            self._set_title("baixando modelo...")
            self._notify(
                "Baixando o modelo de transcrição (~3 GB, só na primeira vez). "
                "Acompanhe o progresso na janela."
            )
        try:
            self._load_model()
            self._mark_interrupted()  # antes do worker: nenhum ditado deste processo em voo
            polish.preferences_loaded()  # embarcado ligado: o modelo sobe em segundo plano
            self._start_worker()
            self._register_hotkey()
            self._start_settings_watch()
            self._indicator.start()
            self._set_title("aguardando")
            self._notify(f"Pronto. Segure [{self._hotkey_name}] para falar.")
        except (Exception, SystemExit) as exc:  # feedback visível em vez de morrer em silêncio
            # _register_hotkey levanta SystemExit quando o hook do teclado falha.
            # Como _on_ready roda na thread de setup do pystray, um SystemExit não
            # encerraria o processo — só mataria essa thread em silêncio, deixando
            # a bandeja "pronta" e o atalho morto.
            # Tratamos como erro de inicialização (aviso + status p/ a janela).
            detail = (
                f"o atalho de teclado não ligou. {_hotkey_help()}"
                if isinstance(exc, SystemExit)
                else str(exc)
            )
            self._set_title("erro ao iniciar")
            self._notify(f"Erro ao iniciar: {detail}")
            ipc.write_status(ipc.ERRO, detail)  # senão a janela fica no banner "carregando…"
            self._indicator.set_state("error")
            print(f"Erro ao iniciar: {exc}", flush=True)

    def _capture_device(self) -> int | None:
        """Índice do microfone escolhido para a captura que começa; ``None`` = padrão do SO.

        A escolha é um nome (``microphones``): o índice é procurado agora, porque muda entre
        execuções. Se ela não está mais na lista, a captura usa o padrão do SO e a bandeja
        avisa uma vez por escolha.
        """
        choice = self._mic
        if choice is None:
            return None
        devices = microphones.query()
        gone = microphones.missing(choice, devices)
        if gone and choice != self._mic_warned:
            self._mic_warned = choice
            self._notify(f"Microfone “{gone}” indisponível. Usando o padrão do sistema.")
        return microphones.resolve(choice, devices)

    def _notify(self, msg: str) -> None:
        """Balão da bandeja (best-effort; nem todo backend/SO suporta)."""
        try:
            if self._icon:
                self._icon.notify(msg, "Wisprflow")
        except Exception:
            pass

    # --- Carregamento do modelo ---

    def _publish_load_progress(self, payload: dict) -> None:
        """Publica o avanço do preparo p/ a janela (status.json) e o tooltip da bandeja."""
        ipc.write_status(ipc.CARREGANDO, progress=payload)
        verb = "baixando" if payload.get("phase") == "download" else "carregando"
        self._set_title(f"{verb} modelo... {round(payload.get('progress', 0) * 100)}%")

    def _load_model(self) -> None:
        print("Carregando modelo...", flush=True)
        progress = LoadProgress(self._publish_load_progress)
        loaded = load_model(device=settings.effective_device(), progress=progress)
        self._processor, self._model, self._device = loaded
        progress.stage_progress("warmup")
        warmup(self._processor, self._model, self._device)
        progress.stage_progress("warmup", 1.0)
        name = config.get_device_name(self._device)
        # Identificação do ASR gravada em cada ditado (model_info); o carregador diz se
        # o adapter pessoal entrou por cima do Whisper.
        self._asr_info = {"asr": config.MODEL_ID, "device": self._device, "adapter": loaded.adapter}
        # Retrato do runtime para a janela (processo separado) exibir o device
        # real sem importar torch nem carregar o modelo.
        ipc.write_runtime(self._device, name)
        ipc.write_status(ipc.AGUARDANDO)
        print(
            f"Modelo pronto ({self._device}: {name}). Segure [{self._hotkey_name}] para falar.",
            flush=True,
        )

    def _mark_interrupted(self) -> None:
        """Ditados que ficaram "colando" quando o app morreu passam a "colagem incerta".

        Nunca cola de novo sozinho: a primeira tentativa pode ter chegado ao app.
        """
        try:
            n = self._collector.store.mark_interrupted()
        except Exception as exc:  # nunca impede a partida
            print(f"[historico] não revisou colagens interrompidas: {exc}", flush=True)
            return
        if n:
            print(f"[historico] {n} ditado(s) com colagem interrompida: incerta", flush=True)

    # --- Thread de transcrição ---

    def _start_worker(self) -> None:
        t = threading.Thread(target=self._worker_loop, daemon=True, name="TranscriptionWorker")
        t.start()

    def _worker_loop(self) -> None:
        while True:
            # A sessão projeta o "ocupado" ao entregar o item e reconcilia no fim (o orb
            # na hora; o título "ok: …" e o estado do app após a carência).
            item = self._session.next_work()
            try:
                self._process_audio(item.audio, item.t_release, capture=item.capture)
            except Exception as exc:
                self._set_title(f"erro: {exc}")
                ipc.write_status(ipc.ERRO, str(exc))
            finally:
                self._session.work_done()

    def _process_audio(
        self, audio, t_release: float | None = None, *, capture: session.Capture | None = None
    ) -> None:
        """Transcreve um ditado, passa pelo pipeline de ditado e entrega o texto final.

        A decisão sobre o texto (precedência comando de voz > snippet > ditado normal, e a
        ordem polimento → dicionário pessoal → comandos inline) é do ``pipeline.run``,
        puro. Aqui ficam a transcrição, o descarte de vazio/silêncio, a leitura FRESCA do
        dicionário pessoal e dos snippets (edição na janela vale ao vivo), a porta de
        polimento com as Configurações do momento, e os efeitos:

        - **Desfazer** (``pipeline.Undo``) → envia o desfazer e RETORNA — é ação, não
          conteúdo (não cola nem salva; se um dia quisermos medir uso, a porta é um
          ``source="command"``).
        - **Texto final** → espaçamento da captura (``capture``: a gravação ou a sessão
          mãos-livres de onde veio o ditado) → entrega (A2): salva o ditado com
          ``delivery`` ``pending`` → cola → atualiza a MESMA entrada para ``sent`` ou
          ``failed``. Falha na colagem não perde o resultado nem derruba o worker; nada é
          colado de novo sem ação do usuário.

        ``t_release`` é o ``perf_counter()`` de quando o usuário soltou a tecla; com ele
        cada estágio é cronometrado e o campo ``latency`` (segundos) vai junto no
        ``metadata.jsonl`` — telemetria P50/P95 do ditado (ver docs/TEMPO_REAL.md, F0).
        ``total`` segue sendo soltar→colar; o salvamento anterior à colagem entra nele e
        também aparece à parte como ``persist``.
        """
        t0 = time.perf_counter()
        lat: dict = {}
        if t_release is not None:
            lat["queue"] = t0 - t_release
        # O lock serializa com os parciais ao vivo; aqui é bloqueante (o final
        # tem prioridade e espera no máximo um tick de parcial terminar).
        with self._model_lock:
            text = transcribe(
                audio,
                self._processor,
                self._model,
                self._device,
                min_duration_s=config.MIN_DURATION_S,
                silence_rms=config.SILENCE_RMS,
            )
        lat["transcribe"] = time.perf_counter() - t0
        if not text:
            self._set_title("(vazio ou silêncio)")
            return
        # No executável o stdout é um arquivo de log (platform.logfile) que o "Apagar tudo" não
        # alcança: o texto ditado fica só no histórico, nunca no log.
        shown = f"{len(text)} caracteres" if getattr(sys, "frozen", False) else text
        print(f"Transcrito: {shown}", flush=True)

        result = pipeline.run(
            text,
            dictionary_entries=self._read_user_list(dictionary.load, "dicionario"),
            snippet_entries=self._read_user_list(snippets.load, "snippets"),
            polish_port=self._polish_port,
        )
        if isinstance(result, pipeline.Undo):
            try:
                send_undo()
                self._set_title("desfazer enviado")
                print("Comando de voz: desfazer.", flush=True)
            except Exception as exc:  # comando nunca derruba o worker
                print(f"[comando] desfazer falhou: {exc}", flush=True)
            return
        lat.update(result.latency)  # polish/polish_provider, só quando um LLM foi chamado
        final, polished = result.text, result.polished
        # Smart spacing do mãos-livres: cada sessão continua o PRÓPRIO texto (um segmento
        # atrasado de uma sessão anterior segue o fim da colagem dela). Só o texto COLADO
        # ganha o prefixo — o par cru/polished salvo fica intacto (flywheel limpo).
        payload = capture.payload(final) if capture is not None else final
        # transcription = saída crua do Whisper; polished = texto do LLM (só quando mudou)
        # — par para o flywheel de destilação. O replace do dicionário é determinístico e
        # reaplicável, então NÃO entra como "polished" (não contamina o sinal do LLM).
        dictation = history.Dictation(
            text,
            final_text=final,
            polished=polished,
            paste_payload=payload,
            # Quem produziu o texto (A3/A4): ASR, dispositivo, adapter e o polimento
            # (modo, provedor, modelo, desfecho) — separa a latência por modo e modelo.
            model_info={
                **(getattr(self, "_asr_info", None) or {}),
                "polish": result.polish_info,
            },
        )
        entry_id = self._save_pending(audio, dictation, lat)
        t_paste = time.perf_counter()
        error = None
        try:
            paste_text(payload)
        except Exception as exc:  # clipboard preso por outro app, sem display...
            error = f"{type(exc).__name__}: {exc}"
            print(f"[colar] falhou: {error}", flush=True)
        else:
            self._show_stage("pasted")
        done = time.perf_counter()
        lat["paste"] = done - t_paste
        lat["total"] = done - (t_release if t_release is not None else t0)
        try:  # duração do áudio (insumo do gate da F2); testes passam objetos sem len
            lat["audio_s"] = len(audio) / config.SAMPLE_RATE
        except TypeError:
            pass
        lat = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in lat.items()}
        self._last_result = final
        if capture is not None and error is None:
            # Só um envio bem-sucedido vira referência de espaçamento: um segmento que
            # não colou não pode grudar o espaço do próximo nele.
            capture.pasted(payload)
        delivery = history.delivery_pasted(sent=error is None, error=error)
        saved = self._finish_entry(entry_id, audio, dictation, lat, delivery)
        self._report_delivery(final, sent=error is None, saved=saved)

    def _save_pending(self, audio, dictation: history.Dictation, lat: dict) -> str | None:
        """Salva o ditado com a entrega pendente ANTES de colar; ``None`` se falhar.

        Prazo curto no lock (a janela o segura por milissegundos): se passar disso, a
        colagem não espera e o salvamento é refeito depois dela (``_finish_entry``).
        """
        t = time.perf_counter()
        try:
            # Latência parcial: a entrada recebe a completa depois da colagem.
            fields = dictation.entry(delivery=history.delivery_pending(), latency=lat)
            return self._collector.save(audio, fields, timeout=PENDING_SAVE_TIMEOUT_S)
        except Exception as exc:  # disco, lock ocupado... o ditado segue para a colagem
            print(
                f"[historico] não salvou antes de colar ({exc}); nova tentativa depois", flush=True
            )
            return None
        finally:
            lat["persist"] = time.perf_counter() - t

    def _finish_entry(
        self, entry_id: str | None, audio, dictation: history.Dictation, lat: dict, delivery: dict
    ) -> bool:
        """Registra o resultado da colagem; devolve se o ditado está no histórico."""
        if entry_id is not None:
            try:
                self._collector.update(entry_id, {"delivery": delivery, "latency": lat})
            except Exception as exc:  # texto já salvo; fica "pending" → "unknown" na partida
                print(f"[historico] não registrou a entrega ({exc})", flush=True)
            return True
        try:  # o salvamento antes da colagem falhou: nova tentativa, com a espera normal
            self._collector.save(audio, dictation.entry(delivery=delivery, latency=lat))
            return True
        except Exception as exc:
            print(f"[historico] ditado NÃO salvo: {exc}", flush=True)
            return False

    def _report_delivery(self, final: str, *, sent: bool, saved: bool) -> None:
        """Avisa o resultado da entrega; "salvo" só aparece com a escrita confirmada."""
        if sent:
            self._set_title(f"ok: {final[:50]}")
            if not saved:
                self._notify("Texto colado, mas não foi possível salvá-lo no Histórico.")
            return
        if saved:
            self._set_title("não colado — texto salvo no Histórico")
            self._notify("Texto salvo. Não foi possível colar.")
            return
        # Nem colou nem salvou: a área de transferência é o último recurso (a bandeja
        # também oferece "Copiar último ditado", que lê da memória).
        copied = copy_text(final)
        self._set_title("não colado nem salvo")
        self._notify(
            "Não foi possível colar nem salvar o texto. "
            + (
                "Ele está na área de transferência."
                if copied
                else "Use “Copiar último ditado” no menu da bandeja."
            )
        )

    @staticmethod
    def _read_user_list(load, label: str) -> list:
        """Lista do usuário lida na hora (dicionário pessoal/snippets); ``[]`` se falhar."""
        try:
            return load()
        except Exception as exc:  # dicionário/snippets nunca travam o ditado
            print(f"[{label}] leitura falhou ({exc}); seguindo sem", flush=True)
            return []

    def _polish_port(self, raw: str, terms: list[str]) -> tuple[str, dict, dict]:
        """Porta de polimento do pipeline: Configurações do momento + "polindo" no app."""

        def started() -> None:
            ipc.write_status(ipc.POLINDO)
            self._show_stage("polishing")

        return polish.polish_dictation(raw, terms, on_llm_start=started)

    def _show_stage(self, stage: str) -> None:
        """Etapa do ditado no indicador (polindo/colado); só enfeite, nunca atrapalha."""
        session_ = getattr(self, "_session", None)  # testes montam o app sem sessão
        if session_ is not None:
            session_.show_stage(stage)

    # --- Atalho global ---

    def _register_hotkey(self) -> None:
        self._hotkey = HotkeyListener(
            self._hotkey_name, self._session.ptt_press, self._session.ptt_release
        )
        try:
            self._hotkey.start()
        except Exception as exc:
            print(f"\nErro ao registrar hotkey: {exc}", flush=True)
            print(f"{_hotkey_help()}\n", flush=True)
            raise SystemExit(1) from exc

    def _start_settings_watch(self) -> None:
        t = threading.Thread(target=self._settings_watch_loop, daemon=True, name="SettingsWatch")
        t.start()

    def _settings_watch_loop(self) -> None:
        """Observa o settings.json e aplica atalho, microfone e indicador A QUENTE.

        A janela de Configurações (processo separado) grava o novo atalho no
        settings.json; sem isto a troca só valeria reiniciando a bandeja. Faz polling
        leve pelo carimbo de mudança (``ipc.change_token``, ~1 s) e re-registra o
        listener quando o atalho muda — exceto durante uma gravação (trocar o listener
        no meio deixaria o ``on_release`` órfão e a gravação travada). O microfone novo
        passa a valer na próxima captura. Arquivo sumido não é mudança: segue o atual.
        """
        settings_file = DataDir().settings_file
        last = ipc.change_token(settings_file)
        polish_seen = self._polish_menu_state(settings.load_settings())
        while True:
            time.sleep(1.0)
            token = ipc.change_token(settings_file)
            if token in (last, ipc.NO_FILE):
                continue
            cfg = settings.load_settings()
            self._mic = cfg.get("microphone")  # vale na próxima gravação
            appearance = particles.Appearance.from_settings(cfg)
            if appearance != self._appearance:  # estilo/cor/ajustes do indicador: na hora
                self._appearance = appearance
                self._indicator.set_appearance(appearance)
            polish.preferences_loaded(cfg)  # embarcado ligado agora: o modelo sobe já
            polish_now = self._polish_menu_state(cfg)
            if polish_now != polish_seen:  # a janela trocou o modo: a marca da bandeja segue
                polish_seen = polish_now
                self._refresh_menu()
            hk = cfg["hotkey"]  # o esquema garante um atalho (padrão: config.HOTKEY)
            if hk != self._hotkey_name and is_valid_hotkey(hk):
                if self._session.recording:
                    continue  # tenta de novo no próximo tick (não consome o carimbo)
                self._apply_hotkey(hk)
            last = token

    @staticmethod
    def _polish_menu_state(cfg: dict) -> tuple:
        """O que o menu "Modo de ditado" mostra: ligado/desligado e provedor."""
        return bool(cfg.get("polish_enabled")), polish.current(cfg).id

    def _apply_hotkey(self, hk: str) -> None:
        """Re-registra o listener com o novo atalho (chamado pelo watcher, a quente).

        Se o registro falhar (ex.: permissão), volta ao atalho anterior para não
        deixar o ditado mudo.
        """
        old = self._hotkey_name
        try:
            if self._hotkey:
                self._hotkey.stop()
            self._hotkey_name = hk
            self._register_hotkey()
        except (Exception, SystemExit) as exc:
            print(f"Falha ao aplicar atalho {hk!r}: {exc}", flush=True)
            self._hotkey_name = old
            try:
                self._hotkey = HotkeyListener(
                    old, self._session.ptt_press, self._session.ptt_release
                )
                self._hotkey.start()
            except Exception:
                pass
            return
        self._notify(f"Atalho atualizado: segure [{hk}] para falar.")
        print(f"Atalho atualizado para [{hk}].", flush=True)

    # --- Orb e mãos-livres (a sessão de ditado decide; aqui só a ligação) ---

    def _save_orb_position(self, x: int, y: int) -> None:
        """Persiste a posição do orb (chamado na thread do Tk, no FIM do arraste)."""
        try:
            settings.save_settings({"orb_x": int(x), "orb_y": int(y)})
        except Exception as exc:
            print(f"[orb] não persistiu a posição: {exc}", flush=True)

    def _on_orb_click(self) -> None:
        """Clique no orb (thread do Tk — nunca bloquear: só spawna o toggle)."""
        self._spawn_handsfree_toggle()

    def _spawn_handsfree_toggle(self) -> None:
        threading.Thread(target=self._toggle_handsfree, daemon=True, name="HandsfreeToggle").start()

    def _toggle_handsfree(self) -> None:
        """Liga/desliga o mãos-livres (thread própria: carrega o VAD e abre o microfone)."""
        try:
            self._session.toggle_handsfree()
        finally:
            self._refresh_menu()  # a marca "Modo mãos-livres" segue o clique no orb

    def _show_tray(self, title: str, recording: bool) -> None:
        """Título estável da bandeja (projeção da sessão) e o ícone vermelho do PTT."""
        if self._icon:
            icon = ICON_RECORDING if recording else ICON_IDLE
            if self._icon.icon is not icon:
                self._icon.icon = icon
        self._set_title(title)

    # --- Bandeja do sistema ---

    def _build_icon(self) -> None:
        # Janela do app (Histórico/Configurações). Faz parte do núcleo de ditado,
        # então fica disponível também no executável empacotado. "default=True"
        # faz o clique no ícone da bandeja abrir o Histórico.
        items = [
            pystray.MenuItem("Histórico", self._open_history, default=True),
            pystray.MenuItem("Configurações", self._open_settings),
            # Alternância rápida (A4), sincronizada com Configurações → Polimento. Vale no
            # próximo ditado; os rótulos dizem em uma linha o que cada modo faz.
            pystray.MenuItem(
                "Modo de ditado",
                pystray.Menu(
                    pystray.MenuItem(
                        "Rápido: transcrição, dicionário e comandos",
                        self._menu_mode_fast,
                        checked=lambda item: not self._polish_enabled(),
                        radio=True,
                    ),
                    pystray.MenuItem(
                        lambda item: f"Com polimento: + limpeza por {self._polish_label()}",
                        self._menu_mode_polish,
                        checked=lambda item: self._polish_enabled(),
                        radio=True,
                    ),
                ),
            ),
            # Resultado do último ditado, da memória: funciona mesmo se o histórico falhou.
            # Sempre habilitado: no Windows o pystray só redesenha o menu em ações dele.
            pystray.MenuItem("Copiar último ditado", self._menu_copy_last),
            # Paridade com o clique no orb (e única via quando não há Tk/display).
            pystray.MenuItem(
                "Modo mãos-livres",
                self._menu_toggle_handsfree,
                checked=lambda item: self._session.handsfree,
            ),
            pystray.Menu.SEPARATOR,
        ]
        # O pipeline de treino só está disponível no modo instalado via pip: o
        # executável empacotado (frozen, console=False) é somente ditado — não
        # embute as deps de treino nem tem console para sessões interativas.
        if not getattr(sys, "frozen", False):
            items += [
                pystray.MenuItem("Sessão de Leitura", self._start_read_aloud),
                pystray.MenuItem("Gerar Frases Adaptativas", self._start_generation),
                pystray.MenuItem("Treinar Modelo", self._start_finetune),
                pystray.Menu.SEPARATOR,
            ]
        items.append(pystray.MenuItem("Sair", self._quit))
        menu = pystray.Menu(*items)
        self._icon = pystray.Icon(
            name="WisprLocal",
            icon=ICON_IDLE,
            title="Wisprflow Local — iniciando...",
            menu=menu,
        )

    def _menu_copy_last(self, icon, item) -> None:
        text = self._last_result
        if text is None:
            self._notify("Nenhum ditado desde que o app abriu.")
            return
        self._notify("Último ditado copiado." if copy_text(text) else "Não foi possível copiar.")

    # --- Modo de ditado (A4) ---

    @staticmethod
    def _polish_enabled() -> bool:
        return bool(settings.load_settings().get("polish_enabled"))

    @staticmethod
    def _polish_label() -> str:
        return polish.current().label

    def _menu_mode_fast(self, icon, item) -> None:
        self._set_polish_mode(False)

    def _menu_mode_polish(self, icon, item) -> None:
        self._set_polish_mode(True)

    def _set_polish_mode(self, enabled: bool) -> None:
        """Grava o modo (a janela lê o mesmo settings.json); vale no próximo ditado."""
        try:
            cfg = settings.save_settings({"polish_enabled": enabled})
        except Exception as exc:  # lock ocupado, disco...
            print(f"[modo] não salvou: {exc}", flush=True)
            self._notify("Não foi possível trocar o modo de ditado.")
            return
        if not enabled:
            self._notify("Modo rápido: sem polimento a partir do próximo ditado.")
            return
        provider = polish.current(cfg)
        if provider.missing_key:
            self._notify(
                f"Polimento ligado, mas falta a chave do {provider.label} "
                "(Configurações → Polimento). Até lá, o texto sai sem polimento."
            )
            return
        self._notify(f"Com polimento ({provider.label}) a partir do próximo ditado.")

    def _refresh_menu(self) -> None:
        """Redesenha o menu da bandeja (no Windows, marcas só mudam assim)."""
        try:
            if self._icon:
                self._icon.update_menu()
        except Exception:
            pass

    def _menu_toggle_handsfree(self, icon, item) -> None:
        self._spawn_handsfree_toggle()

    def _quit(self, icon, item) -> None:
        # "Sair" encerra o app INTEIRO: a janela roda em processo separado e ficaria
        # órfã — pede a ela que feche (consumido no poll de ~1,2 s da janela).
        ipc.write_window_close()
        try:  # sessão mãos-livres ligada: parar o stream/VAD antes de morrer
            self._session.stop_handsfree()
        except Exception:
            pass
        if self._hotkey:
            self._hotkey.stop()
        self._indicator.stop()
        ipc.clear_status()  # a janela passa a mostrar "parado"
        ipc.clear_app_lock()  # libera a instância única
        icon.stop()

    def _set_title(self, msg: str) -> None:
        if self._icon:
            self._icon.title = f"Wisprflow Local — {msg}"

    def _open_history(self, icon, item) -> None:
        launch_window("historico")

    def _open_settings(self, icon, item) -> None:
        launch_window("config")

    def _open_module(self, module: str) -> None:
        open_terminal([sys.executable, "-m", module])

    def _start_read_aloud(self, icon, item) -> None:
        self._open_module("wisprflow.training.read_aloud")

    def _start_finetune(self, icon, item) -> None:
        self._open_module("wisprflow.training.finetune")

    def _start_generation(self, icon, item) -> None:
        threading.Thread(target=self._run_generation, daemon=True).start()

    def _run_generation(self) -> None:
        self._set_title("gerando frases...")
        try:
            from .training.adaptive_generator import generate_sentences
            from .training.error_analyzer import analyze_errors

            result = analyze_errors()
            if result["summary"]:
                sentences = generate_sentences(result["summary"])
                self._set_title(f"{len(sentences)} frases geradas!")
            else:
                self._set_title("dados insuficientes para geração")
        except ValueError as exc:
            self._set_title("configure OPENROUTER_API_KEY no .env")
            print(f"Geração adaptativa: {exc}", flush=True)
        except Exception as exc:
            self._set_title("erro na geração")
            print(f"Erro ao gerar frases: {exc}", flush=True)
        finally:
            time.sleep(4)
            self._set_title("aguardando")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    setup_logging()

    # Modo janela: a bandeja abre a UI num processo separado para evitar o
    # conflito de thread principal entre pywebview e pystray. No build
    # empacotado isso vira um re-exec do próprio binário com "--janela"
    # (ver wisprflow.ui.launch_window); aqui interceptamos e abrimos a janela.
    if "--janela" in sys.argv:
        from .ui.window import SCREENS, open_window

        tela = None
        if "--tela" in sys.argv:
            idx = sys.argv.index("--tela")
            if idx + 1 < len(sys.argv) and sys.argv[idx + 1] in SCREENS:
                tela = sys.argv[idx + 1]
        open_window(tela)
        return

    # Instância única: reclicar o atalho não deve subir um 2º app carregando
    # outro modelo de 1,5 GB. Mas sair calado também não serve: sob pythonw não
    # há console e o print é invisível — o clique parecia "não fazer nada"
    # (bandeja escondida no overflow). Abrimos a janela da instância que já
    # roda (launch_window traz a existente à frente se já estiver aberta).
    if ipc.app_is_running():
        print("Wisprflow já está em execução. Abrindo a janela.", flush=True)
        launch_window()
        return
    ipc.write_app_lock()
    # Libera o lock em qualquer saída do interpretador, não só pelo "Sair" da
    # bandeja (espelha o atexit do lock da janela em ui/window.py). Sem isto, uma
    # saída fora do menu deixa o lock com PID morto e, se o SO reusar esse PID,
    # bloquearia o próximo start. (Kill abrupto não dispara atexit; aí o
    # pid_alive em app_is_running cuida do lock órfão.)
    atexit.register(ipc.clear_app_lock)

    WisprApp().run()


if __name__ == "__main__":
    main()
