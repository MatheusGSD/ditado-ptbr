"""Provedor de polimento: limpa a transcrição crua de um ditado com um LLM.

O polimento é **opcional e desligável** (``settings.polish_enabled``, padrão desligado —
sem ele o app segue 100% offline) e roda entre ``transcribe()`` e a colagem: remove
muletas e hesitações, corrige pontuação/gramática/caixa e preserva sentido, idioma e
registro do falante.

Este é o único módulo que conhece os provedores. Interface:

- :func:`polish_dictation` — a porta de polimento do pipeline de ditado
  (``pipeline.PolishPort``); lê as Configurações a cada ditado.
- :func:`polish_with` + :func:`provider_for` — o mesmo polimento com um provedor
  explícito, SEM ler as Configurações (bench); :func:`prepare` deixa o provedor pronto
  bloqueando (carrega o modelo embarcado; o bench cronometra).
- :func:`current` — o provedor das Configurações, resolvido (padrões, chave, dispositivo);
  :data:`CATALOG` — ids, rótulos PT-BR, padrões e modelos sugeridos de cada provedor.
- :func:`destination` — para onde o texto dos ditados sai da máquina ("" = não sai), para
  a janela não prometer "offline" com o polimento na nuvem.
- :func:`preferences_loaded` — o app avisa que (re)leu as Configurações; com o
  embarcado ligado, o modelo sobe em segundo plano.

O contrato vale igual para todo provedor e é garantido AQUI, uma vez (:func:`_polish`):
a transcrição crua chega sem espaços nas pontas; vazia não chama ninguém; HTTP para fora
da máquina sem chave nem é tentado ("sem chave"); a resposta passa por
:func:`clean_output` e :func:`check_output`; qualquer falha devolve a transcrição crua com
o motivo (:data:`REASONS`) — o polimento nunca levanta nem trava o ditado.

Adaptadores (a costura — :class:`Adapter`, registrados em :data:`ADAPTERS`): HTTP
(``chat/completions`` OpenAI-compatível via ``urllib``, só stdlib, cabe no ``.exe``) para
a nuvem (OpenRouter) e para um servidor na própria máquina (Ollama/llama-server); a API da
Anthropic pelo SDK oficial (``anthropic``, importado só quando esse provedor é usado); e o
embarcado (``polish_local``, LLM da Hugging Face no próprio processo). O MECANISMO do
prazo é de cada adaptador; o motivo registrado é o mesmo ("prazo total").
"""

from __future__ import annotations

import functools
import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple, Protocol

from . import commands, polish_local, settings

# Provedor em nuvem (OpenRouter) — exige chave de API.
OPENROUTER_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
# Default escolhido pelo bench (bench/): rápido (~1.7s), barato e melhor qualidade/disciplina
# em texto de ditado real entre os leves. Ver bench/results.
DEFAULT_MODEL = "google/gemini-3.1-flash-lite"
DEFAULT_TIMEOUT = (
    4.0  # teto curto na nuvem: o modelo padrão responde ~1-2s; acima disso, cola o cru
)

# Provedor em nuvem (API da Anthropic, direto, pelo SDK oficial) — exige chave de API.
# O endereço só diz para onde o texto vai (``destination``); quem fala com a API é o SDK.
ANTHROPIC_ENDPOINT = "https://api.anthropic.com"
DEFAULT_ANTHROPIC_MODEL = "claude-haiku-5-5"
SUGGESTED_ANTHROPIC_MODELS = ["claude-haiku-5-5"]
# Teto da resposta (a API exige um). Folgado: um ditado longo limpo cabe com sobra, e uma
# resposta cortada no teto nunca é colada ("resposta cortada").
ANTHROPIC_MAX_TOKENS = 16000
# Como o modelo é chamado. Sem ``temperature``: o Haiku 5.5 recusa (400) valores fora do
# padrão. Raciocínio adaptativo com esforço baixo, escolhido pelo bench do corpus
# (11/11/2026): o modelo quase nunca raciocina (698 tokens em 159 chamadas) e foi mais
# rápido e mais fiel do que com o raciocínio desligado — desligado, respondeu como
# assistente a um ditado em forma de pergunta, nas 3 repetições, e a guarda de tamanho não
# pegou. ``Provider.extra`` sobrescreve (o bench compara as variantes).
ANTHROPIC_REQUEST_DEFAULTS = {
    "thinking": {"type": "adaptive"},
    "output_config": {"effort": "low"},
}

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

