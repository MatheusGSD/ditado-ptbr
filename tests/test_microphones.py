"""Microfone escolhido pelo nome, aberto pelo índice do momento (``microphones``)."""

from wisprflow import microphones

# Como o PortAudio lista no Windows (query): o mesmo microfone uma vez por API de áudio, o
# MME cortando o nome em 31 caracteres (com espaço no fim), saídas misturadas e entradas
# que não abrem a 16 kHz (WASAPI, WDM-KS).
ARRAY = "Microphone Array (Intel® Smart Sound Technology for Digital Microphones)"
DEVICES = [
    {"name": "Mapeador de som da Microsoft - Input", "max_input_channels": 2, "usable": True},
    {"name": "Microphone Array (Intel® Smart ", "max_input_channels": 4, "usable": True},
    {"name": "Alto-falante (Realtek)", "max_input_channels": 0, "usable": False},
    {"name": "Microfone (Realtek HD Audio Mic input)", "max_input_channels": 2, "usable": False},
    {"name": ARRAY, "max_input_channels": 4, "usable": False},  # WASAPI: recusa 16 kHz
    {"name": ARRAY, "max_input_channels": 4, "usable": True},  # DirectSound
    {"name": "Headset USB", "max_input_channels": 1, "usable": True},
]


def test_auto_detectar_abre_o_padrao_do_sistema():
    assert microphones.resolve(None, DEVICES) is None
    assert microphones.missing(None, DEVICES) == ""


def test_nome_abre_o_primeiro_utilizavel_com_ele():
    assert microphones.resolve(ARRAY, DEVICES) == 5  # o DirectSound: o WASAPI não abre
    assert microphones.resolve("Headset USB", DEVICES) == 6
    assert microphones.resolve("Microphone Array (Intel® Smart ", DEVICES) == 1  # nome cortado
    assert microphones.resolve("Alto-falante (Realtek)", DEVICES) is None  # saída não conta


def test_renumerar_a_lista_nao_troca_o_microfone():
    # O problema do índice: tirar um dispositivo da frente renumera todos os outros.
    sem_o_mapeador = DEVICES[1:]
    assert sem_o_mapeador[microphones.resolve("Headset USB", sem_o_mapeador)]["name"] == (
        "Headset USB"
    )


def test_microfone_que_sumiu_usa_o_padrao_e_e_nomeado():
    sem_headset = DEVICES[:6]
    assert microphones.resolve("Headset USB", sem_headset) is None
    assert microphones.missing("Headset USB", sem_headset) == "Headset USB"


def test_indice_de_versoes_anteriores_ainda_vale():
    assert microphones.resolve(6, DEVICES) == 6
    assert microphones.missing(6, DEVICES) == ""
    assert microphones.resolve(99, DEVICES) is None  # fora da lista
    assert microphones.resolve(2, DEVICES) is None  # virou uma saída
    assert microphones.resolve(4, DEVICES) is None  # a cópia WASAPI, que não abre
    assert microphones.missing(99, DEVICES) == "#99"


def test_opcoes_da_janela_listam_cada_nome_utilizavel_uma_vez():
    o = microphones.options(None, DEVICES)
    assert o["names"] == [
        "Mapeador de som da Microsoft - Input",
        "Microphone Array (Intel® Smart ",
        ARRAY,
        "Headset USB",
    ]
    assert (o["selected"], o["missing"]) == ("", "")


def test_opcoes_da_janela_marcam_o_escolhido_ou_o_que_sumiu():
    assert microphones.options(ARRAY, DEVICES)["selected"] == ARRAY
    assert microphones.options(6, DEVICES)["selected"] == "Headset USB"  # índice legado
    o = microphones.options("Yeti Nano", DEVICES)
    assert (o["selected"], o["missing"]) == ("", "Yeti Nano")


def test_lista_sem_a_checagem_vale_toda_entrada():
    # dispositivos que não passaram por query() (sem "usable"): conta toda entrada
    devs = [{"name": "A", "max_input_channels": 1}, {"name": "B", "max_input_channels": 0}]
    assert microphones.resolve("A", devs) == 0
    assert microphones.options(None, devs)["names"] == ["A"]


def test_sem_lista_de_dispositivos_nada_quebra():
    assert microphones.resolve("Headset USB", []) is None
    assert microphones.options("Headset USB", []) == {
        "names": [],
        "selected": "",
        "missing": "Headset USB",
    }
