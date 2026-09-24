"""Gera frases adaptativas para a leitura guiada via OpenRouter.

O modelo vem de ``OPENROUTER_MODEL`` (variável de ambiente ou ``.env``) e, sem ela, de
``DEFAULT_MODEL``. A resposta é validada antes de entrar na fila: só frases com alguma
palavra-alvo, no formato pedido. Modelo indisponível, timeout ou resposta vazia
levantam ``GenerationError`` e a fila fica como estava.
"""

from __future__ import annotations

import json
import os
import re

from dotenv import load_dotenv

from .. import config

load_dotenv()

SENTENCES_FILE = config.SENTENCES_FILE

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
# Eleito por bench/eval_generator.py em 24/09/2026: mesma validade e cobertura do
# gemini-3.1-flash-lite, mais rápido (mediana 1,85 s × 2,27 s). O gemini-3.8-flash ficou
# fora: raciocínio ligado, 6,5× mais lento, sem ganho nesta tarefa. Reavaliar com o
# mesmo bench a cada lançamento que o bench/check_models.py apontar.
DEFAULT_MODEL = "google/gemini-3.5-flash-lite"
# Padrões antigos que saíram do ar. Um OPENROUTER_MODEL explícito com um deles continua
# sendo respeitado, mas gera aviso com a troca sugerida — o .env nunca é reescrito.
RETIRED_MODELS = {
    "google/gemini-2.0-flash-001": (
        "fora do ar (encerrado pela Google em 01/06/2026; ausente do catálogo do OpenRouter)"
    ),
}
REQUEST_TIMEOUT_S = 60.0  # por tentativa; o SDK repete uma vez em timeout/5xx/429
MAX_TARGET_WORDS = 20
MIN_WORDS, MAX_WORDS = 8, 15  # pedido ao modelo
WORD_SLACK = 3  # tolerância na validação: modelos erram a contagem por pouco

_SYSTEM_PROMPT = (
    "Você é um especialista em linguística do Português Brasileiro. "
    "Cria frases naturais para sessões de leitura em voz alta, "
    "focando em palavras foneticamente desafiadoras para sistemas de reconhecimento de voz."
)
_TOKEN_RE = re.compile(r"\w+(?:-\w+)*")
_LIST_MARKER_RE = re.compile(r"^(?:[-*•–]|\d{1,3}[.)]|\(\d{1,3}\))\s*")
# Letras/dígitos, espaço e pontuação básica. Qualquer outro símbolo reprova a linha.
_BASIC_TEXT_RE = re.compile(r"(?:[^\W_]|[\s.,;:!?…'\"()«»“”‘’–—-])+")
_QUOTES = "\"'“”«»‘’"
_TERMINAL = (".", "!", "?", "…")


class GenerationError(RuntimeError):
    """A geração falhou (rede, modelo ou resposta); a fila de frases fica intacta.

    Não herda de ``ValueError``: os chamadores tratam ``ValueError`` como falta da chave.
    """


def resolve_model() -> str:
    """Modelo da geração: ``OPENROUTER_MODEL`` explícito ou ``DEFAULT_MODEL``."""
    return (os.getenv("OPENROUTER_MODEL") or "").strip() or DEFAULT_MODEL


def retired_model_warning(model: str) -> str | None:
    """Aviso para um modelo explícito já aposentado; ``None`` para os demais."""
    reason = RETIRED_MODELS.get(model)
    if reason is None:
        return None
    return (
        f"OPENROUTER_MODEL={model} está {reason}. Troque no seu .env para "
        f"OPENROUTER_MODEL={DEFAULT_MODEL} ou apague a linha para usar o padrão."
    )


def build_prompt(words: list[str], n: int) -> str:
    return (
        f"Gere exatamente {n} frases em Português Brasileiro para leitura em voz alta.\n\n"
        f"Palavras que o modelo de transcrição está errando: {', '.join(words)}\n\n"
        "Requisitos:\n"
        "- Cada frase deve conter pelo menos uma das palavras problemáticas\n"
        "- Frases naturais e variadas (não repetitivas)\n"
        f"- Comprimento de {MIN_WORDS} a {MAX_WORDS} palavras\n"
        "- Apenas pontuação básica, sem símbolos\n"
        "- Termine cada frase com ponto final, de interrogação ou de exclamação\n"
        "- Uma frase por linha, sem numeração nem marcadores"
    )


