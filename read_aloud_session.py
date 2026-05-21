"""Sessão de leitura guiada para coleta de dados de treinamento adaptativo."""

import os
os.environ.setdefault("HF_HUB_OFFLINE", "1")

from pathlib import Path

import numpy as np
import sounddevice as sd
import torch
from jiwer import wer as compute_wer
from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

from adaptive_generator import pop_sentences, queue_size
from data_collector import DataCollector

# ---------------------------------------------------------------------------
# Corpus padrão — cobre fonemas comuns e variações dialetais do PT-BR
# ---------------------------------------------------------------------------

DEFAULT_CORPUS = [
    "O rato roeu a roupa do rei de Roma.",
    "A laranja madura caiu do galho mais alto da árvore.",
    "Trouxe trigo para o trabalho do padre Francisco.",
    "O cachorro latiu forte na porta do vizinho.",
    "Preciso de uma xícara de café com leite pela manhã.",
    "A reunião foi marcada para as três da tarde.",
    "Ele atravessou a rua com pressa e quase caiu.",
    "Minha avó faz brigadeiro delicioso toda semana.",
    "O carro vermelho estava estacionado na esquina.",
    "A temperatura caiu bastante durante a madrugada.",
    "Fui ao supermercado comprar frutas e verduras frescas.",
    "O médico recomendou repouso e muito líquido.",
    "A criança brincou no parque até o pôr do sol.",
    "Hoje o céu está nublado e pode chover mais tarde.",
    "Ela aprendeu a tocar violão com o irmão mais velho.",
    "O professor explicou a lição com muita paciência.",
    "Amanhã vou viajar para o interior do estado.",
    "O restaurante serve comida caseira muito gostosa.",
    "Preciso terminar esse relatório antes do prazo.",
    "A empresa lançou um novo produto no mercado nacional.",
    "O trem partiu da estação às seis horas da manhã.",
    "Ela escolheu um vestido azul para a festa de aniversário.",
    "O fazendeiro colheu bastante milho esse ano.",
    "O vento forte derrubou várias árvores no bairro.",
    "Comprei um presente especial para o meu sobrinho.",
]

SAMPLE_RATE = 16_000
MODEL_ID = "freds0/distil-whisper-large-v3-ptbr"
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
ADAPTER_PATH = Path(__file__).parent / "dataset" / "adapter"
MIN_SENTENCES_FOR_ANALYSIS = 5


# ---------------------------------------------------------------------------
# Modelo
# ---------------------------------------------------------------------------

def _load_model():
    print("Carregando modelo...", flush=True)
    _dtype = torch.float16 if DEVICE == "cuda" else torch.float32
    try:
        processor = AutoProcessor.from_pretrained(MODEL_ID)
        model = AutoModelForSpeechSeq2Seq.from_pretrained(MODEL_ID, torch_dtype=_dtype)
    except Exception:
        os.environ["HF_HUB_OFFLINE"] = "0"
        print("Cache não encontrado, baixando modelo...", flush=True)
        processor = AutoProcessor.from_pretrained(MODEL_ID)
        model = AutoModelForSpeechSeq2Seq.from_pretrained(MODEL_ID, torch_dtype=_dtype)

    model.eval()
    model = model.to(DEVICE)

    if (ADAPTER_PATH / "adapter_config.json").exists():
        try:
            from peft import PeftModel
            model = PeftModel.from_pretrained(model, str(ADAPTER_PATH))
            print("Adapter pessoal carregado.", flush=True)
        except Exception as e:
            print(f"Adapter encontrado mas falhou ao carregar: {e}", flush=True)

    return processor, model


def _transcribe(audio: np.ndarray, processor, model) -> str:
    inputs = processor(audio, sampling_rate=SAMPLE_RATE, return_tensors="pt")
    features = inputs.input_features.to(DEVICE, dtype=model.dtype)
    with torch.no_grad():
        ids = model.generate(
            features,
            forced_decoder_ids=None,
            language="portuguese",
            task="transcribe",
        )
    return processor.batch_decode(ids, skip_special_tokens=True)[0].strip()


# ---------------------------------------------------------------------------
# Gravação
# ---------------------------------------------------------------------------

