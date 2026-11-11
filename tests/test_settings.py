"""Testes do store de preferências e da validação de hotkey — só lógica pura.

Seguem a convenção do repo: nada de modelo, áudio ou GUI. A fixture ``data_dir``
(conftest) aponta o diretório de dados para uma pasta temporária — todos os arquivos.
A interface é a superfície de teste: ``load_settings``/``save_settings``/
``without_secrets``/``defaults``/``effective_device`` — o esquema por trás não.
"""

import dataclasses
import json
import multiprocessing as mp

import pytest

import _storage_workers as workers
from wisprflow import particles, polish, polish_local, settings, vad
from wisprflow.platform import hotkey

# Escolhas do polimento: "" = o padrão do provedor (resolvido pelo polish.CATALOG).
POLISH_TEXT = (
    "polish_provider",
    "openrouter_model",
    "openrouter_api_key",
    "local_endpoint",
    "local_model",
    "embedded_model",
)


def _arquivo(data_dir):
    return json.loads((data_dir / "settings.json").read_text(encoding="utf-8"))


def _grava(data_dir, conteudo):
    (data_dir / "settings.json").write_text(json.dumps(conteudo), encoding="utf-8")


# --- padrões: declarados uma vez, referenciando o dono ---------------------------------


def test_defaults_quando_sem_arquivo(data_dir):
    cfg = settings.load_settings()
    assert cfg == settings.defaults()
    assert cfg["device"] == "auto"
    assert cfg["microphone"] is None  # auto-detectar
    assert cfg["autostart"] is None  # ainda não definido pelo usuário
    assert cfg["polish_enabled"] is False  # offline por padrão
    assert cfg["live_preview"] is True  # prévia ligada por padrão
    assert cfg["orb_enabled"] is True  # widget flutuante ligado por padrão
    assert cfg["orb_x"] is None and cfg["orb_y"] is None  # posição = centro-inferior


def test_padroes_do_vad_sao_os_do_vad(data_dir):
    cfg = settings.load_settings()
    assert cfg["vad_threshold"] == vad.DEFAULT_THRESHOLD
    assert cfg["vad_min_silence_ms"] == vad.DEFAULT_MIN_SILENCE_MS
    assert cfg["vad_min_speech_ms"] == vad.DEFAULT_MIN_SPEECH_MS


def test_padroes_do_indicador_sao_os_do_particles(data_dir):
    cfg = settings.load_settings()
    assert cfg["indicator_style"] == particles.DEFAULT_STYLE
    assert cfg["indicator_tone"] == particles.DEFAULT_TONE
    assert cfg["indicator_dot_size"] == particles.DEFAULT_DOT_SIZE
    assert cfg["indicator_dot_count"] == particles.DEFAULT_DOT_COUNT
    assert cfg["indicator_voice"] == particles.DEFAULT_VOICE
    assert cfg["indicator_gravity"] == particles.DEFAULT_GRAVITY
    assert particles.Appearance.from_settings(cfg) == particles.Appearance()


def test_padroes_do_polimento_sao_os_do_catalogo(data_dir):
    cfg = settings.load_settings()
    assert {key: cfg[key] for key in POLISH_TEXT} == dict.fromkeys(POLISH_TEXT, "")
    assert polish.current(cfg).id == polish.DEFAULT_PROVIDER
    assert polish.current(cfg, provider_id="openrouter").model == polish.DEFAULT_MODEL
    local = polish.current(cfg, provider_id="local")
    assert (local.endpoint, local.model) == (
        polish.DEFAULT_LOCAL_ENDPOINT,
        polish.DEFAULT_LOCAL_MODEL,
    )
    embedded = polish.current(cfg, provider_id="embedded")
    assert embedded.model == polish_local.DEFAULT_EMBEDDED_MODEL