def ends_with_terminal_punctuation(sentence: str) -> bool:
    return sentence.rstrip(_QUOTES + ")»").endswith(_TERMINAL)


def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.casefold())


def _targets(words: list[str]) -> list[tuple[str, ...]]:
    """Palavras-alvo normalizadas (o analisador as entrega com pontuação grudada)."""
    targets: list[tuple[str, ...]] = []
    for word in words:
        toks = tuple(_tokens(str(word)))
        if toks and toks not in targets:
            targets.append(toks)
    return targets


def _check_line(line: str, targets: list[tuple[str, ...]]) -> tuple[str, str | None]:
    """``(frase_limpa, motivo_da_recusa)``; motivo ``None`` = frase válida."""
    sentence = _LIST_MARKER_RE.sub("", line.strip())  # tolera numeração/marcador
    if len(sentence) >= 2 and sentence[0] in _QUOTES and sentence[-1] in _QUOTES:
        sentence = sentence[1:-1].strip()
    if not _BASIC_TEXT_RE.fullmatch(sentence):
        return sentence, "símbolo fora da pontuação básica"
    toks = _tokens(sentence)
    if not MIN_WORDS - WORD_SLACK <= len(toks) <= MAX_WORDS + WORD_SLACK:
        return sentence, f"{len(toks)} palavras"
    present = set(toks)
    if not any(all(t in present for t in target) for target in targets):
        return sentence, "sem palavra-alvo"
    # A frase vira referência da leitura guiada (WER com pontuação) e ground_truth do
    # treino; o Whisper pontua o fim da fala, então a referência também precisa.
    if not ends_with_terminal_punctuation(sentence):
        sentence += "."
    return sentence, None


def validate_sentences(
    raw: str, words: list[str], n: int
) -> tuple[list[str], list[tuple[str, str]]]:
    """Separa a resposta em frases válidas (até ``n``, sem repetição) e descartadas.

    Descartadas = ``[(linha, motivo)]``: sem palavra-alvo, fora do tamanho, com símbolos,
    repetida ou além das ``n`` pedidas.
    """
    targets = _targets(words)
    valid: list[str] = []
    rejected: list[tuple[str, str]] = []
    seen: set[tuple[str, ...]] = set()
    for line in (raw or "").splitlines():
        if not line.strip():
            continue
        sentence, reason = _check_line(line, targets)
        key = tuple(_tokens(sentence))
        if reason is None and key in seen:
            reason = "repetida"
        if reason is None and len(valid) >= n:
            reason = "além da quantidade pedida"
        if reason is None:
            valid.append(sentence)
            seen.add(key)
        else:
            rejected.append((line.strip(), reason))
    return valid, rejected


def _describe_failure(exc: Exception, model: str) -> str:
    """Mensagem em PT-BR para a falha da chamada (modelo, timeout, chave, créditos...)."""
    status = getattr(exc, "status_code", None)
    try:
        import openai

        timed_out = isinstance(exc, (openai.APITimeoutError, TimeoutError))
    except ImportError:  # cliente injetado sem o SDK instalado
        timed_out = isinstance(exc, TimeoutError)
    if timed_out:
        return (
            f"tempo esgotado esperando {model} no OpenRouter "
            f"(limite de {REQUEST_TIMEOUT_S:.0f} s por tentativa)"
        )
    if status == 404 or (status == 400 and "model" in str(exc).lower()):
        hint = f" (padrão atual: {DEFAULT_MODEL})" if model != DEFAULT_MODEL else ""
        return f"modelo {model} indisponível no OpenRouter{hint}; confira OPENROUTER_MODEL no .env"
    if status in (401, 403):
        return "o OpenRouter recusou a chave; confira OPENROUTER_API_KEY"
    if status == 402:
        return "sem créditos no OpenRouter"
    if status == 429:
        return "limite de requisições do OpenRouter; tente de novo em instantes"
    return f"falha ao chamar {model} no OpenRouter: {exc}"


