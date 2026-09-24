"""Backup consistente do dataset: ``metadata.jsonl`` + áudios referenciados (dev-tooling).

Fotografa o histórico ANTES de mudanças de armazenamento (docs/PLANO_PROXIMOS_PASSOS.md,
A0/A1): copia os bytes exatos do ``metadata.jsonl`` e cada áudio que ele referencia, e
grava um ``manifest.json`` com o SHA-256 de tudo. Recusa rodar com o app aberto — a
bandeja acrescenta ao metadata e a janela o regrava (locks ``app.lock``/``window.lock``).

Uso:
    python scripts/backup_dataset.py                                  # → backups/dataset-<ts>/
    python scripts/backup_dataset.py --verify backups/dataset-<ts>
    python scripts/backup_dataset.py --restore backups/dataset-<ts> --to <pasta-vazia>

A restauração só escreve numa pasta inexistente ou vazia: nunca sobrescreve um dataset
em uso. Para voltar a um backup, mova o dataset atual para o lado antes de restaurar.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))  # importa o wisprflow como biblioteca

from wisprflow import config, settings  # noqa: E402

DEFAULT_DEST = ROOT / "backups"
METADATA = "metadata.jsonl"
MANIFEST = "manifest.json"
LOCK_FILES = ("app.lock", "window.lock")


class BackupError(RuntimeError):
    """Backup ou restauração recusados/inconsistentes (mensagem pronta para o usuário)."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_join(base: Path, rel: str) -> Path | None:
    """``base/rel`` se continuar dentro de ``base``; ``None`` para absoluto ou ``..``."""
    path = (base / rel).resolve()
    return path if path.is_relative_to(base.resolve()) else None


def live_locks(data_dir: Path) -> list[str]:
    """Locks do app/janela em ``data_dir`` cujo PID ainda está vivo."""
    alive = []
    for name in LOCK_FILES:
        try:
            pid = int((data_dir / name).read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            continue
        if settings.pid_alive(pid):
            alive.append(f"{name} (PID {pid})")
    return alive


def parse_metadata(raw: bytes) -> tuple[list[dict], list[int]]:
    """Entradas válidas + números das linhas inválidas (nada é descartado em silêncio)."""
    entries: list[dict] = []
    invalid: list[int] = []
    for number, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            invalid.append(number)
            continue
        if isinstance(obj, dict):
            entries.append(obj)
        else:
            invalid.append(number)
    return entries, invalid


def referenced_audio(entries: list[dict]) -> list[str]:
    """Caminhos relativos de áudio citados pelas entradas, sem repetição, na ordem."""
    refs: dict[str, None] = {}
    for entry in entries:
        rel = entry.get("audio")
        if isinstance(rel, str) and rel:
            refs.setdefault(rel, None)
    return list(refs)


def _git_commit() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.stdout.strip() or None


def create_backup(data_dir: Path, dest_root: Path, *, stamp: str | None = None) -> Path:
    """Copia metadata + áudios referenciados para ``dest_root/dataset-<stamp>``."""
    data_dir = Path(data_dir)
    alive = live_locks(data_dir)
    if alive:
        raise BackupError("feche o Wisprflow antes do backup (bandeja → Sair): " + ", ".join(alive))
    meta_path = data_dir / METADATA
    if not meta_path.is_file():
        raise BackupError(f"sem {METADATA} em {data_dir}")

    raw = meta_path.read_bytes()
    entries, invalid = parse_metadata(raw)
    dest = Path(dest_root) / f"dataset-{stamp or time.strftime('%Y%m%d-%H%M%S')}"
    dest.mkdir(parents=True, exist_ok=False)  # nunca mistura com um backup anterior
    try:
        (dest / METADATA).write_bytes(raw)
        files = [{"path": METADATA, "bytes": len(raw), "sha256": _sha256(raw)}]
        missing: list[str] = []
        unsafe: list[str] = []
        refs = referenced_audio(entries)
        for rel in refs:
            src, out = _safe_join(data_dir, rel), _safe_join(dest, rel)
            if src is None or out is None:
                unsafe.append(rel)
                continue
            if not src.is_file():
                missing.append(rel)
                continue
            data = src.read_bytes()
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(data)
            shutil.copystat(src, out)
            files.append({"path": rel, "bytes": len(data), "sha256": _sha256(data)})

        # A cópia só vale se ninguém escreveu no metadata enquanto ela acontecia.
        if meta_path.read_bytes() != raw or live_locks(data_dir):
            raise BackupError(f"{METADATA} mudou durante a cópia (app aberto?); backup descartado")

        audio_dir = data_dir / "audio"
        on_disk = (
            sorted(f"audio/{p.name}" for p in audio_dir.iterdir() if p.is_file())
            if audio_dir.is_dir()
            else []
        )
        manifest = {
            "format": 1,
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "source": str(data_dir.resolve()),
            "git_commit": _git_commit(),
            "entries": len(entries),
            "invalid_lines": invalid,
            "missing_audio": missing,
            "unsafe_paths": unsafe,
            # Áudios sem entrada no metadata: listados, não copiados (fora do histórico).
            "orphan_audio": [p for p in on_disk if p not in set(refs)],
            "total_bytes": sum(f["bytes"] for f in files),
            "files": files,
        }
        (dest / MANIFEST).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)  # sem backup pela metade
        raise
    return dest