def test_todo_padrao_passa_na_propria_checagem(data_dir):
    _grava(data_dir, settings.defaults())
    assert settings.load_settings() == settings.defaults()
    settings.save_settings(settings.defaults())  # gravar os padrões não levanta…
    assert _arquivo(data_dir) == {}  # …nem deixa nada no arquivo


# --- gravar e reler ---------------------------------------------------------------------


def test_save_load_round_trip(data_dir):
    settings.save_settings({"hotkey": "f9", "device": "cpu"})
    cfg = settings.load_settings()
    assert cfg["hotkey"] == "f9"
    assert cfg["device"] == "cpu"
    # chaves não tocadas mantêm o padrão
    assert cfg["microphone"] is None


def test_polish_round_trip(data_dir):
    settings.save_settings(
        {"polish_enabled": True, "polish_provider": "local", "openrouter_api_key": "k"}
    )
    cfg = settings.load_settings()
    assert cfg["polish_enabled"] is True
    assert cfg["polish_provider"] == "local"
    assert cfg["openrouter_api_key"] == "k"


def test_orb_e_vad_round_trip(data_dir):
    settings.save_settings({"orb_x": -120, "orb_y": 340, "vad_min_silence_ms": 900})
    cfg = settings.load_settings()
    assert (cfg["orb_x"], cfg["orb_y"]) == (-120, 340)  # monitor à esquerda: negativo vale
    assert cfg["vad_min_silence_ms"] == 900


def test_indicador_round_trip(data_dir):
    escolha = {
        "indicator_style": "membrana",
        "indicator_tone": "viva",
        "indicator_dot_size": 1.5,
        "indicator_dot_count": 24,
        "indicator_voice": 0,  # 0 = os pontos não reagem à voz (limite vale)
        "indicator_gravity": 0.4,
    }
    settings.save_settings(escolha)
    cfg = settings.load_settings()
    assert {key: cfg[key] for key in escolha} == {**escolha, "indicator_voice": 0.0}
    assert isinstance(cfg["indicator_voice"], float)  # inteiro vira decimal
    assert particles.Appearance.from_settings(cfg).style == "membrana"


def test_indicador_no_padrao_nao_vai_para_o_arquivo(data_dir):
    # A janela grava o grupo inteiro ("Restaurar padrão"); inteiro igual ao padrão decimal
    # também conta como padrão.
    settings.save_settings({"indicator_style": "orb", "indicator_voice": 1.5})
    settings.save_settings(
        {
            "indicator_style": particles.DEFAULT_STYLE,
            "indicator_tone": particles.DEFAULT_TONE,
            "indicator_dot_size": particles.DEFAULT_DOT_SIZE,
            "indicator_dot_count": particles.DEFAULT_DOT_COUNT,
            "indicator_voice": 1,
            "indicator_gravity": particles.DEFAULT_GRAVITY,
        }
    )
    assert _arquivo(data_dir) == {}


def test_live_preview_round_trip(data_dir):
    settings.save_settings({"live_preview": False})
    assert settings.load_settings()["live_preview"] is False


def test_microfone_e_autostart_round_trip(data_dir):
    settings.save_settings({"microphone": 0, "autostart": False})
    cfg = settings.load_settings()
    assert cfg["microphone"] == 0  # índice 0 é um microfone, não "auto"
    assert cfg["autostart"] is False  # escolha feita, diferente de None
    settings.save_settings({"microphone": None})  # volta ao auto-detectar
    assert settings.load_settings()["microphone"] is None


def test_microfone_pelo_nome(data_dir):
    # O índice muda entre execuções; o nome fica como veio (o MME corta com espaço no fim).
    nome = "Microphone Array (Intel® Smart "
    assert settings.save_settings({"microphone": nome})["microphone"] == nome
    assert settings.load_settings()["microphone"] == nome


