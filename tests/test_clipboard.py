"""Colagem (``platform.clipboard``) com pyperclip e pynput falsos — sem clipboard real.

Foco na A2: a exceção chega a quem chama (o app registra ``failed``) e o clipboard
anterior volta também no caminho de erro, sem apagar uma cópia feita pelo usuário
durante a operação.
"""

import sys
import types

import pytest

from wisprflow.platform import clipboard


class _FakeClipboard:
    def __init__(self, content="anterior", *, copy_fails_on=None):
        self.content = content
        self.copy_fails_on = copy_fails_on
        self.on_paste_key = None  # ação do "usuário" enquanto o Ctrl+V acontece

    def paste(self):
        return self.content

    def copy(self, text):
        if text == self.copy_fails_on:
            raise RuntimeError("OpenClipboard falhou")
        self.content = text


def _install(monkeypatch, board, *, keyboard_fails=False):
    """Coloca pyperclip/pynput falsos em ``sys.modules``; devolve as teclas enviadas."""
    sent = []

    class Controller:
        def pressed(self, key):
            if keyboard_fails:
                raise OSError("sem display")

            class _Ctx:
                def __enter__(self_inner):
                    sent.append(("down", key))

                def __exit__(self_inner, *exc):
                    sent.append(("up", key))
                    return False

            return _Ctx()

        def press(self, key):
            sent.append(("press", key))
            if board.on_paste_key:
                board.on_paste_key()

        def release(self, key):
            sent.append(("release", key))

    keyboard = types.ModuleType("pynput.keyboard")
    keyboard.Controller = Controller
    keyboard.Key = types.SimpleNamespace(ctrl="ctrl", cmd="cmd")
    pynput = types.ModuleType("pynput")
    pynput.keyboard = keyboard
    monkeypatch.setitem(sys.modules, "pynput", pynput)
    monkeypatch.setitem(sys.modules, "pynput.keyboard", keyboard)
    fake = types.ModuleType("pyperclip")
    fake.paste = board.paste
    fake.copy = board.copy
    monkeypatch.setitem(sys.modules, "pyperclip", fake)
    monkeypatch.setattr(clipboard.time, "sleep", lambda s: None)
    return sent


def test_cola_e_devolve_o_clipboard_anterior(monkeypatch):
    board = _FakeClipboard()
    sent = _install(monkeypatch, board)
    clipboard.paste_text("ditado")
    assert ("press", "v") in sent
    assert board.content == "anterior"


def test_falha_no_teclado_levanta_e_devolve_o_clipboard(monkeypatch):
    board = _FakeClipboard()
    _install(monkeypatch, board, keyboard_fails=True)
    with pytest.raises(OSError, match="sem display"):
        clipboard.paste_text("ditado")
    assert board.content == "anterior"  # não deixa o ditado no lugar do que o usuário copiou


def test_copia_do_usuario_durante_a_colagem_nao_e_sobrescrita(monkeypatch):
    board = _FakeClipboard()
    _install(monkeypatch, board)
    board.on_paste_key = lambda: board.copy("copiado agora")
    clipboard.paste_text("ditado")
    assert board.content == "copiado agora"


def test_falha_ao_copiar_levanta_sem_mexer_no_clipboard(monkeypatch):
    board = _FakeClipboard(copy_fails_on="ditado")
    sent = _install(monkeypatch, board)
    with pytest.raises(RuntimeError, match="OpenClipboard"):
        clipboard.paste_text("ditado")
    assert board.content == "anterior"
    assert sent == []  # nem chegou a enviar o atalho


def test_crlf_do_clipboard_conta_como_o_mesmo_texto(monkeypatch):
    board = _FakeClipboard()
    _install(monkeypatch, board)
    board.on_paste_key = lambda: setattr(board, "content", board.content.replace("\n", "\r\n"))
    clipboard.paste_text("linha 1\nlinha 2")
    assert board.content == "anterior"


def test_copy_text_informa_falha(monkeypatch):
    board = _FakeClipboard(copy_fails_on="x")
    _install(monkeypatch, board)
    assert clipboard.copy_text("ok") is True and board.content == "ok"
    assert clipboard.copy_text("x") is False
