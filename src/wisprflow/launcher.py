"""Cria um atalho (ícone clicável) para abrir o Wisprflow.

Nível **"cru"** do launcher (instalação via `pip`/dev): um atalho na Área de
Trabalho e no Menu Iniciar apontando para ``pythonw -m wisprflow`` (sem console),
com o glifo de microfone de `wisprflow.icon`.

> **Windows:** o atalho abre o app **sem elevação**, o que basta para o atalho global e a
> colagem nas janelas comuns (ver `docs/PLATFORMS.md`). ``--admin`` é a escolha explícita
> para quem dita também em janelas elevadas: marca o `.lnk` como *executar como
> administrador* (bit ``RunAsUser`` do cabeçalho Shell Link), e o UAC pergunta a cada
> abertura. Reinstalar sem ``--admin`` desliga a marca dos atalhos antigos, que nasciam
> sempre elevados.
>
> Com ``--admin`` numa conta de **usuário padrão**, o UAC eleva sob *outra* conta, que não
> enxerga um install `--user`/editable: aí é preciso instalar o pacote *system-wide*.

No macOS e Linux não há elevação (a permissão é de Acessibilidade/X11), então o
atalho é apenas um lançador clicável — **best-effort, não testado neste repo**.

A criação de `.lnk` daqui também serve ao `autostart` (atalho na pasta Inicializar).

Uso:
    wisprflow-launcher           # instala (Área de Trabalho + Menu Iniciar)
    wisprflow-launcher --admin   # Windows: o atalho abre como Administrador (UAC)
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

# Sem isto, cada subprocesso aberto pela janela (que não tem console) pisca um terminal.
# Constante própria porque ``subprocess.CREATE_NO_WINDOW`` só existe no Windows.
NO_WINDOW = 0x08000000


def pythonw() -> str:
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


def _is_run_as_admin(data: bytes) -> bool:
    """True se os bytes do `.lnk` pedem *executar como administrador*."""
    return len(data) > _RUN_AS_ADMIN_OFFSET and bool(data[_RUN_AS_ADMIN_OFFSET] & _RUN_AS_ADMIN_BIT)


def _set_run_as_admin(data: bytes, admin: bool) -> bytes:
    """Liga ou desliga o bit *executar como administrador* nos bytes de um `.lnk`."""
    b = bytearray(data)
    if len(b) > _RUN_AS_ADMIN_OFFSET:
        if admin:
            b[_RUN_AS_ADMIN_OFFSET] |= _RUN_AS_ADMIN_BIT
        else:
            b[_RUN_AS_ADMIN_OFFSET] &= ~_RUN_AS_ADMIN_BIT
    return bytes(b)


# ---------------------------------------------------------------------------
# Windows (.lnk via WScript.Shell + flag run-as-admin)
# ---------------------------------------------------------------------------

_SHORTCUT_NAME = f"{APP_NAME}.lnk"
_WIN_FOLDERS = ("Desktop", "Programs")

# CSIDL das pastas do usuário. A API devolve o caminho já redirecionado (OneDrive), ao
# contrário de "~/Desktop", e em Unicode — a saída do PowerShell viria na página de código
# do console e quebraria caminhos com acento ("C:\Users\João").
_CSIDL = {"Desktop": 0x10, "Programs": 0x02, "Startup": 0x07}
_CSIDL_FLAG_DONT_VERIFY = 0x4000  # devolve o caminho mesmo se a pasta ainda não existir

_PS_CREATE = r"""
$sc = (New-Object -ComObject WScript.Shell).CreateShortcut($env:WF_PATH)
$sc.TargetPath = $env:WF_TARGET
$sc.Arguments = $env:WF_ARGS
$sc.WorkingDirectory = $env:WF_WORKDIR
if ($env:WF_ICON -and (Test-Path $env:WF_ICON)) { $sc.IconLocation = $env:WF_ICON }
$sc.Description = $env:WF_DESC
$sc.Save()
"""

_PS_PRELUDE = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
"""


def powershell(script: str, extra_env: dict) -> subprocess.CompletedProcess:
    """Roda ``script`` sem console; os valores vão por ambiente, nunca colados no texto."""
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_PRELUDE + script],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, **extra_env},
        creationflags=NO_WINDOW,
    )


