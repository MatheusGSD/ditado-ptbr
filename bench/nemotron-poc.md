# POC — Nemotron 3.5 ASR streaming (próxima sessão)

Avaliação de `nvidia/nemotron-3.5-asr-streaming-0.6b` como STT de **tempo real** para o wisprflow,
**sem tocar no app** (só medição em `bench/`).

## Contexto já decidido (sessão de 2026-06-20)
- **PT-BR: ok** — pt-BR/pt-PT no tier "transcription-ready", WER ~5.48 (FLEURS), pontuação/caixa nativas.
- **NeMo (caminho oficial): inviável** no meu setup (Windows + Intel Arc + Python 3.14, sem CUDA;
  NeMo é Linux/WSL2-only, sem Arc).
- **Caminho viável: ONNX + `sherpa-onnx` em CPU** — wheel para Windows x64 + Python 3.14, roda offline
  ("rápido até na CPU"). Aceleração Intel Arc via DirectML EP do onnxruntime é *plausível, não confirmada*.
- **O truncamento de 30s do Whisper JÁ foi resolvido** (long-form sequencial em `model.py`). Logo, o ganho
  ÚNICO do Nemotron hoje é o **streaming em tempo real** (texto enquanto falo), não bug fix.
- O STT atual `freds0/distil-whisper-large-v3-ptbr` é fine-tune PT-BR dedicado (+ LoRA adaptativo) —
  NÃO assumir que o NVIDIA 0.6B multilíngue ganha sem MEDIR no meu áudio.

## Prompt para colar na próxima sessão

> POC do Nemotron ASR streaming, isolado em `bench/` (dev-tooling, não tocar no app). Veja a memória
> `nemotron-asr-candidate` e `bench/nemotron-poc.md`. Passos:
> 1. `pip install sherpa-onnx` e obter o `nemotron-3.5-asr-streaming-0.6b` em **ONNX** (export oficial
>    onnxruntime-genai int4 OU comunidade: `altunenes/parakeet-rs`, `onnx-community`). Confirme o ID/URL atual.
> 2. Script `bench/nemotron_poc.py`: transcrever 2 `.wav` PT-BR reais meus de `dataset/audio/` (um ~33s e o
>    de 49.5s) com o Nemotron (sherpa-onnx, CPU) e medir **latência** + sentir o **streaming** (texto incremental).
> 3. Comparar a saída com o `distil-whisper-large-v3-ptbr` atual (rodar os dois no mesmo áudio) — diferença de
>    texto/qualidade PT-BR lado a lado; calcular WER aproximado usando minha correção como referência se houver.
> 4. Checar se acelera na Intel Arc via DirectML EP do onnxruntime; se não, medir em CPU mesmo.
> Entregar relatório curto (latência + amostras lado a lado + impressão de qualidade). NÃO integrar no app —
> só medição. Se ele se provar bom em CPU, planejar depois um modo "tempo real" opcional.
