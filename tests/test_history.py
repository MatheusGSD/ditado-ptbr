"""Entrada do histórico (wisprflow.history) — as regras de um ditado salvo, sem I/O.

A interface do módulo é a superfície de teste: versões e qual é exibida, base da
correção, predicados (leitura guiada, editável, recolável, rótulo de treino, par de
sugestão), transições da entrega e os campos de uma entrada nova.
"""

import time

import pytest

from wisprflow import history

# ------------------------------------------------------------------------ versões


def _labels(v):
    return [(x.label, x.text, x.final) for x in v.versions]


@pytest.mark.parametrize(
    "fields, shown_label, shown_text",
    [
        ({}, "Original", "cru"),
        ({"polished": "Polido."}, "Polido", "Polido."),
        ({"polished": "Polido.", "final_text": "Final."}, "Final", "Final."),
        ({"final_text": "Final.", "ground_truth": "Correção."}, "Correção", "Correção."),
    ],
)
def test_exibe_correcao_depois_final_depois_polido_depois_original(fields, shown_label, shown_text):
    v = history.view({"transcription": "cru", **fields})
    assert (v.label, v.text) == (shown_label, shown_text)
    assert v.versions[v.shown].text == shown_text  # a exibida é sempre a mais adiante


def test_versoes_na_ordem_do_pipeline_com_a_final_marcada():
    v = history.view(
        {
            "transcription": "é o deploy é sexta né",
            "polished": "O deploy é sexta.",
            "final_text": "O deploy é sexta, git rebase.",
            "ground_truth": "o deploy é sexta",
        }
    )
    assert _labels(v) == [
        ("Original", "é o deploy é sexta né", False),
        ("Polido", "O deploy é sexta.", False),
        ("Final", "O deploy é sexta, git rebase.", True),
        ("Correção", "o deploy é sexta", False),
    ]
    assert v.shown == 3


def test_vizinhas_iguais_se_juntam_e_carregam_a_marca_da_final():
    v = history.view({"transcription": "cru", "polished": "O deploy.", "final_text": "O deploy."})
    assert _labels(v) == [("Original", "cru", False), ("Polido · Final", "O deploy.", True)]
    assert (v.shown, v.label) == (1, "Final")  # o rótulo exibido é o do campo, não o junto

    igual = history.view({"transcription": "igual", "final_text": "igual"})
    assert _labels(igual) == [("Original · Final", "igual", True)]
    assert igual.shown == 0


def test_quebra_de_linha_e_conteudo_e_campo_vazio_nao_e_versao():
    v = history.view({"transcription": "Parágrafo.", "final_text": "\n\n", "polished": ""})
    assert (v.label, v.text) == ("Final", "\n\n")  # nada de strip genérico
    assert _labels(v) == [("Original", "Parágrafo.", False), ("Final", "\n\n", True)]


def test_entrada_sem_texto_nenhum():
    v = history.view({"id": "1"})
    assert (v.text, v.label, v.versions, v.shown) == ("", "Original", (), -1)
    assert v.edit_base == ""


def test_texto_final_so_registrado_nas_entradas_novas():
    assert history.view({"transcription": "x", "final_text": "x"}).final_recorded is True
    assert history.view({"transcription": "x", "polished": "X."}).final_recorded is False


# ------------------------------------------------------------ base da correção


def test_correcao_parte_da_transcricao_crua_nunca_do_polido():
    entry = {"transcription": "cru", "polished": "Polido.", "final_text": "Final."}
    assert history.view(entry).edit_base == "cru"


def test_correcao_parte_da_correcao_anterior():
    entry = {"transcription": "cru", "final_text": "Final.", "ground_truth": "corrigido"}
    v = history.view(entry)
    assert v.edit_base == "corrigido"
    assert v.corrected is True


def test_leitura_guiada_nao_tem_correcao_nem_aceita_uma():
    lida = {"source": "read_aloud", "transcription": "ola", "ground_truth": "Olá."}
    assert history.is_guided_reading(lida) and not history.is_editable(lida)
    assert history.view(lida).corrected is False  # o ground_truth dela é a referência
    livre = {"transcription": "x"}  # entrada antiga, sem ``source``: ditado livre
    assert not history.is_guided_reading(livre) and history.is_editable(livre)


# --------------------------------------------------------------------- entrega


@pytest.mark.parametrize(
    "delivery, state, retryable",
    [
        (None, None, False),  # entrada antiga
        ("?", None, False),  # malformado não quebra
        ({"state": "pending"}, "pending", False),
        ({"state": "sent"}, "sent", False),
        ({"state": "failed"}, "failed", True),
        ({"state": "unknown"}, "unknown", True),
    ],
)
def test_estado_da_entrega_e_recolavel(delivery, state, retryable):
    entry = {"transcription": "x"}
    if delivery is not None:
        entry["delivery"] = delivery
    v = history.view(entry)
    assert (v.delivery, v.retryable) == (state, retryable)
    assert history.is_retryable(entry) is retryable


def test_recolar_usa_o_texto_final_e_nas_antigas_o_exibido():
    nova = {"transcription": "cru", "final_text": "Final.", "ground_truth": "Correção."}
    assert history.repaste_text(nova) == "Final."  # o que foi entregue, não a correção
    assert history.repaste_text({"transcription": "cru", "polished": "Polido."}) == "Polido."


