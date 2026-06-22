"""Dicionário pessoal — termos do usuário (``dictionary.json`` em ``DATA_DIR``).

Duas aplicações, espelhando a Wispr Flow (ver ``docs/ROADMAP.md``, fase 4):

1. **Substituição determinística** (sempre-ligada, 100% offline): cada entrada com
   ``from`` reescreve esse trecho para ``to`` no texto transcrito — roda como último
   passo antes de colar. ``apply_replacements`` é puro (uma única regex).
2. **Vocabulário do polish** (só quando o polish está ligado): os ``to`` de todas as
   entradas viram contexto no prompt do LLM ("spells the way you do").
   ``vocabulary_terms`` extrai essa lista.

Modelo de dado — uma **lista** de entradas, com dois tipos (como o print deles):

    {"from": "git rab", "to": "git rebase"}        # mapeamento → substitui E entra no vocabulário
    {"from": "",        "to": "Helena Prado"}  # termo puro  → só vocabulário do polish

O store espelha ``settings.py`` (gravação atômica + leitura tolerante a falha) e só
depende de ``config`` (barato; nada de torch/áudio aqui). ``apply_replacements`` e
``vocabulary_terms`` são puros — recebem ``entries`` e não tocam disco — então o
``app`` pode ler o dicionário fresco a cada transcrição (edição na janela vale ao vivo).
"""

from __future__ import annotations

import difflib
import json
import os
import re
from pathlib import Path

from . import config

DICTIONARY_FILE: Path = config.DATA_DIR / "dictionary.json"
# Sugestões (fase 2) que o usuário dispensou — não voltam a ser sugeridas.
DISMISSED_FILE: Path = config.DATA_DIR / "dictionary_dismissed.json"

# Tetos defensivos: um arquivo editado à mão (ou de versão futura) não deve inflar o
# regex de substituição nem o prompt do polish. Entradas além do teto de itens são
# descartadas; termos (``from``/``to``) acima do teto de comprimento, idem.
MAX_ENTRIES = 500
MAX_TERM_LEN = 100

# Auto-sugestão (fase 2): só trechos curtos viram sugestão de dicionário — uma
# substituição maior que isto é reescrita de frase (domínio do polish), não termo.
MAX_SUGGESTION_WORDS = 4


# ---------------------------------------------------------------------------
# IO (espelha wisprflow.settings: leitura tolerante + gravação atômica)
# ---------------------------------------------------------------------------


def _read_list(path: Path) -> list:
    """Lê um JSON de lista; devolve [] em qualquer falha (arquivo/parse/tipo)."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []


def _write_json_atomic(path: Path, data) -> None:
    """Grava JSON de forma atômica (tmp + os.replace) para não corromper o arquivo."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Validação / saneamento (puro)
# ---------------------------------------------------------------------------


def normalize_entries(entries) -> list[dict]:
    """Sanea uma lista de entradas: trim, descarta ``to`` vazio, dedupe e tetos.

    Idempotente; roda na leitura e na gravação (e a UI pode chamá-la para validar
    server-side). Regras:
      - ``from``/``to`` viram ``str`` e sofrem ``strip``;
      - entrada sem ``to`` (após trim) é descartada — não serve para substituição
        nem para vocabulário;
      - termos acima de ``MAX_TERM_LEN`` são descartados;
      - duplicatas por ``(from.casefold(), to)`` são removidas (a 1ª vence);
      - no máximo ``MAX_ENTRIES`` entradas.
    Itens que não são ``dict`` são ignorados. Devolve sempre ``{"from", "to"}``.
    """
    if not isinstance(entries, list):
        return []
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for raw in entries:
        if not isinstance(raw, dict):
            continue
        frm = str(raw.get("from") or "").strip()
        to = str(raw.get("to") or "").strip()
        if not to:
            continue
        if len(frm) > MAX_TERM_LEN or len(to) > MAX_TERM_LEN:
            continue
        key = (frm.casefold(), to)
        if key in seen:
            continue
        seen.add(key)
        out.append({"from": frm, "to": to})
        if len(out) >= MAX_ENTRIES:
            break
    return out


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


def load() -> list[dict]:
    """Lê ``dictionary.json`` e devolve entradas saneadas ([] se ausente/corrompido)."""
    return normalize_entries(_read_list(DICTIONARY_FILE))


def save(entries) -> list[dict]:
    """Sanea ``entries``, grava de forma atômica e devolve o resultado salvo."""
    clean = normalize_entries(entries)
    _write_json_atomic(DICTIONARY_FILE, clean)
    return clean


def load_dismissed() -> list[dict]:
    """Sugestões dispensadas pelo usuário ([{from, to}]); não voltam a ser sugeridas.

    Reusa ``normalize_entries`` (mesmo trim/dedupe/descarte de ``to`` vazio + tetos) — a
    lista de dispensados quer exatamente a mesma forma, e os tetos a protegem de inflar.
    """
    return normalize_entries(_read_list(DISMISSED_FILE))


def add_dismissed(frm, to) -> list[dict]:
    """Registra ``(from, to)`` como dispensada (idempotente) e devolve a lista atualizada."""
    frm = str(frm or "").strip()
    to = str(to or "").strip()
    current = load_dismissed()
    if to and not any(d["from"].casefold() == frm.casefold() and d["to"] == to for d in current):
        current.append({"from": frm, "to": to})
        _write_json_atomic(DISMISSED_FILE, current)
    return current


# ---------------------------------------------------------------------------
# Substituição determinística (puro)
# ---------------------------------------------------------------------------


