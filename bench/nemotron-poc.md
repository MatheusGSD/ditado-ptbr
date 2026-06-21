# POC — Nemotron 3.5 ASR streaming (resultado)

Avaliação de `nvidia/nemotron-3.5-asr-streaming-0.6b` como STT de **tempo real** para o
wisprflow, **sem tocar no app** (só medição em `bench/`). Rodado em **2026-06-20**
(Windows + Intel Arc + Python 3.14). Script: `bench/nemotron_poc.py`. Memória:
`nemotron-asr-candidate`.

## Como rodar

```bash
pip install sherpa-onnx
python bench/nemotron_poc.py                 # 2 áudios alvo (33s + 49.5s), 3 chunk sizes + whisper
python bench/nemotron_poc.py --probe-providers  # só checa cpu/directml/cuda (Arc)
```

Baixa os exports ONNX prontos do maintainer do sherpa-onnx (`csukuangfj2/
sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-<chunk>ms-int8-2026-06-11`) para `bench/.models/`
(gitignored, ~2 GB). Saída detalhada em `bench/results/nemotron_<ts>.md` (gitignored).

## Viabilidade técnica: ✅ confirmada

- `sherpa-onnx 1.13.3` tem **wheel cp314 Windows x64** — importa e roda em **Python 3.14**.
- Existe export **no formato sherpa-onnx** (encoder/decoder/joiner `.int8.onnx` + `tokens.txt`,
  um repo por chunk 80/160/560/1120 ms). Carrega via `OnlineRecognizer.from_transducer(...)`.
  (Os exports que a memória citava — onnxruntime-genai int4, parakeet-rs, onnx-community — são
  de OUTROS runtimes; o caminho certo é o repo `csukuangfj2/...`.)
- **Idioma por stream**: `stream.set_option("language", "pt")` antes de alimentar áudio
  (`"en"` embaralha o PT-BR → o hint importa). `"auto"` também acerta o PT.

## Latência (CPU, isolado — 1 chunk size residente por vez)

| chunk (int8) | RTF (33s / 49.5s) | 1º texto | finalize | veredito tempo real (CPU) |
|---|---|---|---|---|
| 160 ms  | **0,6–2,3** (instável) | ~1,5 s | ~0,4 s | ⚠️ varia muito (muitas ops pequenas, sensível à carga) — arriscado |
| **560 ms** | **0,23–0,25** (estável) | ~1,5 s | ~0,2 s | ✅ ~4× tempo real, estável |
| 1120 ms | 0,15 (estável) | ~1,5 s | ~0,1 s | ✅ ~7× tempo real, mas qualidade pior (ver abaixo) |

> ⚠️ **Pegadinha de medição:** manter os 3 recognizers carregados ao mesmo tempo (3×657 MB +
> 12 threads ort) infla o RTF ~3×. O `nemotron_poc.py` mede **um chunk size por vez**. E o
> `directml`/`cuda` **caem para CPU** (wheel PyPI é CPU-only; `available_eps` só tem
> `CPUExecutionProvider`) — sem aceleração na Arc. Como a CPU já dá ~4× tempo real, não faz falta.

## Qualidade (vs distil-whisper-ptbr, mesmo áudio)

**O 560 ms é o ponto ideal** — mais rápido E mais preciso que os outros chunks. Contraintuitivo:
o 1120 ms (maior chunk) saiu **fragmentado** (". . ." e palavras perdidas; CER ~35–47%), e o
160 ms erra mais. CER estrito (char a char, com pontuação/caixa) vs Whisper: **560 ms = 10–19%**,
160 ms = 23–29%, 1120 ms = 36–47%.

Mesmo no melhor (560 ms), o Whisper ainda **ganha em qualidade**:
- Nemotron erra palavras ("molos"→"modelos", "mo do Openhouter") e **não põe pontuação/vírgula
  nem maiúscula de frase** — exatamente o que um ditado que injeta texto precisa.
- Whisper (`distil-whisper-large-v3-ptbr`, fine-tune PT-BR dedicado + LoRA) sai limpo e pontuado,
  e roda na **Arc XPU** a RTF 0,06–0,13.

(O exemplo lado a lado foi omitido: era um ditado real.)

## Veredito

**Não trocar o STT.** O `distil-whisper-large-v3-ptbr` vence em qualidade + pontuação, roda na
Arc, e o buraco de >30 s **já foi fechado** (long-form). O ganho ÚNICO do Nemotron é o
**streaming** (texto enquanto falo) — UX, não qualidade. O run confirmou de novo o long-form:
o Whisper agora captura os 49,5 s inteiros (o `metadata.jsonl` antigo truncava ~30 s).

**Se um dia houver "modo tempo real" opcional**: `560ms-int8` em CPU é o config viável
(estável, ~4× tempo real). Como ele sai sem pontuação, casaria bem com o **passo de polish por
LLM que o app já tem** (streaming cru → polish adiciona pontuação). Continua sendo modo
OPCIONAL, não substituto do Whisper.
