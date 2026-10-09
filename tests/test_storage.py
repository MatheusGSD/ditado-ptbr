"""Histórico coordenado (``wisprflow.storage``) — arquivos em tmp_path, sem modelo/microfone.

A primeira parte testa as regras num processo só; a segunda roda processos de verdade
(``spawn``) disputando o mesmo dataset, como a bandeja e a janela fazem.
"""

import json
import multiprocessing as mp
import os
import re
import time

import numpy as np
import pytest

import _storage_workers as workers
from wisprflow import datadir, storage

AUDIO = np.zeros(160, dtype=np.float32)
CTX = mp.get_context("spawn")


def _write(path, lines, newline="\n"):
    path.write_bytes("".join(line + newline for line in lines).encode("utf-8"))


def _ids(store):
    return [e["id"] for e in store.snapshot().entries]


def _wavs(data_dir):
    return {p.name for p in (data_dir / "audio").glob("*.wav")}


# --- regras, num processo -------------------------------------------------------------


def test_append_grava_linha_e_wav_com_id_novo(tmp_path):
    store = storage.HistoryStore(tmp_path)
    eid = store.append({"transcription": "oi", "source": "free"}, audio=AUDIO)

    assert re.fullmatch(r"\d{13}-[0-9a-f]{8}", eid)
    assert store.snapshot().entries == [
        {"transcription": "oi", "source": "free", "id": eid, "audio": f"audio/{eid}.wav"}
    ]
    assert _wavs(tmp_path) == {f"{eid}.wav"}


def test_wav_existente_nunca_e_sobrescrito(tmp_path):
    (tmp_path / "audio").mkdir()
    (tmp_path / "audio" / "x.wav").write_bytes(b"original")
    store = storage.HistoryStore(tmp_path)

    with pytest.raises(storage.StorageError, match="já existe"):
        store.append({"id": "x", "transcription": "novo"}, audio=AUDIO)
    assert (tmp_path / "audio" / "x.wav").read_bytes() == b"original"
    assert store.snapshot().entries == []


def test_edicao_nao_regrava_retrato_antigo(tmp_path):
    janela, bandeja = storage.HistoryStore(tmp_path), storage.HistoryStore(tmp_path)
    alvo = bandeja.append({"transcription": "antigo"})
    retrato = janela.snapshot()  # a janela lê...
    novo = bandeja.append({"transcription": "novo"})  # ...a bandeja grava no meio...
    janela.update(alvo, {"ground_truth": "corrigido"})  # ...e a edição relê sob o lock

    entries = {e["id"]: e for e in janela.snapshot().entries}
    assert len(retrato.entries) == 1
    assert entries[alvo]["ground_truth"] == "corrigido"
    assert novo in entries


def test_linhas_nao_alteradas_saem_byte_a_byte_iguais(tmp_path):
    meta = tmp_path / "metadata.jsonl"
    primeira = '{"id": "1",  "transcription": "espaços  extras"}'
    _write(meta, [primeira, '{"id": "2", "transcription": "b"}'], newline="\r\n")

    storage.HistoryStore(tmp_path).update("2", {"ground_truth": "B"})

    lines = meta.read_bytes().split(b"\r\n")  # CRLF do modo texto do Windows mantido
    assert lines[0] == primeira.encode("utf-8")
    assert json.loads(lines[1]) == {"id": "2", "transcription": "b", "ground_truth": "B"}
    assert lines[2] == b""


def test_linha_ilegivel_nao_trunca_o_resto(tmp_path):
    meta = tmp_path / "metadata.jsonl"
    quebrada = '{"id": "2", "transc'
    _write(meta, ['{"id": "1", "t": "a"}', quebrada, '{"id": "3", "t": "c"}'])
    store = storage.HistoryStore(tmp_path)

    snap = store.snapshot()
    assert [e["id"] for e in snap.entries] == ["1", "3"]  # a leitura antiga parava na 2
    assert snap.invalid == [storage.InvalidLine(2, quebrada)]
    store.update("3", {"ground_truth": "C"})
    store.delete("1")
    assert meta.read_text(encoding="utf-8").splitlines()[0] == quebrada  # verbatim
    assert _ids(store) == ["3"]


