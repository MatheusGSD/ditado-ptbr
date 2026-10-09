"""Seleção de pares de treino a partir do metadata.jsonl (lógica pura).

Um par de treino é (áudio, texto-alvo) onde o alvo é texto VERIFICADO por humano —
ou seja, ``ground_truth``:

* leitura guiada (``source="read_aloud"``): ``ground_truth`` é a frase de referência;
* ditado livre corrigido no Histórico (``source="free"``): ``ground_truth`` é a
  correção do usuário (o ``Api.update_entry`` grava a correção em ``ground_truth``
  e PRESERVA a ``transcription`` original do Whisper).

Ditado livre SEM correção tem só ``transcription`` (o palpite do próprio modelo);
treinar nisso reforçaria erros, então não entra quando ``hard_only`` (padrão).

O que é rótulo verificado é regra da entrada do histórico (``history.training_label``);
aqui fica só a escolha do treino do ASR. Sem dependências pesadas de propósito —
testável sem torch/datasets.
"""

from __future__ import annotations

from .. import history


def training_text(entry: dict, hard_only: bool = True) -> str | None:
    """Texto-alvo de treino para ``entry``, ou ``None`` se não deve ser usado.

    ``hard_only=True`` (padrão): só o rótulo verificado por humano
    (``history.training_label``). ``hard_only=False``: sem ele, aceita também a
    transcrição crua como alvo.
    """
    label = history.training_label(entry)
    if label is not None or hard_only:
        return label
    return (entry.get("transcription") or "").strip() or None
