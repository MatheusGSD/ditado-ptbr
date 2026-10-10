"""Microfone escolhido: guardado pelo nome, aberto pelo índice do momento.

O índice do PortAudio (sounddevice) muda entre execuções — ligar ou desligar um microfone
USB renumera a lista —, então a preferência ``settings.microphone`` guarda o **nome** do
dispositivo, e o índice é procurado a cada captura. Só conta o dispositivo **utilizável**:
de entrada e que abre mono a 16 kHz (o Whisper) — no Windows o WASAPI e o WDM-KS recusam a
taxa, e o mesmo microfone aparece uma vez por API de áudio (MME, DirectSound, WASAPI…), com
o mesmo nome. A janela lista cada nome utilizável uma vez e a captura abre o primeiro
utilizável com ele. Um índice gravado por versões anteriores continua valendo como índice
até o usuário escolher de novo.

Interface (pura: recebe a lista de ``sounddevice.query_devices()``; :func:`query` a busca):

- :func:`resolve` — o índice a abrir para a escolha gravada; ``None`` = o padrão do SO
  (auto-detectar, ou a escolha indisponível).
- :func:`options` — o que a janela mostra: os nomes, o escolhido e o indisponível.
- :func:`missing` — o nome (ou ``#índice``) da escolha indisponível; "" se ela abre.
"""

from __future__ import annotations

from collections.abc import Sequence

from . import config


def query() -> list[dict]:
    """Os dispositivos do PortAudio agora, com ``usable``; ``[]`` se o sounddevice falhar.

    ``usable``: de entrada e aceita o formato da captura (mono, ``config.SAMPLE_RATE``,
    float32) — a checagem do PortAudio, sem abrir o microfone (~1 ms por dispositivo). O
    PortAudio lê a lista uma vez por processo: um microfone ligado depois de o processo
    subir só aparece no próximo início.
    """
    try:
        import sounddevice as sd

        devices = [dict(dev) for dev in sd.query_devices()]
    except Exception:
        return []
    for idx, dev in enumerate(devices):
        dev["usable"] = False
        if dev.get("max_input_channels", 0) > 0:
            try:
                sd.check_input_settings(
                    device=idx, channels=1, dtype="float32", samplerate=config.SAMPLE_RATE
                )
                dev["usable"] = True
            except Exception:
                pass
    return devices


def _usable(dev: dict) -> bool:
    """De entrada e (se ``query`` checou) aceita o formato da captura."""
    return dev.get("max_input_channels", 0) > 0 and dev.get("usable", True)


def resolve(choice, devices: Sequence[dict]) -> int | None:
    """Índice do dispositivo a abrir para ``choice``; ``None`` = o microfone padrão do SO.

    ``choice`` é a preferência gravada: ``None`` (auto-detectar), o nome do dispositivo ou,
    de versões anteriores, o índice. Nome: o primeiro dispositivo utilizável com ele. Índice:
    vale se ainda for utilizável. A escolha indisponível (sumiu ou não abre) também dá
    ``None`` — quem chama avisa, via :func:`missing`.
    """
    if isinstance(choice, bool) or choice is None:
        return None
    if isinstance(choice, int):
        ok = 0 <= choice < len(devices) and _usable(devices[choice])
        return choice if ok else None
    for idx, dev in enumerate(devices):
        if _usable(dev) and dev.get("name") == choice:
            return idx
    return None


def missing(choice, devices: Sequence[dict]) -> str:
    """Como mostrar a escolha gravada indisponível ("" se ela abre ou é automática)."""
    if choice is None or resolve(choice, devices) is not None:
        return ""
    return choice if isinstance(choice, str) else f"#{choice}"


def options(choice, devices: Sequence[dict]) -> dict:
    """O seletor da janela: ``{"names", "selected", "missing"}``.

    ``names``: os nomes dos dispositivos utilizáveis, cada um uma vez, na ordem da lista.
    ``selected``: o nome que a escolha abre ("" = auto-detectar ou indisponível).
    ``missing``: a escolha indisponível, para a janela não fingir "auto-detectar".
    """
    names = list(dict.fromkeys(dev.get("name", "") for dev in devices if _usable(dev)))
    idx = resolve(choice, devices)
    return {
        "names": [n for n in names if n],
        "selected": devices[idx].get("name", "") if idx is not None else "",
        "missing": missing(choice, devices),
    }