def test_append_apos_gravacao_interrompida_nao_gruda_linhas(tmp_path):
    (tmp_path / "metadata.jsonl").write_bytes(b'{"id": "1", "t": "a"}\n{"id": "2", "tra')
    store = storage.HistoryStore(tmp_path)

    eid = store.append({"transcription": "novo"})

    snap = store.snapshot()
    assert [e["id"] for e in snap.entries] == ["1", eid]
    assert [line.lineno for line in snap.invalid] == [2]


def test_falha_ao_regravar_preserva_original_e_limpa_temporario(tmp_path, monkeypatch):
    store = storage.HistoryStore(tmp_path)
    eid = store.append({"transcription": "a"})
    before = (tmp_path / "metadata.jsonl").read_bytes()

    def disco_cheio(src, dst):
        raise OSError("disco cheio")

    monkeypatch.setattr(storage.os, "replace", disco_cheio)
    with pytest.raises(storage.StorageError, match="disco cheio"):
        store.update(eid, {"ground_truth": "b"})
    assert (tmp_path / "metadata.jsonl").read_bytes() == before
    assert list(tmp_path.glob("*.tmp")) == []


def test_troca_bloqueada_por_instantes_passa_na_nova_tentativa(tmp_path, monkeypatch):
    store = storage.HistoryStore(tmp_path)
    eid = store.append({"transcription": "a"})
    real_replace, calls = os.replace, []

    def ocupado(src, dst):  # OneDrive/antivírus segurando o arquivo por instantes
        calls.append(dst)
        if len(calls) < 3:
            raise PermissionError(13, "arquivo em uso")
        real_replace(src, dst)

    monkeypatch.setattr(storage.os, "replace", ocupado)
    monkeypatch.setattr(datadir, "_REPLACE_BACKOFF_S", 0)
    store.update(eid, {"ground_truth": "b"})

    assert len(calls) == 3
    assert store.snapshot().entries[0]["ground_truth"] == "b"


def test_excluir_remove_so_o_wav_da_entrada(tmp_path):
    store = storage.HistoryStore(tmp_path)
    a = store.append({"transcription": "a"}, audio=AUDIO)
    b = store.append({"transcription": "b"}, audio=AUDIO)

    assert store.delete(a)["id"] == a
    assert _wavs(tmp_path) == {f"{b}.wav"}
    assert _ids(store) == [b]
    with pytest.raises(storage.EntryNotFound):
        store.delete(a)


def test_excluir_nunca_apaga_arquivo_fora_do_dataset(tmp_path):
    fora = tmp_path / "fora.wav"
    fora.write_bytes(b"x")
    store = storage.HistoryStore(tmp_path / "dataset")
    eid = store.append({"transcription": "a", "audio": "../fora.wav"})

    store.delete(eid)
    assert fora.exists()
    assert store.audio_path({"audio": "../fora.wav"}) is None


def test_apagar_tudo_leva_linhas_ilegiveis_e_audios_orfaos(tmp_path):
    store = storage.HistoryStore(tmp_path)
    store.append({"transcription": "a"}, audio=AUDIO)
    with open(tmp_path / "metadata.jsonl", "a", encoding="utf-8") as f:
        f.write("{ilegível\n")
    (tmp_path / "audio" / "orfao.wav").write_bytes(b"x")

    assert store.delete_all() == {"entries": 1, "invalid_lines": 1, "audio": 2}
    assert not (tmp_path / "metadata.jsonl").exists()
    assert _wavs(tmp_path) == set()
    store.append({"transcription": "depois"})  # continua funcionando
    assert len(store.snapshot().entries) == 1


