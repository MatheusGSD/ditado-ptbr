"""Seleção de pares de treino a partir do metadata.jsonl (lógica pura).

Um par de treino é (áudio, texto-alvo) onde o alvo é texto VERIFICADO por humano —
ou seja, ``ground_truth``:

* leitura guiada (``source="read_aloud"``): ``ground_truth`` é a frase de referência;
* ditado livre corrigido no Histórico (``source="free"``): ``ground_truth`` é a
  correção do usuário (o ``Api.update_entry`` grava a correção em ``ground_truth``
  e PRESERVA a ``transcription`` original do Whisper).

Ditado livre SEM correção tem só ``transcription`` (o palpite do próprio modelo);
treinar nisso reforçaria erros, então não entra quando ``hard_only`` (padrão).

Sem dependências pesadas de propósito — testável sem torch/datasets.
"""

from __future__ import annotations


def training_text(entry: dict, hard_only: bool = True) -> str | None:
    """Texto-alvo de treino para ``entry``, ou ``None`` se não deve ser usado.

    ``hard_only=True`` (padrão): só pares verificados por humano (``ground_truth``
    presente). ``hard_only=False``: aceita também a transcrição crua como alvo.
    """
    gt = (entry.get("ground_truth") or "").strip()
    if hard_only:
        return gt or None
    return gt or (entry.get("transcription") or "").strip() or None
