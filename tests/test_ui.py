"""Testes da camada de UI — apenas lógica pura (sem abrir pywebview/janela).

Cobrem o launcher (montagem do argv do processo da janela, dev vs. empacotado)
e a resolução do html. Seguem a convenção do repo: nada de modelo, áudio ou GUI.
"""

import re
import subprocess
import sys

import wisprflow.ui as ui
from wisprflow import particles
from wisprflow.ui import window


def test_importar_ui_nao_carrega_pywebview():
    # Importar o pacote da UI deve ser barato: pywebview só no processo da janela.
    assert "webview" not in sys.modules


def test_launch_window_argv_dev(monkeypatch):
    captured = {}

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr("wisprflow.ipc.window_is_open", lambda: False)

    ui.launch_window("config")

    assert captured["cmd"] == [sys.executable, "-m", "wisprflow.ui", "--tela", "config"]
    # stdio desacoplado para não prender a bandeja
    assert captured["kwargs"]["stdin"] == subprocess.DEVNULL
    assert captured["kwargs"]["stdout"] == subprocess.DEVNULL


def test_launch_window_sem_tela(monkeypatch):
    captured = {}
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **k: captured.setdefault("cmd", cmd))
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr("wisprflow.ipc.window_is_open", lambda: False)

    ui.launch_window()
    assert captured["cmd"] == [sys.executable, "-m", "wisprflow.ui"]


def test_launch_window_frozen_reexec(monkeypatch):
    captured = {}
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **k: captured.setdefault("cmd", cmd))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr("wisprflow.ipc.window_is_open", lambda: False)

    ui.launch_window("historico")
    # Build empacotado: re-executa o próprio binário em modo janela.
    assert captured["cmd"] == [sys.executable, "--janela", "--tela", "historico"]


def test_launch_window_dedup_quando_ja_aberta(monkeypatch):
    # Se já há janela aberta, não abre outra: manda comando de troca de tela.
    chamou = {"popen": False}
    cmd = {}
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: chamou.__setitem__("popen", True))
    monkeypatch.setattr("wisprflow.ipc.window_is_open", lambda: True)
    monkeypatch.setattr(
        "wisprflow.ipc.write_window_command", lambda s: cmd.__setitem__("screen", s)
    )

    ui.launch_window("config")

    assert chamou["popen"] is False
    assert cmd["screen"] == "config"


def test_html_path_existe():
    p = window._html_path()
    assert p.exists()
    assert p.name == "index.html"


def test_texto_que_cita_o_atalho_segue_o_configurado():
    # Visto no ensaio: "Segure Ctrl direito" fixo no HTML com o atalho em Shift esquerdo.
    html = window._html_path().read_text(encoding="utf-8")
    citacoes = re.findall(r"Segure <strong([^>]*)>", html)
    assert len(citacoes) >= 2  # Configurações e lista vazia
    assert all('class="hotkey-name"' in attrs for attrs in citacoes)


def test_screens_validas():
    assert window.SCREENS == ("historico", "config")


def _html() -> str:
    return window._html_path().read_text(encoding="utf-8")


def _seg(html: str, group_id: str) -> list[tuple[str, bool, str]]:
    """(valor, é o padrão, rótulo) de cada botão do segmentado ``group_id``."""
    bloco = re.search(rf'id="{group_id}">(.*?)</div>', html, re.S).group(1)
    return [
        (valor, bool(padrao), rotulo)
        for valor, padrao, rotulo in re.findall(
            r'data-value="([^"]+)"( data-default)?[^>]*>([^<]+)</button>', bloco
        )
    ]


def test_indicador_na_janela_espelha_o_particles():
    # Opções, limites e padrões da seção Indicador vêm do HTML ("Restaurar padrão" lê os
    # padrões dele): precisam bater com o particles, dono deles.
    html = _html()
    estilos = _seg(html, "ind-style")
    assert [v for v, _, _ in estilos] == list(particles.STYLES)
    assert {v: r for v, _, r in estilos} == particles.STYLE_LABELS
    assert [v for v, padrao, _ in estilos if padrao] == [particles.DEFAULT_STYLE]
    tons = _seg(html, "ind-tone")
    assert [v for v, _, _ in tons] == list(particles.TONES)
    assert {v: r for v, _, r in tons} == particles.TONE_LABELS
    assert [v for v, padrao, _ in tons if padrao] == [particles.DEFAULT_TONE]

    faixas = {
        "ind-size": ("indicator_dot_size", particles.DOT_SIZE_RANGE, particles.DEFAULT_DOT_SIZE),
        "ind-count": (
            "indicator_dot_count",
            particles.DOT_COUNT_RANGE,
            particles.DEFAULT_DOT_COUNT,
        ),
        "ind-voice": ("indicator_voice", particles.VOICE_RANGE, particles.DEFAULT_VOICE),
        "ind-gravity": ("indicator_gravity", particles.GRAVITY_RANGE, particles.DEFAULT_GRAVITY),
    }
    for input_id, (chave, (lo, hi), padrao) in faixas.items():
        tag = re.search(rf'<input type="range" id="{input_id}"[^>]*>', html).group(0)
        attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', tag))
        assert attrs["data-key"] == chave
        assert (float(attrs["min"]), float(attrs["max"])) == (lo, hi)
        assert float(attrs["value"]) == padrao
