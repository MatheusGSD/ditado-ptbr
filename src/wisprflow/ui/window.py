"""Janela do Flow PT — carrega o mockup web (offline) numa janela nativa.

A interface (Histórico/Configurações) vive em ``ui/web/index.html``: um arquivo
único, 100% local, sem dependências externas. Aqui apenas o embrulhamos numa
janela nativa via ``pywebview``.

Por que um processo separado (ver ``ui.launch_window``): ``pywebview`` e
``pystray`` disputam a thread principal — no macOS ambos exigem o NSApplication.
Rodar a janela num processo dedicado evita o conflito e mantém a bandeja
responsiva. Este módulo é o ponto de entrada desse processo
(``python -m wisprflow.ui`` ou o script ``wisprflow-ui``).

``webview`` é importado de forma preguiçosa (lazy), dentro das funções, para que
importar este módulo continue barato (segue a convenção de ``config``/``model``).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Janela alvo ~1024×704; o layout do HTML funciona de ~960 a ~1280px.
TITLE = "Flow PT"
WIDTH, HEIGHT = 1024, 704
MIN_WIDTH, MIN_HEIGHT = 960, 640

# Telas que podem ser abertas diretamente (casam com os data-screen do HTML).
SCREENS = ("historico", "config")


def _html_path() -> Path:
    """Caminho absoluto para o index.html, no dev e no build empacotado."""
    if getattr(sys, "frozen", False):
        # PyInstaller extrai os datas em sys._MEIPASS (ver WisprflowLocal.spec,
        # que mapeia o html para "wisprflow/ui/web").
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        bundled = base / "wisprflow" / "ui" / "web" / "index.html"
        if bundled.exists():
            return bundled
    return Path(__file__).resolve().parent / "web" / "index.html"


def open_window(screen: str | None = None) -> None:
    """Cria e exibe a janela. BLOQUEIA até a janela ser fechada.

    Deve rodar na thread principal do processo (exigência do pywebview).
    ``screen`` opcional ("historico"/"config") define a tela inicial — passada
    ao HTML via fragmento da URL (``#config``), lido pelo JS no carregamento.
    """
    import atexit

    import webview  # import pesado — lazy de propósito

    from .. import settings
    from .api import Api

    url = _html_path().as_uri()
    if screen in SCREENS:
        url = f"{url}#{screen}"

    # Marca que há uma janela viva (instância única) e garante a limpeza do lock
    # mesmo em saída abrupta.
    settings.write_window_lock()
    atexit.register(settings.clear_window_lock)

    # A ponte JS↔Python: o HTML chama window.pywebview.api.<metodo>(...).
    api = Api()
    window = webview.create_window(
        TITLE,
        url=url,
        width=WIDTH,
        height=HEIGHT,
        min_size=(MIN_WIDTH, MIN_HEIGHT),
        background_color="#FAF9F6",  # cor papel — evita flash branco na abertura
        js_api=api,
    )
    api.set_window(window)  # permite ao "reusar" minimizar a janela antes de colar
    webview.start()
    settings.clear_window_lock()  # janela fechada


def main(argv: list[str] | None = None) -> None:
    """Entry point do processo da janela (``wisprflow-ui`` / ``python -m wisprflow.ui``)."""
    parser = argparse.ArgumentParser(
        prog="wisprflow-ui",
        description="Abre a janela do Flow PT (Histórico/Configurações).",
    )
    parser.add_argument(
        "--tela",
        choices=SCREENS,
        default=None,
        help="Tela inicial a exibir (padrão: Histórico).",
    )
    args = parser.parse_args(argv)
    open_window(args.tela)


if __name__ == "__main__":
    main()
