"""Store de preferências do usuário (``settings.json`` em ``DATA_DIR``).

``config.py`` é só constantes + variáveis de ambiente (imutável em runtime). As
escolhas feitas na janela de Configurações — atalho, microfone, dispositivo,
iniciar com o sistema — precisam de um lugar persistente e compartilhado entre o
processo da bandeja (``wisprflow.app``) e o processo separado da janela
(``wisprflow.ui``). Este módulo é essa fonte de verdade única.

Além disso, mantém um ``runtime.json`` efêmero: o app de ditado grava ali o
dispositivo realmente carregado (ex.: ``xpu`` / nome da GPU) ao iniciar, para que
a janela exiba o status real sem precisar importar ``torch`` nem carregar o
modelo (ela roda noutro processo, sem o modelo). É um retrato do último start —
não estado ao vivo.

Só depende de ``config`` (barato); nada de torch/áudio aqui.

``save_settings`` faz o ler–mesclar–gravar sob um lock entre processos
(``settings.lock``): a bandeja (posição do orb, modo de ditado) e a janela gravam o
mesmo arquivo, e sem o lock uma apagava a mudança da outra. O arquivo guarda só o que
difere do padrão — um padrão novo do app chega a quem nunca escolheu outra coisa (antes
todos os valores eram gravados e o da época ficava congelado).
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path

import portalocker

from . import config

SETTINGS_FILE: Path = config.DATA_DIR / "settings.json"
SETTINGS_LOCK: Path = config.DATA_DIR / "settings.lock"
RUNTIME_FILE: Path = config.DATA_DIR / "runtime.json"
STATUS_FILE: Path = config.DATA_DIR / "status.json"
WINDOW_LOCK: Path = config.DATA_DIR / "window.lock"
WINDOW_CMD: Path = config.DATA_DIR / "window_cmd.json"
APP_LOCK: Path = config.DATA_DIR / "app.lock"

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


def _read_json(path: Path) -> dict:
    """Lê um JSON de dicionário; devolve {} em qualquer falha (arquivo/parse)."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def _write_json_atomic(path: Path, data: dict) -> None:
    """Grava JSON de forma atômica (tmp + os.replace) para não corromper o arquivo.

    Temporário de nome único (dois processos gravando não disputam o mesmo) e novas
    tentativas curtas quando alguém está lendo o arquivo no Windows (``PermissionError``).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        for attempt in range(_REPLACE_ATTEMPTS):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == _REPLACE_ATTEMPTS - 1:
                    raise
                time.sleep(_REPLACE_BACKOFF_S)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)


_REPLACE_ATTEMPTS = 10
_REPLACE_BACKOFF_S = 0.05
_LOCK_TIMEOUT_S = 2.0
_thread_lock = threading.Lock()  # threads deste processo esperam sem polling


@contextlib.contextmanager
def _locked(timeout: float = _LOCK_TIMEOUT_S):
    """Lock exclusivo do ``settings.json`` entre threads e processos."""
    if not _thread_lock.acquire(timeout=timeout):
        raise TimeoutError("preferências ocupadas por outro processo")
    try:
        SETTINGS_LOCK.parent.mkdir(parents=True, exist_ok=True)
        lock = portalocker.Lock(
            SETTINGS_LOCK,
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
    stored = _read_json(SETTINGS_FILE)
    data.update({k: v for k, v in stored.items() if k in DEFAULTS})
    return data


def _read_for_update() -> dict:
    """Escolhas gravadas, para mesclar. Arquivo ausente ou corrompido = nenhuma escolha
    (o mesmo que ``load_settings`` enxerga); arquivo preso por outro programa levanta —
    melhor falhar esta gravação do que apagar as outras escolhas."""
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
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
    with _locked():
        stored = {k: v for k, v in _read_for_update().items() if k in DEFAULTS}
        stored.update({k: v for k, v in (partial or {}).items() if k in DEFAULTS})
        stored = {k: v for k, v in stored.items() if v != DEFAULTS[k]}
        _write_json_atomic(SETTINGS_FILE, stored)
    return {**DEFAULTS, **stored}


def effective_device() -> str | None:
    """Dispositivo a passar para ``model.load_model``.

    ``None`` quando "auto" (deixa ``config.get_device()`` escolher); senão o
    nome explícito salvo pelo usuário.
    """
    device = load_settings().get("device", "auto")
    return None if device in (None, "auto") else str(device)


# ---------------------------------------------------------------------------
# Runtime (retrato do último start do app de ditado)
# ---------------------------------------------------------------------------


def write_runtime(info: dict) -> None:
    """Grava o retrato de runtime (device/nome/versão) para a janela ler. Best-effort."""
    try:
        _write_json_atomic(RUNTIME_FILE, info)
    except OSError:
        pass


def read_runtime() -> dict:
    """Lê o retrato de runtime; {} se o app de ditado nunca rodou nesta máquina."""
    return _read_json(RUNTIME_FILE)


# ---------------------------------------------------------------------------
# Status ao vivo (estado do app de ditado, lido pela janela por polling)
# ---------------------------------------------------------------------------
#
# O app de ditado (processo da bandeja) publica seu estado aqui a cada transição
# (carregando/aguardando/gravando/transcrevendo/erro) junto do próprio PID. A
# janela (processo separado) faz polling e reflete na sidebar. O PID permite à
# janela distinguir "app rodando" de "app fechado" (status obsoleto).


def write_status(state: str, detail: str = "", extra: dict | None = None) -> None:
    """Publica o estado atual do app de ditado. Best-effort (não derruba o app).

    ``extra`` acrescenta campos ao status — ex.: o progresso do preparo do modelo
    (``phase``/``progress``/``stage``/``bytes_*``) enquanto o estado é "carregando".
    """
    data = {"state": state, "detail": detail, "pid": os.getpid(), "ts": time.time()}
    if extra:
        data.update({k: v for k, v in extra.items() if k not in data})
    try:
        _write_json_atomic(STATUS_FILE, data)
    except OSError:
        pass


def read_status() -> dict:
    """Lê o status publicado; {} se o app nunca rodou ou o arquivo sumiu."""
    return _read_json(STATUS_FILE)


def clear_status() -> None:
    """Remove o status (chamado ao sair do app → a janela passa a mostrar offline)."""
    try:
        STATUS_FILE.unlink(missing_ok=True)
    except OSError:
        pass


def pid_alive(pid) -> bool:
    """True se o processo ``pid`` ainda está vivo (multiplataforma, sem psutil)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if sys.platform.startswith("win"):
        import ctypes

        # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000 — só consulta, não mexe.
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)  # POSIX: sinal 0 só testa existência
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # existe, mas de outro usuário
    return True


