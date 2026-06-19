"""Gera frases adaptativas usando Gemini Flash via OpenRouter."""

from __future__ import annotations

import json
import os

from dotenv import load_dotenv

from .. import config

load_dotenv()

SENTENCES_FILE = config.SENTENCES_FILE

# Verifique modelos disponíveis em https://openrouter.ai/models?q=gemini+flash
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "google/gemini-2.0-flash-001")

_SYSTEM_PROMPT = (
    "Você é um especialista em linguística do Português Brasileiro. "
    "Cria frases naturais para sessões de leitura em voz alta, "
    "focando em palavras foneticamente desafiadoras para sistemas de reconhecimento de voz."
)


def generate_sentences(problematic_words: list, n: int = 20) -> list:
    """Gera frases PT-BR contendo as palavras problemáticas via Gemini Flash."""
    api_key = os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        raise ValueError(
            "OPENROUTER_API_KEY não configurada. "
            "Crie um arquivo .env com: OPENROUTER_API_KEY=sua_chave"
        )

    from openai import OpenAI

    client = OpenAI(base_url="https://openrouter.ai/api/v1", api_key=api_key)

    words_str = ", ".join(problematic_words[:20])
    prompt = (
        f"Gere exatamente {n} frases em Português Brasileiro para leitura em voz alta.\n\n"
        f"Palavras que o modelo de transcrição está errando: {words_str}\n\n"
        "Requisitos:\n"
        "- Cada frase deve conter pelo menos uma das palavras problemáticas\n"
        "- Frases naturais e variadas (não repetitivas)\n"
        "- Comprimento de 8 a 15 palavras\n"
        "- Apenas pontuação básica, sem símbolos\n"
        "- Uma frase por linha, sem numeração nem marcadores"
    )

    response = client.chat.completions.create(
        model=OPENROUTER_MODEL,
        messages=[
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        temperature=0.8,
    )

    raw = response.choices[0].message.content.strip()
    sentences = [line.strip() for line in raw.splitlines() if line.strip()]

    # Adiciona à fila existente
    SENTENCES_FILE.parent.mkdir(parents=True, exist_ok=True)
    existing = _load_queue()
    existing.extend(sentences)
    _save_queue(existing)

    print(f"{len(sentences)} frases geradas e adicionadas à fila.")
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
    if result["summary"]:
        print(f"Palavras problemáticas: {result['summary'][:10]}")
        sentences = generate_sentences(result["summary"])
        for s in sentences:
            print(f"  • {s}")
    else:
        print("Sem dados de erro suficientes. Execute uma sessão de leitura primeiro.")


if __name__ == "__main__":
    main()