def test_gravar_normaliza(data_dir):
    out = settings.save_settings(
        {
            "device": " CPU ",
            "polish_provider": "Local ",
            "openrouter_model": "  vendor/x  ",
            "openrouter_api_key": " sk-ui ",
            "vad_threshold": 1,
            "local_model": None,  # vazio = o padrão do provedor
        }
    )
    assert out["device"] == "cpu"
    assert out["polish_provider"] == "local"
    assert out["openrouter_model"] == "vendor/x"
    assert out["openrouter_api_key"] == "sk-ui"
    assert out["vad_threshold"] == 1.0 and isinstance(out["vad_threshold"], float)
    assert out["local_model"] == ""
    assert settings.load_settings() == out


def test_save_ignora_chaves_desconhecidas(data_dir):
    out = settings.save_settings({"lixo": 123, "device": "xpu"})
    assert "lixo" not in out
    assert out["device"] == "xpu"
    assert "lixo" not in settings.load_settings()
    assert "lixo" not in _arquivo(data_dir)


# --- valor inválido: na gravação rejeita tudo; na leitura vale o padrão ------------------


@pytest.mark.parametrize(
    ("key", "valor"),
    [
        ("device", "banana"),
        ("hotkey", ""),
        ("hotkey", 5),
        ("microphone", "   "),
        ("microphone", 1.5),
        ("microphone", -1),
        ("microphone", True),
        ("autostart", "sim"),
        ("live_preview", 1),
        ("orb_enabled", None),
        ("orb_x", 1.5),
        ("indicator_style", "estrelas"),
        ("indicator_style", None),
        ("indicator_tone", 3),
        ("indicator_dot_size", 0.3),
        ("indicator_dot_size", 1.6),
        ("indicator_dot_size", "1"),
        ("indicator_dot_size", True),
        ("indicator_dot_size", float("nan")),
        ("indicator_dot_count", 23),
        ("indicator_dot_count", 201),
        ("indicator_dot_count", 50.5),
        ("indicator_dot_count", False),
        ("indicator_voice", -0.1),
        ("indicator_voice", float("inf")),
        ("indicator_gravity", 0.3),
        ("indicator_gravity", 2.1),
        ("vad_threshold", 0),
        ("vad_threshold", 1.5),
        ("vad_threshold", float("nan")),
        ("vad_threshold", True),
        ("vad_min_silence_ms", 0),
        ("vad_min_speech_ms", "250"),
        ("polish_enabled", "true"),
        ("polish_provider", "foo"),
        ("openrouter_model", 3),
        ("local_endpoint", ["http://x"]),
        ("local_endpoint", "isso não é url"),
        ("local_endpoint", "localhost:11434"),
        ("local_endpoint", "ftp://servidor/v1"),
        ("local_endpoint", "http://"),
        ("openrouter_api_key", 42),
    ],
)
def test_valor_invalido_rejeita_a_gravacao_inteira(data_dir, key, valor):
    settings.save_settings({"hotkey": "f9"})
    antes = (data_dir / "settings.json").read_bytes()
    with pytest.raises(settings.InvalidPreference) as exc:
        settings.save_settings({"orb_y": 7, key: valor})
    assert exc.value.key == key
    assert isinstance(exc.value, ValueError)
    assert f"'{key}'" in str(exc.value)  # a mensagem nomeia a chave
    assert (data_dir / "settings.json").read_bytes() == antes  # nada gravado, nem o orb_y


def test_mensagem_diz_o_que_vale(data_dir):
    with pytest.raises(settings.InvalidPreference) as exc:
        settings.save_settings({"device": "banana"})
    assert str(exc.value) == (
        "Valor inválido para 'device': use auto, cpu, xpu, cuda ou mps (recebido: 'banana')."
    )
    with pytest.raises(settings.InvalidPreference) as exc:
        settings.save_settings({"polish_provider": "foo"})
    assert "use embedded, local, openrouter ou anthropic" in str(exc.value)


