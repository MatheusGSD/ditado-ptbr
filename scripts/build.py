"""Empacota o Wisprflow num executável via PyInstaller (por SO).

Uso:
    pip install -e .[build]
    python scripts/build.py

Saída (onedir): dist/WisprflowLocal/
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SPEC = Path(__file__).resolve().parent.parent / "packaging" / "WisprflowLocal.spec"


def main() -> None:
    if not SPEC.exists():
        raise SystemExit(f"Spec não encontrado: {SPEC}")
    cmd = [sys.executable, "-m", "PyInstaller", str(SPEC), "--clean", "--noconfirm"]
    print("Executando:", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)
    print("\nBuild concluído. Veja dist/WisprflowLocal/")


if __name__ == "__main__":
    main()
