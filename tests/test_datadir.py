"""Arquivos do app no diretório de dados (``wisprflow.datadir``) — disco real em tmp_path."""

import json
import os
import threading

import pytest

from wisprflow import config, datadir
from wisprflow.datadir import DataDir, read_json, write_json

# --- locais ----------------------------------------------------------------------------


def test_nomes_no_disco_nao_mudam(tmp_path):
    # Os nomes são o contrato com o dataset que o usuário já tem: renomear perde dados.
    files = DataDir(tmp_path)
    assert {name: path.relative_to(tmp_path).as_posix() for name, path in vars(files).items()} == {
        "root": ".",
        "settings_file": "settings.json",
        "settings_lock": "settings.lock",
        "runtime_file": "runtime.json",
        "status_file": "status.json",
        "window_lock": "window.lock",
        "window_cmd_file": "window_cmd.json",
        "app_lock": "app.lock",
        "dictionary_file": "dictionary.json",
        "dismissed_file": "dictionary_dismissed.json",
        "snippets_file": "snippets.json",
        "metadata_file": "metadata.jsonl",
        "metadata_lock": "metadata.lock",
        "audio_dir": "audio",
        "eval_dir": "eval",
        "adapter_dir": "adapter",
        "sentences_file": "sentences_queue.json",
    }


def test_sem_raiz_usa_o_data_dir_do_momento(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    assert DataDir().root == tmp_path
    assert DataDir().dictionary_file == tmp_path / "dictionary.json"


def test_montar_nao_cria_nada(tmp_path):
    DataDir(tmp_path / "novo")
    assert not (tmp_path / "novo").exists()


# --- leitura tolerante -----------------------------------------------------------------


def test_ausente_devolve_o_vazio_do_tipo(tmp_path):
    assert read_json(tmp_path / "x.json") == {}
    assert read_json(tmp_path / "x.json", list) == []


@pytest.mark.parametrize(
    "raw",
    [b"{ nao e json", b'{"a": 1', b"\xff\xfe\x00lixo", b""],
    ids=["json-invalido", "truncado", "utf8-invalido", "vazio"],
)
def test_ilegivel_devolve_o_vazio_do_tipo(tmp_path, raw):
    path = tmp_path / "x.json"
    path.write_bytes(raw)
    assert read_json(path) == {}
    assert read_json(path, list) == []


def test_tipo_errado_na_raiz_devolve_o_vazio_do_tipo(tmp_path):
    path = tmp_path / "x.json"
    path.write_text('[{"from": "a", "to": "b"}]', encoding="utf-8")
    assert read_json(path) == {}
    assert read_json(path, list) == [{"from": "a", "to": "b"}]


def test_pasta_no_lugar_do_arquivo_devolve_o_vazio(tmp_path):
    (tmp_path / "x.json").mkdir()
    assert read_json(tmp_path / "x.json", list) == []


def test_leitura_presa_por_instantes_le_o_conteudo(tmp_path, monkeypatch):
    path = tmp_path / "x.json"
    path.write_text('{"hotkey": "right alt"}', encoding="utf-8")
    real_open, calls = open, []

    def troca_em_andamento(*args, **kwargs):  # o outro processo faz os.replace agora
        calls.append(args[0])
        if len(calls) < 3:
            raise PermissionError(13, "arquivo em uso")
        return real_open(*args, **kwargs)

    monkeypatch.setattr(datadir, "open", troca_em_andamento, raising=False)
    monkeypatch.setattr(datadir, "_READ_BACKOFF_S", 0)
    assert read_json(path) == {"hotkey": "right alt"}  # não cai no padrão
    assert len(calls) == 3


def test_leitura_presa_de_vez_devolve_o_vazio(tmp_path, monkeypatch):
    def sempre_preso(*args, **kwargs):
        raise PermissionError(13, "arquivo em uso")

    monkeypatch.setattr(datadir, "open", sempre_preso, raising=False)
    monkeypatch.setattr(datadir, "_READ_BACKOFF_S", 0)
    assert read_json(tmp_path / "x.json", list) == []


# --- gravação atômica ------------------------------------------------------------------


def test_grava_e_rele_em_utf8_legivel(tmp_path):
    path = tmp_path / "sub" / "pasta" / "x.json"  # cria as pastas que faltarem
    write_json(path, {"termo": "programação", "n": [1, 2]})
    assert read_json(path) == {"termo": "programação", "n": [1, 2]}
    text = path.read_text(encoding="utf-8")
    assert "programação" in text  # acentos legíveis, como o usuário edita à mão
    assert '\n  "termo"' in text  # indent=2
    assert list(path.parent.glob("*.tmp")) == []


def test_troca_presa_por_instantes_passa_na_nova_tentativa(tmp_path, monkeypatch):
    path = tmp_path / "x.json"
    real_replace, calls = os.replace, []

    def ocupado(src, dst):  # leitor/OneDrive/antivírus segurando o destino por instantes
        calls.append(dst)
        if len(calls) < 3:
            raise PermissionError(13, "arquivo em uso")
        real_replace(src, dst)

    monkeypatch.setattr(datadir.os, "replace", ocupado)
    monkeypatch.setattr(datadir, "_REPLACE_BACKOFF_S", 0)
    write_json(path, ["novo"])
    assert len(calls) == 3
    assert read_json(path, list) == ["novo"]
    assert list(tmp_path.glob("*.tmp")) == []


def test_destino_preso_de_vez_levanta_e_mantem_o_anterior(tmp_path, monkeypatch):
    path = tmp_path / "x.json"
    write_json(path, ["antigo"])

    def preso(src, dst):
        raise PermissionError(13, "arquivo em uso")

    monkeypatch.setattr(datadir.os, "replace", preso)
    monkeypatch.setattr(datadir, "_REPLACE_BACKOFF_S", 0)
    with pytest.raises(PermissionError):
        write_json(path, ["novo"])
    monkeypatch.undo()
    assert read_json(path, list) == ["antigo"]
    assert list(tmp_path.glob("*.tmp")) == []


def test_dado_nao_serializavel_levanta_e_mantem_o_anterior(tmp_path):
    path = tmp_path / "x.json"
    write_json(path, {"a": 1})
    with pytest.raises(TypeError):
        write_json(path, {"a": object()})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}
    assert list(tmp_path.glob("*.tmp")) == []


def test_gravacoes_simultaneas_enquanto_alguem_le(tmp_path):
    # O caso do dictionary.json: a janela grava (chamadas da ponte JS podem vir em threads
    # diferentes) enquanto a bandeja lê a cada ditado. Com o temporário de nome fixo e
    # sem nova tentativa, as gravações colidiam no .tmp e falhavam com PermissionError.
    path = tmp_path / "dictionary.json"
    write_json(path, [])
    errors, stop = [], threading.Event()

    def janela(tag):
        for i in range(40):
            try:
                write_json(path, [{"from": f"{tag}{i}", "to": "x"}])
            except OSError as exc:
                errors.append(exc)

    def bandeja():
        while not stop.is_set():
            read_json(path, list)
            stop.wait(0.001)

    leitor = threading.Thread(target=bandeja)
    gravadores = [threading.Thread(target=janela, args=(tag,)) for tag in "ab"]
    leitor.start()
    for t in gravadores:
        t.start()
    for t in gravadores:
        t.join()
    stop.set()
    leitor.join()

    assert errors == []
    assert read_json(path, list) in ([{"from": "a39", "to": "x"}], [{"from": "b39", "to": "x"}])
    assert list(tmp_path.glob("*.tmp")) == []
