"""Polimento opcional da transcrição por LLM (OpenRouter), via stdlib.

Insere uma etapa de limpeza entre ``transcribe()`` e a colagem: remove muletas e
hesitações, corrige pontuação/gramática/caixa, preservando sentido, idioma e
registro do falante. É **opcional e desligável** (`settings.polish_enabled`,
default OFF) — sem ela o app continua 100% offline.

Usa só ``urllib`` (sem o SDK ``openai``), então cabe no core e no ``.exe``
congelado. Qualquer falha (sem chave, timeout, erro HTTP, resposta inesperada)
devolve o texto **cru**: o polimento NUNCA pode travar nem quebrar o ditado.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from . import commands, settings

# Provedor em nuvem (OpenRouter) — exige chave de API.
OPENROUTER_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
# Default escolhido pelo bench (bench/): rápido (~1.7s), barato e melhor qualidade/disciplina
# em texto de ditado real entre os leves. Ver bench/results.
DEFAULT_MODEL = "google/gemini-3.1-flash-lite"
DEFAULT_TIMEOUT = (
    4.0  # teto curto na nuvem: o modelo padrão responde ~1-2s; acima disso, cola o cru
)

# Provedor local (servidor OpenAI-compatível: Ollama em :11434, llama-server em
# :8080). NÃO exige chave — preserva o modo 100% offline. Timeout maior porque um
# modelo local (sobretudo em CPU) é mais lento que a nuvem e pode recarregar ao
# ficar ocioso; mesmo assim, em falha/timeout sempre cola o texto cru.
DEFAULT_LOCAL_ENDPOINT = "http://localhost:11434/v1/chat/completions"
DEFAULT_LOCAL_MODEL = "qwen2.5:1.5b-instruct"
DEFAULT_LOCAL_TIMEOUT = 30.0

# Modelos leves sugeridos na UI, por provedor. Nuvem = IDs do OpenRouter
# (https://openrouter.ai/models); local = nomes do Ollama (`ollama pull <nome>`).
SUGGESTED_MODELS = [
    "google/gemini-3.1-flash-lite",  # default — vencedor do bench (rápido/barato/disciplinado)
    # M2 rodada 1 (set/2026): empate pela regra — ~18% mais rápido e mais literal (maior
    # fidelidade no juiz, nenhum caso marcado), mas deixa mais cacoetes em falas longas.
    "google/gemini-3.5-flash-lite",
    "google/gemini-3-flash-preview",  # preserva melhor o registro coloquial
    "google/gemma-3-4b-it",
    "qwen/qwen3-8b",
]
SUGGESTED_LOCAL_MODELS = [
    "qwen2.5:1.5b-instruct",
    "qwen2.5:0.5b-instruct",
    "qwen3:1.7b",
    "gemma2:2b-instruct",
]

SYSTEM_PROMPT = (
    "Você é um editor de texto para ditado em Português do Brasil. Recebe a "
    "transcrição crua da fala e devolve APENAS a versão limpa do MESMO texto. Regras:\n"
    "- Remova hesitações e muletas (é…, tipo, né, hum, sabe, 'então' repetido), "
    "gaguejos e repetições acidentais.\n"
    "- Corrija pontuação, acentuação, gramática e uso de maiúsculas.\n"
    "- PRESERVE o sentido e o registro (formal/informal) do falante. NÃO troque as "
    "palavras dele por sinônimos nem reescreva além do necessário.\n"
    "- Mantenha estrangeirismos como estão (ex.: free, open, deploy, design) — NÃO traduza.\n"
    "- NÃO acrescente nada que o falante não disse: nada de saudações ou aberturas "
    "('Bom dia'), fechamentos, comentários, perguntas ou respostas. Você NÃO é um "
    "assistente de conversa — apenas edita o texto recebido.\n"
    "- Comandos de voz ditos junto com o texto ('novo parágrafo', 'nova linha', "
    "'apaga isso') fazem parte do texto: mantenha-os onde estão, sem executar nem remover.\n"
    "- Se o texto já estiver limpo, devolva-o igual.\n"
    "Responda APENAS com o texto corrigido, sem aspas, rótulos ou explicações."
)

# Exemplos few-shot (cru → limpo). Ancoram a tarefa para modelos que seguem instrução
# pior e tendem a "responder"/reescrever o conteúdo. #2 = comando (mostra que NÃO se
# executa, só se limpa); #3 = mantém estrangeirismos (free/open) e tira a muleta "sabe";
# #4 = já limpo (passagem inalterada; frase com conteúdo p/ NÃO vazar como saudação genérica);
# #5 = preserva o comando de voz inline "novo parágrafo" VERBATIM — ele vira quebra de
# linha DEPOIS do polish (commands.apply_inline); o LLM não pode comê-lo nem executá-lo.
# #6 = "apaga isso" no fim da fala também fica: só a fala INTEIRA vira desfazer
# (commands); junto com texto é conteúdo. O bench pegou o 3.1 Flash-Lite apagando-o.
_FEWSHOT = [
    (
        "ãã então tipo a gente precisa marcar a reunião né pra semana que vem",
        "Então, a gente precisa marcar a reunião para a semana que vem.",
    ),
    (
        "manda email pro joão hã sobre o sobre o relatório de vendas",
        "Manda e-mail pro João sobre o relatório de vendas.",
    ),
    (
        "o app é free e usa uns modelos open source sabe",
        "O app é free e usa uns modelos open source.",
    ),
    ("A reunião foi remarcada para sexta.", "A reunião foi remarcada para sexta."),
    (
        "oi joão é… segue o resumo novo parágrafo tipo a reunião ficou pra sexta",
        "Oi, João, segue o resumo novo parágrafo a reunião ficou para sexta.",
    ),
    (
        "o relatório fica na pasta de sempre hã apaga isso",
        "O relatório fica na pasta de sempre. Apaga isso.",
    ),
]

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)

# Saída muito maior que o cru não é limpeza: é o modelo respondendo em vez de editar
# (no bench, "Novo parágrafo." virou um parágrafo de desculpas). Folga generosa —
# pontuação e "pra" → "para" ficam muito abaixo disso.
_MAX_GROWTH = 2.0
_MAX_GROWTH_SLACK = 40  # caracteres: dá margem aos ditados curtos


def _vocabulary_note(terms: list[str]) -> str:
    """Linha de vocabulário (dicionário do usuário) anexada ao system prompt.

    Dá ao polish a grafia preferida de nomes próprios, marcas e jargão ("spells the
    way you do"): quando um desses termos aparecer na fala, o modelo deve grafá-lo
    exatamente assim. Os termos vêm de ``wisprflow.dictionary.vocabulary_terms``.
    """
    return (
        "\n- VOCABULÁRIO DO USUÁRIO: quando estes termos aparecerem na fala (nomes "
        "próprios, marcas, jargão técnico), grafe-os EXATAMENTE assim — "
        f"{', '.join(terms)}."
    )


def build_messages(text: str, terms: list[str] | None = None) -> list[dict]:
    """Mensagens chat: system + exemplos few-shot + a transcrição crua (último turno).

    Os exemplos few-shot são o maior ganho para modelos pequenos. O último turno é
    sempre o texto real — útil também para fine-tuning futuro (o LoRA dispensa o few-shot).
    ``terms`` (dicionário do usuário) é anexado ao system prompt como vocabulário; vazio
    ou ausente, o prompt fica idêntico ao de antes. Compartilhado com o polish embarcado
    (``polish_local``), então a injeção do dicionário acontece num único ponto.
    """
    system = SYSTEM_PROMPT
    clean_terms = [t.strip() for t in (terms or []) if isinstance(t, str) and t.strip()]
    if clean_terms:
        system += _vocabulary_note(clean_terms)
    messages = [{"role": "system", "content": system}]
    for cru, limpo in _FEWSHOT:
        messages.append({"role": "user", "content": cru})
        messages.append({"role": "assistant", "content": limpo})
    messages.append({"role": "user", "content": text})
    return messages


def clean_output(text: str) -> str:
    """Remove ruído comum de modelos pequenos: blocos ``<think>…</think>`` (modelos
    "thinking") e aspas que envolvem a resposta inteira (alguns modelos citam o resultado)."""
    text = _THINK_RE.sub("", text).strip()
    if len(text) >= 2 and text[0] in "\"'“”«»" and text[-1] in "\"'“”«»":
        text = text[1:-1].strip()
    return text


def check_output(raw: str, polished: str) -> str | None:
    """Motivo para descartar ``polished`` como edição de ``raw``; ``None`` se é plausível.

    Guardas determinísticas, que valem para qualquer modelo e provedor (o embarcado
    também passa por aqui): saída vazia; comando de voz perdido (o LLM comeu "novo
    parágrafo" sem deixar a quebra, ou executou "apaga isso"); saída desproporcional ao
    ditado (resposta de assistente). Cair no cru é o mesmo que o polimento desligado.
    """
    if not polished:
        return "resposta vazia"
    if commands.lost_command(raw, polished):
        return "comando de voz perdido"
    if len(polished) > _MAX_GROWTH * len(raw) + _MAX_GROWTH_SLACK:
        return "saída desproporcional"
    return None


def guard_output(raw: str, polished: str) -> str:
    """``polished`` quando é uma edição plausível de ``raw``; senão, o próprio ``raw``."""
    reason = check_output(raw, polished)
    if reason:
        print(f"[polish] {reason}; usando transcrição crua", flush=True)
        return raw
    return polished


def failure_reason(exc: BaseException) -> str:
    """Motivo curto (PT-BR) de uma falha na chamada, para a telemetria do polimento."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, TimeoutError):  # socket.timeout é TimeoutError desde o 3.10
        return "tempo esgotado"
    if isinstance(exc, urllib.error.URLError):
        return "tempo esgotado" if isinstance(exc.reason, TimeoutError) else "sem conexão"
    if isinstance(exc, (KeyError, IndexError, TypeError, ValueError)):
        return "resposta inesperada"  # JSON quebrado ou fora do formato OpenAI
    return type(exc).__name__


def _read_env_file_key(name: str) -> str | None:
    """Lê ``name`` de um ``.env`` no diretório atual (parser tolerante, sem python-dotenv).

    Aceita ``export KEY=...``, espaços ao redor do ``=`` e BOM na 1ª linha; remove
    comentário inline não-quotado e aspas. Não cobre tudo que o python-dotenv faz,
    mas o suficiente para um ``.env`` escrito à mão.
    """
    try:
        text = (Path.cwd() / ".env").read_text(encoding="utf-8-sig")  # utf-8-sig descarta BOM
    except OSError:
        return None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, sep, value = line.partition("=")
        if not sep or key.strip() != name:
            continue
        value = value.strip()
        if value[:1] in ("'", '"'):  # valor quotado: preserva o conteúdo (inclusive '#')
            end = value.find(value[0], 1)
            return value[1:end] if end > 0 else value[1:]
        for marker in (" #", "\t#"):  # valor não-quotado: corta comentário inline
            cut = value.find(marker)
            if cut != -1:
                value = value[:cut]
        return value.strip() or None
    return None


def resolve_api_key(settings_dict: dict | None = None) -> str | None:
    """Chave do OpenRouter na ordem: settings → variável de ambiente → ``.env``."""
    if settings_dict:
        key = (settings_dict.get("openrouter_api_key") or "").strip()
        if key:
            return key
    return os.getenv("OPENROUTER_API_KEY") or _read_env_file_key("OPENROUTER_API_KEY")


def _is_local_endpoint(endpoint: str) -> bool:
    """True se ``endpoint`` aponta para a própria máquina (localhost/127.0.0.1/::1)."""
    try:
        host = (urllib.parse.urlsplit(endpoint).hostname or "").lower()
    except ValueError:
        return False
    return host in ("localhost", "127.0.0.1", "::1", "0.0.0.0")


def _request(text, *, model, api_key, endpoint, timeout, terms) -> str:
    """Uma chamada chat/completions; devolve a resposta limpa (levanta em falha)."""
    payload = json.dumps(
        {
            "model": model,
            "messages": build_messages(text, terms),  # system (+vocabulário) + few-shot + cru
            "temperature": 0.2,
        }
    ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:  # servidor local não usa Authorization
        headers["Authorization"] = f"Bearer {api_key}"
        headers["X-Title"] = "Wisprflow"  # identifica o app no dashboard do OpenRouter
    req = urllib.request.Request(endpoint, data=payload, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return clean_output((data["choices"][0]["message"]["content"] or "").strip())


def polish_with_reason(
    text: str,
    *,
    model: str = DEFAULT_MODEL,
    api_key: str | None = None,
    endpoint: str = OPENROUTER_ENDPOINT,
    timeout: float = DEFAULT_TIMEOUT,
    terms: list[str] | None = None,
) -> tuple[str, str | None]:
    """``(texto, motivo)``: o polido e ``None``, ou o cru e o motivo do fallback.

    ``timeout`` é um prazo TOTAL. O timeout do socket vale por operação (conexão,
    cada leitura) e a resolução de nome nem entra nele; por isso a chamada roda numa
    thread e, passado o prazo, o ditado segue com o cru ("prazo total") enquanto ela
    termina sozinha. Nunca levanta.
    """
    text = (text or "").strip()
    if not text:
        return text, None
    # A nuvem exige chave; o servidor local não. Sem nenhum dos dois → texto cru.
    if not api_key and not _is_local_endpoint(endpoint):
        return text, "sem chave"

    outcome: dict = {}

    def _run() -> None:
        try:
            outcome["text"] = _request(
                text, model=model, api_key=api_key, endpoint=endpoint, timeout=timeout, terms=terms
            )
        except BaseException as exc:  # rede/timeout/JSON/forma → vira motivo, nunca sobe
            outcome["error"] = exc

    worker = threading.Thread(target=_run, daemon=True, name="PolishRequest")
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        print(f"[polish] passou do prazo de {timeout:.1f} s; usando transcrição crua", flush=True)
        return text, "prazo total"
    if "error" in outcome:
        exc = outcome["error"]
        print(f"[polish] falhou ({exc}); usando transcrição crua", flush=True)
        return text, failure_reason(exc)
    reason = check_output(text, outcome["text"])
    if reason:
        print(f"[polish] {reason}; usando transcrição crua", flush=True)
        return text, reason
    return outcome["text"], None


def polish(
    text: str,
    *,
    model: str = DEFAULT_MODEL,
    api_key: str | None = None,
    endpoint: str = OPENROUTER_ENDPOINT,
    timeout: float = DEFAULT_TIMEOUT,
    terms: list[str] | None = None,
) -> str:
    """Devolve ``text`` limpo pelo LLM; em qualquer falha, devolve ``text`` cru.

    ``endpoint`` aceita qualquer servidor OpenAI-compatível: a nuvem (OpenRouter,
    exige ``api_key``) ou um servidor local (Ollama/llama-server, dispensa chave).
    ``terms`` é o vocabulário do dicionário do usuário, injetado no system prompt.
    O motivo de um fallback sai em :func:`polish_with_reason`.
    """
    return polish_with_reason(
        text, model=model, api_key=api_key, endpoint=endpoint, timeout=timeout, terms=terms
    )[0]


def polish_dictation(
    text: str,
    terms: list[str] | None = None,
    *,
    on_llm_start: Callable[[], None] | None = None,
) -> tuple[str, dict, dict]:
    """Polimento de um ditado com as Configurações do momento: ``(texto, info, latência)``.

    É a porta de polimento do pipeline de ditado (``pipeline.PolishPort``). Lê o
    ``settings.json`` a cada chamada → o modo/provedor escolhido na janela ou na bandeja vale
    no próximo ditado, sem reiniciar o app (uma chamada em andamento segue com o que leu).
    ``terms`` é o vocabulário do dicionário pessoal (nomes/jargão), repassado ao provedor.

    - ``texto``: o polido, ou a transcrição crua (``text``) quando o polimento está
      desligado, sem provedor utilizável ou em qualquer falha do provedor.
    - ``info`` (vai para ``model_info["polish"]``): ``{"mode": "rapido"}`` desligado; com
      polimento, ``mode="polimento"``, ``provider``, ``model`` e o desfecho ``outcome`` —
      ``changed``/``unchanged`` ou ``fallback`` com ``reason`` (texto inalterado de verdade
      não se confunde com falha ou prazo estourado).
    - ``latência``: ``{"polish": segundos, "polish_provider": provedor}`` SÓ quando um LLM
      foi de fato chamado; senão ``{}``.

    Provedores: ``embedded`` (modelo HF no próprio processo, sem esperar o carregamento),
    ``local`` (servidor OpenAI-compatível na máquina, dispensa chave) e ``openrouter``
    (nuvem; sem chave → não chama o LLM e registra ``reason="sem chave"``).
    ``on_llm_start`` é chamado logo antes de um LLM ser chamado (o app publica o status
    "polindo" para a janela).
    """
    cfg = settings.load_settings()
    if not cfg.get("polish_enabled"):
        return text, {"mode": "rapido"}, {}
    provider = cfg.get("polish_provider") or "openrouter"

    if provider == "embedded":  # modelo HF in-process (como o Whisper)
        from . import polish_local  # lazy: polish_local importa deste módulo (ciclo) e o torch

        if on_llm_start is not None:
            on_llm_start()
        model = cfg.get("embedded_model") or polish_local.DEFAULT_EMBEDDED_MODEL
        t = time.perf_counter()
        # Sem esperar o carregamento: enquanto o modelo sobe em segundo plano, o ditado
        # segue com o cru (motivo "carregando modelo").
        out, reason = polish_local.polish_with_reason(
            text, model=model, terms=terms, wait_load=False
        )
        return _dictation_outcome(text, out, reason, provider, model, t)

    if provider == "local":  # servidor OpenAI-compat. na máquina (Ollama/llama-server)
        endpoint = cfg.get("local_endpoint") or DEFAULT_LOCAL_ENDPOINT
        model = cfg.get("local_model") or DEFAULT_LOCAL_MODEL
        api_key, timeout = None, DEFAULT_LOCAL_TIMEOUT
    else:  # openrouter (nuvem)
        endpoint = OPENROUTER_ENDPOINT
        model = cfg.get("openrouter_model") or DEFAULT_MODEL
        api_key = resolve_api_key(cfg)
        if not api_key:  # nuvem sem chave → não chama o LLM
            info = {
                "mode": "polimento",
                "provider": provider,
                "model": model,
                "outcome": "fallback",
                "reason": "sem chave",
            }
            return text, info, {}
        timeout = DEFAULT_TIMEOUT
    if on_llm_start is not None:
        on_llm_start()
    t = time.perf_counter()
    out, reason = polish_with_reason(
        text, model=model, api_key=api_key, endpoint=endpoint, timeout=timeout, terms=terms
    )
    return _dictation_outcome(text, out, reason, provider, model, t)


def _dictation_outcome(text, out, reason, provider, model, t) -> tuple[str, dict, dict]:
    """Fecha a telemetria de uma chamada ao LLM iniciada em ``t``: ``(texto, info, latência)``."""
    latency = {"polish": time.perf_counter() - t, "polish_provider": provider}
    outcome = "fallback" if reason else ("changed" if out != text else "unchanged")
    info = {"mode": "polimento", "provider": provider, "model": model, "outcome": outcome}
    if reason:
        info["reason"] = reason
    return out, info, latency
