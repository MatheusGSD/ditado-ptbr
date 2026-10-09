"""Snippets — gatilho falado → texto-modelo colado ("the stuff you shouldn't re-type").

Jeito Wispr (ver docs/inspiration/wispr-flow/04-snippets.png): o usuário salva um
texto que digita sempre (assinatura, prompt, e-mail de intro) sob um gatilho curto e
DIZ o gatilho para colar o texto completo. Regra do v1: o snippet dispara quando o
**ditado inteiro** é o gatilho (tolerante a caixa/pontuação das bordas via
``commands.normalize_utterance``) — nada de expansão no meio da frase.

Estrutura clonada de ``dictionary.py``: funções puras (recebem ``entries``) + store
fino em ``snippets.json`` (DATA_DIR), sanitização server-side; o I/O (leitura
tolerante, gravação atômica) fica com ``wisprflow.datadir``.
Precedência no pipeline: comando de voz > snippet > ditado normal (um gatilho igual a
um comando, ex. "desfazer", nunca dispara). O texto do snippet é AUTORAL (nunca passou
pelo Whisper), então cola verbatim — sem polish e sem replace do dicionário.
"""

from __future__ import annotations

from .commands import normalize_utterance
from .datadir import DataDir, read_json, write_json

MAX_SNIPPETS = 200  # teto defensivo (mesmo espírito do MAX_ENTRIES do dicionário)
MAX_TRIGGER_LEN = 100  # gatilho é curto, como um termo do dicionário
MAX_TEXT_LEN = 5000  # o texto-modelo é LONGO por natureza; teto só anti-inflação


def normalize_snippets(entries) -> list[dict]:
    """Sanitiza a lista de snippets (idempotente; sempre ``[{"trigger","text"}]``).

    Regras: trim; descarta gatilho/texto vazios, gatilho que normaliza para vazio
    (só pontuação nunca casaria) e itens acima dos tetos; dedupe pelo gatilho
    NORMALIZADO (a 1ª ocorrência vence); ignora itens que não são dict.
    """
    out: list[dict] = []
    seen: set[str] = set()
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        trigger = str(entry.get("trigger") or "").strip()
        text = str(entry.get("text") or "").strip()
        if not trigger or not text:
            continue
        if len(trigger) > MAX_TRIGGER_LEN or len(text) > MAX_TEXT_LEN:
            continue
        key = normalize_utterance(trigger)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append({"trigger": trigger, "text": text})
        if len(out) >= MAX_SNIPPETS:
            break
    return out


def load() -> list[dict]:
    """Snippets salvos, já sanitizados (``[]`` se o arquivo não existe/é inválido)."""
    return normalize_snippets(read_json(DataDir().snippets_file, list))


def save(entries) -> list[dict]:
    """Sanitiza, grava atômico e devolve o que foi salvo."""
    data = normalize_snippets(entries)
    write_json(DataDir().snippets_file, data)
    return data


def match(text: str, entries) -> str | None:
    """Texto-modelo quando o ditado INTEIRO é um gatilho; ``None`` caso contrário.

    Comparação pela fala normalizada ("Minha assinatura." casa "minha assinatura").
    O retorno é o ``text`` VERBATIM (quebras de linha incluídas).
    """
    key = normalize_utterance(text)
    if not key:
        return None
    for entry in entries:
        if normalize_utterance(entry.get("trigger") or "") == key:
            return entry.get("text")
    return None
