"""Testes da lógica pura do VAD (wisprflow.vad) — sem modelo Silero.

Chunker/SegmentAssembler/level_from_rms são alimentados com arrays e probabilidades
sintéticas. O wrapper SileroVad (import lazy do modelo) NÃO é testado, seguindo a
convenção do repo (nada de modelo/áudio/GUI).
"""

import numpy as np

from wisprflow import config
from wisprflow.vad import CHUNK, Chunker, SegmentAssembler, level_from_rms, paste_separator

SR = config.SAMPLE_RATE
CHUNK_MS = CHUNK / SR * 1000.0  # 32 ms


def _chunk(value: float = 0.1) -> np.ndarray:
    return np.full(CHUNK, value, dtype=np.float32)


# ---------------------------------------------------------------- Chunker


def test_chunker_bloco_exato_passa_direto():
    c = Chunker()
    out = c.push(_chunk())
    assert len(out) == 1 and len(out[0]) == CHUNK
    assert c.flush() is None


def test_chunker_rebloca_e_guarda_resto():
    c = Chunker()
    out = c.push(np.zeros(1300, dtype=np.float32))
    assert [len(o) for o in out] == [CHUNK, CHUNK]
    rest = c.flush()
    assert rest is not None and len(rest) == 1300 - 2 * CHUNK


def test_chunker_acumula_entre_pushes():
    c = Chunker()
    assert c.push(np.zeros(300, dtype=np.float32)) == []
    out = c.push(np.zeros(300, dtype=np.float32))
    assert len(out) == 1  # 300 + 300 = 600 >= 512


def test_chunker_frames_2d():
    c = Chunker()
    out = c.push(np.zeros((CHUNK, 1), dtype=np.float32))  # shape do sounddevice
    assert len(out) == 1 and out[0].ndim == 1


# ---------------------------------------------------------- SegmentAssembler


def _feed_n(asm, n, prob, value=0.1):
    """Alimenta n chunks com a mesma prob; retorna o último evento não-"none"."""
    last = ("none", None)
    for _ in range(n):
        ev = asm.feed(_chunk(value), prob)
        if ev[0] != "none":
            last = ev
    return last


def test_assembler_start_na_primeira_prob_alta():
    asm = SegmentAssembler()
    assert asm.feed(_chunk(), 0.1) == ("none", None)
    assert not asm.speech_active
    ev, audio = asm.feed(_chunk(), 0.9)
    assert ev == "start" and audio is None
    assert asm.speech_active


def test_assembler_fecha_apos_min_silence_com_pads():
    pad_ms, silence_ms = 200, 700
    asm = SegmentAssembler(min_silence_ms=silence_ms, speech_pad_ms=pad_ms)
    pad_chunks = asm._pad_chunks  # ceil(200/32) = 7
    silence_chunks = asm._silence_chunks  # ceil(700/32) = 22

    # pré-rolo: silêncio suficiente para encher o ring
    _feed_n(asm, pad_chunks + 3, prob=0.1)
    # fala: 20 chunks (~640 ms, acima de min_speech)
    asm.feed(_chunk(), 0.9)  # start
    _feed_n(asm, 19, prob=0.9)
    # silêncio até fechar
    ev, audio = _feed_n(asm, silence_chunks, prob=0.1)
    assert ev == "segment" and audio is not None
    # comprimento: pré-pad + start + 19 de fala + rabo aparado até pad_chunks
    esperado = (pad_chunks + 20 + pad_chunks) * CHUNK
    assert len(audio) == esperado
    assert not asm.speech_active


def test_assembler_descarta_fala_curta():
    asm = SegmentAssembler(min_speech_ms=250)
    asm.feed(_chunk(), 0.9)  # start (~32 ms de fala, < 250 ms)
    ev, audio = _feed_n(asm, asm._silence_chunks, prob=0.1)
    assert (ev, audio) == ("none", None)  # descartado, sem segmento
    assert not asm.speech_active


