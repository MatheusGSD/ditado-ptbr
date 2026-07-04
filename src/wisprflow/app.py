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
  - Stream do sounddevice: roda só durante a gravação, acumula frames.
  - TranscriptionWorker (daemon): consome a fila → transcreve → cola.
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

from . import __version__, config, dictionary, settings
from .icon import TILE_IDLE, TILE_RECORDING, mic_image
from .model import load_model, transcribe, warmup
from .platform import (
    HotkeyListener,
    RecordingIndicator,
    open_terminal,
    paste_text,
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

# ---------------------------------------------------------------------------
# Recorder
# ---------------------------------------------------------------------------


class Recorder:
    """Gerencia o ciclo de vida do InputStream e acumula frames de áudio."""

    def __init__(self):
        self._frames: list = []
        self._stream = None

    def start(self, device=None) -> None:
        self._frames = []
        self._stream = sd.InputStream(
            samplerate=config.SAMPLE_RATE,
            channels=1,
            dtype="float32",
            device=device,  # None = microfone padrão do SO; senão índice escolhido
            callback=self._callback,
        )
        self._stream.start()

    def stop(self) -> np.ndarray | None:
        if self._stream is None:
            return None
        self._stream.stop()
        self._stream.close()
        self._stream = None
        if not self._frames:
            return None
        return np.concatenate(self._frames, axis=0).squeeze()

    def _callback(self, indata, frames, time_info, status):
        self._frames.append(indata.copy())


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
        self._indicator = RecordingIndicator()
        self._collector = DataCollector()
        # Preferências do usuário (atalho/dispositivo) — fonte de verdade
        # compartilhada com a janela de Configurações.
        self._settings = settings.load_settings()
        self._hotkey_name = self._settings.get("hotkey") or config.HOTKEY
        self._mic = self._settings.get("microphone")  # índice do sounddevice ou None (auto)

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
        self._set_title("carregando modelo...")
        self._notify("Carregando modelo... (pode levar alguns segundos)")
        try:
            self._load_model()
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
            print(f"Erro ao iniciar: {exc}", flush=True)

    def _notify(self, msg: str) -> None:
        """Balão da bandeja (best-effort; nem todo backend/SO suporta)."""
        try:
            if self._icon:
                self._icon.notify(msg, "Wisprflow")
        except Exception:
            pass

    # --- Carregamento do modelo ---

    def _load_model(self) -> None:
        print("Carregando modelo...", flush=True)
        settings.write_status("carregando")
        self._processor, self._model, self._device = load_model(device=settings.effective_device())
        warmup(self._processor, self._model, self._device)
        name = config.get_device_name(self._device)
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

    # --- Thread de transcrição ---

    def _start_worker(self) -> None:
        t = threading.Thread(target=self._worker_loop, daemon=True, name="TranscriptionWorker")
        t.start()

    def _worker_loop(self) -> None:
        while True:
            audio = self._work_queue.get()
            # Cada item republica seu próprio estado (não herda o "polindo" do anterior
            # durante backlog) → a sidebar reflete o item em processamento.
            settings.write_status("transcrevendo")
            try:
                self._process_audio(audio)
            except Exception as exc:
                self._set_title(f"erro: {exc}")
                settings.write_status("erro", str(exc))
            finally:
                time.sleep(3)
                # Só volta a "aguardando" se não há outra gravação enfileirada
                # (evita piscar aguardando com transcrição ainda pendente).
                if self._work_queue.empty():
                    self._set_title("aguardando")
                    settings.write_status("aguardando")
            self._work_queue.task_done()

    def _process_audio(self, audio) -> None:
        """Transcreve um item, aplica polish + dicionário e cola (levanta em falha real).

        Pipeline final do ditado: ``transcribe`` → polish opcional (recebe o vocabulário
        do dicionário) → **substituição determinística do dicionário (último passo, sempre
        ligada, 100% offline)** → cola. O dicionário é lido FRESCO a cada item, então
        editá-lo na janela vale ao vivo, sem reiniciar o app.
        """
        text = transcribe(
            audio,
            self._processor,
            self._model,
            self._device,
            min_duration_s=config.MIN_DURATION_S,
            silence_rms=config.SILENCE_RMS,
        )
        if not text:
            self._set_title("(vazio ou silêncio)")
            return
        print(f"Transcrito: {text}", flush=True)
        entries = dictionary.load()  # fresco: edição do dicionário na janela vale ao vivo
        final, polished = self._maybe_polish(text, terms=dictionary.vocabulary_terms(entries))
        try:
            final = dictionary.apply_replacements(final, entries)  # autoridade final, offline
        except Exception as exc:  # como o polish: o dicionário nunca pode travar o ditado
            print(f"[dicionario] substituição falhou ({exc}); colando sem aplicar", flush=True)
        paste_text(final)
        self._set_title(f"ok: {final[:50]}")
        # transcription = saída crua do Whisper; polished = texto do LLM (só quando mudou)
        # — par para o flywheel de destilação. O replace do dicionário é determinístico e
        # reaplicável, então NÃO entra como "polished" (não contamina o sinal do LLM).
        self._collector.save(audio, text, source="free", polished=polished)

    def _maybe_polish(self, text: str, terms: list[str] | None = None) -> tuple[str, str | None]:
        """Aplica o polimento por LLM se ligado nas Configurações.

        Retorna ``(texto_a_colar, polido_para_salvar)``. ``polido`` é ``None`` quando
        o polimento está off, sem provedor utilizável, ou não alterou o texto (não
        duplica dado). Lê settings a cada chamada → o toggle/provedor da janela vale
        sem reiniciar o app. ``terms`` é o vocabulário do dicionário (nomes/jargão),
        repassado ao provedor. O provedor "local" (Ollama/llama-server) dispensa chave;
        "openrouter" exige. Qualquer falha cai no texto cru dentro de ``polish()``.
        """
        cfg = settings.load_settings()
        if not cfg.get("polish_enabled"):
            return text, None
        provider = cfg.get("polish_provider") or "openrouter"

        if provider == "embedded":  # modelo HF in-process (como o Whisper)
            from . import polish_local  # lazy: torch/transformers (já são core)

            settings.write_status("polindo")
            model = cfg.get("embedded_model") or polish_local.DEFAULT_EMBEDDED_MODEL
            out = polish_local.polish(text, model=model, terms=terms)
            return out, (out if out != text else None)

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
                return text, None
            timeout = _polish.DEFAULT_TIMEOUT
        settings.write_status("polindo")
        out = _polish.polish(
            text, model=model, api_key=api_key, endpoint=endpoint, timeout=timeout, terms=terms
        )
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
            hk = cfg.get("hotkey") or config.HOTKEY
            if hk != self._hotkey_name and is_valid_hotkey(hk):
                if self._recording:
                    continue  # tenta de novo no próximo tick (não consome o mtime)
                self._apply_hotkey(hk)
            last = mtime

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
        if self._recording:
            return
        self._recording = True
        self._recorder.start(device=self._mic)
        self._indicator.show()
        settings.write_status("gravando")
        if self._icon:
            self._icon.icon = ICON_RECORDING
            self._set_title("gravando...")

    def _stop_recording(self) -> None:
        if not self._recording:
            return
        self._recording = False
        audio = self._recorder.stop()
        self._indicator.hide()
        if self._icon:
            self._icon.icon = ICON_IDLE
            self._set_title("transcrevendo...")
        if audio is not None:
            settings.write_status("transcrevendo")
            self._work_queue.put(audio)
        else:
            self._set_title("aguardando")
            settings.write_status("aguardando")

    # --- Bandeja do sistema ---

    def _build_icon(self) -> None:
        # Janela do app (Histórico/Configurações). Faz parte do núcleo de ditado,
        # então fica disponível também no executável empacotado. "default=True"
        # faz o clique no ícone da bandeja abrir o Histórico.
        items = [
            pystray.MenuItem("Histórico", self._open_history, default=True),
            pystray.MenuItem("Configurações", self._open_settings),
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

    def _quit(self, icon, item) -> None:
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
