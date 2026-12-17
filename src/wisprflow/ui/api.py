"""Ponte JS↔Python da janela (``js_api`` do pywebview).

Os métodos públicos desta classe ficam disponíveis no JS como
``window.pywebview.api.<metodo>(...)`` e retornam valores serializáveis em JSON.
São o único caminho do mockup web para o backend real: ler/gravar settings,
listar e editar o histórico, tocar áudio, colar no cursor, enumerar microfones,
abrir a pasta de dados e refletir o dispositivo/versão reais.

Roda no PROCESSO da janela (separado da bandeja), que tem acesso a arquivos mas
NÃO carrega o modelo Whisper. Por isso tudo aqui é I/O de disco, clipboard ou
enumeração de dispositivos — nada de transcrição; o estado ao vivo da bandeja chega
por arquivos, lidos pelo ``wisprflow.ipc`` (``get_status``).

Imports pesados (sounddevice, soundfile, pyperclip, pynput) são lazy dentro dos
métodos, seguindo a convenção do projeto — importar este módulo segue barato.
"""

from __future__ import annotations

import logging
import os
import sys

from .. import config, dictionary, history, ipc, settings, storage
from ..datadir import DataDir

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


def _find_entry(entry_id: str) -> dict | None:
    """A entrada com esse ID (comparado como string), ou ``None``."""
    return next((e for e in _read_metadata() if str(e.get("id")) == entry_id), None)


def _history_item(entry: dict) -> dict:
    """Uma entrada do histórico no formato que o JS pinta.

    As decisões vêm prontas do ``history`` — qual versão está exibida, qual delas é o
    texto final (o selo da entrega vai nela) e se a entrada é recolável; o JS não
    reconstrói nenhuma regra.
    """
    v = history.view(entry)
    return {
        "id": str(entry.get("id")),
        "texto": v.text,
        "versao": v.label,  # rótulo da versão exibida (A3)
        "versoes": [{"rotulo": x.label, "texto": x.text, "final": x.final} for x in v.versions],
        "versao_exibida": v.shown,  # índice em ``versoes`` (-1 sem nenhuma)
        "editavel": v.edit_base,  # base da correção: a anterior ou a transcrição crua
        # Nas entradas antigas o texto exato colado não foi registrado.
        "final_registrado": v.final_recorded,
        "ts": entry.get("timestamp"),  # epoch (segundos)
        "audio": bool(entry.get("audio")),
        "source": entry.get("source", history.SOURCE_DICTATION),
        "editado": v.corrected,
        # Tempo soltar→colar (s); None em entradas antigas, sem telemetria.
        "lat_total": (entry.get("latency") or {}).get("total"),
        # Estado da entrega (A2): pending/sent/failed/unknown; None nas antigas.
        "entrega": v.delivery,
        "recolavel": v.retryable,  # mostra "Tentar colar novamente"
    }


# As preferências que ``Api.set_polish`` grava (inclusive os segredos, as chaves de API).
_POLISH_KEYS = (
    "polish_enabled",
    "polish_provider",
    "openrouter_model",
    "openrouter_api_key",
    "anthropic_model",
    "anthropic_api_key",
    "local_endpoint",
    "local_model",
    "embedded_model",
)


def _save_preferences(partial: dict) -> dict | str:
    """``settings.save_settings``: as preferências efetivas, ou o motivo (PT-BR) da recusa.

    Valor inválido → a mensagem do esquema (nomeia a chave); lock ocupado ou arquivo
    preso → um aviso genérico (detalhe no log). Em qualquer recusa nada foi gravado.
    """
    try:
        return settings.save_settings(partial)
    except settings.InvalidPreference as exc:
        return str(exc)
    except OSError:  # inclui TimeoutError (lock ocupado pela bandeja)
        logger.exception("Falha ao gravar settings.json")
        return "Não foi possível gravar as preferências; tente de novo."


