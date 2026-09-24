"""Ponte JS↔Python da janela (``js_api`` do pywebview).

Os métodos públicos desta classe ficam disponíveis no JS como
``window.pywebview.api.<metodo>(...)`` e retornam valores serializáveis em JSON.
São o único caminho do mockup web para o backend real: ler/gravar settings,
listar e editar o histórico, tocar áudio, colar no cursor, enumerar microfones,
abrir a pasta de dados e refletir o dispositivo/versão reais.

Roda no PROCESSO da janela (separado da bandeja), que tem acesso a arquivos mas
NÃO carrega o modelo Whisper. Por isso tudo aqui é I/O de disco, clipboard ou
enumeração de dispositivos — nada de transcrição/estado de gravação ao vivo
(isso viria do processo da bandeja via IPC, fora deste escopo).

Imports pesados (sounddevice, soundfile, pyperclip, pynput) são lazy dentro dos
métodos, seguindo a convenção do projeto — importar este módulo segue barato.
"""

from __future__ import annotations

import logging
import os
import sys

from .. import config, dictionary, settings, storage

try:
    from .. import __version__ as VERSION
except Exception:  # pragma: no cover - defensivo
    VERSION = "0.0.0"

logger = logging.getLogger(__name__)


def _store() -> storage.HistoryStore:
    """Histórico em ``config.DATA_DIR`` lido na hora (os testes redirecionam o caminho)."""
    return storage.HistoryStore()


def _snapshot() -> storage.Snapshot:
    """Retrato do histórico sob o lock; vazio (com o erro no log) se a leitura falhar."""
    try:
        return _store().snapshot()
    except (storage.StorageError, OSError):
        logger.exception("Falha ao ler metadata.jsonl")
        return storage.Snapshot()


def _read_metadata() -> list[dict]:
    """Entradas legíveis de ``metadata.jsonl`` (lista vazia se não existir)."""
    return _snapshot().entries


# Versões do texto de um ditado, na ordem do pipeline (A3). A exibida por padrão é a mais
# adiante que existir: correção humana > final (o que foi colado) > polido > original.
_VERSIONS = (
    ("transcription", "Original"),
    ("polished", "Polido"),
    ("final_text", "Final"),
    ("ground_truth", "Correção"),
)


def _text_field(entry: dict, field: str) -> str | None:
    """Texto do campo, ou ``None`` se ausente/vazio. Sem ``strip``: o "\\n\\n" de um
    comando de parágrafo é conteúdo, não um campo vazio."""
    value = entry.get(field)
    return value if isinstance(value, str) and value != "" else None


def _display_version(entry: dict) -> tuple[str, str]:
    """(rótulo, texto) da versão exibida por padrão."""
    for field, label in reversed(_VERSIONS):
        value = _text_field(entry, field)
        if value is not None:
            return label, value
    return "Original", ""


def _display_text(entry: dict) -> str:
    return _display_version(entry)[1]


def _versions(entry: dict) -> list[dict]:
    """Versões disponíveis, na ordem do pipeline. Valores iguais em sequência se juntam
    ("Polido · Final" quando dicionário e comandos não mudaram nada)."""
    out: list[dict] = []
    for field, label in _VERSIONS:
        value = _text_field(entry, field)
        if value is None:
            continue
        if out and out[-1]["texto"] == value:
            out[-1]["rotulo"] += " · " + label
        else:
            out.append({"rotulo": label, "texto": value})
    return out


def _editable_text(entry: dict) -> str:
    """Base da correção: a correção anterior ou a transcrição original — nunca o polido.

    A correção vira ``ground_truth``, rótulo de treino do ASR e das sugestões do
    dicionário; partir do texto polido tiraria o rótulo do que foi dito no áudio.
    """
    return _text_field(entry, "ground_truth") or entry.get("transcription") or ""


def _delivery(entry: dict) -> dict:
    """Campo ``delivery`` da entrada (``{}`` nas antigas ou se estiver malformado)."""
    value = entry.get("delivery")
    return value if isinstance(value, dict) else {}


def _attempts(delivery: dict) -> int:
    try:
        return max(0, int(delivery.get("attempts") or 0))
    except (TypeError, ValueError):
        return 0


