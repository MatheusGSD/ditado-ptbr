"""Grava do microfone e transcreve com wav2vec2-portuguese.
Pressione ENTER para começar a gravar, ENTER de novo para parar.
"""
import os
os.environ.setdefault("HF_HUB_OFFLINE", "1")

import numpy as np
import sounddevice as sd
import torch
from transformers import Wav2Vec2ForCTC, Wav2Vec2Processor

SAMPLE_RATE = 16_000
MODEL_ID = "jonatasgrosman/wav2vec2-large-xlsr-53-portuguese"

print("Carregando modelo... (primeira vez pode demorar)")
try:
    processor = Wav2Vec2Processor.from_pretrained(MODEL_ID)
    model = Wav2Vec2ForCTC.from_pretrained(MODEL_ID)
except Exception:
    os.environ["HF_HUB_OFFLINE"] = "0"
    processor = Wav2Vec2Processor.from_pretrained(MODEL_ID)
    model = Wav2Vec2ForCTC.from_pretrained(MODEL_ID)
model.eval()
print("Modelo pronto!\n")


def transcribe(audio: np.ndarray) -> str:
    inputs = processor(audio, sampling_rate=SAMPLE_RATE, return_tensors="pt", padding=True)
    with torch.no_grad():
        logits = model(**inputs).logits
    ids = torch.argmax(logits, dim=-1)
    return processor.batch_decode(ids)[0]


while True:
    input("[ Pressione ENTER para gravar... ]")

    frames = []
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                        callback=lambda indata, *_: frames.append(indata.copy())):
        input("[ Gravando... pressione ENTER para parar ]")

    if not frames:
        print("Nenhum áudio capturado. Verifique se o microfone está funcionando.\n")
        continue

    audio = np.concatenate(frames, axis=0).squeeze()
    print("Transcrevendo...")
    text = transcribe(audio)
    print(f"\nTranscrição: {text}\n")
