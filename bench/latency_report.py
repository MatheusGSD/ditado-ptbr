"""Relatório da telemetria F0 (dev-tooling) — P50/P95 por estágio do metadata.jsonl.

É este relatório que responde o gate da F2 (LocalAgreement): se as falas ≥30 s
aparecerem com frequência e a transcrição delas doer, a F2 sai do estacionamento
(docs/TEMPO_REAL.md). Também mostra onde o soltar→colar gasta o tempo (em jul/2026:
polish na nuvem > transcrição local).

Uso:  python bench/latency_report.py
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))  # importa o wisprflow como biblioteca

from wisprflow import config  # noqa: E402
from wisprflow.storage import HistoryStore  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

STAGES = ["queue", "transcribe", "polish", "persist", "paste", "total", "audio_s"]
BUCKETS = [(0, 5), (5, 10), (10, 30), (30, float("inf"))]


def pct(vals: list[float], p: float) -> float:
    """Percentil por interpolação linear (evita depender de numpy no dev-tooling)."""
    vals = sorted(vals)
    k = (len(vals) - 1) * p / 100
    f = int(k)
    c = min(f + 1, len(vals) - 1)
    return vals[f] + (vals[c] - vals[f]) * (k - f)


def main() -> int:
    path = config.METADATA_FILE
    if not path.exists():
        sys.exit(f"Sem metadata em {path} — dite pelo app primeiro.")
    # Retrato sob o lock: roda com o app aberto sem ler uma linha pela metade.
    snapshot = HistoryStore().snapshot().entries
    entries = [e["latency"] for e in snapshot if e.get("latency")]
    print(f"ditados com telemetria: {len(entries)} (de {path})")
    if not entries:
        return 0

    print(f"\n{'estágio':<12}{'n':>4}{'P50':>8}{'P95':>8}{'máx':>8}")
    for s in STAGES:
        vals = [e[s] for e in entries if isinstance(e.get(s), (int, float))]
        if vals:
            print(
                f"{s:<12}{len(vals):>4}{pct(vals, 50):>8.2f}{pct(vals, 95):>8.2f}{max(vals):>8.2f}"
            )

    providers: dict[str, list[float]] = {}
    for e in entries:
        p = e.get("polish_provider")
        if p and isinstance(e.get("polish"), (int, float)):
            providers.setdefault(p, []).append(e["polish"])
    if providers:
        print("\npolish por provider:")
        for p, vals in sorted(providers.items()):
            print(f"  {p}: n={len(vals)} P50={pct(vals, 50):.2f}s P95={pct(vals, 95):.2f}s")

    print("\npor duração do áudio (transcribe / total):")
    for lo, hi in BUCKETS:
        sel = [
            e
            for e in entries
            if isinstance(e.get("audio_s"), (int, float)) and lo <= e["audio_s"] < hi
        ]
        if not sel:
            continue
        tr = [e["transcribe"] for e in sel if isinstance(e.get("transcribe"), (int, float))]
        tot = [e["total"] for e in sel if isinstance(e.get("total"), (int, float))]
        label = f"≥{lo}s" if hi == float("inf") else f"{lo}–{hi}s"
        print(
            f"  {label:<8} n={len(sel):<4} transcribe P50={pct(tr, 50):.2f}s máx={max(tr):.2f}s"
            f" | total P50={pct(tot, 50):.2f}s máx={max(tot):.2f}s"
        )

    longas = [
        e for e in entries if isinstance(e.get("audio_s"), (int, float)) and e["audio_s"] >= 30
    ]
    print(f"\nfalas ≥30 s (caminho long-form, gate da F2): {len(longas)}")

    # Entrega (A2): quantos ditados colaram, falharam ou ficaram incertos.
    states = Counter(
        e["delivery"].get("state") for e in snapshot if isinstance(e.get("delivery"), dict)
    )
    if states:
        print("entrega: " + ", ".join(f"{s} {n}" for s, n in sorted(states.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
