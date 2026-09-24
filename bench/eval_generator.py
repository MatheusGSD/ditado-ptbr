"""Bench do gerador de frases adaptativas (dev-tooling): mesmo pedido, vários modelos.

Roda o caminho de produção (``adaptive_generator.request_sentences``, mesma validação)
com palavras sintéticas fixas — nada do dataset — e mede por modelo: frases válidas,
cobertura das palavras-alvo, latência, tokens (inclusive de raciocínio) e custo, que o
OpenRouter devolve no ``usage``. As rodadas intercalam os modelos para não enviesar
por horário ou rede. Faz chamadas reais: exige OPENROUTER_API_KEY e gasta créditos
(frações de centavo por chamada).

Uso:  python bench/eval_generator.py                      # modelos e rodadas padrão
      python bench/eval_generator.py --models a/b c/d --rounds 3 --n 10
Saída: bench/results/generator_<ts>.md (tabela + frases) e .json
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))  # importa o wisprflow como biblioteca

from wisprflow.training import adaptive_generator as ag  # noqa: E402  (carrega o .env)

# Padrão atual + anterior como controle; acrescente os lançamentos que o
# bench/check_models.py apontar.
# Rodada de 24/09/2026: 3.5 venceu o 3.1 em latência com a mesma validade; o
# gemini-3.8-flash saiu (raciocínio ligado: 16 s por chamada).
MODELS = [
    "google/gemini-3.5-flash-lite",  # padrão desde 24/09/2026
    "google/gemini-3.1-flash-lite",  # padrão anterior (controle)
]
# Sintéticas: palavras difíceis para ASR em PT-BR + termos técnicos que o Whisper erra.
WORDS = [
    "paralelepípedo",
    "exceção",
    "otorrinolaringologista",
    "ininteligível",
    "subsídio",
    "Docker",
    "GitHub",
    "deploy",
]


class _Recorder:
    """Repassa ao cliente real e guarda a última resposta (tokens e custo do relatório)."""

    def __init__(self, client):
        self.last = None
        self._client = client
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.last = self._client.chat.completions.create(**kwargs)
        return self.last


def coverage(sentences: list[str], words: list[str]) -> float:
    """Fração das palavras-alvo presentes em pelo menos uma frase válida."""
    targets = ag._targets(words)
    present = {tok for s in sentences for tok in ag._tokens(s)}
    hits = sum(1 for target in targets if all(t in present for t in target))
    return hits / len(targets) if targets else 0.0


def run_once(client, model: str, words: list[str], n: int) -> dict:
    rec = _Recorder(client)
    t0 = time.perf_counter()
    try:
        valid, rejected = ag.request_sentences(words, n, model=model, client=rec)
        error = None
    except ag.GenerationError as exc:
        valid, rejected, error = [], [], str(exc)
    latency = time.perf_counter() - t0
    usage = rec.last.usage.model_dump() if rec.last is not None and rec.last.usage else {}
    details = usage.get("completion_tokens_details") or {}
    raw_lines = [ln.strip() for ln in ag._response_text(rec.last).splitlines() if ln.strip()]
    return {
        "model": model,
        "served_model": getattr(rec.last, "model", None),
        "latency_s": round(latency, 2),
        "error": error,
        "valid": valid,
        "rejected": rejected,
        "coverage": round(coverage(valid, words), 2),
        # Disciplina de formato: linhas da resposta que vieram sem pontuação final
        # (a validação completa com ponto, mas o modelo deveria cumprir o pedido).
        "missing_final_punct": sum(
            1 for ln in raw_lines if not ag.ends_with_terminal_punctuation(ln)
        ),
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "reasoning_tokens": details.get("reasoning_tokens"),
        "cost_usd": usage.get("cost"),
    }


def summarize(runs: list[dict], n: int) -> dict:
    latencies = [r["latency_s"] for r in runs]
    return {
        "rounds": len(runs),
        "errors": sum(1 for r in runs if r["error"]),
        "valid_rate": round(sum(len(r["valid"]) for r in runs) / (n * len(runs)), 2),
        "coverage_mean": round(statistics.mean(r["coverage"] for r in runs), 2),
        "missing_final_punct": sum(r["missing_final_punct"] for r in runs),
        "latency_median_s": round(statistics.median(latencies), 2),
        "latency_max_s": max(latencies),
        "reasoning_tokens": sum(r["reasoning_tokens"] or 0 for r in runs),
        "cost_usd_total": round(sum(r["cost_usd"] or 0 for r in runs), 6),
    }


def render_markdown(report: dict) -> str:
    lines = [
        f"# Gerador de frases — {report['generated_at']}",
        "",
        f"Palavras sintéticas: {', '.join(report['words'])} · n={report['n']} ·"
        f" rodadas={report['rounds']} · prompt, validação e cliente da produção.",
        "",
        "| modelo | válidas | cobertura | sem ponto final | latência mediana | máx"
        " | tokens de raciocínio | custo total | erros |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for model, s in report["summary"].items():
        lines.append(
            f"| `{model}` | {s['valid_rate']:.0%} | {s['coverage_mean']:.0%}"
            f" | {s['missing_final_punct']} | {s['latency_median_s']:.2f} s"
            f" | {s['latency_max_s']:.2f} s"
            f" | {s['reasoning_tokens']} | US$ {s['cost_usd_total']:.6f} | {s['errors']} |"
        )
    lines += ["", "## Frases por modelo", ""]
    for model in report["summary"]:
        lines += [f"### `{model}`", ""]
        for i, r in enumerate((r for r in report["runs"] if r["model"] == model), 1):
            lines.append(f"Rodada {i} — {r['latency_s']:.2f} s, servido por `{r['served_model']}`:")
            if r["error"]:
                lines.append(f"- **erro:** {r['error']}")
            lines += [f"- {s}" for s in r["valid"]]
            lines += [f"- ~~{line}~~ ({reason})" for line, reason in r["rejected"]]
            lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    parser = argparse.ArgumentParser(description="Compara modelos no gerador de frases.")
    parser.add_argument("--models", nargs="+", default=MODELS)
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--n", type=int, default=10)
    args = parser.parse_args(argv)

    try:
        client = ag.make_client()
    except ValueError as exc:
        sys.exit(str(exc))
    runs = []
    for rnd in range(1, args.rounds + 1):
        for model in args.models:  # intercalado: cada rodada passa por todos os modelos
            run = run_once(client, model, WORDS, args.n)
            runs.append(run)
            status = run["error"] or f"{len(run['valid'])}/{args.n} válidas"
            print(f"rodada {rnd} · {model}: {status} · {run['latency_s']:.2f} s", flush=True)

    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "words": WORDS,
        "n": args.n,
        "rounds": args.rounds,
        "summary": {
            m: summarize([r for r in runs if r["model"] == m], args.n) for m in args.models
        },
        "runs": runs,
    }
    out_dir = ROOT / "bench" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = out_dir / f"generator_{time.strftime('%Y%m%d-%H%M%S')}"
    stem.with_suffix(".json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    stem.with_suffix(".md").write_text(render_markdown(report), encoding="utf-8")
    print(f"relatório em {stem}.md e .json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
