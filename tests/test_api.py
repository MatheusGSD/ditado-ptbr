"""Testes da ponte JS↔Python (ui/api.py) — só os métodos de I/O de disco.

Cobrem leitura/escrita do metadata.jsonl (histórico, correção, exclusão), que é
lógica pura sobre arquivos. Os métodos que dependem de áudio/clipboard/pynput
(play_audio, reuse, list_microphones) NÃO são testados — seguem a convenção do
repo de não tocar áudio/GUI.

A fixture ``data_dir`` (conftest) aponta o diretório de dados inteiro para tmp_path.
"""

import json

import pytest

from wisprflow import config, ipc, settings
from wisprflow.ui.api import Api


@pytest.fixture
def api(data_dir):
    (data_dir / "audio").mkdir()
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


def test_poll_command_close_destroi_a_janela(api):
    """ "Sair" da bandeja → write_window_close → a janela se destrói no poll."""

    class _FakeWindow:
        def __init__(self):
            self.destroyed = False

        def destroy(self):
            self.destroyed = True

    w = _FakeWindow()
    api.set_window(w)
    assert api.poll_command() == {}  # sem comando pendente
    ipc.write_window_close()
    assert api.poll_command() == {}
    assert w.destroyed is True
    # comando já consumido: não destrói de novo
    w.destroyed = False
    assert api.poll_command() == {}
    assert w.destroyed is False


def test_poll_command_close_preexistente_ignorado(data_dir):
    """Close deixado para trás não mata uma janela recém-aberta (baseline de ts)."""
    ipc.write_window_close()  # ANTES da janela existir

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


def test_get_snippets_vazio(api):
    assert api.get_snippets() == []


def test_save_snippets_round_trip_saneado(api):
    r = api.save_snippets(
        [
            {"trigger": " minha assinatura ", "text": " Abraços,\nMatheus "},
            {"trigger": "", "text": "descartado"},
        ]
    )
    assert r["ok"] is True
    assert r["entries"] == [{"trigger": "minha assinatura", "text": "Abraços,\nMatheus"}]
    assert api.get_snippets() == r["entries"]


def test_save_snippets_none_nao_quebra(api):
    r = api.save_snippets(None)
    assert r == {"ok": True, "entries": []}


# --- telemetria de latência (F0) ---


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
    assert st["polish_models"] == {}


def test_latency_stats_registro_antigo_sem_modelo(api, tmp_path):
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
    # Sem model_info: o modelo não é inventado, e o agrupamento só por provedor saiu.
    assert st["polish_models"] == {
        "openrouter · modelo não registrado": {"count": 2, "p50": 2.0, "p95": 2.9}
    }
    assert "polish_providers" not in st


def test_update_entry_preserva_transcription(api, tmp_path):
    _seed(tmp_path, [{"id": "1", "transcription": "errado", "source": "free", "timestamp": 1.0}])
    res = api.update_entry("1", " certo ")
    assert res["ok"] is True
    saved = json.loads((tmp_path / "metadata.jsonl").read_text(encoding="utf-8").strip())
    assert saved["transcription"] == "errado"  # original do Whisper preservado (flywheel)
    assert saved["ground_truth"] == "certo"
    # A janela recebe a entrada pronta: quem decide que a correção passa a ser exibida
    # é o history, não o JS.
    assert res["item"] == api.list_history()[0]
    assert (res["item"]["texto"], res["item"]["versao"]) == ("certo", "Correção")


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


def test_get_status_parado_sem_bandeja(api):
    assert api.get_status()["state"] == "parado"


def test_get_status_reflete_estado_da_bandeja_viva(api):
    ipc.write_app_lock()  # a bandeja é este processo (vivo)
    ipc.write_status(ipc.GRAVANDO)
    s = api.get_status()
    assert (s["state"], s["label"], s["kind"]) == ("gravando", "gravando", "rec")


