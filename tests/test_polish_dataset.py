"""Testes do exportador de dataset de polish (wisprflow.training.polish_dataset).

Lógica pura: monta pares cru→limpo a partir do metadata.jsonl. Não importa
DataCollector (numpy/soundfile) — só as funções puras polish_pair/build_dataset.
"""

from wisprflow.training.polish_dataset import build_dataset, polish_pair

# --- polish_pair: origem do "limpo" e exclusões ---


def test_pair_prefere_ground_truth():
    e = {
        "source": "free",
        "transcription": "ãã reuniao né",
        "ground_truth": "Reunião.",
        "polished": "outro",
    }
    assert polish_pair(e) == ("ãã reuniao né", "Reunião.")


def test_pair_sem_gt_usa_polished_so_com_teacher():
    e = {"source": "free", "transcription": "ãã oi né", "polished": "Oi."}
    assert polish_pair(e) is None  # sem ground_truth e sem teacher → fora
    assert polish_pair(e, include_teacher=True) == ("ãã oi né", "Oi.")


def test_pair_read_aloud_excluido():
    e = {"source": "read_aloud", "transcription": "ola", "ground_truth": "olá"}
    assert polish_pair(e) is None


def test_pair_sem_edicao_excluido():
    e = {"source": "free", "transcription": "igual", "ground_truth": "igual"}
    assert polish_pair(e) is None


def test_pair_sem_transcricao_excluido():
    assert polish_pair({"source": "free", "ground_truth": "x"}) is None
    assert polish_pair({}) is None


# --- build_dataset: formatos ---


def test_build_chat_tem_system_user_assistant():
    entries = [{"source": "free", "transcription": "ãã oi", "ground_truth": "Oi."}]
    recs = build_dataset(entries)
    assert len(recs) == 1
    msgs = recs[0]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant"]
    assert msgs[1]["content"] == "ãã oi"
    assert msgs[2]["content"] == "Oi."


def test_build_alpaca():
    entries = [{"source": "free", "transcription": "ãã oi", "ground_truth": "Oi."}]
    recs = build_dataset(entries, fmt="alpaca")
    assert recs[0]["input"] == "ãã oi"
    assert recs[0]["output"] == "Oi."
    assert recs[0]["instruction"]  # usa o system prompt do polish por padrão


def test_build_sem_system():
    entries = [{"source": "free", "transcription": "ãã oi", "ground_truth": "Oi."}]
    recs = build_dataset(entries, system_prompt="")
    assert [m["role"] for m in recs[0]["messages"]] == ["user", "assistant"]


def test_build_ignora_entradas_invalidas():
    entries = [
        {"source": "free", "transcription": "ãã oi", "ground_truth": "Oi."},  # entra
        {"source": "read_aloud", "transcription": "x", "ground_truth": "y"},  # fora
        {"source": "free", "transcription": "so cru"},  # sem limpo → fora
    ]
    assert len(build_dataset(entries)) == 1
    assert len(build_dataset(entries, include_teacher=True)) == 1  # nenhum polished aqui
