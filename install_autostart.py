"""Instala ou remove o Wisprflow da inicialização automática do Windows.

Uso:
    python install_autostart.py           # instala
    python install_autostart.py --remove  # remove
"""

import argparse
import subprocess
import sys
from pathlib import Path

TASK_NAME = "WisprflowLocal"
PROJECT_DIR = Path(__file__).parent.resolve()
LAUNCHER_BAT = PROJECT_DIR / "launch_wisprflow.bat"


def _create_launcher():
    """Cria um .bat que garante o diretório correto antes de iniciar."""
    LAUNCHER_BAT.write_text(
        f'@echo off\r\n'
        f'cd /d "{PROJECT_DIR}"\r\n'
        f'"{sys.executable}" "{PROJECT_DIR / "wisprflow_local.py"}"\r\n',
        encoding="utf-8",
    )
    print(f"Launcher criado: {LAUNCHER_BAT}")


def install():
    _create_launcher()

    # schtasks cria tarefa que roda ao logon com privilégios de Administrador
    # /rl highest = sem prompt UAC, roda elevado automaticamente
    cmd = [
        "schtasks", "/create",
        "/tn", TASK_NAME,
        "/tr", f'"{LAUNCHER_BAT}"',
        "/sc", "onlogon",
        "/rl", "highest",
        "/f",
    ]

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode == 0:
        print(f"\nWisprflow instalado na inicialização do Windows.")
        print(f"Tarefa agendada: '{TASK_NAME}'")
        print("Na próxima vez que você fizer login, o Wisprflow já inicia automaticamente.")
        print("\nPara remover: python install_autostart.py --remove")
    else:
        print(f"Erro ao criar tarefa:\n{result.stderr}")
        print("\nTente executar este script como Administrador.")
        sys.exit(1)


def remove():
    cmd = ["schtasks", "/delete", "/tn", TASK_NAME, "/f"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode == 0:
        print(f"Tarefa '{TASK_NAME}' removida da inicialização.")
        if LAUNCHER_BAT.exists():
            LAUNCHER_BAT.unlink()
            print(f"Launcher removido: {LAUNCHER_BAT}")
    else:
        print(f"Tarefa não encontrada ou erro: {result.stderr}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Autostart do Wisprflow")
    parser.add_argument("--remove", action="store_true", help="Remove da inicialização")
    args = parser.parse_args()

    if args.remove:
        remove()
    else:
        install()