def test_mensagem_das_faixas_do_indicador(data_dir):
    with pytest.raises(settings.InvalidPreference) as exc:
        settings.save_settings({"indicator_dot_size": 3})
    assert "precisa ser um número de 0,4 a 1,5" in str(exc.value)
    with pytest.raises(settings.InvalidPreference) as exc:
        settings.save_settings({"indicator_dot_count": 500})
    assert "precisa ser um número inteiro de 24 a 200" in str(exc.value)
    with pytest.raises(settings.InvalidPreference) as exc:
        settings.save_settings({"indicator_style": "estrelas"})
    assert "use gravidade, orbitas, membrana ou orb" in str(exc.value)


def test_endereco_do_servidor_local(data_dir):
    # Visto no ensaio: "isso não é url" era aceito e o polimento só falhava ao ditar.
    for url in ("http://192.168.0.5:8080/v1/chat/completions", "https://llm.casa/v1"):
        assert settings.save_settings({"local_endpoint": url})["local_endpoint"] == url
    assert settings.save_settings({"local_endpoint": "  "})["local_endpoint"] == ""  # padrão
    with pytest.raises(settings.InvalidPreference) as exc:
        settings.save_settings({"local_endpoint": "isso não é url"})
    assert "http:// ou https://" in str(exc.value)


def test_mensagem_de_segredo_nao_mostra_o_valor(data_dir):
    with pytest.raises(settings.InvalidPreference) as exc:
        settings.save_settings({"openrouter_api_key": ["sk-vazada"]})
    assert "sk-vazada" not in str(exc.value)


def test_valor_gravado_invalido_vale_o_padrao(data_dir):
    # Arquivo editado à mão ou gravado por outra versão do app.
    _grava(
        data_dir,
        {
            "hotkey": "f9",
            "device": "banana",
            "vad_threshold": "0.6",
            "microphone": -3,
            "polish_provider": "foo",
            "live_preview": "não",
            "indicator_style": "estrelas",
            "indicator_dot_size": 9,
            "indicator_dot_count": "120",
            "lixo": 1,
        },
    )
    assert settings.load_settings() == {**settings.defaults(), "hotkey": "f9"}


def test_valor_que_esta_versao_nao_entende_fica_no_arquivo(data_dir):
    # Ex.: uma versão mais nova gravou um provedor que esta não conhece; a bandeja desta
    # versão, ao gravar a posição do orb, não apaga a escolha (para ela, vale o padrão).
    _grava(data_dir, {"polish_provider": "novo", "lixo": 1})
    out = settings.save_settings({"orb_x": 10})
    assert _arquivo(data_dir) == {"polish_provider": "novo", "orb_x": 10}  # chave desconhecida sai
    assert out["polish_provider"] == ""
    assert settings.load_settings()["polish_provider"] == ""


def test_load_tolera_json_corrompido(data_dir):
    (data_dir / "settings.json").write_text("{ não é json", encoding="utf-8")
    assert settings.load_settings() == settings.defaults()


# --- segredos -----------------------------------------------------------------------------


def test_without_secrets_tira_as_chaves_de_api(data_dir):
    settings.save_settings(
        {"openrouter_api_key": "sk-x", "anthropic_api_key": "sk-ant-x", "device": "cpu"}
    )
    cfg = settings.without_secrets(settings.load_settings())
    assert "openrouter_api_key" not in cfg and "anthropic_api_key" not in cfg
    assert cfg["device"] == "cpu"
    assert set(cfg) == set(settings.defaults()) - {"openrouter_api_key", "anthropic_api_key"}
    assert settings.without_secrets({"openrouter_api_key": "", "hotkey": "f9"}) == {"hotkey": "f9"}


def test_effective_device(data_dir):
    assert settings.effective_device() is None  # "auto" → None (deixa get_device decidir)
    settings.save_settings({"device": "cuda"})
    assert settings.effective_device() == "cuda"