# Uma edição reaproveita as palavras do ditado; uma resposta de assistente traz as suas
# ("sou um editor de texto, não tenho acesso ao seu projeto…") e pode ter tamanho parecido
# com o do ditado, passando pela guarda acima. Nas 807 respostas dos benches de 24/09 e
# 11/11/2026, as respostas de assistente tinham de 65% a 100% de palavras ausentes do cru
# (11 a 40 palavras); as edições, no máximo 33% e só em ditados de 2 a 4 palavras
# ("Kit 3, Git Hub."). O mínimo de palavras novas protege esses ditados curtos.
_MAX_NOVELTY = 0.5
_MIN_NEW_WORDS = 8

# Motivos de um polimento que caiu na transcrição crua — vocabulário ÚNICO, para todo
# provedor (vai para ``model_info["polish"]["reason"]`` e para a telemetria). Além destes:
# "HTTP <código>" (o servidor recusou o pedido) e "erro: <tipo da exceção>" (falha não prevista).
REASONS = (
    "sem chave",  # HTTP para fora da máquina sem chave: nem é tentado
    "carregando modelo",  # embarcado ainda subindo: o ditado não espera
    "modelo indisponível",  # embarcado falhou ao carregar há pouco
    "prazo total",  # o provedor passou do prazo da chamada
    "tempo esgotado",  # HTTP: o socket expirou numa operação
    "sem conexão",  # HTTP: servidor fora do ar / sem rede
    "resposta inesperada",  # HTTP: resposta fora do formato OpenAI
    "resposta cortada",  # o modelo parou no teto de tokens: texto incompleto não é colado
    "recusado pelo modelo",  # o provedor se recusou a responder (filtro de segurança)
    "resposta vazia",  # guarda: o modelo não devolveu texto
    "comando de voz perdido",  # guarda: o LLM comeu ou executou um comando de voz
    "saída desproporcional",  # guarda: resposta de assistente em vez de edição
    "resposta alheia ao ditado",  # guarda: a maior parte das palavras não veio do ditado
)


# ---------------------------------------------------------------------------
# Prompt e guardas da resposta (valem para qualquer provedor)
# ---------------------------------------------------------------------------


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
    ou ausente, o prompt fica idêntico ao de antes. O contrato monta as mensagens uma
    vez para qualquer adaptador, então a injeção do dicionário acontece num único ponto.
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


def _words(text: str) -> list[str]:
    """Palavras de ``text`` para comparar cru e polido: sem caixa nem acentos."""
    folded = unicodedata.normalize("NFKD", text.casefold())
    return re.findall(r"\w+", "".join(c for c in folded if not unicodedata.combining(c)))


def _is_foreign(raw: str, polished: str) -> bool:
    """A maior parte das palavras de ``polished`` não está em ``raw`` (e são muitas)."""
    known = set(_words(raw))
    out = _words(polished)
    new = sum(1 for word in out if word not in known)
    return new >= _MIN_NEW_WORDS and new > _MAX_NOVELTY * len(out)


def check_output(raw: str, polished: str) -> str | None:
    """Motivo para descartar ``polished`` como edição de ``raw``; ``None`` se é plausível.

    Guardas determinísticas, que valem para qualquer modelo e provedor (o contrato
    aplica a toda resposta): saída vazia; comando de voz perdido (o LLM comeu "novo
    parágrafo" sem deixar a quebra, ou executou "apaga isso"); saída desproporcional ao
    ditado ou feita de palavras que não vieram dele (resposta de assistente). Cair no cru
    é o mesmo que o polimento desligado.
    """
    if not polished:
        return "resposta vazia"
    if commands.lost_command(raw, polished):
        return "comando de voz perdido"
    if len(polished) > _MAX_GROWTH * len(raw) + _MAX_GROWTH_SLACK:
        return "saída desproporcional"
    if _is_foreign(raw, polished):
        return "resposta alheia ao ditado"
    return None


# ---------------------------------------------------------------------------
# Chaves de API (provedores na nuvem)
# ---------------------------------------------------------------------------

