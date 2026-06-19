from wisprflow.training import adaptive_generator as ag


def test_queue_roundtrip(tmp_path, monkeypatch):
    qf = tmp_path / "sentences_queue.json"
    monkeypatch.setattr(ag, "SENTENCES_FILE", qf)

    assert ag.queue_size() == 0

    ag._save_queue(["a", "b", "c"])
    assert ag.queue_size() == 3

    batch = ag.pop_sentences(2)
    assert batch == ["a", "b"]
    assert ag.queue_size() == 1

    assert ag.pop_sentences(10) == ["c"]
    assert ag.queue_size() == 0
