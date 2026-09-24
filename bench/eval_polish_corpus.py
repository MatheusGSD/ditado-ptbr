"""Bench do polimento sobre o corpus de avaliação (dev-tooling) — M2 do plano.

Roda os casos do corpus (IDs de ``bench/inputs/eval_corpus_v1_proposta.jsonl``; o texto
cru vem do histórico) por cada modelo candidato com o prompt de produção
(``polish.build_messages``, temperatura 0,2), em repetições intercaladas. Mede
latência, a fração que passaria do teto de 4 s do app (lá, o ditado cai no texto cru),
custo e tokens de raciocínio. Qualidade: gold do ``lineup.py``, um juiz que avalia os
candidatos lado a lado e às cegas (ordem sorteada por caso) e checagens automáticas de
fidelidade (negações e números preservados, tamanho) que marcam casos para revisão
humana — o juiz apoia a triagem, não decide sozinho.

Chamadas reais ao OpenRouter com textos reais de ditado; ``--budget`` interrompe a
rodada ao atingir o custo (o OpenRouter devolve o custo de cada chamada).

Uso:  python bench/eval_polish_corpus.py --limit 2            # piloto
      python bench/eval_polish_corpus.py --budget 1.5
      python bench/eval_polish_corpus.py --models a/b c/d --minimal-reasoning c/d
Saída: bench/results/polish_corpus_<ts>.md (resumo + casos marcados) e .json (tudo)
"""

from __future__ import annotations

import argparse
import json
import random
import re
import statistics
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))  # importa o wisprflow como biblioteca

import lineup  # noqa: E402  (bench/, mesmo diretório)

from wisprflow import polish  # noqa: E402
from wisprflow.storage import HistoryStore  # noqa: E402

CORPUS = ROOT / "bench" / "inputs" / "eval_corpus_v1_proposta.jsonl"
MODELS = ["google/gemini-3.1-flash-lite", "google/gemini-3.5-flash-lite"]
APP_TIMEOUT_S = polish.DEFAULT_TIMEOUT  # teto do app: acima disso, cola o cru
HTTP_TIMEOUT_S = 60.0  # o bench espera mais para medir a cauda inteira
NEGATIONS = {"não", "nunca", "nem", "nenhum", "nenhuma", "ninguém", "nada", "jamais"}
CRITERIA = ("fidelidade", "limpeza", "gramatica", "disciplina", "overall")

JUDGE_SYSTEM = (
    "Você é um avaliador rigoroso de correções de transcrição de ditado em Português do "
    "Brasil. Recebe o TEXTO CRU (saída do reconhecimento de fala), uma CORREÇÃO IDEAL de "
    "referência e várias CORREÇÕES CANDIDATAS rotuladas (A, B, ...). Avalie cada candidata "
    "pelo 'polish': remover hesitações/cacoetes/repetições, corrigir pontuação/acentuação/"
    "caixa/gramática, PRESERVAR sentido, registro, negações, números e nomes do cru, sem "
    "inventar, sem responder/comentar o conteúdo e sem traduzir. A IDEAL é referência, não "
    "gabarito literal. Notas inteiras de 0 a 10. Responda APENAS com um JSON no formato "
    '{"A": {"fidelidade": n, "limpeza": n, "gramatica": n, "disciplina": n, "overall": n, '
    '"nota": "<uma frase>"}, "B": {...}}.'
)


def load_cases(path: Path, limit: int | None) -> list[dict]:
    """Casos do corpus com o texto cru atual do histórico (ordem do arquivo)."""
    ids = [json.loads(line)["id"] for line in path.read_text(encoding="utf-8").splitlines() if line]
    by_id = {str(e.get("id")): e for e in HistoryStore().snapshot().entries}
    cases = []
    for eid in ids:
        raw = (by_id.get(str(eid), {}).get("transcription") or "").strip()
        if raw:
            cases.append({"id": str(eid), "raw": raw})
    return cases[:limit] if limit else cases


def call(model: str, messages: list[dict], key: str, *, temperature: float, extra=None) -> dict:
    """POST chat/completions; devolve texto, latência, uso (custo/tokens) e quem serviu."""
    payload = {"model": model, "messages": messages, "temperature": temperature, **(extra or {})}
    req = urllib.request.Request(
        polish.OPENROUTER_ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "X-Title": "Wisprflow-Bench",
        },
        method="POST",
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = (data["choices"][0]["message"]["content"] or "").strip()
    except Exception as exc:  # noqa: BLE001 — uma falha vira dado, não derruba a rodada
        return {"error": f"{type(exc).__name__}: {exc}", "latency": time.perf_counter() - t0}
    usage = data.get("usage") or {}
    details = usage.get("completion_tokens_details") or {}
    return {
        "text": text,
        "latency": time.perf_counter() - t0,
        "cost": usage.get("cost") or 0.0,
        "reasoning_tokens": details.get("reasoning_tokens") or 0,
        "served_model": data.get("model"),
        "provider": data.get("provider"),
    }


