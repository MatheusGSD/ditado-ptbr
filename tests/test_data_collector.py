import numpy as np

from wisprflow.training.data_collector import DataCollector


def test_save_load_count(tmp_path):
    dc = DataCollector(dataset_dir=tmp_path)
    audio = np.zeros(1600, dtype=np.float32)
    entry_id = dc.save(audio, "olá mundo", source="free")

    assert (tmp_path / "audio" / f"{entry_id}.wav").exists()

    entries = dc.load_all()
    assert len(entries) == 1
    assert entries[0]["transcription"] == "olá mundo"
    assert entries[0]["source"] == "free"

    assert dc.count() == {"total": 1, "free": 1, "read_aloud": 0}


def test_read_aloud_metadata(tmp_path):
    dc = DataCollector(dataset_dir=tmp_path)
    audio = np.zeros(1600, dtype=np.float32)
    dc.save(audio, "transcrito", source="read_aloud", ground_truth="alvo", wer=0.25)

    entry = dc.load_all()[0]
    assert entry["ground_truth"] == "alvo"
    assert entry["wer"] == 0.25
    assert dc.count()["read_aloud"] == 1


def test_polished_capturado_preserva_transcricao(tmp_path):
    dc = DataCollector(dataset_dir=tmp_path)
    audio = np.zeros(1600, dtype=np.float32)
    dc.save(audio, "texto cru", source="free", polished="Texto polido.")

    entry = dc.load_all()[0]
    assert entry["transcription"] == "texto cru"  # saída crua do Whisper preservada
    assert entry["polished"] == "Texto polido."
    assert "ground_truth" not in entry  # polido NÃO vira alvo de treino


def test_polished_ausente_quando_none(tmp_path):
    dc = DataCollector(dataset_dir=tmp_path)
    dc.save(np.zeros(1600, dtype=np.float32), "x", source="free")
    assert "polished" not in dc.load_all()[0]


def test_latency_salvo_quando_presente(tmp_path):
    dc = DataCollector(dataset_dir=tmp_path)
    lat = {"total": 3.412, "queue": 0.021, "transcribe": 1.85, "paste": 0.052}
    dc.save(np.zeros(1600, dtype=np.float32), "x", source="free", latency=lat)
    assert dc.load_all()[0]["latency"] == lat


def test_latency_ausente_quando_none(tmp_path):
    dc = DataCollector(dataset_dir=tmp_path)
    dc.save(np.zeros(1600, dtype=np.float32), "x", source="free")
    assert "latency" not in dc.load_all()[0]


def test_entrega_grava_final_e_so_o_payload_diferente(tmp_path):
    dc = DataCollector(dataset_dir=tmp_path)
    audio = np.zeros(1600, dtype=np.float32)
    pendente = {"state": "pending", "attempts": 1, "at": 1.0}
    a = dc.save(audio, "cru", polished="Polido.", final_text="Polido.", paste_payload="Polido.")
    b = dc.save(audio, "cru", final_text="Segundo.", paste_payload=" Segundo.", delivery=pendente)

    ea, eb = dc.load_all()
    assert ea["final_text"] == "Polido." and "paste_payload" not in ea  # igual ao final
    assert "delivery" not in ea
    assert eb["paste_payload"] == " Segundo."  # espaço de emenda do mãos-livres
    assert eb["delivery"] == pendente
    assert "ground_truth" not in eb  # resultado entregue não vira rótulo de treino

    dc.update(b, {"delivery": {"state": "sent", "attempts": 1, "at": 2.0}})
    assert dc.load_all()[1]["delivery"]["state"] == "sent"
    assert [e["id"] for e in dc.load_all()] == [a, b]  # atualizou, não duplicou
