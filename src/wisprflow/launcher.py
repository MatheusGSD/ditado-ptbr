"""Cria um atalho (ícone clicável) para abrir o Wisprflow.

Nível **"cru"** do launcher (instalação via `pip`/dev): um atalho na Área de
Trabalho e no Menu Iniciar apontando para ``pythonw -m wisprflow`` (sem console),
com o glifo de microfone de `wisprflow.icon`.

> **Windows — restrição crítica:** o atalho é marcado como *executar como
> administrador*. Sem elevação o hook global de teclado não captura as teclas
> (mesmo requisito do `README`/`CLAUDE.md`), então um atalho comum reproduziria o
> sintoma "não funciona". A flag é gravada direto no `.lnk` (bit ``RunAsUser`` do
> cabeçalho Shell Link), o que dispara o prompt do UAC a cada abertura — é o
> comportamento honesto do nível cru. O app empacotado (`.exe`) e o atalho sem UAC
> via tarefa agendada são passos seguintes (ver `docs/ROADMAP.md`).
>
> Para uma conta de **administrador** (caso comum: a elevação é *same-user*, mantém
> o ``%APPDATA%``), o ``pip install -e .`` é enxergado pelo processo elevado e o
> atalho funciona. Numa conta de **usuário padrão** o UAC eleva sob *outra* conta de
> admin, que não enxerga um install `--user`/editable — aí é preciso instalar o
> pacote *system-wide* (como admin) ou usar a tarefa agendada same-user.

No macOS e Linux não há elevação (a permissão é de Acessibilidade/X11), então o
atalho é apenas um lançador clicável — **best-effort, não testado neste repo**.

Uso:
    wisprflow-launcher           # instala (Área de Trabalho + Menu Iniciar)
    wisprflow-launcher --remove  # remove
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from . import config

APP_NAME = "Wisprflow"
_DESCRIPTION = "Wisprflow — ditado por voz (PT-BR)"

# Bit RunAsUser (0x2000) do campo LinkFlags do cabeçalho Shell Link (.lnk): o
# campo fica em offset 0x14 (4 bytes, little-endian), então o bit 0x2000 mora no
# byte 0x15. Marcá-lo equivale ao checkbox "Executar como administrador".
_RUN_AS_ADMIN_OFFSET = 0x15
_RUN_AS_ADMIN_BIT = 0x20


def _pythonw() -> str:
    """Interpretador para o atalho: ``pythonw.exe`` (sem console) quando existir."""
    if sys.platform.startswith("win"):
        cand = Path(sys.executable).with_name("pythonw.exe")
        if cand.exists():
            return str(cand)
    return sys.executable


def _ensure_icon() -> Path | None:
    """Gera (ou regenera) o `.ico`/`.png` por-usuário em DATA_DIR; None se falhar."""
    try:
        from .icon import mic_image, write_ico

        if sys.platform.startswith("win"):
            return write_ico(config.DATA_DIR / "wisprflow.ico")
        # mac/linux: PNG é mais portátil que .ico para lançadores.
        png = config.DATA_DIR / "wisprflow.png"
        png.parent.mkdir(parents=True, exist_ok=True)
        mic_image(256).save(png, format="PNG")
        return png
    except Exception:
        return None


def _set_run_as_admin(data: bytes) -> bytes:
    """Liga o bit *executar como administrador* nos bytes de um `.lnk`."""
    b = bytearray(data)
    if len(b) > _RUN_AS_ADMIN_OFFSET:
        b[_RUN_AS_ADMIN_OFFSET] |= _RUN_AS_ADMIN_BIT
    return bytes(b)


# ---------------------------------------------------------------------------
# Windows (.lnk via WScript.Shell + flag run-as-admin)
# ---------------------------------------------------------------------------

_SHORTCUT_NAME = f"{APP_NAME}.lnk"
# Pastas-alvo (nomes de Environment.SpecialFolder; GetFolderPath respeita a
# redireção do OneDrive, ao contrário de "~/Desktop").
_WIN_FOLDERS = ("Desktop", "Programs")

_PS_CREATE = r"""
$ErrorActionPreference = 'Stop'
$ws = New-Object -ComObject WScript.Shell
$dir = [Environment]::GetFolderPath($env:WF_FOLDER)
if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
$path = Join-Path $dir $env:WF_NAME
$sc = $ws.CreateShortcut($path)
$sc.TargetPath = $env:WF_TARGET
$sc.Arguments = $env:WF_ARGS
$sc.WorkingDirectory = $env:WF_WORKDIR
if ($env:WF_ICON -and (Test-Path $env:WF_ICON)) { $sc.IconLocation = $env:WF_ICON }
$sc.Description = $env:WF_DESC
$sc.Save()
[Console]::Out.Write($path)
"""

_PS_FOLDER = r"[Console]::Out.Write([Environment]::GetFolderPath($env:WF_FOLDER))"


def _powershell(script: str, extra_env: dict) -> subprocess.CompletedProcess:
    env = {**os.environ, **extra_env}
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        env=env,
    )


def _folder_path(token: str) -> Path | None:
    res = _powershell(_PS_FOLDER, {"WF_FOLDER": token})
    if res.returncode == 0 and res.stdout.strip():
        return Path(res.stdout.strip())
    return None


def _lnk_path(token: str) -> Path | None:
    folder = _folder_path(token)
    return folder / _SHORTCUT_NAME if folder else None


def _create_shortcut_windows(token: str, icon: Path | None) -> tuple[Path, bool] | None:
    """Cria o atalho e retorna ``(caminho, flag_admin_aplicada)`` ou None se falhar."""
    env = {
        "WF_FOLDER": token,
        "WF_NAME": _SHORTCUT_NAME,
        "WF_TARGET": _pythonw(),
        "WF_ARGS": "-m wisprflow",
        "WF_WORKDIR": str(Path.cwd()),
        "WF_ICON": str(icon) if icon else "",
        "WF_DESC": _DESCRIPTION,
    }
    res = _powershell(_PS_CREATE, env)
    if res.returncode != 0 or not res.stdout.strip():
        print(f"Falha ao criar atalho em {token}: {res.stderr.strip()}")
        return None
    path = Path(res.stdout.strip())
    # Liga a flag "executar como administrador" direto nos bytes do .lnk. Se o patch
    # falhar (AV/lock/política), o atalho existe mas NÃO está elevado — sinalizamos
    # para não afirmar elevação que não aconteceu.
    admin_ok = False
    try:
        path.write_bytes(_set_run_as_admin(path.read_bytes()))
        admin_ok = True
    except OSError as exc:
        print(f"Atalho criado, mas não foi possível marcá-lo como administrador: {exc}")
    return path, admin_ok


def _install_windows() -> None:
    icon = _ensure_icon()
    created = [r for token in _WIN_FOLDERS if (r := _create_shortcut_windows(token, icon))]
    if not created:
        print("Nenhum atalho criado. Tente novamente (PowerShell disponível?).")
        sys.exit(1)
    all_admin = True
    for path, admin_ok in created:
        if admin_ok:
            print(f"Atalho criado (executar como administrador): {path}")
        else:
            print(f"Atalho criado SEM elevação automática: {path}")
            all_admin = False
    if all_admin:
        print("Abra pelo ícone; aceite o prompt do UAC para o hook de teclado funcionar.")
    else:
        print(
            "Marque 'Executar como administrador' nas propriedades do atalho (ou abra-o "
            "como Admin) — sem elevação o hook global de teclado não captura as teclas."
        )


def _remove_windows() -> None:
    removed = False
    for token in _WIN_FOLDERS:
        lnk = _lnk_path(token)
        if lnk and lnk.exists():
            lnk.unlink()
            print(f"Atalho removido: {lnk}")
            removed = True
    # Limpa o ícone gerado em DATA_DIR (simetria com a instalação / autostart.py).
    (config.DATA_DIR / "wisprflow.ico").unlink(missing_ok=True)
    if not removed:
        print("Nenhum atalho encontrado.")


# ---------------------------------------------------------------------------
# macOS (.command clicável) — best-effort, não testado
# ---------------------------------------------------------------------------


def _macos_command_path() -> Path:
    return Path.home() / "Desktop" / f"{APP_NAME}.command"


def _install_macos() -> None:
    cmd = _macos_command_path()
    cmd.parent.mkdir(parents=True, exist_ok=True)
    cmd.write_text(
        f'#!/bin/bash\ncd "{Path.cwd()}"\nexec "{sys.executable}" -m wisprflow\n',
        encoding="utf-8",
    )
    cmd.chmod(0o755)
    print(f"Launcher criado: {cmd}")
    print("Conceda Acessibilidade/Input Monitoring ao Python em Ajustes do Sistema.")


def _remove_macos() -> None:
    cmd = _macos_command_path()
    if cmd.exists():
        cmd.unlink()
        print(f"Launcher removido: {cmd}")
    else:
        print("Launcher não encontrado.")


# ---------------------------------------------------------------------------
# Linux (.desktop) — best-effort, não testado
# ---------------------------------------------------------------------------


def _xdg_desktop_dir() -> Path:
    """Pasta da Área de Trabalho respeitando locale/XDG (ex.: ~/Área de trabalho)."""
    cfg = Path.home() / ".config" / "user-dirs.dirs"
    try:
        for line in cfg.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("XDG_DESKTOP_DIR"):
                # XDG_DESKTOP_DIR="$HOME/Área de trabalho"
                val = line.split("=", 1)[1].strip().strip('"')
                return Path(val.replace("$HOME", str(Path.home())))
    except OSError:
        pass
    return Path.home() / "Desktop"


def _linux_desktop_paths() -> list[Path]:
    return [
        _xdg_desktop_dir() / f"{APP_NAME}.desktop",
        # Independe de locale → sempre aparece no menu de aplicativos.
        Path.home() / ".local" / "share" / "applications" / f"{APP_NAME}.desktop",
    ]


def _install_linux() -> None:
    icon = _ensure_icon()
    icon_line = f"Icon={icon}\n" if icon else ""
    # Exec usa tokenização tipo shell: cita o interpretador caso o caminho tenha espaço.
    entry = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_NAME}\n"
        f'Exec="{sys.executable}" -m wisprflow\n'
        f"Path={Path.cwd()}\n"
        f"{icon_line}"
        "Terminal=false\n"
    )
    for path in _linux_desktop_paths():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(entry, encoding="utf-8")
        path.chmod(0o755)
        print(f"Launcher criado: {path}")


def _remove_linux() -> None:
    removed = False
    for path in _linux_desktop_paths():
        if path.exists():
            path.unlink()
            print(f"Launcher removido: {path}")
            removed = True
    (config.DATA_DIR / "wisprflow.png").unlink(missing_ok=True)
    if not removed:
        print("Launcher não encontrado.")


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------


def is_installed() -> bool:
    """Detecta se o atalho existe (não levanta nem sai)."""
    try:
        if sys.platform.startswith("win"):
            return any((lnk := _lnk_path(t)) and lnk.exists() for t in _WIN_FOLDERS)
        if sys.platform == "darwin":
            return _macos_command_path().exists()
        return any(p.exists() for p in _linux_desktop_paths())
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
    parser = argparse.ArgumentParser(description="Cria/remove o atalho do Wisprflow")
    parser.add_argument("--remove", action="store_true", help="Remove o atalho")
    args = parser.parse_args()
    remove() if args.remove else install()


if __name__ == "__main__":
    main()
