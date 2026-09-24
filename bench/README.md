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

## `eval_polish_corpus.py` — polimento no corpus de avaliação (M2)

Roda os casos do corpus (`bench/inputs/eval_corpus_v1_proposta.jsonl`; o texto cru vem do
histórico) por cada modelo, com o prompt de produção e repetições intercaladas. Casos que
o app intercepta antes do polimento (comandos, snippets) ficam de fora. Mede latência, a
fração acima do teto de 4 s do app (onde o ditado cai no cru), custo, tokens de
raciocínio, respostas vazias, estabilidade entre repetições e quantas saídas a guarda da
produção descartaria. Qualidade: gold do `lineup.py` + juiz que compara os candidatos
lado a lado e às cegas + checagens de fidelidade (negações, números, tamanho) que
marcam casos para **revisão humana**. **Chamadas reais com textos reais de ditado.**

```bash
python bench/eval_polish_corpus.py --limit 2                    # piloto
python bench/eval_polish_corpus.py --budget 1.5                 # para ao atingir o custo
python bench/eval_polish_corpus.py --models a/b c/d --minimal-reasoning c/d
python bench/eval_polish_corpus.py --models a/b --no-judge      # sem gold/juiz: barato
```

- Saída: `bench/results/polish_corpus_<ts>.md` (resumo + casos marcados) e `.json`, com
  cada repetição e a impressão digital do prompt (`prompt_id`) para comparar rodadas.
- Gemini 3.x Flash recusa `reasoning.enabled=false` (400); `--minimal-reasoning` usa
  `effort: minimal`. O app ainda não envia esse parâmetro.

## `check_models.py` — vigilância dos modelos de nuvem

Modelos são lançados e aposentados o tempo todo. Confronta todos os IDs de nuvem em uso
(padrões do código, sugestões da UI, `settings.json`, `OPENROUTER_MODEL`, benches) com o
catálogo público do OpenRouter — GET sem chave, nada enviado. Aponta ID ausente,
expiração em até 30 dias e versões mais novas da mesma família. Rode antes de cada
benchmark ou entrega; versão nova pede o bench correspondente antes de virar padrão.

```bash
python bench/check_models.py            # relatório
python bench/check_models.py --strict   # código 1 se houver ID ausente ou expirando
```

## `eval_generator.py` — modelos do gerador de frases

Mesmo pedido para vários modelos, pelo caminho da produção (`request_sentences`: prompt,
validação e cliente iguais), com palavras sintéticas fixas. Mede frases válidas,
cobertura das palavras-alvo, linhas sem ponto final, latência, tokens de raciocínio e
custo. Rodadas intercaladas entre modelos. **Chamadas reais** (frações de centavo).

```bash
python bench/eval_generator.py                                  # padrão atual × anterior
python bench/eval_generator.py --models a/b c/d --rounds 3 --n 10
```

- Saída: `bench/results/generator_<ts>.md` (tabela + frases) e `.json`.

## `baseline_report.py` — retrato reproduzível do ambiente

Versões das libs, commit, revisão e SHA-256 dos pesos do ASR, dispositivo, adapter,
configuração de modelos (sem chaves), retrato do dataset (só contagens e hashes) e a
telemetria do `latency_report.py`. Rode antes de trocar modelo, dependência ou armazenamento.

```bash
python bench/baseline_report.py --remote --hash-weights   # confere cache × Hub (lê ~3 GB)
```

- Saída: `bench/results/baseline_<ts>.md` e `.json`. Backup do dataset: `scripts/backup_dataset.py`.

## `nemotron_poc.py` — POC do Nemotron 3.5 ASR streaming

Mede **latência/RTF** + o **streaming** (texto incremental) do
`nvidia/nemotron-3.5-asr-streaming-0.6b` via **sherpa-onnx** (ONNX int8, CPU) e compara a saída
PT-BR lado a lado com o `distil-whisper-large-v3-ptbr`. **Não integra nada no app — só mede.**

```bash
pip install sherpa-onnx
python bench/nemotron_poc.py                 # 33s + 49.5s, chunks 160/560/1120ms + whisper
python bench/nemotron_poc.py --probe-providers  # checa cpu/directml/cuda (Intel Arc)
```

- Baixa exports ONNX prontos (`csukuangfj2/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-*`)
  para `bench/.models/` (gitignored, ~2 GB).
- Saída: `bench/results/nemotron_<ts>.md` (latência + texto lado a lado + streaming) e `.json`.
- **Resultado e veredito** documentados em **`bench/nemotron-poc.md`** (TL;DR: viável em CPU/Py3.14,
  mas Whisper ainda vence em qualidade+pontuação; ganho do Nemotron = só streaming).