# ---------------------------------------------------------------------------
# Instância única da janela + comando de troca de tela (app→janela)
# ---------------------------------------------------------------------------
#
# A janela grava seu PID num lock ao abrir e o remove ao fechar. A bandeja, ao
# pedir para abrir a janela, checa o lock: se já há uma janela viva, em vez de
# abrir uma segunda, grava um "comando" (qual tela mostrar) que a janela existente
# lê por polling e usa para trazer-se à frente e trocar de tela.


# Os locks de instância única (janela e app) compartilham a mesma mecânica de
# PID: grava o PID num arquivo, lê de volta e checa se o processo segue vivo. Os
# helpers abaixo concentram essa lógica (sensível a TOCTOU) num lugar só, para os
# dois locks não divergirem ao serem mantidos.


def _write_lock(path: Path, pid: int | None = None) -> None:
    """Grava ``pid`` (padrão: o processo atual) em ``path``. Best-effort."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(pid if pid is not None else os.getpid()), encoding="utf-8")
    except OSError:
        pass


def _clear_lock(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _lock_alive(path: Path) -> bool:
    """True se ``path`` existe e contém o PID de um processo vivo.

    Um lock órfão (processo encerrado sem limpar, ex.: crash) tem PID morto →
    ``pid_alive`` devolve False e uma nova instância pode subir normalmente.
    """
    try:
        pid = int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    return pid_alive(pid)


def write_window_lock(pid: int | None = None) -> None:
    """Grava o lock da janela com ``pid`` (padrão: o processo atual).

    A bandeja grava com o PID do filho logo após o Popen (fecha a janela do
    TOCTOU); a própria janela regrava com o seu PID em ``open_window`` (mesmo valor).
    """
    _write_lock(WINDOW_LOCK, pid)


def clear_window_lock() -> None:
    _clear_lock(WINDOW_LOCK)


def window_is_open() -> bool:
    """True se há um processo de janela vivo (lock presente e PID ativo)."""
    return _lock_alive(WINDOW_LOCK)


# ---------------------------------------------------------------------------
# Instância única do app de ditado (processo da bandeja)
# ---------------------------------------------------------------------------
#
# O app grava seu PID num lock ao subir e o remove ao sair. Lançado de novo (ex.:
# o usuário reclica o atalho — que no Windows não dá feedback imediato), a 2ª
# instância detecta a 1ª viva e sai, em vez de carregar um 2º modelo de 1,5 GB.


def write_app_lock(pid: int | None = None) -> None:
    """Grava o lock do app com ``pid`` (padrão: o processo atual). Best-effort."""
    _write_lock(APP_LOCK, pid)


def clear_app_lock() -> None:
    _clear_lock(APP_LOCK)


def app_is_running() -> bool:
    """True se já há um processo do app vivo (lock presente e PID ativo).

    Um lock órfão (app encerrado sem limpar, ex.: crash) tem PID morto →
    ``pid_alive`` devolve False e a nova instância pode subir normalmente.
    """
    return _lock_alive(APP_LOCK)


def write_window_command(screen: str | None) -> None:
    """Pede à janela existente que mostre ``screen`` e venha à frente."""
    try:
        _write_json_atomic(WINDOW_CMD, {"screen": screen or "historico", "ts": time.time()})
    except OSError:
        pass


def write_window_close() -> None:
    """Pede à janela existente que FECHE ("Sair" da bandeja encerra o app inteiro).

    Mesmo canal do comando de tela (a janela consome via ``Api.poll_command`` no
    poll de ~1,2 s). Um comando pré-existente é ignorado por uma janela nova
    (baseline de ``ts`` no ``Api.__init__``), então o arquivo pode ficar para trás
    sem matar a próxima janela aberta.
    """
    try:
        _write_json_atomic(WINDOW_CMD, {"action": "close", "ts": time.time()})
    except OSError:
        pass


def read_window_command() -> dict:
    return _read_json(WINDOW_CMD)
