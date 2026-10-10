"""Testes do canal entre a bandeja e a janela (``wisprflow.ipc``) — só arquivos.

A fixture ``data_dir`` (conftest) aponta o diretório de dados para uma pasta temporária:
a bandeja e a janela daqui são o próprio processo do teste (PID vivo).
"""

import json
import os
import re
import subprocess
import sys

import pytest

from wisprflow import ipc
from wisprflow.ui import window

PID_MORTO = 2**31 - 1  # PID improvável de existir


# --- estado do app ----------------------------------------------------------------


def _status_json(data_dir) -> dict:
    return json.loads((data_dir / "status.json").read_text(encoding="utf-8"))


def test_status_write_read_clear(data_dir):
    ipc.write_app_lock()  # a bandeja é este processo (vivo)
    ipc.write_status(ipc.ERRO, "detalhe")
    assert _status_json(data_dir)["pid"] == os.getpid()
    assert ipc.read_status() == {
        "state": "erro",
        "detail": "detalhe",
        "label": "erro",
        "kind": "rec",
    }
    ipc.clear_status()
    assert ipc.read_status()["state"] == ipc.PARADO


def test_status_leva_so_o_progresso_do_contrato(data_dir):
    ipc.write_app_lock()
    ipc.write_status(
        ipc.CARREGANDO, progress={"phase": "download", "progress": 0.5, "state": "x", "lixo": 1}
    )
    assert "lixo" not in _status_json(data_dir)
    s = ipc.read_status()
    assert s["state"] == "carregando"  # o progresso não sobrescreve o estado
    assert s["phase"] == "download" and s["progress"] == 0.5


# Regra de vida única: "bandeja viva" = app.lock com PID vivo (a da instância única).


def test_sem_bandeja_viva_o_estado_e_parado(data_dir):
    ipc.write_status(ipc.GRAVANDO)  # status de um PID vivo, mas sem app.lock
    assert ipc.read_status() == {"state": "parado", "detail": "", "label": "parado", "kind": "off"}


def test_lock_orfao_vale_parado_mesmo_com_status(data_dir):
    (data_dir / "app.lock").write_text(str(PID_MORTO), encoding="utf-8")
    ipc.write_status(ipc.GRAVANDO)
    assert ipc.read_status()["state"] == ipc.PARADO


def test_status_da_bandeja_anterior_nao_vale_para_a_viva(data_dir):
    ipc.write_app_lock()  # bandeja nova, viva, que ainda não publicou
    (data_dir / "status.json").write_text(
        json.dumps({"state": "gravando", "pid": PID_MORTO}), encoding="utf-8"
    )
    assert ipc.read_status()["state"] == ipc.PARADO


def test_bandeja_viva_sem_status_publicado_e_parado(data_dir):
    ipc.write_app_lock()
    assert ipc.read_status()["state"] == ipc.PARADO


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


# Como cada estado aparece: o Python decide o rótulo e a bolinha, o JS só pinta.


def test_todo_estado_tem_rotulo_e_bolinha():
    assert set(ipc.DISPLAY) == set(ipc.STATES)
    assert {kind for _, kind in ipc.DISPLAY.values()} <= set(ipc.KINDS)


def test_rotulos_de_cada_estado():
    assert {state: label for state, (label, _) in ipc.DISPLAY.items()} == {
        "aguardando": "offline",  # tudo roda na máquina: a proposta do produto
        "gravando": "gravando",
        "maos-livres": "mãos-livres",
        "transcrevendo": "transcrevendo",
        "polindo": "polindo",
        "carregando": "carregando",
        "erro": "erro",
        "parado": "parado",
    }


def test_read_status_traz_rotulo_e_bolinha(data_dir):
    ipc.write_app_lock()
    ipc.write_status(ipc.POLINDO)
    s = ipc.read_status()
    assert (s["state"], s["label"], s["kind"]) == ("polindo", "polindo", "busy")
    ipc.write_status(ipc.AGUARDANDO)
    assert ipc.read_status()["kind"] == "idle"


def test_repouso_so_diz_offline_se_o_texto_nao_sai_da_maquina(data_dir):
    ipc.write_app_lock()
    ipc.write_status(ipc.AGUARDANDO)
    assert ipc.read_status()["label"] == "offline"
    s = ipc.read_status(online=True)  # polimento na nuvem
    assert (s["state"], s["label"], s["kind"]) == ("aguardando", "online", "idle")
    ipc.write_status(ipc.GRAVANDO)
    assert ipc.read_status(online=True)["label"] == "gravando"  # só o repouso muda


def test_estado_fora_do_vocabulario_aparece_como_aguardando(data_dir):
    ipc.write_app_lock()
    ipc.write_status("estado-de-outra-versao")
    s = ipc.read_status()
    assert s["state"] == "estado-de-outra-versao"
    assert (s["label"], s["kind"]) == ipc.DISPLAY[ipc.AGUARDANDO]


def test_a_janela_pinta_toda_bolinha_do_contrato():
    html = window._html_path().read_text(encoding="utf-8")
    classes = re.search(r"const DOT_CLASSES = \{([^}]*)\}", html).group(1)
    assert set(re.findall(r"(\w+):", classes)) == set(ipc.KINDS) - {"idle"}  # idle = verde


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
    assert ipc.pid_alive(2**40) is False  # lock corrompido: não cabe num PID


@pytest.mark.skipif(sys.platform != "win32", reason="handle de processo é do Windows")
def test_processo_morto_nao_vale_vivo_mesmo_com_handle_aberto():
    # Visto no ensaio: a bandeja morreu, mas o processo seguia "abrível" (alguém segurava
    # um handle) e a nova instância recusava subir com "já está em execução".
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert ipc.pid_alive(child.pid) is True
        child.kill()
        child.wait(timeout=10)  # o Popen ainda segura o handle do processo morto
        assert ipc.pid_alive(child.pid) is False
    finally:
        if child.poll() is None:
            child.kill()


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
