"""Store de preferências do usuário (``settings.json`` em ``DATA_DIR``).

``config.py`` é só constantes + variáveis de ambiente (imutável em runtime). As
escolhas feitas na janela de Configurações — atalho, microfone, dispositivo,
iniciar com o sistema — precisam de um lugar persistente e compartilhado entre o
processo da bandeja (``wisprflow.app``) e o processo separado da janela
(``wisprflow.ui``). Este módulo é essa fonte de verdade única — só preferências; o que a
bandeja publica para a janela (estado do app, runtime, presença, comandos) é do ``ipc``.

Cada preferência é declarada UMA vez em ``_SCHEMA`` (:class:`Pref`): o padrão, a
checagem (valida e normaliza) e se é segredo. Interface:

- :func:`load_settings` — as preferências efetivas: o padrão de cada chave, sobrescrito
  pelo valor gravado que passa na checagem dela. Valor gravado inválido (arquivo editado
  à mão, outra versão do app) vale como o padrão; chave desconhecida é ignorada.
- :func:`save_settings` — checa o pedido INTEIRO antes de tocar no arquivo: um valor
  inválido levanta :class:`InvalidPreference` (mensagem PT-BR com a chave) e nada é
  gravado. Chave desconhecida é ignorada.
- :func:`without_secrets` — as preferências sem os segredos (as chaves de API do
  OpenRouter e da Anthropic): o que a janela pode ver e o que o caminho genérico de
  gravação aceita.
- :func:`defaults` e :func:`effective_device`.

Padrão com dono em outro módulo não é copiado: os limiares do VAD referenciam
``vad.DEFAULT_*`` e os do indicador, ``particles.DEFAULT_*``; nas escolhas do polimento
(provedor, modelos, endereço) ``""`` = "o padrão do provedor", que ``polish.current()``
resolve pelo ``polish.CATALOG`` — e um valor igual ao padrão do catálogo é guardado como
``""``.

``save_settings`` faz o ler–mesclar–gravar sob um lock entre processos
(``settings.lock``): a bandeja (posição do orb, modo de ditado) e a janela gravam o
mesmo arquivo, e sem o lock uma apagava a mudança da outra. O arquivo guarda só o que
difere do padrão — um padrão novo do app chega a quem nunca escolheu outra coisa (antes
todos os valores eram gravados e o da época ficava congelado).

Só depende de ``config``, ``datadir``, ``particles`` e ``vad`` (baratos; nada de torch/áudio
aqui) — o ``polish`` (que importa este módulo) só é consultado dentro das checagens. Onde cada
arquivo fica, a leitura tolerante e a gravação atômica são do ``datadir``.
"""

from __future__ import annotations

import contextlib
import json
import threading
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import portalocker

from . import config, particles, vad
from .datadir import DataDir, read_json, write_json


class InvalidPreference(ValueError):
    """Valor que a preferência ``key`` não aceita; nada foi gravado.

    A mensagem (PT-BR) nomeia a chave e o motivo — a janela a mostra como está. O valor
    de um segredo nunca entra nela.
    """

    def __init__(self, key: str, message: str) -> None:
        super().__init__(message)
        self.key = key


@dataclass(frozen=True)
class Pref:
    """Uma preferência: o padrão, a checagem e se é segredo.

    ``check(valor)`` devolve o valor normalizado ou levanta ``ValueError`` com o motivo
    em PT-BR (o nome da chave quem acrescenta é o store). O padrão sempre passa na própria
    checagem. Segredo nunca volta à janela nem é gravado pelo caminho genérico dela.
    """

    default: object
    check: Callable[[object], object]
    secret: bool = False


# ---------------------------------------------------------------------------
# Checagens (valor → valor normalizado, ou ValueError com o motivo)
# ---------------------------------------------------------------------------


def _one_of_pt(options) -> str:
    """("a", "b", "c") → "a, b ou c"."""
    options = list(options)
    return ", ".join(options[:-1]) + " ou " + options[-1] if len(options) > 1 else options[0]


def _bool(value):
    if isinstance(value, bool):
        return value
    raise ValueError("precisa ser verdadeiro ou falso")