def test_get_status_parado_com_lock_orfao(api, tmp_path):
    (tmp_path / "app.lock").write_text(str(2**31 - 1), encoding="utf-8")  # bandeja morta
    ipc.write_status(ipc.GRAVANDO)  # status com PID vivo não basta
    assert api.get_status()["state"] == "parado"


def test_capabilities_sem_runtime(api, tmp_path, monkeypatch):
    # Sem runtime.json, capabilities cai na escolha de settings (default "auto").
    from wisprflow import autostart

    monkeypatch.setattr(autostart, "is_installed", lambda: False)  # evita subprocess
    caps = api.capabilities()
    assert caps["device"] == "auto"
    assert caps["model_id"] == config.MODEL_ID
    assert caps["lora"] is False
    assert caps["data_dir"] == str(tmp_path)
    assert "version" in caps


def test_dispositivo_do_rodape_acompanha_o_runtime(api, monkeypatch):
    # Visto no ensaio: a janela abriu antes de a bandeja carregar o modelo e o rodapé
    # ficou em "—". O carimbo do runtime.json muda no status e a janela relê.
    from wisprflow import autostart

    monkeypatch.setattr(autostart, "is_installed", lambda: False)
    caps = api.capabilities()
    assert caps["device_label"] == "—"
    assert api.get_status()["runtime_token"] == caps["runtime_token"]  # nada a reler

    ipc.write_runtime("xpu", "Intel Arc")  # a bandeja terminou de carregar
    token = api.get_status()["runtime_token"]
    assert token != caps["runtime_token"]
    caps = api.capabilities()
    assert (caps["device_label"], caps["device_name"]) == ("XPU", "Intel Arc")
    assert caps["runtime_token"] == token


# ---------------------------------------------------------------- polimento (LLM)


def _isolate_key(data_dir, monkeypatch):
    """Isola a chave (sem env/.env) para os testes de polimento; o store já está em data_dir."""
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.chdir(data_dir)  # sem .env aqui → chave só vem do settings


def test_set_polish_persiste_e_mascara_a_chave(data_dir, monkeypatch):
    _isolate_key(data_dir, monkeypatch)
    api = Api()
    r = api.set_polish(
        {"polish_enabled": True, "openrouter_model": "vendor/m", "openrouter_api_key": "sk-secreta"}
    )
    assert r["enabled"] is True and r["model"] == "vendor/m" and r["key_set"] is True
    assert "openrouter_api_key" not in r  # get_polish NUNCA expõe a chave
    # o disco guarda a chave real…
    assert settings.load_settings()["openrouter_api_key"] == "sk-secreta"
    # …mas a ponte JS nunca a devolve, nem em get_settings nem em save_settings
    assert "openrouter_api_key" not in api.get_settings()
    r = api.save_settings({"polish_enabled": True})
    assert r["ok"] is True and "openrouter_api_key" not in r["settings"]


def test_gravacao_generica_ignora_segredos(data_dir, monkeypatch):
    _isolate_key(data_dir, monkeypatch)
    api = Api()
    api.set_polish({"openrouter_api_key": "sk-secreta"})
    # O JS devolvendo o que leu (ou mandando a chave vazia) não apaga nem troca a chave.
    assert api.save_settings(api.get_settings())["ok"] is True
    assert api.save_settings({"openrouter_api_key": "", "device": "cpu"})["ok"] is True
    cfg = settings.load_settings()
    assert cfg["openrouter_api_key"] == "sk-secreta"
    assert cfg["device"] == "cpu"
    # Apagar é um pedido explícito, e só pelo set_polish.
    assert api.set_polish({"polish_enabled": True})["key_set"] is True  # campo ausente: fica
    assert api.set_polish({"openrouter_api_key": ""})["key_set"] is False
    assert settings.load_settings()["openrouter_api_key"] == ""


def test_gravacao_generica_recusa_valor_invalido_sem_gravar_nada(data_dir):
    api = Api()
    r = api.save_settings({"live_preview": False, "device": "banana"})
    assert r["ok"] is False
    assert "'device'" in r["error"] and "banana" in r["error"]
    assert settings.load_settings() == settings.defaults()  # nem o live_preview
    assert not (data_dir / "settings.json").exists()