def _record_until_enter() -> np.ndarray:
    """Grava em background até o usuário pressionar ENTER."""
    frames = []

    def _cb(indata, _frames, _time, _status):
        frames.append(indata.copy())

    stream = sd.InputStream(
        samplerate=SAMPLE_RATE, channels=1, dtype="float32", callback=_cb
    )
    stream.start()
    input()
    stream.stop()
    stream.close()

    if not frames:
        return np.array([], dtype=np.float32)
    return np.concatenate(frames, axis=0).squeeze()


# ---------------------------------------------------------------------------
# Sessão
# ---------------------------------------------------------------------------

def run_session():
    print("\n" + "=" * 55)
    print("  Sessão de Leitura Guiada — Wisprflow Adaptativo")
    print("=" * 55 + "\n")

    # Frases: usa adaptativas se disponíveis, senão corpus padrão
    n_adaptive = queue_size()
    if n_adaptive > 0:
        sentences = pop_sentences(n=min(n_adaptive, 15))
        print(f"Usando {len(sentences)} frases adaptativas geradas para seus padrões de erro.\n")
    else:
        sentences = DEFAULT_CORPUS
        print("Usando corpus padrão. Após a sessão, frases personalizadas serão geradas.\n")

    processor, model = _load_model()
    collector = DataCollector()
    results = []

    for i, sentence in enumerate(sentences, 1):
        print(f"[{i}/{len(sentences)}] Leia a frase abaixo em voz alta:")
        print(f'\n    "{sentence}"\n')
        print("  Pressione ENTER para começar a gravar...", end="", flush=True)
        input()
        print("  Gravando... pressione ENTER ao terminar.", flush=True)

        audio = _record_until_enter()

        if len(audio) < SAMPLE_RATE * 0.5:
            print("  Gravação muito curta, pulando.\n")
            continue

        print("  Transcrevendo...", end=" ", flush=True)
        transcription = _transcribe(audio, processor, model)
        error_rate = compute_wer(sentence.lower(), transcription.lower())

        print("pronto.")
        print(f"  Transcrito:   \"{transcription}\"")
        print(f"  Ground truth: \"{sentence}\"")

        if error_rate == 0.0:
            print("  WER: 0% ✓\n")
        else:
            print(f"  WER: {error_rate:.1%}\n")

        collector.save(
            audio=audio,
            text=transcription,
            source="read_aloud",
            ground_truth=sentence,
            wer=error_rate,
        )
        results.append({"sentence": sentence, "transcription": transcription, "wer": error_rate})

    if not results:
        print("Nenhuma gravação registrada.")
        return

    avg_wer = sum(r["wer"] for r in results) / len(results)
    counts = collector.count()

    print("-" * 45)
    print(f"Frases gravadas nesta sessão: {len(results)}")
    print(f"WER médio: {avg_wer:.1%}")
    print(f"Total no dataset: {counts['total']} registros "
          f"({counts['read_aloud']} leitura, {counts['free']} uso livre)\n")

    if len(results) >= MIN_SENTENCES_FOR_ANALYSIS:
        _post_session(avg_wer)


def _post_session(avg_wer: float):
    """Análise de erros e geração adaptativa ao final da sessão."""
    try:
        from error_analyzer import analyze_errors
        result = analyze_errors()

        if not result["summary"]:
            print("Dados insuficientes para análise adaptativa (precisa de mais sessões).")
            return

        top = result["summary"][:5]
        print(f"Palavras mais problemáticas: {', '.join(top)}")

        try:
            from adaptive_generator import generate_sentences
            print("Gerando frases adaptativas via Gemini Flash...", flush=True)
            sentences = generate_sentences(result["summary"])
            print(f"{len(sentences)} frases prontas para a próxima sessão.")
        except ValueError as e:
            print(f"\nAviso: {e}")
            print("Dica: crie um arquivo .env com OPENROUTER_API_KEY=sua_chave")
        except Exception as e:
            print(f"Erro ao gerar frases: {e}")

    except Exception as e:
        print(f"Erro na análise pós-sessão: {e}")


if __name__ == "__main__":
    run_session()
