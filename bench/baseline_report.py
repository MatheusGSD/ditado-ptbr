"""Baseline reproduzível do ambiente (dev-tooling) — plano A0.

Registra, SEM chaves de API: versões das libs, revisão Git, revisão dos pesos do ASR no
cache do Hugging Face, dispositivo, presença do adapter, configuração de modelos
(settings + padrões do código + .env + lineup do bench), um retrato do dataset e a
telemetria agregada (a mesma saída de ``bench/latency_report.py``). Nenhum texto de
ditado entra no relatório: só contagens, durações e hashes.

Uso:  python bench/baseline_report.py                 # → bench/results/baseline_<ts>.md + .json
      python bench/baseline_report.py --no-torch      # não sonda o dispositivo (não importa torch)
      python bench/baseline_report.py --remote        # compara o cache com o HEAD no Hub
      python bench/baseline_report.py --hash-weights  # + SHA-256 dos pesos (lê ~3 GB)
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import hashlib
import importlib.metadata as md
import io
import json
import os
import platform
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))  # importa o wisprflow como biblioteca

import latency_report  # noqa: E402  (bench/, mesmo diretório)
import lineup  # noqa: E402

from wisprflow import (  # noqa: E402
    __version__,
    config,
    history,
    ipc,
    polish,
    polish_local,
    settings,
    storage,
)
from wisprflow.datadir import DataDir  # noqa: E402
from wisprflow.model import MODEL_FILES  # noqa: E402  (liga HF_HUB_OFFLINE: só lê o cache)

PACKAGES = [
    "torch",
    "transformers",
    "huggingface-hub",
    "peft",
    "accelerate",
    "datasets",
    "numpy",
    "sounddevice",
    "soundfile",
    "pywebview",
    "pythonnet",
    "silero-vad",
    "openai",
    "python-dotenv",
    "jiwer",
    "librosa",
    "pytest",
    "ruff",
]
# Preferências que mudam modelo/latência/segmentação. A chave de API vira "definida"/"vazia".
SETTINGS_KEYS = [
    "device",
    "polish_enabled",
    "polish_provider",
    "openrouter_model",
    "local_endpoint",
    "local_model",
    "embedded_model",
    "live_preview",
    "vad_threshold",
    "vad_min_silence_ms",
    "vad_min_speech_ms",
]
GENERATOR_SRC = ROOT / "src" / "wisprflow" / "training" / "adaptive_generator.py"


def _git(*args: str) -> str | None:
    try:
        out = subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.strip()


def git_info() -> dict:
    status = _git("status", "--porcelain")
    return {
        "commit": _git("rev-parse", "HEAD"),
        "branch": _git("rev-parse", "--abbrev-ref", "HEAD"),
        "uncommitted": status.splitlines() if status else [],
    }


def packages() -> dict:
    out = {}
    for name in PACKAGES:
        try:
            out[name] = md.version(name)
        except md.PackageNotFoundError:
            out[name] = None
    return out


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(8 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def asr_cache(remote: bool, hash_weights: bool) -> dict:
    """Revisões do modelo ASR no cache do HF (+ SHA-256 dos pesos, local e publicado).

    O hash é calculado do arquivo: no Windows sem symlinks o cache guarda cópias reais
    em ``snapshots/`` e o nome do blob não é o SHA-256.
    """
    from huggingface_hub import scan_cache_dir

    out: dict = {"model_id": config.MODEL_ID, "download_patterns": MODEL_FILES, "revisions": []}
    try:
        repos = scan_cache_dir().repos
    except Exception as exc:  # noqa: BLE001 — cache ausente/ilegível não derruba o relatório
        out["error"] = repr(exc)
        repos = []
    for repo in repos:
        if repo.repo_type != "model" or repo.repo_id != config.MODEL_ID:
            continue
        for rev in repo.revisions:
            weights = next((f for f in rev.files if f.file_name == "model.safetensors"), None)
            entry = {
                "commit": rev.commit_hash,
                "refs": sorted(rev.refs),
                "files": {f.file_name: f.size_on_disk for f in rev.files},
            }
            if weights is not None and hash_weights:
                entry["model_safetensors_sha256"] = _sha256_file(weights.file_path)
            out["revisions"].append(entry)
    if remote:
        try:
            from huggingface_hub import HfApi

            from wisprflow.model import _online

            with _online():
                info = HfApi().model_info(config.MODEL_ID, files_metadata=True)
            out["remote_head"] = info.sha
            lfs = next(
                (s.lfs for s in info.siblings or [] if s.rfilename == "model.safetensors"), None
            )
            out["remote_model_safetensors_sha256"] = getattr(lfs, "sha256", None)
        except Exception as exc:  # noqa: BLE001
            out["remote_error"] = repr(exc)
    return out


def adapter_info() -> dict:
    adapter_dir = DataDir().adapter_dir
    cfg = adapter_dir / "adapter_config.json"
    if not cfg.exists():
        return {"present": False, "path": str(adapter_dir)}
    data = json.loads(cfg.read_text(encoding="utf-8"))
    return {
        "present": True,
        "path": str(adapter_dir),
        "base_model": data.get("base_model_name_or_path"),
        "peft_type": data.get("peft_type"),
        "r": data.get("r"),
        "files": sorted(p.name for p in adapter_dir.iterdir()),
    }


def device_info(probe: bool) -> dict:
    out = {
        "runtime_json": ipc.read_runtime(),  # retrato do último start do app
        "settings_device": settings.load_settings().get("device"),
        "WISPRFLOW_FORCE_CPU": os.getenv("WISPRFLOW_FORCE_CPU"),
    }
    if probe:
        try:
            import torch

            device = config.get_device()
            out["probe"] = {
                "torch": torch.__version__,
                "device": device,
                "name": config.get_device_name(device),
                "cuda_available": torch.cuda.is_available(),
                "xpu_available": bool(hasattr(torch, "xpu") and torch.xpu.is_available()),
            }
        except Exception as exc:  # noqa: BLE001
            out["probe"] = {"error": repr(exc)}
    return out


def _explicit(name: str) -> dict:
    """Origem de uma configuração explícita: variável de ambiente ou ``.env`` da raiz."""
    if os.getenv(name):
        return {"value": os.getenv(name), "source": "env"}
    value = polish._read_env_file_key(name)  # lê <cwd>/.env; main() roda na raiz
    return {"value": value, "source": ".env" if value else None}


def generator_default() -> str | None:
    """Padrão do gerador de frases, lido do fonte (importar o módulo carrega o .env)."""
    tree = ast.parse(GENERATOR_SRC.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
        if (
            isinstance(node, (ast.Assign, ast.AnnAssign))
            and any(getattr(t, "id", None) == "DEFAULT_MODEL" for t in targets)
            and isinstance(node.value, ast.Constant)
        ):
            return node.value.value
        if (  # forma antiga: os.getenv("OPENROUTER_MODEL", "<padrão>")
            isinstance(node, ast.Call)
            and getattr(node.func, "attr", None) == "getenv"
            and len(node.args) == 2
            and all(isinstance(a, ast.Constant) for a in node.args)
            and node.args[0].value == "OPENROUTER_MODEL"
        ):
            return node.args[1].value
    return None


def model_config() -> dict:
    stored = settings.load_settings()
    prefs = {key: stored.get(key) for key in SETTINGS_KEYS}
    prefs["openrouter_api_key"] = (
        "definida" if (stored.get("openrouter_api_key") or "").strip() else "vazia"
    )
    api_key = _explicit("OPENROUTER_API_KEY")
    # Escolhas vazias ("") valem o padrão do catálogo: o efetivo diz o que roda de fato.
    effective = polish.current(stored)
    return {
        "settings_json": prefs,
        "polish_effective": {
            "provider": effective.id,
            "model": effective.model,
            "endpoint": effective.endpoint or None,
        },
        "settings_file_exists": DataDir().settings_file.exists(),
        "code_defaults": {
            "asr_model_id": config.MODEL_ID,
            "polish_openrouter_model": polish.DEFAULT_MODEL,
            "polish_openrouter_timeout_s": polish.DEFAULT_TIMEOUT,
            "polish_local_endpoint": polish.DEFAULT_LOCAL_ENDPOINT,
            "polish_local_model": polish.DEFAULT_LOCAL_MODEL,
            "polish_local_timeout_s": polish.DEFAULT_LOCAL_TIMEOUT,
            "polish_embedded_model": polish_local.DEFAULT_EMBEDDED_MODEL,
            "polish_embedded_timeout_s": polish_local.DEFAULT_EMBEDDED_TIMEOUT_S,
            "generator_default_model": generator_default(),
        },
        "explicit": {
            "OPENROUTER_MODEL": _explicit("OPENROUTER_MODEL"),
            "OPENROUTER_API_KEY": {
                "value": "definida" if api_key["value"] else "ausente",
                "source": api_key["source"],
            },
            "WISPRFLOW_DATA_DIR": os.getenv("WISPRFLOW_DATA_DIR"),
            "WISPRFLOW_HOTKEY": os.getenv("WISPRFLOW_HOTKEY"),
        },
        "bench_lineup": {
            "gold": lineup.GOLD,
            "judge": lineup.JUDGE,
            "candidates": [f"{c['provider']}:{c['model']}" for c in lineup.CANDIDATES],
        },
    }


def dataset_info() -> dict:
    files = DataDir()
    meta = files.metadata_file
    out: dict = {"data_dir": str(files.root), "metadata_exists": meta.exists()}
    if not meta.exists():
        return out
    raw = storage.HistoryStore().read_bytes()  # sob o lock: hash e contagens do mesmo retrato
    snap = storage.parse(raw)
    entries, invalid = snap.entries, [line.lineno for line in snap.invalid]
    import soundfile as sf

    refs = {e["audio"] for e in entries if isinstance(e.get("audio"), str) and e["audio"]}
    durations, missing, off_format = [], [], []
    for rel in sorted(refs):
        path = files.root / rel
        if not path.is_file():
            missing.append(rel)
            continue
        info = sf.info(str(path))
        durations.append(info.frames / info.samplerate)
        if info.samplerate != config.SAMPLE_RATE or info.channels != 1:
            off_format.append(rel)
    on_disk = (
        {f"audio/{p.name}" for p in files.audio_dir.iterdir() if p.is_file()}
        if files.audio_dir.is_dir()
        else set()
    )
    stamps = [e["timestamp"] for e in entries if isinstance(e.get("timestamp"), (int, float))]
    out.update(
        {
            "metadata_sha256": hashlib.sha256(raw).hexdigest(),
            "entries": len(entries),
            "invalid_lines": invalid,
            "by_source": dict(Counter(e.get("source") for e in entries)),
            "with_ground_truth": sum(1 for e in entries if history.training_label(e)),
            "with_polished": sum(1 for e in entries if e.get("polished")),
            "with_latency": sum(1 for e in entries if isinstance(e.get("latency"), dict)),
            "audio_referenced": len(refs),
            "audio_missing": missing,
            "audio_orphans": sorted(on_disk - refs),
            "audio_off_format": off_format,
            "audio_minutes": round(sum(durations) / 60, 1),
            "audio_ge_30s": sum(1 for d in durations if d >= 30),
            "audio_lt_1s": sum(1 for d in durations if d < 1),
            "audio_max_s": round(max(durations), 1) if durations else None,
            "first": _iso(min(stamps)) if stamps else None,
            "last": _iso(max(stamps)) if stamps else None,
        }
    )
    return out


def telemetry() -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            latency_report.main()
        except SystemExit as exc:  # sem metadata: o relatório sai com mensagem
            print(exc)
    return buf.getvalue()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def render_markdown(report: dict) -> str:
    git, asr, dev, ds = report["git"], report["asr"], report["device"], report["dataset"]
    cfg = report["model_config"]
    lines = [
        f"# Baseline — {report['generated_at']}",
        "",
        f"- App `{report['app_version']}` · commit `{git['commit']}` ({git['branch']})"
        f" · alterações não commitadas: {len(git['uncommitted'])}",
        f"- Python `{report['python']}` · {report['platform']}",
        "- Libs: " + ", ".join(f"{k} `{v}`" for k, v in report["packages"].items() if v),
        "",
        "## ASR",
        "",
        f"- Modelo `{asr['model_id']}` · padrões de download `{asr['download_patterns']}`",
    ]
    for rev in asr["revisions"]:
        lines.append(
            f"- Cache: revisão `{rev['commit']}` refs {rev['refs']} · {len(rev['files'])} arquivos"
            f" · model.safetensors sha256 `{rev.get('model_safetensors_sha256', 'não calculado')}`"
        )
    if "remote_head" in asr:
        same = any(r["commit"] == asr["remote_head"] for r in asr["revisions"])
        lines.append(f"- HEAD remoto `{asr['remote_head']}` → igual ao cache: **{same}**")
        remote_sha = asr.get("remote_model_safetensors_sha256")
        if remote_sha and any("model_safetensors_sha256" in r for r in asr["revisions"]):
            match = any(r.get("model_safetensors_sha256") == remote_sha for r in asr["revisions"])
            lines.append(
                f"- Pesos publicados sha256 `{remote_sha}` → iguais aos locais: **{match}**"
            )
    if "remote_error" in asr:
        lines.append(f"- Consulta ao Hub falhou: `{asr['remote_error']}`")
    adapter = report["adapter"]
    lines += [
        f"- Adapter pessoal: {'presente' if adapter['present'] else 'ausente'} (`{adapter['path']}`)",
        "",
        "## Dispositivo",
        "",
        f"- runtime.json (último start do app): `{dev['runtime_json']}`",
        f"- settings.device: `{dev['settings_device']}` · sonda: `{dev.get('probe')}`",
        "",
        "## Configuração de modelos",
        "",
        f"- settings.json: `{cfg['settings_json']}`",
        f"- Polimento efetivo: `{cfg['polish_effective']}`",
        f"- Padrões do código: `{cfg['code_defaults']}`",
        f"- Explícitos (env/.env): `{cfg['explicit']}`",
        f"- Bench: gold `{cfg['bench_lineup']['gold']}` · juiz `{cfg['bench_lineup']['judge']}`",
        "",
        "## Dataset",
        "",
        f"- `{ds.get('data_dir')}` · metadata sha256 `{ds.get('metadata_sha256')}`",
        f"- {ds.get('entries')} entradas {ds.get('by_source')} · linhas inválidas {ds.get('invalid_lines')}"
        f" · ground_truth {ds.get('with_ground_truth')} · polished {ds.get('with_polished')}"
        f" · latency {ds.get('with_latency')}",
        f"- Áudio: {ds.get('audio_referenced')} referenciados, {ds.get('audio_minutes')} min,"
        f" ≥30 s: {ds.get('audio_ge_30s')}, <1 s: {ds.get('audio_lt_1s')}, máx {ds.get('audio_max_s')} s"
        f" · faltando {ds.get('audio_missing')} · órfãos {ds.get('audio_orphans')}"
        f" · fora de 16 kHz mono {ds.get('audio_off_format')}",
        f"- Período: {ds.get('first')} → {ds.get('last')}",
        "",
        "## Telemetria (`bench/latency_report.py`)",
        "",
        "```",
        report["telemetry"].rstrip(),
        "```",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    parser = argparse.ArgumentParser(description="Baseline reproduzível do ambiente (A0).")
    parser.add_argument("--no-torch", action="store_true", help="não sonda o dispositivo")
    parser.add_argument("--remote", action="store_true", help="consulta o HEAD do modelo no Hub")
    parser.add_argument(
        "--hash-weights", action="store_true", help="SHA-256 do model.safetensors (~3 GB)"
    )
    args = parser.parse_args(argv)
    os.chdir(ROOT)  # .env e git relativos à raiz do repo

    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "app_version": __version__,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "git": git_info(),
        "packages": packages(),
        "asr": asr_cache(args.remote, args.hash_weights),
        "adapter": adapter_info(),
        "device": device_info(not args.no_torch),
        "model_config": model_config(),
        "dataset": dataset_info(),
        "telemetry": telemetry(),
    }
    out_dir = ROOT / "bench" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = out_dir / f"baseline_{time.strftime('%Y%m%d-%H%M%S')}"
    stem.with_suffix(".json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    stem.with_suffix(".md").write_text(render_markdown(report), encoding="utf-8")
    print(f"baseline gravado em {stem}.md e .json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