def test_gravacao_generica_com_arquivo_ocupado_avisa(data_dir, monkeypatch):
    def ocupado(partial):
        raise TimeoutError("preferências ocupadas por outro processo")

    monkeypatch.setattr(settings, "save_settings", ocupado)
    r = Api().save_settings({"live_preview": False})
    assert r == {"ok": False, "error": "Não foi possível gravar as preferências; tente de novo."}


def test_set_hotkey_valida_e_grava(data_dir, monkeypatch):
    api = Api()
    assert api.set_hotkey("ctrl + a")["ok"] is False  # checagem fina: platform.hotkey
    assert api.set_hotkey(5)["ok"] is False
    r = api.set_hotkey("  F9 ")
    assert r["ok"] is True and r["hotkey"] == "f9"
    assert settings.load_settings()["hotkey"] == "f9"

    def ocupado(partial):
        raise TimeoutError("preferências ocupadas por outro processo")

    monkeypatch.setattr(settings, "save_settings", ocupado)
    r = api.set_hotkey("f10")
    assert r["ok"] is False and r["error"]


def test_set_autostart_registra_e_nao_falha_se_a_gravacao_falhar(data_dir, monkeypatch):
    from wisprflow import autostart

    monkeypatch.setattr(autostart, "install", lambda: None)
    monkeypatch.setattr(autostart, "is_installed", lambda: True)
    api = Api()
    assert api.set_autostart(True) == {"ok": True, "autostart": True}
    assert settings.load_settings()["autostart"] is True

    def ocupado(partial):
        raise TimeoutError("preferências ocupadas por outro processo")

    monkeypatch.setattr(settings, "save_settings", ocupado)
    # O sistema já trocou: a preferência é só registro, a falha dela não vira erro na tela.
    assert api.set_autostart(True) == {"ok": True, "autostart": True}


@pytest.mark.parametrize("ligar", [True, False])
def test_set_autostart_devolve_a_mensagem_da_falha(data_dir, monkeypatch, ligar):
    from wisprflow import autostart

    def recusado():
        raise autostart.AutostartError("aceite o pedido do Windows")

    monkeypatch.setattr(autostart, "install", recusado)
    monkeypatch.setattr(autostart, "remove", recusado)
    assert Api().set_autostart(ligar) == {"ok": False, "error": "aceite o pedido do Windows"}
    assert settings.load_settings()["autostart"] is None  # nada mudou, nada registrado


def test_set_polish_ignora_chaves_fora_do_allowlist(data_dir, monkeypatch):
    _isolate_key(data_dir, monkeypatch)
    api = Api()
    api.set_polish({"hotkey": "f9", "device": "cuda", "polish_enabled": True})
    cfg = settings.load_settings()
    assert cfg["polish_enabled"] is True
    assert cfg["hotkey"] != "f9"  # set_polish não toca chaves fora das 3 de polimento
    assert cfg["device"] != "cuda"


def test_get_polish_sem_chave(data_dir, monkeypatch):
    _isolate_key(data_dir, monkeypatch)
    p = Api().get_polish()
    assert p["key_set"] is False
    assert p["enabled"] is False
    assert p["provider"] == "openrouter"
    assert p["model"]  # default não-vazio
    assert isinstance(p["models"], list) and p["models"]


def test_polish_provedores_e_padroes_vem_do_catalogo(data_dir, monkeypatch):
    from wisprflow import polish

    _isolate_key(data_dir, monkeypatch)
    api = Api()
    assert api.set_polish({"polish_provider": "Embedded"})["provider"] == "embedded"
    r = api.set_polish({"polish_provider": "foo", "polish_enabled": True})
    assert r["provider"] == "embedded" and r["enabled"] is False  # pedido inteiro recusado
    assert "'polish_provider'" in r["error"]
    # campo apagado na janela = o padrão do provedor (resolvido pelo provedor de polimento)
    p = api.set_polish({"local_endpoint": "  ", "local_model": "", "embedded_model": ""})
    assert p["local_endpoint"] == polish.DEFAULT_LOCAL_ENDPOINT
    assert p["local_model"] == polish.DEFAULT_LOCAL_MODEL
    assert p["embedded_model"] == polish.CATALOG["embedded"].default_model
    assert p["embedded_models"] == list(polish.CATALOG["embedded"].suggested_models)
    assert p["local_models"] == list(polish.CATALOG["local"].suggested_models)


