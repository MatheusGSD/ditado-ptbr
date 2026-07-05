"""Testes dos snippets (wisprflow.snippets) — lógica pura + store, sem GUI."""

from wisprflow import snippets
from wisprflow.snippets import (
    MAX_SNIPPETS,
    MAX_TEXT_LEN,
    MAX_TRIGGER_LEN,
    match,
    normalize_snippets,
)

# ------------------------------------------------------------ normalize_snippets


def test_normalize_trim_e_descartes():
    entries = [
        {"trigger": "  minha assinatura  ", "text": "  Abraços,\nMatheus  "},
        {"trigger": "", "text": "sem gatilho"},
        {"trigger": "sem texto", "text": ""},
        {"trigger": "!!!", "text": "gatilho só de pontuação nunca casaria"},
        "não é dict",
    ]
    out = normalize_snippets(entries)
    assert out == [{"trigger": "minha assinatura", "text": "Abraços,\nMatheus"}]


def test_normalize_tetos():
    ok_longo = {"trigger": "modelo", "text": "x" * 1000}  # texto longo PASSA (é modelo)
    grande_demais = {"trigger": "g", "text": "x" * (MAX_TEXT_LEN + 1)}
    gatilho_gigante = {"trigger": "g" * (MAX_TRIGGER_LEN + 1), "text": "t"}
    out = normalize_snippets([ok_longo, grande_demais, gatilho_gigante])
    assert out == [{"trigger": "modelo", "text": "x" * 1000}]
    # teto de quantidade
    muitos = [{"trigger": f"gatilho {i}", "text": "t"} for i in range(MAX_SNIPPETS + 50)]
    assert len(normalize_snippets(muitos)) == MAX_SNIPPETS


def test_normalize_dedupe_por_gatilho_normalizado():
    out = normalize_snippets(
        [
            {"trigger": "Minha assinatura.", "text": "primeira"},
            {"trigger": "minha assinatura", "text": "segunda"},
        ]
    )
    assert out == [{"trigger": "Minha assinatura.", "text": "primeira"}]  # 1ª vence


def test_normalize_idempotente_e_nao_lista():
    entries = [{"trigger": "a", "text": "b"}]
    once = normalize_snippets(entries)
    assert normalize_snippets(once) == once
    assert normalize_snippets("lixo") == []
    assert normalize_snippets(None) == []


# ------------------------------------------------------------------------ match


_ENTRIES = [
    {"trigger": "minha assinatura", "text": "Abraços,\nHelena Prado"},
    {"trigger": "meu linkedin", "text": "https://linkedin.com/in/exemplo"},
]


def test_match_exato_e_tolerante():
    assert match("minha assinatura", _ENTRIES) == "Abraços,\nHelena Prado"
    assert match("  Minha Assinatura. ", _ENTRIES) == "Abraços,\nHelena Prado"
    assert match("MEU LINKEDIN!", _ENTRIES) == "https://linkedin.com/in/exemplo"


def test_match_so_ditado_inteiro():
    assert match("ok minha assinatura", _ENTRIES) is None  # meio de frase não expande
    assert match("minha assinatura é essa", _ENTRIES) is None


def test_match_verbatim_com_quebras():
    got = match("minha assinatura", _ENTRIES)
    assert "\n" in got  # quebras do modelo preservadas


def test_match_vazios():
    assert match("", _ENTRIES) is None
    assert match("minha assinatura", []) is None
    assert match("...", _ENTRIES) is None  # normaliza p/ vazio → nunca casa


# ------------------------------------------------------------------------ store


def test_load_arquivo_ausente_ou_corrompido(tmp_path, monkeypatch):
    monkeypatch.setattr(snippets, "SNIPPETS_FILE", tmp_path / "snippets.json")
    assert snippets.load() == []
    (tmp_path / "snippets.json").write_text("{lixo", encoding="utf-8")
    assert snippets.load() == []


def test_save_load_round_trip_saneado(tmp_path, monkeypatch):
    monkeypatch.setattr(snippets, "SNIPPETS_FILE", tmp_path / "snippets.json")
    saved = snippets.save(
        [
            {"trigger": " meu email ", "text": " helena@exemplo.com "},
            {"trigger": "", "text": "descartado"},
        ]
    )
    assert saved == [{"trigger": "meu email", "text": "helena@exemplo.com"}]
    assert snippets.load() == saved
