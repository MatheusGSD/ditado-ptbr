"""Histórico de ditados (``metadata.jsonl`` + ``audio/``) coordenado entre processos.

A bandeja grava ditados enquanto a janela — outro processo — corrige e exclui. Sem
coordenação, a janela regravava o arquivo a partir de um retrato antigo e apagava o
ditado que a bandeja acabara de acrescentar. Aqui toda leitura e escrita passa por um
lock exclusivo em ``metadata.lock`` e relê o estado atual dentro dele. No Windows sem
pywin32 o portalocker só oferece lock exclusivo — e basta: cada operação leva
milissegundos, e um leitor com o arquivo aberto faria o ``os.replace`` falhar.

* Regravação: temporário de nome único + flush/fsync + ``os.replace``, com novas
  tentativas curtas quando o OneDrive/antivírus segura o arquivo. Linhas não alteradas
  saem byte a byte iguais, inclusive o CRLF dos arquivos gravados em modo texto.
* Linha ilegível: pulada na leitura e informada (``Snapshot.invalid``); regravações a
  preservam verbatim — uma edição nunca trunca o resto do histórico.
* WAV e linha do mesmo ditado são gravados sob o mesmo lock: "apagar tudo" nunca pega
  um áudio "em voo" e nunca apaga o de um ditado salvo depois.
* IDs novos ``<ms>-<8 hex>``, únicos entre processos; os antigos (só ms) seguem valendo.
* Entrega (A2): a bandeja salva o ditado com ``delivery.state = "pending"`` ANTES de
  colar e atualiza a mesma entrada depois (``sent``/``failed``). ``pending`` que sobrou
  de um processo morto vira ``unknown`` na partida seguinte (``mark_interrupted``).

Só I/O de arquivo acontece sob o lock; transcrição, polimento e rede ficam de fora. O
lock não é reentrante: os métodos públicos não chamam uns aos outros.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import secrets
import threading
import time
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import portalocker

from . import config

logger = logging.getLogger(__name__)

METADATA_NAME = "metadata.jsonl"
LOCK_NAME = "metadata.lock"
EVAL_DIR_NAME = "eval"  # corpus de avaliação (docs/AVALIACAO.md), fora do treino
DEFAULT_TIMEOUT_S = 5.0
_CHECK_INTERVAL_S = 0.01  # o padrão do portalocker (0,25 s) faria quem espera dormir demais
_REPLACE_ATTEMPTS = 10
_REPLACE_BACKOFF_S = 0.05
_BUSY_MSG = "o histórico está ocupado por outro processo; tente de novo em instantes"

# Estados da entrega de um ditado (campo ``delivery.state``). ``sent`` = atalho de colar
# enviado sem exceção — não confirma que o app externo inseriu o texto.
DELIVERY_PENDING = "pending"  # salvo, colagem em andamento
DELIVERY_SENT = "sent"
DELIVERY_FAILED = "failed"  # a colagem levantou exceção; o texto está salvo
DELIVERY_UNKNOWN = "unknown"  # o processo morreu durante a colagem


class StorageError(RuntimeError):
    """Falha ao ler ou gravar o histórico (mensagem em PT-BR, pronta para a UI)."""


class StorageBusy(StorageError):
    """Outro processo segurou o histórico além do tempo limite."""


class EntryNotFound(StorageError):
    """Nenhuma entrada com o ID pedido."""


@dataclass(frozen=True)
class InvalidLine:
    lineno: int
    text: str


@dataclass(frozen=True)
class Snapshot:
    """Retrato consistente do histórico. As entradas são cópias: mutar não afeta o disco."""

    entries: list[dict] = field(default_factory=list)
    invalid: list[InvalidLine] = field(default_factory=list)


@dataclass
class _Record:
    lineno: int
    raw: str | None  # linha como está no disco (com o terminador); None = entrada nova
    entry: dict | None  # None = linha ilegível, preservada verbatim
    changed: bool = False


def new_entry_id() -> str:
    """ID novo: milissegundos + 8 hex aleatórios (ordenável e sem colisão entre processos)."""
    return f"{int(time.time() * 1000)}-{secrets.token_hex(4)}"


def delivery_record(state: str, attempts: int, error: str | None = None) -> dict:
    """Valor do campo ``delivery``: estado, tentativas, horário e, se houver, o erro."""
    record = {"state": state, "attempts": attempts, "at": round(time.time(), 3)}
    if error:
        record["error"] = error[:300]
    return record


def _split_lines(text: str) -> list[str]:
    """Linhas com o terminador preservado. Só ``\\n`` separa: o JSON escapa quebras
    dentro dos valores, e U+2028 (que ``str.splitlines`` trataria como quebra) pode
    aparecer num texto ditado ou colado."""
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])  # última linha sem terminador: gravação interrompida
    return lines


def _content(line: str) -> str:
    return line.rstrip("\n").rstrip("\r")


def _parse_line(line: str) -> dict | None:
    try:
        entry = json.loads(_content(line))
    except ValueError:
        return None
    return entry if isinstance(entry, dict) else None


def _records(raw: bytes) -> list[_Record]:
    # surrogateescape: bytes inválidos em UTF-8 voltam idênticos numa regravação.
    text = raw.decode("utf-8", errors="surrogateescape")
    return [
        _Record(lineno, line, _parse_line(line))
        for lineno, line in enumerate(_split_lines(text), 1)
        if line.strip()
    ]


def parse(raw: bytes) -> Snapshot:
    """Snapshot a partir do conteúdo cru do ``metadata.jsonl`` (sem I/O)."""
    records = _records(raw)
    return Snapshot(
        entries=[r.entry for r in records if r.entry is not None],
        invalid=[InvalidLine(r.lineno, _content(r.raw)) for r in records if r.entry is None],
    )


def _newline_of(lines: list[str]) -> str:
    """Terminador do arquivo: CRLF quando ele foi gravado em modo texto no Windows."""
    for line in lines:
        if line.endswith("\n"):
            return "\r\n" if line.endswith("\r\n") else "\n"
    return "\n"


def _retry_permission(action, *args) -> None:
    """Executa ``action`` com novas tentativas: no Windows, quem segura o arquivo aberto
    (OneDrive, antivírus, indexador) faz ``os.replace``/``unlink`` falhar por instantes."""
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            action(*args)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(_REPLACE_BACKOFF_S)


_thread_locks: dict[str, threading.Lock] = {}
_thread_locks_guard = threading.Lock()


def _thread_lock(path: Path) -> threading.Lock:
    """Lock do processo para o mesmo arquivo: threads daqui esperam sem polling."""
    key = os.path.normcase(str(path.resolve()))
    with _thread_locks_guard:
        return _thread_locks.setdefault(key, threading.Lock())


def eval_ids(data_dir: str | Path | None = None) -> set[str]:
    """IDs reservados ao corpus de avaliação (``eval/corpus_v*.jsonl``).

    Vazio enquanto o corpus não existe. Linha ilegível no corpus é ignorada com aviso.
    """
    base = (Path(data_dir) if data_dir is not None else config.DATA_DIR) / EVAL_DIR_NAME
    ids: set[str] = set()
    if not base.is_dir():
        return ids
    for path in sorted(base.glob("corpus_v*.jsonl")):
        for record in _records(path.read_bytes()):
            if record.entry is None or "id" not in record.entry:
                logger.warning("%s:%d ilegível; ignorada", path.name, record.lineno)
                continue
            ids.add(str(record.entry["id"]))
    return ids


class HistoryStore:
    """Histórico de um dataset (``config.DATA_DIR`` por padrão, lido na construção)."""

    def __init__(self, data_dir: str | Path | None = None, *, timeout: float = DEFAULT_TIMEOUT_S):
        self.data_dir = Path(data_dir) if data_dir is not None else config.DATA_DIR
        self.metadata_file = self.data_dir / METADATA_NAME
        self.audio_dir = self.data_dir / "audio"
        self.lock_file = self.data_dir / LOCK_NAME
        self.timeout = timeout

    # ------------------------------------------------------------------------ lock
    @contextlib.contextmanager
    def locked(self, timeout: float | None = None) -> Iterator[None]:
        """Lock exclusivo do histórico entre threads e processos (``StorageBusy`` no timeout).

        ``timeout`` substitui o do objeto nesta chamada e vale para a espera inteira
        (thread + arquivo). Público para quem precisa do arquivo cru num estado
        consistente (ex.: relatório de baseline); não chame outro método deste objeto
        dentro dele.
        """
        timeout = self.timeout if timeout is None else timeout
        deadline = time.monotonic() + timeout
        thread_lock = _thread_lock(self.lock_file)
        if not thread_lock.acquire(timeout=timeout):
            raise StorageBusy(_BUSY_MSG)
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            file_lock = portalocker.Lock(
                self.lock_file,
                mode="a",
                timeout=max(0.0, deadline - time.monotonic()),
                check_interval=_CHECK_INTERVAL_S,
                flags=portalocker.LOCK_EX | portalocker.LOCK_NB,
            )
            try:
                file_lock.acquire()
            except portalocker.LockException as exc:
                raise StorageBusy(_BUSY_MSG) from exc
            try:
                yield
            finally:
                file_lock.release()
        finally:
            thread_lock.release()

    # --------------------------------------------------------------------- leitura
    def _read_raw(self) -> bytes:
        try:
            return self.metadata_file.read_bytes()
        except FileNotFoundError:
            return b""

    def read_bytes(self) -> bytes:
        """Conteúdo cru do ``metadata.jsonl`` lido sob o lock; ``b""`` se não existe."""
        if not self.metadata_file.exists():
            return b""
        with self.locked():
            return self._read_raw()

    def snapshot(self) -> Snapshot:
        """Entradas legíveis + linhas ilegíveis, lidas sob o lock.

        Sem ``metadata.jsonl`` devolve vazio sem travar — ler não cria pasta nem lock.
        """
        snap = parse(self.read_bytes())
        if snap.invalid:
            logger.warning(
                "%s: %d linha(s) ilegível(is) preservada(s): %s",
                self.metadata_file,
                len(snap.invalid),
                [line.lineno for line in snap.invalid],
            )
        return snap

    def training_entries(self) -> list[dict]:
        """Entradas elegíveis a treino: o snapshot sem os casos do corpus de avaliação."""
        reserved = eval_ids(self.data_dir)
        return [e for e in self.snapshot().entries if str(e.get("id")) not in reserved]

    def audio_path(self, entry: Mapping) -> Path | None:
        """WAV da entrada (``audio/<id>.wav`` nas antigas sem o campo); ``None`` se o
        caminho sair do dataset (absoluto ou com ``..``) — nunca lê nem apaga fora dele."""
        rel = entry.get("audio") or f"audio/{entry.get('id')}.wav"
        path = (self.data_dir / str(rel)).resolve()
        return path if path.is_relative_to(self.data_dir.resolve()) else None

    # --------------------------------------------------------------------- escrita
    def append(
        self,
        entry: Mapping,
        audio=None,
        sample_rate: int = config.SAMPLE_RATE,
        *,
        timeout: float | None = None,
    ) -> str:
        """Acrescenta uma entrada (e o WAV dela, se ``audio``) sob o lock; devolve o ID.

        Sem ``id``, gera um com ``new_entry_id()``. O WAV é criado em modo exclusivo —
        nunca sobrescreve outro ditado — e sai de novo se a linha não puder ser gravada.
        ``timeout`` encurta a espera pelo lock (o salvamento antes da colagem não pode
        segurar o ditado).
        """
        entry = dict(entry)
        entry_id = str(entry.setdefault("id", new_entry_id()))
        with self.locked(timeout):
            wav = None
            if audio is not None:
                entry.setdefault("audio", f"audio/{entry_id}.wav")
                wav = self.audio_path(entry)
                if wav is None:
                    raise StorageError(f"caminho de áudio fora do dataset: {entry['audio']}")
                self._write_wav(wav, audio, sample_rate)
            try:
                self._append_line(json.dumps(entry, ensure_ascii=False))
            except BaseException:
                if wav is not None:
                    with contextlib.suppress(OSError):
                        wav.unlink()
                raise
        return entry_id

    def update(self, entry_id: str, fields: Mapping) -> dict:
        """Mescla ``fields`` na entrada ``entry_id``, relendo o arquivo sob o lock."""
        entry_id = str(entry_id)
        with self.locked():
            records = _records(self._read_raw())
            record = next((r for r in records if _has_id(r, entry_id)), None)
            if record is None:
                raise EntryNotFound(f"entrada {entry_id} não encontrada")
            record.entry.update(fields)
            record.changed = True
            self._write_records(records)
            return dict(record.entry)

    def mark_interrupted(self) -> int:
        """Entregas que ficaram ``pending`` passam a ``unknown``; devolve quantas mudaram.

        Só a bandeja cria ``pending`` (salva antes de colar e atualiza logo depois). Se o
        processo morreu entre as duas escritas, não dá para saber se o texto chegou ao
        app — a entrada fica ``unknown`` e nada é colado de novo sozinho. Chame na
        partida da bandeja, antes de o worker processar algum ditado.
        """
        if not self.metadata_file.exists():
            return 0
        with self.locked():
            records = _records(self._read_raw())
            changed = 0
            for record in records:
                delivery = record.entry.get("delivery") if record.entry else None
                if isinstance(delivery, dict) and delivery.get("state") == DELIVERY_PENDING:
                    record.entry["delivery"] = {**delivery, "state": DELIVERY_UNKNOWN}
                    record.changed = True
                    changed += 1
            if changed:
                self._write_records(records)
        return changed

    def delete(self, entry_id: str) -> dict:
        """Remove a entrada e o WAV dela; as demais linhas (inclusive ilegíveis) ficam."""
        entry_id = str(entry_id)
        with self.locked():
            records = _records(self._read_raw())
            index = next((i for i, r in enumerate(records) if _has_id(r, entry_id)), None)
            if index is None:
                raise EntryNotFound(f"entrada {entry_id} não encontrada")
            removed = records.pop(index).entry
            self._write_records(records)
            self._unlink_audio(removed)
        return removed

    def delete_all(self) -> dict:
        """Apaga todas as entradas (inclusive linhas ilegíveis) e todos os WAVs.

        Sob o lock nenhum áudio está "em voo" (WAV e linha andam juntos); um ditado
        salvo depois de o lock ser solto fica intacto. Devolve as contagens removidas.
        """
        if not self.data_dir.exists():
            return {"entries": 0, "invalid_lines": 0, "audio": 0}
        with self.locked():
            snap = parse(self._read_raw())
            try:
                _retry_permission(lambda: self.metadata_file.unlink(missing_ok=True))
            except OSError as exc:
                raise StorageError(f"não foi possível apagar o histórico: {exc}") from exc
            removed_audio = 0
            if self.audio_dir.is_dir():
                for path in self.audio_dir.iterdir():
                    if path.is_file() and path.suffix.lower() == ".wav":
                        try:
                            path.unlink()
                            removed_audio += 1
                        except OSError:
                            logger.warning("Áudio não removido: %s", path)
        return {
            "entries": len(snap.entries),
            "invalid_lines": len(snap.invalid),
            "audio": removed_audio,
        }

    # ------------------------------------------------------------------ internos
    def _write_wav(self, path: Path, audio, sample_rate: int) -> None:
        import numpy as np
        import soundfile as sf  # lazy: só quem grava áudio paga o import

        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(path, "xb") as f:  # criação exclusiva: nunca sobrescreve
                sf.write(f, np.asarray(audio, dtype=np.float32), sample_rate, format="WAV")
        except FileExistsError as exc:
            raise StorageError(f"já existe um áudio com o ID {path.stem}") from exc
        except BaseException:
            with contextlib.suppress(OSError):
                path.unlink()
            raise

    def _append_line(self, line: str) -> None:
        """Acrescenta uma linha no terminador do arquivo, isolando uma linha parcial."""
        newline, needs_break = "\n", False
        try:
            with open(self.metadata_file, "rb") as f:
                head = f.read(65536)
                cut = head.find(b"\n")
                if cut > 0 and head[cut - 1 : cut] == b"\r":
                    newline = "\r\n"
                if f.seek(0, os.SEEK_END):
                    f.seek(-1, os.SEEK_END)
                    needs_break = f.read(1) != b"\n"  # queda no meio da última gravação
        except FileNotFoundError:
            pass
        data = (newline if needs_break else "") + line + newline
        try:
            with open(self.metadata_file, "ab") as f:
                f.write(data.encode("utf-8", errors="surrogateescape"))
                f.flush()  # sem fsync: o salvamento fica no caminho até a colagem (A2)
        except OSError as exc:
            raise StorageError(f"não foi possível gravar o histórico: {exc}") from exc

    def _write_records(self, records: list[_Record]) -> None:
        """Regrava o arquivo inteiro: temporário único + fsync + ``os.replace``."""
        newline = _newline_of([r.raw for r in records if r.raw])
        chunks = []
        for record in records:
            if record.changed or record.raw is None:
                chunks.append(json.dumps(record.entry, ensure_ascii=False) + newline)
            elif record.raw.endswith("\n"):
                chunks.append(record.raw)  # intocada: sai idêntica
            else:
                chunks.append(record.raw + newline)  # a parcial deixa de ser a última
        tmp = self.metadata_file.with_name(
            f"{self.metadata_file.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        )
        try:
            with open(tmp, "wb") as f:
                f.write("".join(chunks).encode("utf-8", errors="surrogateescape"))
                f.flush()
                os.fsync(f.fileno())
            _retry_permission(os.replace, tmp, self.metadata_file)
        except OSError as exc:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)
            raise StorageError(f"não foi possível gravar o histórico: {exc}") from exc
        except BaseException:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)
            raise

    def _unlink_audio(self, entry: Mapping) -> None:
        path = self.audio_path(entry)
        if path is None:
            logger.warning("Áudio fora do dataset ignorado: %r", entry.get("audio"))
            return
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Áudio não removido: %s", path)


def _has_id(record: _Record, entry_id: str) -> bool:
    return record.entry is not None and str(record.entry.get("id")) == entry_id
