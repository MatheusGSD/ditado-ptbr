"""Wisprflow Local — ditado por voz multiplataforma (PT-BR).

Segure a tecla de atalho (padrão: Right Ctrl) para gravar, solte para transcrever
e colar o texto onde o cursor estiver. Roda em Windows, macOS e Linux.

Permissões:
  - Windows: execute como Administrador para o hook global funcionar de forma
    confiável.
  - macOS: conceda Acessibilidade/Input Monitoring ao terminal/app em
    Ajustes do Sistema → Privacidade e Segurança.
  - Linux: requer X11 (Wayland tem suporte limitado a hook global).

Modelo de threads:
  - Main: loop de mensagens da bandeja (pystray) — bloqueia.
  - Listener do pynput: dispara início/fim da gravação.
  - Stream do sounddevice: roda durante a gravação (PTT) ou a sessão mãos-livres.
  - TranscriptionWorker (daemon): consome a fila → transcreve → salva → cola → registra
    a entrega (o ditado fica no Histórico mesmo se a colagem falhar).
  - PartialsLoop (daemon, por gravação PTT): prévia ao vivo — transcreve a cauda do
    buffer a cada ~1,5 s e mostra no orb/overlay (display-only; ver wisprflow.partials).
  - VadLoop (daemon, por sessão mãos-livres): chunks de 512 → Silero VAD →
    segmentos de fala → mesma fila do worker (ver wisprflow.vad).
  - OrbWidget Tk (ou RecordingIndicator, se orb_enabled=False): indicador flutuante;
    clique no orb alterna o mãos-livres.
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
    __version__,
    commands,
    config,
    dictionary,
    partials,
    settings,
    snippets,
    storage,
    vad,
)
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
from .platform.widget import resolve_state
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


class Recorder:
    """Gerencia o ciclo de vida do InputStream e acumula frames de áudio.

    Os kwargs de ``start`` são opt-in do modo mãos-livres — os defaults preservam o
    comportamento do push-to-talk byte a byte: ``accumulate=True`` acumula frames p/
    transcrever no fim; ``chunk_queue`` recebe cada bloco (p/ o VAD; com
    ``blocksize=512`` o PortAudio entrega blocos exatos, exigência do Silero);
    ``accumulate=False`` é OBRIGATÓRIO em sessão longa (1 h ≈ 230 MB se acumulasse);
    ``on_level`` recebe o RMS de cada bloco (pulso do orb — o callback roda na thread
    de áudio do PortAudio, então o handler deve só setar atributo).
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
                cb(float(np.sqrt(np.mean(indata**2))))
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Aplicação
# ---------------------------------------------------------------------------


