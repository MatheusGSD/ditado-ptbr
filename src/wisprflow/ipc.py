"""Canal entre a bandeja e a janela: o que uma publica e a outra lê em ``DATA_DIR``.

A bandeja (``wisprflow.app``) e a janela (``wisprflow.ui``) são processos distintos e só
conversam por arquivos no diretório de dados (onde cada um fica é do ``datadir``). Este
módulo é o único que sabe o que vai em cada arquivo e o que ele significa:

* **Estado do app** (``status.json``) — a bandeja publica um dos ``PUBLISHED_STATES`` a
  cada transição (``write_status``), com o detalhe e, enquanto o modelo é preparado, o
  progresso (``PROGRESS_KEYS``); a janela lê por polling (``read_status``), já com o rótulo
  e a bolinha de cada estado (``DISPLAY``). ``PARADO`` nunca é publicado: é o estado que a
  janela lê quando a bandeja não está viva.
* **Retrato do runtime** (``runtime.json``) — o dispositivo que a bandeja carregou no
  último início, para a janela exibir sem importar torch (``write_runtime``/``read_runtime``).
* **Presença** (``app.lock``/``window.lock``) — instância única da bandeja e da janela: o
  PID do dono num arquivo (``app_is_running``/``window_is_open``). "Bandeja viva" é uma
  regra só — ``app.lock`` com PID vivo —, para a instância única e para o estado do app.
* **Comandos para a janela** (``window_cmd.json``) — mostrar uma tela e vir à frente, ou
  fechar (``write_window_command``/``write_window_close``/``read_window_command``).
* **Carimbo de mudança** — ``change_token(path)``: quem faz polling de um arquivo que o
  outro processo grava (a janela no histórico e nas preferências, a bandeja nas
  preferências) compara carimbos em vez de reler o arquivo.

Tudo é best-effort: gravar nunca derruba a bandeja, e ler um arquivo ausente ou corrompido
dá vazio. Só stdlib + ``datadir``/``load_progress`` (baratos); nada de torch/pynput.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from .datadir import DataDir, read_json, write_json
from .load_progress import PAYLOAD_KEYS as PROGRESS_KEYS

# ---------------------------------------------------------------------------
# Estado do app (a bandeja publica, a janela mostra)
# ---------------------------------------------------------------------------

AGUARDANDO = "aguardando"
GRAVANDO = "gravando"
MAOS_LIVRES = "maos-livres"
TRANSCREVENDO = "transcrevendo"
POLINDO = "polindo"
CARREGANDO = "carregando"  # preparo do modelo: vem com o progresso (PROGRESS_KEYS)
ERRO = "erro"
PARADO = "parado"  # a bandeja não está rodando — derivado pela janela, nunca publicado

PUBLISHED_STATES = (AGUARDANDO, GRAVANDO, MAOS_LIVRES, TRANSCREVENDO, POLINDO, CARREGANDO, ERRO)
STATES = (*PUBLISHED_STATES, PARADO)

# Como cada estado aparece na janela — o Python decide, o JS só pinta: o rótulo PT-BR e o
# tipo da bolinha (``KINDS``: "rec" vermelha pulsando, "busy" âmbar, "off" cinza, "idle"
# verde). O "offline" do AGUARDANDO é uma promessa de privacidade: tudo roda na máquina. Ela
# só vale enquanto o texto dos ditados não sai daqui; com o polimento num servidor de fora,
# o repouso aparece como IDLE_ONLINE (``read_status(online=True)``).
KINDS = ("rec", "busy", "off", "idle")
DISPLAY: dict[str, tuple[str, str]] = {
    AGUARDANDO: ("offline", "idle"),
    GRAVANDO: ("gravando", "rec"),
    MAOS_LIVRES: ("mãos-livres", "rec"),
    TRANSCREVENDO: ("transcrevendo", "busy"),
    POLINDO: ("polindo", "busy"),
    CARREGANDO: ("carregando", "busy"),
    ERRO: ("erro", "rec"),
    PARADO: ("parado", "off"),
}
IDLE_ONLINE = ("online", "idle")


def write_status(state: str, detail: str = "", progress: dict | None = None) -> None:
    """Publica o estado do app (bandeja). Best-effort: nunca derruba o ditado.

    O status.json leva o estado, o detalhe (a mensagem do ``ERRO``), o PID da bandeja, o
    instante e — junto de ``CARREGANDO`` — o preparo do modelo (``progress``, o
    ``LoadProgress.snapshot``; só as ``PROGRESS_KEYS`` entram).
    """
    data = {"state": state, "detail": detail, "pid": os.getpid(), "ts": time.time()}
    if progress:
        data.update({k: v for k, v in progress.items() if k in PROGRESS_KEYS})
    try:
        write_json(DataDir().status_file, data)
    except OSError:
        pass


def read_status(*, online: bool = False) -> dict:
    """O estado do app como a janela mostra.

    ``{"state", "detail", "label", "kind"}`` — o estado, o detalhe do ``ERRO``, o rótulo e
    o tipo da bolinha (``DISPLAY``) — mais, em ``CARREGANDO``, o progresso do preparo
    (``PROGRESS_KEYS``). Um estado fora do vocabulário (bandeja de outra versão) aparece
    como o ``AGUARDANDO``. ``online``: o texto dos ditados sai da máquina (quem lê sabe
    das Configurações), e o repouso deixa de dizer "offline" (``IDLE_ONLINE``).

    Uma regra só para "a bandeja está viva": ``app.lock`` com PID vivo — a mesma da
    instância única (``app_is_running``). Sem bandeja viva o estado é ``PARADO``, diga o
    status.json o que disser; um status.json de outro PID (a bandeja anterior, que caiu)
    também vale ``PARADO`` até a bandeja viva publicar o dela.
    """
    files = DataDir()
    pid = _lock_pid(files.app_lock)
    published = read_json(files.status_file)
    if pid is None or published.get("pid") != pid:
        state, detail, progress = PARADO, "", {}
    else:
        state = str(published.get("state") or PARADO)
        detail = str(published.get("detail") or "")
        progress = {k: published[k] for k in PROGRESS_KEYS if k in published}
    label, kind = DISPLAY.get(state, DISPLAY[AGUARDANDO])
    if online and (label, kind) == DISPLAY[AGUARDANDO]:
        label, kind = IDLE_ONLINE
    return {"state": state, "detail": detail, "label": label, "kind": kind, **progress}


def clear_status() -> None:
    """Remove o status (a bandeja, ao sair)."""
    try:
        DataDir().status_file.unlink(missing_ok=True)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Retrato do runtime (último início da bandeja)
# ---------------------------------------------------------------------------

_RUNTIME_KEYS = ("device", "device_name")


def write_runtime(device: str, device_name: str) -> None:
    """Grava o dispositivo carregado (ex.: ``"xpu"``, ``"Intel Arc"``). Best-effort."""
    try:
        write_json(DataDir().runtime_file, {"device": device, "device_name": device_name})
    except OSError:
        pass


def read_runtime() -> dict:
    """``{"device", "device_name"}`` do último início; {} se a bandeja nunca rodou aqui.

    É um retrato do último início, não estado ao vivo.
    """
    return {k: v for k, v in read_json(DataDir().runtime_file).items() if k in _RUNTIME_KEYS}


# ---------------------------------------------------------------------------
# Presença: instância única da bandeja e da janela
# ---------------------------------------------------------------------------
#
# Cada processo grava o próprio PID num lock ao subir e o remove ao sair. Lançado de
# novo (ex.: o usuário reclica o atalho, que no Windows não dá feedback imediato), a 2ª
# bandeja vê a 1ª viva e sai em vez de carregar outro modelo de 1,5 GB; a bandeja, ao
# abrir a janela, vê se já há uma viva e manda um comando em vez de abrir outra. Um lock
# órfão (processo encerrado sem limpar, ex.: crash) tem PID morto e não bloqueia nada.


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
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32")  # instância própria: restype sem efeito global
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        if pid > 0xFFFFFFFF:  # não cabe num PID do Windows (lock corrompido)
            return False
        # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000 — só consulta, não mexe.
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            # Abrir não basta: um processo que já terminou continua abrível enquanto
            # alguém segura um handle dele (quem o lançou, antivírus, driver de GPU) — e
            # a bandeja nova recusava subir depois de uma queda ("já está em execução").
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True  # não deu para saber: vale o que o OpenProcess disse
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)  # POSIX: sinal 0 só testa existência
    except (ProcessLookupError, OverflowError):  # Overflow: não cabe num PID (lock corrompido)
        return False
    except PermissionError:
        return True  # existe, mas de outro usuário
    return True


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


def _lock_pid(path: Path) -> int | None:
    """O PID gravado em ``path``, se o processo estiver vivo; senão ``None``."""
    try:
        pid = int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return pid if pid_alive(pid) else None


def write_app_lock(pid: int | None = None) -> None:
    """Marca a bandeja como rodando com ``pid`` (padrão: o processo atual). Best-effort."""
    _write_lock(DataDir().app_lock, pid)


def clear_app_lock() -> None:
    _clear_lock(DataDir().app_lock)


def app_is_running() -> bool:
    """True se há uma bandeja viva (``app.lock`` com PID vivo).

    É a regra de vida da bandeja em todo lugar: a instância única e o estado que a
    janela mostra (``read_status``).
    """
    return _lock_pid(DataDir().app_lock) is not None


def write_window_lock(pid: int | None = None) -> None:
    """Marca a janela como aberta com ``pid`` (padrão: o processo atual). Best-effort.

    A bandeja grava com o PID do filho logo após o Popen (fecha a brecha entre dois
    cliques rápidos); a própria janela regrava com o seu PID ao abrir (mesmo valor).
    """
    _write_lock(DataDir().window_lock, pid)


def clear_window_lock() -> None:
    _clear_lock(DataDir().window_lock)


def window_is_open() -> bool:
    """True se há uma janela viva (``window.lock`` com PID vivo)."""
    return _lock_pid(DataDir().window_lock) is not None


# ---------------------------------------------------------------------------
# Comandos da bandeja para a janela
# ---------------------------------------------------------------------------
#
# A janela consome o comando no poll de ~1,2 s (``Api.poll_command``) e ignora um
# comando anterior à sua abertura (baseline de ``ts`` no ``Api.__init__``), então o
# arquivo pode ficar para trás sem afetar a próxima janela aberta.


def write_window_command(screen: str | None) -> None:
    """Pede à janela aberta que mostre ``screen`` (padrão: Histórico) e venha à frente."""
    try:
        write_json(DataDir().window_cmd_file, {"screen": screen or "historico", "ts": time.time()})
    except OSError:
        pass


def write_window_close() -> None:
    """Pede à janela aberta que feche ("Sair" da bandeja encerra o app inteiro)."""
    try:
        write_json(DataDir().window_cmd_file, {"action": "close", "ts": time.time()})
    except OSError:
        pass


def read_window_command() -> dict:
    """O último comando gravado (``screen`` ou ``action``, mais ``ts``); {} se nenhum."""
    return read_json(DataDir().window_cmd_file)


# ---------------------------------------------------------------------------
# Carimbo de mudança
# ---------------------------------------------------------------------------

NO_FILE = "0"  # carimbo de um arquivo ausente (ou que não deu para consultar agora)


def change_token(path: str | Path) -> str:
    """Carimbo que muda quando ``path`` muda: ``"<mtime_ns>-<tamanho>"``; ``NO_FILE`` se ausente.

    O tamanho pega a gravação que o mtime sozinho perde (duas gravações no mesmo tique
    de um relógio de resolução grossa). Barato: só um ``stat``, sem abrir o arquivo.
    """
    try:
        st = os.stat(path)
    except OSError:
        return NO_FILE
    return f"{st.st_mtime_ns}-{st.st_size}"
