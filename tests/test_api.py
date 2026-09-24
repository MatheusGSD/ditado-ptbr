"""Testes da ponte JS↔Python (ui/api.py) — só os métodos de I/O de disco.

Cobrem leitura/escrita do metadata.jsonl (histórico, correção, exclusão), que é
lógica pura sobre arquivos. Os métodos que dependem de áudio/clipboard/pynput
(play_audio, reuse, list_microphones) NÃO são testados — seguem a convenção do
repo de não tocar áudio/GUI.

config.METADATA_FILE / AUDIO_DIR / DATA_DIR são redirecionados para tmp_path.
"""

import json

import pytest

from wisprflow import config, settings, snippets
from wisprflow.ui.api import Api, _percentile


@pytest.fixture
def api(tmp_path, monkeypatch):
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "AUDIO_DIR", audio_dir)
    monkeypatch.setattr(config, "METADATA_FILE", tmp_path / "metadata.jsonl")
    monkeypatch.setattr(config, "ADAPTER_DIR", tmp_path / "adapter")
    return Api()


def _seed(tmp_path, entries):
    with open(tmp_path / "metadata.jsonl", "w", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")


def test_list_history_vazio(api):
    assert api.list_history() == []


def test_list_history_mapeia_e_ordena(api, tmp_path):
    _seed(
        tmp_path,
        [
            {
                "id": "100",
                "audio": "audio/100.wav",
                "transcription": "primeiro",
                "source": "free",
                "timestamp": 100.0,
            },
            {
                "id": "200",
                "audio": "audio/200.wav",
                "transcription": "segundo",
                "source": "free",
                "timestamp": 200.0,
            },
        ],
    )
    hist = api.list_history()
    assert [h["id"] for h in hist] == ["200", "100"]  # mais recente primeiro
    assert hist[0]["texto"] == "segundo"
    assert hist[0]["ts"] == 200.0
    assert hist[0]["audio"] is True


def test_poll_command_close_destroi_a_janela(api, tmp_path, monkeypatch):
    """ "Sair" da bandeja → write_window_close → a janela se destrói no poll."""
    monkeypatch.setattr(settings, "WINDOW_CMD", tmp_path / "window_cmd.json")

    class _FakeWindow:
        def __init__(self):
            self.destroyed = False

        def destroy(self):
            self.destroyed = True

    w = _FakeWindow()
    api.set_window(w)
    assert api.poll_command() == {}  # sem comando pendente
    settings.write_window_close()
    assert api.poll_command() == {}
    assert w.destroyed is True
    # comando já consumido: não destrói de novo
    w.destroyed = False
    assert api.poll_command() == {}
    assert w.destroyed is False


def test_poll_command_close_preexistente_ignorado(tmp_path, monkeypatch):
    """Close deixado para trás não mata uma janela recém-aberta (baseline de ts)."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "METADATA_FILE", tmp_path / "metadata.jsonl")
    monkeypatch.setattr(settings, "WINDOW_CMD", tmp_path / "window_cmd.json")
    settings.write_window_close()  # ANTES da janela existir

    class _FakeWindow:
        destroyed = False

        def destroy(self):
            self.destroyed = True

    fresh = Api()  # baseline = ts do comando pendente
    w = _FakeWindow()
    fresh.set_window(w)
    assert fresh.poll_command() == {}
    assert w.destroyed is False


def test_list_history_expoe_lat_total(api, tmp_path):
    _seed(
        tmp_path,
        [
            {"id": "1", "transcription": "sem telemetria", "source": "free", "timestamp": 1.0},
            {
                "id": "2",
                "transcription": "com telemetria",
                "source": "free",
                "timestamp": 2.0,
                "latency": {"total": 2.1, "transcribe": 1.5},
            },
        ],
    )
    hist = api.list_history()
    assert hist[0]["lat_total"] == 2.1
    assert hist[1]["lat_total"] is None  # entrada antiga → tolerada


# --- snippets (ponte, espelho do dicionário) ---


def test_get_snippets_vazio(api, tmp_path, monkeypatch):
    monkeypatch.setattr(snippets, "SNIPPETS_FILE", tmp_path / "snippets.json")
    assert api.get_snippets() == []


def test_save_snippets_round_trip_saneado(api, tmp_path, monkeypatch):
    monkeypatch.setattr(snippets, "SNIPPETS_FILE", tmp_path / "snippets.json")
    r = api.save_snippets(
        [
            {"trigger": " minha assinatura ", "text": " Abraços,\nMatheus "},
            {"trigger": "", "text": "descartado"},
        ]
    )
    assert r["ok"] is True
    assert r["entries"] == [{"trigger": "minha assinatura", "text": "Abraços,\nMatheus"}]
    assert api.get_snippets() == r["entries"]


def test_save_snippets_none_nao_quebra(api, tmp_path, monkeypatch):
    monkeypatch.setattr(snippets, "SNIPPETS_FILE", tmp_path / "snippets.json")
    r = api.save_snippets(None)
    assert r == {"ok": True, "entries": []}


# --- telemetria de latência (F0) ---


def test_percentile():
    assert _percentile([], 50) is None
    assert _percentile([3.0], 95) == 3.0
    assert _percentile([1.0, 2.0, 3.0], 50) == 2.0
    assert _percentile([1.0, 2.0], 50) == 1.5  # interpolação linear


def test_latency_stats_vazio(api):
    assert api.latency_stats() == {"count": 0}


def test_latency_stats_agrega_p50_p95(api, tmp_path):
    # 21 valores 1.0..21.0 → P50 = 11.0, P95 = 20.0 (posições exatas, sem interpolação)
    entries = [
        {
            "id": str(i),
            "transcription": "x",
            "source": "free",
            "timestamp": float(i),
            "latency": {"total": float(i), "transcribe": float(i) / 2},
        }
        for i in range(1, 22)
    ]
    entries.append({"id": "999", "transcription": "sem latency", "source": "free"})
    _seed(tmp_path, entries)
    st = api.latency_stats()
    assert st["count"] == 21  # a entrada sem latency não conta
    assert st["total"] == {"p50": 11.0, "p95": 20.0}
    assert st["transcribe"] == {"p50": 5.5, "p95": 10.0}
    assert st["polish"] is None  # nenhum entry tem polish
    assert st["polish_providers"] == {}


def test_latency_stats_split_por_provedor(api, tmp_path):
    _seed(
        tmp_path,
        [
            {
                "id": "1",
                "transcription": "x",
                "source": "free",
                "latency": {"total": 3.0, "polish": 1.0, "polish_provider": "openrouter"},
            },
            {
                "id": "2",
                "transcription": "x",
                "source": "free",
                "latency": {"total": 5.0, "polish": 3.0, "polish_provider": "openrouter"},
            },
            {
                "id": "3",
                "transcription": "x",
                "source": "free",
                "latency": {"total": 2.0},  # sem polish
            },
        ],
    )
    st = api.latency_stats()
    assert st["count"] == 3
    assert st["polish"] == {"p50": 2.0, "p95": 2.9}
    prov = st["polish_providers"]["openrouter"]
    assert prov["count"] == 2
    assert prov["p50"] == 2.0


def test_list_history_prefere_ground_truth(api, tmp_path):
    _seed(
        tmp_path,
        [
            {
                "id": "1",
                "transcription": "cru",
                "ground_truth": "corrigido",
                "source": "free",
                "timestamp": 1.0,
            }
        ],
    )
    hist = api.list_history()
    assert hist[0]["texto"] == "corrigido"
    assert hist[0]["editado"] is True


def test_update_entry_preserva_transcription(api, tmp_path):
    _seed(tmp_path, [{"id": "1", "transcription": "errado", "source": "free", "timestamp": 1.0}])
    res = api.update_entry("1", "certo")
    assert res["ok"] is True
    saved = json.loads((tmp_path / "metadata.jsonl").read_text(encoding="utf-8").strip())
    assert saved["transcription"] == "errado"  # original do Whisper preservado (flywheel)
    assert saved["ground_truth"] == "certo"


def test_list_history_oculta_read_aloud(api, tmp_path):
    _seed(
        tmp_path,
        [
            {"id": "1", "transcription": "ditado livre", "source": "free", "timestamp": 1.0},
            {
                "id": "2",
                "transcription": "saída",
                "ground_truth": "frase de referência",
                "source": "read_aloud",
                "timestamp": 2.0,
                "wer": 0.1,
            },
        ],
    )
    hist = api.list_history()
    assert [h["id"] for h in hist] == ["1"]  # read_aloud não entra no histórico do usuário


def test_update_entry_recusa_read_aloud(api, tmp_path):
    _seed(
        tmp_path,
        [
            {
                "id": "2",
                "transcription": "x",
                "ground_truth": "referência",
                "source": "read_aloud",
                "timestamp": 2.0,
            }
        ],
    )
    res = api.update_entry("2", "corrigido")
    assert res["ok"] is False
    saved = json.loads((tmp_path / "metadata.jsonl").read_text(encoding="utf-8").strip())
    assert saved["ground_truth"] == "referência"  # referência de treino intacta


def test_update_entry_inexistente(api, tmp_path):
    _seed(tmp_path, [{"id": "1", "transcription": "x", "source": "free", "timestamp": 1.0}])
    assert api.update_entry("999", "y")["ok"] is False


def test_update_entry_texto_vazio(api, tmp_path):
    _seed(tmp_path, [{"id": "1", "transcription": "x", "source": "free", "timestamp": 1.0}])
    assert api.update_entry("1", "   ")["ok"] is False


def test_delete_entry_remove_linha_e_wav(api, tmp_path):
    _seed(
        tmp_path,
        [
            {
                "id": "1",
                "audio": "audio/1.wav",
                "transcription": "a",
                "source": "free",
                "timestamp": 1.0,
            },
            {
                "id": "2",
                "audio": "audio/2.wav",
                "transcription": "b",
                "source": "free",
                "timestamp": 2.0,
            },
        ],
    )
    wav = tmp_path / "audio" / "1.wav"
    wav.write_bytes(b"fake")
    res = api.delete_entry("1")
    assert res["ok"] is True
    assert not wav.exists()
    remaining = [
        json.loads(line)
        for line in (tmp_path / "metadata.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [e["id"] for e in remaining] == ["2"]


def test_data_stats(api, tmp_path):
    _seed(
        tmp_path,
        [
            {
                "id": "1",
                "audio": "audio/1.wav",
                "transcription": "a",
                "source": "free",
                "timestamp": 1.0,
            }
        ],
    )
    (tmp_path / "audio" / "1.wav").write_bytes(b"x" * 2048)
    (tmp_path / "audio" / "2.wav").write_bytes(b"y" * 1024)
    st = api.data_stats()
    assert st["bytes"] == 3072
    assert st["audio_count"] == 2
    assert st["entry_count"] == 1
    assert st["human"].endswith("KB")


def test_delete_all(api, tmp_path):
    _seed(
        tmp_path,
        [
            {
                "id": "1",
                "audio": "audio/1.wav",
                "transcription": "a",
                "source": "free",
                "timestamp": 1.0,
            }
        ],
    )
    (tmp_path / "audio" / "1.wav").write_bytes(b"x")
    (tmp_path / "audio" / "2.wav").write_bytes(b"y")
    res = api.delete_all()
    assert res["ok"] is True
    assert res["removed_audio"] == 2
    assert not (tmp_path / "metadata.jsonl").exists()
    assert api.list_history() == []
    assert api.data_stats()["bytes"] == 0


def test_get_status_offline_sem_arquivo(api, tmp_path, monkeypatch):
    from wisprflow import settings

    monkeypatch.setattr(settings, "STATUS_FILE", tmp_path / "status.json")
    assert api.get_status()["state"] == "offline"


def test_get_status_reflete_estado_com_pid_vivo(api, tmp_path, monkeypatch):
    from wisprflow import settings

    monkeypatch.setattr(settings, "STATUS_FILE", tmp_path / "status.json")
    settings.write_status("gravando")  # grava com o PID deste processo (vivo)
    assert api.get_status()["state"] == "gravando"


def test_get_status_offline_com_pid_morto(api, tmp_path, monkeypatch):
    from wisprflow import settings

    monkeypatch.setattr(settings, "STATUS_FILE", tmp_path / "status.json")
    (tmp_path / "status.json").write_text(
        json.dumps({"state": "gravando", "pid": 2**31 - 1}), encoding="utf-8"
    )
    assert api.get_status()["state"] == "offline"


def test_capabilities_sem_runtime(api, tmp_path, monkeypatch):
    # Sem runtime.json, capabilities cai na escolha de settings (default "auto").
    from wisprflow import autostart, settings

    monkeypatch.setattr(settings, "RUNTIME_FILE", tmp_path / "runtime.json")
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(autostart, "is_installed", lambda: False)  # evita subprocess
    caps = api.capabilities()
    assert caps["device"] == "auto"
    assert caps["model_id"] == config.MODEL_ID
    assert caps["lora"] is False
    assert caps["data_dir"] == str(tmp_path)
    assert "version" in caps


# ---------------------------------------------------------------- polimento (LLM)


def _isolate_settings(tmp_path, monkeypatch):
    """Redireciona o store e isola a chave (sem env/.env) para os testes de polimento."""
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)  # sem .env aqui → chave só vem do settings


def test_set_polish_persiste_e_mascara_a_chave(tmp_path, monkeypatch):
    _isolate_settings(tmp_path, monkeypatch)
    api = Api()
    r = api.set_polish(
        {"polish_enabled": True, "openrouter_model": "vendor/m", "openrouter_api_key": "sk-secreta"}
    )
    assert r["enabled"] is True and r["model"] == "vendor/m" and r["key_set"] is True
    assert "openrouter_api_key" not in r  # get_polish NUNCA expõe a chave
    # o disco guarda a chave real…
    assert settings.load_settings()["openrouter_api_key"] == "sk-secreta"
    # …mas a ponte JS a mascara em get_settings E save_settings
    assert api.get_settings()["openrouter_api_key"] == ""
    assert api.save_settings({"polish_enabled": True})["openrouter_api_key"] == ""


def test_set_polish_ignora_chaves_fora_do_allowlist(tmp_path, monkeypatch):
    _isolate_settings(tmp_path, monkeypatch)
    api = Api()
    api.set_polish({"hotkey": "f9", "device": "cuda", "polish_enabled": True})
    cfg = settings.load_settings()
    assert cfg["polish_enabled"] is True
    assert cfg["hotkey"] != "f9"  # set_polish não toca chaves fora das 3 de polimento
    assert cfg["device"] != "cuda"


def test_get_polish_sem_chave(tmp_path, monkeypatch):
    _isolate_settings(tmp_path, monkeypatch)
    p = Api().get_polish()
    assert p["key_set"] is False
    assert p["enabled"] is False
    assert p["provider"] == "openrouter"
    assert p["model"]  # default não-vazio
    assert isinstance(p["models"], list) and p["models"]


# ---------------------------------------------------------------- dicionário


def test_get_save_dictionary_round_trip(api, tmp_path, monkeypatch):
    from wisprflow import dictionary

    monkeypatch.setattr(dictionary, "DICTIONARY_FILE", tmp_path / "dictionary.json")
    assert api.get_dictionary() == []
    res = api.save_dictionary(
        [
            {"from": "  git rab ", "to": "git rebase"},  # trim server-side
            {"from": "", "to": "Matheus"},  # vocabulário puro
            {"from": "x", "to": ""},  # to vazio → descartado server-side
        ]
    )
    assert res["ok"] is True
    assert res["entries"] == [
        {"from": "git rab", "to": "git rebase"},
        {"from": "", "to": "Matheus"},
    ]
    assert api.get_dictionary() == res["entries"]  # persistiu e relê saneado


def test_save_dictionary_tolera_entrada_invalida(api, tmp_path, monkeypatch):
    from wisprflow import dictionary

    monkeypatch.setattr(dictionary, "DICTIONARY_FILE", tmp_path / "dictionary.json")
    assert api.save_dictionary(None)["entries"] == []  # None → lista vazia, sem quebrar


def _redirect_dict(tmp_path, monkeypatch):
    from wisprflow import dictionary

    monkeypatch.setattr(dictionary, "DICTIONARY_FILE", tmp_path / "dictionary.json")
    monkeypatch.setattr(dictionary, "DISMISSED_FILE", tmp_path / "dictionary_dismissed.json")


def test_dictionary_suggestions_e_accept(api, tmp_path, monkeypatch):
    _redirect_dict(tmp_path, monkeypatch)
    # mesma correção (cru → corrigido) em 2 transcrições do Histórico
    _seed(
        tmp_path,
        [
            {
                "id": "1",
                "transcription": "fiz git rab",
                "ground_truth": "fiz git rebase",
                "source": "free",
                "timestamp": 1.0,
            },
            {
                "id": "2",
                "transcription": "git rab agora",
                "ground_truth": "git rebase agora",
                "source": "free",
                "timestamp": 2.0,
            },
        ],
    )
    assert api.get_dictionary_suggestions() == [{"from": "rab", "to": "rebase", "count": 2}]
    # aceitar adiciona ao dicionário…
    res = api.accept_suggestion("rab", "rebase")
    assert res["ok"] is True
    assert {"from": "rab", "to": "rebase"} in res["entries"]
    # …e a sugestão some (já é mapeamento)
    assert api.get_dictionary_suggestions() == []


def test_dictionary_suggestion_dismiss(api, tmp_path, monkeypatch):
    _redirect_dict(tmp_path, monkeypatch)
    _seed(
        tmp_path,
        [
            {
                "id": "1",
                "transcription": "oi matheus",
                "ground_truth": "oi Matheus",
                "source": "free",
                "timestamp": 1.0,
            },
            {
                "id": "2",
                "transcription": "vi matheus",
                "ground_truth": "vi Matheus",
                "source": "free",
                "timestamp": 2.0,
            },
        ],
    )
    assert api.get_dictionary_suggestions() == [{"from": "matheus", "to": "Matheus", "count": 2}]
    assert api.dismiss_suggestion("matheus", "Matheus")["ok"] is True
    assert api.get_dictionary_suggestions() == []  # dispensada não volta


def test_get_status_repassa_progresso_do_carregamento(api, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "STATUS_FILE", tmp_path / "status.json")
    settings.write_status(
        "carregando",
        extra={
            "phase": "download",
            "progress": 0.25,
            "stage": "download",
            "bytes_done": 10,
            "bytes_total": 40,
        },
    )
    s = api.get_status()
    assert s["state"] == "carregando"
    assert (s["phase"], s["progress"], s["bytes_done"], s["bytes_total"]) == (
        "download",
        0.25,
        10,
        40,
    )


# --- entrega (A2): estado da colagem e nova tentativa ---


def _entregas(tmp_path):
    lines = (tmp_path / "metadata.jsonl").read_text(encoding="utf-8").splitlines()
    return {e["id"]: e.get("delivery") for e in map(json.loads, lines)}


def test_list_history_expoe_estado_da_entrega(api, tmp_path):
    _seed(
        tmp_path,
        [
            {"id": "1", "transcription": "antiga", "source": "free", "timestamp": 1.0},
            {
                "id": "2",
                "transcription": "cru",
                "final_text": "Final.",
                "source": "free",
                "timestamp": 2.0,
                "delivery": {"state": "failed", "attempts": 1, "at": 2.0},
            },
            {"id": "3", "transcription": "x", "source": "free", "timestamp": 3.0, "delivery": "?"},
        ],
    )
    entrega = {h["id"]: h["entrega"] for h in api.list_history()}
    assert entrega == {"1": None, "2": "failed", "3": None}  # malformado não quebra


def test_retry_paste_cola_o_final_e_conta_a_tentativa(api, tmp_path, monkeypatch):
    _seed(
        tmp_path,
        [
            {
                "id": "2",
                "transcription": "cru",
                "final_text": "Texto final.",
                "source": "free",
                "timestamp": 2.0,
                "delivery": {"state": "failed", "attempts": 1, "at": 2.0, "error": "x"},
            }
        ],
    )
    colados = []
    monkeypatch.setattr(
        api, "reuse", lambda text: colados.append(text) or {"ok": True, "mode": "pasted"}
    )

    res = api.retry_paste("2")
    assert res["ok"] is True and res["entrega"] == "sent"
    assert colados == ["Texto final."]  # o resultado entregue, não o cru
    delivery = _entregas(tmp_path)["2"]
    assert delivery["state"] == "sent" and delivery["attempts"] == 2
    assert "error" not in delivery


def test_retry_paste_que_falha_de_novo_fica_failed(api, tmp_path, monkeypatch):
    _seed(tmp_path, [{"id": "1", "transcription": "antiga", "source": "free", "timestamp": 1.0}])
    monkeypatch.setattr(
        api, "reuse", lambda text: {"ok": True, "mode": "copied", "error": "sem foco"}
    )
    res = api.retry_paste("1")  # entrada antiga: usa o texto exibido
    assert res["mode"] == "copied" and res["entrega"] == "failed"
    assert _entregas(tmp_path)["1"] == {
        "state": "failed",
        "attempts": 1,
        "at": _entregas(tmp_path)["1"]["at"],
        "error": "sem foco",
    }


def test_retry_paste_entrada_inexistente(api, tmp_path, monkeypatch):
    monkeypatch.setattr(api, "reuse", lambda text: pytest.fail("não cola nada"))
    assert api.retry_paste("999")["ok"] is False


def test_retry_paste_nao_cria_correcao(api, tmp_path, monkeypatch):
    _seed(
        tmp_path,
        [{"id": "1", "transcription": "cru", "final_text": "Final.", "timestamp": 1.0}],
    )
    monkeypatch.setattr(api, "reuse", lambda text: {"ok": True, "mode": "pasted"})
    api.list_history()
    api.retry_paste("1")
    saved = json.loads((tmp_path / "metadata.jsonl").read_text(encoding="utf-8").strip())
    assert "ground_truth" not in saved  # exibir/recuperar nunca vira rótulo de treino


# --- histórico fiel ao resultado (A3) ---


def _hist(api):
    return {h["id"]: h for h in api.list_history()}


def test_exibe_correcao_depois_final_depois_polido_depois_original(api, tmp_path):
    base = {"source": "free", "timestamp": 1.0, "transcription": "cru"}
    _seed(
        tmp_path,
        [
            {**base, "id": "antiga"},
            {**base, "id": "polida", "polished": "Polido."},
            {**base, "id": "nova", "polished": "Polido.", "final_text": "Final."},
            {**base, "id": "corrigida", "final_text": "Final.", "ground_truth": "Correção."},
        ],
    )
    h = _hist(api)
    assert [h[k]["texto"] for k in ("antiga", "polida", "nova", "corrigida")] == [
        "cru",
        "Polido.",
        "Final.",
        "Correção.",
    ]
    assert [h[k]["versao"] for k in ("antiga", "polida", "nova", "corrigida")] == [
        "Original",
        "Polido",
        "Final",
        "Correção",
    ]
    # só as novas registram o texto exato colado
    assert [h[k]["final_registrado"] for k in ("antiga", "polida", "nova")] == [
        False,
        False,
        True,
    ]


def test_final_so_de_quebra_de_linha_nao_cai_no_original(api, tmp_path):
    _seed(
        tmp_path,
        [{"id": "1", "transcription": "Parágrafo.", "final_text": "\n\n", "timestamp": 1.0}],
    )
    assert api.list_history()[0]["texto"] == "\n\n"  # nada de strip genérico


def test_versoes_na_ordem_do_pipeline_juntando_iguais(api, tmp_path):
    _seed(
        tmp_path,
        [
            {
                "id": "1",
                "transcription": "é o deploy é sexta né",
                "polished": "O deploy é sexta.",
                "final_text": "O deploy é sexta.",
                "timestamp": 1.0,
            },
            {"id": "2", "transcription": "igual", "final_text": "igual", "timestamp": 2.0},
        ],
    )
    h = _hist(api)
    assert h["1"]["versoes"] == [
        {"rotulo": "Original", "texto": "é o deploy é sexta né"},
        {"rotulo": "Polido · Final", "texto": "O deploy é sexta."},
    ]
    assert h["2"]["versoes"] == [{"rotulo": "Original · Final", "texto": "igual"}]


def test_edicao_parte_da_transcricao_original_ou_da_correcao(api, tmp_path):
    _seed(
        tmp_path,
        [
            {"id": "1", "transcription": "cru", "final_text": "Final.", "timestamp": 1.0},
            {
                "id": "2",
                "transcription": "cru",
                "final_text": "Final.",
                "ground_truth": "corrigido",
                "timestamp": 2.0,
            },
        ],
    )
    h = _hist(api)
    assert h["1"]["editavel"] == "cru"  # nunca o polido: a correção treina o ASR
    assert h["2"]["editavel"] == "corrigido"


def test_listar_nao_escreve_nada(api, tmp_path):
    _seed(tmp_path, [{"id": "1", "transcription": "cru", "final_text": "F.", "timestamp": 1.0}])
    antes = (tmp_path / "metadata.jsonl").read_bytes()
    api.list_history()
    assert (tmp_path / "metadata.jsonl").read_bytes() == antes


def test_latency_stats_inclui_o_salvamento(api, tmp_path):
    _seed(
        tmp_path,
        [
            {
                "id": "1",
                "transcription": "x",
                "source": "free",
                "timestamp": 1.0,
                "latency": {"total": 2.0, "persist": 0.02},
            }
        ],
    )
    assert api.latency_stats()["persist"] == {"p50": 0.02, "p95": 0.02}


# --- A4: modo de ditado e desfecho do polimento ---


def test_status_traz_carimbo_das_preferencias(api, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "STATUS_FILE", tmp_path / "status.json")
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(settings, "SETTINGS_LOCK", tmp_path / "settings.lock")
    antes = api.get_status()["settings_token"]
    settings.save_settings({"polish_enabled": True})  # ex.: a bandeja trocou o modo
    assert api.get_status()["settings_token"] != antes


def test_latencia_por_modo_e_por_modelo_sem_misturar(api, tmp_path):
    def entrada(i, total, polish=None, **info):
        lat = {"total": total}
        if polish is not None:
            lat.update(polish=polish, polish_provider=info.get("provider", "openrouter"))
        e = {"id": str(i), "transcription": "x", "timestamp": float(i), "latency": lat}
        if info:
            e["model_info"] = {"polish": info}
        return e

    _seed(
        tmp_path,
        [
            entrada(1, 1.0, mode="rapido"),
            entrada(
                2, 3.0, 1.5, mode="polimento", provider="openrouter", model="a", outcome="changed"
            ),
            entrada(
                3, 2.0, 0.5, mode="polimento", provider="openrouter", model="b", outcome="unchanged"
            ),
            entrada(
                4,
                5.0,
                4.0,
                mode="polimento",
                provider="openrouter",
                model="a",
                outcome="fallback",
                reason="prazo total",
            ),
            entrada(5, 2.5, 1.2),  # registro antigo: modelo não registrado
        ],
    )
    st = api.latency_stats()
    assert st["modes"]["rapido"]["count"] == 1
    assert st["modes"]["polimento"]["count"] == 4
    assert st["polish_models"]["openrouter · a"]["count"] == 2
    assert st["polish_models"]["openrouter · b"]["count"] == 1
    assert st["polish_models"]["openrouter · modelo não registrado"]["count"] == 1
    assert st["polish_outcomes"] == {"changed": 1, "unchanged": 1, "fallback: prazo total": 1}