def test_assembler_flush_no_meio_da_fala():
    asm = SegmentAssembler()
    asm.feed(_chunk(), 0.9)
    _feed_n(asm, 10, prob=0.9)  # ~350 ms de fala
    audio = asm.flush()
    assert audio is not None and len(audio) >= 11 * CHUNK
    assert asm.flush() is None  # estado resetado
    assert not asm.speech_active


def test_assembler_flush_fala_curta_descarta():
    asm = SegmentAssembler(min_speech_ms=250)
    asm.feed(_chunk(), 0.9)  # só 32 ms
    assert asm.flush() is None


def test_assembler_max_segment_fecha_a_forca():
    asm = SegmentAssembler(max_segment_s=1.0)  # 1 s p/ o teste
    asm.feed(_chunk(), 0.9)
    got = None
    for _ in range(200):  # bem mais que 1 s de chunks
        ev, audio = asm.feed(_chunk(), 0.9)
        if ev == "segment":
            got = audio
            break
    assert got is not None
    assert len(got) <= int(1.0 * SR) + CHUNK  # fechou em ~1 s


def test_assembler_threshold_custom():
    asm = SegmentAssembler(threshold=0.8)
    assert asm.feed(_chunk(), 0.7)[0] == "none"  # abaixo do custom
    assert asm.feed(_chunk(), 0.85)[0] == "start"


def test_assembler_reset():
    asm = SegmentAssembler()
    asm.feed(_chunk(), 0.9)
    asm.reset()
    assert not asm.speech_active
    assert asm.flush() is None


def test_assembler_snapshot_vazio_sem_fala_ativa():
    asm = SegmentAssembler()
    assert asm.snapshot() == []
    asm.feed(_chunk(), 0.1)  # silêncio (vai pro ring, não pro segmento)
    assert asm.snapshot() == []


def test_assembler_snapshot_da_fala_em_andamento():
    asm = SegmentAssembler()
    _feed_n(asm, 3, prob=0.1)  # pré-rolo no ring
    asm.feed(_chunk(), 0.9)  # start
    _feed_n(asm, 5, prob=0.9)
    snap = asm.snapshot()
    assert len(snap) == 3 + 1 + 5  # pré-rolo + start + fala
    assert all(len(c) == CHUNK for c in snap)


def test_assembler_snapshot_e_copia_e_zera_apos_fechar():
    asm = SegmentAssembler()
    asm.feed(_chunk(), 0.9)
    _feed_n(asm, 10, prob=0.9)
    snap = asm.snapshot()
    snap.append(_chunk())  # mutar a cópia não afeta o segmento interno
    assert len(asm.snapshot()) == 11
    _feed_n(asm, asm._silence_chunks, prob=0.1)  # fecha o segmento
    assert asm.snapshot() == []


# ------------------------------------------------------------ paste_separator


def test_paste_separator_gruda_vira_espaco():
    assert paste_separator("esperava.", "O deploy") == " "


def test_paste_separator_primeiro_segmento_sem_espaco():
    assert paste_separator(None, "Primeiro.") == ""
    assert paste_separator("", "Primeiro.") == ""


def test_paste_separator_anterior_termina_em_quebra_ou_espaco():
    assert paste_separator("resumo\n\n", "A reunião") == ""  # "novo parágrafo" no fim
    assert paste_separator("resumo ", "A reunião") == ""


def test_paste_separator_proximo_comeca_com_quebra():
    assert paste_separator("esperava.", "\n\n") == ""  # "Parágrafo." dito sozinho
    assert paste_separator("esperava.", "") == ""


# ------------------------------------------------------------ level_from_rms


def test_level_from_rms():
    assert level_from_rms(0.0) == 0.0
    assert level_from_rms(-1.0) == 0.0  # clampa negativo
    assert level_from_rms(10.0) <= 1.0  # satura
    assert level_from_rms(10.0) > 0.99
    # monotônica
    xs = [0.01, 0.05, 0.1, 0.2, 0.5]
    ys = [level_from_rms(x) for x in xs]
    assert ys == sorted(ys)
    assert all(0.0 <= y <= 1.0 for y in ys)
