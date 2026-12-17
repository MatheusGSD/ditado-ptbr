"""Instala/remove o Wisprflow da inicialização automática do sistema.

Multiplataforma:
  - Windows: atalho na pasta Inicializar do usuário, sem elevação. Com ``--admin``, uma
    tarefa agendada elevada, para quem dita em janelas abertas como Administrador.
  - macOS: LaunchAgent em ~/Library/LaunchAgents.
  - Linux: entrada XDG autostart em ~/.config/autostart.

Uso:
    wisprflow-autostart            # instala
    wisprflow-autostart --admin    # Windows: inicia elevado (num terminal de Administrador)
    wisprflow-autostart --remove   # remove
"""

from __future__ import annotations

import argparse
import plistlib
import subprocess
import sys
from pathlib import Path

from . import launcher

APP_NAME = "WisprflowLocal"
LABEL = "com.wisprflow.local"


class AutostartError(RuntimeError):
    """Falha com mensagem pronta para o usuário (terminal e janela)."""


def _launch_argv() -> list[str]:
    """Comando que inicia o app (preserva o diretório de trabalho atual).

    ``--sem-janela``: no logon o app sobe quieto na bandeja — a janela abrindo
    a cada boot seria intrusiva. O início manual (atalho) é que abre a janela.
    """
    return [sys.executable, "-m", "wisprflow", "--sem-janela"]


# ---------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------
# Dois formatos: o atalho na pasta Inicializar (padrão, sem elevação) e a tarefa agendada
# elevada (``--admin``). Até a 0.3.0 só existia a tarefa, que rodava um .bat na pasta do
# usuário; instalar e remover limpam o que sobrou dela.

_WIN_ARGS = " ".join(_launch_argv()[1:])  # o interpretador é o launcher.pythonw()

# Executa o Python direto, sem .bat no meio. Os padrões das tarefas agendadas não servem a
# um app de ditado: encerram em 72 h, não iniciam na bateria e rodam abaixo da prioridade
# normal (7), o que faz o app esperar por CPU com a máquina ocupada (4 = normal).
_PS_REGISTER_TASK = r"""
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$task = @{
    TaskName  = $env:WF_TASK
    Action    = New-ScheduledTaskAction -Execute $env:WF_TARGET -Argument $env:WF_ARGS `
        -WorkingDirectory $env:WF_WORKDIR
    Trigger   = New-ScheduledTaskTrigger -AtLogOn -User $user
    Principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
    Settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -Priority 4
}
Register-ScheduledTask @task -Force | Out-Null
"""

# Só o schtasks do sistema, por caminho absoluto, recebe a elevação.
_PS_DELETE_TASK_ELEVATED = r"""
$exe = Join-Path ([Environment]::SystemDirectory) 'schtasks.exe'
Start-Process $exe -ArgumentList '/delete', '/tn', $env:WF_TASK, '/f' -Verb RunAs `
    -WindowStyle Hidden -Wait
"""


def _schtasks(*args: str) -> bool:
    result = subprocess.run(
        ["schtasks", *args], capture_output=True, creationflags=launcher.NO_WINDOW
    )
    return result.returncode == 0


def _task_exists() -> bool:
    return _schtasks("/query", "/tn", APP_NAME)


def _legacy_bat() -> Path:
    return Path.home() / "wisprflow_launch.bat"


def _remove_startup_shortcut() -> bool:
    lnk = launcher.shortcut_path("Startup")
    if lnk is None or not lnk.exists():
        return False
    lnk.unlink()
    print(f"Atalho removido: {lnk}")
    return True


def _remove_task() -> bool:
    """Remove a tarefa agendada, se houver. Levanta ``AutostartError`` se ela resistir.

    Uma tarefa criada como Administrador a conta comum só consegue ler; para apagá-la o
    Windows precisa pedir a elevação (UAC). Ela não pode só ser ignorada: continuaria
    executando, elevado, um .bat que qualquer programa do usuário pode trocar.
    """
    if not _task_exists():
        return False
    if not _schtasks("/delete", "/tn", APP_NAME, "/f"):
        print("A tarefa foi criada como Administrador: aceite o pedido do Windows para removê-la.")
        launcher.powershell(_PS_DELETE_TASK_ELEVATED, {"WF_TASK": APP_NAME})
    if _task_exists():
        raise AutostartError(
            "A inicialização elevada não foi removida. Tente de novo e aceite o pedido de "
            "Administrador do Windows."
        )
    print(f"Tarefa '{APP_NAME}' removida.")
    return True


def _install_windows(admin: bool) -> None:
    if admin:
        _install_windows_task()
        _remove_startup_shortcut()  # os dois juntos iniciariam o app duas vezes
    else:
        _remove_task()  # antes do atalho: se falhar, nada mudou
        created = launcher.create_shortcut("Startup", args=_WIN_ARGS)
        if created is None:
            raise AutostartError("Não foi possível criar o atalho na pasta Inicializar.")
        print(f"Wisprflow instalado na inicialização: {created[0]}")
    _legacy_bat().unlink(missing_ok=True)


def _install_windows_task() -> None:
    env = {
        "WF_TASK": APP_NAME,
        "WF_TARGET": launcher.pythonw(),
        "WF_ARGS": _WIN_ARGS,
        "WF_WORKDIR": str(Path.cwd()),
    }
    result = launcher.powershell(_PS_REGISTER_TASK, env)
    if result.returncode != 0:
        print(result.stderr.strip().partition("\n")[0])  # o resto é rastro do PowerShell
        raise AutostartError(
            "Não foi possível criar a tarefa elevada. Rode o comando num terminal aberto como "
            "Administrador, ou sem --admin."
        )
    print(f"Wisprflow instalado na inicialização, como Administrador (tarefa '{APP_NAME}').")
    print(
        "Atenção: a tarefa roda arquivos que a sua conta pode alterar. Outro programa seu "
        "poderia trocá-los e ganhar elevação no próximo logon."
    )


def _remove_windows() -> None:
    removed = _remove_startup_shortcut()
    removed = _remove_task() or removed
    _legacy_bat().unlink(missing_ok=True)
    if not removed:
        print("Autostart não encontrado.")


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
            lnk = launcher.shortcut_path("Startup")
            return bool(lnk and lnk.exists()) or _task_exists()
        if sys.platform == "darwin":
            return _macos_plist_path().exists()
        return _linux_desktop_path().exists()
    except Exception:
        return False


def install(admin: bool = False) -> None:
    """Instala o autostart. ``admin`` só tem efeito no Windows (tarefa elevada)."""
    if sys.platform.startswith("win"):
        _install_windows(admin)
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
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--remove", action="store_true", help="Remove da inicialização")
    group.add_argument(
        "--admin",
        action="store_true",
        help="Só no Windows: inicia como Administrador, para ditar em janelas elevadas",
    )
    args = parser.parse_args()
    if args.admin and not sys.platform.startswith("win"):
        parser.error("--admin só existe no Windows")
    try:
        remove() if args.remove else install(admin=args.admin)
    except AutostartError as exc:
        print(exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