def test_set_polish_recusa_endereco_que_nao_e_http(data_dir, monkeypatch):
    _isolate_key(data_dir, monkeypatch)
    api = Api()
    api.set_polish({"local_endpoint": "http://127.0.0.1:8080/v1/chat/completions"})
    r = api.set_polish({"local_endpoint": "isso não é url", "local_model": "m"})
    assert "http:// ou https://" in r["error"]  # a janela mostra o motivo
    assert r["local_endpoint"] == "http://127.0.0.1:8080/v1/chat/completions"  # o gravado
    assert r["local_model"] != "m"  # pedido inteiro recusado


# ---------------------------------------------------------------- dicionário


def test_get_save_dictionary_round_trip(api):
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


def test_save_dictionary_tolera_entrada_invalida(api):
    assert api.save_dictionary(None)["entries"] == []  # None → lista vazia, sem quebrar


def test_dictionary_suggestions_e_accept(api, tmp_path):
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


def test_dictionary_suggestions_ignoram_leitura_guiada(api, tmp_path):
    # A frase de referência da leitura guiada não é uma correção escrita pelo usuário.
    lida = {"transcription": "fiz git rab", "ground_truth": "fiz git rebase"}
    _seed(
        tmp_path,
        [
            {**lida, "id": "1", "source": "read_aloud", "timestamp": 1.0, "wer": 0.3},
            {**lida, "id": "2", "source": "read_aloud", "timestamp": 2.0, "wer": 0.3},
        ],
    )
    assert api.get_dictionary_suggestions() == []


def test_dictionary_suggestion_dismiss(api, tmp_path):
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


