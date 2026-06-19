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

import queue
import sys
import threading
import time

import numpy as np
import pystray
import sounddevice as sd
from PIL import Image

from . import config
from .model import load_model, transcribe, warmup
from .platform import (
    HotkeyListener,
    RecordingIndicator,
    open_terminal,
    paste_text,
    setup_logging,
)
from .training.data_collector import DataCollector

# ---------------------------------------------------------------------------
# Ícones da bandeja (gerados em memória, sem arquivos externos)
# ---------------------------------------------------------------------------


def _make_icon(color: tuple) -> Image.Image:
    return Image.new("RGB", (64, 64), color=color)


ICON_IDLE = _make_icon((70, 70, 70))  # cinza escuro = aguardando
ICON_RECORDING = _make_icon((200, 40, 40))  # vermelho = gravando

# ---------------------------------------------------------------------------
# Recorder
# ---------------------------------------------------------------------------


class Recorder:
    """Gerencia o ciclo de vida do InputStream e acumula frames de áudio."""

    def __init__(self):
        self._frames: list = []
        self._stream = None

    def start(self) -> None:
        self._frames = []
        self._stream = sd.InputStream(
            samplerate=config.SAMPLE_RATE,
            channels=1,
            dtype="float32",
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

    def run(self) -> None:
        self._load_model()
        self._start_worker()
        self._register_hotkey()
        self._indicator.start()
        self._run_tray()  # bloqueia a thread principal

    # --- Carregamento do modelo ---

    def _load_model(self) -> None:
        print("Carregando modelo...", flush=True)
        self._processor, self._model, self._device = load_model()
        warmup(self._processor, self._model, self._device)
        name = config.get_device_name(self._device)
        print(
            f"Modelo pronto ({self._device}: {name}). Segure [{config.HOTKEY}] para falar.",
            flush=True,
        )

    # --- Thread de transcrição ---

    def _start_worker(self) -> None:
        t = threading.Thread(target=self._worker_loop, daemon=True, name="TranscriptionWorker")
        t.start()

    def _worker_loop(self) -> None:
        while True:
            audio = self._work_queue.get()
            try:
                text = transcribe(
                    audio,
                    self._processor,
                    self._model,
                    self._device,
                    min_duration_s=config.MIN_DURATION_S,
                    silence_rms=config.SILENCE_RMS,
                )
                if text:
                    print(f"Transcrito: {text}", flush=True)
                    paste_text(text)
                    self._set_title(f"ok: {text[:50]}")
                    self._collector.save(audio, text, source="free")
                else:
                    self._set_title("(vazio ou silêncio)")
            except Exception as exc:
                self._set_title(f"erro: {exc}")
            finally:
                time.sleep(3)
                self._set_title("aguardando")
            self._work_queue.task_done()

    # --- Atalho global ---

    def _register_hotkey(self) -> None:
        self._hotkey = HotkeyListener(config.HOTKEY, self._start_recording, self._stop_recording)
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

    def _start_recording(self) -> None:
        if self._recording:
            return
        self._recording = True
        self._recorder.start()
        self._indicator.show()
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
            self._work_queue.put(audio)
        else:
            self._set_title("aguardando")

    # --- Bandeja do sistema ---

    def _run_tray(self) -> None:
        items = []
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
            title="Wisprflow Local — aguardando",
            menu=menu,
        )
        self._icon.run()

    def _quit(self, icon, item) -> None:
        if self._hotkey:
            self._hotkey.stop()
        self._indicator.stop()
        icon.stop()

    def _set_title(self, msg: str) -> None:
        if self._icon:
            self._icon.title = f"Wisprflow Local — {msg}"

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
    WisprApp().run()


if __name__ == "__main__":
    main()
