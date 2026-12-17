"""Testes do launcher (wisprflow.launcher).

Lógica pura, sem criar atalhos reais: o PowerShell é mockado e os caminhos de
pasta são injetados. O foco é a flag *run-as-admin* do `.lnk` (desligada por
padrão, inclusive ao refazer um atalho antigo) e a derivação do interpretador.
"""

from types import SimpleNamespace

import pytest

from wisprflow import launcher

# --- patch da flag "executar como administrador" no cabeçalho do .lnk ---


def test_set_run_as_admin_liga_o_bit():
    out = launcher._set_run_as_admin(bytes(64), True)
    assert out[0x15] & 0x20  # RunAsUser ligado
    # nada além do byte 0x15 muda
    assert out[:0x15] == bytes(0x15)
    assert out[0x16:] == bytes(64 - 0x16)


def test_set_run_as_admin_idempotente():
    data = bytearray(64)
    data[0x15] = 0x20
    assert launcher._set_run_as_admin(bytes(data), True)[0x15] == 0x20
    assert launcher._set_run_as_admin(bytes(64), False) == bytes(64)


@pytest.mark.parametrize(("admin", "esperado"), [(True, 0x61), (False, 0x41)])
def test_set_run_as_admin_preserva_outras_flags(admin, esperado):
    data = bytearray(64)
    data[0x15] = 0x41 if admin else 0x61
    assert launcher._set_run_as_admin(bytes(data), admin)[0x15] == esperado


def test_set_run_as_admin_entrada_curta_nao_estoura():
    assert launcher._set_run_as_admin(b"\x00\x00", True) == b"\x00\x00"
    assert launcher._is_run_as_admin(b"\x00\x00") is False


# --- derivação do interpretador (pythonw sem console no Windows) ---


def test_pythonw_prefere_pythonw_no_windows(tmp_path, monkeypatch):
    (tmp_path / "python.exe").write_bytes(b"")
    (tmp_path / "pythonw.exe").write_bytes(b"")
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.setattr(launcher.sys, "executable", str(tmp_path / "python.exe"))
    assert launcher.pythonw() == str(tmp_path / "pythonw.exe")


def test_pythonw_cai_para_executable_sem_pythonw(tmp_path, monkeypatch):
    (tmp_path / "python.exe").write_bytes(b"")
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.setattr(launcher.sys, "executable", str(tmp_path / "python.exe"))
    assert launcher.pythonw() == str(tmp_path / "python.exe")


def test_pythonw_nao_windows(monkeypatch):
    monkeypatch.setattr(launcher.sys, "platform", "linux")
    monkeypatch.setattr(launcher.sys, "executable", "/usr/bin/python3")
    assert launcher.pythonw() == "/usr/bin/python3"


# --- criação de atalho no Windows (PowerShell mockado) ---


@pytest.fixture
def windows(tmp_path, monkeypatch):
    """Windows de mentira: pastas em ``tmp_path`` e o WScript.Shell simulado.

    Como o de verdade, salvar por cima de um atalho mantém as flags que ele tinha.
    ``calls`` recebe o ambiente passado a cada criação.
    """
    (tmp_path / "python.exe").write_bytes(b"")
    (tmp_path / "pythonw.exe").write_bytes(b"")
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.setattr(launcher.sys, "executable", str(tmp_path / "python.exe"))
    monkeypatch.setattr(launcher, "_folder_path", lambda token: tmp_path / token)
    calls = []

    def fake_ps(script, env):
        calls.append(env)
        lnk = launcher.Path(env["WF_PATH"])
        if not lnk.exists():
            with open(lnk, "wb") as fh:  # não usa Path.write_bytes, que um teste substitui
                fh.write(bytes(64))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(launcher, "powershell", fake_ps)
    return SimpleNamespace(root=tmp_path, calls=calls)


def _elevated(path) -> bool:
    return bool(path.read_bytes()[0x15] & 0x20)


def test_create_shortcut_nasce_sem_elevacao(windows, monkeypatch):
    monkeypatch.chdir(windows.root)
    path, elevated = launcher.create_shortcut("Desktop")
    assert path == windows.root / "Desktop" / launcher._SHORTCUT_NAME
    assert elevated is False and not _elevated(path)
    env = windows.calls[0]
    # o alvo é pythonw (sem console) com o módulo correto
    assert env["WF_TARGET"].endswith("pythonw.exe")
    assert env["WF_ARGS"] == "-m wisprflow"
    # o ./dataset e o .env são procurados no diretório de trabalho
    assert env["WF_WORKDIR"] == str(launcher.Path.cwd())


