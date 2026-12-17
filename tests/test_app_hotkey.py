"""Aviso de falha do atalho global: orienta conforme o sistema e chega à bandeja e à janela."""

import types

import pytest

pytest.importorskip("pynput.keyboard", exc_type=ImportError)

from wisprflow import app as app_module  # noqa: E402
from wisprflow import ipc, polish  # noqa: E402
from wisprflow.app import WisprApp  # noqa: E402


@pytest.mark.parametrize(
    ("platform", "expected"),
    [("win32", "Configurações"), ("darwin", "Acessibilidade"), ("linux", "X11")],
)
def test_falha_do_atalho_orienta_conforme_o_sistema(monkeypatch, capsys, platform, expected):
    class _Broken:
        def __init__(self, *args):
            pass

        def start(self):
            raise RuntimeError("hook recusado")

    notices, statuses = [], []
    monkeypatch.setattr(app_module.sys, "platform", platform)
    monkeypatch.setattr(app_module.sys, "argv", ["wisprflow", "--sem-janela"])
    monkeypatch.setattr(app_module, "HotkeyListener", _Broken)
    monkeypatch.setattr(app_module, "is_model_cached", lambda: True)
    monkeypatch.setattr(polish, "preferences_loaded", lambda: None)
    monkeypatch.setattr(ipc, "write_status", lambda *args: statuses.append(args))

    app = WisprApp.__new__(WisprApp)
    app._hotkey_name = "right ctrl"
    app._session = types.SimpleNamespace(ptt_press=None, ptt_release=None)
    app._indicator = types.SimpleNamespace(set_state=lambda state: None)
    for step in ("_load_model", "_mark_interrupted", "_start_worker"):
        setattr(app, step, lambda: None)
    app._set_title = lambda title: None
    app._notify = notices.append

    app._on_ready(types.SimpleNamespace(visible=False))

    state, detail = statuses[-1]
    assert state == ipc.ERRO
    assert expected in detail
    assert notices[-1] == f"Erro ao iniciar: {detail}"
    assert len(notices[-1]) < 256  # limite do balão da bandeja no Windows
    assert expected in capsys.readouterr().out
    assert "Administrador" not in detail  # o hook não precisa de elevação
