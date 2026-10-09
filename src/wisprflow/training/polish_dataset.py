"""Exporta pares cru→limpo do ``metadata.jsonl`` para um JSONL de fine-tuning do polish.

A tarefa de polish é texto→texto: entra a transcrição CRUA do Whisper, sai a versão
LIMPA (pontuação/caixa corrigidas, cacoetes/hesitações removidos). Este módulo varre
o ``metadata.jsonl`` do flywheel e monta o dataset para treinar um LoRA dessa tarefa
(ver [[local-llm-polish-research]]). Lógica pura, testável sem torch/datasets.

Origem do "limpo", por prioridade de qualidade (ver também ``training/selection.py``):

1. ``ground_truth`` — correção VERIFICADA por humano no Histórico (sinal forte);
2. ``polished`` — saída do LLM-professor da nuvem, NÃO verificada (sinal fraco), só
   incluída com ``include_teacher=True`` (destilação: replica os acertos e os erros
   do professor).

Exclui leitura guiada (``source="read_aloud"`` — material do treinador do Whisper, não
do polish) e pares sem edição real (``limpo == cru``). O par verificado é regra da
entrada do histórico (``history.correction_pair``). O exemplo de treino usa o MESMO
``SYSTEM_PROMPT`` do ``polish.py`` em runtime, então o treino casa com a inferência.
"""

from __future__ import annotations

import json
from pathlib import Path

from .. import config, history, polish


def polish_pair(entry: dict, *, include_teacher: bool = False) -> tuple[str, str] | None:
    """Par ``(cru, limpo)`` de treino para ``entry``, ou ``None`` se não deve ser usado.

    ``include_teacher=False`` (padrão): só pares verificados por humano
    (``history.correction_pair``). ``include_teacher=True``: sem correção, aceita também
    o ``polished`` (saída do LLM, não verificada).
    """
    pair = history.correction_pair(entry)
    if pair is not None or not include_teacher or history.training_label(entry) is not None:
        return pair  # a correção manda — mesmo igual ao cru (aí não há par)
    if history.is_guided_reading(entry):
        return None
    raw = (entry.get("transcription") or "").strip()
    clean = (entry.get("polished") or "").strip()
    if not raw or not clean or clean == raw:
        return None
    return raw, clean


def _to_record(raw: str, clean: str, *, fmt: str, system_prompt: str) -> dict:
    """Serializa um par no formato ``"chat"`` (messages) ou ``"alpaca"`` (instruction/input/output)."""
    if fmt == "alpaca":
        return {"instruction": system_prompt, "input": raw, "output": clean}
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": raw})
    messages.append({"role": "assistant", "content": clean})
    return {"messages": messages}


def build_dataset(
    entries: list[dict],
    *,
    include_teacher: bool = False,
    fmt: str = "chat",
    system_prompt: str | None = None,
) -> list[dict]:
    """Constrói a lista de registros de treino a partir das entradas do metadata.

    ``system_prompt=None`` usa o prompt de runtime (``polish.SYSTEM_PROMPT``); ``""``
    omite o system (treina sem instrução fixa).
    """
    if system_prompt is None:
        system_prompt = polish.SYSTEM_PROMPT
    records = []
    for entry in entries:
        pair = polish_pair(entry, include_teacher=include_teacher)
        if pair is None:
            continue
        raw, clean = pair
        records.append(_to_record(raw, clean, fmt=fmt, system_prompt=system_prompt))
    return records


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="Exporta pares cru→limpo do metadata.jsonl para fine-tune (LoRA) do polish."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=config.DATA_DIR / "polish_dataset.jsonl",
        help="arquivo JSONL de saída (padrão: <DATA_DIR>/polish_dataset.jsonl)",
    )
    parser.add_argument(
        "--format", choices=["chat", "alpaca"], default="chat", help="formato de cada exemplo"
    )
    parser.add_argument(
        "--include-teacher",
        action="store_true",
        help="inclui pares do campo 'polished' (saída do LLM, NÃO verificada por humano)",
    )
    parser.add_argument(
        "--no-system", action="store_true", help="omite o system prompt nos exemplos"
    )
    args = parser.parse_args(argv)

    from ..storage import HistoryStore

    # Retrato sob o lock, sem o corpus de avaliação (docs/AVALIACAO.md).
    entries = HistoryStore().training_entries()
    system_prompt = "" if args.no_system else polish.SYSTEM_PROMPT
    records = build_dataset(
        entries, include_teacher=args.include_teacher, fmt=args.format, system_prompt=system_prompt
    )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        for record in records:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    verified = sum(
        1
        for e in entries
        if not history.is_guided_reading(e) and history.training_label(e) is not None
    )
    print(f"{len(records)} pares exportados para {args.output}")
    print(
        f"  verificados por humano: {verified} | professor (polished) incluído: {args.include_teacher}"
    )
    if not records:
        print(
            "  Nenhum par: corrija ditados no Histórico (gera ground_truth) ou use "
            "--include-teacher para aproveitar o campo 'polished'."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
