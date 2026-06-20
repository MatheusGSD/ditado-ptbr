"""Polimento opcional da transcrição por LLM (OpenRouter), via stdlib.

Insere uma etapa de limpeza entre ``transcribe()`` e a colagem: remove muletas e
hesitações, corrige pontuação/gramática/caixa, preservando sentido, idioma e
registro do falante. É **opcional e desligável** (`settings.polish_enabled`,
default OFF) — sem ela o app continua 100% offline.

Usa só ``urllib`` (sem o SDK ``openai``), então cabe no core e no ``.exe``
congelado. Qualquer falha (sem chave, timeout, erro HTTP, resposta inesperada)
devolve o texto **cru**: o polimento NUNCA pode travar nem quebrar o ditado.
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "google/gemma-3-4b-it"
DEFAULT_TIMEOUT = 4.0  # teto curto: o modelo padrão responde ~1-2s; acima disso, cola o cru

# Modelos leves sugeridos na UI (pensando em rodar local no futuro). Confira
# preços/IDs atuais em https://openrouter.ai/models
SUGGESTED_MODELS = [
    "google/gemma-3-4b-it",
    "google/gemma-3-12b-it",
    "google/gemma-4-26b-a4b-it:free",
    "qwen/qwen3-8b",
]

_SYSTEM_PROMPT = (
    "Você é um editor de texto para ditado em Português do Brasil. Recebe a "
    "transcrição crua da fala e devolve uma versão limpa. Regras:\n"
    "- Remova hesitações e muletas (é…, tipo, né, hum, 'então' repetido), "
    "gaguejos e repetições acidentais.\n"
    "- Corrija pontuação, acentuação, gramática e uso de maiúsculas.\n"
    "- PRESERVE o sentido, o idioma (PT-BR) e o registro (formal/informal) do "
    "falante. NÃO acrescente informação, NÃO responda nem comente o conteúdo, "
    "NÃO traduza.\n"
    "- Se o texto já estiver limpo, devolva-o igual.\n"
    "Responda APENAS com o texto corrigido, sem aspas, rótulos ou explicações."
)


def _read_env_file_key(name: str) -> str | None:
    """Lê ``name`` de um ``.env`` no diretório atual (parser tolerante, sem python-dotenv).

    Aceita ``export KEY=...``, espaços ao redor do ``=`` e BOM na 1ª linha; remove
    comentário inline não-quotado e aspas. Não cobre tudo que o python-dotenv faz,
    mas o suficiente para um ``.env`` escrito à mão.
    """
    try:
        text = (Path.cwd() / ".env").read_text(encoding="utf-8-sig")  # utf-8-sig descarta BOM
    except OSError:
        return None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, sep, value = line.partition("=")
        if not sep or key.strip() != name:
            continue
        value = value.strip()
        if value[:1] in ("'", '"'):  # valor quotado: preserva o conteúdo (inclusive '#')
            end = value.find(value[0], 1)
            return value[1:end] if end > 0 else value[1:]
        for marker in (" #", "\t#"):  # valor não-quotado: corta comentário inline
            cut = value.find(marker)
            if cut != -1:
                value = value[:cut]
        return value.strip() or None
    return None


def resolve_api_key(settings_dict: dict | None = None) -> str | None:
    """Chave do OpenRouter na ordem: settings → variável de ambiente → ``.env``."""
    if settings_dict:
        key = (settings_dict.get("openrouter_api_key") or "").strip()
        if key:
            return key
    return os.getenv("OPENROUTER_API_KEY") or _read_env_file_key("OPENROUTER_API_KEY")


def polish(
    text: str,
    *,
    model: str = DEFAULT_MODEL,
    api_key: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> str:
    """Devolve ``text`` limpo pelo LLM; em qualquer falha, devolve ``text`` cru."""
    text = (text or "").strip()
    if not text or not api_key:
        return text

    # Tudo após o guard fica dentro do try: a garantia de "nunca levanta" é
    # estrutural, não dependente de quais argumentos chegam.
    try:
        payload = json.dumps(
            {
                "model": model,
                "messages": [
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": text},
                ],
                "temperature": 0.2,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            _ENDPOINT,
            data=payload,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "X-Title": "Wisprflow",  # identifica o app no dashboard do OpenRouter
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        polished = (data["choices"][0]["message"]["content"] or "").strip()
        return polished or text
    except Exception as exc:  # rede/timeout/JSON/forma/serialização → degrada p/ cru
        print(f"[polish] falhou ({exc}); usando transcrição crua", flush=True)
        return text
