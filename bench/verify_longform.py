"""Valida o conserto long-form do transcribe() em áudios REAIS (dev-tooling).

Transcreve um áudio curto (caminho rápido, regressão) e os áudios >30s (caminho
long-form novo), comparando com o que ficou salvo no metadata.jsonl (que pode estar
truncado em 30s pelo código antigo). Roda o modelo de verdade no device do app.
"""

import glob
import json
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

from wisprflow import config, settings  # noqa: E402
from wisprflow.model import load_model, transcribe  # noqa: E402


def stored(eid: str) -> str | None:
    if not config.METADATA_FILE.exists():
        return None
    for line in config.METADATA_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and str(json.loads(line).get("id")) == str(eid):
            return json.loads(line).get("transcription", "")
    return None


proc, model, device = load_model(device=settings.effective_device())
print(f"device: {device}\n")

wavs = sorted(glob.glob(str(ROOT / "dataset" / "audio" / "*.wav")))
for w in wavs:
    dur = sf.info(w).duration
    if not (13 < dur < 15 or dur > 31):  # um curto (~14s) + os longos (>31s)
        continue
    audio, _ = sf.read(w, dtype="float32")
    if audio.ndim > 1:
        audio = audio[:, 0]
    eid = Path(w).stem
    new = transcribe(audio, proc, model, device) or ""
    old = stored(eid)
    print(f"=== {Path(w).name} ({dur:.1f}s) ===")
    print(f"NOVO     ({len(new):>4} chars): {new}")
    if old is not None:
        print(f"METADATA ({len(old):>4} chars): {old}")
    print()
