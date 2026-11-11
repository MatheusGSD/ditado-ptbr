"""Vigilância de modelos (dev-tooling): os IDs em uso ainda existem? Há versão mais nova?

Modelos são lançados e aposentados o tempo todo. Este script reúne os IDs de nuvem que o
projeto usa — padrões do polimento e do gerador, sugestões da UI, escolhas explícitas
(``settings.json`` e ``OPENROUTER_MODEL``) e os benches — e consulta o catálogo público
do OpenRouter (GET sem chave; nada é enviado). Aponta ID ausente, expiração próxima e
versões mais novas da mesma família. Versão nova não troca padrão sozinha: pede um
bench (``eval_generator.py``, ``eval_polish.py``) antes.

Os modelos chamados direto na API da Anthropic (``claude-haiku-5-5``) são conferidos pelo
ID equivalente no mesmo catálogo (``anthropic/claude-haiku-5.5``): é público, sem chave.

Modelos locais (Hugging Face/Ollama) ficam de fora: não somem do cache. A revisão do
ASR é conferida por ``baseline_report.py --remote``.

Uso:  python bench/check_models.py                 # relatório
      python bench/check_models.py --strict        # código 1 se houver ID ausente/expirando
      python bench/check_models.py --catalog c.json  # catálogo salvo (offline)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))  # importa o wisprflow como biblioteca

CATALOG_URL = "https://openrouter.ai/api/v1/models"
WARN_DAYS = 30
# "gemini-3.1-flash-lite" → prefixo "gemini", versão "3.1", sufixo "-flash-lite".
_NAME_RE = re.compile(r"^(?P<prefix>[a-z][a-z-]*?)-?(?P<version>\d+(?:\.\d+)*)(?P<suffix>.*)$")
# Marcas de estágio/data que não mudam a família (preview de hoje, estável de amanhã).
_STAGE_RE = re.compile(r"(?:-(?:preview|exp|latest|\d{3,}))+$")
# ID da API da Anthropic: "claude-haiku-5-5" (versão com hífen) ou "claude-opus-5".
_ANTHROPIC_RE = re.compile(r"^(claude-[a-z]+)-(\d+)(?:-(\d+))?$")


def openrouter_id(anthropic_model: str) -> str | None:
    """ID do catálogo do OpenRouter para um modelo da API da Anthropic; ``None`` se o ID
    não tem o formato ``claude-<linha>-<versão>`` ("claude-haiku-5-5" →
    "anthropic/claude-haiku-5.5")."""
    match = _ANTHROPIC_RE.match((anthropic_model or "").strip().lower())
    if match is None:
        return None
    version = match[2] + (f".{match[3]}" if match[3] else "")
    return f"anthropic/{match[1]}-{version}"


def family(model_id: str) -> tuple[str, str, tuple[int, ...], str] | None:
    """``(vendor, prefixo, versão, sufixo_da_família)`` ou ``None`` se não houver versão."""
    vendor, _, name = model_id.partition("/")
    if not name or ":" in name:  # ":batch"/":free" são variantes de cobrança, não modelos
        return None
    match = _NAME_RE.match(name.lower())
    if match is None:
        return None
    version = tuple(int(part) for part in match["version"].split("."))
    return vendor.lower(), match["prefix"], version, _STAGE_RE.sub("", match["suffix"])


def newer_in_family(model_id: str, catalog_ids: list[str]) -> list[str]:
    """IDs do catálogo da mesma família com versão maior, do mais novo ao mais antigo."""
    base = family(model_id)
    if base is None:
        return []
    found = []
    for other in catalog_ids:
        fam = family(other)
        if fam and fam[:2] == base[:2] and fam[3] == base[3] and fam[2] > base[2]:
            found.append((fam[2], other))
    return [other for _, other in sorted(found, reverse=True)]


def check(used: dict[str, list[str]], catalog: list[dict], today: date) -> list[dict]:
    """Uma linha por ID em uso: onde aparece, situação no catálogo e versões mais novas."""
    by_id = {m["id"]: m for m in catalog}
    rows = []
    for model_id, where in sorted(used.items()):
        entry = by_id.get(model_id)
        if entry is None:
            status, problem = "AUSENTE do catálogo", True
        elif entry.get("expiration_date"):
            days = (date.fromisoformat(entry["expiration_date"][:10]) - today).days
            status = f"expira em {entry['expiration_date']} ({days} dias)"
            problem = days <= WARN_DAYS
        else:
            status, problem = "ok", False
        rows.append(
            {
                "id": model_id,
                "where": where,
                "status": status,
                "problem": problem,
                "newer": newer_in_family(model_id, list(by_id)),
            }
        )
    return rows


def used_models() -> dict[str, list[str]]:
    """ID de nuvem → onde o projeto o usa (código, escolhas explícitas e benches)."""
    import eval_generator  # bench/; importa o gerador, que carrega o .env
    import lineup

    from wisprflow import polish
    from wisprflow.datadir import DataDir
    from wisprflow.training import adaptive_generator

    used: dict[str, list[str]] = {}

    def add(model_id: str | None, where: str) -> None:
        if model_id and "/" in model_id:
            used.setdefault(model_id.strip(), []).append(where)

    add(polish.DEFAULT_MODEL, "padrão do polimento")
    for model_id in polish.SUGGESTED_MODELS:
        add(model_id, "sugestão na UI")
    add(openrouter_id(polish.DEFAULT_ANTHROPIC_MODEL), "padrão do polimento na Anthropic")
    for model_id in polish.SUGGESTED_ANTHROPIC_MODELS:
        add(openrouter_id(model_id), "sugestão na UI (Anthropic)")
    add(adaptive_generator.DEFAULT_MODEL, "padrão do gerador")
    # Só o que está gravado no arquivo é escolha do usuário; load_settings() completaria com
    # o padrão do código (desde a A4 o arquivo guarda só o que difere dele).
    try:
        stored = json.loads(DataDir().settings_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    if isinstance(stored, dict) and stored.get("openrouter_model") != polish.DEFAULT_MODEL:
        add(stored.get("openrouter_model"), "settings.json (sua escolha)")
    if isinstance(stored, dict) and stored.get("anthropic_model"):
        add(openrouter_id(stored["anthropic_model"]), "settings.json (sua escolha, Anthropic)")
    add(os.getenv("OPENROUTER_MODEL"), "OPENROUTER_MODEL (env/.env)")
    add(lineup.GOLD, "bench: gold")
    add(lineup.JUDGE, "bench: juiz")
    for cand in lineup.CANDIDATES:
        if cand.get("provider") == "openrouter":
            add(cand["model"], "bench: candidato do polimento")
    for model_id in eval_generator.MODELS:
        add(model_id, "bench: gerador")
    return used


def load_catalog(path: Path | None) -> list[dict]:
    if path is not None:
        return json.loads(path.read_text(encoding="utf-8"))["data"]
    req = urllib.request.Request(CATALOG_URL, headers={"User-Agent": "wisprflow-check-models"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))["data"]


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    parser = argparse.ArgumentParser(description="Vigilância dos modelos de nuvem em uso.")
    parser.add_argument("--catalog", type=Path, help="JSON salvo de /api/v1/models")
    parser.add_argument(
        "--strict", action="store_true", help="código 1 se houver ID ausente ou expirando"
    )
    args = parser.parse_args(argv)
    os.chdir(ROOT)  # .env da raiz

    catalog = load_catalog(args.catalog)
    rows = check(used_models(), catalog, date.today())
    print(f"catálogo do OpenRouter: {len(catalog)} modelos · {date.today().isoformat()}\n")
    for row in rows:
        flag = "✗" if row["problem"] else ("↑" if row["newer"] else "✓")
        print(f"{flag} {row['id']} — {row['status']}")
        print(f"    usado em: {'; '.join(row['where'])}")
        if row["newer"]:
            print(f"    mais novos na família: {', '.join(row['newer'])}")
    problems = [r for r in rows if r["problem"]]
    newer = [r for r in rows if r["newer"]]
    print(
        f"\n{len(problems)} problema(s) · {len(newer)} com versão mais nova"
        " (rode o bench correspondente antes de trocar um padrão)"
    )
    return 1 if args.strict and problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