# Provedor → (preferência secreta nas Configurações, variável de ambiente / ``.env``).
_KEY_SOURCES = {
    "openrouter": ("openrouter_api_key", "OPENROUTER_API_KEY"),
    "anthropic": ("anthropic_api_key", "ANTHROPIC_API_KEY"),
}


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


def resolve_api_key(
    settings_dict: dict | None = None, provider_id: str = "openrouter"
) -> str | None:
    """Chave de um provedor na nuvem, na ordem: settings → variável de ambiente → ``.env``.

    ``provider_id`` = "openrouter" (padrão) ou "anthropic"; outro id não tem chave (``None``).
    """
    source = _KEY_SOURCES.get(provider_id)
    if source is None:
        return None
    pref, env = source
    if settings_dict:
        key = (settings_dict.get(pref) or "").strip()
        if key:
            return key
    return os.getenv(env) or _read_env_file_key(env)


def _is_local_endpoint(endpoint: str) -> bool:
    """True se ``endpoint`` aponta para a própria máquina (localhost/127.0.0.1/::1)."""
    try:
        host = (urllib.parse.urlsplit(endpoint).hostname or "").lower()
    except ValueError:
        return False
    return host in ("localhost", "127.0.0.1", "::1", "0.0.0.0")


# ---------------------------------------------------------------------------
# Catálogo de provedores e provedor resolvido
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProviderInfo:
    """Um provedor do catálogo: rótulo, padrões e sugestões (o que a janela e a bandeja mostram)."""

    id: str
    label: str  # PT-BR, como aparece na bandeja e nos avisos
    default_model: str
    suggested_models: tuple[str, ...]
    timeout: float  # prazo total padrão de uma chamada (s)
    # Para onde a chamada vai: URL chat/completions (HTTP) ou a API do provedor (Anthropic);
    # vazio = nada sai do processo (embarcado).
    endpoint: str = ""


# Cada adaptador declara os próprios padrões (HTTP aqui; embarcado em ``polish_local``);
# o catálogo os reúne — é daqui que a janela, a bandeja e o bench leem.
CATALOG: dict[str, ProviderInfo] = {
    "embedded": ProviderInfo(
        "embedded",
        "modelo embarcado",
        polish_local.DEFAULT_EMBEDDED_MODEL,
        tuple(polish_local.SUGGESTED_EMBEDDED_MODELS),
        polish_local.DEFAULT_EMBEDDED_TIMEOUT_S,
    ),
    "local": ProviderInfo(
        "local",
        "servidor local",
        DEFAULT_LOCAL_MODEL,
        tuple(SUGGESTED_LOCAL_MODELS),
        DEFAULT_LOCAL_TIMEOUT,
        DEFAULT_LOCAL_ENDPOINT,
    ),
    "openrouter": ProviderInfo(
        "openrouter",
        "OpenRouter",
        DEFAULT_MODEL,
        tuple(SUGGESTED_MODELS),
        DEFAULT_TIMEOUT,
        OPENROUTER_ENDPOINT,
    ),
    "anthropic": ProviderInfo(
        "anthropic",
        "Anthropic",
        DEFAULT_ANTHROPIC_MODEL,
        tuple(SUGGESTED_ANTHROPIC_MODELS),
        DEFAULT_TIMEOUT,
        ANTHROPIC_ENDPOINT,
    ),
}
PROVIDERS = tuple(CATALOG)  # ids válidos para ``settings.polish_provider``
DEFAULT_PROVIDER = "openrouter"  # id ausente, vazio ou desconhecido nas Configurações


@dataclass(frozen=True)
class Provider:
    """Um provedor resolvido: tudo que o adaptador precisa para polir.

    Monte com :func:`provider_for` (explícito) ou :func:`current` (Configurações).
    """

    id: str  # chave do CATALOG
    model: str
    timeout: float  # prazo total de uma chamada (s)
    endpoint: str = ""  # HTTP: URL chat/completions; Anthropic: a API (só informa o destino)
    api_key: str | None = field(default=None, repr=False)  # nuvem: chave (nunca no log)
    device: str | None = None  # embarcado: None = automático (config.get_device)
    max_new_tokens: int = polish_local.DEFAULT_MAX_NEW_TOKENS  # embarcado: teto de tokens
    extra: dict | None = None  # nuvem: campos extras no pedido (roteamento/raciocínio; bench)

    @property
    def label(self) -> str:
        """Rótulo PT-BR do catálogo ("OpenRouter", "Anthropic", "servidor local"...)."""
        info = CATALOG.get(self.id)
        return info.label if info else self.id

    @property
    def leaves_machine(self) -> bool:
        """Chamada para fora desta máquina: o texto do ditado sai do computador."""
        return bool(self.endpoint) and not _is_local_endpoint(self.endpoint)

    @property
    def missing_key(self) -> bool:
        """Chamada para fora desta máquina sem chave: o polimento nem é tentado ("sem chave").

        A nuvem sempre exige chave; o servidor local, só se o endereço não for desta máquina.
        """
        return self.leaves_machine and not self.api_key


