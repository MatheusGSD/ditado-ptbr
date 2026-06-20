import json

from wisprflow.training.error_analyzer import _word_level_errors, analyze_errors


def test_word_level_errors_detects_replacement():
    errs = _word_level_errors("o rato roeu", "o gato roeu")
    assert "rato" in errs
    assert "roeu" not in errs


def test_analyze_errors(tmp_path):
    rows = [
        {
            "source": "read_aloud",
            "ground_truth": "o rato roeu a roupa",
            "transcription": "o gato roeu a roupa",
        },
        {
            "source": "read_aloud",
            "ground_truth": "o rato comeu o queijo",
            "transcription": "o rato comeu o queijo",
        },
        # Ditado livre COM correção (ground_truth) agora também é analisado.
        {"source": "free", "ground_truth": "x y", "transcription": "x z"},
        # Ditado livre SEM correção (só transcription) continua ignorado.
        {"source": "free", "transcription": "apenas saida crua"},
    ]
    (tmp_path / "metadata.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )

    result = analyze_errors(dataset_dir=tmp_path)

    assert result["entries_analyzed"] == 3  # 2 read_aloud + 1 free corrigido (não a sem-correção)
    assert result["words"]["rato"]["total"] == 2
    assert result["words"]["rato"]["errors"] == 1
    assert "rato" in result["summary"]


def test_analyze_errors_missing_file(tmp_path):
    result = analyze_errors(dataset_dir=tmp_path / "inexistente")
    assert result == {"words": {}, "summary": [], "entries_analyzed": 0}
