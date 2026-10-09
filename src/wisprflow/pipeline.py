"""Pipeline de ditado: da transcrição crua a uma ação ("desfazer") ou ao texto final.

Precedência — a primeira regra que casa encerra o pipeline:

1. **Comando de voz** de ditado inteiro ("apaga isso", "desfazer") → :class:`Undo`. É
   ação, não conteúdo: quem chama executa o desfazer e não cola nem salva nada.
2. **Comando de voz de texto** ("Parágrafo." dito sozinho → ``\\n\\n``) → esse texto,
   verbatim.
3. **Snippet** (o ditado inteiro é o gatilho) → o texto do snippet, verbatim: sem
   polimento (latência e risco à toa) e sem dicionário pessoal (o texto é do usuário,
   nunca passou pelo modelo de fala).
4. **Ditado normal** → polimento (pela porta, com o vocabulário do dicionário pessoal) →
   substituições do dicionário pessoal → comandos de voz inline ("novo parágrafo"/"nova
   linha" → quebras; último passo antes de colar).

Puro: não lê arquivos nem Configurações — quem chama lê o dicionário pessoal e os
snippets e entrega o polimento como uma porta (:data:`PolishPort`); o único efeito
colateral é chamar essa porta. Com uma transcrição crua em mãos, :func:`run` nunca
levanta: o passo que falha fica com o texto do passo anterior e deixa um aviso no log.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from . import commands, dictionary, snippets

# Porta de polimento: ``(transcrição crua, termos do dicionário pessoal) → (texto, info,
# latência)``. ``texto`` é o polido ou, em qualquer falha/desligado, a própria transcrição
# crua; ``info`` vira ``model_info["polish"]`` no histórico; ``latência`` traz ``polish``
# (segundos) e ``polish_provider`` SÓ quando um LLM foi de fato chamado. No app é
# ``polish.polish_dictation``; no bench, a resposta de um modelo candidato.
PolishPort = Callable[[str, list[str]], tuple[str, dict, dict]]

_T = TypeVar("_T")


@dataclass(frozen=True)
class Undo:
    """O ditado inteiro é o comando de voz "desfazer": nada a colar nem a salvar."""


@dataclass(frozen=True)
class FinalText:
    """O texto final de um ditado e o registro do polimento que o produziu."""

    text: str  # texto final: o que vai para a colagem
    polished: str | None  # texto do LLM, só quando mudou a transcrição crua (par do flywheel)
    polish_info: dict  # → model_info["polish"]: modo, provedor, modelo, desfecho, motivo
    latency: dict  # polish/polish_provider, só quando um LLM foi chamado; senão vazio


def run(
    raw: str,
    *,
    dictionary_entries: list[dict],
    snippet_entries: list[dict],
    polish_port: PolishPort,
) -> Undo | FinalText:
    """Decide o que fazer com a transcrição crua ``raw`` (não vazia) de um ditado.

    ``dictionary_entries``/``snippet_entries`` são as listas do usuário como
    ``dictionary.load()``/``snippets.load()`` as devolvem. ``polish_port`` só é chamada no
    ditado normal. Uma porta que levanta vale como polimento em fallback: segue com a
    transcrição crua e ``polish_info`` registra o motivo ``"erro: <tipo da exceção>"``.
    """
    action = _attempt(
        "[comando] match", "seguindo como ditado", lambda: commands.match_full_command(raw), None
    )
    if action == "undo":
        return Undo()

    verbatim = _attempt(
        "[comando] texto", "seguindo como ditado", lambda: commands.match_full_text(raw), None
    )
    if verbatim is None:
        verbatim = _attempt(
            "[snippets] match",
            "seguindo como ditado normal",
            lambda: snippets.match(raw, snippet_entries),
            None,
        )
    if verbatim is not None:  # colado verbatim: sem polimento nem dicionário pessoal
        return FinalText(verbatim, None, {"mode": "direto"}, {})

    terms = _attempt(
        "[dicionario] vocabulário",
        "polindo sem o vocabulário",
        lambda: dictionary.vocabulary_terms(dictionary_entries),
        [],
    )
    text, info, latency = _polish(raw, terms, polish_port)
    # O replace do dicionário é determinístico e reaplicável: NÃO entra como "polished"
    # (não contamina o sinal do LLM no flywheel).
    polished = text if text != raw else None
    text = _attempt(
        "[dicionario] substituição",
        "colando sem aplicar",
        lambda: dictionary.apply_replacements(text, dictionary_entries),
        text,
    )
    text = _attempt(
        "[comando] inline", "colando sem aplicar", lambda: commands.apply_inline(text), text
    )
    return FinalText(text, polished, info, latency)


def _polish(raw: str, terms: list[str], port: PolishPort) -> tuple[str, dict, dict]:
    """Chama a porta de polimento; se ela levantar, segue com a transcrição crua."""
    try:
        text, info, latency = port(raw, terms)
        if not isinstance(text, str):
            raise TypeError(f"polimento devolveu {type(text).__name__}, não texto")
        return text, dict(info), dict(latency)
    except Exception as exc:  # o polimento nunca trava o ditado
        print(f"[polish] erro inesperado ({exc!r}); usando transcrição crua", flush=True)
        info = {"mode": "polimento", "outcome": "fallback", "reason": f"erro: {type(exc).__name__}"}
        return raw, info, {}


def _attempt(label: str, then: str, step: Callable[[], _T], fallback: _T) -> _T:
    """Resultado de ``step()``; se falhar, avisa no log e devolve ``fallback``."""
    try:
        return step()
    except Exception as exc:  # um passo com defeito nunca derruba o ditado
        print(f"{label} falhou ({exc}); {then}", flush=True)
        return fallback
