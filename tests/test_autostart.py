"""Testes do autostart (wisprflow.autostart) no Windows, sem tocar no sistema.

O agendador, o PowerShell e as pastas são simulados. O foco é o padrão sem elevação, a
escolha explícita (``--admin``) e a limpeza do formato antigo (tarefa elevada + .bat).
"""

from types import SimpleNamespace

import pytest

from wisprflow import autostart, launcher


class FakeWindows:
    """Agendador, UAC e pasta Inicializar de mentira.

    ``task`` é None (sem tarefa), "comum" (a conta consegue apagar) ou "elevada" (criada
    como Administrador: sem elevação, só leitura). ``uac`` diz se o usuário aceita o pedido.
    """

    def __init__(self, root):
        self.root = root
        self.task = None
        self.admin = False
        self.uac = True
        self.uac_prompts = 0
        self.registered = None
        self.lnk = root / "Startup" / launcher._SHORTCUT_NAME
        self.bat = root / "wisprflow_launch.bat"

    def legacy(self, task="elevada"):
        self.task = task
        self.bat.write_text("@echo off", encoding="utf-8")

    def schtasks(self, *args):
        if args[0] == "/query":
            return self.task is not None
        assert args[0] == "/delete"
        if self.task == "comum" or (self.task == "elevada" and self.admin):
            self.task = None
            return True
        return False

    def powershell(self, script, env):
        ok = True
        if script == launcher._PS_CREATE:
            self.shortcut_env = env
            self.lnk.write_bytes(bytes(64))
        elif script == autostart._PS_DELETE_TASK_ELEVATED:
            self.uac_prompts += 1
            ok = self.uac
            if ok:
                self.task = None
        elif script == autostart._PS_REGISTER_TASK:
            ok = self.admin
            if ok:
                self.task, self.registered = "elevada", env
        else:
            pytest.fail("script inesperado")
        return SimpleNamespace(returncode=0 if ok else 1, stdout="", stderr="" if ok else "negado")


@pytest.fixture
def win(tmp_path, monkeypatch):
    fake = FakeWindows(tmp_path)
    (tmp_path / "pythonw.exe").write_bytes(b"")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(autostart.sys, "platform", "win32")
    monkeypatch.setattr(autostart.sys, "executable", str(tmp_path / "python.exe"))
    monkeypatch.setattr(autostart.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(autostart, "_schtasks", fake.schtasks)
    monkeypatch.setattr(launcher, "powershell", fake.powershell)
    monkeypatch.setattr(launcher, "_folder_path", lambda token: tmp_path / token)
    return fake


# --- padrão: atalho na pasta Inicializar, sem elevação ---


def test_instala_sem_elevacao_nem_tarefa(win):
    assert autostart.is_installed() is False
    autostart.install()
    assert autostart.is_installed() is True
    assert win.lnk.read_bytes()[0x15] & 0x20 == 0  # não pede Administrador
    assert (win.task, win.uac_prompts) == (None, 0)
    env = win.shortcut_env
    assert env["WF_TARGET"] == str(win.root / "pythonw.exe")
    assert env["WF_ARGS"] == "-m wisprflow --sem-janela"
    assert env["WF_WORKDIR"] == str(autostart.Path.cwd())  # ./dataset e .env


def test_falha_ao_criar_o_atalho_vira_autostart_error(win, monkeypatch):
    monkeypatch.setattr(launcher, "create_shortcut", lambda *a, **k: None)
    with pytest.raises(autostart.AutostartError):
        autostart.install()


def test_remove_desfaz_a_instalacao(win):
    autostart.install()
    autostart.remove()
    assert not win.lnk.exists()
    assert autostart.is_installed() is False


def test_remove_sem_nada_instalado_nao_levanta(win):
    autostart.remove()
    assert win.uac_prompts == 0


# --- migração do formato antigo (tarefa elevada + .bat) ---


def test_is_installed_reconhece_a_tarefa_antiga(win):
    win.legacy()
    assert autostart.is_installed() is True


@pytest.mark.parametrize(
    ("task", "admin", "prompts"), [("comum", False, 0), ("elevada", True, 0), ("elevada", False, 1)]
)
@pytest.mark.parametrize("acao", ["install", "remove"])
def test_instalar_e_remover_limpam_o_formato_antigo(win, acao, task, admin, prompts):
    win.legacy(task)
    win.admin = admin
    getattr(autostart, acao)()
    assert win.task is None
    assert not win.bat.exists()
    assert win.uac_prompts == prompts  # só pede elevação quando a conta não consegue apagar
    assert win.lnk.exists() is (acao == "install")


@pytest.mark.parametrize("acao", ["install", "remove"])
def test_uac_recusado_avisa_e_mantem_o_que_havia(win, acao):
    win.legacy()
    win.uac = False
    with pytest.raises(autostart.AutostartError):
        getattr(autostart, acao)()
    assert win.task == "elevada" and win.bat.exists()
    assert not win.lnk.exists()  # senão o app iniciaria duas vezes
    assert autostart.is_installed() is True


# --- elevação como escolha explícita ---


def test_admin_cria_a_tarefa_sem_bat_e_tira_o_atalho(win):
    autostart.install()
    win.bat.write_text("@echo off", encoding="utf-8")
    win.admin = True
    autostart.install(admin=True)
    assert win.task == "elevada"
    assert not win.lnk.exists() and not win.bat.exists()
    assert win.registered["WF_TARGET"] == str(win.root / "pythonw.exe")
    assert win.registered["WF_ARGS"] == "-m wisprflow --sem-janela"
    assert win.registered["WF_WORKDIR"] == str(autostart.Path.cwd())


def test_admin_sem_privilegio_nao_mexe_no_que_havia(win):
    autostart.install()
    with pytest.raises(autostart.AutostartError, match="Administrador"):
        autostart.install(admin=True)
    assert win.lnk.exists() and win.task is None


def test_cli_admin_sem_privilegio_sai_com_erro(win, monkeypatch, capsys):
    monkeypatch.setattr(autostart.sys, "argv", ["wisprflow-autostart", "--admin"])
    with pytest.raises(SystemExit) as exc:
        autostart.main()
    assert exc.value.code == 1
    assert "Administrador" in capsys.readouterr().out


def test_cli_admin_so_existe_no_windows(monkeypatch):
    monkeypatch.setattr(autostart.sys, "platform", "linux")
    monkeypatch.setattr(autostart.sys, "argv", ["wisprflow-autostart", "--admin"])
    monkeypatch.setattr(autostart, "install", lambda admin: pytest.fail("não devia instalar"))
    with pytest.raises(SystemExit):
        autostart.main()
