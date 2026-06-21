"""Configuração do bench de polish — EDITE à vontade (é dev-tooling, fora do produto).

Tudo aqui foi verificado em 2026-06-20 (IDs OpenRouter + safetensors HF). Provider:
  "embedded"   = roda LOCAL in-process via transformers (precisa safetensors na HF)
  "openrouter" = roda na NUVEM via OpenRouter (precisa OPENROUTER_API_KEY no .env)
"""

# Gold corrector: modelo forte que produz a "correção ideal" (gabarito) — via OpenRouter.
GOLD = "google/gemini-3.1-pro-preview"  # reservas: anthropic/claude-opus-4.7 ; deepseek/deepseek-v3.2 (barato)

# Comparador: avalia "quão perto do gold" cada candidato chegou. Pode ser o mesmo do GOLD.
JUDGE = "google/gemini-3.1-pro-preview"
JUDGE_REPEATS = 1          # >1 = média de várias avaliações (reduz variância, gasta mais)

LATENCY_RUNS = 3           # nuvem: mediana de N chamadas; embedded mede 1 chamada quente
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
    {"provider": "openrouter", "model": "google/gemma-3-4b-it"},
    {"provider": "openrouter", "model": "qwen/qwen3-8b"},
    # --- Gated/pesado (descomente após `huggingface-cli login` + aceitar termos no HF) ---
    # {"provider": "embedded", "model": "google/gemma-4-E2B-it"},
]
