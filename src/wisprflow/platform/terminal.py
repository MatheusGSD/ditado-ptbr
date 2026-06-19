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
        # cmd /k mantém a janela aberta após o término. Passamos a linha de comando
        # como string ÚNICA (não lista) e a envolvemos em aspas: o cmd remove o par
        # externo e preserva as aspas internas do caminho do programa. Sem isso,
        # caminhos com espaço (ex.: C:\Program Files\...) quebram o parsing do cmd.
        command = subprocess.list2cmdline(argv)
        subprocess.Popen(
            f'cmd /k "{command}"',
            creationflags=subprocess.CREATE_NEW_CONSOLE,  # type: ignore[attr-defined]
        )
        return

    shell_cmd = " ".join(shlex.quote(a) for a in argv)

    if sys.platform == "darwin":
        escaped = shell_cmd.replace("\\", "\\\\").replace('"', '\\"')
        script = f'tell application "Terminal" to do script "{escaped}"'
        subprocess.Popen(["osascript", "-e", script])
        return

    # Linux: tenta os emuladores de terminal mais comuns. A forma de invocar o
    # comando varia por emulador.
    inner = f"{shell_cmd}; exec ${{SHELL:-bash}}"  # mantém a janela aberta
    for term in _LINUX_TERMINALS:
        if not shutil.which(term):
            continue
        if term in ("gnome-terminal", "x-terminal-emulator"):
            # gnome-terminal moderno depreciou -e em favor de "--";
            # x-terminal-emulator costuma ser symlink p/ gnome-terminal (Debian/Ubuntu).
            cmd = [term, "--", "bash", "-lc", inner]
        elif term == "xfce4-terminal":
            # xfce4-terminal -e espera UMA string de shell pronta.
            cmd = [term, "-e", f"bash -lc {shlex.quote(inner)}"]
        else:
            # xterm / konsole: -e recebe programa + args como tokens separados (execvp).
            cmd = [term, "-e", "bash", "-lc", inner]
        subprocess.Popen(cmd)
        return

    # Fallback: roda sem terminal dedicado (saída pode se perder).
    subprocess.Popen(argv)
