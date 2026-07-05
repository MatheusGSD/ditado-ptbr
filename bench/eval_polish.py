"""Bench do passo de POLISH — dev-tooling (NÃO faz parte do produto; vive em bench/).

Roda o MESMO transcrito cru do Whisper por vários modelos (locais in-process + nuvem
OpenRouter), mede LATÊNCIA e compara a QUALIDADE contra um "gold" (correção ideal feita
por um modelo forte). O gold também serve de alvo p/ um futuro LoRA.

Uso:
  # 1) leia um texto médio pelo app (push-to-talk) → cai no metadata.jsonl
  python bench/eval_polish.py                 # usa o último ditado livre do metadata
  python bench/eval_polish.py --input cru.txt # ou um arquivo com o transcrito cru
  python bench/eval_polish.py --force-cpu     # força CPU nos modelos locais (WISPRFLOW_FORCE_CPU)

Edite os modelos em bench/lineup.py. Precisa de OPENROUTER_API_KEY (.env/env) p/ gold,
juiz e candidatos de nuvem. Resultados em bench/results/run_<ts>.{md,json}.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

# O bench BAIXA modelos da HF → força online ANTES de importar wisprflow/huggingface_hub
# (polish_local seta HF_HUB_OFFLINE=1 p/ o app; o setdefault dele não sobrescreve este "0").
os.environ["HF_HUB_OFFLINE"] = "0"

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))  # importa o wisprflow como biblioteca
sys.path.insert(0, str(Path(__file__).resolve().parent))  # importa lineup.py

import lineup  # noqa: E402

from wisprflow import config, polish  # noqa: E402

# Console Windows é cp1252 por padrão e estoura ao imprimir acentos/setas — força UTF-8.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

RESULTS_DIR = Path(__file__).resolve().parent / "results"

JUDGE_SYSTEM = (
    "Você é um avaliador rigoroso de correções de transcrição de ditado em Português do "
    "Brasil. Recebe: o TEXTO CRU (saída bruta do reconhecimento de fala), uma CORREÇÃO IDEAL "
    "(referência feita por um modelo forte) e uma CORREÇÃO CANDIDATA. Avalie quão bem a "
    "CANDIDATA executa o 'polish': remover hesitações/cacoetes/repetições, corrigir "
    "pontuação/acentuação/caixa/gramática, PRESERVAR o sentido e o registro do cru, sem "
    "inventar informação, sem responder/comentar o conteúdo e sem traduzir. Use a IDEAL como "
    "referência do que é uma boa correção, mas julgue a CANDIDATA pelos critérios (não precisa "
    "ser idêntica à ideal). Notas inteiras de 0 a 10. Responda APENAS com um JSON: "
    '{"fidelidade": <0-10>, "limpeza": <0-10>, "gramatica": <0-10>, "disciplina": <0-10>, '
    '"overall": <0-10>, "nota": "<uma frase>"}. fidelidade=preservou o sentido; '
    "limpeza=removeu cacoetes/hesitações; gramatica=pontuação/acentuação/caixa; "
    "disciplina=não inventou/respondeu/traduziu/reescreveu demais; overall=qualidade geral."
)


# --------------------------------------------------------------------------- entrada
def get_raw(args) -> str:
    """Transcrito cru: de --input (arquivo) ou do último ditado livre do metadata.jsonl."""
    if args.input:
        return Path(args.input).read_text(encoding="utf-8").strip()
    path = config.METADATA_FILE
    if not path.exists():
        sys.exit(f"Sem metadata em {path}. Leia um texto pelo app ou use --input.")
    frees = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            e = json.loads(line)
            if e.get("source") == "free" and (e.get("transcription") or "").strip():
                frees.append(e)
    if not frees:
        sys.exit("Sem ditado livre no metadata.jsonl — leia um texto pelo app primeiro.")
    frees.sort(key=lambda e: e.get("timestamp", 0))
    return frees[-1]["transcription"].strip()


# ------------------------------------------------------------------- chamadas OpenRouter
def _chat(model: str, system: str, user: str, key: str, *, timeout: float = 120) -> str:
    """POST chat/completions na OpenRouter; devolve o texto da resposta."""
    payload = json.dumps(
        {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.0,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        polish.OPENROUTER_ENDPOINT,
        data=payload,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "X-Title": "Wisprflow-Bench",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return (data["choices"][0]["message"]["content"] or "").strip()


def _extract_json(text: str) -> dict:
    """Extrai o 1º objeto JSON do texto (tolera cercas ```json e prosa em volta)."""
    m = re.search(r"\{.*\}", text, re.DOTALL)
    return json.loads(m.group(0) if m else text)


def _polish_cloud_extra(
    raw: str, model: str, key: str, extra: dict, *, timeout: float = 120
) -> str:
    """Como ``polish.polish``, mas mescla campos extras no payload OpenRouter (roteamento
    pinado em provedor rápido, reasoning) — recurso só do bench; o produto adota depois
    se o candidato vencer. Mesmo prompt (``build_messages``) e mesma limpeza de saída."""
    payload = json.dumps(
        {
            "model": model,
            "messages": polish.build_messages(raw),
            "temperature": 0.2,
            **extra,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        polish.OPENROUTER_ENDPOINT,
        data=payload,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "X-Title": "Wisprflow-Bench",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    out = polish.clean_output((data["choices"][0]["message"]["content"] or "").strip())
    return out or raw


# ------------------------------------------------------------------- rodar candidato
def run_candidate(c: dict, raw: str, key: str) -> dict:
    """Roda o polish de um candidato; mede latência. Erro vira {'error': ...} (não derruba o bench)."""
    prov, model = c["provider"], c["model"]
    try:
        if prov == "embedded":
            from wisprflow import polish_local

            t0 = time.perf_counter()
            polish_local._load(model)  # baixa (1ª vez) + carrega no device
            load_t = time.perf_counter() - t0
            # warmup: a 1ª geração compila kernels (XPU) — descartar p/ medir latência QUENTE
            polish_local.polish(raw, model=model, max_new_tokens=lineup.EMBEDDED_MAX_NEW_TOKENS)
            t0 = time.perf_counter()
            out = polish_local.polish(
                raw, model=model, max_new_tokens=lineup.EMBEDDED_MAX_NEW_TOKENS
            )
            return {"output": out, "latency": time.perf_counter() - t0, "load": load_t}
        # openrouter: mediana de N chamadas
        times, out = [], raw
        for _ in range(lineup.LATENCY_RUNS):
            t0 = time.perf_counter()
            if c.get("extra"):
                out = _polish_cloud_extra(raw, model, key, c["extra"])
            else:
                out = polish.polish(
                    raw, model=model, api_key=key, endpoint=polish.OPENROUTER_ENDPOINT, timeout=120
                )
            times.append(time.perf_counter() - t0)
        times.sort()
        return {"output": out, "latency": times[len(times) // 2], "load": None}
    except Exception as exc:  # noqa: BLE001 — um modelo quebrar não pode derrubar o bench
        return {"error": f"{type(exc).__name__}: {exc}"}


# ------------------------------------------------------------------- juiz + métricas
def judge(raw: str, gold: str, cand: str, key: str) -> dict:
    """Média de JUDGE_REPEATS avaliações do candidato vs gold."""
    user = (
        f"TEXTO CRU:\n{raw}\n\nCORREÇÃO IDEAL (referência):\n{gold}\n\n"
        f"CORREÇÃO CANDIDATA (avalie):\n{cand}\n\nResponda só com o JSON."
    )
    keys = ("fidelidade", "limpeza", "gramatica", "disciplina", "overall")
    acc: dict = {k: [] for k in keys}
    nota = ""
    for _ in range(max(1, lineup.JUDGE_REPEATS)):
        try:
            j = _extract_json(_chat(lineup.JUDGE, JUDGE_SYSTEM, user, key, timeout=90))
        except Exception:  # noqa: BLE001
            continue
        for k in keys:
            if isinstance(j.get(k), (int, float)):
                acc[k].append(float(j[k]))
        nota = j.get("nota", nota) or nota
    out = {k: (round(sum(v) / len(v), 1) if v else None) for k, v in acc.items()}
    out["nota"] = nota
    return out


def metrics(cand: str, gold: str, raw: str) -> dict:
    """Métricas objetivas (sem juiz): proximidade ao gold, mudança vs cru, razão de tamanho."""
    sim = difflib.SequenceMatcher(None, cand, gold).ratio()
    delta = 1 - difflib.SequenceMatcher(None, cand, raw).ratio()
    return {
        "sim_gold": round(sim, 2),
        "delta_raw": round(delta, 2),
        "len_ratio": round(len(cand) / max(1, len(raw)), 2),
    }


# ------------------------------------------------------------------- relatório
def build_markdown(raw: str, gold: str, rows: list[dict], ts: str) -> str:
    out = [f"# Bench polish — {ts}\n", "## Lineup\n"]
    out.append(
        f"- **Gold:** `{lineup.GOLD}` · **Juiz:** `{lineup.JUDGE}` (x{lineup.JUDGE_REPEATS})\n"
    )
    out.append("\n## Leaderboard (ordenado por overall do juiz)\n")
    out.append(
        "| # | Modelo | Via | Latência (s) | Carga (s) | Overall | Fid | Limp | Gram | Disc | sim_gold | Δvs_cru | len |"
    )
    out.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for i, r in enumerate(rows, 1):
        if r.get("error"):
            out.append(
                f"| {i} | `{r['model']}` | {r['provider']} | — | — | ERRO | | | | | | | {r['error'][:60]} |"
            )
            continue
        j, m = r["judge"], r["metrics"]
        load = f"{r['load']:.1f}" if r.get("load") is not None else "—"
        flag = " ⚠️=cru" if r["output"].strip() == raw.strip() else ""
        out.append(
            f"| {i} | `{r['model']}`{flag} | {r['provider']} | {r['latency']:.2f} | {load} | "
            f"**{j.get('overall')}** | {j.get('fidelidade')} | {j.get('limpeza')} | "
            f"{j.get('gramatica')} | {j.get('disciplina')} | {m['sim_gold']} | {m['delta_raw']} | {m['len_ratio']} |"
        )
    out.append("\n## Texto cru (entrada)\n")
    out.append(f"> {raw}\n")
    out.append("\n## Correção IDEAL (gold)\n")
    out.append(f"> {gold}\n")
    out.append("\n## Saídas dos candidatos\n")
    for r in rows:
        if r.get("error"):
            out.append(f"\n### `{r['model']}` ({r['provider']}) — ERRO\n```\n{r['error']}\n```")
        else:
            nota = r["judge"].get("nota", "")
            out.append(f"\n### `{r['model']}` ({r['provider']})\n_{nota}_\n```\n{r['output']}\n```")
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------- main
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Bench do passo de polish (dev-tooling).")
    parser.add_argument("--input", type=str, default=None, help="arquivo com o transcrito cru")
    parser.add_argument("--force-cpu", action="store_true", help="WISPRFLOW_FORCE_CPU=1 nos locais")
    parser.add_argument(
        "--cloud-only", action="store_true", help="só candidatos OpenRouter (spot-test rápido)"
    )
    parser.add_argument("--list", action="store_true", help="só lista o lineup e sai")
    args = parser.parse_args(argv)

    candidates = lineup.CANDIDATES
    if args.cloud_only:
        candidates = [c for c in candidates if c["provider"] == "openrouter"]

    if args.list:
        print(f"Gold: {lineup.GOLD} | Juiz: {lineup.JUDGE}")
        for c in lineup.CANDIDATES:
            print(f"  - [{c['provider']}] {c['model']}")
        return 0

    if args.force_cpu:
        os.environ["WISPRFLOW_FORCE_CPU"] = "1"

    key = polish.resolve_api_key(None)
    if not key:
        sys.exit("Sem OPENROUTER_API_KEY (.env/env) — necessário p/ gold, juiz e nuvem.")

    raw = get_raw(args)
    print(f"\n=== TEXTO CRU ({len(raw)} chars) ===\n{raw}\n")

    print(f"Gerando gold com {lineup.GOLD}...", flush=True)
    gold = polish.polish(
        raw, model=lineup.GOLD, api_key=key, endpoint=polish.OPENROUTER_ENDPOINT, timeout=180
    )
    print(f"=== GOLD ===\n{gold}\n")

    rows = []
    for c in candidates:
        # roteamento pinado (extra.provider.order) entra no nome exibido: "modelo @groq"
        pinned = (c.get("extra", {}).get("provider") or {}).get("order") or []
        display = c["model"] + (f" @{pinned[0]}" if pinned else "")
        print(f"→ {c['provider']}:{display} ...", flush=True)
        r = {"model": display, "provider": c["provider"], **run_candidate(c, raw, key)}
        if not r.get("error"):
            r["metrics"] = metrics(r["output"], gold, raw)
            r["judge"] = judge(raw, gold, r["output"], key)
            ov = r["judge"].get("overall")
            print(f"   overall={ov} latência={r['latency']:.2f}s", flush=True)
        else:
            print(f"   ERRO: {r['error']}", flush=True)
        rows.append(r)

    # ordena: sucesso por overall desc; erros no fim
    rows.sort(key=lambda r: r.get("judge", {}).get("overall") or -1, reverse=True)

    ts = time.strftime("%Y%m%d-%H%M%S")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    md_path = RESULTS_DIR / f"run_{ts}.md"
    json_path = RESULTS_DIR / f"run_{ts}.json"
    md_path.write_text(build_markdown(raw, gold, rows, ts), encoding="utf-8")
    json_path.write_text(
        json.dumps(
            {"ts": ts, "raw": raw, "gold": gold, "lineup": vars_public(), "rows": rows},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\nRelatório: {md_path}\n        + {json_path}")
    return 0


def vars_public() -> dict:
    return {"gold": lineup.GOLD, "judge": lineup.JUDGE, "candidates": lineup.CANDIDATES}


if __name__ == "__main__":
    raise SystemExit(main())
