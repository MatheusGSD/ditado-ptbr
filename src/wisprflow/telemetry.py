"""Leitura da telemetria de um ditado (A4): modo, modelo e desfecho do polimento.

Puro e sem dependências do projeto: a janela (``ui/api.latency_stats``) e o
``bench/latency_report.py`` agrupam os ditados pela mesma regra. Os ditados novos
trazem ``model_info.polish`` (gravado pelo app); os antigos só têm
``latency.polish_provider``, então o modo é deduzido e o modelo fica "não registrado".
"""

from __future__ import annotations

UNKNOWN_MODEL = "modelo não registrado"


def _polish_info(entry: dict) -> dict:
    info = entry.get("model_info")
    polish = info.get("polish") if isinstance(info, dict) else None
    return polish if isinstance(polish, dict) else {}


def _latency(entry: dict) -> dict:
    lat = entry.get("latency")
    return lat if isinstance(lat, dict) else {}


def dictation_mode(entry: dict) -> str:
    """``rapido``, ``polimento`` ou ``direto`` (snippet/comando de texto, colado verbatim)."""
    mode = _polish_info(entry).get("mode")
    if isinstance(mode, str) and mode:
        return mode
    return "polimento" if "polish" in _latency(entry) else "rapido"  # registro antigo


def polish_key(entry: dict) -> str | None:
    """``"provedor · modelo"`` de um ditado polido; ``None`` quando não houve LLM."""
    info = _polish_info(entry)
    provider = info.get("provider") or _latency(entry).get("polish_provider")
    if not provider or dictation_mode(entry) != "polimento":
        return None
    return f"{provider} · {info.get('model') or UNKNOWN_MODEL}"


def polish_outcome(entry: dict) -> str | None:
    """``changed``/``unchanged`` ou ``fallback: <motivo>``; ``None`` sem o registro."""
    info = _polish_info(entry)
    outcome = info.get("outcome")
    if outcome == "fallback":
        return f"fallback: {info.get('reason') or 'sem motivo'}"
    return outcome if isinstance(outcome, str) else None