def provider_for(
    provider_id: str,
    *,
    model: str | None = None,
    api_key: str | None = None,
    endpoint: str | None = None,
    timeout: float | None = None,
    device: str | None = None,
    max_new_tokens: int | None = None,
    extra: dict | None = None,
) -> Provider:
    """Provedor explícito, SEM ler as Configurações; o que faltar vem do :data:`CATALOG`.

    A chave também não é procurada: sem ``api_key``, a nuvem cai em "sem chave".
    ``device`` (embarcado) ``None`` = automático. Levanta ``ValueError`` para um id
    fora do catálogo.
    """
    info = CATALOG.get(provider_id)
    if info is None:
        raise ValueError(f"provedor de polimento desconhecido: {provider_id!r}")
    return Provider(
        id=info.id,
        model=model or info.default_model,
        timeout=info.timeout if timeout is None else timeout,
        endpoint=(endpoint or info.endpoint) if info.endpoint else "",
        api_key=api_key or None,
        device=device,
        max_new_tokens=max_new_tokens or polish_local.DEFAULT_MAX_NEW_TOKENS,
        extra=dict(extra) if extra else None,
    )


def _choice(cfg: dict, key: str) -> str | None:
    """Escolha de texto do usuário nas Configurações; ``None`` se vazia (= padrão)."""
    value = cfg.get(key)
    return (value.strip() or None) if isinstance(value, str) else None


def current(cfg: dict | None = None, *, provider_id: str | None = None) -> Provider:
    """O provedor das Configurações (ligado ou não), resolvido.

    Padrões do catálogo no que estiver vazio, a chave do provedor na nuvem (Configurações →
    ambiente → ``.env``) e, no embarcado, o dispositivo escolhido para os modelos
    (``settings.effective_device()``, o mesmo do Whisper; "auto" → ``None``).
    ``cfg`` = Configurações já lidas (senão lê agora). ``provider_id`` pede outro provedor
    que não o escolhido (a janela mostra todos). Id ausente/desconhecido →
    :data:`DEFAULT_PROVIDER`.
    """
    cfg = settings.load_settings() if cfg is None else cfg
    pid = provider_id or cfg.get("polish_provider")
    if not isinstance(pid, str) or pid not in CATALOG:
        pid = DEFAULT_PROVIDER
    if pid in _KEY_SOURCES:  # nuvem: o modelo escolhido e a chave do próprio provedor
        return provider_for(
            pid, model=_choice(cfg, f"{pid}_model"), api_key=resolve_api_key(cfg, pid)
        )
    if pid == "local":
        return provider_for(
            pid, model=_choice(cfg, "local_model"), endpoint=_choice(cfg, "local_endpoint")
        )
    return provider_for(
        pid, model=_choice(cfg, "embedded_model"), device=settings.effective_device()
    )


def destination(cfg: dict | None = None) -> str:
    """Para onde o texto dos ditados sai desta máquina com as Configurações; "" = não sai.

    Só o polimento ligado num servidor fora daqui manda texto para fora: a nuvem (o rótulo
    do catálogo, "OpenRouter" ou "Anthropic") ou um servidor noutro endereço (o host dele). A chave não
    conta: sem ela o polimento nem é tentado, mas mandar para fora já é a escolha feita.
    ``cfg`` = Configurações já lidas (senão lê agora).
    """
    cfg = settings.load_settings() if cfg is None else cfg
    if not cfg.get("polish_enabled"):
        return ""
    provider = current(cfg)
    if not provider.leaves_machine:
        return ""
    if provider.endpoint == CATALOG[provider.id].endpoint:
        return provider.label
    try:
        host = urllib.parse.urlsplit(provider.endpoint).hostname
    except ValueError:
        host = None
    return host or provider.endpoint


