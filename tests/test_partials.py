"""Testes da lógica pura dos parciais ao vivo (wisprflow.partials).

Só numpy — nada de modelo, áudio ou threads (o loop com modelo vive em
app._partials_loop e não é testado aqui, seguindo a convenção do repo).
"""

import numpy as np

from wisprflow import config
from wisprflow.partials import build_window, tail

SR = config.SAMPLE_RATE


def _sine(seconds: float, amp: float = 0.1) -> np.ndarray:
    t = np.linspace(0, seconds, int(SR * seconds), endpoint=False, dtype=np.float32)
    return (amp * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)


def test_build_window_vazio():
    assert build_window([]) is None


def test_build_window_curto_demais():
    # abaixo de MIN_DURATION_S → não vale transcrever
    frames = [_sine(config.MIN_DURATION_S / 2)]
    assert build_window(frames) is None


def test_build_window_silencio():
    # longo o bastante, mas silêncio (zeros) → gate de RMS (anti-alucinação)
    frames = [np.zeros((SR, 1), dtype=np.float32)]
    assert build_window(frames) is None


def test_build_window_audio_valido():
    out = build_window([_sine(2.0)])
    assert out is not None
    assert out.ndim == 1
    assert len(out) == SR * 2


def test_build_window_frames_2d_viram_1d():
    # sounddevice entrega frames (n, 1); a janela sai achatada
    frames = [_sine(1.0).reshape(-1, 1), _sine(1.0).reshape(-1, 1)]
    out = build_window(frames)
    assert out is not None
    assert out.ndim == 1
    assert len(out) == SR * 2


def test_build_window_mantem_so_a_cauda():
    # 40 s de áudio → só os ÚLTIMOS 28 s (nunca cai no caminho long-form >30 s)
    audio = _sine(40.0)
    out = build_window([audio])
    assert out is not None
    assert len(out) == int(SR * 28.0)
    np.testing.assert_array_equal(out, audio[-int(SR * 28.0) :])


def test_tail_curto_inalterado():
    assert tail("oi mundo") == "oi mundo"


def test_tail_trunca_em_palavra():
    text = "palavra " * 30  # bem acima do limite
    out = tail(text.strip(), max_chars=20)
    assert out.startswith("…")
    assert len(out) <= 20
    assert text.strip().endswith(out[1:])  # cauda é sufixo do original
    assert not out[1:].startswith(" ")  # corte em fronteira de palavra


def test_tail_vazio_e_none():
    assert tail("") == ""
    assert tail(None) == ""