def _percentile(values: list[float], q: float) -> float | None:
    """Percentil ``q`` (0–100) por interpolação linear; ``None`` para lista vazia."""
    if not values:
        return None
    data = sorted(values)
    if len(data) == 1:
        return float(data[0])
    pos = (len(data) - 1) * (q / 100.0)
    lo = int(pos)
    hi = min(lo + 1, len(data) - 1)
    frac = pos - lo
    return float(data[lo] + (data[hi] - data[lo]) * frac)


def _human_size(n: int) -> str:
    """Formata bytes de forma legível (B/KB/MB/GB)."""
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


class Api:
    """Objeto exposto ao JS como ``window.pywebview.api``."""

    def __init__(self) -> None:
        self._window = None  # referência à janela pywebview (para minimizar)
        # Ignora um comando de troca de tela pré-existente: a janela já abriu na
        # tela certa (via --tela). Só reage a comandos posteriores ao início.
        self._last_cmd_ts = settings.read_window_command().get("ts", 0)

    def set_window(self, window) -> None:
        """Guarda a janela criada (usada por ``reuse`` para minimizar e colar)."""
        self._window = window

    # ----------------------------------------------------------------- settings
    def get_settings(self) -> dict:
        cfg = settings.load_settings()
        cfg["openrouter_api_key"] = ""  # nunca devolve a chave ao JS (use get_polish.key_set)
        return cfg

    def save_settings(self, partial: dict) -> dict:
        result = settings.save_settings(partial or {})
        result["openrouter_api_key"] = ""  # idem: não ecoa a chave de volta
        return result

    # --------------------------------------------------------------- capabilities
    def capabilities(self) -> dict:
        """Estado estático/de runtime para a UI (device, modelo, LoRA, versão, autostart).

        Lê o ``runtime.json`` escrito pelo app de ditado no último start (evita
        importar torch aqui). Se o app nunca rodou, cai na escolha salva em
        settings (ou "auto").
        """
        runtime = settings.read_runtime()
        device = runtime.get("device") or settings.load_settings().get("device") or "auto"
        device_name = runtime.get("device_name") or ""
        lora = (config.ADAPTER_DIR / "adapter_config.json").exists()
        return {
            "device": device,  # "xpu" | "cuda" | "mps" | "cpu" | "auto"
            "device_label": device.upper() if device and device != "auto" else "—",
            "device_name": device_name,
            "model_id": config.MODEL_ID,
            "lora": lora,
            "version": VERSION,
            "data_dir": str(config.DATA_DIR),
            "autostart": self.get_autostart(),
        }

    def get_status(self) -> dict:
        """Estado ao vivo do app de ditado (para polling da janela).

        Verifica o PID publicado: se o app não está mais rodando, devolve
        "offline" em vez de um estado obsoleto.

        Inclui ``hist_token`` — um carimbo (mtime+tamanho) do ``metadata.jsonl``.
        A janela recarrega o histórico quando ele muda, em vez de inferir por
        transição de estado (frágil: o polling pode perder o intervalo de trabalho
        e novas transcrições não apareciam ao vivo). Calculado aqui, no processo da
        janela, que enxerga o mesmo arquivo que a bandeja grava (mesmo DATA_DIR).
        """
        tokens = {"hist_token": self._hist_token(), "settings_token": self._settings_token()}
        s = settings.read_status()
        if not s:
            return {"state": "offline", **tokens}
        pid = s.get("pid")
        if pid and not settings.pid_alive(pid):
            return {"state": "offline", **tokens}
        out = {
            "state": s.get("state", "offline"),
            "detail": s.get("detail", ""),
            **tokens,
        }
        # Progresso do preparo do modelo (só publicado durante "carregando").
        for key in (
            "phase",
            "progress",
            "stage",
            "stage_label",
            "stage_end",
            "bytes_done",
            "bytes_total",
        ):
            if key in s:
                out[key] = s[key]
        return out

    def hist_token(self) -> str:
        """Carimbo de frescor do histórico, exposto ao JS.

        ``loadHistory`` no front lê isto junto com a lista para fixar o baseline do
        reload ao vivo nos dados recém-carregados — sem corrida com o 1º poll.
        """
        return self._hist_token()

    @staticmethod
    def _hist_token() -> str:
        """Carimbo de frescor do metadata.jsonl (mtime_ns+tamanho); "0" se ausente."""
        try:
            st = config.METADATA_FILE.stat()
            return f"{st.st_mtime_ns}-{st.st_size}"
        except OSError:
            return "0"

    @staticmethod
    def _settings_token() -> str:
        """Carimbo do settings.json: a janela reflete o modo trocado pela bandeja (A4)."""
        try:
            st = settings.SETTINGS_FILE.stat()
            return f"{st.st_mtime_ns}-{st.st_size}"
        except OSError:
            return "0"

    def poll_command(self) -> dict:
        """Comando pendente da bandeja (trocar de tela/focar ou fechar). {} se nenhum novo."""
        cmd = settings.read_window_command()
        ts = cmd.get("ts", 0)
        if ts and ts > self._last_cmd_ts:
            self._last_cmd_ts = ts
            if cmd.get("action") == "close":
                # "Sair" da bandeja encerra o app inteiro — a janela (processo
                # separado) fecha junto em vez de sobrar órfã.
                try:
                    if self._window is not None:
                        self._window.destroy()
                except Exception:
                    pass
                return {}
            try:
                if self._window is not None:
                    self._window.restore()  # traz a janela à frente
            except Exception:
                pass
            return {"screen": cmd.get("screen")}
        return {}

    # ------------------------------------------------------------------- histórico
    def list_history(self) -> list[dict]:
        """Entradas do histórico, mais recentes primeiro, no formato que o JS espera."""
        out = []
        for e in _read_metadata():
            eid = e.get("id")
            if eid is None:
                continue
            # O Histórico mostra o ditado livre. Entradas de leitura guiada
            # (read_aloud) pertencem ao fluxo de treino: seu ground_truth é a
            # frase de referência, não uma transcrição editável — não entram aqui.
            if e.get("source") == "read_aloud":
                continue
            label, text = _display_version(e)
            out.append(
                {
                    "id": str(eid),
                    "texto": text,
                    "versao": label,  # qual versão está exibida (A3)
                    "versoes": _versions(e),
                    "editavel": _editable_text(e),
                    # Nas entradas antigas o texto exato colado não foi registrado.
                    "final_registrado": _text_field(e, "final_text") is not None,
                    "ts": e.get("timestamp"),  # epoch (segundos)
                    "audio": bool(e.get("audio")),
                    "source": e.get("source", "free"),
                    "editado": bool(e.get("ground_truth")) and e.get("source") == "free",
                    # Tempo soltar→colar (s); None em entradas antigas, sem telemetria.
                    "lat_total": (e.get("latency") or {}).get("total"),
                    # Estado da colagem (A2): pending/sent/failed/unknown; None nas antigas.
                    "entrega": _delivery(e).get("state"),
                }
            )
        out.sort(key=lambda x: x["ts"] or 0, reverse=True)
        return out

    def latency_stats(self) -> dict:
        """Agregado P50/P95 (segundos) da telemetria de latência do ditado (F0).

        Considera só entradas com o campo ``latency`` (as antigas não têm).
        ``{"count": 0}`` quando não há dados — a UI esconde a linha. O corte por
        estágio + o split por provedor de polish respondem a pergunta aberta do
        ROADMAP (latência do polish local vs nuvem). A4: total por modo (rápido ×
        com polimento), polimento por provedor · modelo (candidatos não se misturam) e
        desfechos (polido, inalterado, fallback com o motivo).
        """
        from .. import telemetry

        full = [e for e in _read_metadata() if isinstance(e.get("latency"), dict)]
        entries = [e["latency"] for e in full]
        if not entries:
            return {"count": 0}

        def stats(values: list[float]) -> dict | None:
            values = [v for v in values if isinstance(v, (int, float))]
            if not values:
                return None
            return {
                "p50": round(_percentile(values, 50), 3),
                "p95": round(_percentile(values, 95), 3),
            }

        out: dict = {"count": len(entries)}
        for stage in ("total", "queue", "transcribe", "polish", "persist", "paste"):
            out[stage] = stats([lat[stage] for lat in entries if stage in lat])
        providers: dict = {}
        for lat in entries:
            prov = lat.get("polish_provider")
            if prov and isinstance(lat.get("polish"), (int, float)):
                providers.setdefault(prov, []).append(lat["polish"])
        out["polish_providers"] = {
            prov: {"count": len(vals), **stats(vals)} for prov, vals in providers.items()
        }
        modes: dict = {}
        models: dict = {}
        outcomes: dict = {}
        for e in full:
            total = e["latency"].get("total")
            if isinstance(total, (int, float)):
                modes.setdefault(telemetry.dictation_mode(e), []).append(total)
            key = telemetry.polish_key(e)
            if key and isinstance(e["latency"].get("polish"), (int, float)):
                models.setdefault(key, []).append(e["latency"]["polish"])
            outcome = telemetry.polish_outcome(e)
            if outcome:
                outcomes[outcome] = outcomes.get(outcome, 0) + 1
        out["modes"] = {m: {"count": len(v), "total": stats(v)} for m, v in modes.items()}
        out["polish_models"] = {k: {"count": len(v), **stats(v)} for k, v in models.items()}
        out["polish_outcomes"] = outcomes
        return out

    def update_entry(self, entry_id: str, texto: str) -> dict:
        """Persiste uma correção sem perder o par de treino.

        Grava a correção em ``ground_truth`` e PRESERVA ``transcription`` (a saída
        crua do Whisper). Assim a correção do usuário vira matéria-prima do
        flywheel em vez de sobrescrever o sinal original.
        """
        entry_id = str(entry_id)
        texto = (texto or "").strip()
        if not texto:
            return {"ok": False, "error": "Texto vazio."}
        current = next((e for e in _read_metadata() if str(e.get("id")) == entry_id), None)
        if current is None:
            return {"ok": False, "error": "Entrada não encontrada."}
        # Não sobrescrever a referência de treino de uma leitura guiada.
        if current.get("source") == "read_aloud":
            return {"ok": False, "error": "Entradas de leitura guiada não são editáveis."}
        try:
            # Relê sob o lock: um ditado salvo pela bandeja enquanto isso não se perde.
            _store().update(entry_id, {"ground_truth": texto})
        except storage.EntryNotFound:
            return {"ok": False, "error": "Entrada não encontrada."}
        except storage.StorageError as exc:
            logger.exception("Falha ao gravar correção")
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "texto": texto}

    def delete_entry(self, entry_id: str) -> dict:
        """Remove a entrada do metadata.jsonl e apaga o .wav correspondente."""
        try:
            _store().delete(str(entry_id))
        except storage.EntryNotFound:
            return {"ok": False, "error": "Entrada não encontrada."}
        except storage.StorageError as exc:
            logger.exception("Falha ao remover entrada")
            return {"ok": False, "error": str(exc)}
        return {"ok": True}

    # ----------------------------------------------------------------------- áudio
    def play_audio(self, entry_id: str) -> dict:
        """Toca o .wav da entrada (não bloqueante). Interrompe qualquer reprodução anterior."""
        entry_id = str(entry_id)
        entry = next((e for e in _read_metadata() if str(e.get("id")) == entry_id), None)
        wav = _store().audio_path(entry or {"id": entry_id})
        if wav is None or not wav.exists():
            return {"ok": False, "error": "Áudio não encontrado."}
        try:
            import sounddevice as sd
            import soundfile as sf

            data, samplerate = sf.read(str(wav), dtype="float32")
            sd.stop()
            sd.play(data, samplerate)
            duration = (len(data) / samplerate) if samplerate else 0.0
        except Exception as exc:
            logger.exception("Falha ao tocar áudio")
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "duration": duration}

    def stop_audio(self) -> dict:
        try:
            import sounddevice as sd

            sd.stop()
        except Exception:
            pass
        return {"ok": True}

    # --------------------------------------------------------------- clipboard
    def copy_text(self, text: str) -> dict:
        """Copia para a área de transferência pelo lado Python (confiável no webview)."""
        try:
            import pyperclip

            pyperclip.copy(text or "")
        except Exception as exc:
            logger.exception("Falha ao copiar")
            return {"ok": False, "error": str(exc)}
        return {"ok": True}

    def reuse(self, text: str) -> dict:
        """Reaproveita uma transcrição colando-a no app que estava em foco.

        Minimiza a janela (devolve o foco ao app anterior) e cola via
        ``paste_text``. Se algo falhar, garante o texto na área de transferência
        para o usuário colar manualmente.
        """
        text = text or ""
        # Garante o texto no clipboard de qualquer forma (fallback seguro).
        try:
            import pyperclip

            pyperclip.copy(text)
        except Exception:
            pass
        try:
            if self._window is not None:
                self._window.minimize()
            import time

            from ..platform import paste_text

            time.sleep(0.25)  # dá tempo do SO devolver o foco ao app anterior
            paste_text(text)
            return {"ok": True, "mode": "pasted"}
        except Exception as exc:
            logger.exception("Falha ao colar no cursor")
            return {"ok": True, "mode": "copied", "error": str(exc)}

    def retry_paste(self, entry_id: str) -> dict:
        """Cola de novo um ditado que não chegou ao app — só por clique do usuário.

        Usa o resultado entregue da primeira vez (``final_text``; nas entradas antigas,
        o texto exibido) e o mesmo caminho do "Reusar". A nova tentativa entra em
        ``delivery``; nada é recolado sozinho, nem depois de reiniciar o app.
        """
        entry_id = str(entry_id)
        entry = next((e for e in _read_metadata() if str(e.get("id")) == entry_id), None)
        if entry is None:
            return {"ok": False, "error": "Entrada não encontrada."}
        result = self.reuse(entry.get("final_text") or _display_text(entry))
        pasted = result.get("mode") == "pasted"
        delivery = storage.delivery_record(
            storage.DELIVERY_SENT if pasted else storage.DELIVERY_FAILED,
            attempts=_attempts(_delivery(entry)) + 1,
            error=result.get("error"),
        )
        try:
            _store().update(entry_id, {"delivery": delivery})
        except storage.StorageError:  # a colagem aconteceu; só o registro dela falhou
            logger.exception("Falha ao registrar a nova tentativa de colagem")
        return {**result, "entrega": delivery["state"]}

    # ---------------------------------------------------------------- microfones
    def list_microphones(self) -> list[dict]:
        """Dispositivos de entrada disponíveis [{index, name}] via sounddevice."""
        try:
            import sounddevice as sd

            devices = sd.query_devices()
        except Exception:
            logger.exception("Falha ao enumerar microfones")
            return []
        mics = []
        for idx, dev in enumerate(devices):
            if dev.get("max_input_channels", 0) > 0:
                mics.append({"index": idx, "name": dev.get("name", f"Dispositivo {idx}")})
        return mics

    # ---------------------------------------------------------------- pasta dados
    def open_data_dir(self) -> dict:
        """Abre a pasta de dados (DATA_DIR) no explorador do SO."""
        path = config.DATA_DIR
        try:
            path.mkdir(parents=True, exist_ok=True)
            if sys.platform.startswith("win"):
                os.startfile(str(path))  # noqa: S606 - caminho interno conhecido
            elif sys.platform == "darwin":
                import subprocess

                subprocess.run(["open", str(path)])  # noqa: S603,S607
            else:
                import subprocess

                subprocess.run(["xdg-open", str(path)])  # noqa: S603,S607
        except Exception as exc:
            logger.exception("Falha ao abrir a pasta de dados")
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "path": str(path)}

    # --------------------------------------------------------------- privacidade
    def data_stats(self) -> dict:
        """Tamanho total dos áudios + contagens (para a seção de privacidade)."""
        total_bytes = 0
        audio_count = 0
        try:
            if config.AUDIO_DIR.exists():
                for f in config.AUDIO_DIR.iterdir():
                    if f.is_file():
                        try:
                            total_bytes += f.stat().st_size
                        except OSError:
                            continue
                        if f.suffix == ".wav":
                            audio_count += 1
        except OSError:
            pass
        snap = _snapshot()
        return {
            "bytes": total_bytes,
            "human": _human_size(total_bytes),
            "audio_count": audio_count,
            "entry_count": len(snap.entries),
            # Linhas ilegíveis ficam preservadas no arquivo; a UI avisa em vez de sumir com elas.
            "invalid_lines": len(snap.invalid),
        }

    def delete_all(self) -> dict:
        """Apaga TODAS as transcrições e áudios (metadata.jsonl + audio/*.wav).

        Preserva o adaptador LoRA (modelo treinado) e a fila de frases — só remove as
        gravações/transcrições do usuário, inclusive linhas ilegíveis e áudios órfãos.
        Coordenado com a bandeja: um ditado salvo depois da exclusão fica com o áudio.
        """
        try:
            result = _store().delete_all()
        except storage.StorageError as exc:
            logger.exception("Falha ao apagar o histórico")
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "removed_audio": result["audio"]}

    # ------------------------------------------------------------------- atalho
    def set_hotkey(self, name: str) -> dict:
        """Valida (contra hotkey.is_valid_hotkey) e persiste o atalho de push-to-talk.

        Aceita uma tecla única (ex.: "right ctrl", "f9") ou uma combinação de
        modificadores (ex.: "ctrl + shift"). O app de ditado observa o settings.json
        e re-registra o listener sozinho (~1 s), então a troca vale sem reiniciar.
        """
        from ..platform.hotkey import is_valid_hotkey

        name = (name or "").strip().lower()
        if not is_valid_hotkey(name):
            return {
                "ok": False,
                "error": "Use Ctrl/Shift/Alt (pode combinar), F1–F12 ou uma única tecla.",
            }
        settings.save_settings({"hotkey": name})
        return {"ok": True, "hotkey": name, "aplicar": "Vale na hora (sem reiniciar)."}

    # ---------------------------------------------------------------- autostart
    def get_autostart(self) -> bool:
        from .. import autostart

        return autostart.is_installed()

    def set_autostart(self, enabled: bool) -> dict:
        """Instala/remove o autostart. Captura SystemExit (autostart sai em falha)."""
        from .. import autostart

        try:
            if enabled:
                autostart.install()
            else:
                autostart.remove()
        except SystemExit:
            return {"ok": False, "error": "Sem privilégio (rode como Administrador)."}
        except Exception as exc:
            logger.exception("Falha no autostart")
            return {"ok": False, "error": str(exc)}
        installed = autostart.is_installed()
        settings.save_settings({"autostart": installed})
        return {"ok": True, "autostart": installed}

    # ------------------------------------------------------------- dicionário
    def get_dictionary(self) -> list[dict]:
        """Entradas do dicionário pessoal, já saneadas (lista; [] se vazio)."""
        return dictionary.load()

    def save_dictionary(self, entries) -> dict:
        """Sanea (server-side) e persiste o dicionário; devolve ``{ok, entries}``.

        ``entries`` é a lista vinda do JS ({"from", "to"}); ``dictionary.save`` faz
        trim/dedupe/descarta ``to`` vazio/tetos e devolve o resultado salvo, que o
        front reexibe. Em falha de escrita, devolve o que está no disco.
        """
        try:
            saved = dictionary.save(entries or [])
        except OSError as exc:
            logger.exception("Falha ao gravar dicionário")
            return {"ok": False, "error": str(exc), "entries": dictionary.load()}
        return {"ok": True, "entries": saved}

    def get_dictionary_suggestions(self) -> list[dict]:
        """Sugestões de mapeamento a partir das correções do Histórico (fase 2).

        Monta pares (``transcription`` cru → ``ground_truth`` corrigido) do
        ``metadata.jsonl`` e delega a ``dictionary.suggest_from_corrections``, excluindo
        o que já é mapeamento no dicionário ou foi dispensado.
        """
        pairs = []
        for e in _read_metadata():
            cru = (e.get("transcription") or "").strip()
            corr = (e.get("ground_truth") or "").strip()
            if cru and corr and cru != corr:
                pairs.append((cru, corr))
        dismissed = [(d["from"], d["to"]) for d in dictionary.load_dismissed()]
        return dictionary.suggest_from_corrections(
            pairs, existing=dictionary.load(), dismissed=dismissed
        )

    def accept_suggestion(self, frm: str, to: str) -> dict:
        """Aceita uma sugestão: adiciona ``{from, to}`` ao dicionário. Devolve ``{ok, entries}``."""
        frm = str(frm or "").strip()
        to = str(to or "").strip()
        if not to:
            return {"ok": False, "error": "Sugestão inválida."}
        entries = dictionary.load()
        entries.append({"from": frm, "to": to})
        try:
            saved = dictionary.save(entries)
        except OSError as exc:
            logger.exception("Falha ao aceitar sugestão")
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "entries": saved}

    def dismiss_suggestion(self, frm: str, to: str) -> dict:
        """Dispensa uma sugestão: registra ``(from, to)`` p/ não voltar a sugerir."""
        try:
            dictionary.add_dismissed(frm, to)
        except OSError as exc:
            logger.exception("Falha ao dispensar sugestão")
            return {"ok": False, "error": str(exc)}
        return {"ok": True}

    # --------------------------------------------------------------- snippets
    def get_snippets(self) -> list[dict]:
        """Snippets salvos, já saneados (lista de ``{trigger, text}``; [] se vazio)."""
        from .. import snippets

        return snippets.load()

    def save_snippets(self, entries) -> dict:
        """Sanea (server-side) e persiste os snippets; devolve ``{ok, entries}``.

        Espelho de ``save_dictionary``: ``snippets.save`` faz trim/dedupe pelo
        gatilho normalizado/tetos e devolve o resultado salvo. Em falha de
        escrita, devolve o que está no disco.
        """
        from .. import snippets

        try:
            saved = snippets.save(entries or [])
        except OSError as exc:
            logger.exception("Falha ao gravar snippets")
            return {"ok": False, "error": str(exc), "entries": snippets.load()}
        return {"ok": True, "entries": saved}

    # ----------------------------------------------------------- polimento (LLM)
    def get_polish(self) -> dict:
        """Estado do polimento por LLM. NUNCA devolve a chave — só ``key_set``."""
        from .. import polish, polish_local

        cfg = settings.load_settings()
        return {
            "enabled": bool(cfg.get("polish_enabled")),
            "provider": cfg.get("polish_provider")
            or "openrouter",  # "embedded" | "local" | "openrouter"
            # OpenRouter (nuvem)
            "model": cfg.get("openrouter_model") or polish.DEFAULT_MODEL,
            "models": polish.SUGGESTED_MODELS,
            "key_set": bool(polish.resolve_api_key(cfg)),  # settings → env → .env
            # Servidor local (offline: Ollama/llama-server)
            "local_endpoint": cfg.get("local_endpoint") or polish.DEFAULT_LOCAL_ENDPOINT,
            "local_model": cfg.get("local_model") or polish.DEFAULT_LOCAL_MODEL,
            "local_models": polish.SUGGESTED_LOCAL_MODELS,
            # Embarcado (modelo HF in-process, como o Whisper)
            "embedded_model": cfg.get("embedded_model") or polish_local.DEFAULT_EMBEDDED_MODEL,
            "embedded_models": polish_local.SUGGESTED_EMBEDDED_MODELS,
        }

    def set_polish(self, partial: dict) -> dict:
        """Persiste config do polimento e devolve ``get_polish()``.

        Aceita ``polish_enabled`` / ``polish_provider`` / ``openrouter_model`` /
        ``openrouter_api_key`` / ``local_endpoint`` / ``local_model`` (campos ausentes
        não mudam). Recebe um dict porque é assim que o pywebview repassa os argumentos
        do JS (como ``save_settings``).
        """
        from .. import polish, polish_local

        partial = partial or {}
        allowed: dict = {}
        if "polish_enabled" in partial:
            allowed["polish_enabled"] = bool(partial["polish_enabled"])
        if "polish_provider" in partial:
            prov = str(partial["polish_provider"] or "").strip().lower()
            if prov in ("embedded", "local", "openrouter"):
                allowed["polish_provider"] = prov
        if "openrouter_model" in partial:
            allowed["openrouter_model"] = str(partial["openrouter_model"] or "").strip()
        if "openrouter_api_key" in partial:
            allowed["openrouter_api_key"] = str(partial["openrouter_api_key"] or "").strip()
        if "local_endpoint" in partial:
            allowed["local_endpoint"] = (
                str(partial["local_endpoint"] or "").strip() or polish.DEFAULT_LOCAL_ENDPOINT
            )
        if "local_model" in partial:
            allowed["local_model"] = (
                str(partial["local_model"] or "").strip() or polish.DEFAULT_LOCAL_MODEL
            )
        if "embedded_model" in partial:
            allowed["embedded_model"] = (
                str(partial["embedded_model"] or "").strip() or polish_local.DEFAULT_EMBEDDED_MODEL
            )
        if allowed:
            settings.save_settings(allowed)
        return self.get_polish()
