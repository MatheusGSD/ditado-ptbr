"""Progresso do preparo do modelo (download na 1ª vez + carregamento a cada início).

Lógica pura, sem torch/transformers: o ``model.load_model`` informa etapas e
frações, e este módulo converte isso em um único payload (``PAYLOAD_KEYS``) que o
app publica no ``status.json`` para a janela desenhar a barra (a janela roda noutro
processo, sem o modelo).

As bibliotecas do Hugging Face reportam progresso via classes ``tqdm``;
``make_tqdm`` gera uma classe compatível (o mínimo usado por ``snapshot_download``,
``thread_map`` e o loop "Loading weights" do transformers) que só repassa
contadores ao reporter — não imprime nada.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

# Etapas do carregamento → (início, fim) na barra, proporcionais ao tempo medido
# num início típico (Arc/XPU, cache quente: libs ~2–7 s, processor ~1–4 s, pesos
# ~1 s, envio p/ GPU ~1,5 s, warmup ~2,5 s). Só "weights" tem progresso real
# (tensor a tensor); nas demais a janela anima dentro da faixa (``stage_end``)
# sem nunca passar do fim antes da confirmação.
LOAD_STAGES: dict[str, tuple[float, float]] = {
    "libs": (0.00, 0.30),
    "processor": (0.30, 0.45),
    "weights": (0.45, 0.65),
    "device": (0.65, 0.80),
    "adapter": (0.80, 0.82),
    "warmup": (0.82, 1.00),
}

STAGE_LABELS: dict[str, str] = {
    "libs": "iniciando as bibliotecas de IA",
    "processor": "lendo a configuração",
    "weights": "lendo os pesos do disco",
    "device": "enviando para o processador",
    "adapter": "aplicando seu adapter pessoal",
    "warmup": "aquecendo o modelo",
}

# Toda chave que ``LoadProgress.snapshot`` pode devolver: é o progresso que o status.json
# carrega até a janela (``wisprflow.ipc`` só repassa estas).
PAYLOAD_KEYS = (
    "phase",
    "progress",
    "stage",
    "stage_label",
    "stage_end",
    "bytes_done",
    "bytes_total",
)


def overall(stage: str, frac: float = 0.0) -> float:
    """Fração global (0–1) do carregamento, dada a etapa e a fração dentro dela."""
    start, end = LOAD_STAGES[stage]
    frac = min(max(frac, 0.0), 1.0)
    return start + (end - start) * frac


def format_bytes(n: float) -> str:
    """Tamanho legível em PT-BR (vírgula decimal): 1536 → '1,5 KB'."""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}".replace(".", ",")
        n /= 1024
    return f"{n:.1f} GB"  # inalcançável; satisfaz o type checker


class LoadProgress:
    """Acumula o estado do preparo e publica payloads com limitação de frequência.

    ``emit(payload)`` é chamado no máximo a cada ``min_interval`` s — exceto em
    troca de fase/etapa e no fim, que sempre publicam (a janela nunca perde uma
    transição). Thread-safe: o download atualiza de várias threads.
    """

    def __init__(
        self,
        emit: Callable[[dict], None],
        *,
        min_interval: float = 0.25,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._emit = emit
        self._min_interval = min_interval
        self._clock = clock
        self._lock = threading.Lock()
        self._last_emit = float("-inf")
        self._last_key: tuple | None = None
        self.phase = "load"
        self.stage = "libs"
        self.progress = 0.0
        self.bytes_done = 0
        self.bytes_total = 0

    # --- Download (1ª execução) ---

    def download(self, done: float, total: float) -> None:
        with self._lock:
            self.phase = "download"
            self.stage = "download"
            # O backend Xet conta alguns % a mais que o tamanho final (bytes de
            # transferência); limita ao total p/ não exibir "3,1 GB de 3,0 GB".
            if total > 0:
                done = min(done, total)
            self.bytes_done = int(done)
            self.bytes_total = int(total)
            self.progress = min(done / total, 1.0) if total > 0 else 0.0
            self._maybe_emit(force=total > 0 and done >= total)

    # --- Carregamento (todo início) ---

    def stage_progress(self, stage: str, frac: float = 0.0) -> None:
        with self._lock:
            self.phase = "load"
            self.stage = stage
            self.progress = overall(stage, frac)
            self._maybe_emit(force=frac >= 1.0)

    def snapshot(self) -> dict:
        payload = {
            "phase": self.phase,
            "progress": round(self.progress, 4),
            "stage": self.stage,
            "stage_label": STAGE_LABELS.get(self.stage, ""),
        }
        if self.stage in LOAD_STAGES:
            payload["stage_end"] = LOAD_STAGES[self.stage][1]
        if self.phase == "download":
            payload["bytes_done"] = self.bytes_done
            payload["bytes_total"] = self.bytes_total
        return payload

    def _maybe_emit(self, *, force: bool = False) -> None:
        key = (self.phase, self.stage)
        now = self._clock()
        if not force and key == self._last_key and now - self._last_emit < self._min_interval:
            return
        self._last_key = key
        self._last_emit = now
        try:
            self._emit(self.snapshot())
        except Exception:
            pass  # progresso é cosmético: nunca derruba o carregamento


def make_tqdm(on_update: Callable[[float, float], None], *, unit: str | None = None) -> type:
    """Classe estilo ``tqdm`` que chama ``on_update(n, total)`` a cada avanço.

    Com ``unit``, só barras dessa unidade reportam (o ``snapshot_download`` cria
    uma barra de bytes, ``unit="B"``, e outra de arquivos com a mesma classe).

    Cobre o que o Hugging Face usa: iteração, ``update``, ``total`` ajustável
    (o download soma o tamanho de cada arquivo à medida que descobre),
    context manager e ``get_lock``/``set_lock`` (exigidos por ``thread_map``).
    """

    class _ProgressTqdm:
        _lock = threading.RLock()

        def __init__(self, iterable=None, *args, **kwargs):
            self.iterable = iterable
            self.n = kwargs.get("initial", 0) or 0
            total = kwargs.get("total")
            if total is None and iterable is not None:
                try:
                    total = len(iterable)
                except TypeError:
                    total = None
            self.total = total or 0
            self.desc = kwargs.get("desc", "")
            self._silent = unit is not None and kwargs.get("unit", "it") != unit

        def _report(self):
            if not self._silent:
                on_update(self.n, self.total)

        def __iter__(self):
            for item in self.iterable or ():
                yield item
                self.update(1)

        def __len__(self):
            return int(self.total)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()

        def update(self, n=1):
            with self._lock:
                self.n += n or 0
            self._report()

        def refresh(self, *args, **kwargs):
            self._report()

        def close(self):
            pass

        def set_description(self, desc=None, refresh=True):
            self.desc = desc or ""

        def set_postfix(self, *args, **kwargs):
            pass

        def set_postfix_str(self, *args, **kwargs):
            pass

        def reset(self, total=None):
            self.n = 0
            if total is not None:
                self.total = total

        @classmethod
        def get_lock(cls):
            return cls._lock

        @classmethod
        def set_lock(cls, lock):
            pass

    return _ProgressTqdm