def test_entrega_pendente_ao_salvar():
    antes = time.time()
    d = history.delivery_pending()
    assert (d["state"], d["attempts"]) == (history.DELIVERY_PENDING, 1)
    assert antes - 1 <= d["at"] <= time.time() + 1
    assert "error" not in d


def test_entrega_depois_da_colagem():
    assert history.delivery_pasted(sent=True)["state"] == history.DELIVERY_SENT
    falhou = history.delivery_pasted(sent=False, error="x" * 500)
    assert (falhou["state"], falhou["attempts"]) == (history.DELIVERY_FAILED, 1)
    assert falhou["error"] == "x" * 300  # o erro é cortado
    assert list(falhou) == ["state", "attempts", "at", "error"]


def test_tentar_colar_novamente_soma_uma_tentativa():
    entry = {"delivery": {"state": "failed", "attempts": 2, "at": 1.0, "error": "x"}}
    ok = history.delivery_retried(entry, sent=True)
    assert (ok["state"], ok["attempts"]) == ("sent", 3)
    assert "error" not in ok
    de_novo = history.delivery_retried(entry, sent=False, error="sem foco")
    assert (de_novo["state"], de_novo["error"]) == ("failed", "sem foco")
    # Sem erro informado, não colar continua sendo falha.
    assert history.delivery_retried(entry, sent=False)["state"] == "failed"
    assert history.delivery_retried({"delivery": {"attempts": "?"}}, sent=True)["attempts"] == 1


def test_pendente_interrompida_vira_incerta_e_o_resto_nao_muda():
    pendente = {"delivery": {"state": "pending", "attempts": 1, "at": 5.0}}
    assert history.delivery_interrupted(pendente) == {
        "state": "unknown",
        "attempts": 1,
        "at": 5.0,
    }
    for delivery in ({"state": "sent"}, {"state": "failed"}, "?", None):
        assert history.delivery_interrupted({"delivery": delivery}) is None


# ----------------------------------------------------------------------- treino


def test_rotulo_de_treino_e_so_o_verificado_por_humano():
    assert history.training_label({"ground_truth": "  certo  "}) == "certo"
    assert history.training_label({"ground_truth": "   "}) is None
    entregue = {"transcription": "x", "polished": "X.", "final_text": "X."}
    assert history.training_label(entregue) is None
    lida = {"source": "read_aloud", "ground_truth": "Frase lida."}
    assert history.training_label(lida) == "Frase lida."


def test_par_de_correcao_do_ditado_livre():
    entry = {"transcription": " fiz git rab ", "ground_truth": "fiz git rebase "}
    assert history.correction_pair(entry) == ("fiz git rab", "fiz git rebase")


@pytest.mark.parametrize(
    "entry",
    [
        # leitura guiada: a referência não é uma correção escrita pelo usuário
        {"source": "read_aloud", "transcription": "git rab", "ground_truth": "git rebase"},
        {"transcription": "igual", "ground_truth": " igual "},  # sem edição real
        {"transcription": "cru"},  # sem correção
        {"transcription": "   ", "ground_truth": "x"},  # sem transcrição crua
        {"transcription": "cru", "polished": "Polido."},  # polido não é correção
    ],
)
def test_par_de_correcao_fica_de_fora(entry):
    assert history.correction_pair(entry) is None


# ----------------------------------------------------------------- entrada nova


def test_ditado_livre_na_ordem_do_metadata():
    d = history.Dictation(
        "cru",
        final_text="Final.",
        polished="Polido.",
        paste_payload=" Final.",
        model_info={"asr": "m"},
    )
    lat = {"transcribe": 1.0}
    fields = d.entry(delivery=history.delivery_pending(), latency=lat)
    assert list(fields) == [
        "transcription",
        "source",
        "timestamp",
        "polished",
        "latency",
        "final_text",
        "paste_payload",
        "delivery",
        "model_info",
    ]
    assert (fields["transcription"], fields["source"]) == ("cru", "free")
    lat["paste"] = 0.1  # a latência segue mudando no ditado; a entrada guardou uma cópia
    assert fields["latency"] == {"transcribe": 1.0}


def test_ditado_livre_sem_polido_e_com_colagem_igual_ao_final():
    fields = history.Dictation("cru", final_text="cru", paste_payload="cru").entry(
        delivery={"state": "sent"}, latency={}
    )
    assert list(fields) == [
        "transcription",
        "source",
        "timestamp",
        "latency",
        "final_text",
        "delivery",
    ]
    assert "ground_truth" not in fields  # o texto entregue não vira rótulo de treino


def test_leitura_guiada_na_ordem_do_metadata():
    fields = history.guided_reading_entry("transcrito", reference="Alvo.", wer=0.25)
    assert list(fields) == ["transcription", "source", "timestamp", "ground_truth", "wer"]
    assert (fields["source"], fields["ground_truth"], fields["wer"]) == (
        "read_aloud",
        "Alvo.",
        0.25,
    )
    assert history.is_guided_reading(fields)
