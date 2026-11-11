"""Checagens de fidelidade do bench de polimento (``bench/eval_polish_corpus.py``) — sem rede."""

import importlib.util
import sys
from pathlib import Path

_BENCH = Path(__file__).resolve().parents[1] / "bench"
sys.path.insert(0, str(_BENCH))  # o script importa lineup.py do próprio bench/
_spec = importlib.util.spec_from_file_location(
    "eval_polish_corpus", _BENCH / "eval_polish_corpus.py"
)
epc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(epc)


def test_polimento_fiel_nao_marca_nada():
    raw = "então tipo não dá pra subir o deploy dia 10 às 14h30 né"
    out = "Não dá pra subir o deploy dia 10 às 14h30."
    assert epc.fidelity_flags(raw, out) == []


def test_marca_negacao_perdida_numero_sumido_e_tamanho():
    raw = "não quero que o relatório de 2025 saia antes de sexta de jeito nenhum ok"
    assert epc.fidelity_flags(raw, "Quero que o relatório saia antes de sexta.") == [
        "negação a menos",
        "número sumiu: ['2025']",
        "tamanho x0.58",  # 42 de 72 caracteres
    ]


def test_casos_que_o_app_intercepta_ficam_fora():
    gatilhos = [{"trigger": "minha assinatura", "text": "Att., Fulano"}]
    assert epc.intercept_reason("Apague isso.", gatilhos) == "comando"
    assert epc.intercept_reason("Parágrafo.", gatilhos) == "comando de texto"
    assert epc.intercept_reason("Minha assinatura.", gatilhos) == "snippet"
    assert epc.intercept_reason("Teste 1, 2, 3. Apague isso.", gatilhos) is None


def _run(text, raw, latency=1.0):
    return epc.record({"text": text, "latency": latency, "cost": 0.001}, raw)


def test_colado_passa_pelo_pipeline_de_ditado():
    raw = "resumo novo parágrafo amanhã tem mais"
    run = _run("Resumo novo parágrafo amanhã tem mais.", raw)
    assert run["output"] == "Resumo novo parágrafo amanhã tem mais."  # o juiz vê o modelo
    assert run["pasted"] == "Resumo\n\namanhã tem mais."  # o app cola a quebra
    assert run["guarded"] is False  # comando inline virar quebra não é guarda


def test_guarda_descarta_e_o_app_cola_o_cru():
    raw = "o relatório fica na pasta de sempre apaga isso"
    run = _run("O relatório fica na pasta de sempre.", raw)  # comeu o "apaga isso"
    assert run["guarded"] is True and run["pasted"] == raw


def test_erro_e_vazia_colam_o_cru_sem_contar_como_guarda():
    err = epc.record({"error": "HTTPError: 503", "latency": 1.0}, "um texto")
    assert err["pasted"] == "um texto" and err["guarded"] is False
    vazia = _run("", "um texto")
    assert vazia["pasted"] == "um texto" and vazia["guarded"] is False


def test_desfazer_nao_cola_nada():
    # Fora de uma rodada (intercept_reason tira esses casos antes): ``pasted`` = None.
    assert _run("Apaga isso.", "apaga isso")["pasted"] is None


def test_resumo_separa_vazia_guarda_inalterado_e_estabilidade():
    m = "x/modelo"
    limpo = {"id": "1", "raw": "então o deploy é sexta né"}
    limpo["runs"] = {m: [_run("O deploy é sexta.", limpo["raw"]) for _ in range(2)]}
    cru = {"id": "2", "raw": "Teste 1, 2, 3. Apague isso."}
    cru["runs"] = {m: [_run("", cru["raw"]), _run("Teste 1, 2, 3.", cru["raw"], 5.0)]}
    igual = {"id": "3", "raw": "Tudo certo."}
    igual["runs"] = {m: [_run("Tudo certo.", igual["raw"]), _run("Tudo certo!", igual["raw"])]}

    s = epc.summarize(m, [limpo, cru, igual])
    assert s["calls"] == 6 and s["errors"] == 0
    assert s["empty"] == 1  # vazia não conta como "inalterado"
    assert s["guarded"] == 1  # "apague isso" comido: o app colaria o cru
    assert cru["runs"][m][1]["pasted"] == cru["raw"]
    assert s["unchanged"] == 1  # só o "Tudo certo." da 1ª repetição
    assert s["stable"] == 1  # só o caso 1 repetiu o mesmo texto
    assert s["flagged"] == 1 and s["flagged_any_run"] == 1  # a vazia marca o caso 2
    assert s["over_app_timeout"] == round(1 / 6, 3)
    assert s["judge_overall"] is None  # sem juiz, sem nota


def test_modelo_da_anthropic_usa_o_pedido_de_producao_ou_o_esforco_pedido():
    assert epc.anthropic_spec("anthropic:claude-haiku-5-5") == ("claude-haiku-5-5", None)
    name, extra = epc.anthropic_spec("anthropic:claude-opus-5-5@high")
    assert name == "claude-opus-5-5"
    assert extra == {"thinking": {"type": "adaptive"}, "output_config": {"effort": "high"}}
    _, off = epc.anthropic_spec("anthropic:claude-haiku-5-5@off")
    assert off["thinking"] == {"type": "disabled"}


def test_custo_da_anthropic_vem_da_tabela_de_precos():
    assert epc.anthropic_cost("claude-haiku-5-5", 1_000_000, 1_000_000) == 0.10 + 0.50
    assert epc.anthropic_cost("claude-haiku-5-5", 800, 20) == (800 * 0.10 + 20 * 0.50) / 1e6
    assert epc.anthropic_cost("modelo-fora-da-tabela", 1000, 1000) == 0.0
