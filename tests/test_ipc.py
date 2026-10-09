"""Testes do canal entre a bandeja e a janela (``wisprflow.ipc``) — só arquivos.

A fixture ``data_dir`` (conftest) aponta o diretório de dados para uma pasta temporária:
a bandeja e a janela daqui são o próprio processo do teste (PID vivo).
"""

import json
import os

from wisprflow import ipc

PID_MORTO = 2**31 - 1  # PID improvável de existir


# --- estado do app ----------------------------------------------------------------


def test_status_write_read_clear(data_dir):
    assert ipc.read_status() == {}
    ipc.write_status(ipc.GRAVANDO, "detalhe")
    s = ipc.read_status()
    assert s["state"] == "gravando"
    assert s["detail"] == "detalhe"
    assert s["pid"] == os.getpid()
    ipc.clear_status()
    assert ipc.read_status() == {}


def test_status_leva_so_o_progresso_do_contrato(data_dir):
    ipc.write_status(
        ipc.CARREGANDO, progress={"phase": "download", "progress": 0.5, "state": "x", "lixo": 1}
    )
    s = ipc.read_status()
    assert s["state"] == "carregando"  # o progresso não sobrescreve o estado
    assert s["phase"] == "download" and s["progress"] == 0.5
    assert "lixo" not in s


def test_vocabulario_dos_estados():
    assert ipc.PUBLISHED_STATES == (
        "aguardando",
        "gravando",
        "maos-livres",
        "transcrevendo",
        "polindo",
        "carregando",
        "erro",
    )
    assert ipc.PARADO not in ipc.PUBLISHED_STATES  # derivado pela janela, nunca publicado
    assert ipc.STATES == (*ipc.PUBLISHED_STATES, ipc.PARADO)


# --- retrato do runtime -------------------------------------------------------------


def test_runtime_write_read(data_dir):
    assert ipc.read_runtime() == {}
    ipc.write_runtime("xpu", "Intel Arc")
    assert ipc.read_runtime() == {"device": "xpu", "device_name": "Intel Arc"}
    stored = json.loads((data_dir / "runtime.json").read_text(encoding="utf-8"))
    assert "version" not in stored  # ninguém lia a versão daqui


def test_runtime_antigo_com_versao_e_lido_sem_ela(data_dir):
    (data_dir / "runtime.json").write_text(
        json.dumps({"device": "cpu", "device_name": "CPU", "version": "0.1.0"}), encoding="utf-8"
    )
    assert ipc.read_runtime() == {"device": "cpu", "device_name": "CPU"}


# --- presença ---------------------------------------------------------------------


def test_pid_alive():
    assert ipc.pid_alive(os.getpid()) is True
    assert ipc.pid_alive(0) is False
    assert ipc.pid_alive(PID_MORTO) is False
    assert ipc.pid_alive("nan") is False
    assert ipc.pid_alive(None) is False


def test_app_lock(data_dir):
    assert ipc.app_is_running() is False
    ipc.write_app_lock()  # grava o PID deste processo (vivo)
    assert ipc.app_is_running() is True
    ipc.clear_app_lock()
    assert ipc.app_is_running() is False


def test_app_lock_orfao_nao_conta(data_dir):
    (data_dir / "app.lock").write_text(str(PID_MORTO), encoding="utf-8")
    assert ipc.app_is_running() is False


def test_window_lock_e_comando(data_dir):
    assert ipc.window_is_open() is False
    ipc.write_window_lock()  # grava o PID deste processo (vivo)
    assert ipc.window_is_open() is True
    ipc.clear_window_lock()
    assert ipc.window_is_open() is False
    ipc.write_window_command("config")
    assert ipc.read_window_command()["screen"] == "config"
    ipc.write_window_close()
    cmd = ipc.read_window_command()
    assert cmd["action"] == "close"
    assert cmd["ts"] > 0


def test_window_is_open_pid_morto(data_dir):
    (data_dir / "window.lock").write_text(str(PID_MORTO), encoding="utf-8")
    assert ipc.window_is_open() is False


# --- carimbo de mudança -------------------------------------------------------------


def test_change_token_de_arquivo_ausente(data_dir):
    assert ipc.change_token(data_dir / "metadata.jsonl") == ipc.NO_FILE


def test_change_token_so_muda_quando_o_arquivo_muda(data_dir):
    path = data_dir / "settings.json"
    path.write_text("{}", encoding="utf-8")
    antes = ipc.change_token(path)
    assert antes != ipc.NO_FILE
    assert ipc.change_token(path) == antes  # nada mudou: mesmo carimbo


def test_change_token_pega_gravacao_no_mesmo_tique_do_relogio(data_dir):
    path = data_dir / "settings.json"
    path.write_text("{}", encoding="utf-8")
    st = path.stat()
    antes = ipc.change_token(path)
    path.write_text('{"hotkey": "f9"}', encoding="utf-8")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))  # mtime igual ao de antes
    assert ipc.change_token(path) != antes  # o tamanho denuncia a mudança