def _int(minimum: int | None = None, maximum: int | None = None) -> Callable:
    """Número inteiro (``True``/``False`` não contam), opcionalmente entre ``minimum`` e
    ``maximum``."""
    reason = "precisa ser um número inteiro"
    if minimum is not None and maximum is not None:
        reason += f" de {minimum} a {maximum}"
    elif minimum is not None:
        reason += f" a partir de {minimum}"

    def check(value):
        if isinstance(value, int) and not isinstance(value, bool):
            if (minimum is None or value >= minimum) and (maximum is None or value <= maximum):
                return value
        raise ValueError(reason)

    return check


def _decimal_pt(x: float) -> str:
    """0.4 → "0,4"; 2.0 → "2" (como a janela mostra)."""
    return f"{x:g}".replace(".", ",")


def _number(minimum: float, maximum: float) -> Callable:
    """Número (inteiro ou decimal; ``True``/``False`` não contam) de ``minimum`` a
    ``maximum``, como ``float``."""
    reason = f"precisa ser um número de {_decimal_pt(minimum)} a {_decimal_pt(maximum)}"

    def check(value):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if minimum <= value <= maximum:  # NaN e infinito ficam de fora
                return float(value)
        raise ValueError(reason)

    return check


def _fraction(value):
    """Número maior que 0 e até 1 (probabilidade), como ``float``."""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value <= 1:
        return float(value)
    raise ValueError("precisa ser um número maior que 0 e até 1")


def _optional(check: Callable) -> Callable:
    """``None`` (automático / ainda não definido) ou o que ``check`` aceita."""

    def wrapped(value):
        return None if value is None else check(value)

    return wrapped


def _one_of(*options: str) -> Callable:
    """Um dos ``options`` (sem diferença de caixa nem espaços nas pontas)."""

    def check(value):
        if isinstance(value, str) and value.strip().lower() in options:
            return value.strip().lower()
        raise ValueError("use " + _one_of_pt(options))

    return check


