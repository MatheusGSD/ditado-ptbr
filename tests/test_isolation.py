"""A suíte nunca roda sobre o dataset real do usuário (ver ``tests/conftest.py``)."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import wisprflow.config as config

CONFTEST = Path(__file__).with_name("conftest.py")


def test_suite_usa_pasta_temporaria_nova():
    data_dir = config.DATA_DIR.resolve()
    assert data_dir.name.startswith("wisprflow-test-")
    assert Path(tempfile.gettempdir()).resolve() in data_dir.parents


def test_conftest_sobrescreve_variavel_ja_definida(tmp_path):
    # Simula um terminal herdado da janela do app, que exporta WISPRFLOW_DATA_DIR
    # apontando para o dataset real (ui.launch_window).
    real = tmp_path / "dataset-real"
    code = (
        f"import runpy; runpy.run_path({str(CONFTEST)!r}); "
        "from wisprflow import config; print(config.DATA_DIR)"
    )
    env = {**os.environ, "WISPRFLOW_DATA_DIR": str(real)}
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    )
    seen = Path(out.stdout.strip())
    assert seen != real
    assert seen.name.startswith("wisprflow-test-")
    seen.rmdir()  # pasta vazia criada pelo subprocesso
