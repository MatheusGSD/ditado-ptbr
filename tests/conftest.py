"""Configuração de testes.

Define WISPRFLOW_DATA_DIR para um diretório temporário ANTES de qualquer import
de ``wisprflow`` (o pytest importa este conftest cedo), garantindo que nenhum
teste toque o dataset/ real do usuário.
"""

import os
import tempfile

os.environ.setdefault("WISPRFLOW_DATA_DIR", tempfile.mkdtemp(prefix="wisprflow-test-"))
