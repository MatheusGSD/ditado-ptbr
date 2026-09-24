"""Checagens de fidelidade do bench de polimento (``bench/eval_polish_corpus.py``) — sem rede."""

import importlib.util
import sys
from pathlib import Path

_BENCH = Path(__file__).resolve().parents[1] / "bench"
sys.path.insert(0, str(_BENCH))  # o script importa lineup.py do próprio bench/
_spec = importlib.util.spec_from_file_location(
    "eval_polish_corpus", _BENCH / "eval_polish_corpus.py"
)
epc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(epc)


def test_polimento_fiel_nao_marca_nada():
    raw = "então tipo não dá pra subir o deploy dia 10 às 14h30 né"
    out = "Não dá pra subir o deploy dia 10 às 14h30."
    assert epc.fidelity_flags(raw, out) == []


def test_marca_negacao_perdida_numero_sumido_e_tamanho():
    raw = "não quero que o relatório de 2025 saia antes de sexta de jeito nenhum ok"
    assert epc.fidelity_flags(raw, "Quero que o relatório saia antes de sexta.") == [
        "negação a menos",
        "número sumiu: ['2025']",
        "tamanho x0.58",  # 42 de 72 caracteres
    ]