def apply_replacements(text: str, entries) -> str:
    r"""Aplica os mapeamentos ``from → to`` em ``text`` (puro, 100% offline).

    Uma única regex com alternância dos ``from`` escapados, fronteiras ``(?<!\w)``/
    ``(?!\w)`` (whole-word) e ``re.IGNORECASE``. Usa lookarounds em vez de ``\b`` para
    também casar termos cuja borda é pontuação (jargão como ``c#``/``.net``/``c++``, em
    que ``\b`` nunca dispararia). Ordena por comprimento decrescente (longest-match-first),
    para "git rebase" vencer "git" na mesma posição. O ``to`` é colado **verbatim**
    (substituição por função, sem interpretar ``\1``/``\g<>``). Entradas sem ``from``
    (vocabulário puro) são ignoradas aqui.
    """
    mapping: dict[str, str] = {}
    froms: list[str] = []
    for raw in entries if isinstance(entries, list) else []:
        if not isinstance(raw, dict):
            continue
        frm = str(raw.get("from") or "").strip()
        if not frm:
            continue  # vocabulário puro: não substitui nada
        key = frm.casefold()
        if key not in mapping:
            froms.append(frm)
        mapping[key] = str(raw.get("to") or "")
    if not froms:
        return text
    froms.sort(key=len, reverse=True)  # longest-match-first na alternância
    # (?<!\w)/(?!\w) = whole-word como \b, mas sem exigir que a borda do termo seja \w —
    # assim "c#"/".net"/"c++" tambem casam (com \b a fronteira ao lado da pontuacao some).
    alt = "|".join(re.escape(f) for f in froms)
    pattern = re.compile(r"(?<!\w)(?:" + alt + r")(?!\w)", re.IGNORECASE)
    # Substituição por FUNÇÃO (não string) → o `to` é colado verbatim, sem interpretar
    # \1/\g<>. O .get com fallback evita KeyError em divergências raras de case-folding
    # entre re.IGNORECASE e str.casefold (nunca derruba a colagem do ditado).
    return pattern.sub(lambda m: mapping.get(m.group(0).casefold(), m.group(0)), text)


# ---------------------------------------------------------------------------
# Vocabulário para o prompt do polish (puro)
# ---------------------------------------------------------------------------


def vocabulary_terms(entries) -> list[str]:
    """Os ``to`` de todas as entradas (ambos os tipos), dedup. e em ordem, p/ o polish."""
    terms: list[str] = []
    seen: set[str] = set()
    for raw in entries if isinstance(entries, list) else []:
        if not isinstance(raw, dict):
            continue
        to = str(raw.get("to") or "").strip()
        if not to or to in seen:
            continue
        seen.add(to)
        terms.append(to)
    return terms


# ---------------------------------------------------------------------------
# Auto-sugestão a partir das correções do Histórico (fase 2, puro)
# ---------------------------------------------------------------------------

_WORD_RE = re.compile(r"\w+")  # \w é unicode-aware para str (pega acentos do PT-BR)


def suggest_from_corrections(
    pairs, *, existing=None, dismissed=None, min_count=2, limit=20
) -> list[dict]:
    """Sugere entradas de mapeamento a partir de correções recorrentes do Histórico.

    ``pairs`` é um iterável de ``(cru, corrigido)`` — a saída do Whisper
    (``transcription``) e a correção do usuário (``ground_truth``). Alinha palavra a
    palavra (``difflib``) e coleta os trechos SUBSTITUÍDOS (cru → corrigido) como
    sugestões ``{"from", "to", "count"}``. Direção: o que o Whisper escreveu vira
    ``from``; o que o usuário quis, ``to``. Puro — não toca disco.

    Filtros: ignora trechos > ``MAX_SUGGESTION_WORDS`` (reescrita, não termo) e termos
    acima de ``MAX_TERM_LEN``; exclui o que já é mapeamento no dicionário (``existing``)
    ou foi dispensado (``dismissed``, iterável de ``(from, to)``); só devolve correções
    com ``count >= min_count``. Preserva a caixa do alvo (captura "matheus" → "Matheus").
    """
    existing_from = {
        (e.get("from") or "").strip().casefold()
        for e in (existing or [])
        if isinstance(e, dict) and (e.get("from") or "").strip()
    }
    dismissed_keys = {
        ((f or "").strip().casefold(), (t or "").strip()) for f, t in (dismissed or [])
    }
    counts: dict[tuple[str, str], int] = {}
    display: dict[tuple[str, str], str] = {}  # forma do `from` da 1ª ocorrência (legibilidade)
    for cru, corr in pairs:
        a = _WORD_RE.findall(cru or "")
        b = _WORD_RE.findall(corr or "")
        if not a or not b:
            continue
        # SequenceMatcher case-sensitive (a→b): assim correções de só-caixa (nome
        # próprio) viram `replace`, não `equal`.
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
            None, a, b, autojunk=False
        ).get_opcodes():
            if (
                tag != "replace"
                or (i2 - i1) > MAX_SUGGESTION_WORDS
                or (j2 - j1) > MAX_SUGGESTION_WORDS
            ):
                continue
            frm = " ".join(a[i1:i2])
            to = " ".join(b[j1:j2])
            if not frm or not to or frm == to or len(frm) > MAX_TERM_LEN or len(to) > MAX_TERM_LEN:
                continue
            key = (frm.casefold(), to)
            if key[0] in existing_from or key in dismissed_keys:
                continue
            counts[key] = counts.get(key, 0) + 1
            display.setdefault(key, frm)
    out = [
        {"from": display[k], "to": k[1], "count": c} for k, c in counts.items() if c >= min_count
    ]
    out.sort(key=lambda s: (-s["count"], s["from"].casefold(), s["to"]))
    return out[:limit]