def test_ids_no_mesmo_milissegundo_nao_colidem(tmp_path, monkeypatch):
    monkeypatch.setattr(storage.time, "time", lambda: 1_790_000_000.0)
    store = storage.HistoryStore(tmp_path)

    ids = [store.append({"transcription": str(i)}, audio=AUDIO) for i in range(20)]
    assert len(set(ids)) == 20
    assert all(i.startswith("1790000000000-") for i in ids)
    assert len(_wavs(tmp_path)) == 20


def test_ler_dataset_inexistente_nao_cria_nada(tmp_path):
    store = storage.HistoryStore(tmp_path / "nao-existe")

    assert store.snapshot() == storage.Snapshot()
    assert store.training_entries() == []
    assert store.delete_all() == {"entries": 0, "invalid_lines": 0, "audio": 0}
    assert not (tmp_path / "nao-existe").exists()


def test_treino_exclui_o_corpus_de_avaliacao(tmp_path):
    store = storage.HistoryStore(tmp_path)
    a = store.append({"transcription": "a"})
    b = store.append({"transcription": "b"})
    assert [e["id"] for e in store.training_entries()] == [a, b]  # sem corpus: nada sai

    (tmp_path / "eval").mkdir()
    (tmp_path / "eval" / "corpus_v1.jsonl").write_text(
        json.dumps({"id": a}) + "\n{ilegível\n", encoding="utf-8"
    )
    assert [e["id"] for e in store.training_entries()] == [b]
    assert _ids(store) == [a, b]  # o histórico continua completo


def test_lock_ocupado_da_storage_busy(tmp_path):
    dono = storage.HistoryStore(tmp_path)
    outro = storage.HistoryStore(tmp_path, timeout=0.1)

    with dono.locked(), pytest.raises(storage.StorageBusy, match="ocupado"):
        outro.append({"transcription": "x"})


def test_prazo_por_chamada_encurta_a_espera(tmp_path):
    dono = storage.HistoryStore(tmp_path)
    paciente = storage.HistoryStore(tmp_path)  # 5 s por padrão

    with dono.locked(), pytest.raises(storage.StorageBusy):
        t0 = time.monotonic()
        paciente.append({"transcription": "x"}, timeout=0.1)
    assert time.monotonic() - t0 < 2  # o salvamento antes da colagem não segura o ditado


def test_colagem_interrompida_vira_incerta(tmp_path):
    pendente = {"state": "pending", "attempts": 1, "at": 1.0}
    _write(
        tmp_path / "metadata.jsonl",
        [
            json.dumps({"id": "1", "transcription": "antiga"}),
            json.dumps({"id": "2", "transcription": "colou", "delivery": {"state": "sent"}}),
            "{linha quebrada",
            json.dumps({"id": "3", "transcription": "morreu colando", "delivery": pendente}),
        ],
        newline="\r\n",
    )
    antes = (tmp_path / "metadata.jsonl").read_bytes().split(b"\r\n")
    store = storage.HistoryStore(tmp_path)

    assert store.mark_interrupted() == 1
    assert store.mark_interrupted() == 0  # idempotente
    depois = (tmp_path / "metadata.jsonl").read_bytes().split(b"\r\n")
    assert depois[:3] == antes[:3]  # as outras linhas (inclusive a ilegível) intactas
    assert json.loads(depois[3])["delivery"] == {**pendente, "state": "unknown"}


def test_revisar_interrompidas_sem_historico_nao_cria_nada(tmp_path):
    assert storage.HistoryStore(tmp_path / "vazio").mark_interrupted() == 0
    assert not (tmp_path / "vazio").exists()


# --- processos de verdade disputando o dataset -----------------------------------------


def test_outro_processo_com_o_lock_bloqueia_ate_liberar(tmp_path):
    locked, release = CTX.Event(), CTX.Event()
    child = CTX.Process(target=workers.hold_lock, args=(str(tmp_path), locked, release))
    child.start()
    try:
        assert locked.wait(60)
        with pytest.raises(storage.StorageBusy):
            storage.HistoryStore(tmp_path, timeout=0.3).append({"transcription": "x"})
    finally:
        release.set()
        child.join(60)
    assert child.exitcode == 0
    assert storage.HistoryStore(tmp_path).append({"transcription": "x"})


