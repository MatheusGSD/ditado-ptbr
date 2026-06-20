"""Atalho global push-to-talk, multiplataforma, via pynput.

Substitui o ``keyboard.on_press_key/on_release_key`` (que só funciona bem no
Windows). ``pynput`` funciona em Windows, macOS e Linux (X11). No macOS exige
permissão de Acessibilidade/Input Monitoring; no Linux/Wayland o suporte é
limitado (use X11).

``pynput`` é importado de forma preguiçosa para que importar este módulo não
exija um servidor gráfico (importante para CI headless e ``python -m``).
"""

from __future__ import annotations

from collections.abc import Callable

# Nomes amigáveis aceitos como tecla de push-to-talk (devem casar com as chaves
# de _build_key_map). Mantido como constante PURA (sem pynput) para que a janela
# de Configurações valide um atalho sem importar pynput nem abrir um listener.
KEY_NAMES: tuple[str, ...] = (
    "right ctrl",
    "left ctrl",
    "ctrl",
    "right shift",
    "left shift",
    "shift",
    "right alt",
    "left alt",
    "alt",
    "alt gr",
    "caps lock",
    "tab",
    "space",
    *(f"f{i}" for i in range(1, 13)),
)


def is_valid_hotkey(name: str) -> bool:
    """True se ``name`` é uma tecla única válida para push-to-talk.

    Aceita os nomes amigáveis de ``KEY_NAMES`` ou um único caractere. Espelha o
    que ``_resolve`` consegue resolver, mas sem importar pynput — seguro para
    validar a escolha do usuário no processo da janela.
    """
    name = (name or "").strip().lower()
    return name in KEY_NAMES or len(name) == 1


def _build_key_map():
    """Mapeia nomes amigáveis de tecla → tupla de teclas pynput aceitáveis."""
    from pynput import keyboard as kb

    key_map: dict[str, tuple] = {
        "right ctrl": (kb.Key.ctrl_r,),
        "left ctrl": (kb.Key.ctrl_l,),
        "ctrl": (kb.Key.ctrl, kb.Key.ctrl_l, kb.Key.ctrl_r),
        "right shift": (kb.Key.shift_r,),
        "left shift": (kb.Key.shift_l,),
        "shift": (kb.Key.shift, kb.Key.shift_l, kb.Key.shift_r),
        # AltGr: em teclados PT-BR (ABNT2) a tecla física "Alt direito" é AltGr,
        # e o Windows/pynput a reporta como `alt_gr` (+ um Ctrl esquerdo fantasma),
        # NÃO como `alt_r`. Aceitar os dois faz o "right alt" funcionar em ambos os
        # layouts (US reporta alt_r; ABNT2 reporta alt_gr para a mesma tecla).
        "right alt": (kb.Key.alt_r, kb.Key.alt_gr),
        "left alt": (kb.Key.alt_l,),
        "alt": (kb.Key.alt, kb.Key.alt_l, kb.Key.alt_r, kb.Key.alt_gr),
        "alt gr": (kb.Key.alt_gr,),
        "caps lock": (kb.Key.caps_lock,),
        "tab": (kb.Key.tab,),
        "space": (kb.Key.space,),
    }
    for i in range(1, 13):
        key_map[f"f{i}"] = (getattr(kb.Key, f"f{i}"),)
    return key_map


def _resolve(name: str) -> tuple:
    """Converte a string de atalho na tupla de teclas pynput correspondentes."""
    from pynput import keyboard as kb

    name = name.strip().lower()
    key_map = _build_key_map()
    if name in key_map:
        return key_map[name]
    if len(name) == 1:
        return (kb.KeyCode.from_char(name),)
    raise ValueError(
        f"Hotkey não reconhecida: {name!r}. Use nomes como 'right ctrl', 'shift', 'f9' "
        "ou um único caractere."
    )


class HotkeyListener:
    """Dispara callbacks ao pressionar/soltar uma tecla específica (push-to-talk).

    Um guarda interno ignora o auto-repeat do teclado (eventos repetidos de
    pressionar enquanto a tecla é mantida), garantindo um único ``on_press`` por
    pressionamento.
    """

    def __init__(self, hotkey: str, on_press: Callable[[], None], on_release: Callable[[], None]):
        self._hotkey = hotkey
        self._on_press = on_press
        self._on_release = on_release
        self._targets: tuple = ()
        self._down = False
        self._listener = None

    def start(self) -> None:
        from pynput import keyboard as kb

        self._targets = _resolve(self._hotkey)
        self._listener = kb.Listener(
            on_press=self._handle_press,
            on_release=self._handle_release,
        )
        self._listener.start()

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None

    def _handle_press(self, key) -> None:
        if key in self._targets and not self._down:
            self._down = True
            self._on_press()

    def _handle_release(self, key) -> None:
        if key in self._targets and self._down:
            self._down = False
            self._on_release()
