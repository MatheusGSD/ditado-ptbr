"""Configuração de testes.

Aponta WISPRFLOW_DATA_DIR para um diretório temporário novo ANTES de qualquer import
de ``wisprflow`` (o pytest importa este conftest cedo), garantindo que nenhum
teste toque o dataset/ real do usuário. SOBRESCREVE um valor já presente no
ambiente: o app exporta a variável para o processo da janela, e um terminal aberto
a partir dele (ou um perfil de shell) faria a suíte rodar sobre o dataset real.
"""

import os
import tempfile

os.environ["WISPRFLOW_DATA_DIR"] = tempfile.mkdtemp(prefix="wisprflow-test-")
