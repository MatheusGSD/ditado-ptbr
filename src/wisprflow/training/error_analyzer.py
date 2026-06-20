"""Analisa erros de transcrição para identificar padrões problemáticos."""

from __future__ import annotations

import difflib
import json
from collections import defaultdict
from pathlib import Path

from .. import config


def _word_level_errors(reference: str, hypothesis: str) -> list:
    """Retorna palavras da referência que foram transcritas incorretamente."""
    ref_words = reference.lower().split()
    hyp_words = hypothesis.lower().split()
    matcher = difflib.SequenceMatcher(None, ref_words, hyp_words)
    errors = []
    for tag, i1, i2, _j1, _j2 in matcher.get_opcodes():
        if tag in ("replace", "delete"):
            errors.extend(ref_words[i1:i2])
    return errors


def analyze_errors(dataset_dir: str | Path | None = None) -> dict:
    """Lê metadata.jsonl e retorna análise de erros por palavra.

    Considera entradas com ``ground_truth`` E ``transcription`` — ou seja, leitura
    guiada (referência vs. saída do Whisper) e ditado livre corrigido no Histórico
    (correção do usuário vs. saída original). As palavras que diferem são os erros.
    """
    dataset_dir = Path(dataset_dir) if dataset_dir is not None else config.DATA_DIR
    metadata_file = dataset_dir / "metadata.jsonl"
    if not metadata_file.exists():
        return {"words": {}, "summary": [], "entries_analyzed": 0}

    word_stats = defaultdict(lambda: {"errors": 0, "total": 0})
    entries_analyzed = 0

    with open(metadata_file, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            entry = json.loads(line)
            ground_truth = entry.get("ground_truth", "")
            transcription = entry.get("transcription", "")
            # Precisa de ambos: o alvo verificado (ground_truth) e a saída do
            # modelo (transcription). Vale p/ read_aloud e correções de ditado livre.
            if not ground_truth or not transcription:
                continue

            ref_words = ground_truth.lower().split()
            for word in ref_words:
                word_stats[word]["total"] += 1

            for word in _word_level_errors(ground_truth, transcription):
                word_stats[word]["errors"] += 1

            entries_analyzed += 1

    # Calcula taxa de erro, filtra palavras com ocorrências suficientes
    words_analysis = {}
    for word, stats in word_stats.items():
        if stats["total"] >= 2:
            words_analysis[word] = {
                "errors": stats["errors"],
                "total": stats["total"],
                "error_rate": stats["errors"] / stats["total"],
            }

    summary = sorted(
        words_analysis.keys(),
        key=lambda w: words_analysis[w]["error_rate"],
        reverse=True,
    )[:30]

    return {
        "words": words_analysis,
        "summary": summary,
        "entries_analyzed": entries_analyzed,
    }


def main() -> None:
    result = analyze_errors()
    print(f"Entradas analisadas: {result['entries_analyzed']}")
    if result["summary"]:
        print("\nTop palavras problemáticas:")
        for word in result["summary"][:10]:
            s = result["words"][word]
            print(f"  {word}: {s['errors']}/{s['total']} erros ({s['error_rate']:.0%})")
    else:
        print("Sem dados suficientes. Execute sessões de leitura guiada primeiro.")


if __name__ == "__main__":
    main()
