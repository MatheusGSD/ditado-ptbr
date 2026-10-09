"""Configuração de testes.

Aponta WISPRFLOW_DATA_DIR para um diretório temporário novo ANTES de qualquer import
de ``wisprflow`` (o pytest importa este conftest cedo), garantindo que nenhum
teste toque o dataset/ real do usuário. SOBRESCREVE um valor já presente no
ambiente: o app exporta a variável para o processo da janela, e um terminal aberto
a partir dele (ou um perfil de shell) faria a suíte rodar sobre o dataset real.

A fixture ``data_dir`` isola um teste numa pasta própria (``tmp_path``) — um movimento
só, porque todo arquivo do app é resolvido por ``wisprflow.datadir.DataDir()`` a partir
de ``config.DATA_DIR`` na hora do uso.
"""

import os
import tempfile

import pytest

os.environ["WISPRFLOW_DATA_DIR"] = tempfile.mkdtemp(prefix="wisprflow-test-")


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """Diretório de dados do app = ``tmp_path`` (settings, dicionário, histórico...)."""
    from wisprflow import config

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    return tmp_path