def _text(value):
    """Texto livre, sem espaços nas pontas; ``None`` = vazio."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    raise ValueError("precisa ser texto")


def _filled(value):
    """Texto que não pode ficar vazio."""
    value = _text(value)
    if value:
        return value
    raise ValueError("não pode ficar vazio")


def _microphone(value):
    """O nome do dispositivo (``microphones``) ou, de versões anteriores, o índice.

    O nome fica como veio, espaços inclusive: o MME corta nomes em 31 caracteres e o corte
    pode terminar em espaço ("Microphone Array (Intel® Smart ").
    """
    if isinstance(value, str):
        if value.strip():
            return value
    elif isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    raise ValueError("precisa ser o nome do microfone")


def _polish_provider(value):
    """Id do ``polish.CATALOG``; ``""`` (e o próprio padrão) = ``polish.DEFAULT_PROVIDER``."""
    from . import polish  # adiado: o polish importa este módulo no topo

    value = _text(value).lower()
    if value == polish.DEFAULT_PROVIDER:
        return ""
    if value == "" or value in polish.CATALOG:
        return value
    raise ValueError("use " + _one_of_pt(polish.PROVIDERS))


def _provider_text(provider_id: str, field: str) -> Callable:
    """Escolha de texto de um provedor do polimento (modelo ou endereço).

    ``""`` = o padrão do catálogo (``polish.CATALOG[provider_id].<field>``); um valor igual
    a ele também vira ``""`` — assim um padrão novo no catálogo chega a quem nunca
    escolheu outro.
    """

    def check(value):
        from . import polish  # adiado: o polish importa este módulo no topo

        value = _text(value)
        return "" if value == getattr(polish.CATALOG[provider_id], field) else value

    return check


def _http_url(check: Callable) -> Callable:
    """O que ``check`` aceita, desde que vazio (= o padrão) ou um endereço http(s) com host."""

    def wrapped(value):
        value = check(value)
        if value:
            try:
                parts = urllib.parse.urlsplit(value)
                ok = parts.scheme in ("http", "https") and bool(parts.hostname)
            except ValueError:
                ok = False
            if not ok:
                raise ValueError(
                    "precisa ser um endereço http:// ou https://, como "
                    "http://localhost:11434/v1/chat/completions"
                )
        return value

    return wrapped


# ---------------------------------------------------------------------------
# O esquema: cada preferência declarada uma vez
# ---------------------------------------------------------------------------

_DEVICES = ("auto", "cpu", "xpu", "cuda", "mps")  # "auto" = config.get_device() escolhe

# Só estas chaves são lidas/gravadas (entradas desconhecidas no arquivo são ignoradas,
# evitando lixo de versões futuras).
_SCHEMA: dict[str, Pref] = {
    # Nome aceito por platform.hotkey (ex.: "right ctrl"). Aqui só o formato; a checagem
    # contra as teclas que o listener monta é do Api.set_hotkey (e do watcher da bandeja).
    "hotkey": Pref(config.HOTKEY, _filled),
    # None = auto-detectar; senão o nome do dispositivo (o índice muda entre execuções; um
    # índice gravado por versões anteriores ainda vale). Quem resolve é o ``microphones``.
    "microphone": Pref(None, _optional(_microphone)),
    "device": Pref("auto", _one_of(*_DEVICES)),
    "autostart": Pref(None, _optional(_bool)),  # None = ainda não definido pelo usuário
    # Prévia ao vivo no indicador durante a gravação (parciais display-only;
    # o texto colado continua vindo da transcrição do áudio completo).
    "live_preview": Pref(True, _bool),
    # Widget flutuante (sempre visível; clique = modo mãos-livres). False volta ao
    # overlay antigo "● ouvindo" (vale ao reiniciar). orb_x/orb_y = posição persistida
    # ao fim do arraste (None = centro-inferior; negativa num monitor à esquerda).
    "orb_enabled": Pref(True, _bool),
    "orb_x": Pref(None, _optional(_int())),
    "orb_y": Pref(None, _optional(_int())),
    # Indicador flutuante: estilo (partículas ou orb clássico) e ajustes; vale na hora.
    # Os padrões e as faixas são do particles.
    "indicator_style": Pref(particles.DEFAULT_STYLE, _one_of(*particles.STYLES)),
    "indicator_tone": Pref(particles.DEFAULT_TONE, _one_of(*particles.TONES)),
    "indicator_dot_size": Pref(particles.DEFAULT_DOT_SIZE, _number(*particles.DOT_SIZE_RANGE)),
    "indicator_dot_count": Pref(particles.DEFAULT_DOT_COUNT, _int(*particles.DOT_COUNT_RANGE)),
    "indicator_voice": Pref(particles.DEFAULT_VOICE, _number(*particles.VOICE_RANGE)),
    "indicator_gravity": Pref(particles.DEFAULT_GRAVITY, _number(*particles.GRAVITY_RANGE)),
    # VAD do modo mãos-livres (Silero) — os padrões são do vad.
    "vad_threshold": Pref(vad.DEFAULT_THRESHOLD, _fraction),
    "vad_min_silence_ms": Pref(vad.DEFAULT_MIN_SILENCE_MS, _int(1)),
    "vad_min_speech_ms": Pref(vad.DEFAULT_MIN_SPEECH_MS, _int(1)),
    # Polimento por LLM — opcional, default OFF (preserva 100% offline).
    "polish_enabled": Pref(False, _bool),
    # Provedor e escolhas de cada um: "" = o padrão do polish.CATALOG (polish.current()).
    "polish_provider": Pref("", _polish_provider),
    "openrouter_model": Pref("", _provider_text("openrouter", "default_model")),
    # Definida pela janela (Api.set_polish); fallback a env/.env via polish.resolve_api_key.
    "openrouter_api_key": Pref("", _text, secret=True),
    "anthropic_model": Pref("", _provider_text("anthropic", "default_model")),
    "anthropic_api_key": Pref("", _text, secret=True),  # idem: janela, senão env/.env
    "local_endpoint": Pref("", _http_url(_provider_text("local", "endpoint"))),
    "local_model": Pref("", _provider_text("local", "default_model")),
    "embedded_model": Pref("", _provider_text("embedded", "default_model")),
}

_INVALID = object()  # o valor gravado não passa na checagem da chave


def _parse(key: str, value):
    """``value`` normalizado pela checagem de ``key``, ou ``_INVALID``."""
    try:
        return _SCHEMA[key].check(value)
    except ValueError:
        return _INVALID


def _checked(key: str, value):
    """``value`` normalizado pela checagem de ``key``; senão :class:`InvalidPreference`."""
    pref = _SCHEMA[key]
    try:
        return pref.check(value)
    except ValueError as exc:
        shown = "" if pref.secret else f" (recebido: {_brief(value)})"
        raise InvalidPreference(key, f"Valor inválido para '{key}': {exc}{shown}.") from None


def _brief(value) -> str:
    text = repr(value)
    return text if len(text) <= 40 else text[:37] + "..."


def _effective(stored: dict) -> dict:
    """Padrão de cada chave, sobrescrito pelo valor gravado que passa na checagem."""
    out = {}
    for key, pref in _SCHEMA.items():
        value = _parse(key, stored[key]) if key in stored else _INVALID
        out[key] = pref.default if value is _INVALID else value
    return out


def defaults() -> dict:
    """O padrão de cada preferência (um dict novo a cada chamada)."""
    return {key: pref.default for key, pref in _SCHEMA.items()}


def without_secrets(prefs: dict) -> dict:
    """``prefs`` sem as chaves secretas (as chaves de API do OpenRouter e da Anthropic).

    É o que a janela pode ver (``Api.get_settings``) e o que a gravação genérica dela
    aceita (``Api.save_settings``): um segredo só muda por um caminho explícito
    (``Api.set_polish``), onde apagá-lo é um pedido, nunca um eco do que a janela leu.
    """
    return {k: v for k, v in (prefs or {}).items() if not (k in _SCHEMA and _SCHEMA[k].secret)}


_LOCK_TIMEOUT_S = 2.0
_thread_lock = threading.Lock()  # threads deste processo esperam sem polling


@contextlib.contextmanager
def _locked(lock_file: Path, timeout: float = _LOCK_TIMEOUT_S):
    """Lock exclusivo do ``settings.json`` entre threads e processos."""
    if not _thread_lock.acquire(timeout=timeout):
        raise TimeoutError("preferências ocupadas por outro processo")
    try:
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        lock = portalocker.Lock(
            lock_file,
            mode="a",
            timeout=timeout,
            check_interval=0.01,
            flags=portalocker.LOCK_EX | portalocker.LOCK_NB,
        )
        try:
            lock.acquire()
        except portalocker.LockException as exc:
            raise TimeoutError("preferências ocupadas por outro processo") from exc
        try:
            yield
        finally:
            lock.release()
    finally:
        _thread_lock.release()


# ---------------------------------------------------------------------------
# Preferências do usuário
# ---------------------------------------------------------------------------


def load_settings() -> dict:
    """As preferências efetivas: o padrão de cada chave conhecida, sobrescrito pelo valor
    gravado que passa na checagem dela (normalizado). Valor gravado inválido = o padrão."""
    return _effective(read_json(DataDir().settings_file))


def _read_for_update(path: Path) -> dict:
    """Escolhas gravadas, para mesclar. Arquivo ausente ou corrompido = nenhuma escolha
    (o mesmo que ``load_settings`` enxerga); arquivo preso por outro programa levanta —
    melhor falhar esta gravação do que apagar as outras escolhas."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_settings(partial: dict) -> dict:
    """Mescla ``partial`` (só chaves conhecidas) no arquivo e devolve as preferências efetivas.

    Checa ``partial`` inteiro ANTES de tocar no arquivo: um valor inválido levanta
    :class:`InvalidPreference` e nada é gravado. Relê o arquivo dentro do lock: uma mudança
    gravada pelo outro processo nesse meio tempo não se perde. Valores iguais ao padrão
    saem do arquivo — inclusive os que as versões antigas gravavam sem o usuário escolher.
    Um valor gravado que esta versão não aceita fica como está (outra versão do app pode
    entendê-lo); para ela, vale o padrão.
    """
    changes = {k: _checked(k, v) for k, v in (partial or {}).items() if k in _SCHEMA}
    files = DataDir()
    with _locked(files.settings_lock):
        stored = {k: v for k, v in _read_for_update(files.settings_file).items() if k in _SCHEMA}
        stored.update(changes)
        kept = {}
        for key, value in stored.items():
            parsed = _parse(key, value)
            if parsed is _INVALID:
                kept[key] = value
            elif parsed != _SCHEMA[key].default:
                kept[key] = parsed
        write_json(files.settings_file, kept)
    return _effective(kept)


def effective_device() -> str | None:
    """Dispositivo a passar para ``model.load_model``.

    ``None`` quando "auto" (deixa ``config.get_device()`` escolher); senão o
    nome explícito salvo pelo usuário.
    """
    device = load_settings()["device"]
    return None if device == "auto" else device
