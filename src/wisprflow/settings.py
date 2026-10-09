"""Store de preferências do usuário (``settings.json`` em ``DATA_DIR``).

``config.py`` é só constantes + variáveis de ambiente (imutável em runtime). As
escolhas feitas na janela de Configurações — atalho, microfone, dispositivo,
iniciar com o sistema — precisam de um lugar persistente e compartilhado entre o
processo da bandeja (``wisprflow.app``) e o processo separado da janela
(``wisprflow.ui``). Este módulo é essa fonte de verdade única — só preferências; o que a
bandeja publica para a janela (estado do app, runtime, presença, comandos) é do ``ipc``.

Só depende de ``config`` e ``datadir`` (baratos); nada de torch/áudio aqui. Onde cada
arquivo fica, a leitura tolerante e a gravação atômica são do ``datadir``.

``save_settings`` faz o ler–mesclar–gravar sob um lock entre processos
(``settings.lock``): a bandeja (posição do orb, modo de ditado) e a janela gravam o
mesmo arquivo, e sem o lock uma apagava a mudança da outra. O arquivo guarda só o que
difere do padrão — um padrão novo do app chega a quem nunca escolheu outra coisa (antes
todos os valores eram gravados e o da época ficava congelado).
"""

from __future__ import annotations

import contextlib
import json
import threading
from pathlib import Path

import portalocker

from . import config
from .datadir import DataDir, read_json, write_json

# Chaves reconhecidas + seus padrões. Só estas são lidas/gravadas (entradas
# desconhecidas no arquivo são ignoradas, evitando lixo de versões futuras).
DEFAULTS: dict = {
    "hotkey": config.HOTKEY,  # nome aceito por platform.hotkey (ex.: "right ctrl")
    "microphone": None,  # None = auto-detectar; senão índice do sounddevice
    "device": "auto",  # "auto" | "cpu" | "xpu" | "cuda" | "mps"
    "autostart": None,  # None = ainda não definido pelo usuário; senão bool
    # Prévia ao vivo no indicador durante a gravação (parciais display-only;
    # o texto colado continua vindo da transcrição do áudio completo).
    "live_preview": True,
    # Widget "orb" flutuante (sempre visível; clique = modo mãos-livres). False volta
    # ao overlay antigo "● ouvindo". orb_x/orb_y = posição persistida ao fim do
    # arraste (None = centro-inferior). Vale ao reiniciar o app.
    "orb_enabled": True,
    "orb_x": None,
    "orb_y": None,
    # VAD do modo mãos-livres (Silero). Defaults espelham wisprflow.vad.DEFAULT_*.
    "vad_threshold": 0.5,
    "vad_min_silence_ms": 700,
    "vad_min_speech_ms": 250,
    # Polimento por LLM — opcional, default OFF (preserva 100% offline).
    "polish_enabled": False,
    # Provedor: "embedded" (modelo HF no app, como o Whisper) | "local" (servidor
    # OpenAI-compat. na máquina) | "openrouter" (nuvem).
    "polish_provider": "openrouter",
    "openrouter_model": "google/gemini-3.1-flash-lite",  # default do bench; ver polish.SUGGESTED_MODELS
    "openrouter_api_key": "",  # definida pela UI; fallback a env/.env via polish.resolve_api_key
    # Provedor "local": servidor OpenAI-compatível na própria máquina (Ollama/llama-server),
    # sem chave. Defaults espelham wisprflow.polish.DEFAULT_LOCAL_ENDPOINT / _MODEL.
    "local_endpoint": "http://localhost:11434/v1/chat/completions",
    "local_model": "qwen2.5:1.5b-instruct",
    # Provedor "embedded": modelo HF carregado in-process. Default espelha
    # wisprflow.polish_local.DEFAULT_EMBEDDED_MODEL.
    "embedded_model": "Qwen/Qwen2.5-1.5B-Instruct",
}


_LOCK_TIMEOUT_S = 2.0
_thread_lock = threading.Lock()  # threads deste processo esperam sem polling


@contextlib.contextmanager
def _locked(lock_file: Path, timeout: float = _LOCK_TIMEOUT_S):
    """Lock exclusivo do ``settings.json`` entre threads e processos."""
    if not _thread_lock.acquire(timeout=timeout):
        raise TimeoutError("preferências ocupadas por outro processo")
    try:
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        lock = portalocker.Lock(
            lock_file,
            mode="a",
            timeout=timeout,
            check_interval=0.01,
            flags=portalocker.LOCK_EX | portalocker.LOCK_NB,
        )
        try:
            lock.acquire()
        except portalocker.LockException as exc:
            raise TimeoutError("preferências ocupadas por outro processo") from exc
        try:
            yield
        finally:
            lock.release()
    finally:
        _thread_lock.release()


# ---------------------------------------------------------------------------
# Preferências do usuário
# ---------------------------------------------------------------------------


def load_settings() -> dict:
    """Retorna os settings (padrões + sobrescritas do arquivo, só chaves conhecidas)."""
    data = dict(DEFAULTS)
    stored = read_json(DataDir().settings_file)
    data.update({k: v for k, v in stored.items() if k in DEFAULTS})
    return data


def _read_for_update(path: Path) -> dict:
    """Escolhas gravadas, para mesclar. Arquivo ausente ou corrompido = nenhuma escolha
    (o mesmo que ``load_settings`` enxerga); arquivo preso por outro programa levanta —
    melhor falhar esta gravação do que apagar as outras escolhas."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_settings(partial: dict) -> dict:
    """Mescla ``partial`` (só chaves conhecidas) no arquivo e devolve os settings efetivos.

    Relê o arquivo dentro do lock: uma mudança gravada pelo outro processo nesse meio
    tempo não se perde. Valores iguais ao padrão saem do arquivo — inclusive os que as
    versões antigas gravavam sem o usuário escolher.
    """
    files = DataDir()
    with _locked(files.settings_lock):
        stored = {k: v for k, v in _read_for_update(files.settings_file).items() if k in DEFAULTS}
        stored.update({k: v for k, v in (partial or {}).items() if k in DEFAULTS})
        stored = {k: v for k, v in stored.items() if v != DEFAULTS[k]}
        write_json(files.settings_file, stored)
    return {**DEFAULTS, **stored}


def effective_device() -> str | None:
    """Dispositivo a passar para ``model.load_model``.

    ``None`` quando "auto" (deixa ``config.get_device()`` escolher); senão o
    nome explícito salvo pelo usuário.
    """
    device = load_settings().get("device", "auto")
    return None if device in (None, "auto") else str(device)
