"""Testes do progresso de preparo do modelo (lógica pura, sem modelo/rede)."""

import pytest

from wisprflow import load_progress as lp


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_overall_mapeia_etapas_em_ordem_crescente():
    assert lp.overall("libs") == 0.0
    assert lp.overall("warmup", 1.0) == 1.0
    start, end = lp.LOAD_STAGES["weights"]
    assert lp.overall("weights", 0.5) == pytest.approx((start + end) / 2)
    ends = list(lp.LOAD_STAGES.values())  # na ordem em que o load_model percorre
    for (_, end), (start, _) in zip(ends, ends[1:], strict=False):
        assert end == start  # etapas contíguas: a barra nunca volta ao trocar de etapa


def test_overall_limita_fracao():
    assert lp.overall("weights", 2.0) == lp.LOAD_STAGES["weights"][1]
    assert lp.overall("weights", -1.0) == lp.LOAD_STAGES["weights"][0]


@pytest.mark.parametrize(
    "n, esperado",
    [(512, "512 B"), (1536, "1,5 KB"), (3 * 1024**3, "3,0 GB"), (5 * 1024**4, "5120,0 GB")],
)
def test_format_bytes(n, esperado):
    assert lp.format_bytes(n) == esperado


def test_download_publica_bytes_e_fracao():
    out = []
    p = lp.LoadProgress(out.append)
    p.download(25, 100)
    assert out[-1] == {
        "phase": "download",
        "progress": 0.25,
        "stage": "download",
        "stage_label": "",
        "bytes_done": 25,
        "bytes_total": 100,
    }


def test_payload_keys_cobre_tudo_que_o_snapshot_publica():
    out = []
    p = lp.LoadProgress(out.append)
    p.stage_progress("weights", 0.5)
    p.download(25, 100)
    publicadas = set(out[0]) | set(out[1])
    assert publicadas == set(lp.PAYLOAD_KEYS)  # a janela só recebe o que está aqui


def test_throttle_mas_sempre_publica_troca_de_etapa_e_fim():
    out, clock = [], _Clock()
    p = lp.LoadProgress(out.append, min_interval=1.0, clock=clock)
    p.stage_progress("weights", 0.1)
    p.stage_progress("weights", 0.2)  # mesmo instante, mesma etapa → suprimido
    assert len(out) == 1
    p.stage_progress("device")  # troca de etapa → publica
    assert out[-1]["stage"] == "device" and "bytes_done" not in out[-1]
    assert out[-1]["stage_end"] == lp.LOAD_STAGES["device"][1]
    p.stage_progress("device", 1.0)  # fim da etapa → publica mesmo sem intervalo
    assert len(out) == 3
    clock.t = 2.0
    p.stage_progress("warmup", 0.5)
    assert out[-1]["stage_label"] == lp.STAGE_LABELS["warmup"]


def test_emit_com_erro_nao_derruba():
    def boom(_):
        raise OSError("disco cheio")

    lp.LoadProgress(boom).stage_progress("libs")  # não levanta


def test_tqdm_shim_iteracao_e_update():
    calls = []
    cls = lp.make_tqdm(lambda n, t: calls.append((n, t)))
    assert list(cls([1, 2, 3], desc="Loading weights")) == [1, 2, 3]
    assert calls[-1] == (3, 3)
    with cls(total=0, unit="B") as bar:  # total ajustado depois, como no snapshot_download
        bar.total += 100
        bar.refresh()
        bar.update(40)
    assert calls[-1] == (40, 100)


def test_tqdm_shim_filtra_por_unidade_e_expoe_lock():
    calls = []
    cls = lp.make_tqdm(lambda n, t: calls.append((n, t)), unit="B")
    list(cls(range(5), desc="Fetching 5 files"))  # barra de arquivos: silenciosa
    assert calls == []
    cls(total=10, unit="B").update(4)
    assert calls == [(4, 10)]
    assert cls.get_lock() is not None
    cls.set_lock(cls.get_lock())


def test_download_limita_bytes_ao_total():
    out = []
    lp.LoadProgress(out.append).download(155, 151)  # Xet reporta um pouco além do total
    assert out[-1]["bytes_done"] == 151 and out[-1]["progress"] == 1.0
