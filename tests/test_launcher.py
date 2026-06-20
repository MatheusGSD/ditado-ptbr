"""Testes do launcher (wisprflow.launcher).

Lógica pura, sem criar atalhos reais: o PowerShell é mockado e os caminhos de
pasta são injetados. O foco é o patch da flag *run-as-admin* no `.lnk` e a
derivação do interpretador.
"""

from types import SimpleNamespace

from wisprflow import launcher

# --- patch da flag "executar como administrador" no cabeçalho do .lnk ---


def test_set_run_as_admin_liga_o_bit():
    out = launcher._set_run_as_admin(bytes(64))
    assert out[0x15] & 0x20  # RunAsUser ligado
    # nada além do byte 0x15 muda
    assert out[:0x15] == bytes(0x15)
    assert out[0x16:] == bytes(64 - 0x16)


def test_set_run_as_admin_idempotente():
    data = bytearray(64)
    data[0x15] = 0x20
    assert launcher._set_run_as_admin(bytes(data))[0x15] == 0x20


def test_set_run_as_admin_preserva_outras_flags():
    data = bytearray(64)
    data[0x15] = 0x01  # alguma LinkFlag já ligada
    assert launcher._set_run_as_admin(bytes(data))[0x15] == 0x21  # 0x01 | 0x20


def test_set_run_as_admin_entrada_curta_nao_estoura():
    assert launcher._set_run_as_admin(b"\x00\x00") == b"\x00\x00"


# --- derivação do interpretador (pythonw sem console no Windows) ---


def test_pythonw_prefere_pythonw_no_windows(tmp_path, monkeypatch):
    (tmp_path / "python.exe").write_bytes(b"")
    (tmp_path / "pythonw.exe").write_bytes(b"")
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.setattr(launcher.sys, "executable", str(tmp_path / "python.exe"))
    assert launcher._pythonw() == str(tmp_path / "pythonw.exe")


def test_pythonw_cai_para_executable_sem_pythonw(tmp_path, monkeypatch):
    (tmp_path / "python.exe").write_bytes(b"")
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.setattr(launcher.sys, "executable", str(tmp_path / "python.exe"))
    assert launcher._pythonw() == str(tmp_path / "python.exe")


def test_pythonw_nao_windows(monkeypatch):
    monkeypatch.setattr(launcher.sys, "platform", "linux")
    monkeypatch.setattr(launcher.sys, "executable", "/usr/bin/python3")
    assert launcher._pythonw() == "/usr/bin/python3"


# --- criação de atalho no Windows (PowerShell mockado) ---


def test_create_shortcut_aplica_flag_admin(tmp_path, monkeypatch):
    lnk = tmp_path / launcher._SHORTCUT_NAME
    (tmp_path / "python.exe").write_bytes(b"")
    (tmp_path / "pythonw.exe").write_bytes(b"")
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.setattr(launcher.sys, "executable", str(tmp_path / "python.exe"))
    captured = {}

    def fake_ps(script, env):
        captured.update(env)  # simula o WScript.Shell gravando o .lnk
        lnk.write_bytes(bytes(64))
        return SimpleNamespace(returncode=0, stdout=str(lnk), stderr="")

    monkeypatch.setattr(launcher, "_powershell", fake_ps)
    out = launcher._create_shortcut_windows("Desktop", None)
    assert out == (lnk, True)
    assert lnk.read_bytes()[0x15] & 0x20  # flag gravada no arquivo
    # o alvo é pythonw (sem console) com o módulo correto
    assert captured["WF_TARGET"].endswith("pythonw.exe")
    assert captured["WF_ARGS"] == "-m wisprflow"


def test_create_shortcut_admin_falso_quando_patch_falha(tmp_path, monkeypatch):
    """Se o patch dos bytes falhar (OSError), retorna admin=False sem levantar."""
    lnk = tmp_path / launcher._SHORTCUT_NAME

    def fake_ps(script, env):
        with open(lnk, "wb") as fh:  # grava sem usar Path.write_bytes (patchado abaixo)
            fh.write(bytes(64))
        return SimpleNamespace(returncode=0, stdout=str(lnk), stderr="")

    monkeypatch.setattr(launcher, "_powershell", fake_ps)
    monkeypatch.setattr(launcher.sys, "platform", "win32")

    def boom(self, data):
        raise OSError("travado")

    monkeypatch.setattr(launcher.Path, "write_bytes", boom)
    out = launcher._create_shortcut_windows("Desktop", None)
    assert out == (lnk, False)  # atalho existe, mas sem elevação confirmada


def test_create_shortcut_none_em_returncode_nao_zero(monkeypatch):
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.setattr(
        launcher,
        "_powershell",
        lambda script, env: SimpleNamespace(returncode=1, stdout="", stderr="boom"),
    )
    assert launcher._create_shortcut_windows("Desktop", None) is None


def test_create_shortcut_none_em_stdout_vazio(monkeypatch):
    """returncode 0 mas sem path ecoado → trata como falha (None)."""
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.setattr(
        launcher,
        "_powershell",
        lambda script, env: SimpleNamespace(returncode=0, stdout="   ", stderr=""),
    )
    assert launcher._create_shortcut_windows("Desktop", None) is None


def test_folder_path_none_quando_ps_falha(monkeypatch):
    monkeypatch.setattr(
        launcher,
        "_powershell",
        lambda script, env: SimpleNamespace(returncode=0, stdout="", stderr=""),
    )
    assert launcher._folder_path("Desktop") is None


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
