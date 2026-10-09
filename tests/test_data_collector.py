"""DataCollector: grava a entrada montada pelo ``history`` com o áudio, sob o lock.

Os campos (e a ordem deles) são do ``history`` — testados em test_history.py; aqui fica
o que é do coletor: ID novo, caminho do áudio na frente, WAV no disco, contagem e
atualização da mesma entrada.
"""

import json

import numpy as np

from wisprflow import history
from wisprflow.training.data_collector import DataCollector

AUDIO = np.zeros(1600, dtype=np.float32)


def _ditado(text="olá mundo", **kw):
    return history.Dictation(text, final_text=text, **kw).entry(
        delivery=history.delivery_pending(), latency={"transcribe": 0.5}
    )


def test_save_load_count(tmp_path):
    dc = DataCollector(dataset_dir=tmp_path)
    entry_id = dc.save(AUDIO, _ditado())

    assert (tmp_path / "audio" / f"{entry_id}.wav").exists()

    entries = dc.load_all()
    assert len(entries) == 1
    assert entries[0]["transcription"] == "olá mundo"
    assert entries[0]["source"] == "free"

    assert dc.count() == {"total": 1, "free": 1, "read_aloud": 0}


def test_id_e_audio_na_frente_dos_campos_do_history(tmp_path):
    dc = DataCollector(dataset_dir=tmp_path)
    fields = _ditado(polished="Olá, mundo.")
    entry_id = dc.save(AUDIO, fields)

    line = (tmp_path / "metadata.jsonl").read_text(encoding="utf-8").splitlines()[0]
    saved = json.loads(line)
    assert list(saved) == ["id", "audio", *fields]
    assert (saved["id"], saved["audio"]) == (entry_id, f"audio/{entry_id}.wav")
    assert saved["polished"] == "Olá, mundo."
    assert "ground_truth" not in saved  # polido NÃO vira alvo de treino


def test_leitura_guiada(tmp_path):
    dc = DataCollector(dataset_dir=tmp_path)
    dc.save(AUDIO, history.guided_reading_entry("transcrito", reference="alvo", wer=0.25))

    entry = dc.load_all()[0]
    assert entry["ground_truth"] == "alvo"
    assert entry["wer"] == 0.25
    assert dc.count()["read_aloud"] == 1


def test_update_registra_a_entrega_na_mesma_entrada(tmp_path):
    dc = DataCollector(dataset_dir=tmp_path)
    a = dc.save(AUDIO, _ditado("primeiro"))
    b = dc.save(AUDIO, _ditado("segundo"))

    dc.update(b, {"delivery": history.delivery_pasted(sent=True)})
    assert dc.load_all()[1]["delivery"]["state"] == "sent"
    assert [e["id"] for e in dc.load_all()] == [a, b]  # atualizou, não duplicou