class WisprApp:
    def __init__(self):
        self._recorder = Recorder()
        self._work_queue: queue.Queue = queue.Queue()
        self._recording = False
        self._processor = None
        self._model = None
        self._device = None
        self._icon = None
        self._hotkey: HotkeyListener | None = None
        self._collector = DataCollector()
        # Serializa o uso do modelo entre a transcrição final (worker) e os
        # parciais ao vivo (PartialsLoop). O worker adquire BLOQUEANTE; os
        # parciais tentam sem bloquear e pulam o tick se ocupado.
        self._model_lock = threading.Lock()
        self._partials_stop: threading.Event | None = None
        # Sessão mãos-livres (clique no orb): VAD segmenta a fala contínua.
        self._handsfree = False
        self._speech_active = False
        self._vad_stop: threading.Event | None = None
        self._vad = vad.SileroVad()  # lazy: só carrega na 1ª sessão
        self._handsfree_lock = threading.Lock()  # duplo-clique não alterna 2x
        # Fim da última colagem da sessão mãos-livres (smart spacing entre
        # segmentos). Só o worker lê/escreve; resetado a cada sessão nova.
        self._handsfree_tail: str | None = None
        # Resultado do último ditado, em memória: "Copiar último ditado" na bandeja
        # (acesso ao texto mesmo quando nem a colagem nem o histórico funcionaram).
        self._last_result: str | None = None
        # Preferências do usuário (atalho/dispositivo) — fonte de verdade
        # compartilhada com a janela de Configurações.
        self._settings = settings.load_settings()
        self._hotkey_name = self._settings.get("hotkey") or config.HOTKEY
        self._mic = self._settings.get("microphone")  # índice do sounddevice ou None (auto)
        # Indicador flutuante: orb clicável (default) ou o overlay antigo "● ouvindo"
        # (orb_enabled=False). Ambos falam o mesmo duck-type (set_state/set_text/...).
        if self._settings.get("orb_enabled", True):
            ox, oy = self._settings.get("orb_x"), self._settings.get("orb_y")
            self._indicator = OrbWidget(
                on_click=self._on_orb_click,
                on_move=self._save_orb_position,
                position=(ox, oy) if ox is not None and oy is not None else None,
            )
        else:
            self._indicator = IndicatorAdapter(RecordingIndicator())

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
        # "não abriu nada". No autostart o app deve subir quieto: a tarefa de
        # logon passa --sem-janela (ver autostart._launch_argv).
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
            self._preload_polish(settings.load_settings())
            self._start_worker()
            self._register_hotkey()
            self._start_settings_watch()
            self._indicator.start()
            self._set_title("aguardando")
            self._notify(f"Pronto. Segure [{self._hotkey_name}] para falar.")
        except (Exception, SystemExit) as exc:  # feedback visível em vez de morrer em silêncio
            # _register_hotkey levanta SystemExit quando o hook do teclado falha
            # (falta de permissão). Como _on_ready roda na thread de setup do
            # pystray, um SystemExit não encerraria o processo — só mataria essa
            # thread em silêncio, deixando a bandeja "pronta" e o atalho morto.
            # Tratamos como erro de inicialização (aviso + status p/ a janela).
            detail = (
                "Falha ao registrar o atalho — confira a permissão (Windows: rodar "
                "como Administrador)."
                if isinstance(exc, SystemExit)
                else str(exc)
            )
            self._set_title("erro ao iniciar")
            self._notify(f"Erro ao iniciar: {detail}")
            settings.write_status("erro", detail)  # senão a janela fica no banner "carregando…"
            self._indicator.set_state("error")
            print(f"Erro ao iniciar: {exc}", flush=True)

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
        settings.write_status("carregando", extra=payload)
        verb = "baixando" if payload.get("phase") == "download" else "carregando"
        self._set_title(f"{verb} modelo... {round(payload.get('progress', 0) * 100)}%")

    def _load_model(self) -> None:
        print("Carregando modelo...", flush=True)
        progress = LoadProgress(self._publish_load_progress)
        self._processor, self._model, self._device = load_model(
            device=settings.effective_device(), progress=progress
        )
        progress.stage_progress("warmup")
        warmup(self._processor, self._model, self._device)
        progress.stage_progress("warmup", 1.0)
        name = config.get_device_name(self._device)
        # Identificação do ASR gravada em cada ditado (model_info): o adapter pessoal
        # carregado vira um PeftModel por cima do Whisper.
        self._asr_info = {
            "asr": config.MODEL_ID,
            "device": self._device,
            "adapter": type(self._model).__name__.startswith("Peft"),
        }
        # Retrato do runtime para a janela (processo separado) exibir o device
        # real sem importar torch nem carregar o modelo.
        settings.write_runtime(
            {"device": self._device, "device_name": name, "version": __version__}
        )
        settings.write_status("aguardando")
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
            audio, t_release, handsfree = self._work_queue.get()
            # Cada item republica seu próprio estado (não herda o "polindo" do anterior
            # durante backlog) → a sidebar reflete o item em processamento.
            settings.write_status("transcrevendo")
            self._indicator.set_state(
                resolve_state(
                    recording=self._recording,
                    handsfree=self._handsfree,
                    speech_active=self._speech_active,
                    busy=True,
                )
            )
            try:
                self._process_audio(audio, t_release, handsfree=handsfree)
            except Exception as exc:
                self._set_title(f"erro: {exc}")
                settings.write_status("erro", str(exc))
            finally:
                # O orb volta ao estado real IMEDIATAMENTE — ficar âmbar por 3 s com
                # o texto já colado lia como "delay estranho".
                self._indicator.set_state(
                    resolve_state(
                        recording=self._recording,
                        handsfree=self._handsfree,
                        speech_active=self._speech_active,
                        busy=not self._work_queue.empty(),
                    )
                )
                # O título "ok: …" fica legível por 3 s via Timer — o worker NUNCA
                # dorme (um sleep aqui fazia o PRÓXIMO ditado esperar até 3 s na
                # fila; a telemetria F0 flagrou queue de 2,8 s em ditados seguidos).
                if self._work_queue.empty():
                    threading.Timer(3.0, self._idle_reset_after_grace).start()
            self._work_queue.task_done()

    def _process_audio(
        self, audio, t_release: float | None = None, *, handsfree: bool = False
    ) -> None:
        """Transcreve um item e executa o pipeline do ditado (levanta em falha real).

        Ordem com short-circuits (precedência: comando > snippet > ditado normal):

        1. **Comando de ditado-inteiro** no texto CRU ("apaga isso"/"desfazer") →
           envia o desfazer e RETORNA — é ação, não conteúdo (não cola nem salva;
           se um dia quisermos medir uso, a porta é um ``source="command"``).
        2. **Snippet** (o ditado inteiro é um gatilho) → cola o texto-modelo
           VERBATIM, pulando polish (latência/risco à toa) e dicionário (o modelo é
           autoral, nunca passou pelo Whisper). Salva o par cru normalmente.
        3. Fluxo normal: polish opcional → substituição do dicionário → comandos
           inline ("novo parágrafo"/"nova linha" → quebras; último passo antes de
           colar) → cola. Dicionário e snippets são lidos FRESCOS a cada item
           (edição na janela vale ao vivo).

        Entrega (A2), para 2 e 3: salva o ditado com ``delivery`` ``pending`` → cola →
        atualiza a MESMA entrada para ``sent`` ou ``failed``. Falha na colagem não perde
        o resultado nem derruba o worker; nada é colado de novo sem ação do usuário.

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
        print(f"Transcrito: {text}", flush=True)

        # 1) Comando de ditado-inteiro (checado no CRU; nunca chega ao polish).
        if commands.match_full_command(text) == "undo":
            try:
                send_undo()
                self._set_title("desfazer enviado")
                print("Comando de voz: desfazer.", flush=True)
            except Exception as exc:  # comando nunca derruba o worker
                print(f"[comando] desfazer falhou: {exc}", flush=True)
            return

        # 2) Comando de texto ("Parágrafo." sozinho → \n\n) ou snippet (ditado
        #    inteiro == gatilho) → cola o texto pronto verbatim.
        snippet_text = commands.match_full_text(text)
        if snippet_text is None:
            try:
                snippet_text = snippets.match(text, snippets.load())  # fresco, como o dicionário
            except Exception as exc:  # snippets nunca travam o ditado
                print(f"[snippets] match falhou ({exc}); seguindo como ditado normal", flush=True)
        polish_info: dict = {"mode": "direto"}  # snippet/comando de texto: colado verbatim
        if snippet_text is not None:
            final, polished = snippet_text, None  # autoral: sem polish, sem dicionário
        else:
            # 3) Fluxo normal: polish → dicionário → comandos inline → colar.
            entries = dictionary.load()  # fresco: edição na janela vale ao vivo
            polish_info = {}
            final, polished = self._maybe_polish(
                text, terms=dictionary.vocabulary_terms(entries), lat=lat, info=polish_info
            )
            try:
                final = dictionary.apply_replacements(final, entries)  # autoridade offline
            except Exception as exc:  # como o polish: o dicionário nunca trava o ditado
                print(f"[dicionario] substituição falhou ({exc}); colando sem aplicar", flush=True)
            try:
                final = commands.apply_inline(final)  # "novo parágrafo"/"nova linha" → \n
            except Exception as exc:
                print(f"[comando] inline falhou ({exc}); colando sem aplicar", flush=True)
        payload = final
        if handsfree:
            # Smart spacing: sem isto, segmentos consecutivos da sessão grudam na
            # colagem ("esperava.O deploy"). Só o texto COLADO ganha o prefixo — o
            # par cru/polished salvo fica intacto (flywheel limpo).
            payload = vad.paste_separator(self._handsfree_tail, final) + final
        # transcription = saída crua do Whisper; polished = texto do LLM (só quando mudou)
        # — par para o flywheel de destilação. O replace do dicionário é determinístico e
        # reaplicável, então NÃO entra como "polished" (não contamina o sinal do LLM).
        record = {
            "text": text,
            "polished": polished,
            "final": final,
            "payload": payload,
            # Quem produziu o texto (A3/A4): ASR, dispositivo, adapter e o polimento
            # (modo, provedor, modelo, desfecho) — separa a latência por modo e modelo.
            "model_info": {**(getattr(self, "_asr_info", None) or {}), "polish": polish_info},
        }
        entry_id = self._save_pending(audio, record, lat)
        t_paste = time.perf_counter()
        error = None
        try:
            paste_text(payload)
        except Exception as exc:  # clipboard preso por outro app, sem display...
            error = f"{type(exc).__name__}: {exc}"
            print(f"[colar] falhou: {error}", flush=True)
        done = time.perf_counter()
        lat["paste"] = done - t_paste
        lat["total"] = done - (t_release if t_release is not None else t0)
        try:  # duração do áudio (insumo do gate da F2); testes passam objetos sem len
            lat["audio_s"] = len(audio) / config.SAMPLE_RATE
        except TypeError:
            pass
        lat = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in lat.items()}
        self._last_result = final
        if handsfree and error is None:
            # Só um envio bem-sucedido vira referência de espaçamento: um segmento que
            # não colou não pode grudar o espaço do próximo nele.
            self._handsfree_tail = payload
        state = storage.DELIVERY_FAILED if error else storage.DELIVERY_SENT
        delivery = storage.delivery_record(state, attempts=1, error=error)
        saved = self._finish_entry(entry_id, audio, record, lat, delivery)
        self._report_delivery(final, sent=error is None, saved=saved)

    def _save_pending(self, audio, record: dict, lat: dict) -> str | None:
        """Salva o ditado com entrega ``pending`` ANTES de colar; ``None`` se falhar.

        Prazo curto no lock (a janela o segura por milissegundos): se passar disso, a
        colagem não espera e o salvamento é refeito depois dela (``_finish_entry``).
        """
        t = time.perf_counter()
        try:
            return self._collector.save(
                audio,
                record["text"],
                source="free",
                polished=record["polished"],
                latency=dict(lat),  # parcial; a entrada recebe a completa depois da colagem
                final_text=record["final"],
                paste_payload=record["payload"],
                model_info=record["model_info"],
                delivery=storage.delivery_record(storage.DELIVERY_PENDING, attempts=1),
                timeout=PENDING_SAVE_TIMEOUT_S,
            )
        except Exception as exc:  # disco, lock ocupado... o ditado segue para a colagem
            print(
                f"[historico] não salvou antes de colar ({exc}); nova tentativa depois", flush=True
            )
            return None
        finally:
            lat["persist"] = time.perf_counter() - t

    def _finish_entry(
        self, entry_id: str | None, audio, record: dict, lat: dict, delivery: dict
    ) -> bool:
        """Registra o resultado da colagem; devolve se o ditado está no histórico."""
        if entry_id is not None:
            try:
                self._collector.update(entry_id, {"delivery": delivery, "latency": lat})
            except Exception as exc:  # texto já salvo; fica "pending" → "unknown" na partida
                print(f"[historico] não registrou a entrega ({exc})", flush=True)
            return True
        try:  # o salvamento antes da colagem falhou: nova tentativa, com a espera normal
            self._collector.save(
                audio,
                record["text"],
                source="free",
                polished=record["polished"],
                latency=lat,
                final_text=record["final"],
                paste_payload=record["payload"],
                model_info=record["model_info"],
                delivery=delivery,
            )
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

    def _maybe_polish(
        self,
        text: str,
        terms: list[str] | None = None,
        lat: dict | None = None,
        info: dict | None = None,
    ) -> tuple[str, str | None]:
        """Aplica o polimento por LLM se ligado nas Configurações.

        Retorna ``(texto_a_colar, polido_para_salvar)``. ``polido`` é ``None`` quando
        o polimento está off, sem provedor utilizável, ou não alterou o texto (não
        duplica dado). Lê settings a cada chamada → o toggle/provedor da janela ou da
        bandeja vale no próximo ditado, sem reiniciar o app (uma chamada em andamento
        segue com o que leu). ``terms`` é o vocabulário do dicionário (nomes/jargão),
        repassado ao provedor. O provedor "local" (Ollama/llama-server) dispensa chave;
        "openrouter" exige. Qualquer falha cai no texto cru dentro do provedor.

        ``lat`` (quando passado) é MUTADO com ``polish``/``polish_provider`` SÓ quando
        um LLM foi de fato chamado. ``info`` (idem) recebe o modo, e com polimento o
        provedor, o modelo e o desfecho: ``changed``/``unchanged`` ou ``fallback`` com o
        motivo — texto inalterado de verdade não se confunde com falha ou prazo estourado.
        """
        cfg = settings.load_settings()
        if not cfg.get("polish_enabled"):
            if info is not None:
                info["mode"] = "rapido"
            return text, None
        provider = cfg.get("polish_provider") or "openrouter"

        if provider == "embedded":  # modelo HF in-process (como o Whisper)
            from . import polish_local  # lazy: torch/transformers (já são core)

            settings.write_status("polindo")
            model = cfg.get("embedded_model") or polish_local.DEFAULT_EMBEDDED_MODEL
            t = time.perf_counter()
            # Sem esperar o carregamento: enquanto o modelo sobe em segundo plano, o
            # ditado segue com o cru (motivo "carregando modelo").
            out, reason = polish_local.polish_with_reason(
                text, model=model, terms=terms, wait_load=False
            )
            return self._polish_outcome(text, out, reason, provider, model, t, lat, info)

        from . import polish as _polish  # lazy: core, só stdlib

        if provider == "local":  # servidor OpenAI-compat. na máquina (Ollama/llama-server)
            endpoint = cfg.get("local_endpoint") or _polish.DEFAULT_LOCAL_ENDPOINT
            model = cfg.get("local_model") or _polish.DEFAULT_LOCAL_MODEL
            api_key, timeout = None, _polish.DEFAULT_LOCAL_TIMEOUT
        else:  # openrouter (nuvem)
            endpoint = _polish.OPENROUTER_ENDPOINT
            model = cfg.get("openrouter_model") or _polish.DEFAULT_MODEL
            api_key = _polish.resolve_api_key(cfg)
            if not api_key:  # nuvem sem chave → não chama o LLM
                if info is not None:
                    info.update(
                        mode="polimento",
                        provider=provider,
                        model=model,
                        outcome="fallback",
                        reason="sem chave",
                    )
                return text, None
            timeout = _polish.DEFAULT_TIMEOUT
        settings.write_status("polindo")
        t = time.perf_counter()
        out, reason = _polish.polish_with_reason(
            text, model=model, api_key=api_key, endpoint=endpoint, timeout=timeout, terms=terms
        )
        return self._polish_outcome(text, out, reason, provider, model, t, lat, info)

    @staticmethod
    def _polish_outcome(text, out, reason, provider, model, t, lat, info):
        """Fecha a telemetria de uma chamada ao LLM e devolve ``(texto, polido)``."""
        if lat is not None:
            lat["polish"] = time.perf_counter() - t
            lat["polish_provider"] = provider
        if info is not None:
            outcome = "fallback" if reason else ("changed" if out != text else "unchanged")
            info.update(mode="polimento", provider=provider, model=model, outcome=outcome)
            if reason:
                info["reason"] = reason
        return out, (out if out != text else None)

    # --- Atalho global ---

    def _register_hotkey(self) -> None:
        self._hotkey = HotkeyListener(
            self._hotkey_name, self._start_recording, self._stop_recording
        )
        try:
            self._hotkey.start()
        except Exception as exc:
            print(f"\nErro ao registrar hotkey: {exc}", flush=True)
            print(
                "Windows: rode como Administrador. macOS: conceda permissão de "
                "Acessibilidade/Input Monitoring. Linux: requer X11.\n",
                flush=True,
            )
            raise SystemExit(1) from exc

    def _start_settings_watch(self) -> None:
        t = threading.Thread(target=self._settings_watch_loop, daemon=True, name="SettingsWatch")
        t.start()

    def _settings_watch_loop(self) -> None:
        """Observa o settings.json e aplica troca de atalho/microfone A QUENTE.

        A janela de Configurações (processo separado) grava o novo atalho no
        settings.json; sem isto a troca só valeria reiniciando a bandeja. Faz polling
        leve por mtime (~1 s) e re-registra o listener quando o atalho muda — exceto
        durante uma gravação (trocar o listener no meio deixaria o ``on_release``
        órfão e a gravação travada). O microfone novo passa a valer na próxima captura.
        """
        try:
            last = settings.SETTINGS_FILE.stat().st_mtime_ns
        except OSError:
            last = None
        polish_seen = self._polish_menu_state(settings.load_settings())
        while True:
            time.sleep(1.0)
            try:
                mtime = settings.SETTINGS_FILE.stat().st_mtime_ns
            except OSError:
                continue
            if mtime == last:
                continue
            cfg = settings.load_settings()
            self._mic = cfg.get("microphone")  # vale na próxima gravação
            self._preload_polish(cfg)  # polimento embarcado ligado agora: modelo sobe já
            polish_now = self._polish_menu_state(cfg)
            if polish_now != polish_seen:  # a janela trocou o modo: a marca da bandeja segue
                polish_seen = polish_now
                self._refresh_menu()
            hk = cfg.get("hotkey") or config.HOTKEY
            if hk != self._hotkey_name and is_valid_hotkey(hk):
                if self._recording:
                    continue  # tenta de novo no próximo tick (não consome o mtime)
                self._apply_hotkey(hk)
            last = mtime

    @staticmethod
    def _preload_polish(cfg: dict) -> None:
        """Com o polimento embarcado ligado, carrega o modelo fora do caminho do ditado."""
        if not cfg.get("polish_enabled") or cfg.get("polish_provider") != "embedded":
            return
        try:
            from . import polish_local  # lazy: só stdlib até carregar de fato

            model = cfg.get("embedded_model") or polish_local.DEFAULT_EMBEDDED_MODEL
            if polish_local.preload(model):
                print(f"[polish-embedded] carregando {model} em segundo plano", flush=True)
        except Exception as exc:  # nunca atrapalha a partida nem o observador
            print(f"[polish-embedded] pré-carga falhou: {exc}", flush=True)

    @staticmethod
    def _polish_menu_state(cfg: dict) -> tuple:
        """O que o menu "Modo de ditado" mostra: ligado/desligado e provedor."""
        return bool(cfg.get("polish_enabled")), cfg.get("polish_provider") or "openrouter"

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
                self._hotkey = HotkeyListener(old, self._start_recording, self._stop_recording)
                self._hotkey.start()
            except Exception:
                pass
            return
        self._notify(f"Atalho atualizado: segure [{hk}] para falar.")
        print(f"Atalho atualizado para [{hk}].", flush=True)

    def _start_recording(self) -> None:
        if self._recording or self._handsfree:  # sessão mãos-livres: PTT é no-op
            return
        self._recording = True
        self._recorder.start(device=self._mic, on_level=self._push_level)
        self._indicator.set_state("listening")
        # Prévia ao vivo (parciais display-only). Setting lido FRESCO a cada
        # gravação → o toggle da janela vale na próxima gravação, sem reiniciar.
        if settings.load_settings().get("live_preview", True) and self._model is not None:
            stop = threading.Event()
            self._partials_stop = stop
            threading.Thread(
                target=self._partials_loop,
                args=(stop, self._recorder.snapshot),
                daemon=True,
                name="PartialsLoop",
            ).start()
        settings.write_status("gravando")
        if self._icon:
            self._icon.icon = ICON_RECORDING
            self._set_title("gravando...")

    def _stop_recording(self) -> None:
        if not self._recording:
            return
        # PRIMEIRO o timestamp: é o momento que o usuário percebe como "soltei a
        # tecla" — o custo de parar o stream/esconder o overlay conta como fila.
        t_release = time.perf_counter()
        self._recording = False
        # Sinaliza o PartialsLoop ANTES de parar o stream (o Event é por-gravação:
        # uma thread velha só enxerga o próprio evento; start/stop rápido é seguro).
        stop, self._partials_stop = self._partials_stop, None
        if stop:
            stop.set()
        audio = self._recorder.stop()
        self._indicator.set_text("")  # limpa o balão da prévia
        if self._icon:
            self._icon.icon = ICON_IDLE
            self._set_title("transcrevendo...")
        if audio is not None:
            settings.write_status("transcrevendo")
            self._indicator.set_state("processing")
            self._work_queue.put((audio, t_release, False))
        else:
            self._indicator.set_state("idle")
            self._set_title("aguardando")
            settings.write_status("aguardando")

    def _push_level(self, rms: float) -> None:
        """RMS do bloco de áudio → pulso do orb (chamado na thread do PortAudio)."""
        self._indicator.set_level(vad.level_from_rms(rms))

    def _save_orb_position(self, x: int, y: int) -> None:
        """Persiste a posição do orb (chamado na thread do Tk, no FIM do arraste)."""
        try:
            settings.save_settings({"orb_x": int(x), "orb_y": int(y)})
        except Exception as exc:
            print(f"[orb] não persistiu a posição: {exc}", flush=True)

    def _idle_reset_after_grace(self) -> None:
        """Timer do título "ok: …": reconcilia se o app seguir ocioso (idempotente)."""
        if self._work_queue.empty():
            self._refresh_idle_state()

    def _refresh_idle_state(self) -> None:
        """Reconcilia título/status/orb quando um trabalho termina."""
        busy = not self._work_queue.empty()
        self._indicator.set_state(
            resolve_state(
                recording=self._recording,
                handsfree=self._handsfree,
                speech_active=self._speech_active,
                busy=busy,
            )
        )
        if busy or self._recording or self._speech_active:
            return
        if self._handsfree:
            settings.write_status("maos-livres")
            self._set_title("mãos-livres — clique no widget para parar")
        else:
            settings.write_status("aguardando")
            self._set_title("aguardando")

    # --- Modo mãos-livres (clique no orb / menu da bandeja) ---

    def _on_orb_click(self) -> None:
        """Clique no orb (thread do Tk — nunca bloquear: só spawna o toggle)."""
        if self._recording:
            return  # exclusão mútua com o push-to-talk
        threading.Thread(target=self._toggle_handsfree, daemon=True, name="HandsfreeToggle").start()

    def _toggle_handsfree(self) -> None:
        """Liga/desliga a sessão mãos-livres (roda em thread própria; 1 por vez)."""
        if not self._handsfree_lock.acquire(blocking=False):
            return  # duplo-clique: o 2º é ignorado enquanto o 1º não termina
        try:
            if self._handsfree:
                self._stop_handsfree()
            else:
                self._start_handsfree()
        finally:
            self._handsfree_lock.release()
            self._refresh_menu()  # a marca "Modo mãos-livres" segue o clique no orb

    def _start_handsfree(self) -> None:
        if self._recording or self._model is None:
            return
        try:
            self._vad.load()  # lazy; 1ª vez carrega o modelo (~2 MB, CPU)
        except Exception as exc:
            print(f"[maos-livres] Silero VAD indisponível: {exc}", flush=True)
            self._notify(f"Modo mãos-livres indisponível: {exc}")
            self._indicator.set_state("error")
            time.sleep(2)
            self._refresh_idle_state()
            return
        cfg = settings.load_settings()  # fresco: thresholds editáveis sem reiniciar
        assembler = vad.SegmentAssembler(
            threshold=float(cfg.get("vad_threshold") or vad.DEFAULT_THRESHOLD),
            min_silence_ms=int(cfg.get("vad_min_silence_ms") or vad.DEFAULT_MIN_SILENCE_MS),
            min_speech_ms=int(cfg.get("vad_min_speech_ms") or vad.DEFAULT_MIN_SPEECH_MS),
        )
        self._vad.reset()
        chunk_queue: queue.Queue = queue.Queue()
        stop = threading.Event()
        try:
            self._recorder.start(
                device=self._mic,
                blocksize=vad.CHUNK,  # Silero exige chunks exatos de 512 @16 kHz
                chunk_queue=chunk_queue,
                accumulate=False,  # sessão longa não pode acumular frames
                on_level=self._push_level,
            )
        except Exception as exc:
            self._notify(f"Não foi possível abrir o microfone: {exc}")
            self._indicator.set_state("error")
            time.sleep(2)
            self._refresh_idle_state()
            return
        self._vad_stop = stop
        self._handsfree = True
        # Sessão nova começa sem continuidade de colagem (o 1º segmento não ganha
        # espaço; segmentos atrasados da sessão ANTERIOR ainda usam o tail antigo,
        # o que é o encadeamento correto para eles).
        self._handsfree_tail = None
        threading.Thread(
            target=self._vad_loop, args=(chunk_queue, stop, assembler), daemon=True, name="VadLoop"
        ).start()
        # Prévia ao vivo também no mãos-livres (follow-up da F3): mesmo loop do PTT,
        # trocando só a fonte de frames — a fala em andamento do assembler. Mesmo
        # Event da sessão: parar o mãos-livres encerra os dois loops.
        if cfg.get("live_preview", True):
            threading.Thread(
                target=self._partials_loop,
                args=(stop, assembler.snapshot),
                daemon=True,
                name="PartialsLoop",
            ).start()
        settings.write_status("maos-livres")
        self._indicator.set_state("ready")
        self._set_title("mãos-livres — clique no widget para parar")
        self._notify("Mãos-livres ligado: fale e pause — o texto cola sozinho. Clique para parar.")

    def _stop_handsfree(self) -> None:
        self._handsfree = False  # primeiro: solta as guardas (PTT volta a valer)
        stop, self._vad_stop = self._vad_stop, None
        if stop:
            stop.set()
        try:
            self._recorder.stop()  # accumulate=False → retorno é None mesmo
        except Exception:
            pass
        # O VadLoop drena a fila, faz flush do segmento em andamento e reconcilia
        # o estado final (ver _vad_loop).

    def _vad_loop(self, chunk_queue: queue.Queue, stop: threading.Event, assembler) -> None:
        """Sessão mãos-livres: chunks → prob (Silero, CPU) → assembler → fila do worker.

        Segmento fechado entra no MESMO pipeline do push-to-talk
        (``_work_queue`` → transcrever → polish → dicionário → colar), com
        ``t_release`` = fim da fala → a telemetria F0 mede o mãos-livres de graça.
        """
        chunker = vad.Chunker()
        failures = 0
        while not stop.is_set():
            try:
                block = chunk_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            for chunk in chunker.push(block):
                try:
                    prob = self._vad.prob(chunk)
                except Exception as exc:
                    failures += 1
                    if failures >= 3:  # VAD quebrado → aborta a sessão com aviso
                        print(f"[maos-livres] VAD falhou {failures}x: {exc}", flush=True)
                        self._abort_handsfree(str(exc))
                        return
                    continue
                failures = 0
                self._handle_vad_event(*assembler.feed(chunk, prob))
        # Sessão encerrada: drena o que restou e faz flush da fala em andamento
        # (o usuário clicou para parar NO MEIO de uma frase — ela ainda vale).
        while True:
            try:
                block = chunk_queue.get_nowait()
            except queue.Empty:
                break
            for chunk in chunker.push(block):
                try:
                    prob = self._vad.prob(chunk)
                except Exception:
                    continue
                self._handle_vad_event(*assembler.feed(chunk, prob))
        tail_audio = assembler.flush()
        self._speech_active = False
        self._indicator.set_text("")  # sessão acabou: some com a prévia pendente
        if tail_audio is not None:
            self._enqueue_segment(tail_audio)
        self._refresh_idle_state()

    def _handle_vad_event(self, event: str, audio) -> None:
        if event == "start":
            self._speech_active = True
            self._indicator.set_state("listening")
            settings.write_status("gravando")
        elif event == "segment":
            self._speech_active = False
            self._indicator.set_text("")  # a prévia sai de cena; a colagem final assume
            self._enqueue_segment(audio)

    def _enqueue_segment(self, audio) -> None:
        settings.write_status("transcrevendo")
        self._indicator.set_state("processing")
        self._work_queue.put((audio, time.perf_counter(), True))

    def _abort_handsfree(self, detail: str) -> None:
        """Encerra a sessão por erro do VAD (chamado de dentro do VadLoop)."""
        self._handsfree = False
        self._vad_stop = None
        self._speech_active = False
        try:
            self._recorder.stop()
        except Exception:
            pass
        settings.write_status("erro", f"mãos-livres: {detail}")
        self._indicator.set_state("error")
        self._notify(f"Modo mãos-livres desligado por erro: {detail}")
        time.sleep(3)
        self._refresh_idle_state()

    def _partials_loop(self, stop: threading.Event, snapshot) -> None:
        """Prévia ao vivo: transcreve a cauda do buffer a cada tick e mostra no overlay.

        ``snapshot`` é o callable que fornece os frames acumulados — a ÚNICA diferença
        entre os dois modos: ``Recorder.snapshot`` no push-to-talk (buffer da gravação
        inteira) e ``SegmentAssembler.snapshot`` no mãos-livres (só a fala em andamento;
        entre falas vem vazio → o tick vira no-op e o balão fica como está até o
        segmento fechar, quando ``_handle_vad_event`` o limpa).

        Display-only — nunca toca em ``_work_queue`` nem no texto final. Se o modelo
        está ocupado (transcrição final do ditado anterior, ou o tick anterior), pula
        o tick (``acquire`` não-bloqueante) em vez de enfileirar. Janela ≤ 28 s para
        nunca cair no caminho long-form. Sai sozinho ≤ 1 tick após o ``stop``.
        """
        while not stop.wait(1.5):
            window = partials.build_window(snapshot())
            if window is None:
                continue  # curto/silêncio → não alimenta alucinação do Whisper
            if not self._model_lock.acquire(blocking=False):
                continue  # modelo ocupado → pula o tick (degradação graciosa)
            try:
                try:
                    text = transcribe(window, self._processor, self._model, self._device)
                except Exception:
                    continue  # parcial nunca derruba a gravação
            finally:
                self._model_lock.release()
            if stop.is_set():
                break  # gravação/sessão acabou durante a inferência → não escreve texto velho
            if not snapshot():
                continue  # mãos-livres: o segmento fechou durante a inferência e o
                # balão já foi limpo — texto velho não volta a aparecer
            if text:
                self._indicator.set_text(partials.tail(text))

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
                checked=lambda item: self._handsfree,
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

    _PROVIDER_LABELS = {
        "openrouter": "OpenRouter",
        "local": "servidor local",
        "embedded": "modelo embarcado",
    }

    @staticmethod
    def _polish_enabled() -> bool:
        return bool(settings.load_settings().get("polish_enabled"))

    def _polish_label(self) -> str:
        provider = settings.load_settings().get("polish_provider") or "openrouter"
        return self._PROVIDER_LABELS.get(provider, provider)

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
        provider = cfg.get("polish_provider") or "openrouter"
        if provider == "openrouter":
            from . import polish as _polish  # lazy: core, só stdlib

            if not _polish.resolve_api_key(cfg):
                self._notify(
                    "Polimento ligado, mas falta a chave do OpenRouter "
                    "(Configurações → Polimento). Até lá, o texto sai sem polimento."
                )
                return
        self._notify(f"Com polimento ({self._polish_label()}) a partir do próximo ditado.")

    def _refresh_menu(self) -> None:
        """Redesenha o menu da bandeja (no Windows, marcas só mudam assim)."""
        try:
            if self._icon:
                self._icon.update_menu()
        except Exception:
            pass

    def _menu_toggle_handsfree(self, icon, item) -> None:
        threading.Thread(target=self._toggle_handsfree, daemon=True, name="HandsfreeToggle").start()

    def _quit(self, icon, item) -> None:
        # "Sair" encerra o app INTEIRO: a janela roda em processo separado e ficaria
        # órfã — pede a ela que feche (consumido no poll de ~1,2 s da janela).
        settings.write_window_close()
        if self._handsfree:  # sessão ligada: parar o stream/VAD antes de morrer
            try:
                self._stop_handsfree()
            except Exception:
                pass
        if self._hotkey:
            self._hotkey.stop()
        self._indicator.stop()
        settings.clear_status()  # janela passa a mostrar "offline"
        settings.clear_app_lock()  # libera a instância única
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
    if settings.app_is_running():
        print("Wisprflow já está em execução. Abrindo a janela.", flush=True)
        launch_window()
        return
    settings.write_app_lock()
    # Libera o lock em qualquer saída do interpretador, não só pelo "Sair" da
    # bandeja (espelha o atexit do lock da janela em ui/window.py). Sem isto, uma
    # saída fora do menu deixa o lock com PID morto e, se o SO reusar esse PID,
    # bloquearia o próximo start. (Kill abrupto não dispara atexit; aí o
    # pid_alive em app_is_running cuida do lock órfão.)
    atexit.register(settings.clear_app_lock)

    WisprApp().run()


if __name__ == "__main__":
    main()