def _folder_path(token: str) -> Path | None:
    import ctypes

    buf = ctypes.create_unicode_buffer(260)  # MAX_PATH, o contrato de SHGetFolderPathW
    flags = _CSIDL[token] | _CSIDL_FLAG_DONT_VERIFY
    hresult = ctypes.WinDLL("shell32").SHGetFolderPathW(None, flags, None, 0, buf)
    return Path(buf.value) if hresult == 0 and buf.value else None


def shortcut_path(token: str) -> Path | None:
    """Onde fica o `.lnk` do app na pasta ``token`` (Desktop, Programs ou Startup)."""
    folder = _folder_path(token)
    return folder / _SHORTCUT_NAME if folder else None


def create_shortcut(
    token: str, *, args: str = "-m wisprflow", icon: Path | None = None, admin: bool = False
) -> tuple[Path, bool] | None:
    """Cria (ou refaz) o `.lnk` em ``token``; ``(caminho, abre_elevado)`` ou None se falhar.

    O diretório de trabalho é o atual: dele dependem o ``./dataset`` e o ``.env``.
    """
    path = shortcut_path(token)
    if path is None:
        print(f"Falha ao criar atalho: pasta {token} não encontrada.")
        return None
    env = {
        "WF_PATH": str(path),
        "WF_TARGET": pythonw(),
        "WF_ARGS": args,
        "WF_WORKDIR": str(Path.cwd()),
        "WF_ICON": str(icon) if icon else "",
        "WF_DESC": _DESCRIPTION,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        res = powershell(_PS_CREATE, env)
    except OSError as exc:
        print(f"Falha ao criar atalho em {path.parent}: {exc}")
        return None
    if res.returncode != 0 or not path.exists():
        print(f"Falha ao criar atalho em {path.parent}: {res.stderr.strip()}")
        return None
    # O WScript.Shell não expõe a marca de administrador e, ao salvar por cima de um atalho
    # existente, mantém a que ele tinha: ela é acertada nos bytes, nos dois sentidos. O
    # retorno é o que ficou no arquivo, para não afirmar o que não aconteceu (AV/lock).
    elevated = False
    try:
        data = path.read_bytes()
        elevated = _is_run_as_admin(data)
        if elevated != admin:
            path.write_bytes(_set_run_as_admin(data, admin))
            elevated = admin
    except OSError as exc:
        print(f"Atalho criado, mas não foi possível ajustar a marca de administrador: {exc}")
    return path, elevated


def _install_windows(admin: bool) -> None:
    icon = _ensure_icon()
    created = [r for token in _WIN_FOLDERS if (r := create_shortcut(token, icon=icon, admin=admin))]
    if not created:
        print("Nenhum atalho criado. Tente novamente (PowerShell disponível?).")
        sys.exit(1)
    for path, elevated in created:
        print(f"Atalho criado{' (abre como Administrador)' if elevated else ''}: {path}")
    wrong = [path for path, elevated in created if elevated != admin]
    if wrong:
        verb = "marque" if admin else "desmarque"
        print(f"Nas propriedades do atalho, {verb} 'Executar como administrador'.")
    elif admin:
        print("Abra pelo ícone e aceite o pedido do Windows (UAC).")
    else:
        print("Para ditar em janelas abertas como Administrador, use --admin.")


def _remove_windows() -> None:
    removed = False
    for token in _WIN_FOLDERS:
        lnk = shortcut_path(token)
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
            return any((lnk := shortcut_path(t)) and lnk.exists() for t in _WIN_FOLDERS)
        if sys.platform == "darwin":
            return _macos_command_path().exists()
        return any(p.exists() for p in _linux_desktop_paths())
    except Exception:
        return False


def install(admin: bool = False) -> None:
    """Cria o atalho. ``admin`` só tem efeito no Windows (abre elevado, com UAC)."""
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
    parser = argparse.ArgumentParser(description="Cria/remove o atalho do Wisprflow")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--remove", action="store_true", help="Remove o atalho")
    group.add_argument(
        "--admin",
        action="store_true",
        help="Só no Windows: o atalho abre como Administrador, para ditar em janelas elevadas",
    )
    args = parser.parse_args()
    if args.admin and not sys.platform.startswith("win"):
        parser.error("--admin só existe no Windows")
    remove() if args.remove else install(admin=args.admin)


if __name__ == "__main__":
    main()
