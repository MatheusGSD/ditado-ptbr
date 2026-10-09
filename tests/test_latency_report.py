"""Relatório de latência (``bench/latency_report.py``) sobre um histórico de mentira."""

import importlib.util
import json
from pathlib import Path

from wisprflow import config

_SCRIPT = Path(__file__).resolve().parents[1] / "bench" / "latency_report.py"
_spec = importlib.util.spec_from_file_location("latency_report", _SCRIPT)
lr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lr)


def test_relatorio_por_estagio_modo_modelo_e_duracao(tmp_path, monkeypatch, capsys):
    polido = {"mode": "polimento", "provider": "openrouter", "model": "g/m", "outcome": "changed"}
    entries = [
        {
            "latency": {"total": 2.0, "transcribe": 1.0, "audio_s": 4.0},
            "model_info": {"polish": {"mode": "rapido"}},
        },
        {
            "latency": {"total": 4.0, "transcribe": 3.0, "polish": 1.5, "audio_s": 35.0},
            "model_info": {"polish": polido},
            "delivery": {"state": "sent"},
        },
        {"latency": {"audio_s": 7.0}},  # faixa sem tempo de transcrição: não quebra
        {"transcription": "antiga, sem telemetria"},
    ]
    (tmp_path / "metadata.jsonl").write_text(
        "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries), encoding="utf-8"
    )
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "METADATA_FILE", tmp_path / "metadata.jsonl")

    assert lr.main() == 0
    lines = capsys.readouterr().out.splitlines()

    assert lines[0].startswith("ditados com telemetria: 3 ")
    for expected in (
        "transcribe     2    2.00    2.90    3.00",
        "polish         1    1.50    1.50    1.50",
        "audio_s        3    7.00   32.20   35.00",
        "  polimento: n=1 P50=4.00s P95=4.00s",
        "  rapido: n=1 P50=2.00s P95=2.00s",
        "  openrouter · g/m: n=1 P50=1.50s P95=1.50s",
        "desfecho: changed 1",
        "  0–5s     n=1    transcribe P50=1.00s máx=1.00s | total P50=2.00s máx=2.00s",
        "  5–10s    n=1    transcribe sem dados | total sem dados",
        "falas ≥30 s (caminho long-form, gate da F2): 1",
        "entrega: sent 1",
    ):
        assert expected in lines