def test_create_shortcut_admin_liga_a_flag(windows):
    path, elevated = launcher.create_shortcut("Desktop", admin=True)
    assert elevated is True and _elevated(path)


def test_refazer_atalho_antigo_desliga_a_elevacao(windows):
    """Migração: até a 0.3.0 o atalho nascia elevado, e salvar por cima mantém a flag."""
    launcher.create_shortcut("Desktop", admin=True)
    path, elevated = launcher.create_shortcut("Desktop")
    assert elevated is False and not _elevated(path)


@pytest.mark.parametrize("admin", [True, False])
def test_create_shortcut_informa_o_que_ficou_se_o_patch_falha(windows, monkeypatch, admin):
    """Patch recusado (OSError): o retorno é o estado real do arquivo, não o pedido."""
    launcher.create_shortcut("Desktop", admin=not admin)

    def boom(self, data):
        raise OSError("travado")

    monkeypatch.setattr(launcher.Path, "write_bytes", boom)
    _, elevated = launcher.create_shortcut("Desktop", admin=admin)
    assert elevated is (not admin)


def test_create_shortcut_none_em_returncode_nao_zero(windows, monkeypatch):
    monkeypatch.setattr(
        launcher,
        "powershell",
        lambda script, env: SimpleNamespace(returncode=1, stdout="", stderr="boom"),
    )
    assert launcher.create_shortcut("Desktop") is None


def test_create_shortcut_none_se_o_arquivo_nao_apareceu(windows, monkeypatch):
    """returncode 0 mas sem o `.lnk` no disco → trata como falha (None)."""
    monkeypatch.setattr(
        launcher,
        "powershell",
        lambda script, env: SimpleNamespace(returncode=0, stdout="", stderr=""),
    )
    assert launcher.create_shortcut("Desktop") is None


def test_create_shortcut_none_sem_a_pasta(windows, monkeypatch):
    monkeypatch.setattr(launcher, "_folder_path", lambda token: None)
    assert launcher.create_shortcut("Desktop") is None


@pytest.mark.parametrize(("argv", "elevado"), [([], False), (["--admin"], True)])
def test_cli_so_eleva_com_admin(windows, data_dir, monkeypatch, argv, elevado):
    monkeypatch.setattr(launcher.sys, "argv", ["wisprflow-launcher", *argv])
    launcher.main()
    for token in launcher._WIN_FOLDERS:
        assert _elevated(windows.root / token / launcher._SHORTCUT_NAME) is elevado


def test_cli_admin_so_existe_no_windows(monkeypatch):
    monkeypatch.setattr(launcher.sys, "platform", "linux")
    monkeypatch.setattr(launcher.sys, "argv", ["wisprflow-launcher", "--admin"])
    monkeypatch.setattr(launcher, "install", lambda admin: pytest.fail("não devia instalar"))
    with pytest.raises(SystemExit):
        launcher.main()


# --- detecção de instalação ---


def test_is_installed_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.setattr(launcher, "_folder_path", lambda token: tmp_path)
    assert launcher.is_installed() is False
    (tmp_path / launcher._SHORTCUT_NAME).write_bytes(b"x")
    assert launcher.is_installed() is True


# --- Linux: pasta da Área de Trabalho via XDG (locale) ---


def test_xdg_desktop_dir_le_user_dirs(tmp_path, monkeypatch):
    home = tmp_path
    cfg = home / ".config"
    cfg.mkdir()
    (cfg / "user-dirs.dirs").write_text(
        'XDG_DESKTOP_DIR="$HOME/Área de trabalho"\n', encoding="utf-8"
    )
    monkeypatch.setattr(launcher.Path, "home", classmethod(lambda cls: home))
    assert launcher._xdg_desktop_dir() == home / "Área de trabalho"


def test_xdg_desktop_dir_fallback_sem_config(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher.Path, "home", classmethod(lambda cls: tmp_path))
    assert launcher._xdg_desktop_dir() == tmp_path / "Desktop"
