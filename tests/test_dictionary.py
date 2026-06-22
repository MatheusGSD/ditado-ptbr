"""Testes do dicionário pessoal — só lógica pura (sem modelo/áudio/GUI).

Seguem a convenção do repo: substituição determinística, vocabulário e saneamento
são funções puras; o store (``dictionary.json``) é redirecionado para um tmp_path
via monkeypatch nos atributos do módulo.
"""

from wisprflow import dictionary

# --- apply_replacements -----------------------------------------------------


def test_replace_whole_word():
    entries = [{"from": "rato", "to": "gato"}]
    assert dictionary.apply_replacements("o rato fugiu", entries) == "o gato fugiu"
    # não casa no meio de outra palavra
    assert dictionary.apply_replacements("um separato qualquer", entries) == "um separato qualquer"


def test_replace_case_insensitive_to_verbatim():
    entries = [{"from": "git rab", "to": "git rebase"}]
    # casa em qualquer caixa; o destino é colado verbatim (não herda a caixa do match)
    assert dictionary.apply_replacements("fiz GIT RAB ontem", entries) == "fiz git rebase ontem"
    assert dictionary.apply_replacements("fiz Git Rab ontem", entries) == "fiz git rebase ontem"


def test_replace_longest_match_first():
    entries = [{"from": "nova", "to": "NOVA"}, {"from": "nova york", "to": "Nova York"}]
    # o mapeamento mais longo vence na mesma posição (senão sairia "NOVA york")
    assert dictionary.apply_replacements("vou pra nova york", entries) == "vou pra Nova York"


def test_replace_multi_palavra():
    entries = [{"from": "control c", "to": "Ctrl+C"}]
    assert dictionary.apply_replacements("aperta control c aí", entries) == "aperta Ctrl+C aí"


def test_replace_sem_match_inalterado():
    entries = [{"from": "foo", "to": "bar"}]
    assert dictionary.apply_replacements("nada a ver aqui", entries) == "nada a ver aqui"


def test_replace_dict_vazio_inalterado():
    assert dictionary.apply_replacements("texto qualquer", []) == "texto qualquer"


def test_replace_termo_puro_ignorado():
    # entrada de vocabulário (from vazio) não substitui nada no texto
    entries = [{"from": "", "to": "Helena Prado"}]
    texto = "aqui é helena prado"
    assert dictionary.apply_replacements(texto, entries) == texto


def test_replace_to_verbatim_sem_backref():
    # um '\1' no destino é literal, não backreference de regex (substituição por função)
    entries = [{"from": "x", "to": r"a\1b"}]
    assert dictionary.apply_replacements("o x final", entries) == r"o a\1b final"


def test_replace_borda_de_pontuacao():
    # termos com borda nao-word (jargao tecnico) casam — \b nao funcionaria aqui
    entries = [
        {"from": "c#", "to": "C#"},
        {"from": ".net", "to": ".NET"},
        {"from": "c++", "to": "C++"},
    ]
    assert dictionary.apply_replacements("uso c# no .net e c++", entries) == "uso C# no .NET e C++"
    # mas segue whole-word: nao casa no meio de outra palavra
    assert dictionary.apply_replacements("abcde", [{"from": "abc", "to": "X"}]) == "abcde"


# --- vocabulary_terms -------------------------------------------------------


def test_vocabulary_terms_ambos_tipos_dedup():
    entries = [
        {"from": "git rab", "to": "git rebase"},  # mapeamento: o `to` entra
        {"from": "", "to": "Helena Prado"},  # vocabulário puro
        {"from": "git reabse", "to": "git rebase"},  # `to` repetido → dedup, preserva ordem
    ]
    assert dictionary.vocabulary_terms(entries) == ["git rebase", "Helena Prado"]


def test_vocabulary_terms_vazio():
    assert dictionary.vocabulary_terms([]) == []


# --- normalize_entries ------------------------------------------------------


def test_normalize_trim_descarta_vazio_dedup():
    entries = [
        {"from": "  git rab  ", "to": "  git rebase  "},  # trim
        {"from": "x", "to": ""},  # to vazio → descartado
        {"from": "GIT RAB", "to": "git rebase"},  # dup (case-insensitive no from) → removido
        {"to": "Só Vocabulário"},  # sem from → termo puro
        "lixo",  # não-dict → ignorado
    ]
    assert dictionary.normalize_entries(entries) == [
        {"from": "git rab", "to": "git rebase"},
        {"from": "", "to": "Só Vocabulário"},
    ]


