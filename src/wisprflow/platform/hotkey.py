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


# Modificadores que PODEM ser combinados num acorde (ex.: "ctrl + shift"). São as
# teclas que não inserem texto enquanto seguradas — por isso são as únicas que
# fazem sentido num push-to-talk por combinação. Teclas seguras de uma só (F1–F12,
# caps/tab/space) valem sozinhas, mas não entram em combinação.
MODIFIER_NAMES: frozenset[str] = frozenset(
    {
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
    }
)


def _split_hotkey(name: str) -> list[str]:
    """Quebra "ctrl + shift" em ["ctrl", "shift"] (normalizado: minúsculo, sem espaços)."""
    return [p.strip() for p in (name or "").lower().split("+") if p.strip()]


def is_valid_hotkey(name: str) -> bool:
    """True se ``name`` é um atalho de push-to-talk válido.

    Aceita (a) uma tecla única — um nome de ``KEY_NAMES`` ou um único caractere — ou
    (b) uma COMBINAÇÃO de modificadores (ex.: "ctrl + shift"). Combinações só valem
    com modificadores (Ctrl/Shift/Alt): teclas que inserem texto não entram num
    acorde. Espelha o que ``_resolve`` consegue montar, sem importar pynput — seguro
    para validar a escolha do usuário no processo da janela.
    """
    parts = _split_hotkey(name)
    if not parts:
        return False
    for p in parts:
        if p not in KEY_NAMES and len(p) != 1:
            return False
    if len(parts) > 1 and not all(p in MODIFIER_NAMES for p in parts):
        return False
    return True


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


def _resolve_component(name: str) -> tuple:
    """Resolve UMA componente do atalho na tupla de teclas pynput aceitáveis."""
    from pynput import keyboard as kb

    key_map = _build_key_map()
    if name in key_map:
        return key_map[name]
    if len(name) == 1:
        return (kb.KeyCode.from_char(name),)
    raise ValueError(
        f"Hotkey não reconhecida: {name!r}. Use nomes como 'right ctrl', 'shift', 'f9', "
        "um único caractere, ou uma combinação de modificadores (ex.: 'ctrl + shift')."
    )


def _resolve(name: str) -> list[tuple]:
    """Converte o atalho na lista de componentes (cada uma = tupla de teclas pynput).

    Uma tecla única vira uma lista de um elemento; uma combinação ("ctrl + shift")
    vira uma componente por modificador. O ``HotkeyListener`` exige TODAS as
    componentes pressionadas ao mesmo tempo.
    """
    parts = _split_hotkey(name)
    if not parts:
        raise ValueError("Hotkey vazia.")
    return [_resolve_component(p) for p in parts]


class HotkeyListener:
    """Dispara callbacks ao pressionar/soltar uma tecla (ou combinação) de push-to-talk.

    Suporta uma tecla única OU uma combinação de modificadores (ex.: "ctrl + shift"):
    a gravação começa quando TODAS as componentes estão pressionadas e termina quando
    qualquer uma é solta. O estado por componente é casado por identidade de tecla do
    pynput (``key in tupla``, via ``==`` — sem hashing, igual ao código original), o
    que é robusto inclusive em ABNT2. Um guarda de borda (``_active``) ignora o
    auto-repeat do teclado, garantindo um único ``on_press`` por acionamento.
    """

    def __init__(self, hotkey: str, on_press: Callable[[], None], on_release: Callable[[], None]):
        self._hotkey = hotkey
        self._on_press = on_press
        self._on_release = on_release
        self._components: list[tuple] = []
        self._down: list[bool] = []  # paralelo a _components: cada componente está pressionada?
        self._active = False
        self._listener = None

    def start(self) -> None:
        from pynput import keyboard as kb

        self._components = _resolve(self._hotkey)
        self._down = [False] * len(self._components)
        self._active = False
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
        for i, comp in enumerate(self._components):
            if key in comp:
                self._down[i] = True
        # Borda de subida: todas as componentes pressionadas e ainda não estava ativo.
        # (Auto-repeat reentra aqui com _active já True → não re-dispara.)
        if not self._active and all(self._down):
            self._active = True
            self._on_press()

    def _handle_release(self, key) -> None:
        for i, comp in enumerate(self._components):
            if key in comp:
                self._down[i] = False
        # Borda de descida: estava gravando e a combinação foi quebrada.
        if self._active and not all(self._down):
            self._active = False
            self._on_release()
