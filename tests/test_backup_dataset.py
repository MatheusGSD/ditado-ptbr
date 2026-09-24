"""Backup/restauração do dataset (``scripts/backup_dataset.py``) — só arquivos em tmp_path."""

import importlib.util
import json
import os
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backup_dataset.py"
_spec = importlib.util.spec_from_file_location("backup_dataset", _SCRIPT)
bd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bd)


def _dataset(root: Path) -> Path:
    """Dataset com 2 áudios referenciados, 1 referência sem arquivo e 1 áudio órfão."""
    data = root / "dataset"
    (data / "audio").mkdir(parents=True)
    entries = [
        {"id": "1", "audio": "audio/1.wav", "transcription": "um"},
        {"id": "2", "audio": "audio/2.wav", "transcription": "dois"},
        {"id": "3", "audio": "audio/3.wav", "transcription": "sem arquivo"},
    ]
    (data / "metadata.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8"
    )
    (data / "audio" / "1.wav").write_bytes(b"RIFF-um")
    (data / "audio" / "2.wav").write_bytes(b"RIFF-dois")
    (data / "audio" / "9.wav").write_bytes(b"RIFF-orfao")
    return data


def _manifest(dest: Path) -> dict:
    return json.loads((dest / "manifest.json").read_text(encoding="utf-8"))


def _append(data: Path, line: str) -> None:
    with open(data / "metadata.jsonl", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def test_backup_copia_metadata_e_audios_referenciados(tmp_path):
    data = _dataset(tmp_path)
    dest = bd.create_backup(data, tmp_path / "backups", stamp="t")

    assert dest == tmp_path / "backups" / "dataset-t"
    assert (dest / "metadata.jsonl").read_bytes() == (data / "metadata.jsonl").read_bytes()
    assert (dest / "audio" / "1.wav").read_bytes() == b"RIFF-um"
    assert (dest / "audio" / "2.wav").read_bytes() == b"RIFF-dois"
    assert not (dest / "audio" / "9.wav").exists()  # órfão: listado, não copiado
    manifest = _manifest(dest)
    assert manifest["entries"] == 3
    assert manifest["missing_audio"] == ["audio/3.wav"]
    assert manifest["orphan_audio"] == ["audio/9.wav"]
    assert bd.verify_backup(dest) == []


def test_backup_recusa_com_app_aberto(tmp_path):
    data = _dataset(tmp_path)
    (data / "app.lock").write_text(str(os.getpid()), encoding="utf-8")  # PID vivo

    with pytest.raises(bd.BackupError, match="feche o Wisprflow"):
        bd.create_backup(data, tmp_path / "backups", stamp="t")
    assert not (tmp_path / "backups" / "dataset-t").exists()


def test_lock_de_processo_encerrado_nao_bloqueia(tmp_path, monkeypatch):
    data = _dataset(tmp_path)
    (data / "window.lock").write_text("424242", encoding="utf-8")
    monkeypatch.setattr(bd.settings, "pid_alive", lambda pid: False)

    assert bd.create_backup(data, tmp_path / "backups", stamp="t").is_dir()


def test_backup_descartado_se_o_metadata_muda_durante_a_copia(tmp_path, monkeypatch):
    data = _dataset(tmp_path)
    original = bd.referenced_audio

    def grava_no_meio(entries):
        _append(data, json.dumps({"id": "4"}))
        return original(entries)

    monkeypatch.setattr(bd, "referenced_audio", grava_no_meio)
    with pytest.raises(bd.BackupError, match="mudou durante a cópia"):
        bd.create_backup(data, tmp_path / "backups", stamp="t")
    assert not (tmp_path / "backups" / "dataset-t").exists()


def test_linha_invalida_e_preservada_e_informada(tmp_path):
    data = _dataset(tmp_path)
    _append(data, '{"id": "5", "audio": ')  # linha truncada

    dest = bd.create_backup(data, tmp_path / "backups", stamp="t")
    assert (dest / "metadata.jsonl").read_bytes() == (data / "metadata.jsonl").read_bytes()
    assert _manifest(dest)["invalid_lines"] == [4]


def test_caminho_de_audio_fora_do_dataset_nao_e_copiado(tmp_path):
    data = _dataset(tmp_path)
    (tmp_path / "fora.wav").write_bytes(b"fora")
    _append(data, json.dumps({"id": "6", "audio": "../fora.wav"}))

    manifest = _manifest(bd.create_backup(data, tmp_path / "backups", stamp="t"))
    assert manifest["unsafe_paths"] == ["../fora.wav"]
    assert all(".." not in f["path"] for f in manifest["files"])


def test_backup_existente_nunca_e_misturado_nem_apagado(tmp_path):
    data = _dataset(tmp_path)
    first = bd.create_backup(data, tmp_path / "backups", stamp="t")

    with pytest.raises(FileExistsError):
        bd.create_backup(data, tmp_path / "backups", stamp="t")
    assert bd.verify_backup(first) == []


def test_verify_detecta_arquivo_alterado_ou_ausente(tmp_path):
    dest = bd.create_backup(_dataset(tmp_path), tmp_path / "backups", stamp="t")
    (dest / "audio" / "1.wav").write_bytes(b"RIFF-outro")
    (dest / "audio" / "2.wav").unlink()

    assert bd.verify_backup(dest) == ["conteúdo diferente: audio/1.wav", "faltando: audio/2.wav"]


def test_restauracao_reproduz_o_backup_numa_pasta_nova(tmp_path):
    data = _dataset(tmp_path)
    dest = bd.create_backup(data, tmp_path / "backups", stamp="t")

    target = bd.restore_backup(dest, tmp_path / "restaurado")
    assert (target / "metadata.jsonl").read_bytes() == (data / "metadata.jsonl").read_bytes()
    assert (target / "audio" / "1.wav").read_bytes() == b"RIFF-um"
    assert (target / "audio" / "2.wav").read_bytes() == b"RIFF-dois"


def test_restauracao_nunca_sobrescreve_pasta_com_conteudo(tmp_path):
    data = _dataset(tmp_path)
    dest = bd.create_backup(data, tmp_path / "backups", stamp="t")
    before = (data / "metadata.jsonl").read_bytes()

    with pytest.raises(bd.BackupError, match="não está vazia"):
        bd.restore_backup(dest, data)
    assert (data / "metadata.jsonl").read_bytes() == before


def test_restauracao_recusa_backup_corrompido(tmp_path):
    dest = bd.create_backup(_dataset(tmp_path), tmp_path / "backups", stamp="t")
    (dest / "metadata.jsonl").write_text("adulterado\n", encoding="utf-8")

    with pytest.raises(bd.BackupError, match="backup não confere"):
        bd.restore_backup(dest, tmp_path / "restaurado")
    assert not (tmp_path / "restaurado").exists()
