"""Instala/remove o Wisprflow da inicialização automática do sistema.

Multiplataforma:
  - Windows: tarefa agendada (schtasks) que roda no logon, elevada.
  - macOS: LaunchAgent em ~/Library/LaunchAgents.
  - Linux: entrada XDG autostart em ~/.config/autostart.

Uso:
    wisprflow-autostart            # instala
    wisprflow-autostart --remove   # remove
"""

from __future__ import annotations

import argparse
import plistlib
import subprocess
import sys
from pathlib import Path

APP_NAME = "WisprflowLocal"
LABEL = "com.wisprflow.local"


def _launch_argv() -> list[str]:
    """Comando que inicia o app (preserva o diretório de trabalho atual).

    ``--sem-janela``: no logon o app sobe quieto na bandeja — a janela abrindo
    a cada boot seria intrusiva. O início manual (atalho) é que abre a janela.
    """
    return [sys.executable, "-m", "wisprflow", "--sem-janela"]


# ---------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------


def _windows_launcher() -> Path:
    """Cria um .bat que entra no diretório atual antes de iniciar o app."""
    bat = Path.home() / "wisprflow_launch.bat"
    workdir = Path.cwd()
    argv = _launch_argv()
    args = " ".join(argv[1:])
    bat.write_text(
        f'@echo off\r\ncd /d "{workdir}"\r\n"{argv[0]}" {args}\r\n',
        encoding="utf-8",
    )
    return bat


def _install_windows() -> None:
    bat = _windows_launcher()
    cmd = [
        "schtasks",
        "/create",
        "/tn",
        APP_NAME,
        "/tr",
        f'"{bat}"',
        "/sc",
        "onlogon",
        "/rl",
        "highest",  # roda elevado, sem prompt UAC
        "/f",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"Erro ao criar tarefa:\n{result.stderr}")
        print("Tente executar como Administrador.")
        sys.exit(1)
    print(f"Wisprflow instalado na inicialização (tarefa '{APP_NAME}').")
    print(f"Launcher: {bat}")


def _remove_windows() -> None:
    result = subprocess.run(
        ["schtasks", "/delete", "/tn", APP_NAME, "/f"],
        capture_output=True,
        text=True,
    )
    if result.returncode == 0:
        print(f"Tarefa '{APP_NAME}' removida.")
    else:
        print(f"Tarefa não encontrada ou erro: {result.stderr}")
    bat = Path.home() / "wisprflow_launch.bat"
    if bat.exists():
        bat.unlink()


# ---------------------------------------------------------------------------
# macOS
# ---------------------------------------------------------------------------


def _macos_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _install_macos() -> None:
    plist_path = _macos_plist_path()
    plist_path.parent.mkdir(parents=True, exist_ok=True)
    plist = {
        "Label": LABEL,
        "ProgramArguments": _launch_argv(),
        "RunAtLoad": True,
        "WorkingDirectory": str(Path.cwd()),
    }
    with open(plist_path, "wb") as fh:
        plistlib.dump(plist, fh)
    subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
    subprocess.run(["launchctl", "load", str(plist_path)], capture_output=True)
    print(f"LaunchAgent instalado: {plist_path}")
    print("Conceda permissão de Acessibilidade ao Python em Ajustes do Sistema.")


def _remove_macos() -> None:
    plist_path = _macos_plist_path()
    subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
    if plist_path.exists():
        plist_path.unlink()
        print(f"LaunchAgent removido: {plist_path}")
    else:
        print("LaunchAgent não encontrado.")


# ---------------------------------------------------------------------------
# Linux (XDG autostart)
# ---------------------------------------------------------------------------


def _linux_desktop_path() -> Path:
    return Path.home() / ".config" / "autostart" / f"{APP_NAME}.desktop"


def _install_linux() -> None:
    desktop = _linux_desktop_path()
    desktop.parent.mkdir(parents=True, exist_ok=True)
    exec_cmd = " ".join(_launch_argv())
    desktop.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_NAME}\n"
        f"Exec={exec_cmd}\n"
        f"Path={Path.cwd()}\n"
        "X-GNOME-Autostart-enabled=true\n",
        encoding="utf-8",
    )
    print(f"Autostart instalado: {desktop}")


def _remove_linux() -> None:
    desktop = _linux_desktop_path()
    if desktop.exists():
        desktop.unlink()
        print(f"Autostart removido: {desktop}")
    else:
        print("Entrada de autostart não encontrada.")


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------


def is_installed() -> bool:
    """Detecta se o autostart está instalado, por SO (não levanta nem sai)."""
    try:
        if sys.platform.startswith("win"):
            result = subprocess.run(
                ["schtasks", "/query", "/tn", APP_NAME],
                capture_output=True,
                text=True,
            )
            return result.returncode == 0
        if sys.platform == "darwin":
            return _macos_plist_path().exists()
        return _linux_desktop_path().exists()
    except Exception:
        return False


def install() -> None:
    if sys.platform.startswith("win"):
        _install_windows()
    elif sys.platform == "darwin":
        _install_macos()
    else:
        _install_linux()


def remove() -> None:
    if sys.platform.startswith("win"):
        _remove_windows()
    elif sys.platform == "darwin":
        _remove_macos()
    else:
        _remove_linux()


def main() -> None:
    parser = argparse.ArgumentParser(description="Autostart do Wisprflow")
    parser.add_argument("--remove", action="store_true", help="Remove da inicialização")
    args = parser.parse_args()
    remove() if args.remove else install()


if __name__ == "__main__":
    main()