def test_get_status_repassa_progresso_do_carregamento(api):
    ipc.write_app_lock()
    ipc.write_status(
        ipc.CARREGANDO,
        progress={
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


def test_list_history_traz_as_decisoes_prontas_para_o_js(api, tmp_path):
    # A janela só pinta: versão exibida, qual versão é a final (o selo da entrega vai
    # nela) e se a entrada é recolável vêm decididos pelo history.
    _seed(
        tmp_path,
        [
            {
                "id": "1",
                "transcription": "é o deploy é sexta né",
                "polished": "O deploy é sexta.",
                "final_text": "O deploy é sexta.",
                "source": "free",
                "timestamp": 1.0,
                "delivery": {"state": "failed", "attempts": 1, "at": 1.0},
            },
            {"id": "2", "transcription": "antiga", "timestamp": 2.0, "delivery": "?"},
        ],
    )
    h = {item["id"]: item for item in api.list_history()}
    assert h["1"]["versoes"] == [
        {"rotulo": "Original", "texto": "é o deploy é sexta né", "final": False},
        {"rotulo": "Polido · Final", "texto": "O deploy é sexta.", "final": True},
    ]
    assert (h["1"]["versao_exibida"], h["1"]["versao"], h["1"]["texto"]) == (
        1,
        "Final",
        "O deploy é sexta.",
    )
    assert (h["1"]["editavel"], h["1"]["final_registrado"], h["1"]["editado"]) == (
        "é o deploy é sexta né",
        True,
        False,
    )
    assert (h["1"]["entrega"], h["1"]["recolavel"]) == ("failed", True)
    # Entrada antiga, entrega malformada: não quebra e não é recolável.
    assert (h["2"]["entrega"], h["2"]["recolavel"], h["2"]["final_registrado"]) == (
        None,
        False,
        False,
    )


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
    # A janela repinta pela entrada devolvida: entregue, sai o "Tentar colar novamente".
    assert (res["item"]["entrega"], res["item"]["recolavel"]) == ("sent", False)


def test_retry_paste_que_falha_de_novo_fica_failed(api, tmp_path, monkeypatch):
    _seed(
        tmp_path,
        [
            {
                "id": "1",
                "transcription": "cru",
                "final_text": "Final.",
                "timestamp": 1.0,
                "delivery": {"state": "unknown", "attempts": 1, "at": 1.0},
            }
        ],
    )
    monkeypatch.setattr(
        api, "reuse", lambda text: {"ok": True, "mode": "copied", "error": "sem foco"}
    )
    res = api.retry_paste("1")  # colagem incerta também é recolável
    assert res["mode"] == "copied" and res["entrega"] == "failed"
    assert res["item"]["recolavel"] is True  # segue com "Tentar colar novamente"
    assert _entregas(tmp_path)["1"] == {
        "state": "failed",
        "attempts": 2,
        "at": _entregas(tmp_path)["1"]["at"],
        "error": "sem foco",
    }


@pytest.mark.parametrize(
    "delivery",
    [
        None,  # entrada antiga, sem registro da entrega
        {"state": "sent", "attempts": 1, "at": 1.0},
        {"state": "pending", "attempts": 1, "at": 1.0},  # a bandeja ainda está colando
    ],
)
def test_retry_paste_recusa_entrada_que_nao_e_recolavel(api, tmp_path, monkeypatch, delivery):
    entry = {"id": "1", "transcription": "cru", "final_text": "Final.", "timestamp": 1.0}
    if delivery is not None:
        entry["delivery"] = delivery
    _seed(tmp_path, [entry])
    antes = (tmp_path / "metadata.jsonl").read_bytes()
    monkeypatch.setattr(api, "reuse", lambda text: pytest.fail("não cola nada"))

    res = api.retry_paste("1")
    assert res["ok"] is False and "Reusar" in res["error"]
    assert (tmp_path / "metadata.jsonl").read_bytes() == antes  # nenhuma tentativa registrada


def test_retry_paste_entrada_inexistente(api, tmp_path, monkeypatch):
    monkeypatch.setattr(api, "reuse", lambda text: pytest.fail("não cola nada"))
    assert api.retry_paste("999")["ok"] is False


def test_retry_paste_nao_cria_correcao(api, tmp_path, monkeypatch):
    _seed(
        tmp_path,
        [
            {
                "id": "1",
                "transcription": "cru",
                "final_text": "Final.",
                "timestamp": 1.0,
                "delivery": {"state": "failed", "attempts": 1, "at": 1.0},
            }
        ],
    )
    monkeypatch.setattr(api, "reuse", lambda text: {"ok": True, "mode": "pasted"})
    api.list_history()
    api.retry_paste("1")
    saved = json.loads((tmp_path / "metadata.jsonl").read_text(encoding="utf-8").strip())
    assert "ground_truth" not in saved  # exibir/recuperar nunca vira rótulo de treino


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


def test_status_nao_promete_offline_com_o_polimento_na_nuvem(api, monkeypatch):
    # Visto no ensaio: "offline" e "Nada é enviado para a nuvem" com o OpenRouter ligado.
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    ipc.write_app_lock()
    ipc.write_status(ipc.AGUARDANDO)
    s = api.get_status()
    assert s["label"] == "offline"
    assert s["privacy"] == "Armazenado localmente. Nada é enviado para a nuvem."

    settings.save_settings({"polish_enabled": True})  # padrão: OpenRouter
    s = api.get_status()
    assert s["label"] == "online"
    assert "OpenRouter" in s["privacy"] and "Nada é enviado" not in s["privacy"]

    settings.save_settings({"polish_provider": "embedded"})  # offline de novo
    s = api.get_status()
    assert (s["label"], s["privacy"]) == (
        "offline",
        "Armazenado localmente. Nada é enviado para a nuvem.",
    )


def test_status_traz_carimbo_das_preferencias(api):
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