def _load_manifest(backup_dir: Path) -> dict:
    try:
        return json.loads((Path(backup_dir) / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BackupError(f"manifesto ilegível em {backup_dir}: {exc}") from exc


def _check_files(base: Path, files: list[dict]) -> list[str]:
    problems = []
    for item in files:
        path = _safe_join(Path(base), item["path"])
        if path is None:
            problems.append(f"caminho inseguro: {item['path']}")
        elif not path.is_file():
            problems.append(f"faltando: {item['path']}")
        elif path.stat().st_size != item["bytes"] or _sha256(path.read_bytes()) != item["sha256"]:
            problems.append(f"conteúdo diferente: {item['path']}")
    return problems


def verify_backup(backup_dir: Path) -> list[str]:
    """Problemas encontrados no backup contra o próprio manifesto (vazio = íntegro)."""
    return _check_files(Path(backup_dir), _load_manifest(backup_dir)["files"])


def restore_backup(backup_dir: Path, target: Path) -> Path:
    """Restaura o backup em ``target`` (inexistente ou vazia) e confere os hashes."""
    backup_dir, target = Path(backup_dir), Path(target)
    problems = verify_backup(backup_dir)
    if problems:
        raise BackupError("backup não confere: " + "; ".join(problems[:5]))
    if target.exists() and any(target.iterdir()):
        raise BackupError(
            f"{target} não está vazia; a restauração nunca sobrescreve um dataset "
            "(mova o atual para o lado antes)"
        )
    files = _load_manifest(backup_dir)["files"]
    for item in files:
        src, out = _safe_join(backup_dir, item["path"]), _safe_join(target, item["path"])
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, out)
    problems = _check_files(target, files)
    if problems:
        raise BackupError("restauração não confere: " + "; ".join(problems[:5]))
    return target


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    parser = argparse.ArgumentParser(description="Backup consistente do dataset do Wisprflow.")
    parser.add_argument("--source", type=Path, default=config.DATA_DIR, help="dataset de origem")
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST, help="pasta dos backups")
    parser.add_argument("--verify", type=Path, metavar="BACKUP", help="confere um backup")
    parser.add_argument("--restore", type=Path, metavar="BACKUP", help="restaura um backup")
    parser.add_argument("--to", type=Path, metavar="PASTA", help="destino vazio da restauração")
    args = parser.parse_args(argv)

    try:
        if args.verify:
            problems = verify_backup(args.verify)
            for problem in problems:
                print(f"  - {problem}")
            print("íntegro" if not problems else f"{len(problems)} problema(s)")
            return 1 if problems else 0
        if args.restore:
            if not args.to:
                parser.error("--restore exige --to <pasta vazia>")
            print(f"restaurado e conferido em {restore_backup(args.restore, args.to)}")
            return 0
        dest = create_backup(args.source, args.dest)
    except BackupError as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1
    manifest = _load_manifest(dest)
    print(f"backup em {dest}")
    print(
        f"  entradas: {manifest['entries']} | arquivos: {len(manifest['files'])}"
        f" | {manifest['total_bytes'] / 1e6:.1f} MB"
    )
    for key in ("invalid_lines", "missing_audio", "unsafe_paths", "orphan_audio"):
        if manifest[key]:
            print(f"  atenção — {key}: {manifest[key][:10]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
