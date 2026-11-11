"""Vigilância de modelos (``bench/check_models.py``) — catálogo de mentira, sem rede."""

import importlib.util
import json
from datetime import date
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "bench" / "check_models.py"
_spec = importlib.util.spec_from_file_location("check_models", _SCRIPT)
cm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cm)

CATALOG = [
    {"id": "google/gemini-3.1-flash-lite"},
    {"id": "google/gemini-3.1-flash-lite-preview"},
    {"id": "google/gemini-3.5-flash-lite"},
    {"id": "google/gemini-3.5-flash-lite:batch"},
    {"id": "google/gemini-3.8-flash"},
    {"id": "google/gemini-3-flash-preview"},
    {"id": "google/gemini-2.5-flash", "expiration_date": "2026-10-20"},
    {"id": "vendor/modelo-1", "expiration_date": "2027-03-15"},
    {"id": "anthropic/claude-opus-4.7"},
    {"id": "anthropic/claude-opus-5.5"},
    {"id": "~anthropic/claude-opus-latest"},
]
IDS = [m["id"] for m in CATALOG]


def test_familia_ignora_estagio_data_e_variantes():
    assert cm.family("google/gemini-3.1-flash-lite") == ("google", "gemini", (3, 1), "-flash-lite")
    assert cm.family("google/gemini-3-flash-preview") == ("google", "gemini", (3,), "-flash")
    assert cm.family("google/gemini-2.0-flash-001") == ("google", "gemini", (2, 0), "-flash")
    assert cm.family("anthropic/claude-opus-4.7") == ("anthropic", "claude-opus", (4, 7), "")
    assert cm.family("google/gemini-3.5-flash-lite:batch") is None
    assert cm.family("~anthropic/claude-opus-latest") is None


def test_versoes_mais_novas_da_mesma_familia():
    assert cm.newer_in_family("google/gemini-3.1-flash-lite", IDS) == [
        "google/gemini-3.5-flash-lite"  # nem :batch, nem preview antigo, nem o tier "flash"
    ]
    assert cm.newer_in_family("google/gemini-3-flash-preview", IDS) == ["google/gemini-3.8-flash"]
    assert cm.newer_in_family("anthropic/claude-opus-4.7", IDS) == ["anthropic/claude-opus-5.5"]
    assert cm.newer_in_family("google/gemini-3.5-flash-lite", IDS) == []


def test_check_aponta_ausente_expirando_e_mais_novo():
    used = {
        "google/gemini-2.0-flash-001": ["OPENROUTER_MODEL (env/.env)"],
        "google/gemini-2.5-flash": ["bench"],
        "vendor/modelo-1": ["bench"],
        "google/gemini-3.1-flash-lite": ["padrão do polimento"],
        "anthropic/claude-opus-5.5": ["bench: gold"],
    }
    rows = {r["id"]: r for r in cm.check(used, CATALOG, date(2026, 9, 24))}

    assert rows["google/gemini-2.0-flash-001"]["problem"]
    assert rows["google/gemini-2.0-flash-001"]["status"] == "AUSENTE do catálogo"
    assert rows["google/gemini-2.5-flash"]["problem"]  # 26 dias: dentro da janela de 30
    assert "(26 dias)" in rows["google/gemini-2.5-flash"]["status"]
    assert not rows["vendor/modelo-1"]["problem"]  # expira, mas longe
    assert not rows["google/gemini-3.1-flash-lite"]["problem"]
    assert rows["google/gemini-3.1-flash-lite"]["newer"] == ["google/gemini-3.5-flash-lite"]
    assert rows["anthropic/claude-opus-5.5"]["status"] == "ok"
    assert rows["anthropic/claude-opus-5.5"]["newer"] == []


def test_strict_so_falha_com_problema(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # main() vai para a raiz do repo; o monkeypatch restaura
    catalog = tmp_path / "catalogo.json"
    catalog.write_text(json.dumps({"data": CATALOG}), encoding="utf-8")
    args = ["--catalog", str(catalog)]

    monkeypatch.setattr(cm, "used_models", lambda: {"google/gemini-3.1-flash-lite": ["a"]})
    assert cm.main([*args, "--strict"]) == 0  # versão mais nova só avisa
    monkeypatch.setattr(cm, "used_models", lambda: {"google/gemini-2.0-flash-001": ["a"]})
    assert cm.main([*args, "--strict"]) == 1
    assert cm.main(args) == 0  # sem --strict, só relata


def test_modelo_da_api_da_anthropic_e_conferido_pelo_id_do_catalogo():
    assert cm.openrouter_id("claude-haiku-5-5") == "anthropic/claude-haiku-5.5"
    assert cm.openrouter_id("claude-opus-5") == "anthropic/claude-opus-5"
    assert cm.openrouter_id(" Claude-Sonnet-4-6 ") == "anthropic/claude-sonnet-4.6"
    assert cm.openrouter_id("meu-modelo") is None and cm.openrouter_id("") is None
    assert cm.family(cm.openrouter_id("claude-haiku-5-5")) == (
        "anthropic",
        "claude-haiku",
        (5, 5),
        "",
    )
