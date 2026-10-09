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

from wisprflow import telemetry  # noqa: E402
from wisprflow.datadir import DataDir  # noqa: E402
from wisprflow.storage import HistoryStore  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

BUCKETS = [(0, 5), (5, 10), (10, 30), (30, float("inf"))]


def _p50_max(d: telemetry.Distribution | None) -> str:
    return f"P50={d.p50:.2f}s máx={d.max:.2f}s" if d else "sem dados"


def main() -> int:
    path = DataDir().metadata_file
    if not path.exists():
        sys.exit(f"Sem metadata em {path} — dite pelo app primeiro.")
    # Retrato sob o lock: roda com o app aberto sem ler uma linha pela metade.
    snapshot = HistoryStore().snapshot().entries
    # Percentis e grupos vêm do telemetry — a mesma regra do rodapé da janela.
    summary = telemetry.summarize(snapshot)
    print(f"ditados com telemetria: {summary.count} (de {path})")
    if not summary.count:
        return 0

    print(f"\n{'estágio':<12}{'n':>4}{'P50':>8}{'P95':>8}{'máx':>8}")
    rows = [(s, summary.stages.get(s)) for s in telemetry.STAGES] + [("audio_s", summary.audio)]
    for name, d in rows:
        if d:
            print(f"{name:<12}{d.count:>4}{d.p50:>8.2f}{d.p95:>8.2f}{d.max:>8.2f}")

    # A4: modos e modelos em separado — candidatos não se misturam no mesmo baseline.
    print("\ntotal por modo:")
    for mode, d in summary.modes.items():
        print(f"  {mode}: n={d.count} P50={d.p50:.2f}s P95={d.p95:.2f}s")
    if summary.polish_models:
        print("\npolimento por provedor · modelo:")
        for key, d in summary.polish_models.items():
            print(f"  {key}: n={d.count} P50={d.p50:.2f}s P95={d.p95:.2f}s")
    if summary.polish_outcomes:
        print("desfecho: " + ", ".join(f"{k} {n}" for k, n in summary.polish_outcomes.items()))

    print("\npor duração do áudio (transcribe / total):")
    entries = [e["latency"] for e in snapshot if isinstance(e.get("latency"), dict)]
    for lo, hi in BUCKETS:
        sel = [
            e
            for e in entries
            if isinstance(e.get("audio_s"), (int, float)) and lo <= e["audio_s"] < hi
        ]
        if not sel:
            continue
        tr = telemetry.Distribution.of(e.get("transcribe") for e in sel)
        tot = telemetry.Distribution.of(e.get("total") for e in sel)
        label = f"≥{lo}s" if hi == float("inf") else f"{lo}–{hi}s"
        print(f"  {label:<8} n={len(sel):<4} transcribe {_p50_max(tr)} | total {_p50_max(tot)}")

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
