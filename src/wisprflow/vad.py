"""Detecção de voz (VAD) para o modo mãos-livres — Silero VAD v5.

Separação deliberada em duas camadas (ver docs/TEMPO_REAL.md §F3):

- **Lógica pura** (:class:`Chunker`, :class:`SegmentAssembler`, :func:`level_from_rms`)
  — sem modelo, testável com probabilidades sintéticas (convenção do repo: testes só
  de lógica pura).
- **Wrapper do modelo** (:class:`SileroVad`) — import lazy de ``silero_vad`` (mesmo
  padrão do torch em ``config``/``model``), roda na CPU (~0,3 ms por chunk de 32 ms,
  medido no POC; o XPU não entra aqui).

O loop com threads (fila de chunks → prob → assembler → fila de transcrição) vive na
sessão de ditado (``wisprflow.session``).
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np

from . import config

# O Silero VAD v5 exige chunks de EXATAMENTE 512 samples a 16 kHz (32 ms).
CHUNK = 512

DEFAULT_THRESHOLD = 0.5  # prob >= threshold conta como fala
DEFAULT_MIN_SILENCE_MS = 700  # silêncio contínuo que fecha o segmento
DEFAULT_MIN_SPEECH_MS = 250  # fala mais curta que isto é descartada (ruído/"hum")
DEFAULT_SPEECH_PAD_MS = 200  # pré/pós-rolo mantido em volta da fala
MAX_SEGMENT_S = 60.0  # fecha à força (não deixar 5 min entrarem de uma vez)


class Chunker:
    """Re-blocka um stream de arrays em blocos exatos de ``chunk`` samples.

    Com ``blocksize=512`` no InputStream isto é passthrough; existe como defesa para
    drivers que não honram o blocksize. Puro e sem alocação além do necessário.
    """

    def __init__(self, chunk: int = CHUNK):
        self._chunk = chunk
        self._rest = np.empty(0, dtype=np.float32)

    def push(self, arr: np.ndarray) -> list[np.ndarray]:
        data = np.concatenate([self._rest, np.asarray(arr, dtype=np.float32).reshape(-1)])
        out = []
        n = self._chunk
        for i in range(0, len(data) - n + 1, n):
            out.append(data[i : i + n])
        self._rest = data[len(out) * n :]
        return out

    def flush(self) -> np.ndarray | None:
        """Resto acumulado (< 1 chunk); ``None`` se vazio. Zera o estado."""
        rest, self._rest = self._rest, np.empty(0, dtype=np.float32)
        return rest if len(rest) else None


class SegmentAssembler:
    """Máquina de estados que monta segmentos de fala a partir de (chunk, prob).

    ``feed`` retorna ``(evento, audio)``:

    - ``("start", None)`` — primeira prob >= threshold (o segmento nasce com o
      pré-rolo de ``speech_pad_ms`` guardado num ring buffer);
    - ``("segment", np.ndarray)`` — fechou: ``min_silence_ms`` de silêncio contínuo
      (o rabo de silêncio é aparado até ``speech_pad_ms``) ou ``max_segment_s``
      atingido. Fala total < ``min_speech_ms`` é descartada (retorna ``("none", None)``
      e o estado reseta);
    - ``("none", None)`` — nada a reportar.
    """

    def __init__(
        self,
        *,
        threshold: float = DEFAULT_THRESHOLD,
        min_silence_ms: int = DEFAULT_MIN_SILENCE_MS,
        min_speech_ms: int = DEFAULT_MIN_SPEECH_MS,
        speech_pad_ms: int = DEFAULT_SPEECH_PAD_MS,
        max_segment_s: float = MAX_SEGMENT_S,
        sample_rate: int = config.SAMPLE_RATE,
        chunk: int = CHUNK,
    ):
        self._threshold = threshold
        chunk_ms = chunk / sample_rate * 1000.0
        self._pad_chunks = max(1, math.ceil(speech_pad_ms / chunk_ms))
        self._silence_chunks = max(1, math.ceil(min_silence_ms / chunk_ms))
        self._min_speech_samples = int(min_speech_ms / 1000.0 * sample_rate)
        self._max_samples = int(max_segment_s * sample_rate)
        self._ring: deque = deque(maxlen=self._pad_chunks)  # pré-rolo antes do start
        self._reset_segment()

    def _reset_segment(self) -> None:
        self._segment: list[np.ndarray] = []
        self._segment_samples = 0
        self._speech_samples = 0
        self._silence_run = 0
        self._active = False

    @property
    def speech_active(self) -> bool:
        """True entre o "start" e o fechamento do segmento (inclui o rabo de silêncio)."""
        return self._active

    def snapshot(self) -> list[np.ndarray]:
        """Cópia rasa dos chunks da fala em andamento — fonte da prévia ao vivo.

        Vazio quando não há segmento ativo. Seguro para ler de outra thread sob o
        GIL: o VadLoop só faz ``append`` na lista e ``list()`` copia atomicamente
        (mesmo contrato do ``Recorder.snapshot`` usado pela prévia do push-to-talk).
        """
        if not self._active:
            return []
        return list(self._segment)

    def feed(self, chunk: np.ndarray, prob: float) -> tuple[str, np.ndarray | None]:
        chunk = np.asarray(chunk, dtype=np.float32).reshape(-1)
        if not self._active:
            if prob >= self._threshold:
                self._segment = list(self._ring) + [chunk]
                self._segment_samples = sum(len(c) for c in self._segment)
                self._speech_samples = len(chunk)
                self._silence_run = 0
                self._active = True
                self._ring.clear()
                return "start", None
            self._ring.append(chunk)
            return "none", None

        self._segment.append(chunk)
        self._segment_samples += len(chunk)
        if prob >= self._threshold:
            self._silence_run = 0
            self._speech_samples += len(chunk)
        else:
            self._silence_run += 1

        if self._silence_run >= self._silence_chunks:
            return self._close(trim_tail=True)
        if self._segment_samples >= self._max_samples:
            return self._close(trim_tail=False)  # fechamento forçado: nada a aparar
        return "none", None

    def _close(self, *, trim_tail: bool) -> tuple[str, np.ndarray | None]:
        segment = self._segment
        if trim_tail and self._silence_run > self._pad_chunks:
            segment = segment[: len(segment) - (self._silence_run - self._pad_chunks)]
        speech_ok = self._speech_samples >= self._min_speech_samples
        self._reset_segment()
        if not speech_ok:
            return "none", None
        return "segment", np.concatenate(segment)

    def flush(self) -> np.ndarray | None:
        """Segmento em andamento (usuário clicou para parar no meio da fala).

        Retorna o áudio se a fala acumulada passa de ``min_speech_ms``; senão ``None``.
        Sempre reseta o estado.
        """
        if not self._active or not self._segment:
            self._reset_segment()
            return None
        segment, speech_ok = self._segment, self._speech_samples >= self._min_speech_samples
        self._reset_segment()
        return np.concatenate(segment) if speech_ok else None

    def reset(self) -> None:
        self._ring.clear()
        self._reset_segment()


class SileroVad:
    """Wrapper fino do modelo Silero (JIT, embutido no wheel — offline, MIT, ~2 MB)."""

    def __init__(self) -> None:
        self._model = None

    def load(self) -> None:
        """Carrega o modelo (lazy, idempotente). Levanta em falha — o chamador avisa."""
        if self._model is None:
            from silero_vad import load_silero_vad  # lazy: só na 1ª sessão mãos-livres

            self._model = load_silero_vad()

    def prob(self, chunk: np.ndarray) -> float:
        """Probabilidade de fala de um chunk de :data:`CHUNK` samples float32."""
        import torch

        tensor = torch.from_numpy(np.ascontiguousarray(chunk, dtype=np.float32))
        return float(self._model(tensor, config.SAMPLE_RATE).item())

    def reset(self) -> None:
        """Zera o estado recorrente do modelo (chamar no início de cada sessão)."""
        if self._model is not None:
            self._model.reset_states()


def paste_separator(prev_tail: str | None, nxt: str) -> str:
    """Separador entre colagens consecutivas da sessão mãos-livres (smart spacing).

    O Whisper não emite espaço à direita, então dois segmentos colados em sequência
    grudariam ("esperava.O deploy"). Regra: espaço simples, EXCETO quando não houve
    colagem anterior na sessão (``prev_tail`` vazio/None), quando a anterior já
    termina em espaço/quebra (ex.: "novo parágrafo" no fim do segmento) ou quando a
    próxima já começa com espaço/quebra (ex.: "Parágrafo." dito sozinho → "\\n\\n").
    """
    if not prev_tail or prev_tail[-1].isspace():
        return ""
    if not nxt or nxt[0].isspace():
        return ""
    return " "


def level_from_rms(rms: float, knee: float = 0.12) -> float:
    """Mapeia o RMS do microfone para o nível 0..1 do orb (saturação suave).

    Monotônica, 0 → 0, satura em 1 (RMS típico de fala fica em ~0,02–0,3;
    ``knee`` controla onde a curva "dobra"). Valores negativos clampam em 0.
    """
    if rms <= 0.0:
        return 0.0
    return 1.0 - math.exp(-rms / knee)


# Faixas do indicador de partículas: 7 faixas em escala log de 150 Hz a 4,5 kHz (onde
# está a energia da fala).
BAND_EDGES_HZ = tuple(150.0 * (4500.0 / 150.0) ** (i / 7) for i in range(8))


class BandMeter:
    """Energia de cada faixa da voz num bloco de áudio, 0..1 (anima o indicador).

    Cada faixa tem um piso de ruído próprio: desce na hora e sobe devagar (~0,6 dB/s),
    então o ruído de fundo constante vira 0 e só a fala acende as faixas. Uma instância
    por captura (o piso aprende o microfone e a sala daquela captura). Barato o bastante
    para o callback do PortAudio (uma FFT de 512 pontos).
    """

    _RISE_DB_PER_S = 0.6
    _RANGE_DB = 30.0
    _MARGIN_DB = 5.0

    def __init__(self, sample_rate: int = config.SAMPLE_RATE) -> None:
        self._sr = sample_rate
        self._floor: np.ndarray | None = None
        self._last = np.zeros(len(BAND_EDGES_HZ) - 1)
        self._cache: dict[int, tuple[np.ndarray, list]] = {}

    def feed(self, block) -> np.ndarray:
        """Níveis das 7 faixas para este bloco (um bloco curto demais repete o último)."""
        x = np.asarray(block, dtype=np.float64).reshape(-1)
        n = len(x)
        if n < 64:
            return self._last
        window, bins = self._plan(n)
        spec = np.abs(np.fft.rfft(x * window)) ** 2
        db = np.array([10 * np.log10(spec[lo:hi].mean() + 1e-12) for lo, hi in bins])
        if self._floor is None:
            self._floor = db.copy()
        else:
            rise = self._RISE_DB_PER_S * n / self._sr
            self._floor = np.where(db < self._floor, db, self._floor + rise)
        self._last = np.clip((db - self._floor - self._MARGIN_DB) / self._RANGE_DB, 0.0, 1.0)
        return self._last

    def _plan(self, n: int) -> tuple[np.ndarray, list]:
        plan = self._cache.get(n)
        if plan is None:
            hz_per_bin = self._sr / n
            bins = []
            for lo_hz, hi_hz in zip(BAND_EDGES_HZ, BAND_EDGES_HZ[1:], strict=False):
                lo = max(1, int(lo_hz / hz_per_bin))
                bins.append((lo, max(lo + 1, int(hi_hz / hz_per_bin))))
            plan = self._cache[n] = (np.hanning(n), bins)
        return plan
