"""Sessão de leitura guiada para coleta de dados de treinamento adaptativo.

Mostra frases para o usuário ler em voz alta, grava cada leitura, transcreve e
compara com o texto-alvo (WER). Ao final, gera frases adaptativas focadas nas
palavras com mais erro.
"""

from __future__ import annotations

import numpy as np
import sounddevice as sd
from jiwer import wer as compute_wer

from .. import config
from ..model import load_model, transcribe
from .adaptive_generator import pop_sentences, queue_size
from .data_collector import DataCollector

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

MIN_SENTENCES_FOR_ANALYSIS = 5


# ---------------------------------------------------------------------------
# Gravação
# ---------------------------------------------------------------------------


def _record_until_enter() -> np.ndarray:
    """Grava em background até o usuário pressionar ENTER."""
    frames = []

    def _cb(indata, _frames, _time, _status):
        frames.append(indata.copy())

    stream = sd.InputStream(
        samplerate=config.SAMPLE_RATE, channels=1, dtype="float32", callback=_cb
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


def run_session() -> None:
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

    processor, model, device = load_model()
    collector = DataCollector()
    results = []

    for i, sentence in enumerate(sentences, 1):
        print(f"[{i}/{len(sentences)}] Leia a frase abaixo em voz alta:")
        print(f'\n    "{sentence}"\n')
        print("  Pressione ENTER para começar a gravar...", end="", flush=True)
        input()
        print("  Gravando... pressione ENTER ao terminar.", flush=True)

        audio = _record_until_enter()

        if len(audio) < config.SAMPLE_RATE * 0.5:
            print("  Gravação muito curta, pulando.\n")
            continue

        print("  Transcrevendo...", end=" ", flush=True)
        transcription = transcribe(audio, processor, model, device) or ""
        error_rate = compute_wer(sentence.lower(), transcription.lower())

        print("pronto.")
        print(f'  Transcrito:   "{transcription}"')
        print(f'  Ground truth: "{sentence}"')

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
    print(
        f"Total no dataset: {counts['total']} registros "
        f"({counts['read_aloud']} leitura, {counts['free']} uso livre)\n"
    )

    if len(results) >= MIN_SENTENCES_FOR_ANALYSIS:
        _post_session()


def _post_session() -> None:
    """Análise de erros e geração adaptativa ao final da sessão."""
    try:
        from .error_analyzer import analyze_errors

        result = analyze_errors()

        if not result["summary"]:
            print("Dados insuficientes para análise adaptativa (precisa de mais sessões).")
            return

        top = result["summary"][:5]
        print(f"Palavras mais problemáticas: {', '.join(top)}")

        try:
            from .adaptive_generator import generate_sentences, resolve_model

            print(f"Gerando frases adaptativas via OpenRouter ({resolve_model()})...", flush=True)
            sentences = generate_sentences(result["summary"])
            print(f"{len(sentences)} frases prontas para a próxima sessão.")
        except ValueError as exc:
            print(f"\nAviso: {exc}")
            print("Dica: crie um arquivo .env com OPENROUTER_API_KEY=sua_chave")
        except Exception as exc:
            print(f"Erro ao gerar frases: {exc}")

    except Exception as exc:
        print(f"Erro na análise pós-sessão: {exc}")


def main() -> None:
    run_session()


if __name__ == "__main__":
    main()
