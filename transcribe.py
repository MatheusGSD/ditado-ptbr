import torch
import librosa
from transformers import Wav2Vec2ForCTC, Wav2Vec2Processor

MODEL_ID = "jonatasgrosman/wav2vec2-large-xlsr-53-portuguese"

processor = Wav2Vec2Processor.from_pretrained(MODEL_ID)
model = Wav2Vec2ForCTC.from_pretrained(MODEL_ID)
model.eval()


def transcribe(audio_path: str) -> str:
    speech, sr = librosa.load(audio_path, sr=16_000, mono=True)
    inputs = processor(speech, sampling_rate=16_000, return_tensors="pt", padding=True)

    with torch.no_grad():
        logits = model(**inputs).logits

    predicted_ids = torch.argmax(logits, dim=-1)
    return processor.batch_decode(predicted_ids)[0]


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Uso: python transcribe.py <caminho_do_audio.wav>")
        sys.exit(1)

    audio_file = sys.argv[1]
    text = transcribe(audio_file)
    print(f"Transcrição: {text}")