def test_is_valid_hotkey():
    assert hotkey.is_valid_hotkey("right ctrl")
    assert hotkey.is_valid_hotkey("RIGHT CTRL")  # normaliza caixa/espaços
    assert hotkey.is_valid_hotkey("f9")
    assert hotkey.is_valid_hotkey("a")  # caractere único
    assert hotkey.is_valid_hotkey("ctrl + shift")  # combinação de modificadores
    assert not hotkey.is_valid_hotkey("ctrl + a")  # combo só com modificadores ('a' não é)
    assert not hotkey.is_valid_hotkey("")
    assert not hotkey.is_valid_hotkey("ab")  # mais de um caractere e fora do mapa


# --- A4: só o que difere do padrão fica no arquivo; lock entre bandeja e janela ---


def test_arquivo_guarda_so_o_que_difere_do_padrao(data_dir):
    out = settings.save_settings({"polish_enabled": True, "device": "auto"})
    assert _arquivo(data_dir) == {"polish_enabled": True}
    assert out == {**settings.defaults(), "polish_enabled": True}  # devolve o efetivo


def test_valor_da_epoca_nao_congela_o_padrao(data_dir, monkeypatch):
    # Arquivo antigo gravava todas as chaves — inclusive o provedor e os modelos padrão
    # da época, por extenso: um padrão novo nunca chegava ao usuário.
    antigo = {
        **settings.defaults(),
        "polish_provider": polish.DEFAULT_PROVIDER,
        "openrouter_model": polish.DEFAULT_MODEL,
        "local_endpoint": polish.DEFAULT_LOCAL_ENDPOINT,
        "local_model": polish.DEFAULT_LOCAL_MODEL,
        "embedded_model": polish_local.DEFAULT_EMBEDDED_MODEL,
        "hotkey": "f9",
    }
    _grava(data_dir, antigo)
    settings.save_settings({"orb_x": 10})  # qualquer gravação limpa os valores padrão
    assert _arquivo(data_dir) == {"hotkey": "f9", "orb_x": 10}
    novo = dataclasses.replace(polish.CATALOG["openrouter"], default_model="vendor/modelo-novo")
    monkeypatch.setitem(polish.CATALOG, "openrouter", novo)
    assert polish.current(settings.load_settings()).model == "vendor/modelo-novo"


def test_escolher_o_padrao_do_catalogo_nao_o_congela(data_dir):
    settings.save_settings(
        {
            "polish_provider": polish.DEFAULT_PROVIDER,
            "openrouter_model": polish.DEFAULT_MODEL,
            "local_endpoint": polish.DEFAULT_LOCAL_ENDPOINT,
            "local_model": polish.DEFAULT_LOCAL_MODEL,
            "embedded_model": polish_local.DEFAULT_EMBEDDED_MODEL,
        }
    )
    assert _arquivo(data_dir) == {}


def test_voltar_ao_padrao_tira_a_chave_do_arquivo(data_dir):
    settings.save_settings({"live_preview": False})
    settings.save_settings({"live_preview": True})
    assert _arquivo(data_dir) == {}


def test_arquivo_preso_nao_apaga_as_outras_escolhas(data_dir, monkeypatch):
    settings.save_settings({"hotkey": "f9"})

    def preso(*a, **k):
        raise PermissionError("em uso por outro programa")

    with monkeypatch.context() as m:
        m.setattr(settings, "_read_for_update", preso)
        with pytest.raises(PermissionError):
            settings.save_settings({"orb_x": 10})
    assert settings.load_settings()["hotkey"] == "f9"


def test_dois_processos_gravando_nao_perdem_mudancas(data_dir):
    ctx = mp.get_context("spawn")
    procs = [
        ctx.Process(target=workers.save_settings_many, args=(str(data_dir), key, 60))
        for key in ("orb_x", "orb_y")
    ]
    for proc in procs:
        proc.start()
    for proc in procs:
        proc.join(120)
    assert [proc.exitcode for proc in procs] == [0, 0]
    cfg = settings.load_settings()
    assert (cfg["orb_x"], cfg["orb_y"]) == (60, 60)  # nenhuma gravação apagou a outra