def _privacy_note(destination: str) -> str:
    """O rodapé do Histórico sobre privacidade, conforme o texto dos ditados sai ou não daqui.

    ``destination`` é o de ``polish.destination`` ("" = nada sai da máquina).
    """
    if not destination:
        return "Armazenado localmente. Nada é enviado para a nuvem."
    return (
        "Armazenado localmente. Com o polimento ligado, o texto de cada ditado é enviado "
        f"para {destination}."
    )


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
        self._last_cmd_ts = ipc.read_window_command().get("ts", 0)
        # Para onde o texto dos ditados sai (polish.destination), pelo carimbo do
        # settings.json de que foi lido: o poll de status não relê as preferências à toa.
        self._destination: tuple[str, str] | None = None

    def set_window(self, window) -> None:
        """Guarda a janela criada (usada por ``reuse`` para minimizar e colar)."""
        self._window = window

    # ----------------------------------------------------------------- settings
    def get_settings(self) -> dict:
        """Preferências efetivas, SEM segredos (a chave do OpenRouter nunca vai ao JS;
        ``get_polish`` diz só se há chave)."""
        return settings.without_secrets(settings.load_settings())

    def save_settings(self, partial: dict) -> dict:
        """Grava preferências pela tela de Configurações (o caminho genérico).

        Segredos são ignorados aqui — a chave do OpenRouter muda só por ``set_polish``,
        então devolver o que ``get_settings`` leu nunca a apaga. Um valor inválido recusa
        a gravação inteira. Devolve ``{"ok": True, "settings": efetivas sem segredos}`` ou
        ``{"ok": False, "error": mensagem PT-BR}``, que a janela mostra.
        """
        saved = _save_preferences(settings.without_secrets(partial or {}))
        if isinstance(saved, str):
            return {"ok": False, "error": saved}
        return {"ok": True, "settings": settings.without_secrets(saved)}

    # --------------------------------------------------------------- capabilities
    def capabilities(self) -> dict:
        """Estado estático/de runtime para a UI (device, modelo, LoRA, versão, autostart).

        Lê o ``runtime.json`` escrito pelo app de ditado no último start (evita
        importar torch aqui). Se o app nunca rodou, cai na escolha salva em
        settings (ou "auto"). ``runtime_token`` é o carimbo do ``runtime.json`` lido: a
        janela fixa nele o baseline e, quando o ``get_status`` traz outro (a bandeja
        terminou de carregar o modelo, ou reiniciou noutro dispositivo), lê de novo.
        """
        runtime_token = ipc.change_token(DataDir().runtime_file)
        runtime = ipc.read_runtime()
        device = runtime.get("device") or settings.load_settings()["device"]
        device_name = runtime.get("device_name") or ""
        files = DataDir()
        lora = (files.adapter_dir / "adapter_config.json").exists()
        return {
            "device": device,  # "xpu" | "cuda" | "mps" | "cpu" | "auto"
            "device_label": device.upper() if device and device != "auto" else "—",
            "device_name": device_name,
            "runtime_token": runtime_token,
            "model_id": config.MODEL_ID,
            "lora": lora,
            "version": VERSION,
            "data_dir": str(files.root),
            "autostart": self.get_autostart(),
        }

    def get_status(self) -> dict:
        """Estado ao vivo do app de ditado (para polling da janela).

        O estado do app vem de ``ipc.read_status``: ``state``, ``detail`` e o progresso
        do preparo do modelo, com a regra de vida da bandeja já aplicada (sem bandeja
        viva, ``"parado"`` em vez de um estado obsoleto).

        Inclui ``hist_token`` — o carimbo de mudança (``ipc.change_token``) do
        ``metadata.jsonl``. A janela recarrega o histórico quando ele muda, em vez de
        inferir por transição de estado (frágil: o polling pode perder o intervalo de
        trabalho e novas transcrições não apareciam ao vivo). Calculado aqui, no
        processo da janela, que enxerga o mesmo arquivo que a bandeja grava (mesmo
        DATA_DIR). ``settings_token`` é o mesmo carimbo do ``settings.json``: a janela
        reflete o modo de ditado trocado pela bandeja (A4). ``runtime_token``, o do
        ``runtime.json``: o dispositivo do rodapé acompanha a bandeja (``capabilities``).

        Com o polimento mandando o texto para fora da máquina, o repouso diz "online" em
        vez de "offline" e ``privacy`` (o rodapé do Histórico) diz para onde vai.
        """
        files = DataDir()
        settings_token = ipc.change_token(files.settings_file)
        destination = self._text_destination(settings_token)
        return {
            **ipc.read_status(online=bool(destination)),
            "privacy": _privacy_note(destination),
            "hist_token": self.hist_token(),
            "settings_token": settings_token,
            "runtime_token": ipc.change_token(files.runtime_file),
        }

    def _text_destination(self, settings_token: str) -> str:
        """``polish.destination`` das preferências, relido só quando o settings.json muda."""
        if self._destination is None or self._destination[0] != settings_token:
            from .. import polish

            self._destination = (settings_token, polish.destination())
        return self._destination[1]

    def hist_token(self) -> str:
        """Carimbo de mudança do histórico (``ipc.change_token``), exposto ao JS.

        ``loadHistory`` no front lê isto junto com a lista para fixar o baseline do
        reload ao vivo nos dados recém-carregados — sem corrida com o 1º poll.
        """
        return ipc.change_token(DataDir().metadata_file)

    def poll_command(self) -> dict:
        """Comando pendente da bandeja (trocar de tela/focar ou fechar). {} se nenhum novo."""
        cmd = ipc.read_window_command()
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
        # A leitura guiada pertence ao treino (o ground_truth dela é a frase de
        # referência) e não aparece no Histórico.
        out = [
            _history_item(e)
            for e in _read_metadata()
            if e.get("id") is not None and not history.is_guided_reading(e)
        ]
        out.sort(key=lambda x: x["ts"] or 0, reverse=True)
        return out

    def latency_stats(self) -> dict:
        """Agregado P50/P95 (segundos, 3 casas) da telemetria de latência do ditado (F0).

        A agregação é do ``telemetry.summarize`` (a mesma do ``bench/latency_report.py``);
        aqui ela só vira JSON. ``{"count": 0}`` quando não há dados — a UI esconde a
        linha; estágio sem dado → ``None``. A4: total por modo (rápido × com polimento),
        polimento por provedor · modelo (candidatos não se misturam) e desfechos
        (polido, inalterado, fallback com o motivo).
        """
        from .. import telemetry

        summary = telemetry.summarize(_read_metadata())
        if not summary.count:
            return {"count": 0}

        def pcts(d: telemetry.Distribution) -> dict:
            return {"p50": round(d.p50, 3), "p95": round(d.p95, 3)}

        out: dict = {"count": summary.count}
        for stage in telemetry.STAGES:
            d = summary.stages.get(stage)
            out[stage] = pcts(d) if d else None
        out["modes"] = {m: {"count": d.count, "total": pcts(d)} for m, d in summary.modes.items()}
        out["polish_models"] = {
            key: {"count": d.count, **pcts(d)} for key, d in summary.polish_models.items()
        }
        out["polish_outcomes"] = summary.polish_outcomes
        return out

    def update_entry(self, entry_id: str, texto: str) -> dict:
        """Persiste uma correção sem perder o par de treino.

        Grava a correção em ``ground_truth`` e PRESERVA ``transcription`` (a transcrição
        crua). Assim a correção do usuário vira matéria-prima do flywheel em vez de
        sobrescrever o sinal original. Devolve a entrada já pronta para o JS (``item``):
        a versão exibida passa a ser a correção sem o JS decidir isso.
        """
        entry_id = str(entry_id)
        texto = (texto or "").strip()
        if not texto:
            return {"ok": False, "error": "Texto vazio."}
        current = _find_entry(entry_id)
        if current is None:
            return {"ok": False, "error": "Entrada não encontrada."}
        if not history.is_editable(current):
            return {"ok": False, "error": "Entradas de leitura guiada não são editáveis."}
        try:
            # Relê sob o lock: um ditado salvo pela bandeja enquanto isso não se perde.
            updated = _store().update(entry_id, {"ground_truth": texto})
        except storage.EntryNotFound:
            return {"ok": False, "error": "Entrada não encontrada."}
        except storage.StorageError as exc:
            logger.exception("Falha ao gravar correção")
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "texto": texto, "item": _history_item(updated)}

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
        wav = _store().audio_path(_find_entry(entry_id) or {"id": entry_id})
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

        Só vale para uma entrada recolável (a entrega falhou ou ficou incerta); as
        demais são recusadas sem colar nada — para colar de novo um ditado entregue
        existe o "Reusar". Cola o texto final entregue da primeira vez
        (``history.repaste_text``) pelo mesmo caminho do "Reusar". A nova tentativa
        entra na entrega; nada é recolado sozinho, nem depois de reiniciar o app.
        Devolve a entrada pronta para o JS (``item``), com o estado da entrega e o
        "recolável" já atualizados.
        """
        entry_id = str(entry_id)
        entry = _find_entry(entry_id)
        if entry is None:
            return {"ok": False, "error": "Entrada não encontrada."}
        if not history.is_retryable(entry):
            return {
                "ok": False,
                "error": "“Tentar colar novamente” vale só para ditado não colado ou com "
                "colagem incerta. Use Reusar para colar de novo.",
            }
        result = self.reuse(history.repaste_text(entry))
        pasted = result.get("mode") == "pasted"
        delivery = history.delivery_retried(entry, sent=pasted, error=result.get("error"))
        try:
            _store().update(entry_id, {"delivery": delivery})
        except storage.StorageError:  # a colagem aconteceu; só o registro dela falhou
            logger.exception("Falha ao registrar a nova tentativa de colagem")
        item = _history_item({**entry, "delivery": delivery})
        return {**result, "entrega": delivery["state"], "item": item}

    # ---------------------------------------------------------------- microfones
    def list_microphones(self) -> dict:
        """O seletor de microfone: ``{"names", "selected", "missing"}`` (``microphones.options``).

        A escolha é gravada pelo nome (``save_settings({"microphone": nome})``); ``missing``
        é a escolha gravada que não está mais na lista.
        """
        from .. import microphones

        choice = settings.load_settings()["microphone"]
        return microphones.options(choice, microphones.query())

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
        audio_dir = DataDir().audio_dir
        try:
            if audio_dir.exists():
                for f in audio_dir.iterdir():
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
        A checagem de formato do esquema de preferências também vale ao gravar.
        """
        from ..platform.hotkey import is_valid_hotkey

        name = (name or "").strip().lower() if isinstance(name, str) else ""
        if not is_valid_hotkey(name):
            return {
                "ok": False,
                "error": "Use Ctrl/Shift/Alt (pode combinar), F1–F12 ou uma única tecla.",
            }
        saved = _save_preferences({"hotkey": name})
        if isinstance(saved, str):
            return {"ok": False, "error": saved}
        return {"ok": True, "hotkey": name, "aplicar": "Vale na hora (sem reiniciar)."}

    # ---------------------------------------------------------------- autostart
    def get_autostart(self) -> bool:
        from .. import autostart

        return autostart.is_installed()

    def set_autostart(self, enabled: bool) -> dict:
        """Liga/desliga o autostart, sem exigir que o app rode como Administrador."""
        from .. import autostart

        try:
            if enabled:
                autostart.install()
            else:
                autostart.remove()
        except autostart.AutostartError as exc:  # mensagem já escrita para o usuário
            return {"ok": False, "error": str(exc)}
        except Exception as exc:
            logger.exception("Falha no autostart")
            return {"ok": False, "error": str(exc)}
        installed = autostart.is_installed()
        # Só registro: quem manda é o sistema (``get_autostart``). Se a gravação falhar, a
        # troca já valeu — não vira erro na tela.
        saved = _save_preferences({"autostart": installed})
        if isinstance(saved, str):
            logger.warning("Autostart %s, mas a preferência não foi gravada: %s", installed, saved)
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

        Os pares (transcrição crua → correção) vêm de ``history.correction_pair`` — só
        ditado livre corrigido de verdade; a leitura guiada fica de fora (a frase de
        referência não é uma correção do usuário). Delega a
        ``dictionary.suggest_from_corrections``, excluindo o que já é mapeamento no
        dicionário ou foi dispensado.
        """
        pairs = [p for e in _read_metadata() if (p := history.correction_pair(e)) is not None]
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
        """Estado do polimento por LLM. NUNCA devolve uma chave — só ``key_set`` /
        ``anthropic_key_set``.

        Todos os provedores vêm resolvidos pelo provedor de polimento (padrões do catálogo
        no que o usuário deixou vazio), porque a tela mostra todos.
        """
        from .. import polish

        cfg = settings.load_settings()
        cloud = polish.current(cfg, provider_id="openrouter")
        anthropic = polish.current(cfg, provider_id="anthropic")
        local = polish.current(cfg, provider_id="local")
        embedded = polish.current(cfg, provider_id="embedded")
        return {
            "enabled": bool(cfg.get("polish_enabled")),
            # "embedded" | "local" | "openrouter" | "anthropic"
            "provider": polish.current(cfg).id,
            # OpenRouter (nuvem)
            "model": cloud.model,
            "models": list(polish.CATALOG["openrouter"].suggested_models),
            "key_set": not cloud.missing_key,  # chave: settings → env → .env
            # Anthropic (nuvem, API direta)
            "anthropic_model": anthropic.model,
            "anthropic_models": list(polish.CATALOG["anthropic"].suggested_models),
            "anthropic_key_set": not anthropic.missing_key,
            # Servidor local (offline: Ollama/llama-server)
            "local_endpoint": local.endpoint,
            "local_model": local.model,
            "local_models": list(polish.CATALOG["local"].suggested_models),
            # Embarcado (modelo HF in-process, como o Whisper)
            "embedded_model": embedded.model,
            "embedded_models": list(polish.CATALOG["embedded"].suggested_models),
        }

    def set_polish(self, partial: dict) -> dict:
        """Persiste config do polimento e devolve ``get_polish()``.

        Aceita ``polish_enabled`` / ``polish_provider`` (um id do catálogo) /
        ``openrouter_model`` / ``openrouter_api_key`` / ``anthropic_model`` /
        ``anthropic_api_key`` / ``local_endpoint`` / ``local_model`` / ``embedded_model``; as
        outras chaves são ignoradas. Campos ausentes não mudam; texto vazio = o padrão do
        provedor — e, numa chave de API, apagá-la: este é o único caminho que muda um
        segredo, e só quando o campo vem no pedido. A checagem é a
        do esquema de preferências: um valor inválido recusa o pedido inteiro e o retorno
        traz ``error`` (mensagem PT-BR) junto do estado, que segue o gravado. Recebe um
        dict porque é assim que o pywebview repassa os argumentos do JS.
        """
        partial = partial or {}
        allowed = {key: partial[key] for key in _POLISH_KEYS if key in partial}
        if allowed:
            try:
                settings.save_settings(allowed)
            except settings.InvalidPreference as exc:
                return {**self.get_polish(), "error": str(exc)}
        return self.get_polish()
