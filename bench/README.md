# bench/ — avaliação (dev-tooling)

**Não faz parte do produto.** Vive fora de `src/wisprflow/`, nunca é empacotado no `.exe`
nem vira console script. Importa o `wisprflow` só como biblioteca. Mantém a separação
dev × produto: o app fica em `src/`, experimentos ficam aqui.

## `eval_polish.py` — bench do passo de polish

Roda o **mesmo transcrito cru** do Whisper por vários modelos (locais in-process +
nuvem OpenRouter), mede **latência** e compara a **qualidade** contra um *gold* (correção
ideal de um modelo forte). O gold também serve de alvo p/ um futuro LoRA.

```bash
# 1) leia um texto médio pelo app (push-to-talk) → cai no metadata.jsonl
python bench/eval_polish.py            # usa o último ditado livre
python bench/eval_polish.py --input cru.txt
python bench/eval_polish.py --force-cpu   # força CPU nos modelos locais
python bench/eval_polish.py --list        # só mostra o lineup
```

- Lineup (modelos/gold/juiz) em **`bench/lineup.py`** — edite à vontade.
- Precisa de `OPENROUTER_API_KEY` (`.env`/env) para gold, juiz e candidatos de nuvem.
- Modelos locais Apache (Tucano2, Qwen3) baixam liso; `gemma-*` são *gated*
  (`huggingface-cli login` + aceitar termos no HF).
- Saída: `bench/results/run_<ts>.md` (leaderboard + saídas) e `.json`.
