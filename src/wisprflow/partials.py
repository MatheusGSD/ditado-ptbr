"""Lógica pura das transcrições parciais ao vivo (prévia durante a gravação).

Display-only: o parcial alimenta apenas o overlay "● ouvindo" — o texto colado
continua vindo da transcrição do áudio completo ao soltar a tecla, então a prévia
nunca altera o resultado final. A parte com threads/modelo vive em
``app._partials_loop``; aqui ficam só funções puras e testáveis (numpy + config).
"""

from __future__ import annotations

import numpy as np

from . import config

# Janela máxima do parcial. Abaixo de 30 s para NUNCA cair no caminho long-form
# de model.transcribe (que é mais lento e muda o modo de decodificação).
MAX_WINDOW_S = 28.0

# Tamanho da cauda exibida no overlay (últimos ~70 caracteres do parcial).
TAIL_CHARS = 70


def build_window(
    frames: list,
    *,
    max_s: float = MAX_WINDOW_S,
    sample_rate: int = config.SAMPLE_RATE,
    min_duration_s: float = config.MIN_DURATION_S,
    silence_rms: float = config.SILENCE_RMS,
) -> np.ndarray | None:
    """Monta a janela de áudio de um snapshot de frames do Recorder.

    Concatena os frames (shape ``(n, 1)`` do sounddevice → 1-D) e mantém só os
    ÚLTIMOS ``max_s`` segundos. Retorna ``None`` quando não vale transcrever:
    sem frames, áudio mais curto que ``min_duration_s`` ou mais silencioso que
    ``silence_rms`` — os mesmos limiares do ditado final, que aqui também evitam
    alucinação do Whisper sobre silêncio.
    """
    if not frames:
        return None
    audio = np.concatenate(frames, axis=0)
    audio = np.asarray(audio, dtype=np.float32).reshape(-1)
    if len(audio) < int(sample_rate * min_duration_s):
        return None
    max_samples = int(sample_rate * max_s)
    if len(audio) > max_samples:
        audio = audio[-max_samples:]
    if float(np.sqrt(np.mean(audio**2))) < silence_rms:
        return None
    return audio


def tail(text: str, max_chars: int = TAIL_CHARS) -> str:
    """Cauda do parcial para o overlay: últimos ``max_chars``, cortada em palavra.

    Texto curto volta inalterado; truncado ganha prefixo ``…`` e o corte acontece
    numa fronteira de palavra quando possível (o fim da fala é o que interessa).
    """
    text = (text or "").strip()
    if len(text) <= max_chars:
        return text
    cut = text[-(max_chars - 1) :]
    space = cut.find(" ")
    if 0 <= space < len(cut) - 1:
        cut = cut[space + 1 :]
    return "…" + cut
