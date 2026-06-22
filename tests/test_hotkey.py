"""Testes do mapa de teclas push-to-talk.

Estes precisam do pynput (e do seu backend de teclado), então são pulados em
ambientes sem ele — p.ex. CI headless no Linux sem X. Na máquina do usuário
(Windows/macOS) rodam normalmente. Mantém a convenção do repo: nada de modelo,
áudio ou abertura de listener real — só inspeção do mapa de resolução.
"""

import pytest

# Importar o backend de teclado seleciona a plataforma; pula onde não há display.
# exc_type=ImportError: desde o pytest 8.2 o importorskip só pula ModuleNotFoundError
# do módulo pedido — sem isso, o "this platform is not supported" do pynput em Linux
# headless (sem X) seria RE-LEVANTADO como erro de coleta em vez de virar skip.
pytest.importorskip("pynput.keyboard", exc_type=ImportError)

from pynput import keyboard as kb  # noqa: E402

from wisprflow.platform.hotkey import _resolve  # noqa: E402


def test_right_alt_aceita_altgr():
    """Regressão: em ABNT2/PT o Alt direito físico vira AltGr (`alt_gr`).

    Se "right alt" só casasse com `alt_r`, segurar a tecla não dispararia a
    gravação em teclados brasileiros. Tem que aceitar os dois.
    """
    alvos = _resolve("right alt")
    assert kb.Key.alt_r in alvos
    assert kb.Key.alt_gr in alvos


def test_alt_generico_inclui_altgr():
    alvos = _resolve("alt")
    assert kb.Key.alt_gr in alvos


def test_right_ctrl_inalterado():
    assert _resolve("right ctrl") == (kb.Key.ctrl_r,)
