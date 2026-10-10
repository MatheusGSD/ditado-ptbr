"""Comandos de voz — conjunto fixo, lógica pura de matching (PT-BR).

Dois tipos de comando, ambos determinísticos e 100% offline (nada de LLM):

- **Ditado-inteiro** (:data:`FULL_COMMANDS`): a fala completa É o comando —
  "apaga isso" / "apagar isso" / "desfazer" → ação ``"undo"`` (Ctrl+Z no app em
  foco, ver ``platform.clipboard.send_undo``). Nunca casa no meio de uma frase.
- **Inline** (:func:`apply_inline`): "novo parágrafo" → ``\\n\\n`` e "nova linha" →
  ``\\n``, substituídos DENTRO do ditado, como último passo antes de colar.

Este módulo é dono da :func:`normalize_utterance` (tolerância a caixa/pontuação
das bordas — o Whisper devolve "Apaga isso."), compartilhada com ``snippets``.
Puro de propósito: sem imports do projeto, testável por igualdade de strings.
"""

from __future__ import annotations

import re

# Comandos de ditado-inteiro → ação. Conjunto FIXO no v1 (sem UI de edição).
# A ação é um nome simbólico; quem executa é o app (ver app._process_audio).
# A lista cobre o que o Whisper REALMENTE produz (visto no metadata.jsonl):
# conjugações ("Apague isso.") e truncamento de fala curta ("apaga isso" rápido
# vira "Apaga.") — como ditado-INTEIRO o falso-positivo é raro.
FULL_COMMANDS = {
    "apaga isso": "undo",
    "apagar isso": "undo",
    "apague isso": "undo",
    "apaga": "undo",
    "apagar": "undo",
    "apague": "undo",
    "desfazer": "undo",
    "desfaz": "undo",
    "desfaça": "undo",
}

# Comandos de ditado-inteiro → TEXTO colado (sem polish/dicionário). "parágrafo"
# sozinho é o gesto natural do usuário para Enter-por-voz; NÃO vira comando
# inline ("parágrafo" no meio da frase é palavra comum demais).
FULL_TEXT_COMMANDS = {
    "parágrafo": "\n\n",
    "paragrafo": "\n\n",
    "novo parágrafo": "\n\n",
    "novo paragrafo": "\n\n",
    "nova linha": "\n",
}

# Comandos inline → texto de substituição. Variantes sem acento cobrem o caso de
# o Whisper (ou o polish) soltar "paragrafo". A vírgula logo antes da frase-comando também
# cai: é a pausa que o Whisper ouviu antes do comando, não pontuação do texto.
_INLINE_RE = re.compile(
    r"(?:\s*,)*\s*(?<!\w)(novo\s+par[áa]grafo|nova\s+linha)(?!\w)[ \t]*[,.;:!?…]*\s*",
    re.IGNORECASE,
)

# "apaga isso" em QUALQUER ponto do texto — junto com outras palavras é conteúdo. Só a
# frase de duas palavras: "desfazer"/"apaga" soltos são comuns demais no ditado, e o polish
# pode conjugá-los legitimamente ("desfazê-lo").
_UNDO_PHRASE_RE = re.compile(r"(?<!\w)apag(?:a|ar|ue)\s+isso(?!\w)", re.IGNORECASE)


def normalize_utterance(text: str) -> str:
    """Normaliza uma fala para matching: bordas sem pontuação, espaço único, casefold.

    ``\\w`` é unicode — acentos do PT-BR são preservados ("parágrafo" fica inteiro);
    só a pontuação/espaço/aspas das BORDAS cai. "  Minha Assinatura. " →
    "minha assinatura"; "APAGA ISSO!" → "apaga isso".
    """
    text = re.sub(r"^[\W_]+|[\W_]+$", "", text or "")
    text = re.sub(r"\s+", " ", text)
    return text.casefold()


def match_full_command(text: str) -> str | None:
    """Ação do comando quando a fala INTEIRA é um comando; ``None`` caso contrário.

    "por favor apaga isso" NÃO casa — comando embutido em frase é ditado normal.
    """
    return FULL_COMMANDS.get(normalize_utterance(text))


def match_full_text(text: str) -> str | None:
    """Texto a colar quando a fala INTEIRA é um comando de texto; ``None`` senão.

    Cobre o gesto "Parágrafo." dito sozinho → ``\\n\\n`` (e "nova linha" → ``\\n``).
    "novo parágrafo" sozinho também casa aqui (curto-circuito do fluxo normal).
    """
    return FULL_TEXT_COMMANDS.get(normalize_utterance(text))


def lost_command(raw: str, edited: str) -> bool:
    """True quando ``edited`` (o texto polido) perdeu um comando de voz dito em ``raw``.

    Guarda do polimento (``polish.check_output``). "apaga isso" junto com texto é
    conteúdo e precisa continuar lá — sem polish, ele sairia inteiro. "novo parágrafo" e
    "nova linha" podem seguir como frase ou já virar a quebra (efeito igual); o que vale
    é o resultado de :func:`apply_inline`, que não pode ter menos quebras que o cru.
    """
    raw, edited = raw or "", edited or ""
    if len(_UNDO_PHRASE_RE.findall(edited)) < len(_UNDO_PHRASE_RE.findall(raw)):
        return True
    return apply_inline(edited).count("\n") < apply_inline(raw).count("\n")


def apply_inline(text: str) -> str:
    """Substitui os comandos inline por quebras de linha.

    Semântica: come o whitespace ANTES da frase-comando, a frase, a pontuação
    IMEDIATAMENTE colada depois dela e o whitespace seguinte — mas NÃO a pontuação
    anterior (pertence à frase precedente): "hoje. Novo parágrafo. Amanhã" →
    "hoje.\\n\\nAmanhã". A exceção é a vírgula, que antes da quebra é só a pausa antes do
    comando: "Primeira linha, nova linha, segunda" → "Primeira linha\\nsegunda". Lookarounds
    impedem falso-positivo em "renova linha" /
    "nova linhagem". Sem recapitalização pós-quebra no v1 (o Whisper já capitaliza
    após ponto na maioria dos casos). Um ditado que é SÓ "Novo parágrafo." vira
    "\\n\\n" — Enter por voz, comportamento intencional.
    """

    def _sub(m: re.Match) -> str:
        phrase = re.sub(r"\s+", " ", m.group(1)).casefold()
        return "\n\n" if phrase.startswith("novo") else "\n"

    return _INLINE_RE.sub(_sub, text)
