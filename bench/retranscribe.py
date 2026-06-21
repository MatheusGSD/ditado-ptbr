"""Re-transcreve um .wav com o transcribe() ATUAL (já com long-form) e salva o cru.

Dev-tooling. Sem argumento, pega o .wav mais recente de dataset/audio/. Útil p/ recuperar
um ditado que o app (rodando com código antigo) truncou, e gerar input p/ o bench.

  python bench/retranscribe.py [caminho.wav] [saida.txt]
"""

import glob
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

import soundfile as sf  # noqa: E402

from wisprflow import settings  # noqa: E402
from wisprflow.model import load_model, transcribe  # noqa: E402

wav = (
    sys.argv[1]
    if len(sys.argv) > 1
    else sorted(glob.glob(str(ROOT / "dataset" / "audio" / "*.wav")), key=os.path.getmtime)[-1]
)
out = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "bench" / "inputs" / "teste2.txt"

proc, model, device = load_model(device=settings.effective_device())
audio, _ = sf.read(wav, dtype="float32")
if audio.ndim > 1:
    audio = audio[:, 0]
dur = len(audio) / 16000
txt = transcribe(audio, proc, model, device) or ""

print(f"device {device} | {os.path.basename(wav)} {dur:.1f}s | {len(txt)} chars\n")
print(txt)
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(txt, encoding="utf-8")
print(f"\nsalvo em {out}")