# ---------------------------------------------------------------------------
# Costura: adaptadores
# ---------------------------------------------------------------------------


class DeadlineExceeded(Exception):
    """O adaptador passou do prazo total da chamada (motivo "prazo total")."""


class NotReady(Exception):
    """O modelo não está pronto e o ditado não espera o carregamento.

    ``loading``: carregando agora ("carregando modelo"); senão falhou há pouco
    ("modelo indisponível").
    """

    def __init__(self, loading: bool) -> None:
        super().__init__("carregando modelo" if loading else "modelo indisponível")
        self.loading = loading


class UnexpectedResponse(Exception):
    """Resposta fora do formato esperado (JSON quebrado, sem ``choices``...)."""


class ProviderFailure(Exception):
    """Falha que o adaptador já sabe nomear no vocabulário de :data:`REASONS`.

    Para adaptadores que não falam ``urllib`` (o SDK da Anthropic tem as próprias
    exceções): traduzem aqui e o contrato registra ``reason`` como está.
    """

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason


class Adapter(Protocol):
    """O que um adaptador de provedor faz — e só isso.

    O contrato (texto vazio, chave, limpeza e guardas da resposta, motivos, telemetria,
    nunca levantar) é do módulo; o adaptador só fala com o modelo.
    """

    def generate(self, provider: Provider, messages: list[dict], text: str) -> str:
        """Resposta crua do modelo para ``messages`` dentro de ``provider.timeout``.

        ``text`` é a transcrição crua (já sem espaços nas pontas, também o último turno de
        ``messages``). Levanta em falha: :class:`DeadlineExceeded` passado o prazo,
        :class:`NotReady` sem modelo pronto (nunca espera carregar),
        :class:`UnexpectedResponse` fora do formato; qualquer outra exceção vira
        "erro: <tipo>" (exceto as de rede do ``urllib`` e :class:`ProviderFailure`, que
        já trazem o motivo).
        """
        ...

    def prepare(self, provider: Provider) -> None:
        """Deixa o provedor pronto, bloqueando (carrega o modelo); levanta em falha."""
        ...

    def preload(self, provider: Provider) -> bool:
        """Começa a preparar em segundo plano sem esperar; ``True`` se começou agora."""
        ...


def _within_deadline(call: Callable[[], str], timeout: float) -> str:
    """``call()`` sob um prazo TOTAL de ``timeout`` segundos (roda numa thread).

    Passado o prazo levanta :class:`DeadlineExceeded` e a thread termina sozinha; uma
    exceção de ``call`` sobe aqui, nunca morre na thread.
    """
    outcome: dict = {}

    def _run() -> None:
        try:
            outcome["reply"] = call()
        except BaseException as exc:  # sobe no ditado como falha
            outcome["error"] = exc

    worker = threading.Thread(target=_run, daemon=True, name="PolishRequest")
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise DeadlineExceeded(f"passou do prazo de {timeout:.1f} s")
    if "error" in outcome:
        raise outcome["error"]
    return outcome["reply"]


