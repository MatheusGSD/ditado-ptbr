import threading

from wisprflow.platform.indicator import RecordingIndicator


def test_flags_before_start_are_noops():
    ind = RecordingIndicator()
    assert ind._thread is None

    ind.show()
    assert ind._visible is True
    ind.hide()
    assert ind._visible is False
    ind.stop()
    assert ind._stopping is True

    assert ind._thread is None  # nenhuma thread iniciada sem start()


def test_start_is_idempotent_and_threaded(monkeypatch):
    """Exercita o ciclo de vida da thread sem abrir GUI (Tk é trocado por um stub)."""
    ind = RecordingIndicator()
    release = threading.Event()
    monkeypatch.setattr(ind, "_run", lambda: release.wait(2))

    ind.start()
    first = ind._thread
    assert first is not None and first.is_alive()

    ind.start()  # idempotente — não cria nova thread
    assert ind._thread is first

    release.set()
    first.join(2)
    assert not first.is_alive()
