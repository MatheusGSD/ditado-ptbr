"""Abre uma nova janela de terminal executando um comando.

Usado pelo menu da bandeja para iniciar scripts interativos (a sessão de
leitura precisa de stdin). Cada SO tem seu mecanismo:
  - Windows: ``cmd /k`` numa nova console
  - macOS: AppleScript abrindo o Terminal.app
  - Linux: o primeiro emulador de terminal disponível
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
import sys
from collections.abc import Sequence

_LINUX_TERMINALS = ("x-terminal-emulator", "gnome-terminal", "konsole", "xfce4-terminal", "xterm")


def open_terminal(argv: Sequence[str]) -> None:
    """Abre um terminal rodando ``argv`` (lista de programa + argumentos)."""
    argv = list(argv)

    if sys.platform.startswith("win"):
        # cmd /k mantém a janela aberta após o término do comando.
        command = subprocess.list2cmdline(argv)
        subprocess.Popen(
            ["cmd", "/k", command],
            creationflags=subprocess.CREATE_NEW_CONSOLE,  # type: ignore[attr-defined]
        )
        return

    shell_cmd = " ".join(shlex.quote(a) for a in argv)

    if sys.platform == "darwin":
        escaped = shell_cmd.replace("\\", "\\\\").replace('"', '\\"')
        script = f'tell application "Terminal" to do script "{escaped}"'
        subprocess.Popen(["osascript", "-e", script])
        return

    # Linux: tenta os emuladores de terminal mais comuns.
    inner = f"{shell_cmd}; exec ${{SHELL:-bash}}"  # mantém a janela aberta
    for term in _LINUX_TERMINALS:
        if shutil.which(term):
            if term == "gnome-terminal":
                subprocess.Popen([term, "--", "bash", "-lc", inner])
            else:
                subprocess.Popen([term, "-e", f"bash -lc {shlex.quote(inner)}"])
            return

    # Fallback: roda sem terminal dedicado (saída pode se perder).
    subprocess.Popen(argv)