def _request(provider: Provider, messages: list[dict]) -> str:
    """Uma chamada ``chat/completions``; devolve o texto da resposta (levanta em falha)."""
    payload = json.dumps(
        {
            "model": provider.model,
            "messages": messages,  # system (+vocabulário) + few-shot + cru
            "temperature": 0.2,
            **(provider.extra or {}),
        }
    ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if provider.api_key:  # servidor local não usa Authorization
        headers["Authorization"] = f"Bearer {provider.api_key}"
        headers["X-Title"] = "Wisprflow"  # identifica o app no dashboard do OpenRouter
    req = urllib.request.Request(provider.endpoint, data=payload, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=provider.timeout) as resp:
        body = resp.read()
    try:
        return json.loads(body.decode("utf-8"))["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError, ValueError) as exc:  # fora do formato OpenAI
        raise UnexpectedResponse(f"{type(exc).__name__}: {exc}") from exc


class _HttpAdapter:
    """Adaptador HTTP: ``chat/completions`` OpenAI-compatível (OpenRouter ou servidor local).

    O prazo é TOTAL: o timeout do socket vale por operação (conexão, cada leitura) e a
    resolução de nome nem entra nele; por isso a chamada roda numa thread e, passado o
    prazo, o ditado segue enquanto ela termina sozinha.
    """

    def generate(self, provider: Provider, messages: list[dict], text: str) -> str:
        return _within_deadline(lambda: _request(provider, messages), provider.timeout)

    def prepare(self, provider: Provider) -> None:
        """Nada a carregar: o modelo vive no servidor."""

    def preload(self, provider: Provider) -> bool:
        return False


_HTTP = _HttpAdapter()


def anthropic_params(provider: Provider, messages: list[dict]) -> dict:
    """Os parâmetros de ``messages.create`` para ``messages`` (as de :func:`build_messages`).

    Na API da Anthropic o system prompt é um campo à parte e os turnos alternam
    user/assistant (os exemplos few-shot seguem como turnos; o último é o ditado).
    """
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    turns = [
        {"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"
    ]
    return {
        "model": provider.model,
        "max_tokens": ANTHROPIC_MAX_TOKENS,
        "system": system,
        "messages": turns,
        **ANTHROPIC_REQUEST_DEFAULTS,
        **(provider.extra or {}),
    }


def anthropic_reply(response) -> str:
    """O texto de uma resposta de ``messages.create``; levanta se ela não serve de edição.

    Lê os blocos pelo tipo (com raciocínio ligado a resposta começa por blocos
    ``thinking``). Recusa do provedor e resposta cortada no teto de tokens não são
    edição: um ditado pela metade nunca é colado.
    """
    if response.stop_reason == "refusal":
        raise ProviderFailure("recusado pelo modelo")
    if response.stop_reason == "max_tokens":
        raise ProviderFailure("resposta cortada")
    return "".join(block.text for block in response.content if block.type == "text")


@functools.lru_cache(maxsize=2)
def _anthropic_client(api_key: str):
    """Cliente do SDK para ``api_key``, reaproveitado entre ditados (conexão mantida).

    Sem novas tentativas: o ditado não espera — uma falha cola a transcrição crua.
    """
    import anthropic  # adiado: só quem usa este provedor paga o import

    return anthropic.Anthropic(api_key=api_key, max_retries=0)


def _anthropic_request(provider: Provider, messages: list[dict]) -> str:
    """Uma chamada à API da Anthropic; devolve o texto da resposta (levanta em falha)."""
    import anthropic

    client = _anthropic_client(provider.api_key).with_options(timeout=provider.timeout)
    try:
        response = client.messages.create(**anthropic_params(provider, messages))
    except anthropic.APITimeoutError as exc:  # antes de APIConnectionError (é subclasse)
        raise ProviderFailure("tempo esgotado", str(exc)) from exc
    except anthropic.APIConnectionError as exc:
        raise ProviderFailure("sem conexão", str(exc)) from exc
    except anthropic.APIStatusError as exc:  # 400 (pedido), 401 (chave), 429, 5xx...
        raise ProviderFailure(f"HTTP {exc.status_code}", exc.message) from exc
    return anthropic_reply(response)


class _AnthropicAdapter:
    """Adaptador da API da Anthropic (Messages), pelo SDK oficial.

    O prazo é TOTAL, como no HTTP: a chamada roda numa thread e, passado o prazo, o
    ditado segue enquanto ela termina sozinha.

    O SDK tem milhares de módulos: importá-lo leva de segundos a dezenas de segundos
    (disco frio, antivírus). Por isso sobe em segundo plano (:meth:`preload`) e o ditado
    nunca espera por ele — como no embarcado, enquanto não está pronto o texto sai cru
    com "carregando modelo"; se o import falhou, "modelo indisponível", com nova
    tentativa só depois de ``RETRY_AFTER_S``.
    """

    RETRY_AFTER_S = 60.0
    WARMUP_TIMEOUT_S = 5.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ready = False  # SDK importado (montar o cliente de uma chave é imediato)
        self._loading = False
        self._failed_at: float | None = None

    def generate(self, provider: Provider, messages: list[dict], text: str) -> str:
        if not self._ready:
            # A carga pode terminar (ou falhar) antes da linha seguinte: quem a disparou
            # agora responde "carregando" sem reler o estado, que a thread já pode ter mudado.
            started = self.preload(provider)
            if started or self._loading or not self._ready:
                raise NotReady(loading=started or self._loading)
        return _within_deadline(lambda: _anthropic_request(provider, messages), provider.timeout)

    def prepare(self, provider: Provider) -> None:
        """Importa o SDK, monta o cliente e abre a conexão; levanta se o SDK não sobe.

        A consulta ao modelo (API de modelos: sem tokens, sem texto do usuário) deixa a
        conexão aberta — sem ela, a 1ª chamada do processo levou de 1,4 a 2,0 s contra 1,1 s.
        Falhar nela não impede o polimento: chave ou modelo errados aparecem no ditado.
        """
        client = _anthropic_client(provider.api_key or "")
        self._ready = True
        if provider.api_key:
            try:
                client.with_options(timeout=self.WARMUP_TIMEOUT_S).models.retrieve(provider.model)
            except Exception as exc:  # rede, chave, modelo: o ditado dirá o motivo
                print(f"[polish] Anthropic: aquecimento falhou ({exc})", flush=True)

    def preload(self, provider: Provider) -> bool:
        """Sobe o SDK em segundo plano, sem esperar; ``True`` se começou agora."""
        if not provider.api_key:
            return False
        with self._lock:
            recent_failure = (
                self._failed_at is not None
                and time.monotonic() - self._failed_at < self.RETRY_AFTER_S
            )
            if self._ready or self._loading or recent_failure:
                return False
            self._loading = True
        threading.Thread(
            target=self._load, args=(provider,), daemon=True, name="PolishAnthropicPreload"
        ).start()
        return True

    def _load(self, provider: Provider) -> None:
        try:
            self.prepare(provider)
            self._failed_at = None
        except Exception as exc:  # SDK ausente ou quebrado: não tenta a cada ditado
            self._failed_at = time.monotonic()
            print(f"[polish] Anthropic: SDK não carregou ({exc})", flush=True)
        finally:
            self._loading = False


# Adaptador de cada provedor do catálogo. Os testes trocam uma entrada por um falso.
ADAPTERS: dict[str, Adapter] = {
    "embedded": polish_local,
    "local": _HTTP,
    "openrouter": _HTTP,
    "anthropic": _AnthropicAdapter(),
}


# ---------------------------------------------------------------------------
# O contrato
# ---------------------------------------------------------------------------


class PolishResult(NamedTuple):
    """Resultado de um polimento; desempacota como ``(texto, info, latência)``.

    - ``text``: o polido, ou a transcrição crua (polimento desligado, sem provedor
      utilizável ou em qualquer falha do provedor).
    - ``info`` (vai para ``model_info["polish"]``): ``{"mode": "rapido"}`` desligado; com
      polimento, ``mode="polimento"``, ``provider``, ``model`` e o desfecho ``outcome`` —
      ``changed``/``unchanged`` ou ``fallback`` com ``reason`` (texto inalterado de verdade
      não se confunde com falha ou prazo estourado).
    - ``latency``: ``{"polish": segundos, "polish_provider": id}`` SÓ quando o adaptador
      foi de fato chamado; senão ``{}``.
    """

    text: str
    info: dict
    latency: dict

    @property
    def reason(self) -> str | None:
        """Motivo de ter caído na transcrição crua (:data:`REASONS`); ``None`` se não caiu."""
        return self.info.get("reason")


def _failure_reason(exc: BaseException) -> str:
    """Motivo curto (PT-BR) de uma falha do adaptador — o vocabulário único."""
    if isinstance(exc, DeadlineExceeded):
        return "prazo total"
    if isinstance(exc, NotReady):
        return "carregando modelo" if exc.loading else "modelo indisponível"
    if isinstance(exc, UnexpectedResponse):
        return "resposta inesperada"
    if isinstance(exc, ProviderFailure):
        return exc.reason
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, TimeoutError):  # socket.timeout é TimeoutError desde o 3.10
        return "tempo esgotado"
    if isinstance(exc, urllib.error.URLError):
        return "tempo esgotado" if isinstance(exc.reason, TimeoutError) else "sem conexão"
    return f"erro: {type(exc).__name__}"


def _polish(
    provider: Provider,
    text: str,
    terms: list[str] | None,
    on_llm_start: Callable[[], None] | None,
) -> PolishResult:
    """O contrato do polimento, igual para todo provedor; nunca levanta."""
    text = (text or "").strip()
    info = {"mode": "polimento", "provider": provider.id, "model": provider.model}
    if not text:  # nada a polir: nenhum modelo chamado
        return PolishResult(text, {**info, "outcome": "unchanged"}, {})
    if provider.missing_key:  # nem tenta: não há o que chamar
        return PolishResult(text, {**info, "outcome": "fallback", "reason": "sem chave"}, {})
    if on_llm_start is not None:
        try:
            on_llm_start()
        except Exception as exc:  # um aviso com defeito não impede o polimento
            print(f"[polish] aviso de início falhou ({exc}); polindo mesmo assim", flush=True)
    t = time.perf_counter()
    detail = ""
    called = True  # um LLM rodou de fato (só então há latência de polimento)
    try:
        reply = ADAPTERS[provider.id].generate(provider, build_messages(text, terms), text)
        out = clean_output(reply or "")
        reason = check_output(text, out)
    except Exception as exc:  # rede/prazo/modelo/formato → vira motivo, nunca sobe
        out, reason, detail = text, _failure_reason(exc), f" ({exc})"
        # Modelo ainda carregando (ou indisponível): nenhum LLM rodou. Um ~0 s aqui
        # puxaria o P50 do polimento para baixo sem medir polimento nenhum.
        called = not isinstance(exc, NotReady)
    latency = {"polish": time.perf_counter() - t, "polish_provider": provider.id} if called else {}
    if reason:
        print(f"[polish] {provider.label}: {reason}{detail}; usando transcrição crua", flush=True)
        return PolishResult(text, {**info, "outcome": "fallback", "reason": reason}, latency)
    outcome = "changed" if out != text else "unchanged"
    return PolishResult(out, {**info, "outcome": outcome}, latency)


# ---------------------------------------------------------------------------
# Interface
# ---------------------------------------------------------------------------


def polish_dictation(
    text: str,
    terms: list[str] | None = None,
    *,
    on_llm_start: Callable[[], None] | None = None,
) -> PolishResult:
    """Polimento de um ditado com as Configurações do momento (porta do pipeline de ditado).

    Lê o ``settings.json`` a cada chamada → o modo/provedor escolhido na janela ou na
    bandeja vale no próximo ditado, sem reiniciar o app (uma chamada em andamento segue
    com o que leu). Desligado: devolve ``text`` como veio, ``info={"mode": "rapido"}``.
    ``terms`` é o vocabulário do dicionário pessoal (nomes/jargão), repassado ao modelo.
    ``on_llm_start`` é chamado logo antes de o adaptador ser chamado (o app publica o
    status "polindo" para a janela). Nunca levanta.
    """
    cfg = settings.load_settings()
    if not cfg.get("polish_enabled"):
        return PolishResult(text, {"mode": "rapido"}, {})
    return _polish(current(cfg), text, terms, on_llm_start)


def polish_with(provider: Provider, text: str, terms: list[str] | None = None) -> PolishResult:
    """Polimento com um provedor explícito, SEM ler as Configurações (bench).

    O mesmo contrato da porta do ditado; o embarcado não espera carregar (chame
    :func:`prepare` antes). Nunca levanta.
    """
    return _polish(provider, text, terms, None)


def prepare(provider: Provider) -> None:
    """Deixa ``provider`` pronto, bloqueando: o embarcado baixa (1ª vez) e carrega o
    modelo; o HTTP não tem o que fazer. Levanta em falha (o bench registra o erro)."""
    ADAPTERS[provider.id].prepare(provider)


def preferences_loaded(cfg: dict | None = None) -> None:
    """O app (re)leu as Configurações — na partida e a cada mudança do ``settings.json``.

    Com o polimento ligado, o provedor escolhido se prepara em segundo plano: o embarcado
    carrega o modelo fora do caminho do ditado, o da Anthropic importa o SDK e abre a
    conexão, e o HTTP não tem o que fazer. ``cfg`` =
    Configurações já lidas (senão lê agora). Nunca levanta nem espera.
    """
    try:
        cfg = settings.load_settings() if cfg is None else cfg
        if cfg.get("polish_enabled"):
            provider = current(cfg)
            ADAPTERS[provider.id].preload(provider)
    except Exception as exc:  # nunca atrapalha a partida nem o observador
        print(f"[polish] pré-carga falhou: {exc}", flush=True)
