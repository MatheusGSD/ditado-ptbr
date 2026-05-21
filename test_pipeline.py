"""Teste rápido usando a pipeline de alto nível do transformers."""
from transformers import pipeline

MODEL_ID = "jonatasgrosman/wav2vec2-large-xlsr-53-portuguese"

asr = pipeline("automatic-speech-recognition", model=MODEL_ID)


def transcribe(audio_path: str) -> str:
    result = asr(audio_path)
    return result["text"]


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Uso: python test_pipeline.py <caminho_do_audio.wav>")
        sys.exit(1)

    text = transcribe(sys.argv[1])
    print(f"Transcrição: {text}")
