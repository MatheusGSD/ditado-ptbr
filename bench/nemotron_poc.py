"""POC — Nemotron 3.5 ASR streaming vs distil-whisper (dev-tooling, FORA do produto).

Mede **latência / RTF** e o **"feel" do streaming** (texto incremental) do
`nvidia/nemotron-3.5-asr-streaming-0.6b` rodando via **sherpa-onnx** (ONNX int8, CPU)
e compara a saída PT-BR **lado a lado** com o `freds0/distil-whisper-large-v3-ptbr`
atual (caminho long-form já corrigido). NÃO integra nada no app — só mede.

Por que sherpa-onnx + ONNX e não NeMo: o toolkit oficial é Linux/CUDA-only — inviável
neste setup (Win + Intel Arc + Py3.14). O maintainer do sherpa-onnx publicou exports
ONNX prontos (csukuangfj2/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-<chunk>-...),
com wheel cp314 Windows x64. Ver memória `nemotron-asr-candidate` e `bench/nemotron-poc.md`.

Uso:
    pip install sherpa-onnx
    python bench/nemotron_poc.py                 # 2 áudios alvo (33s + 49.5s), 3 chunks
    python bench/nemotron_poc.py --no-whisper     # só Nemotron (pula o lado a lado)
    python bench/nemotron_poc.py --configs 560ms-int8
    python bench/nemotron_poc.py --wavs dataset/audio/xxx.wav --lang pt
    python bench/nemotron_poc.py --probe-providers # só checa cpu/directml/cuda (Arc)

Saída: bench/results/nemotron_<ts>.md (lado a lado + latência) e .json.
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import re
import sys
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402

# Exports sherpa-onnx oficiais (maintainer csukuangfj), um repo por chunk size.
# int8 = mais leve/rápido na CPU; chunk menor = mais "tempo real", chunk maior = mais preciso.
REPO_FMT = "csukuangfj2/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-{cfg}-2026-06-11"
CONFIGS = {  # label -> sufixo do repo
    "160ms-int8": "160ms-int8",  # baixa latência, mais "feel" de streaming
    "560ms-int8": "560ms-int8",  # equilíbrio (default do export)
    "1120ms-int8": "1120ms-int8",  # maior precisão, menos tempo real
    "560ms": "560ms",  # full precision (referência de qualidade)
}
DEFAULT_CONFIGS = ["160ms-int8", "560ms-int8", "1120ms-int8"]

# Os 2 áudios pedidos no POC: um ~33s e o de 49.5s (fala longa real, PT-BR).
DEFAULT_WAVS = [
    str(ROOT / "dataset" / "audio" / "1781989153596.wav"),  # 33.3s
    str(ROOT / "dataset" / "audio" / "1781993823657.wav"),  # 49.5s
]


# --------------------------------------------------------------------------- utils
def read_wav(path: str) -> tuple[np.ndarray, int]:
    audio, sr = sf.read(path, dtype="float32")
    if audio.ndim > 1:
        audio = audio[:, 0]
    return audio, sr


def normalize(text: str) -> list[str]:
    """Normaliza p/ WER: minúsculas, sem pontuação, espaços colapsados (mantém acentos)."""
    text = text.lower()
    text = re.sub(r"[^\wàáâãäçéêëíïóôõöúüñ\s]", " ", text, flags=re.UNICODE)
    return text.split()


def _lev_rate(ref: list, hyp: list) -> float:
    """Taxa de erro (Levenshtein) de hyp vs ref, normalizada pelo tamanho de ref."""
    if not ref:
        return float("nan")
    d = list(range(len(hyp) + 1))
    for i in range(1, len(ref) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(hyp) + 1):
            cur = d[j]
            d[j] = min(d[j] + 1, d[j - 1] + 1, prev + (ref[i - 1] != hyp[j - 1]))
            prev = cur
    return d[len(hyp)] / len(ref)


def wer(ref: str, hyp: str) -> float:
    """WER word-level NORMALIZADO (minúsculas, sem pontuação). ref = saída do Whisper.

    Mede divergência fonética/lexical — **mascara** a falta de pontuação/maiúsculas
    do streaming (use `cer()` p/ enxergar esse buraco, que importa p/ ditado)."""
    return _lev_rate(normalize(ref), normalize(hyp))


def cer(ref: str, hyp: str) -> float:
    """CER char-level ESTRITO: sem normalizar (mantém pontuação E caixa).

    Captura justamente o que o WER normalizado esconde — vírgulas, pontos e
    maiúsculas que o Nemotron streaming omite e que o ditado precisa."""
    return _lev_rate(list(ref.strip()), list(hyp.strip()))


# --------------------------------------------------------------------------- nemotron
def ensure_model(cfg: str) -> str:
    from huggingface_hub import snapshot_download

    repo = REPO_FMT.format(cfg=CONFIGS[cfg])
    # local_dir => arquivos reais (sem symlinks blob→snapshot), que no Windows sem
    # Developer Mode/admin dão WinError 1314. Fica auto-contido em bench/.models/.
    local = ROOT / "bench" / ".models" / cfg
    print(f"  baixando/cacheando {repo} ...", flush=True)
    return snapshot_download(repo, local_dir=str(local))


def build_recognizer(model_dir: str, *, provider: str = "cpu", num_threads: int = 4):
    import sherpa_onnx

    d = Path(model_dir)
    enc = next(d.glob("encoder*.onnx"))
    dec = next(d.glob("decoder*.onnx"))
    join = next(d.glob("joiner*.onnx"))
    return sherpa_onnx.OnlineRecognizer.from_transducer(
        tokens=str(d / "tokens.txt"),
        encoder=str(enc),
        decoder=str(dec),
        joiner=str(join),
        num_threads=num_threads,
        provider=provider,
    )


def stream_transcribe(
    rec, audio: np.ndarray, sr: int, *, lang: str = "pt", slice_s: float = 0.5
) -> dict:
    """Alimenta o áudio em fatias (simula mic/streaming), decodifica incrementalmente.

    Métricas (separadas p/ não inflar nada):
    - ``stream_compute_s`` = compute só sobre o áudio REAL; ``rtf`` = stream_compute/áudio
      (mede "acompanha a fala?" — <1.0 = roda em tempo real na CPU).
    - ``finalize_s`` = compute do flush final (input_finished + cauda) = latência DEPOIS
      que paro de falar, contada à parte (não entra no RTF — era o viés apontado na review).
    - ``first_text_audio_s`` = quanto de ÁUDIO precisou entrar até o 1º texto aparecer
      (responsividade real do streaming); ``first_text_compute_s`` = o mesmo em compute.
    - ``snapshots`` = texto parcial em ~25/50/75/100% do áudio (o "feel" incremental).
    """
    s = rec.create_stream()
    s.set_option("language", lang)  # hint de idioma por stream (Nemotron multilíngue)

    n = len(audio)
    step = max(1, int(sr * slice_s))
    dur = n / sr
    snap_at = {round(n * f) for f in (0.25, 0.5, 0.75, 1.0)}
    snapshots: list[tuple[float, str]] = []
    first_audio = first_compute = None
    stream_compute = 0.0
    fed = 0
    while fed < n:
        chunk = audio[fed : fed + step]
        fed += len(chunk)
        t0 = time.perf_counter()
        s.accept_waveform(sr, chunk)
        while rec.is_ready(s):
            rec.decode_stream(s)
        stream_compute += time.perf_counter() - t0
        partial = rec.get_result(s)
        if first_audio is None and partial.strip():
            first_audio = fed / sr  # áudio consumido até surgir o 1º texto
            first_compute = stream_compute  # compute até surgir o 1º texto
        # 1 snapshot por marco (25/50/75/100%) cruzado nesta fatia
        for _ in [m for m in snap_at if fed - len(chunk) < m <= fed]:
            snapshots.append((fed / sr, partial))
    # flush final (latência pós-fala) — medida SEPARADA, fora do RTF
    t0 = time.perf_counter()
    s.accept_waveform(sr, np.zeros(int(sr * 0.6), dtype="float32"))  # cauda p/ fechar
    s.input_finished()
    while rec.is_ready(s):
        rec.decode_stream(s)
    finalize = time.perf_counter() - t0
    return {
        "text": rec.get_result(s).strip(),
        "first_text_audio_s": first_audio,
        "first_text_compute_s": first_compute,
        "stream_compute_s": stream_compute,
        "finalize_s": finalize,
        "rtf": stream_compute / dur if dur else float("nan"),
        "audio_s": dur,
        "snapshots": snapshots,
    }


# --------------------------------------------------------------------------- whisper
def whisper_transcribe(wavs: list[str]) -> dict[str, dict]:
    from wisprflow import settings
    from wisprflow.model import load_model, transcribe

    proc, model, device = load_model(device=settings.effective_device())
    print(f"  whisper device: {device}", flush=True)
    out = {}
    for w in wavs:
        audio, _ = read_wav(w)
        dur = len(audio) / 16000
        t0 = time.perf_counter()
        text = transcribe(audio, proc, model, device) or ""
        dt = time.perf_counter() - t0
        out[w] = {"text": text, "compute_s": dt, "rtf": dt / dur, "audio_s": dur, "device": device}
        print(f"  whisper {Path(w).name} ({dur:.1f}s): {dt:.2f}s rtf={dt / dur:.2f}", flush=True)
    return out


# --------------------------------------------------------------------------- providers
def probe_providers(model_dir: str) -> list[dict]:
    """Tenta construir+rodar com cada provider; reporta se acelera ou cai p/ CPU (Arc)."""
    import onnxruntime as ort
    import sherpa_onnx  # noqa: F401

    audio, sr = read_wav(DEFAULT_WAVS[0])
    audio = audio[: sr * 8]  # 8s bastam p/ ver fallback + paridade de tempo (probe rápido)
    results = [
        {"onnxruntime_version": ort.__version__, "available_eps": ort.get_available_providers()}
    ]
    for prov in ("cpu", "directml", "cuda"):
        row = {"provider": prov}
        try:
            t0 = time.perf_counter()
            rec = build_recognizer(model_dir, provider=prov)
            build_s = time.perf_counter() - t0
            r = stream_transcribe(rec, audio, sr, lang="pt")
            row.update(
                ok=True,
                build_s=round(build_s, 2),
                rtf=round(r["rtf"], 3),
                stream_compute_s=round(r["stream_compute_s"], 2),
            )
        except Exception as e:
            row.update(ok=False, error=f"{type(e).__name__}: {str(e)[:160]}")
        results.append(row)
        print(f"  provider={prov}: {row}", flush=True)
    return results


# --------------------------------------------------------------------------- report
def write_report(payload: dict, whisper: dict, lang: str) -> Path:
    ts = time.strftime("%Y%m%d-%H%M%S")
    outdir = ROOT / "bench" / "results"
    outdir.mkdir(parents=True, exist_ok=True)
    md = outdir / f"nemotron_{ts}.md"
    js = outdir / f"nemotron_{ts}.json"

    L = []
    L.append(f"# POC Nemotron 3.5 ASR streaming — {ts}\n")
    L.append(
        "Modelo: `nvidia/nemotron-3.5-asr-streaming-0.6b` via **sherpa-onnx** (ONNX, CPU). "
        f"Idioma por stream: `{lang}`. Comparado com `distil-whisper-large-v3-ptbr` (long-form).\n"
    )
    L.append(
        "> Não há transcrição-gabarito humana. **WER(norm)** = divergência lexical vs Whisper "
        "(minúsculas, SEM pontuação) — *mascara* a falta de vírgulas/maiúsculas do streaming. "
        "**CER(estrito)** = divergência char a char COM pontuação e caixa — é onde o buraco do "
        "Nemotron p/ ditado aparece. Sempre cruze com o texto lado a lado.\n"
    )

    for wav, runs in payload["audios"].items():
        name = Path(wav).name
        wsp = whisper.get(wav, {})
        L.append(f"\n## {name} ({runs['audio_s']:.1f}s)\n")
        L.append(
            "| config | RTF | stream compute | 1º texto após | finalize | WER(norm) | CER(estrito) |"
        )
        L.append("|---|---|---|---|---|---|---|")
        for cfg, r in runs["nemotron"].items():
            wv = wer(wsp.get("text", ""), r["text"]) if wsp else float("nan")
            cv = cer(wsp.get("text", ""), r["text"]) if wsp else float("nan")
            fa = (
                f"{r['first_text_audio_s']:.1f}s áudio"
                if r["first_text_audio_s"] is not None
                else "—"
            )
            wer_cell = f"{wv * 100:.1f}%" if wv == wv else "—"  # x==x → não-NaN
            cer_cell = f"{cv * 100:.1f}%" if cv == cv else "—"
            L.append(
                f"| {cfg} | {r['rtf']:.2f} | {r['stream_compute_s']:.2f}s | {fa} | "
                f"{r['finalize_s']:.2f}s | {wer_cell} | {cer_cell} |"
            )
        if wsp:
            L.append(
                f"| **whisper (ref)** | {wsp['rtf']:.2f} | {wsp['compute_s']:.2f}s | n/a "
                f"(não-streaming) | — | 0% | 0% |"
            )
        L.append("\n**Textos:**\n")
        if wsp:
            L.append(f"- **whisper**: {wsp['text']}")
        for cfg, r in runs["nemotron"].items():
            L.append(f"- **nemotron {cfg}**: {r['text']}")
        # "feel" do streaming: snapshots de um config representativo
        rep = runs["nemotron"].get("560ms-int8") or next(iter(runs["nemotron"].values()))
        if rep.get("snapshots"):
            L.append("\n**Streaming (texto parcial conforme o áudio entra):**\n")
            for at, txt in rep["snapshots"]:
                L.append(f"- `t={at:4.1f}s` → {txt[:90]}{'…' if len(txt) > 90 else ''}")

    if payload.get("providers"):
        L.append("\n## Providers (aceleração)\n")
        L.append("```")
        L.append(json.dumps(payload["providers"], ensure_ascii=False, indent=2))
        L.append("```")

    md.write_text("\n".join(L), encoding="utf-8")
    js.write_text(
        json.dumps(
            {"nemotron": payload, "whisper": whisper, "lang": lang},
            ensure_ascii=False,
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )
    return md


# --------------------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--wavs", nargs="*", default=DEFAULT_WAVS)
    ap.add_argument("--configs", nargs="*", default=DEFAULT_CONFIGS, choices=list(CONFIGS))
    ap.add_argument("--lang", default="pt", help="hint de idioma por stream (pt/auto/en/...)")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--no-whisper", action="store_true")
    ap.add_argument(
        "--probe-providers",
        action="store_true",
        help="só checa cpu/directml/cuda (Intel Arc) e sai",
    )
    ap.add_argument(
        "--no-providers", action="store_true", help="pula a seção de providers no relatório"
    )
    args = ap.parse_args()

    if args.probe_providers:
        d = ensure_model(args.configs[0])
        rows = probe_providers(d)
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return

    # IMPORTANTE: um config (chunk size) por vez, liberando antes do próximo. Manter os 3
    # recognizers residentes ao mesmo tempo (3×657MB + 12 threads ort) infla o RTF ~3× por
    # contenção de CPU/memória — e não reflete o uso real (escolhe-se UM chunk size).
    audios = {w: read_wav(w) for w in args.wavs}
    payload = {
        "audios": {w: {"audio_s": len(a) / sr, "nemotron": {}} for w, (a, sr) in audios.items()},
        "providers": None,
    }
    for cfg in args.configs:
        rec = build_recognizer(ensure_model(cfg), provider="cpu", num_threads=args.threads)
        for wav, (audio, sr) in audios.items():
            r = stream_transcribe(rec, audio, sr, lang=args.lang)
            print(
                f"  [{cfg}] {Path(wav).name} ({len(audio) / sr:.1f}s): rtf={r['rtf']:.2f} "
                f"stream={r['stream_compute_s']:.2f}s finalize={r['finalize_s']:.2f}s "
                f"1ºtexto@{r['first_text_audio_s']}s",
                flush=True,
            )
            payload["audios"][wav]["nemotron"][cfg] = r
        del rec
        gc.collect()

    whisper = {} if args.no_whisper else whisper_transcribe(args.wavs)

    # Probe de provider (rápido: 8s no config mais leve carregado) para o relatório.
    if not args.no_providers:
        try:
            payload["providers"] = probe_providers(ensure_model(args.configs[-1]))
        except Exception as e:
            payload["providers"] = [{"error": f"{type(e).__name__}: {e}"}]

    md = write_report(payload, whisper, args.lang)
    print(f"\nRelatório: {md}", flush=True)


if __name__ == "__main__":
    main()
