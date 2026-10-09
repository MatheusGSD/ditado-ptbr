"""Configuração do bench de polish — EDITE à vontade (é dev-tooling, fora do produto).

IDs OpenRouter reconferidos no catálogo público em 2026-09-24 (todos ativos, sem data de
expiração); safetensors HF verificados em 2026-06-20. Provider:
  "embedded"   = roda LOCAL in-process via transformers (precisa safetensors na HF)
  "openrouter" = roda na NUVEM via OpenRouter (precisa OPENROUTER_API_KEY no .env)
"""

# Gold corrector: modelo forte que produz a "correção ideal" (gabarito) — via OpenRouter.
# Mantido por continuidade com os rounds anteriores (trocar o gold muda a régua). É
# "preview": confira o catálogo antes de cada round. deepseek/deepseek-v3.2 saiu da lista
# de reservas: o OpenRouter marca a expiração dele para 2026-09-28.
GOLD = "google/gemini-3.1-pro-preview"  # reserva: anthropic/claude-opus-4.7

# Comparador: avalia "quão perto do gold" cada candidato chegou. Pode ser o mesmo do GOLD.
JUDGE = "google/gemini-3.1-pro-preview"
JUDGE_REPEATS = 1  # >1 = média de várias avaliações (reduz variância, gasta mais)

LATENCY_RUNS = 3  # nuvem: mediana de N chamadas; embedded mede 1 chamada quente
EMBEDDED_MAX_NEW_TOKENS = 1024  # teto p/ texto médio (evita truncar a limpeza)

CANDIDATES = [
    # --- Locais (in-process, safetensors, Apache-2.0, ungated → baixam liso) ---
    {"provider": "embedded", "model": "Polygl0t/Tucano2-qwen-0.5B-Instruct"},
    {"provider": "embedded", "model": "Polygl0t/Tucano2-qwen-1.5B-Instruct"},
    {"provider": "embedded", "model": "Qwen/Qwen3-1.7B"},
    {"provider": "embedded", "model": "Qwen/Qwen3-4B-Instruct-2507"},
    # --- Nuvem leve (OpenRouter) ---
    # Nota: o catálogo OpenRouter (jun/2026) NÃO tem Qwen3 pequeno (4b/1.7b); menor denso = qwen3-8b.
    {"provider": "openrouter", "model": "google/gemini-3-flash-preview"},
    {"provider": "openrouter", "model": "google/gemini-3.1-flash-lite"},  # flash-lite mais novo
    # --- Round 3 (jul/2026): candidatos de INFERÊNCIA RÁPIDA (Groq/Cerebras) p/ cortar a
    # latência do polish (F0 mediu polish P50 1,41s > transcrição). "extra" = campos extras
    # do payload OpenRouter (roteamento pinado + reasoning), via polish.provider_for(extra=).
    {
        "provider": "openrouter",
        "model": "openai/gpt-oss-120b",
        "extra": {
            "provider": {"order": ["cerebras"], "allow_fallbacks": False},
            "reasoning": {"effort": "low"},  # não permite desligar; low = ~26 tokens
        },
    },
    {
        "provider": "openrouter",
        "model": "meta-llama/llama-3.3-70b-instruct",
        "extra": {
            "provider": {"order": ["groq"], "allow_fallbacks": False},
            "reasoning": {"enabled": False},
        },
    },
    {
        "provider": "openrouter",
        "model": "meta-llama/llama-3.1-8b-instruct",
        "extra": {
            "provider": {"order": ["groq"], "allow_fallbacks": False},
            "reasoning": {"enabled": False},
        },
    },
    # --- Aposentados do round 2 (nota 6, lentos): gemma-3-4b-it, qwen3-8b ---
    # --- Gated/pesado (descomente após `huggingface-cli login` + aceitar termos no HF) ---
    # {"provider": "embedded", "model": "google/gemma-4-E2B-it"},
]
