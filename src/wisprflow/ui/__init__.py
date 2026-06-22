"""Interface gráfica do Flow PT (janela nativa que carrega o mockup web).

Este pacote tem dois lados:

* ``launch_window`` (aqui) — chamado pela bandeja para ABRIR a janela. Usa só a
  stdlib (subprocess) e NÃO importa ``pywebview``, então o app de ditado segue
  leve e o import deste módulo continua barato.
* ``ui.window`` — o processo da janela em si, que importa ``pywebview``.

A janela roda num processo separado de propósito: ``pywebview`` e ``pystray``
disputam a thread principal (no macOS ambos exigem o NSApplication). Um processo
dedicado evita o conflito e mantém a bandeja responsiva.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys

__all__ = ["launch_window"]

logger = logging.getLogger(__name__)

# Flags do Windows (constantes de subprocess nem sempre existem fora do Windows).
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CREATE_NO_WINDOW = 0x08000000  # não pisca um console ao abrir a janela


def launch_window(screen: str | None = None) -> None:
    """Abre a janela do Flow PT num processo separado (não bloqueia a bandeja).

    ``screen`` opcional ("historico"/"config") escolhe a tela inicial.
    """
    from .. import settings

    # Instância única: se já há uma janela aberta, em vez de abrir outra, manda a
    # existente trocar de tela e vir à frente (ela lê o comando por polling).
    if settings.window_is_open():
        settings.write_window_command(screen)
        return

    extra = ["--tela", screen] if screen else []

    if getattr(sys, "frozen", False):
        # Build empacotado: re-executa o próprio binário em modo janela. O
        # app.main() intercepta "--janela" e abre a janela em vez da bandeja.
        cmd = [sys.executable, "--janela", *extra]
    else:
        # Dev (instalação via pip): roda o módulo da janela com o mesmo Python.
        cmd = [sys.executable, "-m", "wisprflow.ui", *extra]

    # DATA_DIR é resolvido por processo a partir do cwd (config._resolve_data_dir):
    # ./dataset se existir, senão a pasta do usuário no SO. A bandeja e a janela são
    # processos distintos e podem ter cwds diferentes — lançada pelo atalho elevado
    # ou pelo autostart, a bandeja roda fora do repo (cwd = System32), então herdar
    # o cwd não basta. Fixamos o DATA_DIR JÁ RESOLVIDO da bandeja no ambiente do
    # filho para que a janela leia exatamente o mesmo histórico que a bandeja grava.
    from .. import config

    child_env = {**os.environ, "WISPRFLOW_DATA_DIR": str(config.DATA_DIR)}

    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "env": child_env,
    }
    if os.name == "nt":
        kwargs["creationflags"] = _CREATE_NEW_PROCESS_GROUP | _CREATE_NO_WINDOW
    else:
        # POSIX: desacopla do processo da bandeja (não vira zumbi se a bandeja sair).
        kwargs["start_new_session"] = True

    try:
        proc = subprocess.Popen(cmd, **kwargs)  # noqa: S603 — argv montado internamente
    except Exception:
        logger.exception("Falha ao abrir a janela do Flow PT")
        return

    # Grava o lock já com o PID do filho (a janela só o gravaria após subir o
    # pywebview); fecha a janela do TOCTOU entre dois cliques rápidos na bandeja.
    pid = getattr(proc, "pid", None)
    if pid:
        settings.write_window_lock(pid)
