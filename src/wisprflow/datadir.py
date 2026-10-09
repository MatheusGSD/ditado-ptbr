"""Arquivos do app no diretório de dados — onde cada um fica e como ler/gravar JSON.

A bandeja e a janela são processos distintos que leem e gravam os mesmos arquivos em
``DATA_DIR``. Este módulo é o único lugar que sabe:

* **Onde** — ``DataDir(root)`` dá o caminho de cada arquivo/pasta sob ``root``; sem
  ``root``, usa o ``config.DATA_DIR`` lido na construção. Nada é criado. Os stores
  (``settings``, ``dictionary``, ``snippets``, ``storage.HistoryStore``) montam um
  ``DataDir()`` na hora do uso, nunca na importação, então trocar ``config.DATA_DIR``
  redireciona todos de uma vez (é o que a fixture ``data_dir`` dos testes faz).
* **Ler** — ``read_json(path, kind)``: o conteúdo se for um ``kind`` (``dict`` ou
  ``list``); senão ``kind()`` vazio. Arquivo ausente, preso, corrompido ou de outro
  tipo não levanta: quem lê a cada ditado (dicionário, snippets) nunca derruba o ditado.
* **Gravar** — ``write_json(path, data)``: temporário de nome único + ``os.replace``
  com novas tentativas curtas (``retry_permission``) quando alguém segura o destino no
  Windows — o outro processo lendo, o OneDrive, o antivírus. Quem lê vê o conteúdo
  antigo ou o novo, nunca um pela metade, e dois gravadores não disputam o mesmo
  temporário.

Sem lock: quem precisa de ler–mesclar–gravar entre processos (``settings``, o
histórico) põe o próprio lock em volta. Só stdlib + ``config``; nada de torch/áudio.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
import uuid
from pathlib import Path

from . import config

_REPLACE_ATTEMPTS = 10
_REPLACE_BACKOFF_S = 0.05
# Leitura que cruza uma troca (``os.replace``) no Windows: preso por instantes.
_READ_ATTEMPTS = 5
_READ_BACKOFF_S = 0.01


class DataDir:
    """Caminhos dos arquivos do app sob ``root`` (padrão: ``config.DATA_DIR``, lido agora)."""

    def __init__(self, root: str | Path | None = None):
        self.root = Path(root) if root is not None else config.DATA_DIR
        # Preferências (settings.py) e canal entre a bandeja e a janela (ipc.py).
        self.settings_file = self.root / "settings.json"
        self.settings_lock = self.root / "settings.lock"
        self.runtime_file = self.root / "runtime.json"
        self.status_file = self.root / "status.json"
        self.window_lock = self.root / "window.lock"
        self.window_cmd_file = self.root / "window_cmd.json"
        self.app_lock = self.root / "app.lock"
        # Dados do usuário editados na janela e lidos pela bandeja a cada ditado.
        self.dictionary_file = self.root / "dictionary.json"
        self.dismissed_file = self.root / "dictionary_dismissed.json"  # sugestões dispensadas
        self.snippets_file = self.root / "snippets.json"
        # Histórico (storage.HistoryStore) e treino.
        self.metadata_file = self.root / "metadata.jsonl"
        self.metadata_lock = self.root / "metadata.lock"
        self.audio_dir = self.root / "audio"
        self.eval_dir = self.root / "eval"  # corpus de avaliação (docs/AVALIACAO.md)
        self.adapter_dir = self.root / "adapter"  # LoRA carregado na partida
        self.sentences_file = self.root / "sentences_queue.json"  # fila da leitura guiada


def read_json(path: str | Path, kind: type = dict):
    """Conteúdo JSON de ``path`` se for um ``kind`` (``dict`` ou ``list``); senão ``kind()``.

    Arquivo ausente, preso por outro programa, ilegível (JSON ou UTF-8 inválido) ou com
    outro tipo na raiz devolvem ``kind()`` vazio — um objeto novo a cada chamada.

    Preso (``PermissionError``) ganha novas tentativas curtas (~50 ms no total): no
    Windows, ler no instante em que o outro processo troca o arquivo falha por um
    momento, e o vazio ali valeria como "preferências no padrão" (o watcher da bandeja
    trocaria o atalho pelo padrão até a próxima mudança).
    """
    for attempt in range(_READ_ATTEMPTS):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            break
        except PermissionError:
            if attempt == _READ_ATTEMPTS - 1:
                return kind()
            time.sleep(_READ_BACKOFF_S)
        except (OSError, ValueError):
            return kind()
    return data if isinstance(data, kind) else kind()


def write_json(path: str | Path, data) -> None:
    """Grava ``data`` como JSON em ``path`` de forma atômica (UTF-8, ``indent=2``).

    Cria as pastas que faltarem. O temporário (mesmo diretório, nome único por
    processo e chamada) some em qualquer desfecho. Levanta ``OSError`` se não conseguir
    gravar — inclusive ``PermissionError`` se o destino seguir preso após as novas
    tentativas — e ``TypeError`` se ``data`` não for serializável; nos dois casos o
    arquivo anterior fica intacto.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        retry_permission(os.replace, tmp, path)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)


def retry_permission(action, *args) -> None:
    """Executa ``action(*args)`` com novas tentativas curtas em ``PermissionError``.

    No Windows, quem segura o arquivo aberto (outro processo lendo, OneDrive, antivírus,
    indexador) faz ``os.replace``/``unlink`` falhar por instantes. Desiste após ~0,5 s
    e propaga o último ``PermissionError``; outros erros passam direto.
    """
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            action(*args)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(_REPLACE_BACKOFF_S)