def _response_text(response) -> str:
    try:
        return (response.choices[0].message.content or "").strip()
    except (AttributeError, IndexError, TypeError):
        return ""


def make_client():
    """Cliente do OpenRouter (SDK ``openai``) com o timeout e a nova tentativa da geração.

    ``ValueError`` sem ``OPENROUTER_API_KEY`` — os chamadores leem isso como falta da chave.
    """
    api_key = os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        raise ValueError(
            "OPENROUTER_API_KEY não configurada. "
            "Crie um arquivo .env com: OPENROUTER_API_KEY=sua_chave"
        )
    from openai import OpenAI

    return OpenAI(
        base_url=OPENROUTER_BASE_URL,
        api_key=api_key,
        timeout=REQUEST_TIMEOUT_S,
        max_retries=1,
    )


def request_sentences(
    problematic_words: list,
    n: int = 20,
    *,
    model: str | None = None,
    client=None,
) -> tuple[list[str], list[tuple[str, str]]]:
    """Pede ``n`` frases ao modelo e valida a resposta, SEM tocar na fila.

    Retorna ``(válidas, descartadas)``. ``client`` (opcional) é um cliente
    OpenAI-compatível — os testes injetam um falso; sem ele, usa ``make_client()``.
    """
    model = model or resolve_model()
    if client is None:
        client = make_client()

    words = [str(w) for w in problematic_words[:MAX_TARGET_WORDS]]
    if not _targets(words):
        raise GenerationError("nenhuma palavra-alvo utilizável para gerar frases")

    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": build_prompt(words, n)},
            ],
            temperature=0.8,
        )
    except Exception as exc:
        raise GenerationError(_describe_failure(exc, model)) from exc

    raw = _response_text(response)
    if not raw:
        raise GenerationError(f"o modelo {model} respondeu sem conteúdo")
    valid, rejected = validate_sentences(raw, words, n)
    if not valid:
        reasons = sorted({reason for _, reason in rejected})
        raise GenerationError(
            f"nenhuma frase válida na resposta de {model} "
            f"({len(rejected)} descartadas: {', '.join(reasons)})"
        )
    return valid, rejected


def generate_sentences(
    problematic_words: list, n: int = 20, *, model: str | None = None, client=None
) -> list:
    """Gera frases PT-BR com as palavras problemáticas e as acrescenta à fila.

    Só frases válidas entram na fila; em qualquer falha a fila fica como estava.
    """
    model = model or resolve_model()
    warning = retired_model_warning(model)
    if warning:
        print(f"Aviso: {warning}", flush=True)
    sentences, rejected = request_sentences(problematic_words, n, model=model, client=client)

    SENTENCES_FILE.parent.mkdir(parents=True, exist_ok=True)
    existing = _load_queue()
    existing.extend(sentences)
    _save_queue(existing)

    note = f" ({len(rejected)} descartadas na validação)" if rejected else ""
    print(f"{len(sentences)} frases geradas e adicionadas à fila{note}.")
    return sentences


def _load_queue() -> list:
    if not SENTENCES_FILE.exists():
        return []
    with open(SENTENCES_FILE, encoding="utf-8") as f:
        return json.load(f)


def _save_queue(sentences: list) -> None:
    SENTENCES_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(SENTENCES_FILE, "w", encoding="utf-8") as f:
        json.dump(sentences, f, ensure_ascii=False, indent=2)


def pop_sentences(n: int = 10) -> list:
    """Remove e retorna até n frases da fila."""
    sentences = _load_queue()
    batch = sentences[:n]
    _save_queue(sentences[n:])
    return batch


def queue_size() -> int:
    return len(_load_queue())


def main() -> None:
    from .error_analyzer import analyze_errors

    result = analyze_errors()
    if not result["summary"]:
        print("Sem dados de erro suficientes. Execute uma sessão de leitura primeiro.")
        return
    print(f"Palavras problemáticas: {result['summary'][:10]}")
    print(f"Modelo: {resolve_model()}")
    try:
        sentences = generate_sentences(result["summary"])
    except (GenerationError, ValueError) as exc:
        raise SystemExit(f"Erro: {exc}") from None
    for s in sentences:
        print(f"  • {s}")


if __name__ == "__main__":
    main()