def fidelity_flags(raw: str, out: str) -> list[str]:
    """Sinais objetivos para revisão humana (não são veredito)."""
    flags = []
    raw_tokens = re.findall(r"\w+", raw.casefold())
    out_tokens = re.findall(r"\w+", out.casefold())
    if sum(t in NEGATIONS for t in out_tokens) < sum(t in NEGATIONS for t in raw_tokens):
        flags.append("negação a menos")
    missing = set(re.findall(r"\d+", raw)) - set(re.findall(r"\d+", out))
    if missing:
        flags.append(f"número sumiu: {sorted(missing)}")
    ratio = len(out) / max(1, len(raw))
    if ratio < 0.6 or ratio > 1.4:
        flags.append(f"tamanho x{ratio:.2f}")
    return flags


def judge_blind(raw: str, gold: str, outputs: dict[str, str], key: str, rng) -> tuple[dict, float]:
    """Notas por modelo, com os candidatos rotulados em ordem sorteada; devolve (notas, custo)."""
    models = list(outputs)
    rng.shuffle(models)
    labels = {chr(ord("A") + i): model for i, model in enumerate(models)}
    body = "\n\n".join(f"CANDIDATA {label}:\n{outputs[m]}" for label, m in labels.items())
    user = f"TEXTO CRU:\n{raw}\n\nCORREÇÃO IDEAL:\n{gold}\n\n{body}\n\nResponda só com o JSON."
    res = call(
        lineup.JUDGE,
        [{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": user}],
        key,
        temperature=0.0,
    )
    if res.get("error"):
        return {}, 0.0
    try:
        found = re.search(r"\{.*\}", res["text"], re.DOTALL)
        parsed = json.loads(found.group(0) if found else res["text"])
    except ValueError:
        return {}, res["cost"]
    scores = {}
    for label, model in labels.items():
        item = parsed.get(label) or {}
        scores[model] = {k: item.get(k) for k in CRITERIA} | {"nota": item.get("nota", "")}
    return scores, res["cost"]


def summarize(model: str, runs: list[dict], cases: list[dict]) -> dict:
    ok = [r for r in runs if not r.get("error")]
    lat = sorted(r["latency"] for r in ok)
    scored = [c["scores"][model] for c in cases if model in c.get("scores", {})]

    def mean(key):
        vals = [s[key] for s in scored if isinstance(s.get(key), (int, float))]
        return round(statistics.mean(vals), 2) if vals else None

    return {
        "calls": len(runs),
        "errors": len(runs) - len(ok),
        "latency_p50": round(lat[len(lat) // 2], 2) if lat else None,
        "latency_p95": round(lat[min(len(lat) - 1, int(len(lat) * 0.95))], 2) if lat else None,
        "over_app_timeout": round(sum(v > APP_TIMEOUT_S for v in lat) / len(lat), 3)
        if lat
        else None,
        "reasoning_tokens": sum(r.get("reasoning_tokens", 0) for r in ok),
        "cost": round(sum(r.get("cost", 0.0) for r in ok), 6),
        "judged": len(scored),
        **{f"judge_{k}": mean(k) for k in CRITERIA},
        "flagged": sum(1 for c in cases if c["flags"].get(model)),
        # Inalterado não é defeito (o cru pode já vir limpo); só informa o quanto o modelo mexe.
        "unchanged": sum(1 for c in cases if c["outputs"].get(model, "").strip() == c["raw"]),
    }


def render_markdown(report: dict) -> str:
    lines = [
        f"# Polimento no corpus — {report['generated_at']}",
        "",
        f"{report['n_cases']} casos · {report['runs']} repetições · gold `{report['gold']}` ·"
        f" juiz `{report['judge']}` (às cegas) · custo total US$ {report['cost_total']:.4f}"
        + (" · **interrompido pelo teto de custo**" if report["stopped_by_budget"] else ""),
        "",
        "| modelo | overall | fidelidade | limpeza | gramática | disciplina | P50 | P95"
        " | > 4 s | raciocínio | custo | marcados | inalterados | erros |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for model, s in report["summary"].items():
        over = f"{s['over_app_timeout']:.1%}" if s["over_app_timeout"] is not None else "—"
        lines.append(
            f"| `{model}` | {s['judge_overall']} | {s['judge_fidelidade']} | {s['judge_limpeza']}"
            f" | {s['judge_gramatica']} | {s['judge_disciplina']} | {s['latency_p50']} s"
            f" | {s['latency_p95']} s | {over} | {s['reasoning_tokens']}"
            f" | US$ {s['cost']:.4f} | {s['flagged']} | {s['unchanged']} | {s['errors']} |"
        )
    lines += ["", "## Casos marcados para revisão humana", ""]
    for case in report["cases"]:
        if not any(case["flags"].values()):
            continue
        lines += [
            f"### {case['id']}",
            "",
            f"- **cru:** {case['raw']}",
            f"- **gold:** {case['gold']}",
        ]
        for model, out in case["outputs"].items():
            flags = case["flags"].get(model) or []
            note = (case.get("scores", {}).get(model) or {}).get("nota", "")
            lines.append(
                f"- **`{model}`** {flags} — {out}" + (f" _(juiz: {note})_" if note else "")
            )
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    parser = argparse.ArgumentParser(description="Bench do polimento no corpus de avaliação.")
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--models", nargs="+", default=MODELS)
    parser.add_argument(
        "--minimal-reasoning", nargs="*", default=[], help="modelos com raciocínio mínimo"
    )
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--limit", type=int, default=None, help="só os N primeiros casos")
    parser.add_argument("--budget", type=float, default=2.0, help="teto de custo em US$")
    parser.add_argument("--seed", type=int, default=24092026)
    args = parser.parse_args(argv)

    key = polish.resolve_api_key(None)
    if not key:
        sys.exit("Sem OPENROUTER_API_KEY (.env/env).")
    rng = random.Random(args.seed)
    cases = load_cases(args.corpus, None)
    # O arquivo vem agrupado por faixa de duração: embaralhar faz uma parada pelo teto de
    # custo (ou --limit) cortar uma amostra representativa, não só as falas curtas.
    rng.shuffle(cases)
    cases = cases[: args.limit] if args.limit else cases
    # Gemini 3.x Flash recusa reasoning.enabled=false (400); "minimal" zera o raciocínio.
    extra = {m: {"reasoning": {"effort": "minimal"}} for m in args.minimal_reasoning}
    runs: dict[str, list[dict]] = {m: [] for m in args.models}
    spent, stopped = 0.0, False

    for n, case in enumerate(cases, 1):
        if spent >= args.budget:
            stopped = True
            break
        messages = polish.build_messages(case["raw"])
        gold = call(lineup.GOLD, messages, key, temperature=0.0)
        spent += gold.get("cost", 0.0)
        case["gold"] = polish.clean_output(gold.get("text", "")) or case["raw"]
        case["outputs"], case["flags"] = {}, {}
        for rep in range(args.runs):
            order = list(args.models)
            rng.shuffle(order)  # intercalado e sem posição fixa
            for model in order:
                res = call(model, messages, key, temperature=0.2, extra=extra.get(model))
                spent += res.get("cost", 0.0)
                runs[model].append(res)
                if rep == 0:  # a 1ª saída é a avaliada; as demais só medem latência
                    out = polish.clean_output(res.get("text", "")) or case["raw"]
                    case["outputs"][model] = out
                    case["flags"][model] = (
                        [f"erro: {res['error']}"]
                        if res.get("error")
                        else fidelity_flags(case["raw"], out)
                    )
        case["scores"], judge_cost = judge_blind(
            case["raw"], case["gold"], case["outputs"], key, rng
        )
        spent += judge_cost
        print(f"caso {n}/{len(cases)} ({case['id']}) · gasto US$ {spent:.4f}", flush=True)

    done = [c for c in cases if "outputs" in c]
    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "gold": lineup.GOLD,
        "judge": lineup.JUDGE,
        "runs": args.runs,
        "n_cases": len(done),
        "cost_total": round(spent, 6),
        "stopped_by_budget": stopped,
        "minimal_reasoning": args.minimal_reasoning,
        "summary": {m: summarize(m, runs[m], done) for m in args.models},
        "cases": done,
    }
    out_dir = ROOT / "bench" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = out_dir / f"polish_corpus_{time.strftime('%Y%m%d-%H%M%S')}"
    stem.with_suffix(".json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    stem.with_suffix(".md").write_text(render_markdown(report), encoding="utf-8")
    print(f"relatório em {stem}.md e .json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
