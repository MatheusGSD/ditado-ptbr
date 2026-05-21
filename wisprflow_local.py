"""Wisprflow Local — ditado por voz para Windows (PT-BR).

Segure Right Ctrl para gravar, solte para transcrever e colar o texto
onde o cursor estiver. Requer execução como Administrador.
"""
import os
os.environ.setdefault("HF_HUB_OFFLINE", "1")

import ctypes
import queue
import subprocess
import threading
import time
from ctypes import wintypes
from pathlib import Path

import numpy as np
import pyperclip
import pystray
import sounddevice as sd
import torch
from PIL import Image
from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor
import keyboard

from data_collector import DataCollector

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MODEL_ID       = "freds0/distil-whisper-large-v3-ptbr"
SAMPLE_RATE    = 16_000
HOTKEY         = "right ctrl"   # tecla que ativa a gravação (mantenha pressionada)
MIN_DURATION_S = 0.3            # ignora gravações menores que 300 ms
SILENCE_RMS    = 0.005          # ignora áudio sem som detectável
if not torch.cuda.is_available():
    raise SystemExit(
        "CUDA não disponível: o Wisprflow exige GPU. "
        "Instale drivers NVIDIA + PyTorch com suporte CUDA "
        "(https://pytorch.org/get-started/locally/)."
    )
DEVICE         = "cuda"

# ---------------------------------------------------------------------------
# Tray icons (generated in-memory, sem arquivos externos)
# ---------------------------------------------------------------------------

def _make_icon(color: tuple) -> Image.Image:
    return Image.new("RGB", (64, 64), color=color)

ICON_IDLE      = _make_icon((70, 70, 70))    # cinza escuro = aguardando
ICON_RECORDING = _make_icon((200, 40, 40))   # vermelho = gravando

# ---------------------------------------------------------------------------
# Recorder
# ---------------------------------------------------------------------------

class Recorder:
    """Gerencia o ciclo de vida do InputStream e acumula frames de áudio."""

    def __init__(self):
        self._frames: list = []
        self._stream = None

    def start(self):
        self._frames = []
        self._stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            callback=self._callback,
        )
        self._stream.start()

    def stop(self):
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
# Transcription
# ---------------------------------------------------------------------------

def transcribe(audio: np.ndarray, processor, model):
    """Transcreve áudio para texto. Retorna None se inválido ou vazio."""
    if len(audio) < int(SAMPLE_RATE * MIN_DURATION_S):
        return None
    if float(np.sqrt(np.mean(audio ** 2))) < SILENCE_RMS:
        return None
    inputs = processor(audio, sampling_rate=SAMPLE_RATE, return_tensors="pt")
    input_features = inputs.input_features.to(DEVICE, dtype=model.dtype)
    with torch.no_grad():
        generated_ids = model.generate(
            input_features,
            forced_decoder_ids=None,
            language="portuguese",
            task="transcribe",
        )
    text = processor.batch_decode(generated_ids, skip_special_tokens=True)[0].strip()
    return text if text else None

# ---------------------------------------------------------------------------
# Text injection
# ---------------------------------------------------------------------------

# Estruturas ctypes para SendInput (definidas uma vez no módulo)
class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk",         wintypes.WORD),
        ("wScan",       wintypes.WORD),
        ("dwFlags",     wintypes.DWORD),
        ("time",        wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
    ]

class _INPUT(ctypes.Structure):
    class _UNION(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT)]
    _anonymous_ = ("_u",)
    _fields_ = [("type", wintypes.DWORD), ("_u", _UNION)]

_INPUT_KEYBOARD  = 1
_KEYEVENTF_KEYUP = 0x0002
_VK_CONTROL      = 0x11
_VK_V            = 0x56


def paste_text(text: str) -> None:
    """Cola o texto copiando para o clipboard e simulando Ctrl+V."""
    try:
        previous = pyperclip.paste()
    except Exception:
        previous = ""

    pyperclip.copy(text)
    time.sleep(0.05)  # aguarda clipboard ficar disponível
    keyboard.press_and_release("ctrl+v")

    time.sleep(0.15)  # aguarda o paste acontecer antes de restaurar
    try:
        pyperclip.copy(previous)
    except Exception:
        pass

# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------

