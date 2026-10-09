"""Telemetria dos ditados (F0/A4): latência agregada por estágio, modo e modelo.

Puro e sem dependências do projeto: a janela (``ui/api.latency_stats``) e o
``bench/latency_report.py`` resumem o histórico com ``summarize(entries)`` — a mesma
regra de agrupamento e de percentil (interpolação linear, sem numpy) — e só formatam
o resultado. Os ditados novos trazem ``model_info.polish`` (gravado pelo app); os
antigos só têm ``latency.polish_provider``, então o modo é deduzido e o modelo fica
"não registrado".
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

UNKNOWN_MODEL = "modelo não registrado"

STAGES = ("queue", "transcribe", "polish", "persist", "paste", "total")
"""Campos de ``latency`` (s) do soltar→colar, na ordem do pipeline; ``total`` soma todos."""


@dataclass(frozen=True)
class Distribution:
    """Amostras de um tempo (s), ordenadas e nunca vazias — crie com ``of()``."""

    values: tuple[float, ...]

    @classmethod
    def of(cls, values: Iterable[object]) -> Distribution | None:
        """Só os números de ``values``; ``None`` quando não sobra nenhum."""
        nums = sorted(v for v in values if isinstance(v, (int, float)))
        return cls(tuple(nums)) if nums else None

    @property
    def count(self) -> int:
        return len(self.values)

    @property
    def p50(self) -> float:
        return self._percentile(50)

    @property
    def p95(self) -> float:
        return self._percentile(95)

    @property
    def max(self) -> float:
        return float(self.values[-1])

    def _percentile(self, q: float) -> float:
        """Percentil ``q`` (0–100) por interpolação linear entre as amostras vizinhas."""
        data = self.values
        pos = (len(data) - 1) * (q / 100.0)
        lo = int(pos)
        hi = min(lo + 1, len(data) - 1)
        return float(data[lo] + (data[hi] - data[lo]) * (pos - lo))


@dataclass(frozen=True)
class LatencySummary:
    """Resumo do histórico. Grupo sem nenhum número não aparece (nem como chave)."""

    count: int  # ditados com telemetria (campo ``latency``)
    stages: dict[str, Distribution]  # estágio de ``STAGES`` → tempos, na ordem do pipeline
    audio: Distribution | None  # duração da fala (``latency.audio_s``)
    modes: dict[str, Distribution]  # rapido/polimento/direto → ``total``
    polish_models: dict[str, Distribution]  # "provedor · modelo" → ``polish``
    polish_outcomes: dict[str, int]  # changed/unchanged/"fallback: <motivo>" → ditados


def summarize(entries: Iterable[dict]) -> LatencySummary:
    """Agrega as entradas do histórico que têm ``latency`` (as antigas sem ela ficam de fora).

    Modos e modelos ficam em grupos separados: o rápido não se mistura com o polido, nem
    um candidato de polimento com outro (A4). Chaves dos grupos em ordem alfabética.
    """
    timed = [e for e in entries if isinstance(e, dict) and isinstance(e.get("latency"), dict)]
    modes: dict[str, list] = {}
    models: dict[str, list] = {}
    outcomes: Counter[str] = Counter()
    for e in timed:
        lat = e["latency"]
        modes.setdefault(_dictation_mode(e), []).append(lat.get("total"))
        key = _polish_key(e)
        if key:
            models.setdefault(key, []).append(lat.get("polish"))
        outcome = _polish_outcome(e)
        if outcome:
            outcomes[outcome] += 1
    stages = {s: Distribution.of(e["latency"].get(s) for e in timed) for s in STAGES}
    return LatencySummary(
        count=len(timed),
        stages={s: d for s, d in stages.items() if d},
        audio=Distribution.of(e["latency"].get("audio_s") for e in timed),
        modes=_groups(modes),
        polish_models=_groups(models),
        polish_outcomes=dict(sorted(outcomes.items())),
    )


def _groups(samples: dict[str, list]) -> dict[str, Distribution]:
    dists = {key: Distribution.of(vals) for key, vals in sorted(samples.items())}
    return {key: d for key, d in dists.items() if d}


def _polish_info(entry: dict) -> dict:
    info = entry.get("model_info")
    polish = info.get("polish") if isinstance(info, dict) else None
    return polish if isinstance(polish, dict) else {}


def _latency(entry: dict) -> dict:
    lat = entry.get("latency")
    return lat if isinstance(lat, dict) else {}


def _dictation_mode(entry: dict) -> str:
    """``rapido``, ``polimento`` ou ``direto`` (snippet/comando de texto, colado verbatim)."""
    mode = _polish_info(entry).get("mode")
    if isinstance(mode, str) and mode:
        return mode
    return "polimento" if "polish" in _latency(entry) else "rapido"  # registro antigo


def _polish_key(entry: dict) -> str | None:
    """``"provedor · modelo"`` de um ditado polido; ``None`` quando não houve LLM."""
    info = _polish_info(entry)
    provider = info.get("provider") or _latency(entry).get("polish_provider")
    if not provider or _dictation_mode(entry) != "polimento":
        return None
    return f"{provider} · {info.get('model') or UNKNOWN_MODEL}"


def _polish_outcome(entry: dict) -> str | None:
    """``changed``/``unchanged`` ou ``fallback: <motivo>``; ``None`` sem o registro."""
    info = _polish_info(entry)
    outcome = info.get("outcome")
    if outcome == "fallback":
        return f"fallback: {info.get('reason') or 'sem motivo'}"
    return outcome if isinstance(outcome, str) else None