def test_append_e_edicao_simultaneos_nao_perdem_nada(tmp_path):
    store = storage.HistoryStore(tmp_path, timeout=30)
    alvo = store.append({"transcription": "alvo"})
    started = CTX.Event()
    child = CTX.Process(
        target=workers.append_many,
        args=(str(tmp_path), 50, "filho"),
        kwargs={"started": started},
    )
    child.start()
    assert started.wait(60)
    for i in range(50):
        store.update(alvo, {"ground_truth": f"v{i}"})
    child.join(60)

    entries = store.snapshot().entries
    assert child.exitcode == 0
    assert len(entries) == 51
    assert next(e for e in entries if e["id"] == alvo)["ground_truth"] == "v49"
    appended = sorted(e["transcription"] for e in entries if e["id"] != alvo)
    assert appended == sorted(f"filho-{i}" for i in range(50))
    assert _wavs(tmp_path) == {f"{e['id']}.wav" for e in entries if e["id"] != alvo}


def test_append_e_exclusao_simultaneos(tmp_path):
    store = storage.HistoryStore(tmp_path, timeout=30)
    antigos = [store.append({"transcription": f"antigo-{i}"}, audio=AUDIO) for i in range(10)]
    started = CTX.Event()
    child = CTX.Process(
        target=workers.append_many,
        args=(str(tmp_path), 50, "filho"),
        kwargs={"started": started},
    )
    child.start()
    assert started.wait(60)
    for eid in antigos:
        store.delete(eid)
    child.join(60)

    entries = store.snapshot().entries
    assert child.exitcode == 0
    assert sorted(e["transcription"] for e in entries) == sorted(f"filho-{i}" for i in range(50))
    assert _wavs(tmp_path) == {f"{e['id']}.wav" for e in entries}  # nem órfão, nem faltando


def test_apagar_tudo_durante_appends_nao_deixa_wav_sem_linha(tmp_path):
    progress = CTX.Event()
    child = CTX.Process(
        target=workers.append_many,
        args=(str(tmp_path), 60, "filho"),
        kwargs={"progress": progress},
    )
    child.start()
    assert progress.wait(60)  # o filho já gravou 10
    removed = storage.HistoryStore(tmp_path, timeout=30).delete_all()
    child.join(60)

    entries = storage.HistoryStore(tmp_path).snapshot().entries
    assert child.exitcode == 0
    assert removed["entries"] >= 10
    assert removed["entries"] + len(entries) == 60  # só some o que "apagar tudo" pegou
    assert _wavs(tmp_path) == {f"{e['id']}.wav" for e in entries}  # os seguintes ficam


def test_dois_processos_no_mesmo_milissegundo(tmp_path):
    children = [
        CTX.Process(
            target=workers.append_many,
            args=(str(tmp_path), 20, tag),
            kwargs={"fixed_time": 1_790_000_000.0},
        )
        for tag in ("a", "b")
    ]
    for child in children:
        child.start()
    for child in children:
        child.join(60)

    entries = storage.HistoryStore(tmp_path).snapshot().entries
    assert [c.exitcode for c in children] == [0, 0]
    assert len({e["id"] for e in entries}) == 40
    assert len(_wavs(tmp_path)) == 40


def test_prazo_por_chamada_vale_contra_outro_processo(tmp_path):
    locked, release = CTX.Event(), CTX.Event()
    child = CTX.Process(target=workers.hold_lock, args=(str(tmp_path), locked, release))
    child.start()
    try:
        assert locked.wait(60)
        with pytest.raises(storage.StorageBusy):
            t0 = time.monotonic()
            storage.HistoryStore(tmp_path).append({"transcription": "x"}, timeout=0.3)
        assert time.monotonic() - t0 < 2  # não esperou os 5 s do objeto
    finally:
        release.set()
        child.join(60)
    assert child.exitcode == 0
