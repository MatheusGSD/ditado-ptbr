"""Testes dos comandos de voz (wisprflow.commands) — lógica pura, PT-BR."""

from wisprflow.commands import (
    apply_inline,
    lost_command,
    match_full_command,
    normalize_utterance,
)

# ---------------------------------------------------------- normalize_utterance


def test_normalize_tira_pontuacao_das_bordas_e_caixa():
    assert normalize_utterance("  Minha Assinatura. ") == "minha assinatura"
    assert normalize_utterance("APAGA ISSO!") == "apaga isso"
    assert normalize_utterance("…desfazer…") == "desfazer"
    assert normalize_utterance('"Nova linha?"') == "nova linha"


def test_normalize_preserva_acentos_e_colapsa_espacos():
    assert normalize_utterance("Novo   Parágrafo") == "novo parágrafo"
    assert normalize_utterance("ação  já") == "ação já"


def test_normalize_vazio_e_none():
    assert normalize_utterance("") == ""
    assert normalize_utterance(None) == ""
    assert normalize_utterance("!!!") == ""  # só pontuação


# ---------------------------------------------------------- match_full_command


def test_match_full_as_formas_de_undo():
    assert match_full_command("Apaga isso.") == "undo"
    assert match_full_command("  APAGAR ISSO! ") == "undo"
    assert match_full_command("Desfazer") == "undo"
    # Whisper trunca fala curta ("apaga isso" rápido → "Apaga.") — variantes curtas casam
    assert match_full_command("Apaga.") == "undo"
    assert match_full_command("apagar") == "undo"
    # ...e conjuga ("Apague isso." foi o que apareceu no metadata.jsonl do uso real)
    assert match_full_command("Apague isso.") == "undo"
    assert match_full_command("Apague.") == "undo"
    assert match_full_command("Desfaça!") == "undo"


def test_match_full_nao_casa_frases_maiores_nem_variacoes():
    assert match_full_command("por favor apaga isso") is None
    assert match_full_command("apaga issos") is None
    assert match_full_command("") is None
    assert match_full_command("bom dia") is None


def test_match_full_text_paragrafo_sozinho():
    from wisprflow.commands import match_full_text

    assert match_full_text("Parágrafo.") == "\n\n"
    assert match_full_text("paragrafo") == "\n\n"  # sem acento
    assert match_full_text("Novo parágrafo.") == "\n\n"
    assert match_full_text("nova linha") == "\n"
    # "parágrafo" no MEIO da frase é palavra comum — não é comando de texto
    assert match_full_text("neste parágrafo eu explico") is None
    assert match_full_text("") is None


# ----------------------------------------------------------------- apply_inline


def test_inline_novo_paragrafo_no_meio():
    assert apply_inline("hoje. Novo parágrafo. Amanhã") == "hoje.\n\nAmanhã"


def test_inline_nova_linha_no_meio():
    assert apply_inline("linha um nova linha linha dois") == "linha um\nlinha dois"


def test_inline_ditado_so_comando_vira_quebra():
    assert apply_inline("Novo parágrafo.") == "\n\n"  # Enter por voz (intencional)
    assert apply_inline("nova linha") == "\n"


def test_inline_sem_acento_e_caixa():
    assert apply_inline("a novo paragrafo b") == "a\n\nb"
    assert apply_inline("a NOVA LINHA b") == "a\nb"


def test_inline_lookarounds_nao_casam_palavras_maiores():
    assert apply_inline("renova linha de crédito") == "renova linha de crédito"
    assert apply_inline("uma nova linhagem") == "uma nova linhagem"


def test_inline_dois_comandos_na_mesma_frase():
    assert apply_inline("a novo parágrafo b nova linha c") == "a\n\nb\nc"


def test_inline_pontuacao_apos_o_comando_e_comida_a_anterior_nao():
    assert apply_inline("fim. novo parágrafo, começo") == "fim.\n\ncomeço"


def test_inline_virgula_antes_do_comando_cai():
    # visto no ensaio: a pausa antes de "nova linha" vira vírgula no Whisper
    assert apply_inline("Primeira linha, nova linha, segunda linha.") == (
        "Primeira linha\nsegunda linha."
    )
    assert apply_inline("resumo , novo parágrafo amanhã") == "resumo\n\namanhã"
    # o resto da pontuação anterior é da frase precedente e fica
    assert apply_inline("Lista: nova linha arroz") == "Lista:\narroz"
    assert apply_inline("1,5 nova linha 2,5") == "1,5\n2,5"  # vírgula decimal não encosta


def test_inline_texto_sem_comando_fica_identico():
    text = "um ditado comum, sem comandos."
    assert apply_inline(text) == text


# ---------------------------------------------------------- lost_command


def test_apaga_isso_junto_com_texto_nao_pode_sumir():
    # visto no bench: o 3.1 Flash-Lite executou o comando dito no fim da fala
    assert lost_command("Teste 1, 2, 3. Apague isso.", "Teste 1, 2, 3.")
    assert lost_command("Se aparecer o aviso, apague isso e reinicie.", "Reinicie.")
    assert not lost_command("teste um dois apaga isso", "Teste um, dois. Apague isso.")


def test_quebra_de_linha_vale_pelo_efeito():
    raw = "segue o resumo novo parágrafo a reunião é sexta"
    assert not lost_command(raw, "Segue o resumo novo parágrafo a reunião é sexta.")
    assert not lost_command(raw, "Segue o resumo.\n\nA reunião é sexta.")  # já virou a quebra
    assert lost_command(raw, "Segue o resumo. A reunião é sexta.")  # frase e quebra sumiram
    assert lost_command("a nova linha b", "A. B.")


def test_verbos_soltos_e_texto_sem_comando_nao_disparam():
    # "desfazer"/"apaga" soltos são conteúdo comum e o polish pode conjugá-los
    assert not lost_command("preciso desfazer isso aí", "Preciso desfazê-lo.")
    assert not lost_command("ele apaga as luzes", "Ele apaga as luzes.")
    assert not lost_command("um ditado comum", "Um ditado comum.")
    assert not lost_command("", "")
    assert not lost_command(None, None)