class WisprApp:

    def __init__(self):
        self._recorder    = Recorder()
        self._work_queue  = queue.Queue()
        self._recording   = False
        self._processor   = None
        self._model       = None
        self._icon        = None
        self._collector   = DataCollector()

    def run(self):
        self._load_model()
        self._start_worker()
        self._register_hotkey()
        self._run_tray()  # bloqueia a thread principal

    # --- Model loading ---

    def _load_model(self):
        print("Carregando modelo...", flush=True)
        _dtype = torch.float16
        try:
            self._processor = AutoProcessor.from_pretrained(MODEL_ID)
            self._model     = AutoModelForSpeechSeq2Seq.from_pretrained(MODEL_ID, torch_dtype=_dtype)
        except Exception:
            os.environ["HF_HUB_OFFLINE"] = "0"
            print("Cache não encontrado, baixando modelo (~1.5 GB)...", flush=True)
            self._processor = AutoProcessor.from_pretrained(MODEL_ID)
            self._model     = AutoModelForSpeechSeq2Seq.from_pretrained(MODEL_ID, torch_dtype=_dtype)
        self._model.eval()
        self._model = self._model.to(DEVICE)

        _adapter = Path(__file__).parent / "dataset" / "adapter" / "adapter_config.json"
        if _adapter.exists():
            try:
                from peft import PeftModel
                self._model = PeftModel.from_pretrained(self._model, str(_adapter.parent))
                print("Adapter pessoal carregado.", flush=True)
            except Exception as e:
                print(f"Adapter encontrado mas não carregado: {e}", flush=True)

        gpu_name = torch.cuda.get_device_name(0)
        print(f"Modelo pronto (GPU: {gpu_name}). Segure [{HOTKEY}] para falar.", flush=True)

    # --- Worker thread ---

    def _start_worker(self):
        t = threading.Thread(target=self._worker_loop, daemon=True, name="TranscriptionWorker")
        t.start()

    def _worker_loop(self):
        while True:
            audio = self._work_queue.get()
            try:
                text = transcribe(audio, self._processor, self._model)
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

    # --- Hotkey ---

    def _register_hotkey(self):
        try:
            keyboard.on_press_key(HOTKEY,   self._on_key_down, suppress=False)
            keyboard.on_release_key(HOTKEY, self._on_key_up,   suppress=False)
        except Exception as exc:
            print(f"\nErro ao registrar hotkey: {exc}", flush=True)
            print("Execute o script como Administrador para captura global de teclas.\n", flush=True)
            raise SystemExit(1)

    def _on_key_down(self, event):
        if self._recording:
            return
        self._recording = True
        self._recorder.start()
        if self._icon:
            self._icon.icon = ICON_RECORDING
            self._set_title("gravando...")

    def _on_key_up(self, event):
        if not self._recording:
            return
        self._recording = False
        audio = self._recorder.stop()
        if self._icon:
            self._icon.icon = ICON_IDLE
            self._set_title("transcrevendo...")
        if audio is not None:
            self._work_queue.put(audio)
        else:
            self._set_title("aguardando")

    # --- System tray ---

    def _run_tray(self):
        menu = pystray.Menu(
            pystray.MenuItem("Sessão de Leitura", self._start_read_aloud),
            pystray.MenuItem("Gerar Frases Adaptativas", self._start_generation),
            pystray.MenuItem("Treinar Modelo", self._start_finetune),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Sair", self._quit),
        )
        self._icon = pystray.Icon(
            name="WisprLocal",
            icon=ICON_IDLE,
            title="Wisprflow Local — aguardando",
            menu=menu,
        )
        self._icon.run()

    def _quit(self, icon, item):
        icon.stop()

    def _set_title(self, msg: str):
        if self._icon:
            self._icon.title = f"Wisprflow Local — {msg}"

    def _open_terminal(self, script_name: str):
        script = Path(__file__).parent / script_name
        subprocess.Popen(
            ["cmd", "/k", f"python \"{script}\""],
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )

    def _start_read_aloud(self, icon, item):
        self._open_terminal("read_aloud_session.py")

    def _start_finetune(self, icon, item):
        self._open_terminal("finetune.py")

    def _start_generation(self, icon, item):
        threading.Thread(target=self._run_generation, daemon=True).start()

    def _run_generation(self):
        self._set_title("gerando frases...")
        try:
            from error_analyzer import analyze_errors
            from adaptive_generator import generate_sentences
            result = analyze_errors()
            if result["summary"]:
                sentences = generate_sentences(result["summary"])
                self._set_title(f"{len(sentences)} frases geradas!")
            else:
                self._set_title("dados insuficientes para geração")
        except ValueError as e:
            self._set_title("configure OPENROUTER_API_KEY no .env")
            print(f"Geração adaptativa: {e}", flush=True)
        except Exception as e:
            self._set_title(f"erro na geração")
            print(f"Erro ao gerar frases: {e}", flush=True)
        finally:
            time.sleep(4)
            self._set_title("aguardando")

# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    app = WisprApp()
    app.run()
