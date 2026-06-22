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

from wisprflow.platform.hotkey import _resolve, is_valid_hotkey  # noqa: E402


def test_right_alt_aceita_altgr():
    """Regressão: em ABNT2/PT o Alt direito físico vira AltGr (`alt_gr`).

    Se "right alt" só casasse com `alt_r`, segurar a tecla não dispararia a
    gravação em teclados brasileiros. Tem que aceitar os dois.
    """
    (comp,) = _resolve("right alt")  # uma única componente
    assert kb.Key.alt_r in comp
    assert kb.Key.alt_gr in comp


def test_alt_generico_inclui_altgr():
    (comp,) = _resolve("alt")
    assert kb.Key.alt_gr in comp


def test_right_ctrl_inalterado():
    # _resolve agora devolve a LISTA de componentes (uma por tecla do acorde).
    assert _resolve("right ctrl") == [(kb.Key.ctrl_r,)]


def test_combo_modificadores_vira_uma_componente_por_tecla():
    """ "left ctrl + left shift" → duas componentes, todas exigidas juntas."""
    assert _resolve("left ctrl + left shift") == [(kb.Key.ctrl_l,), (kb.Key.shift_l,)]


def test_is_valid_hotkey_aceita_combo_de_modificadores():
    assert is_valid_hotkey("ctrl + shift")
    assert is_valid_hotkey("left shift + left alt")
    # Combinação SÓ vale com modificadores: nada que insira texto/ação entra no acorde.
    assert not is_valid_hotkey("ctrl + a")  # 'a' não é modificador
    assert not is_valid_hotkey("f1 + f2")  # F-keys valem sozinhas, não combinam
