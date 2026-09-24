"""Camada de integração com o sistema operacional.

Isola tudo que é específico de plataforma — atalho global, colar texto, abrir
terminal e arquivo de log — atrás de uma API única. O SO é detectado por
``sys.platform`` (este pacote nunca importa o módulo stdlib ``platform``, então
não há conflito de nomes).
"""

import sys

from .clipboard import copy_text, paste_text, send_undo
from .hotkey import HotkeyListener
from .indicator import RecordingIndicator
from .logfile import setup_logging
from .terminal import open_terminal
from .widget import IndicatorAdapter, OrbWidget

IS_WINDOWS = sys.platform.startswith("win")
IS_MACOS = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

__all__ = [
    "IS_WINDOWS",
    "IS_MACOS",
    "IS_LINUX",
    "copy_text",
    "paste_text",
    "send_undo",
    "HotkeyListener",
    "RecordingIndicator",
    "OrbWidget",
    "IndicatorAdapter",
    "open_terminal",
    "setup_logging",
]
