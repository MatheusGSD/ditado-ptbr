"""Injeção de texto multiplataforma via clipboard + atalho de colar.

Salva o clipboard atual, copia o texto, simula o atalho de colar (Cmd+V no
macOS, Ctrl+V no Windows/Linux) e restaura o clipboard anterior — para não
atrapalhar o que o usuário tinha copiado.

No Linux, ``pyperclip`` requer ``xclip`` ou ``xsel`` instalado.
"""

from __future__ import annotations

import sys
import time

_IS_MACOS = sys.platform == "darwin"


def paste_text(text: str, *, copy_delay: float = 0.05, restore_delay: float = 0.15) -> None:
    """Cola ``text`` na janela em foco e restaura o clipboard anterior."""
    import pyperclip
    from pynput.keyboard import Controller, Key

    try:
        previous = pyperclip.paste()
    except Exception:
        previous = ""

    pyperclip.copy(text)
    time.sleep(copy_delay)  # aguarda o clipboard ficar disponível

    controller = Controller()
    modifier = Key.cmd if _IS_MACOS else Key.ctrl
    with controller.pressed(modifier):
        controller.press("v")
        controller.release("v")

    time.sleep(restore_delay)  # aguarda o paste antes de restaurar
    try:
        pyperclip.copy(previous)
    except Exception:
        pass
