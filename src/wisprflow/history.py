"""Entrada do histórico: as regras de um ditado salvo, num lugar só (lógica pura).

A entrada do histórico é o registro de um ditado no ``metadata.jsonl``: as versões do
texto, o áudio e a entrega. Tudo o que se decide olhando só para ela mora aqui — a
bandeja, a janela e o treino perguntam a este módulo em vez de cada um reler os campos
do seu jeito. Sem I/O: quem lê e grava o arquivo é o ``storage.HistoryStore``.

* **Entrada nova** (:class:`Dictation`, :func:`guided_reading_entry`): os campos na ordem
  do ``metadata.jsonl`` — o mesmo formato, venha de onde vier.
* **Versões** (:func:`view`): Original (transcrição crua) → Polido → Final (texto final)
  → Correção, na ordem do pipeline de ditado; vizinhas iguais se juntam ("Polido ·
  Final"). A exibida é a mais adiante que existir. Existir = texto não vazio, SEM
  ``strip``: o "\\n\\n" de um "Parágrafo." dito sozinho é texto final, não campo vazio.
* **Base da correção**: a correção anterior ou a transcrição crua — nunca o polido. A
  correção é rótulo de treino do modelo de fala e fonte das sugestões do dicionário
  pessoal; partir do polido a afastaria do que foi dito no áudio.
* **Predicados**: leitura guiada (fora do Histórico, não aceita correção), recolável
  (a entrega falhou ou ficou incerta), rótulo de treino e par de sugestão do dicionário.
* **Entrega**: pendente ao salvar antes de colar → enviada ou falhou depois da colagem;
  "Tentar colar novamente" soma uma tentativa; a pendente que sobrou de uma bandeja que
  morreu vira incerta — nada é colado de novo sozinho.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass, replace

# Origem da entrada (campo ``source``). Entrada sem o campo é ditado livre.
SOURCE_DICTATION = "free"
SOURCE_GUIDED_READING = "read_aloud"  # o ``ground_truth`` dela é a frase de referência

# Estados da entrega (campo ``delivery.state``). ``sent`` = atalho de colar enviado sem
# exceção — não confirma que o app externo inseriu o texto.
DELIVERY_PENDING = "pending"  # salvo, colagem em andamento
DELIVERY_SENT = "sent"
DELIVERY_FAILED = "failed"  # a colagem levantou exceção; o texto está salvo
DELIVERY_UNKNOWN = "unknown"  # a bandeja morreu durante a colagem

_ERROR_MAX_CHARS = 300

# Versões do texto, (campo, rótulo), na ordem do pipeline de ditado.
_VERSIONS = (
    ("transcription", "Original"),
    ("polished", "Polido"),
    ("final_text", "Final"),
    ("ground_truth", "Correção"),
)


# ----------------------------------------------------------------- entrada nova
@dataclass(frozen=True)
class Dictation:
    """Um ditado livre pronto para virar entrada do histórico.

    Montado uma vez, depois do pipeline de ditado; :meth:`entry` dá os campos de cada
    gravação — antes da colagem (entrega pendente) ou, se aquela falhou, depois dela.
    """

    transcription: str  # transcrição crua
    final_text: str  # texto final, sem o espaçamento do mãos-livres
    polished: str | None = None  # texto do polimento, só quando mudou a transcrição crua
    paste_payload: str | None = None  # o que foi colado; só é salvo quando difere do final
    model_info: Mapping | None = None  # ASR/dispositivo/adapter + modo e desfecho do polimento

    def entry(self, *, delivery: Mapping, latency: Mapping) -> dict:
        """Campos da entrada (sem ``id``/``audio``), na ordem do ``metadata.jsonl``.

        Nem o polido nem o texto final viram rótulo de treino (ver :func:`training_label`).
        """
        fields: dict = {
            "transcription": self.transcription,
            "source": SOURCE_DICTATION,
            "timestamp": time.time(),
        }
        if self.polished is not None:
            fields["polished"] = self.polished
        fields["latency"] = dict(latency)
        fields["final_text"] = self.final_text
        if self.paste_payload is not None and self.paste_payload != self.final_text:
            fields["paste_payload"] = self.paste_payload
        fields["delivery"] = dict(delivery)
        if self.model_info is not None:
            fields["model_info"] = dict(self.model_info)
        return fields


def guided_reading_entry(transcription: str, *, reference: str, wer: float) -> dict:
    """Campos de uma entrada de leitura guiada (sem ``id``/``audio``).

    ``reference`` é a frase lida: vai para ``ground_truth`` e é o rótulo de treino.
    """
    return {
        "transcription": transcription,
        "source": SOURCE_GUIDED_READING,
        "timestamp": time.time(),
        "ground_truth": reference,
        "wer": wer,
    }


# ---------------------------------------------------------------------- versões
@dataclass(frozen=True)
class Version:
    """Uma versão do texto — ou várias vizinhas iguais, juntas num rótulo só."""

    label: str  # "Original", "Polido · Final"...
    text: str
    final: bool  # inclui o texto final: o selo da entrega vai nela


@dataclass(frozen=True)
class EntryView:
    """O que o Histórico mostra de uma entrada."""

    text: str  # texto exibido ("" sem nenhuma versão)
    label: str  # rótulo da versão exibida: "Correção", "Final", "Polido" ou "Original"
    versions: tuple[Version, ...]  # na ordem do pipeline de ditado
    shown: int  # posição da versão exibida em ``versions`` (-1 sem nenhuma)
    edit_base: str  # de onde a correção parte
    final_recorded: bool  # False nas entradas antigas: o texto final não foi registrado
    corrected: bool  # o usuário escreveu uma correção
    delivery: str | None  # estado da entrega; None nas entradas antigas ou malformadas
    retryable: bool  # vale "Tentar colar novamente"


def view(entry: Mapping) -> EntryView:
    """As versões da entrada, a exibida, a base da correção e a entrega."""
    versions: list[Version] = []
    shown, label, text = -1, "Original", ""
    for field, field_label in _VERSIONS:
        value = _text(entry, field)
        if value is None:
            continue
        is_final = field == "final_text"
        if versions and versions[-1].text == value:
            prev = versions[-1]
            versions[-1] = replace(
                prev, label=f"{prev.label} · {field_label}", final=prev.final or is_final
            )
        else:
            versions.append(Version(field_label, value, is_final))
        shown, label, text = len(versions) - 1, field_label, value
    return EntryView(
        text=text,
        label=label,
        versions=tuple(versions),
        shown=shown,
        edit_base=_text(entry, "ground_truth") or entry.get("transcription") or "",
        final_recorded=_text(entry, "final_text") is not None,
        corrected=is_editable(entry) and _text(entry, "ground_truth") is not None,
        delivery=_delivery(entry).get("state"),
        retryable=is_retryable(entry),
    )


def repaste_text(entry: Mapping) -> str:
    """O que "Tentar colar novamente" cola: o texto final registrado (nas entradas
    antigas, sem ele, o texto exibido)."""
    return _text(entry, "final_text") or view(entry).text


# ------------------------------------------------------------------- predicados
def is_guided_reading(entry: Mapping) -> bool:
    """Leitura guiada: fica fora do Histórico; o ``ground_truth`` é a frase de referência."""
    return entry.get("source") == SOURCE_GUIDED_READING


def is_editable(entry: Mapping) -> bool:
    """Aceita correção no Histórico: todo ditado, nunca a leitura guiada (a correção
    sobrescreveria a frase de referência, que é o rótulo de treino dela)."""
    return not is_guided_reading(entry)


def is_retryable(entry: Mapping) -> bool:
    """Recolável: a entrega falhou ou ficou incerta. Só por clique do usuário."""
    return _delivery(entry).get("state") in (DELIVERY_FAILED, DELIVERY_UNKNOWN)


def training_label(entry: Mapping) -> str | None:
    """Rótulo de treino verificado por humano, sem espaços nas pontas; ``None`` se não há.

    É o ``ground_truth``: a correção de um ditado ou a frase de referência de uma
    leitura guiada. O polido e o texto final nunca são rótulo — ninguém os verificou.
    """
    return (entry.get("ground_truth") or "").strip() or None


def correction_pair(entry: Mapping) -> tuple[str, str] | None:
    """``(transcrição crua, correção)`` de um ditado corrigido de verdade, ou ``None``.

    Os dois sem espaços nas pontas, não vazios e diferentes. É a fonte das sugestões do
    dicionário pessoal e dos pares verificados do treino do polimento. A leitura guiada
    fica de fora: a frase de referência foi gerada para o usuário ler, não escrita por
    ele como correção do que o modelo ouviu.
    """
    if is_guided_reading(entry):
        return None
    raw = (entry.get("transcription") or "").strip()
    label = training_label(entry)
    if not raw or label is None or label == raw:
        return None
    return raw, label


# ---------------------------------------------------------------------- entrega
def delivery_pending() -> dict:
    """Entrega de um ditado salvo antes de colar: pendente, 1ª tentativa."""
    return _delivery_record(DELIVERY_PENDING, 1)


def delivery_pasted(*, sent: bool, error: str | None = None) -> dict:
    """Entrega depois da colagem do ditado: enviada ou falhou (com o erro), 1ª tentativa."""
    return _delivery_record(DELIVERY_SENT if sent else DELIVERY_FAILED, 1, error)


def delivery_retried(entry: Mapping, *, sent: bool, error: str | None = None) -> dict:
    """Entrega depois de "Tentar colar novamente" numa entrada recolável: +1 tentativa."""
    state = DELIVERY_SENT if sent else DELIVERY_FAILED
    return _delivery_record(state, _attempts(entry) + 1, error)


def delivery_interrupted(entry: Mapping) -> dict | None:
    """A entrega pendente que sobrou de uma bandeja que morreu vira incerta.

    Não dá para saber se o texto chegou ao app, então nada é colado de novo sozinho.
    ``None`` quando a entrega não estava pendente (nada muda).
    """
    delivery = _delivery(entry)
    if delivery.get("state") != DELIVERY_PENDING:
        return None
    return {**delivery, "state": DELIVERY_UNKNOWN}


# --------------------------------------------------------------------- internos
def _text(entry: Mapping, field: str) -> str | None:
    """Texto do campo, ou ``None`` se ausente/vazio. Sem ``strip``: "\\n\\n" é conteúdo."""
    value = entry.get(field)
    return value if isinstance(value, str) and value != "" else None


def _delivery(entry: Mapping) -> Mapping:
    """Campo ``delivery`` (``{}`` nas entradas antigas ou se estiver malformado)."""
    value = entry.get("delivery")
    return value if isinstance(value, Mapping) else {}


def _attempts(entry: Mapping) -> int:
    try:
        return max(0, int(_delivery(entry).get("attempts") or 0))
    except (TypeError, ValueError):
        return 0


def _delivery_record(state: str, attempts: int, error: str | None = None) -> dict:
    """Valor do campo ``delivery``: estado, tentativas, horário e, se houver, o erro."""
    record = {"state": state, "attempts": attempts, "at": round(time.time(), 3)}
    if error:
        record["error"] = error[:_ERROR_MAX_CHARS]
    return record