def test_normalize_teto_de_itens():
    entries = [{"from": "", "to": f"t{i}"} for i in range(dictionary.MAX_ENTRIES + 50)]
    assert len(dictionary.normalize_entries(entries)) == dictionary.MAX_ENTRIES


def test_normalize_teto_de_comprimento():
    entries = [{"from": "", "to": "x" * (dictionary.MAX_TERM_LEN + 1)}]
    assert dictionary.normalize_entries(entries) == []


def test_normalize_nao_lista():
    assert dictionary.normalize_entries(None) == []
    assert dictionary.normalize_entries({"from": "a", "to": "b"}) == []


# --- store (load/save round-trip) -------------------------------------------


def test_load_save_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(dictionary, "DICTIONARY_FILE", tmp_path / "dictionary.json")
    assert dictionary.load() == []  # sem arquivo
    saved = dictionary.save(
        [
            {"from": "  git rab ", "to": "git rebase"},  # salva já saneado (trim)
            {"from": "", "to": "Helena Prado"},
        ]
    )
    assert saved == [
        {"from": "git rab", "to": "git rebase"},
        {"from": "", "to": "Helena Prado"},
    ]
    assert dictionary.load() == saved  # persistiu e relê igual


def test_load_tolera_json_corrompido(tmp_path, monkeypatch):
    f = tmp_path / "dictionary.json"
    monkeypatch.setattr(dictionary, "DICTIONARY_FILE", f)
    f.write_text("{não é lista", encoding="utf-8")
    assert dictionary.load() == []


# --- suggest_from_corrections (fase 2: auto-sugestão do Histórico) -----------


def test_suggest_basico_direcao_e_count():
    # cru (transcription) → corrigido (ground_truth): só a palavra trocada vira sugestão
    pairs = [("fiz git rab", "fiz git rebase"), ("git rab agora", "git rebase agora")]
    assert dictionary.suggest_from_corrections(pairs) == [
        {"from": "rab", "to": "rebase", "count": 2}
    ]


def test_suggest_respeita_min_count():
    # uma correção que aparece só uma vez não é sugerida (default min_count=2)
    assert dictionary.suggest_from_corrections([("git rab", "git rebase")]) == []
    # mas com min_count=1, sim
    out = dictionary.suggest_from_corrections([("git rab", "git rebase")], min_count=1)
    assert out == [{"from": "rab", "to": "rebase", "count": 1}]


def test_suggest_preserva_caixa():
    # correção de só-caixa (nome próprio) é capturada (não vira "equal")
    pairs = [("falei com matheus", "falei com Matheus"), ("oi matheus", "oi Matheus")]
    assert dictionary.suggest_from_corrections(pairs) == [
        {"from": "matheus", "to": "Matheus", "count": 2}
    ]


def test_suggest_multi_palavra_ate_o_teto():
    pairs = [("vi o joao silva", "vi o João Silva"), ("joao silva ligou", "João Silva ligou")]
    assert dictionary.suggest_from_corrections(pairs) == [
        {"from": "joao silva", "to": "João Silva", "count": 2}
    ]


def test_suggest_ignora_reescrita_longa():
    # trecho substituído maior que MAX_SUGGESTION_WORDS = reescrita (domínio do polish)
    longo = ("um dois tres quatro cinco", "seis sete oito nove dez")
    assert dictionary.suggest_from_corrections([longo, longo]) == []


def test_suggest_exclui_existing_e_dismissed():
    pairs = [("git rab", "git rebase"), ("git rab", "git rebase")]
    # já é mapeamento no dicionário → não re-sugere (compara from por casefold)
    assert dictionary.suggest_from_corrections(pairs, existing=[{"from": "RAB", "to": "x"}]) == []
    # dispensada pelo usuário → não re-sugere
    assert dictionary.suggest_from_corrections(pairs, dismissed=[("rab", "rebase")]) == []


def test_suggest_ordena_por_count_desc():
    pairs = [
        ("git rab", "git rebase"),
        ("git rab", "git rebase"),
        ("git rab", "git rebase"),
        ("carrefor ali", "Carrefour ali"),
        ("no carrefor", "no Carrefour"),
    ]
    out = dictionary.suggest_from_corrections(pairs)
    assert [(s["from"], s["count"]) for s in out] == [("rab", 3), ("carrefor", 2)]


def test_suggest_sem_correcao():
    assert dictionary.suggest_from_corrections([]) == []
    assert dictionary.suggest_from_corrections([("igual", "igual")]) == []  # nada mudou
