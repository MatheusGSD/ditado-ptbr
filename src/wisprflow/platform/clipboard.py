"""Injeção de teclado multiplataforma: colar texto e enviar desfazer.

``paste_text`` salva o clipboard atual, copia o texto, simula o atalho de colar
(Cmd+V no macOS, Ctrl+V no Windows/Linux) e restaura o clipboard anterior — para
não atrapalhar o que o usuário tinha copiado. ``send_undo`` envia o atalho de
desfazer (comando de voz "apaga isso"/"desfazer"). ``copy_text`` só copia: é o
último recurso quando nem a colagem nem o histórico funcionaram.

No Linux, ``pyperclip`` requer ``xclip`` ou ``xsel`` instalado.
"""

from __future__ import annotations

import sys
import time

_IS_MACOS = sys.platform == "darwin"


def _same_text(a: str, b: str) -> bool:
    """Igualdade tolerante ao CRLF que alguns clipboards devolvem no lugar de ``\\n``."""
    return a.replace("\r\n", "\n") == b.replace("\r\n", "\n")


def _restore(pyperclip, ours: str, previous: str) -> None:
    """Devolve o clipboard anterior — só se ele ainda contém o nosso texto.

    Se o usuário copiou outra coisa durante a colagem, a cópia nova fica.
    """
    try:
        if _same_text(pyperclip.paste(), ours):
            pyperclip.copy(previous)
    except Exception:
        pass


def paste_text(text: str, *, copy_delay: float = 0.05, restore_delay: float = 0.15) -> None:
    """Cola ``text`` na janela em foco e restaura o clipboard anterior.

    Levanta se não conseguir copiar ou enviar o atalho — quem chama registra a falha
    (o app marca a entrega como ``failed``). O clipboard anterior volta nos dois
    caminhos, sem sobrescrever uma cópia feita pelo usuário no meio da operação.
    """
    import pyperclip

    try:
        previous = pyperclip.paste()
    except Exception:
        previous = ""

    pyperclip.copy(text)
    try:
        time.sleep(copy_delay)  # aguarda o clipboard ficar disponível
        from pynput.keyboard import Controller, Key

        controller = Controller()
        modifier = Key.cmd if _IS_MACOS else Key.ctrl
        with controller.pressed(modifier):
            controller.press("v")
            controller.release("v")
        time.sleep(restore_delay)  # aguarda o paste antes de restaurar
    finally:
        _restore(pyperclip, text, previous)


def copy_text(text: str) -> bool:
    """Copia ``text`` para a área de transferência; ``False`` se não conseguir."""
    try:
        import pyperclip

        pyperclip.copy(text)
        return True
    except Exception:
        return False


def send_undo() -> None:
    """Envia Ctrl+Z (Cmd+Z no macOS) ao app em foco — comando de voz "desfazer".

    Sem sleeps: ao contrário do paste, não há clipboard a esperar. Se o app em
    foco não tem nada a desfazer, é um no-op inofensivo.
    """
    from pynput.keyboard import Controller, Key

    controller = Controller()
    modifier = Key.cmd if _IS_MACOS else Key.ctrl
    with controller.pressed(modifier):
        controller.press("z")
        controller.release("z")
