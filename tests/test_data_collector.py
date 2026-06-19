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
