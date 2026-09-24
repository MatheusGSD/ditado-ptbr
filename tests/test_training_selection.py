"""Testes da seleção de pares de treino e da análise de erros — lógica pura.

Cobrem que CORREÇÕES de ditado livre (ground_truth gravado pelo Histórico) viram
material de treino, junto com a leitura guiada. Sem torch/datasets (finetune não
é importado aqui — só o helper puro selection.training_text).
"""

import json

from wisprflow.training.error_analyzer import analyze_errors
from wisprflow.training.selection import training_text


def test_training_text_read_aloud():
    e = {"source": "read_aloud", "ground_truth": "olá mundo", "transcription": "ola mundo"}
    assert training_text(e) == "olá mundo"


def test_training_text_free_corrigido_entra():
    # Ditado livre corrigido no Histórico: ground_truth = correção do usuário.
    e = {"source": "free", "ground_truth": "reunião amanhã", "transcription": "reuniao amanha"}
    assert training_text(e) == "reunião amanhã"


def test_training_text_free_sem_correcao_excluido():
    # Sem correção (só a saída crua do modelo) → não entra em hard_only.
    e = {"source": "free", "transcription": "palpite do modelo"}
    assert training_text(e) is None


def test_training_text_soft_usa_transcription():
    e = {"source": "free", "transcription": "palpite do modelo"}
    assert training_text(e, hard_only=False) == "palpite do modelo"


def test_training_text_vazio_ou_so_espacos():
    assert training_text({}) is None
    assert training_text({"ground_truth": "   "}) is None


def test_analyze_errors_inclui_correcoes_de_ditado_livre(tmp_path):
    lines = [
        {
            "id": "1",
            "source": "read_aloud",
            "ground_truth": "vamos marcar a reunião",
            "transcription": "vamos marcar a reuniao",
        },
        {
            "id": "2",
            "source": "free",
            "ground_truth": "cancelar a reunião hoje",
            "transcription": "cancelar a reuniao hoje",
        },
        {"id": "3", "source": "free", "transcription": "sem correção aqui"},  # ignorada (sem gt)
    ]
    (tmp_path / "metadata.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", encoding="utf-8"
    )
    res = analyze_errors(tmp_path)
    assert res["entries_analyzed"] == 2  # read_aloud + free corrigido (não a sem-correção)
    assert "reunião" in res["summary"]
    assert res["words"]["reunião"]["error_rate"] == 1.0


def test_resultado_entregue_nunca_vira_rotulo():
    # A2/A3: final_text, paste_payload e polished são o que foi colado, não correção humana.
    e = {
        "source": "free",
        "transcription": "cru do modelo",
        "polished": "Polido.",
        "final_text": "Polido, com dicionário.",
        "paste_payload": " Polido, com dicionário.",
        "delivery": {"state": "sent", "attempts": 1, "at": 1.0},
    }
    assert training_text(e) is None
    assert training_text(e, hard_only=False) == "cru do modelo"
